"""
Live pilot: one process that reads the Elite window and Status.json about 30 times a second and steers
continuously with mouse flight (mouse X = roll, mouse Y = pitch, no decay) plus held yaw keys for fine centring.

  python edlive.py calibrate            small roll and pitch nudges, prints how the compass dot moves (sets the signs)
  python edlive.py face --seconds 40    steer the cyan compass dot to the centre and hold it there (no charge)
  python edlive.py escape               press Supercruise and steer onto the escape vector until supercruise
  python edlive.py record               the same loop with the player flying: reads their mouse and keys instead of
                                        sending input, logs what the steerer would have done, saves every frame.
                                        Stops when live\\STOP exists or after --seconds (Esc does not stop it)

Every frame becomes one line in %LOCALAPPDATA%\\EDPilot\\live\\<run>.jsonl (dot, fill, glare, flags, action).
The last 90 compass crops are kept in memory and written to live\\frames\\ only when a run stops on a fault;
that folder is emptied at the start of each run.
Stops on its own: overheating while facing glare, Status FsdJump, Esc pressed by the player, time up.
The virtual stick is always returned to centre on exit.
"""
import argparse, ctypes, ctypes.wintypes as wt, json, math, os, shutil, sys, time, xml.etree.ElementTree as ET
from collections import deque
import numpy as np, mss, cv2

ED = os.path.join(os.environ['USERPROFILE'], 'Saved Games', 'Frontier Developments', 'Elite Dangerous')
STATUS = os.path.join(ED, 'Status.json')
DATA = os.path.join(os.environ.get('ED_PILOT_DATA') or os.path.join(os.environ['LOCALAPPDATA'], 'EDPilot'), 'live')
FRAMES = os.path.join(DATA, 'frames')
CFG = os.path.join(DATA, 'calib.json')
BINDS_DIR = os.path.join(os.environ['LOCALAPPDATA'], 'Frontier Developments', 'Elite Dangerous', 'Options', 'Bindings')

F_SC, F_HP, F_SCOOP, F_ML, F_CHG, F_CD, F_HOT, F_JUMP = 1 << 4, 1 << 6, 1 << 11, 1 << 16, 1 << 17, 1 << 18, 1 << 20, 1 << 30

# ---------------------------------------------------------------- input
user32 = ctypes.WinDLL('user32', use_last_error=True)
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('mouseData', wt.DWORD), ('dwFlags', wt.DWORD), ('time', wt.DWORD), ('dwExtraInfo', ctypes.c_size_t)]
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wt.WORD), ('wScan', wt.WORD), ('dwFlags', wt.DWORD), ('time', wt.DWORD), ('dwExtraInfo', ctypes.c_size_t)]
class _U(ctypes.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT)]
class INPUT(ctypes.Structure):
    _fields_ = [('type', wt.DWORD), ('u', _U)]

def mouse_move(dx, dy):
    if dx == 0 and dy == 0: return
    i = INPUT(type=0); i.u.mi = MOUSEINPUT(int(dx), int(dy), 0, 0x0001, 0, 0)
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))

def key(scan, ext, up):
    i = INPUT(type=1); i.u.ki = KEYBDINPUT(0, scan, 0x0008 | (1 if ext else 0) | (2 if up else 0), 0, 0)
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))

SCAN = dict(q=0x10, w=0x11, e=0x12, r=0x13, t=0x14, y=0x15, u=0x16, i=0x17, o=0x18, p=0x19, a=0x1E, s=0x1F, d=0x20, f=0x21, g=0x22,
            h=0x23, j=0x24, k=0x25, l=0x26, z=0x2C, x=0x2D, c=0x2E, v=0x2F, b=0x30, n=0x31, m=0x32, space=0x39, tab=0x0F,
            leftshift=0x2A, leftcontrol=0x1D, leftalt=0x38, backspace=0x0E, enter=0x1C, escape=0x01,
            **{str(k): v for k, v in zip('1234567890', range(2, 12))},
            **{f'f{k}': v for k, v in zip(range(1, 11), range(0x3B, 0x45))},
            **{f'numpad_{k}': v for k, v in zip([7, 8, 9, 4, 5, 6, 1, 2, 3, 0], [0x47, 0x48, 0x49, 0x4B, 0x4C, 0x4D, 0x4F, 0x50, 0x51, 0x52])})
EXT = dict(rightcontrol=0x1D, rightalt=0x38, uparrow=0x48, downarrow=0x50, leftarrow=0x4B, rightarrow=0x4D, home=0x47, end=0x4F,
           pageup=0x49, pagedown=0x51, insert=0x52, delete=0x53)

class Binds:
    def __init__(self):
        starts = sorted((f for f in os.listdir(BINDS_DIR) if f.startswith('StartPreset') and f.endswith('.start')),
                        key=lambda f: os.path.getmtime(os.path.join(BINDS_DIR, f)), reverse=True)
        preset = open(os.path.join(BINDS_DIR, starts[0])).readline().strip()
        files = sorted((f for f in os.listdir(BINDS_DIR) if f.startswith(preset + '.') and f.endswith('.binds')), reverse=True)
        self.root = ET.parse(os.path.join(BINDS_DIR, files[0])).getroot()
    def keys(self, action):
        node = self.root.find(action)
        if node is None: raise KeyError(action)
        for slot in ('Primary', 'Secondary'):
            b = node.find(slot)
            if b is not None and b.get('Device') == 'Keyboard' and b.get('Key'):
                names = [m.get('Key') for m in b.findall('Modifier')] + [b.get('Key')]
                out = []
                for n in names:
                    n = n.replace('Key_', '').lower()
                    if n in EXT: out.append((EXT[n], True))
                    elif n in SCAN: out.append((SCAN[n], False))
                    else: raise KeyError(f'{action}: key {n}')
                return out
        raise KeyError(f'{action}: no keyboard bind')

class Pad:
    """Mouse virtual stick (decay 0) plus held keys. Tracks the stick so it can always be put back to centre."""
    # mouse counts treated as full deflection. 12-07 at 1920x1080, head look off: pitch rate still rising at 160
    # counts and the virtual stick past its end stop at 250 (the return no longer stopped the ship), so about 200.
    # Going past the stop is what made 'centre' drift; never command more than this.
    FULL = 200
    def __init__(self, binds, sign_roll=1, sign_pitch=1):
        self.b = binds; self.sx = 0.0; self.sy = 0.0; self.held = {}; self.sr = sign_roll; self.sp = sign_pitch
    def stick(self, roll, pitch):
        """roll, pitch in -1..1 (+roll = clockwise, +pitch = nose up); moves the virtual stick there."""
        tx = max(-1, min(1, roll)) * self.FULL * self.sr
        ty = max(-1, min(1, pitch)) * self.FULL * self.sp
        dx, dy = round(tx - self.sx), round(ty - self.sy)
        mouse_move(dx, dy); self.sx += dx; self.sy += dy
    def hold(self, action, on):
        if bool(self.held.get(action)) == on: return
        ks = self.b.keys(action)
        if on:
            for s, e in ks: key(s, e, False)
        else:
            for s, e in reversed(ks): key(s, e, True)
        self.held[action] = on
    def tap(self, action, ms=100):
        self.hold(action, True); time.sleep(ms / 1000); self.hold(action, False)
    def centre(self):
        self.stick(0, 0)
        for a in list(self.held): self.hold(a, False)

# ---------------------------------------------------------------- screen
class Win:
    def __init__(self):
        self.h = user32.FindWindowW(None, 'Elite - Dangerous (CLIENT)')
        if not self.h: sys.exit('Elite window not found')
    def front(self):
        if user32.GetForegroundWindow() != self.h:
            user32.SetForegroundWindow(self.h); time.sleep(0.3)
        return user32.GetForegroundWindow() == self.h
    def client(self):
        r = wt.RECT(); user32.GetClientRect(self.h, ctypes.byref(r)); p = wt.POINT(0, 0); user32.ClientToScreen(self.h, ctypes.byref(p))
        return p.x, p.y, r.right, r.bottom

class Eye:
    """Compass crop (same region as edcompass.ps1) plus a centre-of-screen glare patch, one grab each frame."""
    def __init__(self, win):
        self.win = win; self.sct = mss.mss(); self.ring = None; self.last = None
    def grab(self):
        x, y, cw, ch = self.win.client()
        box = dict(left=x + int(cw * 400 / 1280), top=y + int(ch * 440 / 720), width=int(cw * 200 / 1280), height=int(ch * 180 / 720))
        img = np.asarray(self.sct.grab(box))[:, :, :3]          # BGR
        mid = dict(left=x + cw // 2 - cw // 8, top=y + ch // 2 - ch // 6, width=cw // 4, height=ch // 3)
        m = np.asarray(self.sct.grab(mid))[:, :, :3].astype(np.int16)
        glare = float(((m.sum(axis=2) > 600)).mean())          # share of near-white pixels ahead = a star in front
        return img, glare
    def find_ring(self, img):
        b, g, r = [img[:, :, i].astype(np.int16) for i in range(3)]
        orange = ((r > 150) & (g > 60) & (b < 120) & (r > g + 40)).astype(np.uint8) * 255
        h, w = orange.shape; s = w / 200
        best = None
        for rad in range(int(16 * s), int(20 * s) + 1):
            k = np.zeros((2 * rad + 3, 2 * rad + 3), np.uint8); cv2.circle(k, (rad + 1, rad + 1), rad, 1, 1)
            acc = cv2.filter2D((orange > 0).astype(np.float32), -1, k.astype(np.float32) / k.sum())
            # the compass sits at about (93, 89) of this crop; orange glare elsewhere must not win
            acc[: int(76 * s)] = 0; acc[int(102 * s):] = 0; acc[:, : int(80 * s)] = 0; acc[:, int(106 * s):] = 0
            yx = np.unravel_index(np.argmax(acc), acc.shape); v = acc[yx]
            if best is None or v > best[0]: best = (v, yx[1], yx[0], rad)
        return best
    def dot(self, img):
        if self.ring is None:
            # the compass never moves: measured at (93, 89) r18 of a 200x180 crop. Refine only on a clean, confident ring
            s = img.shape[1] / 200
            self.ring = (round(93 * s), round(89 * s), round(18 * s))
            v, cx, cy, rad = self.find_ring(img)
            if v >= 0.5 and abs(cx - self.ring[0]) <= 4 * s and abs(cy - self.ring[1]) <= 4 * s: self.ring = (cx, cy, rad)
        cx, cy, rad = self.ring
        b, g, r = [img[:, :, i].astype(np.int16) for i in range(3)]
        # cyan relative to red: the HUD and the glare are orange/red (G and B below R); the dot is the only thing with
        # G and B above R. Under red glare at 1920x1080 a hollow dot reads about 71,118,113 (12-07)
        cy_s = (g - r) + (b - r) // 2
        cyan = (g > 60) & (g > r + 15) & (b > r - 5) & (cy_s > 25)
        # under star glare the dot shows near-white on orange (12-07 escape: 229,224,221 against 189,111,73)
        white = (b > 150) & (g > 150) & (b * 100 > r * 85) & (g * 100 > r * 85)
        yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
        d = np.hypot(xx - cx, yy - cy)
        cand = cyan & (d <= rad * 1.25)                          # rim included: a dot on the ring is about 90 deg off
        n = int(cand.sum())
        if n < 2:                                                # true cyan first; the white test only when there is none
            cyan = white; cand = white & (d <= rad * 1.25); n = int(cand.sum()); cy_s = g + b - r
        if n < 2: return None, n
        # largest blob only, so a speck of cyan elsewhere cannot pull the centroid
        cnt, lab, stats, cent = cv2.connectedComponentsWithStats(cand.astype(np.uint8), 8)
        i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])); mx, my = cent[i]; area = int(stats[i, cv2.CC_STAT_AREA])
        x0, y0 = int(round(mx)), int(round(my))
        # filled vs hollow: the cyan strength at the dot's centre against its strongest pixel. A hollow ring is dark
        # in the middle (12-07, 1920x1080: centre 58,25,13 inside a 71,118,113 ring)
        peak = int(cy_s[lab == i].max())
        s = max(1, rad // 18)                                       # 1 px at 1280x720, more when the compass is bigger
        core = cy_s[max(0, y0 - s): y0 + s + 1, max(0, x0 - s): x0 + s + 1]
        fill = float(core.mean()) / max(1, peak) if core.size else 0.0
        front = fill >= 0.55
        return dict(dx=round((mx - cx) / rad, 3), dy=round((my - cy) / rad, 3), area=area, peak=peak,
                    fill=round(fill, 2), front=front), n

def status():
    for _ in range(5):
        try:
            with open(STATUS, encoding='utf-8') as f: s = json.load(f)
            if s.get('Flags'): return s
        except Exception: pass
        time.sleep(0.02)
    return None

# ---------------------------------------------------------------- run
class Run:
    def __init__(self, mode):
        os.makedirs(DATA, exist_ok=True)
        shutil.rmtree(FRAMES, ignore_errors=True); os.makedirs(FRAMES, exist_ok=True)
        self.path = os.path.join(DATA, time.strftime('%Y%m%d-%H%M%S') + f'-{mode}.jsonl')
        self.f = open(self.path, 'w', encoding='utf-8'); self.t0 = time.time(); self.frames = deque(maxlen=90)
    def log(self, **kw):
        kw['t'] = round(time.time() - self.t0, 3); self.f.write(json.dumps(kw) + '\n'); self.f.flush()
    def keep(self, img): self.frames.append((round(time.time() - self.t0, 3), img))
    def dump(self):
        for t, img in self.frames: cv2.imwrite(os.path.join(FRAMES, f'{t:08.3f}.png'), img)
    def close(self): self.f.close()

class Ears:
    """The player's input, read the way the game reads it: raw mouse counts (relative, the same numbers Elite gets)
    and key make/break by scan code, through raw input with RIDEV_INPUTSINK (works while Elite has focus)."""
    HDR = 24                                           # RAWINPUTHEADER on 64-bit
    BTN = {0x1: 'L down', 0x2: 'L up', 0x4: 'R down', 0x8: 'R up', 0x10: 'M down', 0x20: 'M up', 0x40: 'X1 down', 0x80: 'X1 up', 0x100: 'X2 down', 0x200: 'X2 up'}
    def __init__(self, binds):
        class RID(ctypes.Structure):
            _fields_ = [('usUsagePage', wt.USHORT), ('usUsage', wt.USHORT), ('dwFlags', wt.DWORD), ('hwndTarget', wt.HWND)]
        user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        user32.CreateWindowExW.restype = wt.HWND
        user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
        self.hwnd = user32.CreateWindowExW(0, 'STATIC', 'edlive-ears', 0, 0, 0, 0, 0, wt.HWND(-3), None, None, None)
        devs = (RID * 2)(RID(1, 2, 0x100, self.hwnd), RID(1, 6, 0x100, self.hwnd))
        if not user32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RID)): raise OSError('RegisterRawInputDevices failed')
        self.sx = self.sy = 0; self.held = {}; self.msg = wt.MSG(); self.buf = ctypes.create_string_buffer(256); self.size = wt.UINT()
        self.acts = {}
        for node in binds.root:
            for slot in ('Primary', 'Secondary'):
                s = node.find(slot)
                if s is None or s.get('Device') != 'Keyboard' or not s.get('Key'): continue
                n = s.get('Key').replace('Key_', '').lower()
                code = (EXT[n], True) if n in EXT else (SCAN[n], False) if n in SCAN else None
                if code:
                    mods = [x.get('Key').replace('Key_', '') for x in s.findall('Modifier')]
                    self.acts.setdefault(code, []).append(node.tag + ('(' + '+'.join(mods) + ')' if mods else ''))
    def poll(self):
        """Drain pending input. Returns the events since the last call; updates the running mouse total and held keys."""
        ev = []; mx = my = 0
        while user32.PeekMessageW(ctypes.byref(self.msg), self.hwnd, 0, 0, 1):
            if self.msg.message != 0x00FF: continue
            self.size.value = 256
            got = user32.GetRawInputData(wt.HANDLE(self.msg.lParam), 0x10000003, self.buf, ctypes.byref(self.size), self.HDR)
            if not got or got == 0xFFFFFFFF: continue
            raw = self.buf.raw; typ = int.from_bytes(raw[0:4], 'little')
            if typ == 0:
                import struct
                fl, _, bf, bd, _, lx, ly, _ = struct.unpack_from('<HHHHIiiI', raw, self.HDR)
                if not (fl & 1): mx += lx; my += ly
                for bit, name in self.BTN.items():
                    if bf & bit: ev.append(dict(btn=name))
                if bf & 0x400: ev.append(dict(wheel=ctypes.c_short(bd).value))
            elif typ == 1:
                import struct
                mc, kf, _, vk, _, _ = struct.unpack_from('<HHHHII', raw, self.HDR)
                code = (mc, bool(kf & 2)); up = bool(kf & 1); names = self.acts.get(code, [])
                was = code in self.held
                if up: self.held.pop(code, None)
                else: self.held[code] = names
                if up or not was: ev.append(dict(key=f'{mc:#04x}{"e" if code[1] else ""}', up=up, actions=names))
        self.sx += mx; self.sy += my
        return ev, mx, my
    def held_actions(self): return sorted({a for names in self.held.values() for a in names} | {f'key{c[0]:#04x}' for c, n in self.held.items() if not n})

# Where the dot sits when the player holds a target dead ahead (12-07 recordings, 10,000 frames in supercruise:
# median dx -0.055, dy +0.045, quartiles within 0.03). The crop's geometric centre is not the nose.
CENTRE = (-0.055, 0.045)

def load_cal():
    try: c = json.load(open(CFG))
    except Exception: c = dict(sign_roll=1, sign_pitch=1)
    c.setdefault('centre', list(CENTRE))
    return c

def esc_pressed(): return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)

def clamp(v, lo=-1.0, hi=1.0): return max(lo, min(hi, v))

class Fine:
    """Close-in centring the way the player does it (12-07 recordings): short yaw-key taps for the horizontal error
    (median 0.06 s, about 0.3 s apart, only within about 0.17 of centre) and short mouse pitch pulses for the vertical
    one (50-70 counts, out and back), then a pause for the heavy ship to settle before looking again. No continuous
    stick near the target: the old PD hold swung past every time."""
    TOL_X, TOL_Y = 0.03, 0.035                 # player's quartile spread around the true centre
    def __init__(self, pad, centre=CENTRE):
        self.pad = pad; self.cx, self.cy = centre
        self.next_yaw = 0.0; self.pulse_end = None; self.settle = 0.0
    def error(self, d): return d['dx'] - self.cx, d['dy'] - self.cy
    def step(self, d, now=None):
        now = now or time.time(); ex, ey = self.error(d); out = []
        if now >= self.next_yaw and abs(ex) > self.TOL_X:
            ms = 60 if abs(ex) < 0.1 else 120
            act = 'YawRightButton' if ex > 0 else 'YawLeftButton'
            self.pad.tap(act, ms); self.next_yaw = now + 0.28 + ms / 1000; out.append(f'{act[:-6]} {ms}ms')
        if self.pulse_end is not None:
            if now >= self.pulse_end:
                self.pad.stick(0, 0); self.pulse_end = None; self.settle = now + 0.6; out.append('pitch back')
        elif now >= self.settle and abs(ey) > self.TOL_Y:
            # +dy = dot below the nose = target low = nose down (-pitch). 0.25-0.35 stick, just past the 0.05 deadzone
            p = -math.copysign(min(0.35, 0.2 + abs(ey)), ey)
            self.pad.stick(0, p); self.pulse_end = now + 0.12 + min(0.5, abs(ey) * 1.5); out.append(f'pitch {p:+.2f}')
        return f'fine ex={ex:+.3f} ey={ey:+.3f} ' + (' '.join(out) or 'hold')
    def centred(self, d): ex, ey = self.error(d); return d['front'] and abs(ex) <= self.TOL_X and abs(ey) <= self.TOL_Y
    def release(self):
        if self.pulse_end is not None: self.pad.stick(0, 0); self.pulse_end = None

class Steerer:
    """PD steering on the target's angles, rebuilt each frame from the compass dot.
    The dot is the target direction projected on the ship's x/y plane: off-nose angle = asin(dist) ahead,
    180 - asin(dist) behind. Roll brings the target into the pitch plane (top or bottom, whichever is nearer),
    pitch closes the angle; the measured turn rates brake the stick before the target is reached (decay-0 stick,
    heavy ship: 12-07 first test swung past the target every time). Close in, roll stops and yaw keys centre dx."""
    # 12-07 ident: 0.3 stick is about 15 deg/s, full stick about 60 deg/s; the dot jitters about 0.1 per frame
    KP_P, KD_P = 1 / 60, 1 / 30        # pitch: 0.6 stick (the cap) at 36 deg off; braking per deg/s of closing rate
    KP_R, KD_R = 1 / 60, 1 / 60        # roll
    CAP = 0.6
    FINE = 0.25                        # within this of the true centre, with the dot ahead: player-style taps (Fine)
    def __init__(self, pad, centre=CENTRE):
        self.pad = pad; self.front = None; self.prev = None; self.rate_t = 0.0; self.rate_r = 0.0
        self.fine = Fine(pad, centre); self.cx, self.cy = centre
        self.fills = deque(maxlen=10); self.sx = None; self.sy = None
        self.hist = deque(); self.score = 0.0; self.last_pitch = 0.0; self.fine_on = False
    def step(self, d):
        now = time.time()
        # smooth the position (about 0.1 jitter per frame at this compass size)
        self.sx = d['dx'] if self.sx is None or abs(d['dx'] - self.sx) > 0.5 else 0.5 * self.sx + 0.5 * d['dx']
        self.sy = d['dy'] if self.sy is None or abs(d['dy'] - self.sy) > 0.5 else 0.5 * self.sy + 0.5 * d['dy']
        dx, dy = self.sx - self.cx, self.sy - self.cy; dist = min(1.0, math.hypot(dx, dy))
        # ahead or behind. The dot's look is only a first guess (at 1280x720 a filled dot can be 3 px and dim).
        # The ship's own motion decides: with the nose coming up a target ahead moves DOWN the compass, one behind
        # moves UP (and the reverse for nose down). Pitch commanded 0.3-0.8 s ago (ship lag) against the dot's
        # vertical speed over the last 0.3 s.
        self.fills.append(d['fill']); avg = sum(self.fills) / len(self.fills)
        self.hist.append((now, dy, self.last_pitch))
        while self.hist and now - self.hist[0][0] > 1.0: self.hist.popleft()
        old = [h for h in self.hist if 0.25 <= now - h[0] <= 0.4]
        lag = [h[2] for h in self.hist if 0.3 <= now - h[0] <= 0.8]
        if old and lag and dist < 0.9:
            vy = (dy - old[0][1]) / (now - old[0][0]); p = sum(lag) / len(lag)
            if abs(p) > 0.2 and abs(vy) > 0.12:
                self.score = 0.85 * self.score + (1 if p * vy > 0 else -1)
        if self.front is None:
            if len(self.fills) >= 5: self.front = avg >= 0.5
            else: self.pad.stick(0, 0); return f'first look avg={avg:.2f}'
        if self.score > 1.5: self.front = True
        elif self.score < -1.5: self.front = False
        th = math.degrees(math.asin(dist)); th = th if self.front else 180 - th          # off-nose angle 0..180
        phi = math.degrees(math.atan2(dx, -dy))                                            # dot angle, 0 = top
        up = abs(phi) <= 90; perr = phi if up else phi - math.copysign(180, phi)          # roll error to top/bottom
        if self.prev:
            dt = max(0.01, now - self.prev[0])
            rt = (th - self.prev[1]) / dt; rr = ((perr - self.prev[2] + 180) % 360 - 180) / dt
            if abs(rt) < 150: self.rate_t = 0.8 * self.rate_t + 0.2 * rt                   # a jump past 150 deg/s is a misread
            if abs(rr) < 300: self.rate_r = 0.8 * self.rate_r + 0.2 * rr
        self.prev = (now, th, perr)
        if self.front and d['front'] and abs(d['dx'] - self.cx) < self.FINE and abs(d['dy'] - self.cy) < self.FINE:
            if not self.fine_on: self.pad.stick(0, 0); self.fine_on = True        # leave the coarse turn, stick centred
            r = self.fine.step(dict(d, dx=self.sx, dy=self.sy), now); self.last_pitch = 0.0
            return r
        if self.fine_on: self.fine.release(); self.fine_on = False
        self.pad.hold('YawLeftButton', False); self.pad.hold('YawRightButton', False)
        roll = clamp(self.KP_R * perr - self.KD_R * self.rate_r, -self.CAP, self.CAP)
        # pitch only as much as the roll alignment allows; brake on the closing rate (rate_t < 0 when closing)
        pitch = clamp(self.KP_P * th + self.KD_P * self.rate_t, -self.CAP, self.CAP) * max(0.0, math.cos(math.radians(perr)))
        if not self.front and dist < 0.15: roll = 0.0                                     # straight behind: just pitch
        pitch *= 1 if up else -1
        self.last_pitch = pitch
        self.pad.stick(roll, pitch)
        return f'{"F" if self.front else "B"} sc={self.score:+.1f} th={th:.0f} phi={phi:+.0f} rt={self.rate_t:+.0f} roll={roll:+.2f} pitch={pitch:+.2f}'

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['calibrate', 'face', 'escape', 'watch', 'ident', 'record'])
    ap.add_argument('--seconds', type=float, default=40)
    ap.add_argument('--tol', type=float, default=0.08)
    a = ap.parse_args()
    win = Win()
    if a.mode not in ('watch', 'record') and not win.front(): sys.exit('could not bring Elite to the front')
    eye = Eye(win); cal = load_cal(); pad = Pad(Binds(), cal['sign_roll'], cal['sign_pitch']); run = Run(a.mode)
    steerer = Steerer(pad, tuple(cal['centre']))
    if a.mode in ('watch', 'record'):                            # read and log only, no input at all
        pad.stick = pad.hold = pad.tap = pad.centre = lambda *x, **k: None
    print('log', run.path, flush=True)
    fault = None; result = 'time up'; miss = 0; last = None; centred_since = None; charged = False
    try:
        if a.mode == 'calibrate':
            res = {}
            for axis in ('roll', 'pitch'):
                img, _ = eye.grab(); d0, _ = eye.dot(img)
                if not d0: fault = 'no dot to calibrate on'; break
                pad.stick(0.35 if axis == 'roll' else 0, 0.35 if axis == 'pitch' else 0); time.sleep(0.8); pad.stick(0, 0); time.sleep(0.6)
                img, _ = eye.grab(); d1, _ = eye.dot(img)
                if not d1: fault = f'dot lost after {axis} nudge'; break
                res[axis] = dict(before=d0, after=d1); run.log(cal=axis, before=d0, after=d1); print(axis, d0, '->', d1, flush=True)
            if not fault:
                # +pitch must move the dot down (nose up brings an upper dot toward centre: dy rises toward 0 from below)
                ddy = res['pitch']['after']['dy'] - res['pitch']['before']['dy']
                if not res['pitch']['before']['front']: ddy = -ddy        # a dot behind moves up when the nose comes up
                # +roll (clockwise) moves a dot on the compass anticlockwise: its angle decreases
                a0 = math.atan2(res['roll']['before']['dx'], -res['roll']['before']['dy']); a1 = math.atan2(res['roll']['after']['dx'], -res['roll']['after']['dy'])
                dang = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
                cal = dict(sign_roll=cal['sign_roll'] * (1 if dang < 0 else -1), sign_pitch=cal['sign_pitch'] * (1 if ddy > 0 else -1),
                           measured=dict(pitch_ddy=round(ddy, 3), roll_dang=round(dang, 3)))
                cal['centre'] = load_cal()['centre']; json.dump(cal, open(CFG, 'w')); print('calibration', cal, flush=True); result = 'calibrated'
            return
        if a.mode == 'ident':
            # fixed stick inputs, every frame logged: how fast and how late the ship answers, and whether centring stops it
            plan = [(0, 0, 1.0), (0, 0.3, 2.0), (0, 0, 3.0), (0, -0.3, 2.0), (0, 0, 3.0), (0.3, 0, 1.5), (0, 0, 3.0), (-0.3, 0, 1.5), (0, 0, 3.0)]
            for roll, pitch, secs in plan:
                pad.stick(roll, pitch); t1 = time.time() + secs
                while time.time() < t1:
                    img, glare = eye.grab(); d, n = eye.dot(img); st = status()
                    if st and st['Flags'] & F_HOT and glare > 0.15: fault = 'overheating with a star ahead'; break
                    run.log(cmd=[roll, pitch], dot=d, glare=round(glare, 3)); time.sleep(0.02)
                if fault: break
            result = 'ident done'; return
        if a.mode == 'record':
            # The live loop in reverse: the player flies, this reads what they send (raw mouse counts and keys, the
            # same numbers Elite gets) and what the screen and files show, every frame, and logs what the steerer
            # would have commanded. Player stick in loop units: sx / (FULL * sign), so it compares 1:1 with 'auto'.
            import glob
            ears = Ears(pad.binds if hasattr(pad, 'binds') else Binds())
            fdir = run.path[:-6] + '-frames'; os.makedirs(fdir, exist_ok=True)
            stop = os.path.join(DATA, 'STOP')
            if os.path.exists(stop): os.remove(stop)
            jfiles = sorted(glob.glob(os.path.join(ED, 'Journal.*.log')), key=os.path.getmtime)
            jf = open(jfiles[-1], encoding='utf-8'); jf.seek(0, 2)
            sct = mss.mss(); last_full = 0.0; n = 0; roll = pitch = 0.0
            end = time.time() + a.seconds
            run.log(note='stick starts at 0 = wherever the player had it when recording began', full=Pad.FULL, cal=cal)
            print('frames', fdir, flush=True); print('stop: create', stop, flush=True)
            while time.time() < end and not os.path.exists(stop):
                ev, mx, my = ears.poll()
                st = status(); fl = st['Flags'] if st else 0
                img, glare = eye.grab(); d, nn = eye.dot(img)
                # Elite's virtual stick stops at full deflection and drops any movement past it, so integrate with a clamp
                # (12-07: a plain sum read 75x full deflection after a few hard turns)
                roll = clamp(roll + mx / (Pad.FULL * cal['sign_roll'])); pitch = clamp(pitch + my / (Pad.FULL * cal['sign_pitch']))
                rec = dict(flags=fl, hot=bool(fl & F_HOT), glare=round(glare, 3), dot=d, n=nn,
                           me=dict(roll=round(roll, 3), pitch=round(pitch, 3), mx=mx, my=my, held=ears.held_actions()))
                if st: rec.update(gui=st.get('GuiFocus'), fuel=round(st.get('Fuel', {}).get('FuelMain', 0), 2))
                if ev: rec['ev'] = ev
                if d:
                    steerer.last_pitch = pitch                             # the kinematic front/behind test uses the real stick
                    rec['auto'] = steerer.step(d)
                tt = round(time.time() - run.t0, 3)
                cv2.imwrite(os.path.join(fdir, f'{tt:09.3f}-compass.png'), img)
                if time.time() - last_full >= 0.2:
                    last_full = time.time()
                    try:
                        x, y, cw, ch = win.client()
                        full = np.asarray(sct.grab(dict(left=x, top=y, width=cw, height=ch)))[:, :, :3]
                        cv2.imwrite(os.path.join(fdir, f'{tt:09.3f}-full.jpg'), cv2.resize(full, (cw // 2, ch // 2), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 75])
                    except Exception: pass
                jl = []
                for line in jf.readlines():
                    try: jl.append(json.loads(line))
                    except Exception: pass
                if jl: rec['journal'] = jl
                run.log(**rec); n += 1
                time.sleep(0.02)
            if os.path.exists(stop): os.remove(stop)
            result = f'recorded {n} frames'; return
        end = time.time() + a.seconds
        if a.mode == 'escape':
            st = status()
            if st and st['Flags'] & F_SC: result = 'already in supercruise'; return
            if st and st['Flags'] & F_HP: pad.tap('DeployHardpointToggle'); time.sleep(0.5)
            pad.tap('SetSpeed100'); pad.tap('Supercruise'); run.log(act='press Supercruise')
        while time.time() < end:
            if esc_pressed(): result = 'player pressed Esc'; break
            st = status(); fl = st['Flags'] if st else 0
            img, glare = eye.grab(); run.keep(img)
            d, n = eye.dot(img)
            hot = bool(fl & F_HOT)
            rec = dict(flags=fl, hot=hot, glare=round(glare, 3), dot=d, n=n)
            if fl & F_JUMP: result = 'jump started'; rec['act'] = 'stop'; run.log(**rec); break
            if a.mode == 'escape':
                if fl & F_SC: result = 'in supercruise'; run.log(**rec, act='done'); break
                if fl & F_CHG: charged = True
                elif charged and not (fl & F_CD): pad.tap('Supercruise'); charged = False; rec['repress'] = True
            if hot and glare > 0.15 and a.mode != 'escape':
                fault = 'overheating with a star ahead'; pad.stick(0, 1); time.sleep(1.5); rec['act'] = 'pitch off star'; run.log(**rec); break
            if d is None:
                miss += 1
                if last is not None and miss <= 15:
                    rec['act'] = 'hold last command (dot missed)'                 # keep turning the same way
                else:
                    pad.stick(0, 0); pad.hold('YawLeftButton', False); pad.hold('YawRightButton', False)
                    rec['act'] = 'no dot: stick centred'
                    if miss > 45 and a.mode == 'face': fault = 'no compass dot for 1.5 s'; run.log(**rec); break
                run.log(**rec); time.sleep(0.03); continue
            miss = 0; last = d
            rec['act'] = steerer.step(d)
            if a.mode == 'face':
                ok = steerer.fine.centred(d) if a.tol <= 0.04 else d['front'] and abs(d['dx'] - steerer.cx) < a.tol and abs(d['dy'] - steerer.cy) < a.tol
                if ok and centred_since is None: centred_since = time.time()
                if not ok: centred_since = None
                if centred_since and time.time() - centred_since > 1.0: result = 'centred'; run.log(**rec); break
            run.log(**rec); time.sleep(0.03)
    finally:
        pad.centre()
        if fault: run.dump()
        run.log(result=result, fault=fault); run.close()
        print(('FAULT ' + fault) if fault else result.upper(), flush=True)
        print('frames kept in', FRAMES if fault else '(none, no fault)', flush=True)

if __name__ == '__main__':
    main()
