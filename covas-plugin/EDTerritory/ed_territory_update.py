"""Update check and download for the dashboard's update bar.

Checks the newest release on GitHub at most every few hours (one public address,
nothing about the player is sent), downloads it only when the player clicks
Download, unpacks it into its own folder, and hands Claude a
fixed prompt to install it with the repo's installer, which asks before it
closes or restarts anything.

Only verified releases count: GitHub has locked the release, so its files cannot
change after publishing, and the download must match the SHA-256 GitHub recorded
for it. Anything else is refused before it is unpacked.

The stand-alone app installs its own updates: Install now runs the new copy's
tools/install.py in a separate process, which closes the app, copies the new
files and starts it again. With "Update by itself" on, the app downloads a new
version when it sees one and installs it while Elite Dangerous is not running.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

REPO = "Operation-Lipstick/ed-territory-advisor"
RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "ED-Territory-Advisor.zip"     # the file in each release
PAGE_URL = f"https://github.com/{REPO}"
CHECK_EVERY_S = 6 * 3600
MAX_ZIP = 150 * 1024 * 1024
MAX_FILES = 5000
MAX_UNPACKED = 400 * 1024 * 1024   # a zip bomb stops here, before anything is written
UA = "ed-territory-advisor-update"
VERSION_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){1,3}$")

_lock = threading.Lock()
_job: dict = {"state": "idle", "note": "", "folder": "", "version": ""}


def _url(env: str, default: str) -> str:
    """Addresses can be overridden for testing, but only with https or file."""
    u = os.environ.get(env) or default
    return u if u.startswith(("https://", "file:")) else default


def _vt(v: str | None) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return ()


def _cache_path(data_dir: str) -> str:
    return os.path.join(data_dir, "update_check.json")


def _read_cache(data_dir: str) -> dict:
    try:
        with open(_cache_path(data_dir), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _fetch(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(limit)


def _release(raw: bytes) -> dict:
    """GitHub's newest release as {version, title, url, sha256}. ValueError when it cannot be trusted: a release must
    be locked (GitHub's immutable releases: its tag and files can never be changed after publishing) and carry our
    zip with the SHA-256 GitHub recorded for it."""
    r = json.loads(raw.decode("utf-8"))
    m = re.fullmatch(r"v(\d{1,3}(?:\.\d{1,3}){1,3})", str(r.get("tag_name") or ""))
    if not m or r.get("draft") or r.get("prerelease"):
        raise ValueError("GitHub's newest release is not a finished version")
    if r.get("immutable") is not True:
        raise ValueError("GitHub's newest release is not locked, so it is not trusted")
    a = next((x for x in r.get("assets") or [] if x.get("name") == ASSET), None) or {}
    digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(a.get("digest") or ""))
    url = str(a.get("browser_download_url") or "")
    testing = bool(os.environ.get("ED_TERRITORY_RELEASE_URL")) and url.startswith("file:")
    if not digest or not (testing or url == f"{PAGE_URL}/releases/download/v{m.group(1)}/{ASSET}"):
        raise ValueError("GitHub's newest release has no file that can be checked")
    title = re.sub(r"[^\w .,'()+-]", "", str(r.get("name") or "").split(":", 1)[-1]).strip()[:80]
    return {"version": m.group(1), "title": "" if m.group(1) in title else title, "url": url, "sha256": digest.group(1)}


def _newest() -> dict:
    return _release(_fetch(_url("ED_TERRITORY_RELEASE_URL", RELEASE_URL), 1_000_000))


def check(data_dir: str, installed: str, force: bool = False, network: bool = True) -> dict:
    """The newest version on GitHub, cached. Never raises. With network off
    it only reads the cache, so it is safe in a request handler."""
    c = _read_cache(data_dir)
    if network and (force or time.time() - float(c.get("checked") or 0) > CHECK_EVERY_S):
        c["checked"] = time.time()
        try:
            r = _newest()
            c.update(latest=r["version"], title=r["title"], error="")
        except ValueError as e:      # a release that cannot be trusted is never offered
            c.update(latest=None, title="", error=str(e))
        except OSError as e:
            c["error"] = f"could not reach GitHub ({e.__class__.__name__})"
        try:
            with open(_cache_path(data_dir), "w", encoding="utf-8") as fh:
                json.dump(c, fh)
        except OSError:
            pass
    latest = c.get("latest")
    return {"installed": installed, "latest": latest, "title": c.get("title") or "",
            "available": bool(latest and _vt(latest) > _vt(installed)), "error": c.get("error") or "",
            "page": PAGE_URL, "job": dict(_job), "claude_cli": _claude_cli()}


def newer(data_dir: str, installed: str) -> str:
    """The version waiting on GitHub as of the last check, or "". Reads the cache only, so a menu can ask."""
    latest = _read_cache(data_dir).get("latest")
    return str(latest) if latest and _vt(latest) > _vt(installed) else ""


_which: dict = {"t": 0.0, "found": False}


def _claude_cli() -> bool:
    """Whether Claude Code is on the PATH, looked up at most once a minute (a PATH search takes up to half a second)."""
    if time.time() - _which["t"] > 60:
        _which.update(t=time.time(), found=bool(shutil.which("claude")))
    return _which["found"]


# --------------------------------------------------------------- download ---

def _target_root() -> str:
    home = os.path.expanduser("~")
    for d in (os.path.join(home, "Downloads"), os.path.join(home, "Documents"), home):
        if os.path.isdir(d):
            return d
    return home


def _safe_extract(zf: zipfile.ZipFile, dest: str) -> None:
    names = zf.namelist()
    if len(names) > MAX_FILES:
        raise ValueError("the download has too many files")
    if sum(i.file_size for i in zf.infolist()) > MAX_UNPACKED:
        raise ValueError("the download unpacks larger than expected")
    root = os.path.realpath(dest)
    for n in names:
        p = os.path.realpath(os.path.join(dest, n))
        if not (p == root or p.startswith(root + os.sep)):
            raise ValueError("the download has an unsafe path")
    zf.extractall(dest)


def updates_dir(data_dir: str) -> str:
    """Where the app keeps a downloaded update (not the Downloads folder, which is the player's)."""
    return os.path.join(data_dir, "updates")


def _download(data_dir: str, installed: str = "", app: bool = False) -> None:
    tmp_zip = os.path.join(data_dir, "update_download.zip")
    try:
        _job.update(state="downloading", note="Downloading the newest release from GitHub.")
        rel = _newest()
        req = urllib.request.Request(rel["url"], headers={"User-Agent": UA})
        size, sha = 0, hashlib.sha256()
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp_zip, "wb") as out:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ZIP:
                    raise ValueError("the download is larger than expected")
                sha.update(chunk)
                out.write(chunk)
        if sha.hexdigest() != rel["sha256"]:
            raise ValueError("the file does not match the one GitHub published, so it was thrown away")
        _job.update(state="unpacking", note="Unpacking.")
        stage = os.path.join(data_dir, "update_stage")
        shutil.rmtree(stage, ignore_errors=True)
        with zipfile.ZipFile(tmp_zip) as zf:
            _safe_extract(zf, stage)
        tops = [d for d in os.listdir(stage) if os.path.isdir(os.path.join(stage, d))]
        if len(tops) != 1:
            raise ValueError("the download is not a copy of the advisor")
        src = os.path.join(stage, tops[0])
        with open(os.path.join(src, "covas-plugin", "EDTerritory", "manifest.json"), encoding="utf-8") as fh:
            ver = str(json.load(fh).get("version") or "")
        if not VERSION_RE.match(ver) or not os.path.isfile(os.path.join(src, "tools", "install.py")):
            raise ValueError("the download is not a copy of the advisor")
        if ver != rel["version"]:
            raise ValueError("the file is not the version the release says it is")
        if installed and _vt(ver) <= _vt(installed):
            raise ValueError(f"GitHub's release is version {ver}, not newer than yours ({installed}). Try again later")
        if app:   # one copy kept: older downloads go
            root = updates_dir(data_dir)
            shutil.rmtree(root, ignore_errors=True)
            os.makedirs(root, exist_ok=True)
        else:
            root = _target_root()
        dest = os.path.join(root, f"ed-territory-advisor-{ver}")
        if os.path.exists(dest):
            dest = f"{dest}-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.move(src, dest)
        shutil.rmtree(stage, ignore_errors=True)
        _job.update(state="ready", version=ver, folder=dest,
                    note=f"Version {ver} is downloaded and matches GitHub's release." if app else
                    f"Version {ver} is downloaded to {dest}. Ask Claude to install it.")
    except Exception as e:  # report every failure in the bar
        _job.update(state="failed", note=f"Download failed: {e}")
    finally:
        shutil.rmtree(os.path.join(data_dir, "update_stage"), ignore_errors=True)
        try:
            os.remove(tmp_zip)
        except OSError:
            pass


def start_checker(data_dir: str, installed: str) -> None:
    def loop():
        while True:
            check(data_dir, installed)
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="ed-territory-update-check").start()


def start_download(data_dir: str, installed: str = "", app: bool = False) -> dict:
    with _lock:
        if _job["state"] in ("downloading", "unpacking", "installing"):
            return dict(_job)
        _job.update(state="downloading", note="Starting the download.", folder="", version="")
        threading.Thread(target=_download, args=(data_dir, installed, app), daemon=True, name="ed-territory-update").start()
        return dict(_job)


# ------------------------------------------------------------ the app updates itself ---

def get_auto(data_dir: str) -> bool:
    return bool(_read_cache(data_dir).get("auto"))


def set_auto(data_dir: str, on: bool) -> None:
    c = _read_cache(data_dir)
    c["auto"] = bool(on)
    with open(_cache_path(data_dir), "w", encoding="utf-8") as fh:
        json.dump(c, fh)


def game_running() -> bool:
    """Elite Dangerous is open (either client). An update never restarts the app mid-flight by itself."""
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq EliteDangerous64.exe", "/NH"], capture_output=True,
                             text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "elitedangerous64.exe" in out.lower()


def _python() -> str:
    """A console-less Python for the installer process, next to the one running the app."""
    w = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return w if os.path.exists(w) else sys.executable


def install_now(data_dir: str, folder: str, version: str, spawn=subprocess.Popen) -> str:
    """Hand the downloaded copy to its own installer, in a process of its own: it closes this app, copies the
    new files over it and starts it again without opening a window. Only for the folder this module made."""
    if not (_job.get("state") == "ready" and _job.get("folder") == folder and VERSION_RE.match(version or "")):
        raise ValueError("Download the update first.")
    inst = os.path.join(folder, "tools", "install.py")
    root = os.path.realpath(updates_dir(data_dir))
    if not (os.path.realpath(folder).startswith(root + os.sep) and os.path.isfile(inst)):
        raise ValueError("That download cannot install the app; use Install with Claude.")
    logf = open(os.path.join(data_dir, "update_install.log"), "a", encoding="utf-8")   # noqa: SIM115 - the child owns it
    logf.write(time.strftime("\n%Y-%m-%d %H:%M:%S ") + f"installing {version} from {folder}\n")
    logf.flush()
    env = dict(os.environ, ED_TERRITORY_DATA=data_dir)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    spawn([_python(), "-I", inst, "app", "install", "--no-open"], cwd=folder, env=env, stdout=logf, stderr=logf,
          stdin=subprocess.DEVNULL, close_fds=True, creationflags=flags)
    _job.update(state="installing", note=f"Installing version {version}: the app closes and starts again in about 10 s.")
    return _job["note"]


def auto_tick(data_dir: str, installed: str, in_game=game_running) -> str:
    """One step of "Update by itself", run by the app every few minutes: download a newer version once,
    then install it when the game is closed. Returns what it did, for the app log."""
    if not get_auto(data_dir):
        return ""
    st = check(data_dir, installed)
    job = st["job"]
    if not st["available"] or job["state"] in ("downloading", "unpacking", "installing"):
        return ""
    if job["state"] == "ready" and job.get("version") == st["latest"]:
        if in_game():
            return ""
        return install_now(data_dir, job["folder"], job["version"])
    c = _read_cache(data_dir)
    if job["state"] == "failed" and c.get("auto_failed") == st["latest"]:
        return ""   # one try per version by itself; the bar's Try again is the player's
    if job["state"] == "failed":
        c["auto_failed"] = st["latest"]
        with open(_cache_path(data_dir), "w", encoding="utf-8") as fh:
            json.dump(c, fh)
        return ""
    start_download(data_dir, installed, app=True)
    return f"downloading version {st['latest']}"


# ------------------------------------------------------------ hand to Claude ---

def claude_prompt(folder: str, version: str) -> str:
    """The fixed request Claude gets. Only the folder and version are filled in,
    both made here, never taken from the download's text."""
    return (f"Update EDICT to version {version}. The new copy is already downloaded and "
            f"unpacked in this folder: {folder}\n"
            "Follow install.md in that folder for an update, using that folder as the repo (do not download "
            "it again or git pull). Ask me before closing or restarting COVAS:NEXT, update the EDMC plugin if "
            "I use EDMC and tell me to restart EDMC, update the Claude skill if it is installed, and run "
            "`python tools/install.py update-skill` from that folder so the update skill points to it. "
            "Then verify the new version loaded and tell me what is new from CHANGES.md.")


def open_in_claude(folder: str, version: str) -> str:
    """Start Claude Code in a terminal in the new folder with the prompt.
    Only after the player clicks, and only for the folder this module made."""
    if not (_job.get("state") == "ready" and _job.get("folder") == folder and VERSION_RE.match(version or "")):
        raise ValueError("Download the update first.")
    exe = shutil.which("claude")
    if not exe or os.name != "nt":
        raise ValueError("Claude Code was not found on this PC. Copy the prompt into Claude instead.")
    # A small launcher in the new folder: quoting a long prompt through
    # "start" and "cmd /k" directly is fragile.
    prompt = claude_prompt(folder, version).replace('"', "'").replace("\n", " ").replace("%", "%%")
    launcher = os.path.join(folder, "update-with-claude.cmd")
    with open(launcher, "w", encoding="utf-8", newline="") as fh:
        fh.write(f'@echo off\r\ncd /d "{folder}"\r\n"{exe}" "{prompt}"\r\n')
    subprocess.Popen(["cmd", "/c", "start", "", launcher], cwd=folder,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "Claude Code is opening in a new window with the update request. It asks before closing any app."


def open_folder(folder: str) -> str:
    if _job.get("folder") != folder or not os.path.isdir(folder):
        raise ValueError("No downloaded update to show.")
    if os.name == "nt":
        os.startfile(folder)  # noqa: S606 - a folder this module created
    return "Opened the folder."
