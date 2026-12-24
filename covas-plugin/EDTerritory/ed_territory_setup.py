"""The Setup page (stand-alone plan, Step 4): one row per part of the app, what state it is in and what to do next.

GET /api/setup returns {first_run, app, rows}; each row is {id, label, state, text, tab?, ...} with state one of
ok (working), todo (needed and not working), warn (works with a problem) or optional (off by choice, or not needed).
POST /api/setup takes {action}: journal_dir (path, empty for the default), advisor (on), advisor_model (model),
autostart (on), done. Nothing here downloads, installs or presses anything; a package the app lacks is named with the
command to install it, for the player to run.

setup.json in the data folder keeps {done, journal_dir}. The app applies journal_dir at start (ED_JOURNAL_DIR, which
the sensor and the readers already honour), so a changed folder takes effect after the app restarts.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import threading
import time
from typing import Any

FILE = "setup.json"
MODELS = [("", "Claude Code's default"), ("haiku", "Haiku (fastest, cheapest)"), ("sonnet", "Sonnet"), ("opus", "Opus")]
_claude_cache: dict[str, Any] = {"t": 0.0, "data": None, "running": False}


# ------------------------------------------------------------------ file ---
def load(data_dir: str) -> dict:
    try:
        with open(os.path.join(data_dir, FILE), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data_dir: str, d: dict) -> None:
    p = os.path.join(data_dir, FILE)
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=1)
    os.replace(p + ".tmp", p)


def apply_env(data_dir: str) -> str | None:
    """Called by the app before the sensor starts: a chosen journal folder becomes ED_JOURNAL_DIR."""
    j = load(data_dir).get("journal_dir")
    if isinstance(j, str) and j and os.path.isdir(j):
        os.environ["ED_JOURNAL_DIR"] = j
        return j
    return None


# ---------------------------------------------------------------- claude ---
def claude_status(wait: bool = False) -> dict | None:
    """Whether the claude command is there and signed in. `claude auth status` takes a second or two, so it runs in
    the background and is kept for a minute; None until the first answer (unless wait)."""
    c = _claude_cache
    if time.time() - c["t"] > 60 and not c["running"]:
        c["running"] = True
        t = threading.Thread(target=_claude_check, daemon=True, name="ed-setup-claude")
        t.start()
        if wait:
            t.join(30)
    return c["data"]


def _claude_check() -> None:
    import ed_territory_agent as tagent
    out: dict[str, Any] = {"found": False, "signed_in": False}
    try:
        exe = tagent._claude()
        if exe:
            out["found"] = True
            r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=25,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                j = json.loads(r.stdout or "{}")
                out["signed_in"] = bool(j.get("loggedIn"))
                out["method"] = j.get("authMethod")
            except ValueError:
                out["error"] = (r.stdout or r.stderr or "").strip()[:200]
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"[:200]
    _claude_cache.update(t=time.time(), data=out, running=False)


# ------------------------------------------------------------------ rows ---
def _ago(s: float) -> str:
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{round(s / 60)} minutes ago"
    if s < 2 * 86400:
        return f"{round(s / 3600)} hours ago"
    return f"{round(s / 86400)} days ago"


def _game_row(data_dir: str) -> dict:
    import ed_territory_core as core
    chosen = load(data_dir).get("journal_dir") or ""
    d = core.journal_dir()
    row = {"id": "game", "label": "Game folder", "path": d, "chosen": chosen,
           "default": os.path.join(os.path.expanduser("~"), "Saved Games", "Frontier Developments", "Elite Dangerous")}
    if chosen and os.path.normcase(chosen) != os.path.normcase(d):
        row["pending"] = "The chosen folder is used after the app restarts."
    logs = glob.glob(os.path.join(d, "Journal.*.log"))
    if not os.path.isdir(d) or not logs:
        return dict(row, state="todo", text=f"No game journals in {d}. Start Elite Dangerous once, or choose the folder "
                                            "where your journals are (Journal.*.log).")
    newest = max(os.path.getmtime(p) for p in logs)
    parts = [f"{len(logs)} journals in {d}, the newest written {_ago(time.time() - newest)}."]
    st = os.path.join(d, "Status.json")
    if os.path.exists(st) and time.time() - os.path.getmtime(st) < 120:
        parts.append("The game is running now.")
    try:
        import ed_territory_sense as tsense
        s = tsense.running()
        if s and s.cmdrs:
            parts.append("Commanders seen: " + ", ".join(sorted(s.cmdrs)) + ".")
    except Exception:
        pass
    return dict(row, state="ok", text=" ".join(parts))


_binds_cache: dict[str, Any] = {"t": 0.0, "row": None, "running": False}


def _binds_check() -> None:
    try:
        row = _binds_read()
    except Exception as e:  # noqa: BLE001
        row = {"id": "binds", "label": "Key binds", "tab": "controls", "state": "warn", "text": f"Could not read the binds: {e}"}
    _binds_cache.update(row=row, t=time.time(), running=False)


def _binds_row() -> dict:
    """In the background, kept 30 s: the first check asks PowerShell where the game is (up to 10 s on a busy PC)
    and reading every board action's bind takes about half a second."""
    c = _binds_cache
    if time.time() - c["t"] > 30 and not c["running"]:
        c["running"] = True
        threading.Thread(target=_binds_check, daemon=True, name="ed-setup-binds").start()
    if c["row"] is None:
        return {"id": "binds", "label": "Key binds", "tab": "controls", "state": "optional", "text": "Checking...",
                "checking": True}
    return c["row"]


def _binds_read() -> dict:
    row = {"id": "binds", "label": "Key binds", "tab": "controls"}
    try:
        import ed_territory_sense as tsense
        s = tsense.running()
        if not s:
            return dict(row, state="warn", text="The live sensor is not running, so the binds were not read.")
        c = s.controls().check()
    except Exception as e:
        return dict(row, state="warn", text=f"Could not read the binds: {e}")
    if c.get("error"):
        return dict(row, state="todo", text=f"No binds file found ({c['error']}). Open Options, Controls in the game "
                                            "once so it writes one.")
    files = sorted({os.path.basename(p["file"]) for p in c.get("presets") or [] if p.get("file")})
    missing = [m.get("label") or m.get("id") for m in c.get("missing") or []]
    clash_text = "; ".join(f"{x['key']} is {' and '.join(x['actions'])}" for x in (c.get("clashes") or [])[:3])
    clashes = c.get("clashes") or []
    text = f"Read from {', '.join(files) or 'the game preset'}."
    if missing:
        text += f" {len(missing)} controls have no key: {', '.join(map(str, missing[:8]))}" + ("..." if len(missing) > 8 else ".")
    if clashes:
        text += f" {len(clashes)} keys do two things in one place ({clash_text})."
    return dict(row, state="warn" if clashes else "ok", text=text + (" Bind them in the game if you want those buttons."
                                                                     if missing else ""))


def _voice_row(dash) -> dict:
    row = {"id": "voice", "label": "Voice", "tab": "voice"}
    v = getattr(dash, "voice", None)
    if not v:
        return dict(row, state="optional", text="Voice runs in the Territory Advisor app.")
    import ed_territory_voice as tvoice
    # Not v.status(): it lists every installed voice, 2 to 3 s on a cold call; this row needs only these.
    with v.lock:
        settings = dict(v.settings)
    eng = {"windows": tvoice.windows_available(), "edge": tvoice.edge_available()}
    st = {"settings": settings, "engine": v.engine_name()}
    have = [n for n, k in (("Windows voices", "windows"), ("Microsoft Edge voices", "edge")) if eng.get(k)]
    if not have:
        return dict(row, state="warn", text="No voice engine works on this PC.")
    if not (st.get("settings") or {}).get("enabled"):
        return dict(row, state="optional", text=f"Off. {' and '.join(have)} are ready; tick Speak under Settings, Voice "
                                                "to hear the game and the advisor.")
    extra = "" if eng.get("edge") else " For the more natural Edge voices, " + _get("Microsoft Edge voices", "edge-tts")
    return dict(row, state="ok", text=f"On, using {st.get('engine')}.{extra}")


def bundled() -> bool:
    """Running on the Python the Windows installer ships (a runtime folder beside the app), where pip is not the way in."""
    import sys
    return os.path.basename(os.path.dirname(sys.executable)).lower() == "runtime" and \
        os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "ed_territory_app.py"))


def _get(what: str, pip: str) -> str:
    if bundled():
        return f"run the Territory Advisor installer again and tick {what}."
    return f"run: pip install {pip}"


def _mic_row(dash) -> dict:
    row = {"id": "mic", "label": "Microphone", "tab": "voice"}
    e = getattr(dash, "ears", None)
    if not e:
        return dict(row, state="optional", text="Listening runs in the Territory Advisor app.")
    st = e.status()
    pk = st.get("packages") or {}
    lack = [n for n, k in (("sounddevice", "sounddevice"), ("faster-whisper", "faster_whisper")) if not pk.get(k)]
    if lack:
        return dict(row, state="optional", text="Needs " + " and ".join(lack) + ", which are not installed. To talk to "
                    "the ship, " + _get("Microphone", " ".join(lack)))
    devs = st.get("devices") or []
    if not devs:
        return dict(row, state="warn", text="No microphone found.")
    s = st.get("settings") or {}
    if not s.get("enabled"):
        return dict(row, state="optional", text=f"Off. {len(devs)} microphones found; tick Listen under Settings, Voice "
                                                "and set a push-to-talk button.")
    how = "push-to-talk" if s.get("mode", "ptt") == "ptt" else "always listening"
    if how == "push-to-talk" and not s.get("ptt"):
        return dict(row, state="todo", text="On, but no push-to-talk button is set: press Set push-to-talk button "
                                            "under Settings, Voice.")
    if st.get("error"):
        return dict(row, state="warn", text=f"On ({how}), but: {st['error']}")
    return dict(row, state="ok", text=f"On ({how}), speech to text with {(st.get('model') or {}).get('name')}.")


def _advisor_row(dash, settings: dict) -> dict:
    row = {"id": "advisor", "label": "Advisor AI", "on": settings.get("advisor_ai", True) is not False,
           "model": str(settings.get("advisor_model") or ""), "models": [{"id": i, "label": l} for i, l in MODELS]}
    ai = getattr(dash, "ai", None)
    if not ai:
        return dict(row, state="optional", text="The advisor AI runs in the Territory Advisor app; inside COVAS:NEXT "
                                                "its own AI answers.")
    if not row["on"]:
        return dict(row, state="optional", text="Off. Chat lines and speech only run instant commands and /commands.")
    c = claude_status()
    if c is None:
        return dict(row, state="warn", text="Checking Claude Code...", checking=True)
    if not c.get("found"):
        return dict(row, state="todo", text="Needs Claude Code (the claude command) on this PC, signed in to your "
                                            "Claude account. Install it from claude.com/code, then run: claude auth login")
    if not c.get("signed_in"):
        return dict(row, state="todo", text="Claude Code is installed but not signed in. Run once in a terminal: "
                                            "claude auth login")
    st = ai.status()
    live = "Its session is running." if st.get("running") else "Its session starts with your first question."
    return dict(row, state="ok", text=f"Signed in to Claude. {live} Questions use your Claude plan.")


def _autostart_row(app_mode: bool) -> dict:
    row = {"id": "autostart", "label": "Start with Windows"}
    if not app_mode:
        return dict(row, state="optional", text="Only for the Territory Advisor app.", on=False)
    import ed_territory_app as tapp
    on = tapp.autostart_on()
    return dict(row, state="ok" if on else "optional", on=on,
                text="On: the app starts when you sign in to Windows." if on else
                "Off: start the app from the Start menu when you play.")


def _updates_row(dash, app_mode: bool) -> dict:
    import ed_territory_update as tupdate
    from ed_territory_dash import VERSION
    row = {"id": "updates", "label": "Updates"}
    u = tupdate.check(dash.data_dir, VERSION, network=False)   # the cache only; the app checks GitHub every few hours
    have = f"You have version {VERSION}."
    if u["available"]:
        have += f" Version {u['latest']} is out: the bar at the top downloads it."
    elif u["latest"]:
        have += " It is the newest."
    elif u["error"]:
        have += f" The last check {u['error']}."
    if not app_mode:
        return dict(row, state="optional", text=have + " Only the Territory Advisor app installs updates by itself.", on=False)
    on = tupdate.get_auto(dash.data_dir)
    return dict(row, state="ok" if on else "optional", on=on, text=have + (
        " New versions download and install by themselves while the game is closed." if on else
        " Updates wait for you: Install now in the bar at the top."))


def _extras_row() -> dict:
    appdata, local = os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", "")
    found = []
    if os.path.isdir(os.path.join(appdata, "com.covas-next.ui", "plugins", "EDTerritory")):
        found.append("the COVAS:NEXT plugin")
    if os.path.isdir(os.path.join(local, "EDMarketConnector", "plugins", "EDTerritory")):
        found.append("the EDMC plugin")
    if os.path.isdir(os.path.join(os.path.expanduser("~"), ".claude", "skills", "elite-territory")):
        found.append("the Claude skill")
    text = ("Installed: " + ", ".join(found) + ". While this app runs, the COVAS:NEXT and EDMC plugins stand by."
            if found else "None installed. The app does not need COVAS:NEXT, EDMC or the Claude skill.")
    return {"id": "extras", "label": "Other apps", "state": "optional", "text": text}


_map_cache: dict[str, Any] = {"t": 0.0, "data": None, "running": False}


def _map_check(dash) -> None:
    try:
        data = dash.seeder.status()
    except Exception as e:
        data = {"error": str(e)}
    _map_cache.update(t=time.time(), data=data, running=False)


def _map_row(dash) -> dict:
    """Counting seeded systems takes 3 to 4 s while the galaxy feed writes, so it runs in the background, kept 10
    minutes (a running import is checked every 5 s)."""
    row = {"id": "map", "label": "Map data", "tab": "map"}
    c = _map_cache
    busy = ((c["data"] or {}).get("job") or {}).get("state") == "running"
    if time.time() - c["t"] > (5 if busy else 600) and not c["running"]:
        c["running"] = True
        threading.Thread(target=_map_check, args=(dash,), daemon=True, name="ed-setup-map").start()
    st = c["data"]
    if st is None:
        return dict(row, state="optional", text="Checking...", checking=True)
    if st.get("error"):
        return dict(row, state="warn", text=f"Could not read the map data: {st['error']}")
    job, seed = st.get("job") or {}, st.get("seed") or {}
    if job.get("state") == "running":
        return dict(row, state="warn", text="Importing map data now.")
    if seed:
        src = {"spansh": "Spansh", "edsm": "EDSM"}.get(str(seed.get("source") or "").lower(), "a dump")
        n = seed.get("seed_rows")
        return dict(row, state="ok", text=f"Map seeded from {src}" + (f" ({n:,} systems)" if isinstance(n, int) else "")
                    + "; live updates keep it current.")
    return dict(row, state="optional", text="Only live data so far. The Map tab offers a one-time import of every "
                                            "system (Spansh with Powerplay, or EDSM).")


_pad_cache: dict[str, Any] = {"t": 0.0, "data": None, "running": False}


def _pad_check() -> None:
    try:
        import ed_territory_pad as tpad
        data = tpad.status()
    except Exception as e:
        data = {"error": str(e)}
    _pad_cache.update(t=time.time(), data=data, running=False)


def _pad_row() -> dict:
    """The pad's checks (driver, Python 3.14, Elite running) take 1 to 3 s, so they run in the background, kept 60 s."""
    row = {"id": "pad", "label": "Virtual pad (pilot, beta)", "tab": "pilot"}
    c = _pad_cache
    if time.time() - c["t"] > 60 and not c["running"]:
        c["running"] = True
        threading.Thread(target=_pad_check, daemon=True, name="ed-setup-pad").start()
    st = c["data"]
    if st is None:
        return dict(row, state="optional", text="Checking...", checking=True)
    if st.get("error"):
        return dict(row, state="optional", text=f"Not available ({st['error']}).")
    if st.get("pad_turning"):
        return dict(row, state="ok" if st.get("running") else "warn",
                    text="On." if st.get("running") else "On, but the pad server is not running: start it before Elite.")
    return dict(row, state="optional", text="Off. Only the beta pilot uses it, to turn the ship like a stick.")


def status(dash, app_mode: bool, settings: dict) -> dict:
    rows = []
    for fn in (lambda: _game_row(dash.data_dir), _binds_row, lambda: _voice_row(dash), lambda: _mic_row(dash),
               lambda: _advisor_row(dash, settings), lambda: _autostart_row(app_mode),
               lambda: _updates_row(dash, app_mode), lambda: _map_row(dash),
               _extras_row, _pad_row):
        t0 = time.perf_counter()
        try:
            r = fn()
        except Exception as e:
            r = {"id": "error", "label": "Check failed", "state": "warn", "text": f"{type(e).__name__}: {e}"}
        r["ms"] = round((time.perf_counter() - t0) * 1000)   # how long each check took, to keep the page quick
        rows.append(r)
    s = load(dash.data_dir)
    return {"first_run": not (s.get("done") or s.get("seen")), "app": app_mode, "rows": rows,
            "todo": sum(1 for r in rows if r.get("state") == "todo")}


def action(dash, app_mode: bool, body: dict, settings_get, settings_save) -> dict:
    a = str(body.get("action") or "")
    d = dash.data_dir
    if a == "journal_dir":
        p = " ".join(str(body.get("path") or "").split()).strip().strip('"')[:400]
        s = load(d)
        if not p:
            s.pop("journal_dir", None)
        else:
            if not os.path.isdir(p):
                return {"error": f"No folder at {p}."}
            if not glob.glob(os.path.join(p, "Journal.*.log")):
                return {"error": "That folder has no game journals (Journal.*.log)."}
            s["journal_dir"] = p
        save(d, s)
        return {"ok": True, "note": "Saved. Restart the app to read from it."}
    if a in ("advisor", "advisor_model"):
        st = settings_get()
        if a == "advisor":
            st["advisor_ai"] = body.get("on") is True
        else:
            m = str(body.get("model") or "")
            if m not in {i for i, _ in MODELS}:
                return {"error": "unknown model"}
            if m:
                st["advisor_model"] = m
            else:
                st.pop("advisor_model", None)
        settings_save(st)
        ai = getattr(dash, "ai", None)
        if ai and a == "advisor" and not st["advisor_ai"]:
            ai.close()
        return {"ok": True}
    if a == "autostart":
        if not app_mode:
            return {"error": "Only the Territory Advisor app can start with Windows."}
        import ed_territory_app as tapp
        tapp.set_autostart(body.get("on") is True)
        return {"ok": True}
    if a == "updates":
        if not app_mode:
            return {"error": "Only the Territory Advisor app updates by itself."}
        import ed_territory_update as tupdate
        tupdate.set_auto(d, body.get("on") is True)
        return {"ok": True}
    if a == "recheck":
        _claude_cache["t"] = 0.0
        _pad_cache["t"] = 0.0
        _binds_cache["t"] = 0.0
        _map_cache["t"] = 0.0
        claude_status(wait=True)
        return {"ok": True}
    if a == "seen":              # Setup opened by itself once: never again on its own
        s = load(d)
        s["seen"] = True
        save(d, s)
        return {"ok": True}
    if a == "done":
        s = load(d)
        s["done"] = True
        save(d, s)
        return {"ok": True}
    return {"error": "unknown action"}
