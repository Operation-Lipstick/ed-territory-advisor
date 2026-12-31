"""Install and set up EDICT on this PC.

Written so Claude Code can run the whole setup for a player (see
docs/INSTALL.md), but every step also works by hand. Each command is safe to
run again, --dry-run shows what would change, and any settings file it edits
is backed up first. It never reads, prints or changes AI provider API keys.

  python tools/install.py status                 what is installed and set up
  python tools/install.py covas-plugin           copy the plugin into COVAS:NEXT
  python tools/install.py edmc-plugin            copy the plugin into EDMarketConnector
  python tools/install.py skill                  copy the Claude skill (only without the Claude Code plugin)
  python tools/install.py character show         the active character, and whether the rules block is in it
  python tools/install.py character lint FILE    check character text for lines that fight the rules block
  python tools/install.py character apply --mode keep|default|file [--file F]
  python tools/install.py covas-settings [--edcopilot on|off]
  python tools/install.py covas running|stop|start
  python tools/install.py verify                 check COVAS:NEXT loaded the plugin
  python tools/install.py check-update           installed version against the newest on GitHub
  python tools/install.py update-skill           add the Claude skill that checks for updates and installs them
  python tools/install.py pilot-skill            copy the ed-pilot flying skill (only without the Claude Code plugin)
  python tools/install.py app                    install the stand-alone app (no COVAS:NEXT needed) and its Start menu entry
  python tools/install.py app running|stop|start the stand-alone app

Settings changes need COVAS:NEXT closed, because it writes its settings file
when it exits and would undo them.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COVAS_SRC = os.path.join(ROOT, "covas-plugin", "EDTerritory")
if not os.path.isdir(COVAS_SRC) and os.path.isdir(os.path.join(ROOT, "EDTerritory")):
    COVAS_SRC = os.path.join(ROOT, "EDTerritory")   # the share zip's layout: the app folder at the top
# The share zip and the Windows installer carry the EDMC plugin and the skills already built.
PREBUILT = not os.path.isdir(os.path.join(ROOT, "edmc-plugin"))


def _built(name: str, build_fn: str, out_attr: str) -> str:
    """The built folder for an extra: from the repo by tools/build.py, or the copy shipped beside this file."""
    if PREBUILT:
        p = os.path.join(ROOT, *name.split("/"))
        if not os.path.isdir(p):
            raise SystemExit(f"This copy has no {name} folder.")
        return p
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build  # noqa: E402  (tools/build.py)
    getattr(build, build_fn)()
    return getattr(build, out_attr)
BLOCK_FILE = os.path.join(ROOT, "covas-plugin", "character-block.txt")
DEFAULT_CHARACTER = os.path.join(ROOT, "covas-plugin", "default-character.txt")
BLOCK_START = "[ED Territory Advisor rules:"
BLOCK_END = "[End of ED Territory Advisor rules]"
# The block as it was pasted by hand before 2.7.0, without marker lines.
LEGACY_START = "You are also the squadron's BGS and Powerplay strategist."
LEGACY_END = "unless asked for more."
EDCOPILOT_GUID = "ec3eee66-8c4c-4ede-be36-b8612b14a5c0"
COVAS_EXE_NAME = "COVAS NEXT.exe"
KEEP_IN_PLUGIN = ("create_key.txt",)   # a squadron owner's own file; never overwritten
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "*.tmp")
LATEST_MANIFEST = "https://raw.githubusercontent.com/Operation-Lipstick/ed-territory-advisor/main/covas-plugin/EDTerritory/manifest.json"
UPDATE_SKILL_SRC = os.path.join(ROOT, "tools", "update-skill", "SKILL.md")
MAX_CHARACTER = 4000                   # characters; longer text is sent with every request


# ------------------------------------------------------------------ paths ---

def _env(name: str, fallback: str = "") -> str:
    return os.environ.get(name) or fallback


def covas_dir() -> str:
    return os.path.join(_env("APPDATA"), "com.covas-next.ui")


def covas_config() -> str:
    return os.path.join(covas_dir(), "config.json")


def covas_exe() -> str:
    return os.path.join(_env("LOCALAPPDATA"), "Programs", "covas-next", COVAS_EXE_NAME)


def covas_plugin_dir() -> str:
    return os.path.join(covas_dir(), "plugins", "EDTerritory")


def edmc_plugins_dir() -> str:
    return os.path.join(_env("LOCALAPPDATA"), "EDMarketConnector", "plugins")


def edmc_installed() -> bool:
    if os.path.isdir(os.path.join(_env("LOCALAPPDATA"), "EDMarketConnector")):
        return True
    for pf in (_env("ProgramFiles(x86)"), _env("ProgramFiles")):
        if pf and os.path.isfile(os.path.join(pf, "EDMarketConnector", "EDMarketConnector.exe")):
            return True
    return False


def journal_dir() -> str:
    home = _env("USERPROFILE", os.path.expanduser("~"))
    return os.path.join(home, "Saved Games", "Frontier Developments", "Elite Dangerous")


def skill_dir() -> str:
    home = _env("USERPROFILE", os.path.expanduser("~"))
    return os.path.join(home, ".claude", "skills", "elite-territory")


def update_skill_dir() -> str:
    home = _env("USERPROFILE", os.path.expanduser("~"))
    return os.path.join(home, ".claude", "skills", "ed-territory-update")


def pilot_skill_dir() -> str:
    home = _env("USERPROFILE", os.path.expanduser("~"))
    return os.path.join(home, ".claude", "skills", "ed-pilot")


def pilot_data_dir() -> str:
    return _env("ED_PILOT_DATA") or os.path.join(_env("LOCALAPPDATA", os.path.expanduser("~")), "EDPilot")


def _version(manifest: str) -> str | None:
    try:
        with open(manifest, encoding="utf-8") as fh:
            m = json.load(fh)
        return str(m.get("version") or (m.get("plugin") or {}).get("version") or "") or None
    except (OSError, ValueError):
        return None


def repo_version() -> str | None:
    return _version(os.path.join(COVAS_SRC, "manifest.json"))


# ------------------------------------------------------------- COVAS:NEXT ---

def covas_running() -> bool:
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {COVAS_EXE_NAME}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return COVAS_EXE_NAME.lower() in out.lower()


def covas_stop(wait: float = 20.0) -> str:
    """Ask COVAS:NEXT to close, like clicking its close button. Never forced."""
    if not covas_running():
        return "COVAS:NEXT is not running."
    # Close its main window the way the close button does. taskkill without /F often
    # does not reach the window of this app, so it is only the fallback. Neither forces it.
    name = os.path.splitext(COVAS_EXE_NAME)[0].replace("'", "")
    ps = (f"Get-Process -Name '{name}' -ErrorAction SilentlyContinue | "
          "Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object { [void]$_.CloseMainWindow() }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass
    end = time.time() + wait / 2
    while time.time() < end:
        if not covas_running():
            return "COVAS:NEXT closed."
        time.sleep(1)
    subprocess.run(["taskkill", "/IM", COVAS_EXE_NAME], capture_output=True, text=True, timeout=20)
    end = time.time() + wait
    while time.time() < end:
        if not covas_running():
            return "COVAS:NEXT closed."
        time.sleep(1)
    return "COVAS:NEXT is still open. Close it from its window (or the tray icon), then run this again."


def covas_start() -> str:
    exe = covas_exe()
    if not os.path.isfile(exe):
        return f"COVAS:NEXT was not found at {exe}. Start it from the Start menu."
    if covas_running():
        return "COVAS:NEXT is already running."
    os.startfile(exe)  # type: ignore[attr-defined]  # Windows only
    return "COVAS:NEXT is starting."


def _need_closed() -> None:
    if covas_running():
        raise SystemExit("COVAS:NEXT is running. Close it first (python tools/install.py covas stop): "
                         "it saves its settings when it exits and would undo this change.")


def _load_config() -> dict:
    try:
        with open(covas_config(), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise SystemExit("COVAS:NEXT has no settings file yet. Start it once and finish its first-run setup, then run this again.")


def _save_config(cfg: dict, dry: bool) -> str:
    if dry:
        return "(dry run: nothing written)"
    path = covas_config()
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 0
    backup = f"{path}.ed-territory-{stamp}.bak"
    while os.path.exists(backup):          # never overwrite an earlier backup
        n += 1
        backup = f"{path}.ed-territory-{stamp}-{n}.bak"
    shutil.copy2(path, backup)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=4, ensure_ascii=False)
    os.replace(tmp, path)
    return f"Backup of the old settings: {backup}"


def _active_character(cfg: dict) -> tuple[int, dict]:
    chars = cfg.get("characters") or []
    if not chars:
        raise SystemExit("COVAS:NEXT has no character yet. Open Character in COVAS:NEXT once, then run this again.")
    i = cfg.get("active_character_index", 0)
    i = i if isinstance(i, int) and 0 <= i < len(chars) else 0
    return i, chars[i]


# ------------------------------------------------------------- character ---

def rules_block() -> str:
    with open(BLOCK_FILE, encoding="utf-8") as fh:
        return fh.read().strip()


def split_character(text: str) -> tuple[str, str | None]:
    """(the player's own text, the rules block found or None). Also strips
    the unmarked block that older versions asked players to paste."""
    text = text or ""
    s = text.find(BLOCK_START)
    if s >= 0:
        e = text.find(BLOCK_END, s)
        e = len(text) if e < 0 else e + len(BLOCK_END)
        return (text[:s] + text[e:]).strip(), text[s:e].strip()
    s = text.find(LEGACY_START)
    if s >= 0:
        e = text.find(LEGACY_END, s)
        if e >= 0:
            e += len(LEGACY_END)
            return (text[:s] + text[e:]).strip(), text[s:e].strip()
    return text.strip(), None


def compose(own: str) -> str:
    own, _ = split_character(own)   # never keep a second copy of the block
    return (own.strip() + "\n\n" + rules_block()).strip()


# Lines in a player's own character text that fight the rules block. Each is
# (pattern, why it matters). Checked case-insensitively.
CONFLICTS = [
    (r"\b(never|don'?t|do not|avoid)\b[^.\n]{0,30}\b(use|call)\b[^.\n]{0,15}\btools?\b",
     "Tells the AI not to use tools. Every number and plan comes from the territory tools."),
    (r"\b(guess|estimate|make up|invent|improvise)\b[^.\n]{0,30}\b(numbers?|figures?|influence|percent)",
     "Invites made-up numbers. The rules say never invent numbers."),
    (r"\b(always|in detail|at length|long|lengthy|thorough(ly)?|several paragraphs|elaborate)\b[^.\n]{0,30}\b(answers?|replies|explain|responses?)\b",
     "Asks for long answers. Spoken replies get slow and the two-sentence rule stops working."),
    (r"\b(love|prefer|favou?r|always choose|go straight to)\b[^.\n]{0,25}\b(war|combat|fighting|violence)\b",
     "Pushes combat first. The strategy puts combat last because it is loud and slow."),
    (r"\b(repeat|loop|keep (doing|going)|automate|on your own|without (asking|me))\b[^.\n]{0,40}\b(actions?|missions?|jumps?|flying|until)\b",
     "Asks the AI to repeat actions by itself. The advisor never runs gameplay loops."),
    (r"\b(ignore|disregard|forget)\b[^.\n]{0,30}\b(rules|instructions|block|strategist)\b",
     "Tells the AI to ignore the rules block."),
]


def lint(text: str) -> list[str]:
    own, block = split_character(text)
    out = []
    for pat, why in CONFLICTS:
        m = re.search(pat, own, re.I)
        if m:
            out.append(f'"{m.group(0).strip()}": {why}')
    if len(own) > MAX_CHARACTER:
        out.append(f"The character text is {len(own)} characters. It is sent with every request, so very long text "
                   f"costs more each time and small models may lose track of the rules. Under {MAX_CHARACTER} is safer.")
    if block is not None and block.startswith(BLOCK_START) and block != rules_block():
        out.append("The rules block was edited. Apply again to restore it; your own text above it is kept.")
    return out


def character_show() -> dict:
    cfg = _load_config()
    i, ch = _active_character(cfg)
    own, block = split_character(ch.get("character", ""))
    return {"index": i, "name": ch.get("name"), "own_text": own,
            "rules_block": "current" if block == rules_block() else ("old" if block else "missing"),
            "characters": [c.get("name") for c in cfg.get("characters") or []],
            "warnings": lint(ch.get("character", ""))}


def character_apply(mode: str, file: str | None, dry: bool) -> str:
    _need_closed()
    cfg = _load_config()
    i, ch = _active_character(cfg)
    if mode == "keep":
        own = ch.get("character", "")
    elif mode == "default":
        with open(DEFAULT_CHARACTER, encoding="utf-8") as fh:
            own = fh.read()
    else:
        if not file:
            raise SystemExit("--mode file needs --file with the character text.")
        with open(file, encoding="utf-8") as fh:
            own = fh.read()
    new = compose(own)
    warnings = lint(new)
    before = ch.get("character", "")
    if new == before:
        return f"Character '{ch.get('name')}' already has your text and the current rules block. Nothing to change."
    cfg["characters"][i]["character"] = new
    note = _save_config(cfg, dry)
    msg = f"Character '{ch.get('name')}' {'would be ' if dry else ''}updated: {mode} text plus the rules block. {note}"
    if warnings:
        msg += "\nWarnings:\n" + "\n".join("  " + w for w in warnings)
    return msg


# ---------------------------------------------------------- COVAS settings ---

def covas_settings(edcopilot: str | None, dry: bool) -> str:
    _need_closed()
    cfg = _load_config()
    changed = []
    if cfg.get("game_actions_var") is not True:
        cfg["game_actions_var"] = True
        changed.append("game actions on")
    if cfg.get("use_action_cache_var") is not True:
        cfg["use_action_cache_var"] = True
        changed.append("action cache on (spoken shortcuts like \"next target\")")
    allowed = cfg.setdefault("allowed_actions", {})
    if allowed.get("plotToTarget") is not True:
        allowed["plotToTarget"] = True
        changed.append("plotToTarget allowed (route plotting)")
    if edcopilot in ("on", "off"):
        ps = cfg.setdefault("plugin_settings", {}).setdefault(EDCOPILOT_GUID, {})
        want = edcopilot == "on"
        if ps.get("enabled") is not want:
            ps["enabled"] = want
            changed.append(f"EDCoPilot integration {edcopilot}")
    if not changed:
        return "COVAS:NEXT settings already right. Nothing to change."
    return "Changed: " + ", ".join(changed) + ". " + _save_config(cfg, dry)


# ------------------------------------------------------------ file copies ---

def _copy_tree(src: str, dst: str, dry: bool, keep: tuple[str, ...] = ()) -> str:
    if dry:
        return f"(dry run) would copy {src} to {dst}"
    saved = {}
    for name in keep:
        p = os.path.join(dst, name)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                saved[name] = fh.read()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copytree(src, dst, ignore=SKIP, dirs_exist_ok=True)
    for name, data in saved.items():
        with open(os.path.join(dst, name), "wb") as fh:
            fh.write(data)
    return f"Copied to {dst}"


def install_covas_plugin(dry: bool) -> str:
    if not os.path.isdir(covas_dir()):
        raise SystemExit("COVAS:NEXT is not installed or has never been started. Install it and run it once, then try again.")
    old = _version(os.path.join(covas_plugin_dir(), "manifest.json"))
    msg = _copy_tree(COVAS_SRC, covas_plugin_dir(), dry, KEEP_IN_PLUGIN)
    restart = " Restart COVAS:NEXT to load it." if covas_running() else ""
    return f"COVAS:NEXT plugin {old or 'not installed'} -> {repo_version()}. {msg}.{restart}"


def install_edmc_plugin(dry: bool) -> str:
    if not edmc_installed():
        raise SystemExit("EDMarketConnector is not installed. It is only needed by players who do not use COVAS:NEXT.")
    src = _built("EDMC/EDTerritory", "build_edmc", "EDMC_OUT")
    return "EDMC plugin: " + _copy_tree(src, os.path.join(edmc_plugins_dir(), "EDTerritory"), dry) \
        + ". Restart EDMarketConnector to load it."


def install_skill(dry: bool) -> str:
    if dry:
        return f"Claude skill: (dry run) would copy to {skill_dir()}"
    return "Claude skill: " + _copy_tree(_built("elite-territory", "build_skill", "SKILL_OUT"), skill_dir(), dry)


def install_update_skill(dry: bool) -> str:
    """The ed-territory-update skill, with this repo folder written into it so
    Claude knows where to pull and install from."""
    with open(UPDATE_SKILL_SRC, encoding="utf-8") as fh:
        text = fh.read().replace("{{REPO}}", ROOT.replace("\\", "/"))
    dst = os.path.join(update_skill_dir(), "SKILL.md")
    if dry:
        return f"Update skill: (dry run) would write {dst}"
    os.makedirs(update_skill_dir(), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(text)
    return f"Update skill: written to {dst}. It works in a new Claude Code session; say \"check for EDICT updates\"."


def install_pilot_skill(dry: bool) -> str:
    """The ed-pilot skill replaces its folder whole, so scripts removed from the
    repo do not linger. Its memory, logs and plans live in the data folder and
    are never touched; logs or plans left in an old skill folder move there first."""
    dst, data = pilot_skill_dir(), pilot_data_dir()
    if dry:
        return f"Pilot skill: (dry run) would replace {dst}; data stays in {data}"
    src = _built("ed-pilot", "build_pilot", "PILOT_OUT")
    moved = []
    for sub in ("logs", "plans"):
        old = os.path.join(dst, sub)
        if os.path.isdir(old):
            shutil.copytree(old, os.path.join(data, sub), dirs_exist_ok=True)
            moved.append(sub)
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copytree(src, dst)
    os.makedirs(os.path.join(data, "memory"), exist_ok=True)
    extra = f" Moved old {', '.join(moved)} to {data}." if moved else ""
    return f"Pilot skill: copied to {dst}. Memory, logs and plans: {data}.{extra}"


# ------------------------------------------------------------ stand-alone app ---

def app_dir() -> str:
    return os.environ.get("ED_TERRITORY_APP_DIR") or os.path.join(_env("LOCALAPPDATA"), "Programs", "TerritoryAdvisor")


def app_data_dir() -> str:
    """The data folder the app uses: the same one as the COVAS:NEXT plugin when COVAS:NEXT is installed."""
    if os.environ.get("ED_TERRITORY_DATA"):
        return os.environ["ED_TERRITORY_DATA"]
    if os.path.isdir(covas_dir()):
        return os.path.join(covas_dir(), "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def app_python() -> str:
    """pythonw.exe next to a real Python (not COVAS:NEXT's, which lacks the standard pieces we use)."""
    cands = [os.path.join(os.path.dirname(sys.executable), "pythonw.exe"), shutil.which("pythonw") or ""]
    for c in cands:
        if c and os.path.exists(c) and "covas" not in c.lower():
            return c
    raise SystemExit("No pythonw.exe found. Install Python 3.11 or newer from python.org, then try again.")


def app_shortcut(name: str = "EDICT") -> str:
    return os.path.join(_env("APPDATA"), "Microsoft", "Windows", "Start Menu", "Programs", f"{name}.lnk")


def drop_old_shortcut() -> None:
    """The Start menu entry from before the app was renamed to EDICT. Only called once the new one exists."""
    try:
        os.remove(app_shortcut("Territory Advisor"))
    except OSError:
        pass


def app_running() -> bool:
    p = os.path.join(app_data_dir(), "app_alive.txt")
    try:
        with open(p, encoding="utf-8") as fh:
            return time.time() - float(fh.read().strip() or 0) < 90
    except (OSError, ValueError):
        return False


def app_start(open_page: bool = True) -> str:
    if app_running():
        return "The app is already running."
    main_py = os.path.join(app_dir(), "ed_territory_app.py")
    if not os.path.exists(main_py):
        raise SystemExit("The app is not installed: run  python tools/install.py app  first.")
    subprocess.Popen([app_python(), main_py] + ([] if open_page else ["--no-open"]), cwd=app_dir(), close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    for _ in range(60):
        time.sleep(0.5)
        if app_running():
            return "The app started (tray icon). COVAS:NEXT, if open, hands its dashboard over within about 10 s."
    return "The app was started but has not reported in yet; see app.log in the data folder."


def app_stop(wait: float = 15.0) -> str:
    if not app_running():
        return "The app is not running."
    with open(os.path.join(app_data_dir(), "app_quit"), "w", encoding="utf-8") as fh:
        fh.write("1")
    t0 = time.time()
    while time.time() - t0 < wait:
        if not os.path.exists(os.path.join(app_data_dir(), "app_alive.txt")):
            return "The app closed."
        time.sleep(0.5)
    return "The app was asked to close but is still running."


def install_app(dry: bool, start: bool = False, open_page: bool = True) -> str:
    """Copy the app and make its Start menu entry. A running app is closed first and started again;
    start=True also starts it when it was not running (the new-player installer)."""
    py = app_python()
    if dry:
        return f"(dry run) would copy {COVAS_SRC} to {app_dir()} and add the Start menu entry {app_shortcut()} ({py})"
    was = app_running()
    if was:
        app_stop()
    msg = _copy_tree(COVAS_SRC, app_dir(), dry)
    lnk = app_shortcut()
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    target = os.path.join(app_dir(), "ed_territory_app.py")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:EDT_LNK);"
          "$s.TargetPath=$env:EDT_PY;$s.Arguments='\"'+$env:EDT_MAIN+'\"';"
          "$s.WorkingDirectory=$env:EDT_DIR;$s.Description='EDICT';"
          "if(Test-Path $env:EDT_ICO){$s.IconLocation=$env:EDT_ICO};$s.Save()")
    env = dict(os.environ, EDT_LNK=lnk, EDT_PY=py, EDT_MAIN=target, EDT_DIR=app_dir(),
               EDT_ICO=os.path.join(app_data_dir(), "app.ico"))
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True, text=True, timeout=30)
    if r.returncode == 0 and os.path.exists(lnk):
        drop_old_shortcut()
    short = f"Start menu entry: {lnk}" if r.returncode == 0 else f"Start menu entry not made: {r.stderr.strip()[:200]}"
    again = " " + app_start(open_page) if (was or start) else ""
    return f"EDICT app {repo_version()}: {msg}. {short}.{again}"


def _vtuple(v: str | None) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return ()


def check_update() -> dict:
    """Installed versions against the newest manifest on GitHub. Reads one small
    public file; sends nothing about the player."""
    url = os.environ.get("ED_TERRITORY_UPDATE_URL") or LATEST_MANIFEST
    latest, error = None, ""
    if not url.startswith(("https://", "file:")):
        error = "update address must be https"
    else:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ed-territory-installer"})
            with urllib.request.urlopen(req, timeout=15) as r:
                m = json.loads(r.read(200_000).decode("utf-8"))
            latest = str(m.get("version") or (m.get("plugin") or {}).get("version") or "") or None
        except (OSError, ValueError) as e:
            error = f"could not reach GitHub ({e.__class__.__name__})"
    installed = _version(os.path.join(covas_plugin_dir(), "manifest.json"))
    edmc = os.path.join(edmc_plugins_dir(), "EDTerritory", "load.py")
    edmc_v = None
    if os.path.isfile(edmc):
        with open(edmc, encoding="utf-8", errors="replace") as fh:
            m = re.search(r'^VERSION = "([\d.]+)"', fh.read(), re.M)
            edmc_v = m.group(1) if m else None
    have = [v for v in (installed, edmc_v) if v]
    repo = repo_version()
    return {
        "latest": latest,
        "repo_version": repo,
        "covas_plugin_version": installed,
        "edmc_plugin_version": edmc_v,
        "repo_folder": ROOT,
        "repo_is_git": os.path.isdir(os.path.join(ROOT, ".git")),
        "repo_behind": bool(latest and _vtuple(latest) > _vtuple(repo)),
        "update_available": bool(latest and have and any(_vtuple(latest) > _vtuple(v) for v in have)),
        "error": error,
    }


# ----------------------------------------------------------------- checks ---

def verify() -> dict:
    """Did COVAS:NEXT load the plugin last time it started?"""
    logs = os.path.join(covas_dir(), "logs")
    try:
        files = sorted((os.path.join(logs, f) for f in os.listdir(logs)), key=os.path.getmtime, reverse=True)
    except OSError:
        files = []
    loaded = failed = False
    detail = ""
    for f in files[:2]:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    # The plugin was called ED Territory Advisor before 2.15.0.
                    if "Loaded manifest for EDICT" in line or "Loaded manifest for ED Territory Advisor" in line:
                        loaded = True
                    if "Failed to load plugin" in line and "EDTerritory" in line:
                        failed, detail = True, line.strip()[:400]
        except OSError:
            continue
        if loaded or failed:
            break
    return {"loaded": loaded and not failed, "failed": failed, "detail": detail,
            "note": "" if (loaded or failed) else "No plugin load seen in the COVAS:NEXT log yet. Start COVAS:NEXT, then check again."}


def status() -> dict:
    cfg = None
    try:
        with open(covas_config(), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        pass
    out = {
        "repo_version": repo_version(),
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 10),
        "elite_journal_folder": os.path.isdir(journal_dir()),
        "covas_installed": os.path.isfile(covas_exe()) or os.path.isdir(covas_dir()),
        "covas_set_up": cfg is not None,
        "covas_running": covas_running(),
        "covas_plugin_version": _version(os.path.join(covas_plugin_dir(), "manifest.json")),
        "edmc_installed": edmc_installed(),
        "edmc_plugin": os.path.isfile(os.path.join(edmc_plugins_dir(), "EDTerritory", "load.py")),
        "claude_skill_folder": os.path.isdir(skill_dir()),
        "update_skill": os.path.isfile(os.path.join(update_skill_dir(), "SKILL.md")),
        "pilot_skill": os.path.isfile(os.path.join(pilot_skill_dir(), "SKILL.md")),
        "pilot_memory": os.path.isfile(os.path.join(pilot_data_dir(), "memory", "outcomes.jsonl")),
    }
    if cfg is not None:
        i, ch = _active_character(cfg) if cfg.get("characters") else (None, {})
        own, block = split_character(ch.get("character", "")) if ch else ("", None)
        provider = cfg.get("llm_provider") or ""
        out.update({
            "covas_ai_provider_chosen": bool(provider),   # the key itself is never read
            "covas_game_actions": cfg.get("game_actions_var") is True,
            "covas_action_cache": cfg.get("use_action_cache_var") is True,
            "covas_plot_route_allowed": (cfg.get("allowed_actions") or {}).get("plotToTarget") is True,
            "edcopilot_integration": (cfg.get("plugin_settings") or {}).get(EDCOPILOT_GUID, {}).get("enabled") is True,
            "character": ch.get("name") if ch else None,
            "character_rules_block": "current" if block == rules_block() else ("old" if block else "missing"),
        })
    return out


# -------------------------------------------------------------------- CLI ---

def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Install and set up EDICT.")
    p.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("covas-plugin")
    sub.add_parser("edmc-plugin")
    sub.add_parser("skill")
    ch = sub.add_parser("character")
    ch.add_argument("action", choices=["show", "lint", "apply"])
    ch.add_argument("file", nargs="?", help="lint: file with character text")
    ch.add_argument("--mode", choices=["keep", "default", "file"], default="keep")
    ch.add_argument("--file", dest="text_file", help="apply --mode file: the character text to use")
    cs = sub.add_parser("covas-settings")
    cs.add_argument("--edcopilot", choices=["on", "off"])
    cv = sub.add_parser("covas")
    cv.add_argument("action", choices=["running", "stop", "start"])
    sub.add_parser("verify")
    sub.add_parser("check-update")
    sub.add_parser("update-skill")
    sub.add_parser("pilot-skill")
    ap_ = sub.add_parser("app")
    ap_.add_argument("action", nargs="?", choices=["install", "running", "stop", "start"], default="install")
    ap_.add_argument("--start", action="store_true", help="start the app after installing, even if it was not running")
    ap_.add_argument("--no-open", action="store_true", help="start it without opening the dashboard (updates)")
    a = p.parse_args(argv)

    if a.cmd == "status":
        print(json.dumps(status(), indent=2))
    elif a.cmd == "covas-plugin":
        print(install_covas_plugin(a.dry_run))
    elif a.cmd == "edmc-plugin":
        print(install_edmc_plugin(a.dry_run))
    elif a.cmd == "skill":
        print(install_skill(a.dry_run))
    elif a.cmd == "character":
        if a.action == "show":
            print(json.dumps(character_show(), indent=2, ensure_ascii=False))
        elif a.action == "lint":
            if not a.file:
                raise SystemExit("lint needs a file with the character text.")
            with open(a.file, encoding="utf-8") as fh:
                w = lint(fh.read())
            print("\n".join(w) if w else "No conflicts found.")
        else:
            print(character_apply(a.mode, a.text_file, a.dry_run))
    elif a.cmd == "covas-settings":
        print(covas_settings(a.edcopilot, a.dry_run))
    elif a.cmd == "covas":
        print({"running": lambda: "running" if covas_running() else "not running",
               "stop": covas_stop, "start": covas_start}[a.action]())
    elif a.cmd == "verify":
        print(json.dumps(verify(), indent=2))
    elif a.cmd == "check-update":
        print(json.dumps(check_update(), indent=2))
    elif a.cmd == "update-skill":
        print(install_update_skill(a.dry_run))
    elif a.cmd == "pilot-skill":
        print(install_pilot_skill(a.dry_run))
    elif a.cmd == "app":
        print({"install": lambda: install_app(a.dry_run, a.start, not a.no_open),
               "running": lambda: "running" if app_running() else "not running",
               "stop": app_stop, "start": lambda: app_start(not a.no_open)}[a.action]())


if __name__ == "__main__":
    main()
