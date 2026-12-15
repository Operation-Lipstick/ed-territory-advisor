"""Controls: one action list for the dashboard's control boards, voice (later) and Claude, with safety gates.

Step 2 of the stand-alone plan (docs/STANDALONE-PLAN.md), 2026-12-13. Builds on the pilot's hands
(ed_territory_act.py): the same scan-code SendInput, the same rule that keys go only to that commander's own game
window and only while it is in front. What this adds:

  binds      the binds of every context. StartPreset.4.start names a preset per line (general, ship, SRV, on foot);
             each is read from the Bindings folder, else from the game's ControlSchemes folder. Keyboard and mouse
             binds, with modifiers; reloaded when a file changes
  actions    the list below, grouped into boards (Flight, Combat, Maps and travel, SRV, On foot). Each knows its
             bind names, hold time, the Status.json flag that shows it is on, and its gates
  gates      refusals read from the live Status.json: no jump while docked, landed, mass locked, charging, in
             cooldown, or with hardpoints, gear or scoop out; no boost in supercruise or during a charge; no gear in
             supercruise; ship buttons only in the ship, SRV buttons only in the SRV, on-foot buttons only on foot;
             nothing at all without a recent Status.json
  press      the player's own press from a board: brings that commander's game to the front (the player asked),
             refuses if that fails, sends the keys, then waits up to 2 s for Status.json to show the change
  check      every action on the boards: its key, missing binds, and two actions on one key in the same context

Firing weapons is not on any board, on purpose.

From a shell (reads files only, sends nothing):
  python ed_territory_controls.py            the binds check
  python ed_territory_controls.py --list     every action and its key
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import sys
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable

import ed_territory_act as act

GROUPS = [("flight", "Flight"), ("combat", "Combat"), ("travel", "Maps and travel"), ("srv", "SRV"), ("foot", "On foot")]
CONTEXT = {"flight": "ship", "combat": "ship", "travel": "ship", "srv": "srv", "foot": "foot"}
START_LINE = {"general": 0, "ship": 1, "srv": 2, "foot": 3}   # StartPreset.4.start, one preset name per line

# id, label, group, bind names (the first one bound wins), hold ms, lit flag, gates
# lit: a Status.json flag name (Flags, or Flags2 with "2:") that is on while the thing is on
ACTIONS: list[dict[str, Any]] = [
    # flight
    {"id": "gear", "label": "Landing gear", "group": "flight", "binds": ["LandingGearToggle"], "lit": "gear_down",
     "gates": ["ship", "not_supercruise", "not_docked"]},
    {"id": "hardpoints", "label": "Hardpoints", "group": "flight", "binds": ["DeployHardpointToggle"],
     "lit": "hardpoints_out", "gates": ["ship", "not_docked"]},
    {"id": "scoop", "label": "Cargo scoop", "group": "flight", "binds": ["ToggleCargoScoop"], "lit": "cargo_scoop_out",
     "gates": ["ship", "not_docked"]},
    {"id": "lights", "label": "Lights", "group": "flight", "binds": ["ShipSpotLightToggle"], "lit": "lights_on",
     "gates": ["ship"]},
    {"id": "night_vision", "label": "Night vision", "group": "flight", "binds": ["NightVisionToggle"],
     "lit": "night_vision", "gates": ["ship"]},
    {"id": "flight_assist", "label": "Flight assist off", "group": "flight", "binds": ["ToggleFlightAssist"],
     "lit": "flight_assist_off", "gates": ["ship", "not_docked"]},
    {"id": "silent", "label": "Silent running", "group": "flight", "binds": ["ToggleButtonUpInput"],
     "lit": "silent_running", "gates": ["ship", "not_docked"]},
    {"id": "hud_mode", "label": "Analysis mode", "group": "flight", "binds": ["PlayerHUDModeToggle"],
     "lit": "analysis_mode", "gates": ["ship"]},
    {"id": "throttle_zero", "label": "Throttle zero", "group": "flight", "binds": ["SetSpeedZero"],
     "gates": ["ship", "not_docked"]},
    {"id": "throttle_up", "label": "Throttle up", "group": "flight", "binds": ["ForwardKey"],
     "gates": ["ship", "not_docked"]},
    {"id": "throttle_down", "label": "Throttle down", "group": "flight", "binds": ["BackwardKey"],
     "gates": ["ship", "not_docked"]},
    {"id": "boost", "label": "Boost", "group": "flight", "binds": ["UseBoostJuice"], "gates": ["ship", "boost"]},
    {"id": "pips_eng", "label": "Pip to engines", "group": "flight", "binds": ["IncreaseEnginesPower"], "gates": ["ship"]},
    {"id": "pips_sys", "label": "Pip to systems", "group": "flight", "binds": ["IncreaseSystemsPower"], "gates": ["ship"]},
    {"id": "pips_wep", "label": "Pip to weapons", "group": "flight", "binds": ["IncreaseWeaponsPower"], "gates": ["ship"]},
    {"id": "pips_reset", "label": "Balance pips", "group": "flight", "binds": ["ResetPowerDistribution"], "gates": ["ship"]},
    # combat (no fire buttons, on purpose)
    {"id": "target_ahead", "label": "Target ahead", "group": "combat", "binds": ["SelectTarget"], "gates": ["ship"]},
    {"id": "highest_threat", "label": "Highest threat", "group": "combat", "binds": ["SelectHighestThreat"],
     "gates": ["ship"]},
    {"id": "next_hostile", "label": "Next hostile", "group": "combat", "binds": ["CycleNextHostileTarget"],
     "gates": ["ship"]},
    {"id": "next_subsystem", "label": "Next subsystem", "group": "combat", "binds": ["CycleNextSubsystem"],
     "gates": ["ship"]},
    {"id": "fire_group", "label": "Next fire group", "group": "combat", "binds": ["CycleFireGroupNext"], "gates": ["ship"]},
    {"id": "heat_sink", "label": "Heat sink", "group": "combat", "binds": ["DeployHeatSink"],
     "gates": ["ship", "not_docked"]},
    {"id": "chaff", "label": "Chaff", "group": "combat", "binds": ["FireChaffLauncher"], "gates": ["ship", "not_docked"]},
    {"id": "shield_cell", "label": "Shield cell", "group": "combat", "binds": ["UseShieldCell"],
     "gates": ["ship", "not_docked"]},
    {"id": "ecm", "label": "ECM", "group": "combat", "binds": ["ChargeECM"], "hold_ms": 1500,
     "gates": ["ship", "not_docked"]},
    # maps and travel
    {"id": "galaxy_map", "label": "Galaxy map", "group": "travel", "binds": ["GalaxyMapOpen"], "gates": ["ship"]},
    {"id": "system_map", "label": "System map", "group": "travel", "binds": ["SystemMapOpen"], "gates": ["ship"]},
    {"id": "next_route", "label": "Target next jump", "group": "travel", "binds": ["TargetNextRouteSystem"],
     "gates": ["ship"]},
    {"id": "jump", "label": "Jump", "group": "travel", "binds": ["HyperSuperCombination"], "gates": ["ship", "jump"]},
    {"id": "supercruise", "label": "Supercruise", "group": "travel", "binds": ["Supercruise"], "gates": ["ship", "jump"]},
    {"id": "fss", "label": "Full spectrum scanner", "group": "travel", "binds": ["ExplorationFSSEnter"],
     "gates": ["ship", "supercruise"]},
    {"id": "left_panel", "label": "Left panel", "group": "travel", "binds": ["FocusLeftPanel"], "gates": ["ship"]},
    {"id": "right_panel", "label": "Right panel", "group": "travel", "binds": ["FocusRightPanel"], "gates": ["ship"]},
    {"id": "comms_panel", "label": "Comms panel", "group": "travel", "binds": ["FocusCommsPanel"], "gates": ["ship"]},
    {"id": "ui_back", "label": "Back", "group": "travel", "binds": ["UI_Back"], "gates": ["live"]},
    # SRV
    {"id": "srv_drive_assist", "label": "Drive assist", "group": "srv", "binds": ["ToggleDriveAssist"],
     "lit": "srv_drive_assist", "gates": ["srv"]},
    {"id": "srv_handbrake", "label": "Handbrake", "group": "srv", "binds": ["AutoBreakBuggyButton"],
     "lit": "srv_handbrake", "gates": ["srv"]},
    {"id": "srv_lights", "label": "Lights", "group": "srv", "binds": ["HeadlightsBuggyButton"], "lit": "lights_on",
     "gates": ["srv"]},
    {"id": "srv_turret", "label": "Turret view", "group": "srv", "binds": ["ToggleBuggyTurretButton"],
     "lit": "srv_turret_view", "gates": ["srv"]},
    {"id": "srv_recall", "label": "Recall or dismiss ship", "group": "srv", "binds": ["RecallDismissShip"],
     "gates": ["srv"]},
    {"id": "srv_cargo_scoop", "label": "Cargo scoop", "group": "srv", "binds": ["ToggleCargoScoop_Buggy"],
     "lit": "cargo_scoop_out", "gates": ["srv"]},
    # on foot
    {"id": "foot_flashlight", "label": "Flashlight", "group": "foot", "binds": ["HumanoidToggleFlashlightButton"],
     "lit": "lights_on", "gates": ["foot"]},
    {"id": "foot_night_vision", "label": "Night vision", "group": "foot", "binds": ["HumanoidToggleNightVisionButton"],
     "lit": "night_vision", "gates": ["foot"]},
    {"id": "foot_shields", "label": "Shields", "group": "foot", "binds": ["HumanoidToggleShieldsButton"],
     "gates": ["foot"]},
    {"id": "foot_primary", "label": "Primary weapon", "group": "foot", "binds": ["HumanoidSelectPrimaryWeaponButton"],
     "gates": ["foot"]},
    {"id": "foot_secondary", "label": "Secondary weapon", "group": "foot",
     "binds": ["HumanoidSelectSecondaryWeaponButton"], "gates": ["foot"]},
    {"id": "foot_holster", "label": "Holster", "group": "foot", "binds": ["HumanoidHideWeaponButton"], "gates": ["foot"]},
    {"id": "foot_medkit", "label": "Medkit", "group": "foot", "binds": ["HumanoidHealthPack"], "gates": ["foot"]},
    {"id": "foot_battery", "label": "Energy cell", "group": "foot", "binds": ["HumanoidBattery"], "gates": ["foot"]},
]
BY_ID = {a["id"]: a for a in ACTIONS}
STATUS_FRESH_S = 30.0
CONFIRM_S = 2.0

MOUSE = {"mouse_1": (0x0002, 0x0004, 0), "mouse_2": (0x0008, 0x0010, 0), "mouse_3": (0x0020, 0x0040, 0),
         "mouse_4": (0x0080, 0x0100, 1), "mouse_5": (0x0080, 0x0100, 2)}
NICE = {"ctrl": "Left Ctrl", "rctrl": "Right Ctrl", "shift": "Left Shift", "rshift": "Right Shift", "alt": "Left Alt",
        "ralt": "Right Alt", "grave": "`", "comma": ",", "period": ".", "slash": "/", "semicolon": ";",
        "apostrophe": "'", "minus": "-", "equals": "=", "leftbracket": "[", "rightbracket": "]", "backslash": "\\",
        "mouse_1": "Left mouse", "mouse_2": "Right mouse", "mouse_3": "Middle mouse", "mouse_4": "Mouse 4",
        "mouse_5": "Mouse 5", "enter": "Enter", "space": "Space", "escape": "Esc", "backspace": "Backspace",
        "tab": "Tab", "up": "Up", "down": "Down", "left": "Left", "right": "Right"}


def key_label(names: list[str]) -> str:
    return " + ".join(NICE.get(n, n.replace("numpad_", "Numpad ").upper() if len(n) <= 3 or n.startswith("numpad")
                               else n.title()) for n in names)


# ---------------------------------------------------------------------- binds ---

def game_dirs() -> list[str]:
    """Where the game's built-in ControlSchemes may be: ED_GAME_DIR, the running game's folder, common installs."""
    out = []
    env = os.environ.get("ED_GAME_DIR")
    if env:
        out.append(env)
    try:
        import subprocess
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Select-Object -First 1).Path"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        p = (r.stdout or "").strip()
        if p:
            out.append(os.path.dirname(p))
    except Exception:
        pass
    for root in (r"C:\Program Files (x86)\Steam", r"D:\Steam", r"D:\SteamLibrary", r"E:\SteamLibrary",
                 r"C:\Program Files\Epic Games", r"D:\Epic Games"):
        out += glob.glob(os.path.join(root, "steamapps", "common", "Elite Dangerous", "Products", "elite-dangerous-odyssey-64"))
        out += glob.glob(os.path.join(root, "EliteDangerous", "Products", "elite-dangerous-odyssey-64"))
    return out


class BindSet:
    """Binds per context, from the start file's presets. Files are re-read when their modified time changes."""

    def __init__(self, folder: str | None = None, game_dir_list: Callable[[], list[str]] = game_dirs):
        self.folder = folder or act.binds_dir()
        self._game_dirs = game_dir_list
        self._gd: list[str] | None = None
        self.files: dict[str, tuple[str, float, ET.Element]] = {}   # path -> (path, mtime, root)
        self.presets: list[str] = []
        self.checked = 0.0

    def _preset_file(self, preset: str) -> str | None:
        own = sorted(glob.glob(os.path.join(self.folder, f"{preset}.*.binds")), reverse=True)
        if own:
            return own[0]
        own = glob.glob(os.path.join(self.folder, f"{preset}.binds"))
        if own:
            return own[0]
        if self._gd is None:
            self._gd = self._game_dirs()
        for d in self._gd:
            p = os.path.join(d, "ControlSchemes", f"{preset}.binds")
            if os.path.exists(p):
                return p
        return None

    def _root(self, path: str) -> ET.Element:
        m = os.path.getmtime(path)
        hit = self.files.get(path)
        if not hit or hit[1] != m:
            hit = (path, m, ET.parse(path).getroot())
            self.files[path] = hit
        return hit[2]

    def _start(self) -> list[str]:
        starts = sorted(glob.glob(os.path.join(self.folder, "StartPreset*.start")), key=os.path.getmtime, reverse=True)
        if not starts:
            raise FileNotFoundError(f"no StartPreset file in {self.folder}")
        with open(starts[0], encoding="utf-8-sig") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        self.presets = lines
        return lines

    def file_for(self, context: str) -> str | None:
        lines = self._start()
        i = START_LINE.get(context, 1)
        preset = lines[i] if i < len(lines) else (lines[0] if lines else "")
        return self._preset_file(preset) if preset else None

    def binds(self, context: str, action: str) -> list[dict]:
        """Every bind of the action in that context's file: [{device, keys: [mods..., main], slot}]. Empty if none."""
        path = self.file_for(context)
        if not path:
            raise FileNotFoundError(f"no binds file for the {context} preset")
        node = self._root(path).find(action)
        if node is None:
            return []
        out = []
        for slot in ("Primary", "Secondary"):
            b = node.find(slot)
            if b is None or not b.get("Key") or b.get("Device") in (None, "{NoDevice}"):
                continue
            mods = [act._key_name(m.get("Key", "")) for m in b.findall("Modifier")]
            out.append({"device": b.get("Device"), "keys": mods + [act._key_name(b.get("Key"))], "slot": slot})
        return out

    def in_file(self, context: str, action: str) -> bool:
        path = self.file_for(context)
        return bool(path) and self._root(path).find(action) is not None

    def usable(self, context: str, names: list[str]) -> tuple[str | None, dict | None]:
        """The first bind name with a keyboard or mouse bind we can send, and that bind."""
        for n in names:
            for b in self.binds(context, n):
                if b["device"] == "Keyboard" and all(_sendable(k) for k in b["keys"]):
                    return n, b
                if b["device"] == "Mouse" and b["keys"][-1] in MOUSE and all(_sendable(k) for k in b["keys"][:-1]):
                    return n, b
        return None, None


def _sendable(k: str) -> bool:
    return k in act.SCAN or k in act.EXTENDED


# ---------------------------------------------------------------------- gates ---

def _f(c) -> set:
    return set(getattr(c, "flags", []) or [])


def _f2(c) -> set:
    return set(getattr(c, "flags2", []) or [])


def where(c) -> str:
    f, f2 = _f(c), _f2(c)
    if "on_foot" in f2:
        return "foot"
    if "in_srv" in f:
        return "srv"
    return "ship"


def gate(c, name: str) -> str | None:
    """None when allowed, else the reason, in plain words."""
    f = _f(c)
    if name == "live":
        age = time.time() - float(getattr(c, "status_seen", 0) or 0)
        return None if age < STATUS_FRESH_S else "no live Status.json from the game"
    if name in ("ship", "srv", "foot"):
        w = where(c)
        if w != name:
            return {"ship": "you are not in the ship", "srv": "you are not in the SRV", "foot": "you are not on foot"}[name] + \
                {"ship": "", "srv": " (in the SRV)", "foot": " (on foot)"}[w]
        if name == "ship" and "in_fighter" in f:
            return "you are flying a fighter"
        return None
    if name == "not_docked":
        return "docked" if "docked" in f else "landed" if "landed" in f else None
    if name == "not_supercruise":
        return "in supercruise" if "supercruise" in f else None
    if name == "supercruise":
        return None if "supercruise" in f else "only in supercruise"
    if name == "boost":
        if "supercruise" in f:
            return "no boost in supercruise (it can trigger Supercruise Overcharge)"
        return None if act.boost_ok(c) else "no boost while docked, landed, jumping or charging"
    if name == "jump":
        for flag, why in (("docked", "docked"), ("landed", "landed"), ("fsd_jump", "already jumping"),
                          ("fsd_charging", "the drive is already charging (another press would cancel it)"),
                          ("fsd_cooldown", "the drive is cooling down"), ("mass_locked", "mass locked"),
                          ("hardpoints_out", "retract the hardpoints first"), ("gear_down", "raise the landing gear first"),
                          ("cargo_scoop_out", "close the cargo scoop first")):
            if flag in f:
                return why
        return None
    return None


def lit(c, flag: str | None) -> bool | None:
    if not flag:
        return None
    return flag in _f(c) or flag in _f2(c)


# ---------------------------------------------------------------------- input ---

class Sender:
    """Brings one commander's window to the front and sends scan codes or mouse buttons. One press at a time."""

    lock = threading.Lock()

    def __init__(self):
        self._u = ctypes.WinDLL("user32", use_last_error=True) if os.name == "nt" else None
        if self._u:
            self._u.GetForegroundWindow.restype = wt.HWND
            self._u.SetForegroundWindow.argtypes = [wt.HWND]
            self._u.IsIconic.argtypes = [wt.HWND]
            self._u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
            self._u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
            self._u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]

    def front(self) -> int:
        return int(self._u.GetForegroundWindow() or 0) if self._u else 0

    def focus(self, hwnd: int) -> bool:
        """Windows only lets a process bring a window forward in some cases. Try plainly, then after a harmless
        Alt tap (counts as input from this process), then by joining the input of the window in front."""
        u = self._u
        if not u or not hwnd:
            return False
        if self.front() == hwnd:
            return True
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)   # SW_RESTORE
        u.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        if self.front() == hwnd:
            return True
        self._raw(0x38, False, False)   # Alt down, up
        self._raw(0x38, False, True)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        if self.front() == hwnd:
            return True
        fg = self.front()
        me = ctypes.windll.kernel32.GetCurrentThreadId()
        other = u.GetWindowThreadProcessId(fg, None) if fg else 0
        if other:
            u.AttachThreadInput(me, other, True)
            u.SetForegroundWindow(hwnd)
            u.AttachThreadInput(me, other, False)
            time.sleep(0.15)
        return self.front() == hwnd

    def _raw(self, scan: int, ext: bool, up: bool) -> None:
        i = act._INPUT()
        i.type = 1
        i.u.ki = act._KI(0, scan, 0x0008 | (0x0001 if ext else 0) | (0x0002 if up else 0), 0, 0)
        self._u.SendInput(1, ctypes.byref(i), ctypes.sizeof(act._INPUT))

    def _mouse(self, name: str, up: bool) -> None:
        down_f, up_f, data = MOUSE[name]
        i = act._INPUT()
        i.type = 0
        i.u.mi = act._MI(0, 0, data, up_f if up else down_f, 0, 0)
        self._u.SendInput(1, ctypes.byref(i), ctypes.sizeof(act._INPUT))

    def send(self, bind: dict, hold_ms: int, hwnd: int) -> None:
        """Modifiers down, main key or button held, all up in reverse. Checks the window is in front first."""
        if self.front() != hwnd:
            raise act.NotInFront("the game window is not in front")
        keys = bind["keys"]
        mods, main = keys[:-1], keys[-1]
        for m in mods:
            self._raw(*act._code(m), False)
            time.sleep(0.04)
        try:
            if bind["device"] == "Mouse":
                self._mouse(main, False)
                time.sleep(max(0.03, hold_ms / 1000))
                self._mouse(main, True)
            else:
                code = act._code(main)
                self._raw(*code, False)
                time.sleep(max(0.03, hold_ms / 1000))
                self._raw(*code, True)
        finally:
            for m in reversed(mods):
                time.sleep(0.04)
                self._raw(*act._code(m), True)


class RecordingSender(Sender):
    """Sends nothing: records what would be sent. For tests."""

    def __init__(self, front_ok: bool = True):
        self._u = None
        self.front_ok = front_ok
        self.sent: list[tuple] = []
        self.hwnd_front = 0

    def front(self) -> int:
        return self.hwnd_front

    def focus(self, hwnd: int) -> bool:
        if self.front_ok:
            self.hwnd_front = hwnd
        return self.front_ok

    def send(self, bind: dict, hold_ms: int, hwnd: int) -> None:
        if self.front() != hwnd:
            raise act.NotInFront("the game window is not in front")
        self.sent.append((bind["device"], tuple(bind["keys"]), hold_ms))


# -------------------------------------------------------------------- controls ---

class Controls:
    """The boards, the presses and the binds check, for the sensor's commanders."""

    def __init__(self, sensor, binds: BindSet | None = None, sender: Sender | None = None):
        self.sensor = sensor
        self.binds = binds or BindSet()
        self.sender = sender or Sender()

    def _bind_info(self, a: dict) -> dict:
        ctx = CONTEXT[a["group"]]
        try:
            name, b = self.binds.usable(ctx, a["binds"])
        except (FileNotFoundError, ET.ParseError) as e:
            return {"key": None, "bound": False, "why": str(e)}
        if b:
            return {"key": key_label(b["keys"]), "bound": True, "bind_name": name, "device": b["device"]}
        try:
            other = next((x for n in a["binds"] for x in self.binds.binds(ctx, n)), None)
        except FileNotFoundError:
            other = None
        why = (f"bound to {other['device']} only" if other else "not bound")
        return {"key": None, "bound": False, "why": why}

    def boards(self, cmdr: str | None = None) -> dict:
        s = self.sensor
        with s.lock:
            pick = s._pick(cmdr) if hasattr(s, "_pick") else cmdr
            c = s.cmdrs.get(pick) if pick else None
        busy = None
        pilot = getattr(s, "pilot", None)
        if pilot and pick and pilot.running.get(pick):
            busy = pilot.running[pick]["name"]
        hwnd = s.window_of(pick) if pick else None
        groups = []
        for gid, glabel in GROUPS:
            rows = []
            for a in ACTIONS:
                if a["group"] != gid:
                    continue
                bi = self._bind_info(a)
                g = self._gates(c, a) if c else "no commander yet"
                rows.append({"id": a["id"], "label": a["label"], "key": bi.get("key"), "bound": bi["bound"],
                             "why_unbound": bi.get("why"), "lit": lit(c, a.get("lit")) if c else None,
                             "toggle": bool(a.get("lit")), "blocked": g})
            groups.append({"id": gid, "label": glabel, "actions": rows})
        return {"commander": pick, "where": where(c) if c else None, "window": bool(hwnd),
                "in_front": bool(hwnd) and self.sender.front() == hwnd, "busy": busy, "groups": groups}

    def _gates(self, c, a: dict) -> str | None:
        for gname in ["live"] + list(a.get("gates") or []):
            why = gate(c, gname)
            if why:
                return why
        return None

    def press(self, cmdr: str | None, action_id: str, by: str = "player") -> dict:
        """A press from a board (by="player") or from Claude (by="agent"). Returns {ok, text, confirmed}.
        A player's press may bring the game to the front: the player asked for it. Claude's press follows the
        pilot's rules instead: only in Fly mode, and it brings the game forward only when "may bring to front" is
        ticked for that commander; otherwise the game must already be in front."""
        a = BY_ID.get(action_id)
        if not a:
            raise ValueError(f"no control {action_id!r}")
        s = self.sensor
        with s.lock:
            pick = s._pick(cmdr) if hasattr(s, "_pick") else cmdr
            c = s.cmdrs.get(pick) if pick else None
            if not c:
                raise ValueError("no commander yet: start the game")
            why = self._gates(c, a)
            before = lit(c, a.get("lit"))
        if why:
            return self._done(pick, a, False, f"{a['label']}: not sent, {why}")
        pilot = getattr(s, "pilot", None)
        if pilot and pilot.running.get(pick):
            return self._done(pick, a, False, f"{a['label']}: not sent, the autopilot is flying "
                                              f"{pilot.running[pick]['name']} (stop it first)")
        name, b = self.binds.usable(CONTEXT[a["group"]], a["binds"])
        if not b:
            return self._done(pick, a, False, f"{a['label']}: not sent, {self._bind_info(a).get('why') or 'not bound'}")
        may_focus = True
        if by != "player":
            if not pilot or pilot.mode(pick) != "fly":
                return self._done(pick, a, False, f"{a['label']}: not sent, {pick} is not in Fly mode")
            may_focus = pilot.may_focus(pick)
        hwnd = s.window_of(pick)
        if not hwnd:
            return self._done(pick, a, False, f"{a['label']}: not sent, no game window found for {pick}")
        with Sender.lock:
            if not may_focus and self.sender.front() != hwnd:
                return self._done(pick, a, False, f"{a['label']}: not sent, the game is not in front "
                                                  f"(and may bring to front is off)")
            if not self.sender.focus(hwnd):
                return self._done(pick, a, False, f"{a['label']}: not sent, Windows would not bring the game to the front")
            try:
                self.sender.send(b, int(a.get("hold_ms") or 100), hwnd)
            except act.NotInFront as e:
                return self._done(pick, a, False, f"{a['label']}: not sent, {e}")
        sent = f"{a['label']} ({key_label(b['keys'])})"
        if before is None:
            return self._done(pick, a, True, f"{sent} sent", None)
        # proof from Status.json: the flag turns over within CONFIRM_S
        t0 = time.time()
        while time.time() - t0 < CONFIRM_S:
            with s.lock:
                now_lit = lit(s.cmdrs[pick], a.get("lit"))
            if now_lit != before:
                return self._done(pick, a, True, f"{sent}: now {'on' if now_lit else 'off'}", True)
            time.sleep(0.1)
        return self._done(pick, a, True, f"{sent} sent, but Status.json did not change in {CONFIRM_S:.0f} s", False)

    def _done(self, cmdr: str | None, a: dict, ok: bool, text: str, confirmed: bool | None = None) -> dict:
        if cmdr and hasattr(self.sensor, "_emit"):
            self.sensor._emit(cmdr, "control", text, {"control": a["id"], "ok": ok, "confirmed": confirmed})
        return {"ok": ok, "text": text, "confirmed": confirmed, "control": a["id"]}

    def check(self) -> dict:
        return check(self.binds)

    def ui_keys(self) -> dict:
        return ui_keys(self.binds)


# The game's own menu keys, so the dashboard can be moved around with the same keys as the game's menus.
UI_ACTIONS = ["UI_Up", "UI_Down", "UI_Left", "UI_Right", "UI_Select", "UI_Back",
              "CycleNextPanel", "CyclePreviousPanel", "CycleNextPage", "CyclePreviousPage"]


def ui_keys(binds: BindSet) -> dict:
    """{action: [{device, keys}]} for the menu actions, keyboard and game pad only (mouse buttons are left to the mouse)."""
    out: dict[str, Any] = {"keys": {}, "preset": ""}
    try:
        path = binds.file_for("general")
        out["preset"] = os.path.basename(path) if path else ""
        for a in UI_ACTIONS:
            out["keys"][a] = [{"device": b["device"], "keys": b["keys"]} for b in binds.binds("general", a)
                              if b["device"] != "Mouse"]
    except Exception as e:   # no binds folder or file: the page keeps its defaults
        out["error"] = str(e)
    return out


def check(binds: BindSet) -> dict:
    """Every board action's key, the missing ones, and two board actions on one key in the same context."""
    out: dict[str, Any] = {"presets": [], "missing": [], "clashes": [], "actions": []}
    try:
        lines = binds._start()
    except FileNotFoundError as e:
        return dict(out, error=str(e))
    for ctx in ("general", "ship", "srv", "foot"):
        i = START_LINE[ctx]
        try:
            f = binds.file_for(ctx)
        except FileNotFoundError:
            f = None
        out["presets"].append({"context": ctx, "preset": lines[i] if i < len(lines) else None, "file": f})
    seen: dict[tuple, list[str]] = {}
    for a in ACTIONS:
        ctx = CONTEXT[a["group"]]
        try:
            name, b = binds.usable(ctx, a["binds"])
            in_file = any(binds.in_file(ctx, n) for n in a["binds"])
        except (FileNotFoundError, ET.ParseError) as e:
            out["missing"].append({"id": a["id"], "label": a["label"], "group": a["group"], "why": str(e)})
            continue
        row = {"id": a["id"], "label": a["label"], "group": a["group"], "binds": a["binds"],
               "key": key_label(b["keys"]) if b else None}
        out["actions"].append(row)
        if not b:
            why = "not in the binds file" if not in_file else "not bound to the keyboard or mouse"
            out["missing"].append(dict(row, why=why))
            continue
        k = (ctx, b["device"], tuple(b["keys"]))
        seen.setdefault(k, []).append(a["label"])
    for (ctx, dev, keys), labels in seen.items():
        if len(labels) > 1:
            out["clashes"].append({"context": ctx, "key": key_label(list(keys)), "actions": labels})
    return out


def _main(argv: list[str]) -> int:
    b = BindSet()
    if "--list" in argv:
        for a in ACTIONS:
            n, bind = b.usable(CONTEXT[a["group"]], a["binds"])
            print(f"{a['group']:7} {a['label']:24} {key_label(bind['keys']) if bind else '(not bound)':22} {n or a['binds'][0]}")
        return 0
    print(json.dumps(check(b), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
