"""Live video for the pilot: watches every Elite window, reads the HUD, keeps a few seconds in memory.

Step 2 of the live pilot (2026-12-12). Runs as its own process under the system Python (numpy and OpenCV), started
by the sensor (ed_territory_sense.py), because COVAS:NEXT's bundled Python has neither. Read-only: it presses no key.

  capture   each Elite window is grabbed with PrintWindow, which works while the window is behind others (not
            while it is minimised), about 20 ms a frame at 1366x768; 10 frames a second by default
  readings  compass dot (dx, dy of the ring radius, ahead or behind, smoothed), the blue DISENGAGE prompt, glare
            (a star ahead), and whether the frame changed at all. Standard HUD colours only (the beta reader's
            colour profiles are not ported yet)
  memory    the last 8 seconds of each window, 4 frames a second, as small JPEGs in memory. Nothing goes to disk
            unless the sensor asks for it or training recording is on
  saved     on request (vision\\requests\\*.json from the sensor: an alert, or something the readers cannot
            classify) the buffered frames and the current one are written to the folder the request names
  training  only when settings.json has vision_training true: frames at vision_training_fps (default 2), 960 wide,
            into record\\<commander>\\training\\<day>\\, total capped at vision_training_gb (default 5), oldest
            deleted first

State for the sensor: %LOCALAPPDATA%\\EDPilot\\vision\\state.json (rewritten about 4 times a second).
Stops when the process that started it ends, or when vision\\stop exists.

  python ed_territory_vision.py --parent <pid>       as the sensor runs it
  python ed_territory_vision.py --once               grab every window once and print the readings
"""
from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import shutil
import sys
import time

import cv2
import numpy as np

TITLE = "Elite - Dangerous (CLIENT)"
BASE_W, BASE_H = 1280, 720
REGIONS = {"compass": (400, 440, 200, 180), "disengage": (440, 484, 400, 44), "centre": (480, 240, 320, 240)}
RING = (93, 89, 18)              # compass ring centre and radius in its 200x180 crop at base scale (12-07)
BUFFER_S, BUFFER_FPS = 8.0, 4.0
SAVE_W, TRAIN_W = 960, 960


def data_dir() -> str:
    return os.environ.get("ED_PILOT_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "EDPilot")


VDIR = os.path.join(data_dir(), "vision")
REQ_DIR = os.path.join(VDIR, "requests")
STATE = os.path.join(VDIR, "state.json")
MAP = os.path.join(VDIR, "map.json")
LOCK = os.path.join(VDIR, "vision.pid")
STOP = os.path.join(VDIR, "stop")
SETTINGS = os.path.join(data_dir(), "settings.json")
RECORD = os.path.join(data_dir(), "record")

# ------------------------------------------------------------------ Win32 ---
u32 = ctypes.WinDLL("user32", use_last_error=True)
g32 = ctypes.WinDLL("gdi32")
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class BMI(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


u32.GetDC.restype = wt.HDC
u32.GetDC.argtypes = [wt.HWND]
u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
u32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.IsWindow.argtypes = [wt.HWND]
u32.IsIconic.argtypes = [wt.HWND]
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
g32.CreateCompatibleDC.restype = wt.HDC
g32.CreateCompatibleDC.argtypes = [wt.HDC]
g32.CreateCompatibleBitmap.restype = wt.HBITMAP
g32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
g32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
g32.DeleteObject.argtypes = [wt.HGDIOBJ]
g32.DeleteDC.argtypes = [wt.HDC]
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
k32.CloseHandle.argtypes = [wt.HANDLE]
EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def elite_windows() -> list[tuple[int, int]]:
    """(hwnd, pid) of every Elite game window."""
    found: list[tuple[int, int]] = []

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(64)
        u32.GetWindowTextW(h, buf, 64)
        if buf.value == TITLE:
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            found.append((int(h), int(pid.value)))
        return True
    u32.EnumWindows(EnumProc(cb), 0)
    return found


def process_started(pid: int) -> float | None:
    """When the process started, as a Unix time."""
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        c, e, k, u = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        ft = (c.dwHighDateTime << 32) | c.dwLowDateTime
        return ft / 1e7 - 11644473600.0
    finally:
        k32.CloseHandle(h)


def process_alive(pid: int) -> bool:
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = wt.DWORD()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def grab(hwnd: int) -> np.ndarray | None:
    """The window's client area as BGR, also while it is behind other windows. None when minimised or gone."""
    if not u32.IsWindow(hwnd) or u32.IsIconic(hwnd):
        return None
    r = wt.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right, r.bottom
    if w < 64 or h < 64:
        return None
    wdc = u32.GetDC(hwnd)
    mdc = g32.CreateCompatibleDC(wdc)
    bmp = g32.CreateCompatibleBitmap(wdc, w, h)
    try:
        g32.SelectObject(mdc, bmp)
        if not u32.PrintWindow(hwnd, mdc, 3):   # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None
        bmi = BMI()
        bmi.biSize, bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = ctypes.sizeof(BMI), w, -h, 1, 32
        buf = np.empty((h, w, 4), np.uint8)
        if not g32.GetDIBits(mdc, bmp, 0, h, buf.ctypes.data, ctypes.byref(bmi), 0):
            return None
        return np.ascontiguousarray(buf[:, :, :3])
    finally:
        g32.DeleteObject(bmp)
        g32.DeleteDC(mdc)
        u32.ReleaseDC(hwnd, wdc)


# --------------------------------------------------------------- readers ---
# The standard-colour tests from ed-autopilot-beta (edap/hud.py), tuned on 12-07 recordings.

def crop(img: np.ndarray, name: str) -> np.ndarray:
    h, w = img.shape[:2]
    rx, ry, rw, rh = REGIONS[name]
    x, y = int(w * rx / BASE_W), int(h * ry / BASE_H)
    return img[y: y + int(h * rh / BASE_H), x: x + int(w * rw / BASE_W)]


def _ch(img):
    return [img[:, :, i].astype(np.int16) for i in range(3)]


def find_ring(img):
    b, g, r = _ch(img)
    m = ((r > 150) & (g > 60) & (b < 120) & (r > g + 40)).astype(np.float32)
    h, w = m.shape
    s = w / 200
    best = None
    for rad in range(int(16 * s), int(20 * s) + 1):
        k = np.zeros((2 * rad + 3, 2 * rad + 3), np.float32)
        cv2.circle(k, (rad + 1, rad + 1), rad, 1, 1)
        acc = cv2.filter2D(m, -1, k / k.sum())
        acc[: int(76 * s)] = 0
        acc[int(102 * s):] = 0
        acc[:, : int(80 * s)] = 0
        acc[:, int(106 * s):] = 0
        yx = np.unravel_index(np.argmax(acc), acc.shape)
        v = float(acc[yx])
        if best is None or v > best[0]:
            best = (v, int(yx[1]), int(yx[0]), rad)
    return best


def read_compass(img, ring=None):
    """Dot position in a compass crop: (reading or None, ring score, ring used)."""
    s = img.shape[1] / 200
    score = None
    if ring is None:
        ring = (round(RING[0] * s), round(RING[1] * s), round(RING[2] * s))
        v, cx, cy, rad = find_ring(img)
        score = round(v, 3)
        if v >= 0.5 and abs(cx - ring[0]) <= 4 * s and abs(cy - ring[1]) <= 4 * s:
            ring = (cx, cy, rad)
    cx, cy, rad = ring
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
    inside = np.hypot(xx - cx, yy - cy) <= rad * 1.25
    b, g, r = _ch(img)
    st = (g - r) + (b - r) // 2
    m = (g > 60) & (g > r + 15) & (b > r - 5) & (st > 25)
    cand = m & inside
    white = False
    if int(cand.sum()) < 2:
        m = (b > 150) & (g > 150) & (b * 100 > r * 85) & (g * 100 > r * 85)
        st = g + b - r
        cand = m & inside
        white = True
    if int(cand.sum()) < 2:
        return None, score, ring
    cnt, lab, stats, cent = cv2.connectedComponentsWithStats(cand.astype(np.uint8), 8)
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    mx, my = cent[i]
    area = int(stats[i, cv2.CC_STAT_AREA])
    x0, y0 = int(round(mx)), int(round(my))
    peak = int(st[lab == i].max())
    k = max(1, rad // 18)
    core = st[max(0, y0 - k): y0 + k + 1, max(0, x0 - k): x0 + k + 1]
    fill = float(core.mean()) / max(1, peak) if core.size else 0.0
    conf = min(1.0, area / (12 * s * s)) * (0.6 if white else 1.0) * (1.0 if cnt <= 2 else 0.8)
    return dict(dx=round((mx - cx) / rad, 3), dy=round((my - cy) / rad, 3), fill=round(fill, 2),
                area=area, white=white, conf=round(conf, 2)), score, ring


def read_disengage(img, threshold=0.0136):
    b, g, r = _ch(img)
    frac = float(((b > 170) & (g > 120) & (r < 140) & (b - r > 60)).mean())
    return dict(on=frac > threshold, frac=round(frac, 4))


def read_glare(img):
    return round(float((img.astype(np.int16).sum(axis=2) > 600).mean()), 3)


class Tracker:
    """Compass over time: median of the last 3 reads, light averaging, ahead/behind with hysteresis."""

    def __init__(self, hold=0.5):
        self.buf = collections.deque(maxlen=3)
        self.fills = collections.deque(maxlen=8)
        self.sx = self.sy = None
        self.front = None
        self.seen = 0.0
        self.hold = hold
        self.last = None

    def update(self, d, now):
        if d is None:
            if self.last and now - self.seen <= self.hold:
                return dict(self.last, stale=True)
            self.last = None
            return None
        self.seen = now
        self.buf.append((d["dx"], d["dy"]))
        self.fills.append(d["fill"])
        mx = float(np.median([b[0] for b in self.buf]))
        my = float(np.median([b[1] for b in self.buf]))
        if self.sx is None or abs(mx - self.sx) > 0.5 or abs(my - self.sy) > 0.5:
            self.sx, self.sy = mx, my
        else:
            self.sx, self.sy = 0.5 * self.sx + 0.5 * mx, 0.5 * self.sy + 0.5 * my
        avg = sum(self.fills) / len(self.fills)
        if self.front is None:
            self.front = avg >= 0.5
        elif self.front and avg <= 0.4:
            self.front = False
        elif not self.front and avg >= 0.6:
            self.front = True
        self.last = dict(dx=round(self.sx, 3), dy=round(self.sy, 3), front=self.front, fill=round(avg, 2),
                         conf=d["conf"], white=d["white"], stale=False)
        return self.last


# ----------------------------------------------------------------- window ---
class Window:
    def __init__(self, hwnd: int, pid: int):
        self.hwnd, self.pid = hwnd, pid
        self.started = process_started(pid)
        self.track = Tracker()
        self.ring = None
        self.buffer: collections.deque = collections.deque()   # (t, jpeg bytes)
        self.last_buf = 0.0
        self.last_train = 0.0
        self.frames = collections.deque(maxlen=50)              # capture times, for the frame rate
        self.read: dict = {}
        self.err = ""
        self.last_ok = 0.0
        self.prev_small = None
        self.compass_missing_since = None
        self.cur: np.ndarray | None = None

    def step(self, now: float, train: dict) -> None:
        img = grab(self.hwnd)
        if img is None:
            self.err = "minimised or not drawable" if u32.IsWindow(self.hwnd) and u32.IsIconic(self.hwnd) else "no picture"
            return
        self.err = ""
        self.cur = img
        self.last_ok = now
        self.frames.append(now)
        comp = crop(img, "compass")
        d, score, self.ring = read_compass(comp, self.ring)
        if d is None and self.ring is not None and score is None:
            self.ring = None                       # placed from an earlier frame: look for it again next time
        c = self.track.update(d, now)
        if c is None:
            self.compass_missing_since = self.compass_missing_since or now
        else:
            self.compass_missing_since = None
        small = cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA).astype(np.int16)
        moving = None if self.prev_small is None else round(float(np.abs(small - self.prev_small).mean()), 2)
        self.prev_small = small
        self.read = {
            "compass": c,
            "compass_missing_s": round(now - self.compass_missing_since, 1) if self.compass_missing_since else 0.0,
            "disengage": read_disengage(crop(img, "disengage")),
            "glare": read_glare(crop(img, "centre")),
            "change": moving,
            "brightness": round(float(small.mean()), 1),
        }
        if now - self.last_buf >= 1.0 / BUFFER_FPS:
            self.last_buf = now
            self.buffer.append((now, _jpeg(img, SAVE_W, 80)))
            while self.buffer and now - self.buffer[0][0] > BUFFER_S:
                self.buffer.popleft()
        if train.get("on") and now - self.last_train >= 1.0 / max(0.2, train["fps"]):
            self.last_train = now
            d = os.path.join(RECORD, train["who"](self.pid), "training", time.strftime("%Y-%m-%d"))
            try:
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, time.strftime("%H%M%S") + f"-{int(now * 1000) % 1000:03d}.jpg"), "wb") as fh:
                    fh.write(_jpeg(img, TRAIN_W, 85))
            except OSError:
                pass

    def save(self, folder: str, reason: str) -> int:
        """Write the buffered frames and the current one into folder. Returns how many were written."""
        os.makedirs(folder, exist_ok=True)
        n = 0
        end = self.buffer[-1][0] if self.buffer else time.time()
        # About a dozen frames: two a second over the last 3 s, one a second before that.
        pick, last = [], None
        for t, jpg in reversed(list(self.buffer)):
            gap = 0.5 if end - t <= 3.0 else 1.0
            if last is None or last - t >= gap - 0.05:
                pick.append((t, jpg))
                last = t
        for t, jpg in reversed(pick):
            with open(os.path.join(folder, f"{n:02d}-minus{end - t:04.1f}s.jpg"), "wb") as fh:
                fh.write(jpg)
            n += 1
        if self.cur is not None:
            with open(os.path.join(folder, f"{n:02d}-now.jpg"), "wb") as fh:
                fh.write(_jpeg(self.cur, SAVE_W, 85))
            n += 1
        with open(os.path.join(folder, "readings.json"), "w", encoding="utf-8") as fh:
            json.dump({"reason": reason, "pid": self.pid, "time": time.time(), "readings": self.read}, fh, indent=1)
        return n

    def summary(self, now: float) -> dict:
        fps = 0.0
        if len(self.frames) >= 2 and self.frames[-1] > self.frames[0]:
            fps = (len(self.frames) - 1) / (self.frames[-1] - self.frames[0])
        h, w = (self.cur.shape[:2] if self.cur is not None else (0, 0))
        return {"pid": self.pid, "hwnd": self.hwnd, "started": self.started, "client": [w, h], "fps": round(fps, 1),
                "age_s": round(now - self.last_ok, 2) if self.last_ok else None, "error": self.err,
                "buffer_s": round(self.buffer[-1][0] - self.buffer[0][0], 1) if len(self.buffer) > 1 else 0,
                "read": self.read}


def _jpeg(img: np.ndarray, width: int, q: int) -> bytes:
    h, w = img.shape[:2]
    if w > width:
        img = cv2.resize(img, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    return buf.tobytes() if ok else b""


# ------------------------------------------------------------------- loop ---
def _settings() -> dict:
    try:
        with open(SETTINGS, encoding="utf-8") as fh:
            s = json.load(fh)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_map() -> dict:
    try:
        with open(MAP, encoding="utf-8") as fh:
            m = json.load(fh)
        return {int(k): str(v) for k, v in m.items()} if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _safe(name: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9 _-]", "_", name)[:60] or "unknown"


def training_usage() -> int:
    total = 0
    for p in glob.glob(os.path.join(RECORD, "*", "training", "*", "*.jpg")):
        try:
            total += os.path.getsize(p)
        except OSError:
            pass
    return total


def trim_training(cap: int) -> int:
    """Delete the oldest training frames until the total is under cap. Returns the total after."""
    files = []
    for p in glob.glob(os.path.join(RECORD, "*", "training", "*", "*.jpg")):
        try:
            st = os.stat(p)
            files.append((st.st_mtime, st.st_size, p))
        except OSError:
            pass
    total = sum(f[1] for f in files)
    if total <= cap:
        return total
    for _, size, p in sorted(files):
        try:
            os.remove(p)
            total -= size
        except OSError:
            pass
        if total <= cap * 0.95:
            break
    for d in glob.glob(os.path.join(RECORD, "*", "training", "*")):
        try:
            os.rmdir(d)   # only empty day folders go
        except OSError:
            pass
    return total


def _write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"), default=str)
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.005)


def _take_lock() -> bool:
    os.makedirs(VDIR, exist_ok=True)
    try:
        with open(LOCK, encoding="utf-8") as fh:
            other = int(fh.read().strip() or 0)
        if other and other != os.getpid() and process_alive(other):
            return False
    except (OSError, ValueError):
        pass
    with open(LOCK, "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    return True


def run(parent: int | None, fps: float) -> int:
    if not _take_lock():
        print("another vision process is running", flush=True)
        return 0
    os.makedirs(REQ_DIR, exist_ok=True)
    try:
        os.remove(STOP)
    except OSError:
        pass
    wins: dict[int, Window] = {}
    last_scan = last_state = last_cfg = last_trim = 0.0
    train = {"on": False, "fps": 2.0, "cap": 5 * 2**30, "who": lambda pid: f"pid{pid}", "used": 0}
    started = time.time()
    try:
        while True:
            t0 = time.time()
            if os.path.exists(STOP) or (parent and not process_alive(parent)):
                break
            if t0 - last_scan > 2.0:
                last_scan = t0
                live = dict(elite_windows())
                for h in [h for h in wins if h not in live]:
                    del wins[h]
                for h, pid in live.items():
                    if h not in wins:
                        wins[h] = Window(h, pid)
            if t0 - last_cfg > 3.0:
                last_cfg = t0
                s = _settings()
                names = _read_map()
                if bool(s.get("vision_training")) != train["on"]:
                    last_trim = 0.0   # switched: count the disk use now, not in 30 s
                train.update(on=bool(s.get("vision_training")), fps=float(s.get("vision_training_fps") or 2.0),
                             cap=int(float(s.get("vision_training_gb") or 5) * 2**30),
                             who=lambda pid, names=names: _safe(names.get(pid, f"pid{pid}")))
            if train["on"] and t0 - last_trim > 30:
                last_trim = t0
                train["used"] = trim_training(train["cap"])
            elif not train["on"] and t0 - last_trim > 300:
                last_trim = t0
                train["used"] = training_usage()
            for w in list(wins.values()):
                try:
                    w.step(t0, train)
                except Exception as e:   # one bad frame must not stop the watcher
                    w.err = f"{type(e).__name__}: {e}"[:200]
            for req in sorted(glob.glob(os.path.join(REQ_DIR, "*.json")))[:5]:
                try:
                    with open(req, encoding="utf-8") as fh:
                        r = json.load(fh)
                    os.remove(req)
                    w = next((x for x in wins.values() if x.pid == int(r.get("pid") or 0)), None)
                    folder = str(r.get("folder") or "")
                    if w and folder and os.path.abspath(folder).startswith(os.path.abspath(RECORD)):
                        n = w.save(folder, str(r.get("reason") or ""))
                        with open(os.path.join(VDIR, "saved.jsonl"), "a", encoding="utf-8") as fh:
                            fh.write(json.dumps({"t": time.time(), "folder": folder, "frames": n, "pid": w.pid,
                                                 "reason": r.get("reason")}) + "\n")
                except (OSError, ValueError, TypeError):
                    try:
                        os.remove(req)
                    except OSError:
                        pass
            now = time.time()
            if now - last_state > 0.25:
                last_state = now
                _write_json(STATE, {"time": now, "pid": os.getpid(), "running_s": round(now - started),
                                    "windows": [w.summary(now) for w in wins.values()],
                                    "training": {"on": train["on"], "fps": train["fps"], "cap": train["cap"],
                                                 "used": train["used"]}})
            spare = 1.0 / fps - (time.time() - t0)
            time.sleep(max(0.01, spare) if wins else 1.0)
    finally:
        try:
            _write_json(STATE, {"time": time.time(), "pid": os.getpid(), "stopped": True, "windows": []})
            os.remove(LOCK)
        except OSError:
            pass
    return 0


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Live video for the ED pilot (read-only)")
    ap.add_argument("--parent", type=int, default=None, help="stop when this process ends")
    ap.add_argument("--fps", type=float, default=10.0)
    ap.add_argument("--once", action="store_true", help="grab every Elite window once and print the readings")
    a = ap.parse_args(argv)
    if a.once:
        now = time.time()
        for h, pid in elite_windows():
            w = Window(h, pid)
            for _ in range(3):
                w.step(time.time(), {"on": False})
            print(json.dumps(w.summary(now), default=str))
        return 0
    return run(a.parent, max(1.0, min(30.0, a.fps)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
