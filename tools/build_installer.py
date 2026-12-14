"""Build the Windows installer for the Territory Advisor app with Inno Setup.

  python tools/build_installer.py            -> dist/TerritoryAdvisor-Setup-<version>.exe
  python tools/build_installer.py --test     -> a test build: own AppId, "(test)" Start menu name, never stops
                                                or removes anything of the real app
  python tools/build_installer.py --stage    -> stage the files and write the script only, no compile

Everything comes from this PC; nothing is downloaded:
  runtime        this Python 3.14's own files and standard library (no site-packages, no Tk, no tests)
  packages       each optional part's packages and everything they depend on, copied from site-packages
                 and sorted by the installer parts that need them
  speech model   faster-whisper base.en from the Hugging Face cache, if it is there
  extras         the COVAS:NEXT plugin, the EDMC plugin, the elite-territory and ed-pilot skills, already built
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from importlib import metadata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build  # noqa: E402

APP_SRC = os.path.join(ROOT, "covas-plugin", "EDTerritory")
OUT = os.path.join(ROOT, "dist", "installer")
STAGE = os.path.join(OUT, "stage")
ISCC = [r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe")]
MODEL = "models--Systran--faster-whisper-base.en"

# Installer part -> the packages it brings (their dependencies come along).
PARTS = {
    r"voice\edge": ["edge-tts"],
    r"voice\sapi": ["pywin32"],
    "listen": ["sounddevice", "faster-whisper"],
    "pilot": ["vgamepad", "opencv-python", "numpy"],
}
LIB_SKIP = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "__pycache__", "lib2to3"}
DLL_SKIP = ("_tkinter", "tcl", "tk")


def _norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _requires(dist: metadata.Distribution) -> list[str]:
    from pip._vendor.packaging.requirements import Requirement
    out = []
    for r in dist.requires or []:
        req = Requirement(r)
        if req.marker and not req.marker.evaluate({"extra": ""}):
            continue
        out.append(req.name)
    return out


def closure(roots: list[str]) -> set[str]:
    seen: set[str] = set()
    todo = list(roots)
    while todo:
        n = _norm(todo.pop())
        if n in seen:
            continue
        seen.add(n)
        todo += _requires(metadata.distribution(n))
    return seen


def copy_dist(name: str, dest: str, copy: bool = True) -> int:
    """A distribution's files (its RECORD) under its site-packages folder, with its dist-info. Bytes copied."""
    d = metadata.distribution(name)
    root = os.path.realpath(str(d.locate_file("")))
    size = 0
    for f in d.files or []:
        src = os.path.realpath(str(d.locate_file(f)))
        rel = os.path.relpath(src, root)
        if rel.startswith("..") or "__pycache__" in rel or rel.endswith(".pyc") or not os.path.isfile(src):
            continue
        if copy:
            dst = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        size += os.path.getsize(src)
    return size


def stage_runtime() -> int:
    base = sys.base_prefix
    if sys.version_info[:2] != (3, 14):
        raise SystemExit("Build with Python 3.14: the pilot's pad needs 3.14 and the runtime is this Python.")
    dst = os.path.join(STAGE, "runtime")
    os.makedirs(dst)
    size = 0
    for f in os.listdir(base):
        p = os.path.join(base, f)
        if os.path.isfile(p) and (f.lower().endswith((".exe", ".dll")) or f.upper().startswith("LICENSE")):
            if f.lower() in ("python.exe", "pythonw.exe") or f.lower().endswith(".dll") or f.upper().startswith("LICENSE"):
                shutil.copy2(p, dst)
                size += os.path.getsize(p)
    for f in os.listdir(os.path.join(base, "DLLs")):
        if f.lower().startswith(DLL_SKIP):
            continue
        p = os.path.join(base, "DLLs", f)
        if os.path.isfile(p):
            os.makedirs(os.path.join(dst, "DLLs"), exist_ok=True)
            shutil.copy2(p, os.path.join(dst, "DLLs"))
            size += os.path.getsize(p)
    lib = os.path.join(base, "Lib")
    for dirpath, dirnames, files in os.walk(lib):
        dirnames[:] = [d for d in dirnames if d not in LIB_SKIP]
        rel = os.path.relpath(dirpath, lib)
        for f in files:
            if f.endswith(".pyc"):
                continue
            os.makedirs(os.path.join(dst, "Lib", rel), exist_ok=True)
            shutil.copy2(os.path.join(dirpath, f), os.path.join(dst, "Lib", rel, f))
            size += os.path.getsize(os.path.join(dirpath, f))
    os.makedirs(os.path.join(dst, "Lib", "site-packages"), exist_ok=True)
    return size


def stage_packages(copy: bool = True) -> tuple[dict[str, list[str]], dict[str, int]]:
    """Each distribution goes to a folder named after the set of parts that need it."""
    need: dict[str, set[str]] = {}
    for part, roots in PARTS.items():
        for n in closure(roots):
            need.setdefault(n, set()).add(part)
    groups: dict[str, list[str]] = {}
    sizes: dict[str, int] = {p: 0 for p in PARTS}
    for n, parts in sorted(need.items()):
        key = " ".join(sorted(parts))
        folder = "pkgs-" + "-".join(sorted(p.replace("\\", "_") for p in parts))
        b = copy_dist(n, os.path.join(STAGE, folder), copy)
        groups.setdefault(key, []).append(folder)
        for p in parts:
            sizes[p] += b
    return {k: sorted(set(v)) for k, v in groups.items()}, sizes


def stage_payload() -> None:
    """The app and the extras in the share zip's layout, with tools/install.py, which installs them."""
    build.build_skill()
    build.build_pilot()
    build.build_edmc()
    pay = os.path.join(STAGE, "payload")
    shutil.copytree(APP_SRC, os.path.join(pay, "EDTerritory"), ignore=build.IGNORE)
    shutil.copytree(build.EDMC_OUT, os.path.join(pay, "EDMC", "EDTerritory"), ignore=build.IGNORE)
    shutil.copytree(build.SKILL_OUT, os.path.join(pay, "elite-territory"), ignore=build.IGNORE)
    shutil.copytree(build.PILOT_OUT, os.path.join(pay, "ed-pilot"), ignore=build.IGNORE)
    os.makedirs(os.path.join(pay, "tools"))
    shutil.copy2(os.path.join(ROOT, "tools", "install.py"), os.path.join(pay, "tools", "install.py"))
    for f in ("README.md", "CHANGES.md"):
        shutil.copy2(os.path.join(ROOT, f), pay)


def stage_model() -> int:
    src = os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub", MODEL)
    if not os.path.isdir(os.path.join(src, "snapshots")):
        return 0
    dst = os.path.join(STAGE, "model", MODEL)
    size = 0
    for sub in ("refs", "snapshots"):   # the snapshot files themselves (links resolved), not the blobs again
        for dirpath, _, files in os.walk(os.path.join(src, sub)):
            rel = os.path.relpath(dirpath, src)
            os.makedirs(os.path.join(dst, rel), exist_ok=True)
            for f in files:
                shutil.copy2(os.path.realpath(os.path.join(dirpath, f)), os.path.join(dst, rel, f))
                size += os.path.getsize(os.path.join(dst, rel, f))
    return size


def mb(n: int) -> str:
    return f"{n / 1048576:.0f} MB"


def write_iss(version: str, groups: dict[str, list[str]], sizes: dict[str, int], model: int, test: bool) -> str:
    tmpl = open(os.path.join(ROOT, "installer", "TerritoryAdvisor.iss.in"), encoding="utf-8").read()
    files = []
    for key, folders in sorted(groups.items()):
        for f in folders:
            files.append(f'Source: "stage\\{f}\\*"; DestDir: "{{app}}\\runtime\\Lib\\site-packages"; '
                         f'Components: {key}; Flags: ignoreversion recursesubdirs createallsubdirs')
    if model:
        files.append(f'Source: "stage\\model\\{MODEL}\\*"; DestDir: "{{%USERPROFILE}}\\.cache\\huggingface\\hub\\{MODEL}"; '
                     'Components: listen\\model; Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist '
                     'uninsneveruninstall')
    out = (tmpl.replace("@VERSION@", version)
           .replace("@TEST@", "1" if test else "0")
           .replace("@PACKAGE_FILES@", "\n".join(files))
           .replace("@MB_EDGE@", mb(sizes[r"voice\edge"])).replace("@MB_SAPI@", mb(sizes[r"voice\sapi"]))
           .replace("@MB_LISTEN@", mb(sizes["listen"])).replace("@MB_PILOT@", mb(sizes["pilot"]))
           .replace("@MB_MODEL@", mb(model)).replace("@HAS_MODEL@", "1" if model else "0"))
    p = os.path.join(OUT, "TerritoryAdvisor.iss")
    with open(p, "w", encoding="utf-8-sig") as fh:   # Inno reads UTF-8 with a BOM
        fh.write(out)
    shutil.copy2(os.path.join(ROOT, "installer", "before.txt"), os.path.join(OUT, "before.txt"))
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--stage", action="store_true")
    ap.add_argument("--reuse", action="store_true", help="keep the staged runtime, packages and model (slow to copy)")
    a = ap.parse_args()
    with open(os.path.join(APP_SRC, "manifest.json"), encoding="utf-8") as fh:
        version = json.load(fh)["version"]
    reuse = a.reuse and os.path.isdir(os.path.join(STAGE, "runtime"))
    if reuse:
        for d in ("payload",):
            shutil.rmtree(os.path.join(STAGE, d), ignore_errors=True)
    else:
        shutil.rmtree(STAGE, ignore_errors=True)
        os.makedirs(STAGE)
        print("runtime :", mb(stage_runtime()), flush=True)
    groups, sizes = stage_packages(copy=not reuse)
    for p, n in sizes.items():
        print(f"{p:11}:", mb(n), flush=True)
    model = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(os.path.join(STAGE, "model"))
                for f in fs) if reuse else stage_model()
    print("model   :", mb(model) if model else "not on this PC (downloaded on first use)", flush=True)
    stage_payload()
    sys.path.insert(0, APP_SRC)
    import ed_territory_app as tapp
    tapp.icon_file(STAGE)   # writes stage/app.ico
    iss = write_iss(version, groups, sizes, model, a.test)
    print("script  :", iss, flush=True)
    if a.stage:
        return
    exe = next((c for c in ISCC if os.path.isfile(c)), None)
    if not exe:
        raise SystemExit("Inno Setup 6 (ISCC.exe) not found.")
    r = subprocess.run([exe, "/Q", iss], cwd=OUT)
    if r.returncode:
        raise SystemExit(f"ISCC failed ({r.returncode}).")
    name = f"TerritoryAdvisor-Setup-{version}{'-test' if a.test else ''}.exe"
    print("setup   :", os.path.join(ROOT, "dist", name), mb(os.path.getsize(os.path.join(ROOT, "dist", name))))


if __name__ == "__main__":
    main()
