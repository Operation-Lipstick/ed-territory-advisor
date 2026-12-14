"""Hands for the pilot: a resident key sender, reflexes and behaviours, per commander, off until switched on.

Step 3 of the live pilot (2026-12-12). The sensor (ed_territory_sense.py) is the eyes; this module acts on what it
sees. Every commander has a mode, chosen in the Pilot tab and kept in %LOCALAPPDATA%\\EDPilot\\settings.json:

  watch      nothing is sent (the default for every commander)
  reflexes   the reflex rules below act on their own, for safety only
  fly        reflexes, and the behaviours: orders from the Pilot tab or from Claude (stop, throttle, face,
             supercruise, jump, route)

Rules that hold in every mode:
  - Keys go only to the commander's own game window, and only while it is in front. Reflexes never bring a window
    to the front. Fly does only when "may bring to front" is ticked for that commander; otherwise it waits.
  - Esc pressed by the player stops a running behaviour (reflexes stay on: Esc is also the game's menu key).
  - Keys are held, never tapped (Elite drops very short taps), and every held key is let go on stop or error.
  - Boost only in normal space with no FSD charge (Supercruise Overcharge burned a whole tank on 12-11).
  - One controller: COVAS:NEXT or the ed-pilot scripts must not fly the same ship at the same time.

Reflex rules (each can be switched off in the Pilot tab):
  overcharge_drain  fuel falling in supercruise with no jump or scoop: throttle to zero; still falling after 15 s,
                    boost once (turns Supercruise Overcharge off); still falling after 15 s more, drop out
  hardpoints_in     hardpoints out for 5 s with a jump or destination ahead, or during a charge, not under attack:
                    retract them; if they stay out in analysis mode, switch to combat mode, retract, switch back
  star_heat         overheating with glare ahead: pitch up away from the star
  interdiction      being interdicted: throttle to zero to submit (a fight needs the escape vector, which the
                    readers do not see yet); pulled out: full throttle, boost every 5 s, supercruise as soon
                    as the FSD allows

Behaviours (fly mode): stop, throttle <0..100>, face (turn until the compass target is ahead and centred),
supercruise, jump (target the next route system, face it, charge, wait for the arrival), route (jump until the
route ends, fuel runs short, or something fails).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable

MODES = ("watch", "reflexes", "fly")
CENTRE = (-0.055, 0.045)   # where the compass dot sits with the target dead ahead (12-07 measurements)

# ------------------------------------------------------------------ keys ---
SCAN = {
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14, "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22, "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26, "z": 0x2C,
    "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30, "n": 0x31, "m": 0x32,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "f1": 0x3B, "f2": 0x3C, "f3": 0x3D, "f4": 0x3E, "f5": 0x3F, "f6": 0x40, "f7": 0x41, "f8": 0x42, "f9": 0x43,
    "f10": 0x44, "f11": 0x57, "f12": 0x58, "comma": 0x33, "period": 0x34, "slash": 0x35, "semicolon": 0x27,
    "apostrophe": 0x28, "minus": 0x0C, "equals": 0x0D, "leftbracket": 0x1A, "rightbracket": 0x1B,
    "backslash": 0x2B, "grave": 0x29, "space": 0x39, "enter": 0x1C, "backspace": 0x0E, "tab": 0x0F,
    "escape": 0x01, "shift": 0x2A, "rshift": 0x36, "ctrl": 0x1D, "alt": 0x38,
    "numpad_0": 0x52, "numpad_1": 0x4F, "numpad_2": 0x50, "numpad_3": 0x51, "numpad_4": 0x4B, "numpad_5": 0x4C,
    "numpad_6": 0x4D, "numpad_7": 0x47, "numpad_8": 0x48, "numpad_9": 0x49, "numpad_add": 0x4E,
    "numpad_subtract": 0x4A, "numpad_multiply": 0x37, "numpad_decimal": 0x53,
}
EXTENDED = {"rctrl": 0x1D, "ralt": 0x38, "up": 0x48, "down": 0x50, "left": 0x4B, "right": 0x4D, "home": 0x47,
            "end": 0x4F, "pageup": 0x49, "pagedown": 0x51, "insert": 0x52, "delete": 0x53, "numpad_enter": 0x1C,
            "numpad_divide": 0x35}
ED_NAMES = {"leftcontrol": "ctrl", "rightcontrol": "rctrl", "leftshift": "shift", "rightshift": "rshift",
            "leftalt": "alt", "rightalt": "ralt", "uparrow": "up", "downarrow": "down", "leftarrow": "left",
            "rightarrow": "right"}


def _key_name(k: str) -> str:
    n = k[4:] if k.startswith("Key_") else k
    n = n.lower()
    return ED_NAMES.get(n, n)


def _code(name: str) -> tuple[int, bool]:
    if name in EXTENDED:
        return EXTENDED[name], True
    if name in SCAN:
        return SCAN[name], False
    raise KeyError(f"unknown key {name!r}")


def binds_dir() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Frontier Developments", "Elite Dangerous", "Options", "Bindings")


class Binds:
    """The active binds preset, read the way edkey.ps1 reads it (StartPreset, then the newest <preset>.*.binds)."""

    def __init__(self, folder: str | None = None):
        self.folder = folder or binds_dir()
        self.path = ""
        self.mtime = 0.0
        self.root: ET.Element | None = None

    def _load(self) -> None:
        starts = sorted(glob.glob(os.path.join(self.folder, "StartPreset*.start")), key=os.path.getmtime, reverse=True)
        if not starts:
            raise FileNotFoundError(f"no StartPreset file in {self.folder}")
        with open(starts[0], encoding="utf-8-sig") as fh:
            preset = (fh.readline() or "").strip()
        files = sorted(glob.glob(os.path.join(self.folder, f"{preset}.*.binds")), reverse=True)
        if not files:
            raise FileNotFoundError(f"binds file for preset {preset!r} not found")
        m = os.path.getmtime(files[0])
        if files[0] != self.path or m != self.mtime:
            self.root = ET.parse(files[0]).getroot()
            self.path, self.mtime = files[0], m

    def keys(self, action: str) -> list[str]:
        """Modifiers then the main key, as key names, for the action's keyboard bind."""
        self._load()
        node = self.root.find(action) if self.root is not None else None
        if node is None:
            raise KeyError(f"no action {action!r} in the binds file")
        for slot in ("Primary", "Secondary"):
            b = node.find(slot)
            if b is not None and b.get("Device") == "Keyboard" and b.get("Key"):
                mods = [_key_name(m.get("Key", "")) for m in b.findall("Modifier")]
                return mods + [_key_name(b.get("Key"))]
        raise KeyError(f"action {action!r} has no keyboard bind")

    def has(self, action: str) -> bool:
        try:
            self.keys(action)
            return True
        except (KeyError, FileNotFoundError):
            return False


class _KI(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MI(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


class NotInFront(Exception):
    pass


class Keys:
    """Scan-code key sender for one game window. Every send checks the window is in front first."""

    def __init__(self, binds: Binds, hwnd: Callable[[], int | None], may_focus: Callable[[], bool] = lambda: False,
                 log: Callable[[str], None] = lambda s: None):
        self.binds, self.hwnd, self.may_focus, self.log = binds, hwnd, may_focus, log
        self.lock = threading.RLock()
        self.down: dict[str, tuple[int, bool]] = {}
        self._u = ctypes.WinDLL("user32", use_last_error=True)
        self._u.GetForegroundWindow.restype = wt.HWND
        self._u.SetForegroundWindow.argtypes = [wt.HWND]

    def _send(self, scan: int, ext: bool, up: bool) -> None:
        i = _INPUT()
        i.type = 1
        i.u.ki = _KI(0, scan, 0x0008 | (0x0001 if ext else 0) | (0x0002 if up else 0), 0, 0)
        self._u.SendInput(1, ctypes.byref(i), ctypes.sizeof(_INPUT))

    def in_front(self) -> bool:
        h = self.hwnd()
        return bool(h) and int(self._u.GetForegroundWindow() or 0) == int(h)

    def ensure_front(self) -> None:
        if self.in_front():
            return
        h = self.hwnd()
        if h and self.may_focus():
            self._u.SetForegroundWindow(h)
            time.sleep(0.3)
            if self.in_front():
                return
        raise NotInFront("the game window is not in front" + ("" if h else " (window not found)"))

    # Actions ---------------------------------------------------------------
    def press(self, action: str, hold_ms: int = 100) -> None:
        """Hold an action's keys for hold_ms, then let go (modifiers around it)."""
        names = self.binds.keys(action)
        with self.lock:
            self.ensure_front()
            codes = [_code(n) for n in names]
            for c in codes[:-1]:
                self._send(*c, False)
                time.sleep(0.04)
            self._send(*codes[-1], False)
            time.sleep(max(0.03, hold_ms / 1000))
            self._send(*codes[-1], True)
            for c in reversed(codes[:-1]):
                time.sleep(0.04)
                self._send(*c, True)
        self.log(f"{action}@{hold_ms}")

    def hold(self, action: str, on: bool) -> None:
        """Hold an action's main key down (on) or let it go (off). Modifier binds are not held."""
        names = self.binds.keys(action)
        with self.lock:
            if on:
                if action in self.down:
                    return
                self.ensure_front()
                c = _code(names[-1])
                self._send(*c, False)
                self.down[action] = c
            else:
                c = self.down.pop(action, None)
                if c:
                    self._send(*c, True)

    def release_all(self) -> None:
        with self.lock:
            for a in list(self.down):
                self.hold(a, False)


class RecordingKeys(Keys):
    """Keys that only record what would be sent: for tests and dry runs."""

    def __init__(self, binds: Binds | None = None, front: bool = True):
        self.binds = binds or Binds()
        self.sent: list[tuple[float, str, Any]] = []
        self.front = front
        self.lock = threading.RLock()
        self.down = {}
        self.log = lambda s: None
        self.clock: Callable[[], float] = time.time

    def in_front(self) -> bool:
        return self.front

    def ensure_front(self) -> None:
        if not self.front:
            raise NotInFront("the game window is not in front")

    def press(self, action: str, hold_ms: int = 100) -> None:
        self.ensure_front()
        self.sent.append((self.clock(), "press", (action, hold_ms)))

    def hold(self, action: str, on: bool) -> None:
        if on:
            self.ensure_front()
            if action in self.down:
                return
            self.down[action] = True
        elif not self.down.pop(action, None):
            return
        self.sent.append((self.clock(), "hold", (action, on)))


def elite_windows() -> list[dict]:
    """Every Elite game window as {pid, hwnd, started}, without the video process (ctypes only)."""
    if os.name != "nt":
        return []
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = wt.HANDLE
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
    k.CloseHandle.argtypes = [wt.HANDLE]
    u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    out: list[dict] = []
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(64)
        u.GetWindowTextW(h, buf, 64)
        if buf.value == "Elite - Dangerous (CLIENT)":
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            started = None
            hp = k.OpenProcess(0x1000, False, pid.value)
            if hp:
                c, e, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
                if k.GetProcessTimes(hp, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                    started = ((c.dwHighDateTime << 32) | c.dwLowDateTime) / 1e7 - 11644473600.0
                k.CloseHandle(hp)
            out.append({"pid": int(pid.value), "hwnd": int(h or 0), "started": started})
        return True
    u.EnumWindows(proc(cb), 0)
    return out


# ---------------------------------------------------------------- reflexes ---
def _flags(c) -> set:
    return set(c.flags)


def boost_ok(c) -> bool:
    """Boost only in normal space with no FSD charge, jump, dock or landing (Supercruise Overcharge)."""
    f = _flags(c)
    return bool(c.flags) and not ({"supercruise", "fsd_charging", "fsd_jump", "docked", "landed"} & f)


class Reflex:
    name = ""
    text = ""

    def __init__(self):
        self.state: dict[str, Any] = {}

    def step(self, c, keys: Keys, now: float, say: Callable[[str], None]) -> None:
        raise NotImplementedError


class OverchargeDrain(Reflex):
    name = "overcharge_drain"
    text = "Fuel falling in supercruise with no jump or scoop: throttle to zero, then boost once, then drop out"

    def step(self, c, keys, now, say):
        st = self.state
        if "supercruise" not in _flags(c):
            st.clear()   # out of supercruise: the next supercruise starts fresh
            return
        draining = "fuel_draining" in c.alerts
        if not draining:
            if st.get("stage") and not st.get("quiet"):
                say("fuel no longer falling")
                st["quiet"] = True
            return
        st["quiet"] = False
        stage = st.get("stage", 0)
        if st.get("boosted") and stage < 2:
            stage = st["stage"] = 2   # boost was already used in this supercruise: a second one could switch it on again
        if stage == 0:
            keys.press("SetSpeedZero", 120)
            say("fuel falling in supercruise: throttle to zero")
            st.update(stage=1, t=now)
        elif stage == 1 and now - st["t"] > 15:
            keys.press("UseBoostJuice", 120)   # the one boost in supercruise that is wanted: it turns overcharge off
            say("fuel still falling: boost once to turn Supercruise Overcharge off")
            st.update(stage=2, t=now, boosted=True)
        elif stage >= 2 and now - st.get("t", 0) > 15:
            keys.press("Supercruise", 120)
            say("fuel still falling: dropping out of supercruise")
            st.update(stage=3, t=now)


class HardpointsIn(Reflex):
    name = "hardpoints_in"
    text = ("Hardpoints out with a jump ahead or during a charge, not under attack: retract them (in analysis mode, "
            "switch to combat mode, retract, switch back)")

    def step(self, c, keys, now, say):
        st = self.state
        blocking = "hardpoints_block_fsd" in c.alerts or "hardpoints_block_jump" in c.alerts
        if not blocking or "under_attack" in c.alerts:
            if st.get("hud") == "combat":   # never leave the ship in combat mode halfway through a swap
                keys.press("PlayerHUDModeToggle", 120)
            st.clear()
            return
        if st.get("hud") == "combat":
            if now - st["t"] >= 2:
                keys.press("DeployHardpointToggle", 120)
                st.update(hud="retracted", t=now)
            return
        if st.get("hud") == "retracted":
            if now - st["t"] >= 2:
                keys.press("PlayerHUDModeToggle", 120)
                say("back to analysis mode")
                st.update(hud=None, t=now)
            return
        if now - st.get("t", 0) < 6:
            return
        tries = st.get("tries", 0)
        if tries >= 3:
            if not st.get("gave_up"):
                say("hardpoints keep coming out: stopped trying (something else is deploying them)")
                st["gave_up"] = True
            return
        if tries >= 1 and "analysis_mode" in _flags(c):
            # Weapons deployed by a fire press stay out in analysis mode: the toggle there only moves the
            # scanners. Retract them from combat mode (worked by hand on 12-12).
            keys.press("PlayerHUDModeToggle", 120)
            say("hardpoints still out in analysis mode: switching to combat mode to retract the weapons")
            st.update(hud="combat", t=now, tries=tries + 1)
            return
        keys.press("DeployHardpointToggle", 120)
        say("hardpoints out with a jump ahead: retracting")
        st.update(t=now, tries=tries + 1)


class StarHeat(Reflex):
    name = "star_heat"
    text = "Overheating with glare ahead: pitch up away from the star"

    def step(self, c, keys, now, say):
        hud = c.vision or {}
        if "overheating" not in c.alerts or float(hud.get("glare") or 0) < 0.15:
            return
        if now - self.state.get("t", 0) < 4:
            return
        keys.press("PitchUpButton", 1500)
        say("overheating facing a star: pitching up")
        self.state["t"] = now


class Interdiction(Reflex):
    name = "interdiction"
    text = "Interdicted: throttle to zero to submit; pulled out: full throttle, boost every 5 s, supercruise when the FSD allows"

    def step(self, c, keys, now, say):
        f = _flags(c)
        st = self.state
        if "interdicted" in f:
            if not st.get("submitted"):
                keys.press("SetSpeedZero", 120)
                say("interdiction: submitting (throttle zero)")
                st.update(submitted=True, since=now, boost=0.0, sc=0.0)
            return
        if not st.get("submitted"):
            return
        if "supercruise" in f or "fsd_jump" in f or "docked" in f or now - st["since"] > 150:
            say("away from the interdiction" if ("supercruise" in f or "fsd_jump" in f) else "interdiction escape stopped")
            st.clear()
            return
        if not st.get("full"):
            if "hardpoints_out" in f and "under_attack" not in c.alerts:
                keys.press("DeployHardpointToggle", 120)
            keys.press("SetSpeed100", 120)
            st["full"] = True
        if boost_ok(c) and now - st.get("boost", 0) >= 5:
            keys.press("UseBoostJuice", 120)
            st["boost"] = now
        if not ({"mass_locked", "fsd_cooldown", "fsd_charging"} & f) and now - st.get("sc", 0) > 20:
            keys.press("Supercruise", 120)
            say("FSD free: charging supercruise")
            st["sc"] = now


REFLEXES: list[type[Reflex]] = [OverchargeDrain, HardpointsIn, StarHeat, Interdiction]


# -------------------------------------------------------------- behaviours ---
class Stop(Exception):
    pass


class Behaviour:
    """One order, run in its own thread. ctx gives: c() the commander's current state, keys, say(text),
    check() raising Stop when cancelled or Esc was pressed, wait(seconds)."""
    name = ""

    def __init__(self, args: dict):
        self.args = args

    def run(self, ctx) -> str:
        raise NotImplementedError


def _compass(c, max_age: float = 1.0):
    h = c.vision or {}
    if not h or h.get("error") or h.get("age_s") is None or h["age_s"] > max_age:
        return None
    return h.get("compass")


def face(ctx, tol: float = 0.08, timeout: float = 60.0, hold_s: float = 1.0) -> str:
    """Turn until the compass target is ahead and centred for hold_s. Pulses yaw and pitch, longer when further
    off; behind: pitch up until the target comes round. Returns 'centred' or raises Stop."""
    t0 = time.time()
    centred_since = None
    lost_since = None
    gain = {"pitch": 0.0015, "yaw": 0.0015}   # compass error moved per ms of key; learnt as it turns
    last = None                                # (axis, ms, error before) of the last pulse
    while time.time() - t0 < timeout:
        ctx.check()
        d = _compass(ctx.c())
        if d is None or d.get("stale"):
            lost_since = lost_since or time.time()
            if time.time() - lost_since > 3:
                raise Stop("compass dot not found for 3 s")
            ctx.wait(0.15)
            continue
        lost_since = None
        ex, ey = d["dx"] - CENTRE[0], d["dy"] - CENTRE[1]
        if not d.get("front"):
            ctx.keys.press("PitchUpButton", 400)   # behind: bring it round over the top
            centred_since, last = None, None
            ctx.wait(0.25)
            continue
        if last:
            axis, ms, before = last
            moved = abs(before - (ey if axis == "pitch" else ex))
            expect = gain[axis] * ms
            if moved > 0.2 * expect:   # less than that: the picture has not caught up yet, learn nothing
                gain[axis] = max(0.0002, min(0.01, 0.5 * gain[axis] + 0.5 * moved / ms))
            last = None
        if abs(ex) < tol and abs(ey) < tol:
            centred_since = centred_since or time.time()
            if time.time() - centred_since >= hold_s:
                return "centred"
            ctx.wait(0.1)
            continue
        centred_since = None
        # The bigger error first, a pulse sized to take away about 70% of it at the learnt turn rate.
        if abs(ey) >= abs(ex):
            ms = int(max(40, min(350, 0.7 * abs(ey) / gain["pitch"])))
            ctx.keys.press("PitchDownButton" if ey > 0 else "PitchUpButton", ms)
            last = ("pitch", ms, ey)
        else:
            ms = int(max(40, min(350, 0.7 * abs(ex) / gain["yaw"])))
            ctx.keys.press("YawRightButton" if ex > 0 else "YawLeftButton", ms)
            last = ("yaw", ms, ex)
        ctx.wait(0.3)   # the reading comes back about 0.3 s after the turn
    raise Stop(f"not centred within {int(timeout)} s")


def throttle(ctx, pct: int) -> None:
    pct = max(0, min(100, int(pct)))
    name = {0: "SetSpeedZero", 25: "SetSpeed25", 50: "SetSpeed50", 75: "SetSpeed75", 100: "SetSpeed100"}.get(pct)
    if name and ctx.keys.binds.has(name):
        ctx.keys.press(name, 120)
        return
    # Stepped throttle: zero, then one increase press per step (the player's binds use 10% steps).
    ctx.keys.press("SetSpeedZero", 120)
    for _ in range(round(pct / 10)):
        ctx.keys.press("ForwardKey", 80)
        ctx.wait(0.08)


class StopB(Behaviour):
    name = "stop"

    def run(self, ctx):
        ctx.keys.release_all()
        ctx.keys.press("SetSpeedZero", 120)
        return "stopped, throttle zero"


class ThrottleB(Behaviour):
    name = "throttle"

    def run(self, ctx):
        throttle(ctx, int(self.args.get("pct", 0)))
        return f"throttle {self.args.get('pct', 0)}%"


class FaceB(Behaviour):
    name = "face"

    def run(self, ctx):
        return face(ctx, float(self.args.get("tol", 0.08)), float(self.args.get("timeout", 60)))


class SupercruiseB(Behaviour):
    name = "supercruise"

    def run(self, ctx):
        f = _flags(ctx.c())
        if "supercruise" in f:
            return "already in supercruise"
        if "mass_locked" in f:
            raise Stop("mass locked: fly clear first")
        if "hardpoints_out" in f:
            ctx.keys.press("DeployHardpointToggle", 120)
            ctx.wait(1.0)
        ctx.keys.press("Supercruise", 120)
        t0 = time.time()
        while time.time() - t0 < 30:
            ctx.check()
            if "supercruise" in _flags(ctx.c()):
                return "in supercruise"
            ctx.wait(0.3)
        raise Stop("no supercruise after 30 s")


class JumpB(Behaviour):
    """One route jump: target the next system, face it, charge, wait for the arrival."""
    name = "jump"

    def run(self, ctx):
        # Always target it in the game and see the lock happen: a route_next remembered from the files can be
        # stale (the route is cleared when the ship is lost), and the target key does nothing without a route.
        ctx.keys.press("TargetNextRouteSystem", 120)
        nxt, t0 = None, time.time()
        while time.time() - t0 < 4:
            ctx.wait(0.5)
            c = ctx.c()
            dest = ((c.status or {}).get("destination") or {}).get("name") or ""
            rn = (c.target or {}).get("route_next") or {}
            if rn.get("system") and dest.lower() == rn["system"].lower():
                nxt = rn
                break
        if not nxt:
            raise Stop("the route target did not lock: no route in the game (plot one in the galaxy map)")
        f = _flags(ctx.c())
        if "docked" in f or "landed" in f:
            raise Stop("docked or landed: launch first")
        fuel = (ctx.c().status or {}).get("fuel_t")
        need = (ctx.c().last_jump or {}).get("fuel_used_t")
        if fuel is not None and need and fuel < float(need) * 1.1:
            raise Stop(f"fuel {fuel:.1f} t is short of the last jump's {float(need):.1f} t")
        if "hardpoints_out" in f:
            ctx.keys.press("DeployHardpointToggle", 120)
            ctx.wait(1.0)
        ctx.say(f"jumping to {nxt['system']} ({nxt.get('class')})")
        face(ctx, tol=0.12, timeout=60, hold_s=0.6)
        before = (ctx.c().last_jump or {}).get("time")
        throttle(ctx, 100)
        ctx.keys.press("HyperSuperCombination", 120)
        t0 = time.time()
        while time.time() - t0 < 75:
            ctx.check()
            c = ctx.c()
            if (c.last_jump or {}).get("time") != before and (c.last_jump or {}).get("system"):
                ctx.wait(1.0)
                throttle(ctx, 0)   # arriving next to the star: stop before the heat builds
                lj = ctx.c().last_jump
                return f"arrived in {lj.get('system')}: {float(lj.get('ly') or 0):.1f} ly, {float(lj.get('fuel_used_t') or 0):.2f} t"
            if "fsd_charging" in _flags(c) and time.time() - t0 < 20:
                d = _compass(c)
                if d and d.get("front"):
                    ex, ey = d["dx"] - CENTRE[0], d["dy"] - CENTRE[1]
                    if max(abs(ex), abs(ey)) > 0.15:   # keep it centred through the charge
                        if abs(ey) >= abs(ex):
                            ctx.keys.press("PitchDownButton" if ey > 0 else "PitchUpButton", 80)
                        else:
                            ctx.keys.press("YawRightButton" if ex > 0 else "YawLeftButton", 80)
            ctx.wait(0.25)
        raise Stop("no arrival within 75 s of the charge")


class RouteB(Behaviour):
    """Jump until the route ends. Stops when fuel is short (no scooping yet) or a jump fails."""
    name = "route"

    def run(self, ctx):
        n = 0
        for _ in range(int(self.args.get("max_jumps", 100))):
            c = ctx.c()
            nxt = (c.target or {}).get("route_next")
            if not nxt and n:
                return f"route done after {n} jumps"
            ctx.say(JumpB({}).run(ctx))
            n += 1
            ctx.wait(4.0)   # let the reflexes and the star's exclusion zone settle
        return f"{n} jumps flown"


class PressB(Behaviour):
    """Press bound actions in order, for menus and anything without a behaviour yet.
    args: actions "UI_Down,UI_Down,UI_Select" (up to 30), hold_ms (default 100), gap_ms (default 350).
    An action may carry its own hold: "PitchUpButton@1500"."""
    name = "press"

    def run(self, ctx):
        acts = [a.strip() for a in str(self.args.get("actions") or "").split(",") if a.strip()][:30]
        if not acts:
            raise Stop("no actions given")
        hold = int(max(30, min(5000, float(self.args.get("hold_ms") or 100))))
        gap = max(0.05, min(3.0, float(self.args.get("gap_ms") or 350) / 1000))
        for a in acts:   # resolve every action first: nothing is pressed if one is unknown
            ctx.keys.binds.keys(a.split("@")[0])
        for a in acts:
            ctx.check()
            name, _, ms = a.partition("@")
            ctx.keys.press(name, int(ms) if ms.isdigit() else hold)
            ctx.wait(gap)
        return f"pressed {len(acts)}: {','.join(acts)}"


BEHAVIOURS: dict[str, type[Behaviour]] = {b.name: b for b in (StopB, ThrottleB, FaceB, SupercruiseB, JumpB, RouteB, PressB)}


# ------------------------------------------------------------------ pilot ---
def _settings_path() -> str:
    base = os.environ.get("ED_PILOT_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "EDPilot")
    return os.path.join(base, "settings.json")


_SETTINGS = {"t": 0.0, "mtime": None, "data": {}}


def _load_settings() -> dict:
    """settings.json, re-read at most twice a second and only when it changed (the pilot asks on every tick)."""
    now = time.time()
    if now - _SETTINGS["t"] < 0.5:
        return _SETTINGS["data"]
    _SETTINGS["t"] = now
    p = _settings_path()
    try:
        m = os.path.getmtime(p)
        if m != _SETTINGS["mtime"]:
            with open(p, encoding="utf-8") as fh:
                s = json.load(fh)
            _SETTINGS.update(mtime=m, data=s if isinstance(s, dict) else {})
    except (OSError, ValueError):
        pass   # keep the last good copy
    return _SETTINGS["data"]


def _save_settings(s: dict) -> None:
    p = _settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=1)
    for i in range(20):   # Windows refuses the swap while another process has the file open for a moment
        try:
            os.replace(tmp, p)
            break
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)
    _SETTINGS.update(t=0.0, mtime=None)


def _fresh_settings() -> dict:
    """A copy read straight from disk, for changing and saving (so another process's keys are not lost)."""
    _SETTINGS["t"] = 0.0
    _SETTINGS["mtime"] = None
    return json.loads(json.dumps(_load_settings()))


class Pilot:
    """Modes, reflexes and behaviours for every commander. The sensor calls tick() after each reading.

    sensor:   the Sensor (for commander state, the window of each commander, and the event feed)
    keys_for: makes the Keys for a commander (tests pass RecordingKeys)"""

    def __init__(self, sensor, keys_for: Callable[[str], Keys] | None = None):
        self.sensor = sensor
        self.binds = Binds()
        self.keys: dict[str, Keys] = {}
        self.reflexes: dict[str, list[Reflex]] = {}
        self.running: dict[str, dict] = {}       # cmdr -> {name, thread, cancel, started}
        self.keys_for = keys_for or self._real_keys
        self.lock = threading.RLock()
        self._u = ctypes.WinDLL("user32") if os.name == "nt" else None
        self._esc_seen = 0.0
        self.decisions: dict[str, list[dict]] = {}

    # settings --------------------------------------------------------------
    def mode(self, cmdr: str) -> str:
        m = (_load_settings().get("pilot_modes") or {}).get(cmdr, "watch")
        return m if m in MODES else "watch"

    def may_focus(self, cmdr: str) -> bool:
        return bool((_load_settings().get("pilot_focus") or {}).get(cmdr))

    def rule_on(self, name: str) -> bool:
        return (_load_settings().get("reflex_rules") or {}).get(name, True) is not False

    def set_mode(self, cmdr: str, mode: str, focus: bool | None = None) -> dict:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        s = _fresh_settings()
        s.setdefault("pilot_modes", {})[cmdr] = mode
        if focus is not None:
            s.setdefault("pilot_focus", {})[cmdr] = bool(focus)
        _save_settings(s)
        if mode != "fly":
            self.cancel(cmdr, "mode changed to " + mode)
        if mode == "watch":
            k = self.keys.get(cmdr)
            if k:
                k.release_all()
        self.sensor._emit(cmdr, "pilot", f"mode {mode}" + ("" if focus is None else f", may bring to front: {'yes' if focus else 'no'}"), {})
        return self.info(cmdr)

    def set_rule(self, name: str, on: bool) -> dict:
        if name not in {r.name for r in REFLEXES}:
            raise ValueError(f"no reflex {name!r}")
        s = _fresh_settings()
        s.setdefault("reflex_rules", {})[name] = bool(on)
        _save_settings(s)
        return self.info(None)

    # keys ------------------------------------------------------------------
    def _real_keys(self, cmdr: str) -> Keys:
        return Keys(self.binds, hwnd=lambda: self.sensor.window_of(cmdr), may_focus=lambda: self.may_focus(cmdr),
                    log=lambda s: self.sensor._emit(cmdr, "key", s, {}))

    def _keys(self, cmdr: str) -> Keys:
        if cmdr not in self.keys:
            self.keys[cmdr] = self.keys_for(cmdr)
        return self.keys[cmdr]

    # reflexes --------------------------------------------------------------
    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        self._check_esc(now)
        for name, c in list(self.sensor.cmdrs.items()):
            if self.mode(name) == "watch":
                continue
            rs = self.reflexes.setdefault(name, [r() for r in REFLEXES])
            keys = self._keys(name)
            for r in rs:
                if not self.rule_on(r.name):
                    continue
                try:
                    r.step(c, keys, now, lambda t, n=name, rn=r.name: self.sensor._emit(n, "reflex", t, {"rule": rn}))
                except NotInFront:
                    pass   # reflexes never bring the window forward: they act when the game is in front
                except Exception as e:
                    self.sensor._emit(name, "reflex", f"{r.name} failed: {type(e).__name__}: {e}", {"rule": r.name})

    def _check_esc(self, now: float) -> None:
        """Esc pressed by the player stops a running behaviour. Only the Esc key's state is read."""
        if not self._u or not self.running:
            return
        if self._u.GetAsyncKeyState(0x1B) & 0x8000:
            if now - self._esc_seen > 1.0:
                for cmdr in list(self.running):   # only the game the Esc went to (the one in front)
                    if self._keys(cmdr).in_front():
                        self.cancel(cmdr, "Esc pressed")
            self._esc_seen = now

    # behaviours ------------------------------------------------------------
    def order(self, cmdr: str, name: str, args: dict | None = None) -> dict:
        if name == "stop":
            self.cancel(cmdr, "stop ordered")
            if self.mode(cmdr) != "fly":   # outside fly mode Stop only cancels: no key is sent
                return self.info(cmdr)
        elif self.mode(cmdr) != "fly":
            raise ValueError(f"{cmdr} is in {self.mode(cmdr)} mode: switch to fly to give orders")
        if name not in BEHAVIOURS:
            raise ValueError(f"no behaviour {name!r}; have {sorted(BEHAVIOURS)}")
        if cmdr not in self.sensor.cmdrs:
            raise ValueError(f"no commander {cmdr!r}")
        with self.lock:
            if cmdr in self.running and name != "stop":
                raise ValueError(f"{cmdr} is already flying {self.running[cmdr]['name']}: stop it first")
            cancel = threading.Event()
            b = BEHAVIOURS[name](args or {})
            ctx = _Ctx(self, cmdr, cancel)
            th = threading.Thread(target=self._run, args=(cmdr, b, ctx), daemon=True, name=f"ed-pilot-{name}")
            self.running[cmdr] = {"name": name, "thread": th, "cancel": cancel, "started": time.time(), "args": args or {}}
            th.start()
        self.sensor._emit(cmdr, "order", f"{name} {json.dumps(args or {})}" if args else name, {})
        return self.info(cmdr)

    def _run(self, cmdr: str, b: Behaviour, ctx: "_Ctx") -> None:
        result, ok = "", False
        try:
            result = b.run(ctx)
            ok = True
        except Stop as e:
            result = f"stopped: {e}"
        except NotInFront as e:
            result = f"stopped: {e}"
        except Exception as e:
            result = f"failed: {type(e).__name__}: {e}"
        finally:
            try:
                ctx.keys.release_all()
            except Exception:
                pass
            with self.lock:
                if self.running.get(cmdr, {}).get("thread") is threading.current_thread():
                    del self.running[cmdr]
        self.sensor._emit(cmdr, "order_done", f"{b.name}: {result}", {"ok": ok})

    def cancel(self, cmdr: str, why: str) -> None:
        r = self.running.get(cmdr)
        if r:
            r["cancel"].set()
            r["why"] = why

    def decide(self, cmdr: str, choice: str, why: str) -> dict:
        """An agent's decision, shown in the Pilot tab and recorded with the flight."""
        choice, why = " ".join(str(choice).split())[:400], " ".join(str(why).split())[:800]
        if not choice:
            raise ValueError("a decision needs a choice")
        d = {"t": time.time(), "choice": choice, "why": why}
        lst = self.decisions.setdefault(cmdr, [])
        lst.append(d)
        del lst[:-40]
        self.sensor._emit(cmdr, "decision", f"{choice}. Why: {why}" if why else choice, {"choice": choice, "why": why})
        return {"ok": True}

    def info(self, cmdr: str | None) -> dict:
        s = _load_settings()
        out = {"rules": [{"name": r.name, "text": r.text, "on": self.rule_on(r.name)} for r in REFLEXES],
               "behaviours": sorted(BEHAVIOURS)}
        if cmdr:
            ag = getattr(self.sensor, "agent", None)
            out["goal"] = ag.info(cmdr) if ag else None
            out["decisions"] = list(reversed(self.decisions.get(cmdr, [])[-20:]))
            r = self.running.get(cmdr)
            out.update(mode=self.mode(cmdr), may_focus=bool((s.get("pilot_focus") or {}).get(cmdr)),
                       running=({"name": r["name"], "args": r["args"], "for_s": round(time.time() - r["started"])} if r else None),
                       window=self.sensor.window_of(cmdr), in_front=self._keys(cmdr).in_front() if self.sensor.window_of(cmdr) else False)
        return out


class _Ctx:
    def __init__(self, pilot: Pilot, cmdr: str, cancel: threading.Event):
        self.pilot, self.cmdr, self.cancel = pilot, cmdr, cancel
        self.keys = pilot._keys(cmdr)

    def c(self):
        return self.pilot.sensor.cmdrs[self.cmdr]

    def say(self, text: str) -> None:
        self.pilot.sensor._emit(self.cmdr, "pilot", text, {})

    def check(self) -> None:
        if self.cancel.is_set():
            raise Stop(self.pilot.running.get(self.cmdr, {}).get("why") or "cancelled")
        if self.pilot.mode(self.cmdr) != "fly":
            raise Stop("mode is no longer fly")

    def wait(self, s: float) -> None:
        if self.cancel.wait(s):
            self.check()
