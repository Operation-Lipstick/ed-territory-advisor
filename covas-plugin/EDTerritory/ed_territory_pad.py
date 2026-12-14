"""Pilot settings, and the virtual Xbox pad the pilot can turn the ship with.

The setting lives in the pilot's own data folder (%LOCALAPPDATA%\\EDPilot\\settings.json, or ED_PILOT_DATA),
so the ed-pilot scripts read the same file: edkey.ps1 sends turn actions to the pad when pad_turning is on
and the pad server (skills/ed-pilot/scripts/edpad_server.py) answers.

Turning the setting on adds three stick axes to the binds file (yaw right stick X, pitch left stick Y,
roll left stick X), after a backup, and starts the pad server. Off takes those three binds out again.
Elite reads binds only when it starts, and ignores the whole custom file when a bound device is missing,
so the pad has to be plugged in (server running) before Elite starts while the setting is on.
"""
from __future__ import annotations

import json
import os
import sys
import re
import shutil
import socket
import subprocess
import time
from typing import Any

PORT = 47799
AXES = {"YawAxisRaw": "Pad_RStickX", "PitchAxisRaw": "Pad_LStickY", "RollAxisRaw": "Pad_LStickX"}
_installed_cache: dict[str, Any] = {}


def _data_dir() -> str:
    return os.environ.get("ED_PILOT_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "EDPilot")


def settings_path() -> str:
    return os.path.join(_data_dir(), "settings.json")


def get_settings() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(s: dict) -> None:
    os.makedirs(_data_dir(), exist_ok=True)
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, settings_path())


def binds_path() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Frontier Developments", "Elite Dangerous",
                        "Options", "Bindings", "Custom.4.2.binds")


def server_script() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude", "skills", "ed-pilot", "scripts", "edpad_server.py")


def _driver_installed() -> bool:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\ViGEmBus"))
        return True
    except OSError:
        return False


def _clean_env() -> dict:
    """The environment for a child Python. COVAS:NEXT runs plugins in its own bundled Python, whose PYTHON*
    and bundler variables point a child interpreter at the wrong library, so they are left out."""
    return {k: v for k, v in os.environ.items()
            if not (k.upper().startswith(("PYTHON", "_MEI", "_PYI", "PYI_")) or k.upper() == "TCL_LIBRARY"
                    or k.upper() == "TK_LIBRARY")}


def _python314() -> list[str]:
    """How to start Python 3.14: the app's own (the Windows installer ships 3.14), else its python.exe from the
    registry, else the py launcher."""
    if sys.version_info[:2] == (3, 14):
        own = os.path.join(os.path.dirname(sys.executable), "python.exe")
        if os.path.isfile(own):
            return [own]
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Python\PythonCore\3.14\InstallPath") as k:
                    exe = winreg.QueryValueEx(k, "ExecutablePath")[0]
            except OSError:
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Python\PythonCore\3.14\InstallPath") as k:
                        exe = os.path.join(winreg.QueryValueEx(k, "")[0], "python.exe")
                except OSError:
                    continue
            if exe and os.path.isfile(exe):
                return [exe]
    except ImportError:
        pass
    return ["py", "-3.14"]


def _python_ok() -> bool:
    """Python 3.14 can import vgamepad. A yes is kept for the run; a no is checked again next time.
    The result is written to pad_check.json in the pilot's data folder, to see why from outside COVAS:NEXT."""
    if _installed_cache.get("py"):
        return True
    cmd = _python314() + ["-c", "import vgamepad"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=_clean_env(),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _installed_cache["py"] = r.returncode == 0
        _installed_cache["why"] = "" if r.returncode == 0 else ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:200]
    except (OSError, subprocess.SubprocessError) as e:
        _installed_cache["py"] = False
        _installed_cache["why"] = f"{type(e).__name__}: {e}"[:200]
    try:
        os.makedirs(_data_dir(), exist_ok=True)
        with open(os.path.join(_data_dir(), "pad_check.json"), "w", encoding="utf-8") as f:
            json.dump({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "cmd": cmd, "ok": _installed_cache["py"],
                       "why": _installed_cache["why"], "driver": _driver_installed(),
                       "server_script": server_script(), "script_found": os.path.isfile(server_script()),
                       "env_names": sorted(k for k in os.environ if k.upper().startswith(("PYTHON", "_MEI", "_PYI", "PYI_")))},
                      f, indent=1)
    except OSError:
        pass
    return _installed_cache["py"]


def _send(line: str, timeout: float = 0.5) -> str | None:
    """One command to the pad server, after the key it wrote to pad_token.txt (see edpad_server.py)."""
    try:
        with open(os.path.join(_data_dir(), "pad_token.txt"), encoding="ascii") as fh:
            tok = fh.read().strip()
    except OSError:
        return None
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=timeout) as s:
            s.sendall(f"auth {tok}\n{line}\n".encode("ascii"))
            return s.makefile("r", encoding="ascii").readline().strip()
    except OSError:
        return None


def running() -> bool:
    return _send("ping") == "pong"


def start() -> bool:
    if running():
        return True
    if not os.path.isfile(server_script()):
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen(_python314() + [server_script()], creationflags=flags, close_fds=True, env=_clean_env(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    for _ in range(20):
        time.sleep(0.25)
        if running():
            return True
    return False


def _elite_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq EliteDangerous64.exe", "/NH"], capture_output=True,
                             text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "EliteDangerous64" in out
    except (OSError, subprocess.SubprocessError):
        return False


def binds_state() -> dict:
    """Which of the three pad axes are bound in the binds file now."""
    try:
        with open(binds_path(), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {"found": False, "bound": []}
    bound = [a for a, k in AXES.items()
             if re.search(rf"<{a}>\s*<Binding Device=\"GamePad\" Key=\"{k}\"", text)]
    return {"found": True, "bound": bound}


def set_binds(on: bool) -> dict:
    """Add (on) or take out (off) the three stick axes. Backs the file up first; changes nothing else."""
    p = binds_path()
    try:
        # newline="" keeps the file's own line endings (Elite writes CRLF) when it is written back.
        with open(p, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError as e:
        return {"ok": False, "error": f"binds file not readable: {e}"}
    new = text
    for a, k in AXES.items():
        m = re.search(rf"(<{a}>\s*)<Binding Device=\"([^\"]*)\" Key=\"([^\"]*)\" />", new)
        if not m:
            return {"ok": False, "error": f"{a} not in the binds file"}
        dev, key = m.group(2), m.group(3)
        if on:
            if dev not in ("{NoDevice}", "GamePad"):
                return {"ok": False, "error": f"{a} is already bound to {dev} {key}; left alone"}
            rep = f'<Binding Device="GamePad" Key="{k}" />'
        else:
            if dev != "GamePad":
                continue
            rep = '<Binding Device="{NoDevice}" Key="" />'
        new = new[:m.start()] + m.group(1) + rep + new[m.end():]
    if new == text:
        return {"ok": True, "changed": False}
    backup = f"{p}.bak-pad-{time.strftime('%Y%m%d-%H%M%S')}"
    n = 1
    while os.path.exists(backup):
        n += 1
        backup = f"{p}.bak-pad-{time.strftime('%Y%m%d-%H%M%S')}-{n}"
    shutil.copy2(p, backup)
    with open(p + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(new)
    os.replace(p + ".tmp", p)
    return {"ok": True, "changed": True, "backup": os.path.basename(backup)}


def _missing_pad_logged() -> bool:
    try:
        with open(os.path.join(os.path.dirname(binds_path()), "BindingLoadingErrors.log"), encoding="utf-8",
                  errors="replace") as f:
            return "Missing devices: GamePad" in f.read()
    except OSError:
        return False


def status() -> dict:
    s = get_settings()
    drv = _driver_installed()
    py_ok = _python_ok()
    return {
        "pad_turning": bool(s.get("pad_turning")),
        "installed": drv and py_ok and os.path.isfile(server_script()),
        "driver": drv,
        "python": py_ok,
        "python_error": _installed_cache.get("why", ""),
        "server_script": os.path.isfile(server_script()),
        "running": running(),
        "binds": binds_state()["bound"],
        "elite_running": _elite_running(),
        "missing_pad_logged": _missing_pad_logged(),
    }


def set_pad_turning(on: bool) -> dict:
    st = status()
    if on and not st["installed"]:
        why = ("the ViGEmBus driver is missing" if not st["driver"] else "the ed-pilot skill has no pad server"
               if not st["server_script"] else f"Python 3.14 could not load vgamepad ({st.get('python_error') or 'no reason given'})")
        return dict(st, ok=False, error=f"The virtual pad is not installed: {why}.")
    b = set_binds(on)
    if not b.get("ok"):
        return dict(st, ok=False, error=b.get("error"))
    s = get_settings()
    s["pad_turning"] = bool(on)
    _save_settings(s)
    started = start() if on else None
    out = dict(status(), ok=True, binds_changed=b.get("changed"), backup=b.get("backup"))
    if on and not started:
        out["error"] = "The pad server did not start."
    if b.get("changed") and out["elite_running"]:
        out["note"] = ("Restart Elite to load the change, with the pad running first. Changing binds in the game's "
                       "options before then writes over it.")
    return out


def autostart() -> None:
    """Plug the pad in when the plugin loads, so it is there before Elite starts."""
    try:
        _python_ok()   # writes pad_check.json, so a failed check can be read from outside
        if get_settings().get("pad_turning") and _driver_installed():
            start()
    except Exception:  # noqa: BLE001
        pass
