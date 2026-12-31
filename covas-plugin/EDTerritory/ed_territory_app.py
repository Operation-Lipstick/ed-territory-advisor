"""EDICT as its own app: runs everything without COVAS:NEXT, with an icon in the Windows tray.

Step 4 of the stand-alone plan (docs/STANDALONE-PLAN.md), 2026-12-14. It hosts what the COVAS:NEXT plugin used to:

  dashboard   the local page (same port, key and data as before), with the live sensor, pilot and controls
  logging     every new journal line goes through core.record_game_event, as the plugin did with COVAS:NEXT's events,
              for every commander on this PC; Market.json is kept for the Market tab
  live feed   the EDDN listener, its alerts in the dashboard's Comms panel
  upkeep      squadron sync once at start, the BGS tick check, the plans review and update check (dashboard)

It writes app_alive.txt every 30 s. While that is fresh, the COVAS:NEXT plugin stops its own dashboard, sensor and
listener and stops logging, and the EDMC plugin stands by; both take over again within a minute or two after the app
quits. Only one copy runs: starting it again opens the dashboard.

Tray icon: click opens the dashboard; right click for the map, check for updates, start with Windows, and quit.

    pythonw ed_territory_app.py            no console window
    python ed_territory_app.py --console   log lines in the console, Ctrl+C to quit (no tray icon)
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import socket
import struct
import sys
import threading
import time
from typing import Callable

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ed_territory_core as core  # noqa: E402

APP_NAME = "EDICT"
MUTEX = "Local\\EDTerritoryAdvisorApp"
BEAT_S = 30
PORT_WAIT_S = 45            # how long to wait for the COVAS:NEXT plugin to let go of the dashboard's port
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "EDTerritoryAdvisor"
UPDATE_FIRST_S = 120        # the first look for an update, after start
UPDATE_EVERY_S = 600        # then every 10 minutes (GitHub itself is asked at most every 6 hours)
QUIT_FILE = "app_quit"      # tools/install.py app stop writes it; the app quits within a second


def data_dir() -> str:
    """The same folder the COVAS:NEXT plugin, the EDMC plugin and the Claude skill use, so it is one campaign."""
    env = os.environ.get("ED_TERRITORY_DATA")
    if env:
        return env
    appdata = os.environ.get("APPDATA", "")
    covas = os.path.join(appdata, "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def log(text: str) -> None:
    line = time.strftime("%H:%M:%S ") + text
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with open(core._side_file(data_dir(), "app.log"), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d ") + line + "\n")
    except OSError:
        pass


def port_free(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ------------------------------------------------------------------ logging ---

class GameLogger:
    """What the COVAS:NEXT plugin's on_event did, fed by the live sensor's journal reader."""

    def __init__(self, data: str, comms: Callable[[str, str], None] | None = None):
        self.data = data
        self.comms = comms or (lambda who, text: None)
        self.where: dict[str, dict] = {}   # per commander: system, station, faction, carrier

    def __call__(self, cmdr: str, e: dict) -> None:
        name = e.get("event")
        w = self.where.setdefault(cmdr, {"system": None, "station": None, "faction": None, "carrier": False})
        if e.get("StarSystem"):
            w["system"] = e["StarSystem"]
        if name == "Docked" or (name == "Location" and e.get("Docked")):
            w["station"] = e.get("StationName")
            w["faction"] = (e.get("StationFaction") or {}).get("Name")
            w["carrier"] = e.get("StationType") == "FleetCarrier"
        elif name == "Location":
            w["station"] = w["faction"] = None
            w["carrier"] = False
        if name == "Market":
            try:
                import ed_territory_market as tmarket
                tmarket.snapshot(self.data)
            except Exception:
                pass
        if name == "Undocked":
            w["station"] = w["faction"] = None
            w["carrier"] = False
            return
        moved = core.record_game_event(e, w["system"], w["faction"], self.data,
                                       at_carrier=w["carrier"], station=w["station"])
        if moved and moved.get("finished"):
            self.comms("advisor", f"Goal finished: {moved.get('count')} {moved.get('activity')}.")


# ---------------------------------------------------------------------- app ---

class App:
    def __init__(self, data: str | None = None):
        self.data = data or data_dir()
        os.makedirs(self.data, exist_ok=True)
        self.dashboard = None
        self.listener = None
        self.sensor = None
        self.logger = None
        self.voice = None
        self.ears = None
        self.stop_flag = threading.Event()
        self.note = ""
        self.on_quit: Callable[[], None] | None = None   # the tray closes itself through this

    def start(self) -> "App":
        import ed_territory_dash as dash
        import ed_territory_live as live
        import ed_territory_sense as tsense
        import ed_territory_sync as sync
        core.app_beat(self.data)   # first, so a running COVAS:NEXT plugin starts letting go of the port
        try:
            os.remove(core._side_file(self.data, QUIT_FILE))
        except OSError:
            pass
        threading.Thread(target=self._beat, daemon=True, name="ed-territory-app-beat").start()
        import ed_territory_setup as tsetup
        tsetup.apply_env(self.data)   # a journal folder chosen on the Setup page, before anything reads journals
        d = dash.Dashboard(self.data)
        d.app_mode = True
        if not port_free(d.port):
            log(f"port {d.port} is in use (COVAS:NEXT's dashboard?): waiting up to {PORT_WAIT_S} s for it")
            t0 = time.time()
            while time.time() - t0 < PORT_WAIT_S and not port_free(d.port):
                time.sleep(1)
            if not port_free(d.port):
                self.note = f"Port {d.port} stayed busy, so the dashboard uses the next free one."
                log(self.note)
        self.dashboard = d.start()
        log(f"dashboard at http://127.0.0.1:{self.dashboard.port}/")
        self.sensor = tsense.shared()
        import ed_territory_voice as tvoice
        self.voice = tvoice.Voice(self.data)   # off until the player turns it on in the Voice tab
        self.dashboard.voice = self.voice
        import ed_territory_listen as tlisten
        dash = self.dashboard
        # The microphone (off until the player turns it on): what it hears is the player's own words, so it runs
        # instant commands as the player, then goes to the advisor.
        self.ears = tlisten.Listener(self.data, on_text=lambda t: dash.command(t, instant=True),
                                     on_talk=self.voice.stop, speaking_fn=lambda: bool(self.voice.speaking),
                                     names_fn=self._place_names).start()
        self.dashboard.ears = self.ears
        # The advisor AI behind the chat box and the microphone: a Claude Code session on the player's own login.
        import ed_territory_ai as tai
        import ed_territory_act as tact
        self.dashboard.ai = tai.Advisor(self.dashboard, tact._load_settings)
        self.dashboard.ai.warm()   # one session for as long as the app runs, started before the first question
        comms = self.dashboard.comms.add

        def advisor(who: str, text: str) -> None:
            comms(who, text)
            if text.startswith("Goal finished"):
                self.voice.goal(text)

        def territory(texts: list[str]) -> None:
            for t in texts:
                comms("alert", t)
            self.voice.bgs(texts)

        self.logger = GameLogger(self.data, advisor)
        self.sensor.on_journal.append(self.logger)
        self.sensor.on_journal.append(self.voice.journal)
        self.sensor.on_event.append(self.voice.sensor_event)
        try:
            self.listener = live.Listener(self.data, on_alert=territory).start()
        except Exception as e:
            log(f"live feed not started: {e}")
        threading.Thread(target=lambda: self._quiet(sync.pull, self.data, force=True), daemon=True).start()
        threading.Thread(target=self._ticks, daemon=True, name="ed-territory-app-ticks").start()
        threading.Thread(target=self._updates, daemon=True, name="ed-territory-app-updates").start()
        return self

    def _quiet(self, fn, *a, **kw):
        try:
            fn(*a, **kw)
        except Exception as e:
            log(f"{getattr(fn, '__name__', 'task')} skipped: {e}")

    def _beat(self) -> None:
        last = 0.0
        quit_file = core._side_file(self.data, QUIT_FILE)
        while not self.stop_flag.is_set():
            if time.time() - last >= BEAT_S:
                core.app_beat(self.data)
                last = time.time()
            if os.path.exists(quit_file):
                try:
                    os.remove(quit_file)
                except OSError:
                    pass
                log("asked to quit")
                self.stop()
                if self.on_quit:
                    self.on_quit()
                return
            self.stop_flag.wait(1.0)

    def _ticks(self) -> None:
        while not self.stop_flag.is_set():
            self._quiet(core.current_tick, self.data, refresh=True)
            self.stop_flag.wait(core.TICK_CHECK_S)

    def _updates(self) -> None:
        """Update by itself (off unless the player ticks it on the Setup page): download a newer version,
        install it while the game is closed. Installing closes this app; the installer starts it again."""
        import ed_territory_update as tupdate
        from ed_territory_dash import VERSION
        self.stop_flag.wait(UPDATE_FIRST_S)
        while not self.stop_flag.is_set():
            try:
                did = tupdate.auto_tick(self.data, VERSION)
                if did:
                    log(f"update: {did}")
            except Exception as e:  # noqa: BLE001
                log(f"update skipped: {e}")
            self.stop_flag.wait(UPDATE_EVERY_S)

    def open(self, page: str = "") -> None:
        if self.dashboard:
            log(self.dashboard.open_window(page))

    def _place_names(self) -> list[str]:
        """Names the player is likely to say, as hints for speech to text: where the ship is and is going,
        the campaign's home and targets, and recently visited systems."""
        names: list[str] = []
        try:
            s = self.sensor.strip(None) if self.sensor else {}
            names += [s.get(k) for k in ("system", "station", "next_system", "destination", "body")]
        except Exception:  # noqa: BLE001
            pass
        try:
            camp = core.load_campaign(self.data)
            names.append(camp.get("home_system"))
            names += list(camp.get("targets") or [])
            for e in reversed(camp.get("log") or []):
                names.append(e.get("system"))
                if len(names) > 60:
                    break
        except Exception:  # noqa: BLE001
            pass
        return [n for n in dict.fromkeys(names) if isinstance(n, str) and n]

    def stop(self) -> None:
        if self.stop_flag.is_set() and not self.dashboard:
            return
        self.stop_flag.set()
        if self.sensor:
            for lst, cb in ((self.sensor.on_journal, self.logger),
                            (self.sensor.on_journal, self.voice and self.voice.journal),
                            (self.sensor.on_event, self.voice and self.voice.sensor_event)):
                if cb in lst:
                    lst.remove(cb)
        if self.ears:
            self._quiet(self.ears.close)
        if self.dashboard and getattr(self.dashboard, "ai", None):
            self._quiet(self.dashboard.ai.close)
        if self.voice:
            self._quiet(self.voice.close)
        if self.listener:
            self._quiet(self.listener.stop)
        if self.dashboard:
            self._quiet(self.dashboard.stop, sensor=True)
            self.dashboard = None
        core.app_gone(self.data)   # the plugins take over at once, not after the heartbeat runs out
        log("stopped")


def open_running(data: str) -> None:
    """Another copy is running: open its dashboard."""
    import ed_territory_dash as dash
    d = dash.Dashboard(data)   # reads the saved port and key only; not started
    import webbrowser
    webbrowser.open(d.page_url())


# ------------------------------------------------------------ start with Windows ---

def launch_command() -> str:
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return f'"{w if os.path.exists(w) else exe}" "{os.path.abspath(__file__)}"'


def autostart_on() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
        return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    """Only from the tray menu: the player's own click turns it on or off."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except OSError:
                pass


# ------------------------------------------------------------------- icon ---

def icon_file(folder: str) -> str:
    """A 32x32 orange diamond, the dashboard's mark, written once as an .ico (no image library needed)."""
    p = os.path.join(folder, "app.ico")
    if os.path.exists(p):
        return p
    n = 32
    px = bytearray()
    for y in range(n - 1, -1, -1):   # bottom-up rows
        for x in range(n):
            d = abs(x - 15.5) + abs(y - 15.5)
            if d <= 14.5 and d >= 9.5:
                px += bytes((0x00, 0x71, 0xff, 0xff))        # BGRA orange ring
            elif d < 6.5:
                px += bytes((0x00, 0x71, 0xff, 0xff))        # centre
            else:
                px += bytes((0, 0, 0, 0))
    mask = bytes(n * 4)   # 1-bit AND mask, all 0 (alpha decides)
    header = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, len(px) + len(mask), 0, 0, 0, 0)
    img = header + bytes(px) + mask
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", n, n, 0, 0, 1, 32, len(img), 22) + img
    try:
        with open(p, "wb") as fh:
            fh.write(ico)
    except OSError:
        return ""
    return p


# ------------------------------------------------------------------- tray ---

WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class Tray:
    """A tray icon with a menu, by the Windows API alone. menu: [(label, action, checked or None)]; None = line."""

    def __init__(self, tip: str, icon_path: str, on_click: Callable[[], None],
                 menu: Callable[[], list]):
        self.tip, self.icon_path, self.on_click, self.menu = tip, icon_path, on_click, menu
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.s = ctypes.WinDLL("shell32", use_last_error=True)
        self.u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.u.DefWindowProcW.restype = LRESULT
        self.u.CreateWindowExW.restype = wt.HWND
        self.u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        self.u.LoadImageW.restype = wt.HANDLE
        self.u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        self.u.LoadIconW.restype = wt.HICON
        self.u.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPVOID]
        self.u.CreatePopupMenu.restype = wt.HMENU
        self.u.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
        self.u.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
        self.u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.s.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self._proc = WNDPROC(self._wndproc)   # kept, or it is collected while Windows still calls it
        self.hwnd = None
        self._items: list = []
        self._taskbar = self.u.RegisterWindowMessageW("TaskbarCreated")

    def _nid(self) -> NOTIFYICONDATAW:
        n = NOTIFYICONDATAW()
        n.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        n.hWnd = self.hwnd
        n.uID = 1
        return n

    def _add(self) -> None:
        n = self._nid()
        n.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        n.uCallbackMessage = WM_TRAY
        n.hIcon = self.hicon
        n.szTip = self.tip[:127]
        self.s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(n))

    def notify(self, title: str, text: str) -> None:
        if not self.hwnd:
            return
        n = self._nid()
        n.uFlags = NIF_INFO
        n.szInfoTitle = title[:63]
        n.szInfo = text[:255]
        self.s.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(n))

    def _popup(self) -> None:
        m = self.u.CreatePopupMenu()
        self._items = []
        for item in self.menu():
            if item is None:
                self.u.AppendMenuW(m, 0x800, 0, None)   # MF_SEPARATOR
                continue
            label, action, checked = item
            self._items.append(action)
            flags = 0x8 if checked else 0   # MF_CHECKED
            self.u.AppendMenuW(m, flags, len(self._items), label)
        pt = wt.POINT()
        self.u.GetCursorPos(ctypes.byref(pt))
        self.u.SetForegroundWindow(self.hwnd)   # or the menu does not close when clicking elsewhere
        cmd = self.u.TrackPopupMenu(m, 0x0100 | 0x0020, pt.x, pt.y, 0, self.hwnd, None)   # RETURNCMD | BOTTOMALIGN
        self.u.DestroyMenu(m)
        if cmd and 0 < cmd <= len(self._items):
            threading.Thread(target=self._items[cmd - 1], daemon=True).start()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam == WM_LBUTTONUP:
                threading.Thread(target=self.on_click, daemon=True).start()
            elif lparam == WM_RBUTTONUP:
                self._popup()
            return 0
        if msg == self._taskbar:   # Explorer restarted: put the icon back
            self._add()
            return 0
        if msg == WM_CLOSE:
            self.s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
            self.u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self.u.PostQuitMessage(0)
            return 0
        return self.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        inst = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = inst
        wc.lpszClassName = "EDTerritoryAdvisorTray"
        self.u.RegisterClassW(ctypes.byref(wc))
        self.hwnd = self.u.CreateWindowExW(0, wc.lpszClassName, APP_NAME, 0, 0, 0, 0, 0, None, None, inst, None)
        self.hicon = (self.u.LoadImageW(None, self.icon_path, 1, 0, 0, 0x10) if self.icon_path else None) \
            or self.u.LoadIconW(None, ctypes.c_void_p(32512))   # IDI_APPLICATION
        self._add()
        msg = wt.MSG()
        while self.u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(ctypes.byref(msg))
            self.u.DispatchMessageW(ctypes.byref(msg))

    def close(self) -> None:
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


class TrayUpdate:
    """The tray menu's update line: "Check for updates", or "Update to x.y.z" once a newer version is known.
    Checking asks GitHub now, whatever the time of the last check. Updating downloads the release (checked against
    GitHub like the dashboard's bar), then installs it, which closes the app and starts it again."""

    def __init__(self, data: str, installed: str, notify: Callable[[str, str], None]):
        import ed_territory_update as tupdate
        self.t, self.data, self.installed, self.notify = tupdate, data, installed, notify
        self.lock = threading.Lock()   # a second click while one is at work does nothing twice

    def label(self) -> str:
        v = self.t.newer(self.data, self.installed)
        return f"Update to {v}" if v else "Check for updates"

    def click(self) -> None:
        if not self.lock.acquire(blocking=False):
            self.notify(APP_NAME, "Still working on the update.")
            return
        try:
            v = self.t.newer(self.data, self.installed)
            self.update(v) if v else self.check()
        except Exception as e:  # noqa: BLE001
            log(f"update from the tray: {type(e).__name__}: {e}")
            self.notify(APP_NAME, f"The update did not work: {e}")
        finally:
            self.lock.release()

    def check(self) -> None:
        r = self.t.check(self.data, self.installed, force=True)
        if r["available"]:
            self.notify(f"{APP_NAME} {r['latest']} is out",
                        f"You have {self.installed}. Right click the icon and choose Update to {r['latest']}.")
        elif r["error"]:
            self.notify(APP_NAME, f"Could not check for updates: {r['error']}.")
        else:
            self.notify(APP_NAME, f"You have the newest version, {self.installed}.")

    def update(self, version: str) -> None:
        job = self.t._job
        if job["state"] == "installing":
            self.notify(APP_NAME, job["note"])
            return
        if job["state"] != "ready" or job["version"] != version:
            self.notify(APP_NAME, f"Downloading version {version}. The app closes and starts again when it is ready.")
            self.t.start_download(self.data, self.installed, app=True)
            while job["state"] in ("downloading", "unpacking"):
                time.sleep(0.3)
        if job["state"] == "ready":
            log("update: " + self.t.install_now(self.data, job["folder"], job["version"]))
        elif job["state"] == "failed":
            self.notify(APP_NAME, job["note"])


# ------------------------------------------------------------------- main ---

def main(argv: list[str]) -> int:
    data = data_dir()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    name = MUTEX
    if os.environ.get("ED_TERRITORY_DATA"):   # a copy with its own data folder (tests) may run beside the player's
        import hashlib
        name += "-" + hashlib.sha1(os.path.normcase(os.path.abspath(data)).encode()).hexdigest()[:12]
    mutex = k32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
        open_running(data)
        return 0
    app = App(data)
    try:
        app.start()
    except Exception as e:
        log(f"could not start: {type(e).__name__}: {e}")
        core.app_gone(data)
        return 1
    if "--console" in argv:
        print(f"{APP_NAME} running at http://127.0.0.1:{app.dashboard.port}/ (Ctrl+C to quit)", flush=True)
        try:
            while not app.stop_flag.is_set():
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        app.stop()
        return 0
    tray: Tray | None = None

    def quit_app():
        app.stop()
        if tray:
            tray.close()

    def toggle_autostart():
        try:
            set_autostart(not autostart_on())
        except OSError as e:
            log(f"start with Windows: {e}")

    from ed_territory_dash import VERSION
    upd = TrayUpdate(data, VERSION, lambda title, text: tray.notify(title, text) if tray else None)
    app.on_quit = lambda: tray.close() if tray else None
    tray = Tray(f"{APP_NAME} (dashboard on port {app.dashboard.port})", icon_file(data), app.open,
                lambda: [("Open dashboard", app.open, False), ("Open map", lambda: app.open("map.html"), False),
                         None, (upd.label(), upd.click, False), ("Start with Windows", toggle_autostart, autostart_on()), None,
                         ("Quit", quit_app, False)])
    if "--no-open" not in argv and not os.environ.get("ED_TERRITORY_NO_OPEN"):   # the variable: tests only
        threading.Thread(target=app.open, daemon=True).start()
    threading.Timer(2.0, lambda: tray.notify(APP_NAME, app.note or "Running. Click the icon to open the dashboard.")).start()
    try:
        tray.run()
    finally:
        if not app.stop_flag.is_set():
            app.stop()
        k32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
