"""Build the standalone skill folder and the share zip from this repo.

  python tools/build.py

Outputs (all ignored by git):
  dist/elite-territory/          drop into ~/.claude/skills/ (standalone skill)
  dist/ed-pilot/                 drop into ~/.claude/skills/ (flying skill, optional)
  dist/EDMC/EDTerritory/         drop into EDMC's plugins folder
  dist/ED-Territory-Advisor.zip  for people who do not use git

The repo itself is the Claude Code plugin; nothing needs building for that.
"""

import os
import shutil
import fnmatch
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
SKILL_OUT = os.path.join(DIST, "elite-territory")
COVAS_SRC = os.path.join(ROOT, "covas-plugin")
SKILL_SRC = os.path.join(ROOT, "skills", "elite-territory")
PILOT_SRC = os.path.join(ROOT, "skills", "ed-pilot")
PILOT_OUT = os.path.join(DIST, "ed-pilot")
# Personal files that must never be copied into a build: campaign data, the
# squadron token (sync.json) and the create key.
PRIVATE = ("__pycache__", "*.pyc", "campaign.json", "snapshot.json", "report.txt", "sync.json",
           "outbox.jsonl", "team_*", "create_key.txt", "tick.json", "live.db", "live.db-wal", "live.db-shm", "state.db*", "no_live.txt", "no_dashboard.txt", "dash_token.txt", "dash_port.txt", "addresses.json", "missions_open.json", "model.json", "observations.jsonl", "outcomes.jsonl", "scenarios",
           "sim_history.jsonl", "stations.json", "pp_seen.json", "merits_log.json", "seen_events.json",
           "covas_alive.txt", "map_colors.json", "map_bookmarks.json", "market_cache.json", "bodies.json", "tour.json", "route_log.json", "link.dat", "map_snapshot.gz*", "sysview", "trips.json", "builds_local.json", "seed_stage.db*", "seed_*.json.gz*", "*.tmp", "node_modules", ".wrangler")


def _gitignored() -> tuple[str, ...]:
    """The plain names in .gitignore, so a data file listed there stays out of builds as well. Lines with a folder
    in them are left out on purpose: a squadron may bake its server.txt into its own zip (docs/SQUADRON.md)."""
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
        names = [ln.strip().rstrip("/") for ln in fh]
    return tuple(n for n in names if n and not n.startswith(("#", "!")) and "/" not in n)


PRIVATE += _gitignored()
IGNORE = shutil.ignore_patterns(*PRIVATE)
EDMC_SRC = os.path.join(ROOT, "edmc-plugin", "EDTerritory")
EDMC_OUT = os.path.join(DIST, "EDMC", "EDTerritory")
# What the EDMC plugin needs next to its load.py: every shared module, since the dashboard imports most of them.
EDMC_SHARED = tuple(sorted(f for f in os.listdir(os.path.join(COVAS_SRC, "EDTerritory"))
                           if f.startswith("ed_territory_") and f.endswith((".py", ".ps1")))) + ("playbook.md", "dashboard")


def build_edmc() -> None:
    shutil.rmtree(EDMC_OUT, ignore_errors=True)
    shutil.copytree(EDMC_SRC, EDMC_OUT, ignore=IGNORE)
    src = os.path.join(COVAS_SRC, "EDTerritory")
    for name in EDMC_SHARED:
        p = os.path.join(src, name)
        if os.path.isdir(p):
            shutil.copytree(p, os.path.join(EDMC_OUT, name), ignore=IGNORE)
        elif os.path.exists(p):
            shutil.copy(p, EDMC_OUT)


def _private(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in PRIVATE)


def build_skill() -> None:
    shutil.rmtree(SKILL_OUT, ignore_errors=True)
    shutil.copytree(SKILL_SRC, SKILL_OUT, ignore=IGNORE)
    # Standalone layout keeps the COVAS:NEXT plugin inside the skill folder,
    # where scripts/ed_territory.py looks for the shared core first.
    shutil.copytree(COVAS_SRC, os.path.join(SKILL_OUT, "covas-plugin"), ignore=IGNORE)
    shutil.copy(os.path.join(ROOT, "README.md"), SKILL_OUT)


def build_pilot() -> None:
    # The pilot's memory, logs and plans live in %LOCALAPPDATA%\EDPilot, never in the skill folder.
    shutil.rmtree(PILOT_OUT, ignore_errors=True)
    shutil.copytree(PILOT_SRC, PILOT_OUT, ignore=shutil.ignore_patterns(*PRIVATE, "logs", "plans", "memory", "*.bak*"))


def build_zip() -> str:
    out = os.path.join(DIST, "ED-Territory-Advisor.zip")
    top = "ED-Territory-Advisor"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(ROOT, "README.md"), f"{top}/README.md")
        z.write(os.path.join(ROOT, "CHANGES.md"), f"{top}/CHANGES.md")
        z.write(os.path.join(ROOT, "Install EDICT.cmd"), f"{top}/Install EDICT.cmd")
        z.write(os.path.join(ROOT, "tools", "install.py"), f"{top}/tools/install.py")
        z.write(os.path.join(COVAS_SRC, "character-prompt.txt"), f"{top}/character-prompt.txt")
        for f in ("character-block.txt", "default-character.txt"):
            z.write(os.path.join(COVAS_SRC, f), f"{top}/{f}")
        for base, prefix in ((os.path.join(COVAS_SRC, "EDTerritory"), "EDTerritory"),
                             (SKILL_OUT, "elite-territory"), (PILOT_OUT, "ed-pilot"), (EDMC_OUT, "EDMC/EDTerritory")):
            for dirpath, dirnames, files in os.walk(base):
                dirnames[:] = [d for d in dirnames if not _private(d)]
                for f in files:
                    if _private(f):
                        continue
                    p = os.path.join(dirpath, f)
                    rel = os.path.relpath(p, base).replace(os.sep, "/")
                    z.write(p, f"{top}/{prefix}/{rel}")
    return out


if __name__ == "__main__":
    os.makedirs(DIST, exist_ok=True)
    build_skill()
    build_pilot()
    build_edmc()
    print("skill:", SKILL_OUT)
    print("pilot:", PILOT_OUT)
    print("edmc: ", EDMC_OUT)
    print("zip:  ", build_zip())
