"""Update check and download for the dashboard's update bar.

Checks the version on GitHub at most every few hours (one small public file,
nothing about the player is sent), downloads the newest copy only when the
player clicks Download, unpacks it into its own folder, and hands Claude a
fixed prompt to install it with the repo's installer, which asks before it
closes or restarts anything.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile

REPO = "Operation-Lipstick/ed-territory-advisor"
MANIFEST_URL = f"https://raw.githubusercontent.com/{REPO}/main/covas-plugin/EDTerritory/manifest.json"
CHANGES_URL = f"https://raw.githubusercontent.com/{REPO}/main/CHANGES.md"
ZIP_URL = f"https://github.com/{REPO}/archive/refs/heads/main.zip"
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


def _headline(changes: str, version: str) -> str:
    """The title of the newest changelog entry, if it is for that version."""
    m = re.search(r"^## (\d[\d.]*):\s*(.+)$", changes, re.M)
    if m and m.group(1) == version:
        return re.sub(r"[^\w .,'()+-]", "", m.group(2))[:80]
    return ""


def check(data_dir: str, installed: str, force: bool = False, network: bool = True) -> dict:
    """The newest version on GitHub, cached. Never raises. With network off
    it only reads the cache, so it is safe in a request handler."""
    c = _read_cache(data_dir)
    if network and (force or time.time() - float(c.get("checked") or 0) > CHECK_EVERY_S):
        c["checked"] = time.time()
        try:
            m = json.loads(_fetch(_url("ED_TERRITORY_UPDATE_URL", MANIFEST_URL), 200_000).decode("utf-8"))
            latest = str(m.get("version") or "")
            if VERSION_RE.match(latest):
                c["latest"], c["error"] = latest, ""
                try:
                    c["title"] = _headline(_fetch(_url("ED_TERRITORY_CHANGES_URL", CHANGES_URL), 8000)
                                           .decode("utf-8", "replace"), latest)
                except (OSError, ValueError):
                    c["title"] = ""
        except (OSError, ValueError) as e:
            c["error"] = f"could not reach GitHub ({e.__class__.__name__})"
        try:
            with open(_cache_path(data_dir), "w", encoding="utf-8") as fh:
                json.dump(c, fh)
        except OSError:
            pass
    latest = c.get("latest")
    return {"installed": installed, "latest": latest, "title": c.get("title") or "",
            "available": bool(latest and _vt(latest) > _vt(installed)), "error": c.get("error") or "",
            "page": PAGE_URL, "job": dict(_job), "claude_cli": bool(shutil.which("claude"))}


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


def _download(data_dir: str, installed: str = "") -> None:
    tmp_zip = os.path.join(data_dir, "update_download.zip")
    try:
        _job.update(state="downloading", note="Downloading the newest version from GitHub.")
        req = urllib.request.Request(_url("ED_TERRITORY_ZIP_URL", ZIP_URL), headers={"User-Agent": UA})
        size = 0
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp_zip, "wb") as out:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ZIP:
                    raise ValueError("the download is larger than expected")
                out.write(chunk)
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
        if installed and _vt(ver) <= _vt(installed):
            raise ValueError(f"GitHub's copy is version {ver}, not newer than yours ({installed}). Try again later")
        dest = os.path.join(_target_root(), f"ed-territory-advisor-{ver}")
        if os.path.exists(dest):
            dest = f"{dest}-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.move(src, dest)
        shutil.rmtree(stage, ignore_errors=True)
        _job.update(state="ready", version=ver, folder=dest,
                    note=f"Version {ver} is downloaded to {dest}. Ask Claude to install it.")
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


def start_download(data_dir: str, installed: str = "") -> dict:
    with _lock:
        if _job["state"] in ("downloading", "unpacking"):
            return dict(_job)
        _job.update(state="downloading", note="Starting the download.", folder="", version="")
        threading.Thread(target=_download, args=(data_dir, installed), daemon=True, name="ed-territory-update").start()
        return dict(_job)


# ------------------------------------------------------------ hand to Claude ---

def claude_prompt(folder: str, version: str) -> str:
    """The fixed request Claude gets. Only the folder and version are filled in,
    both made here, never taken from the download's text."""
    return (f"Update ED Territory Advisor to version {version}. The new copy is already downloaded and "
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
