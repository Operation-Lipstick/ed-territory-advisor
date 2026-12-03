"""Build the standalone skill folder and the share zip from this repo.

  python tools/build.py

Outputs (both ignored by git):
  dist/elite-territory/          drop into ~/.claude/skills/ (standalone skill)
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
# Personal files that must never be copied into a build: campaign data, the
# squadron token (sync.json) and the create key.
PRIVATE = ("__pycache__", "*.pyc", "campaign.json", "snapshot.json", "report.txt", "sync.json",
           "outbox.jsonl", "team_*", "create_key.txt", "tick.json", "live.db", "live.db-wal", "live.db-shm", "no_live.txt", "no_dashboard.txt", "dash_token.txt", "dash_port.txt", "addresses.json", "missions_open.json", "model.json", "observations.jsonl", "outcomes.jsonl", "scenarios",
           "node_modules", ".wrangler")
IGNORE = shutil.ignore_patterns(*PRIVATE)


def _private(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in PRIVATE)


def build_skill() -> None:
    shutil.rmtree(SKILL_OUT, ignore_errors=True)
    shutil.copytree(SKILL_SRC, SKILL_OUT, ignore=IGNORE)
    # Standalone layout keeps the COVAS:NEXT plugin inside the skill folder,
    # where scripts/ed_territory.py looks for the shared core first.
    shutil.copytree(COVAS_SRC, os.path.join(SKILL_OUT, "covas-plugin"), ignore=IGNORE)
    shutil.copy(os.path.join(ROOT, "README.md"), SKILL_OUT)


def build_zip() -> str:
    out = os.path.join(DIST, "ED-Territory-Advisor.zip")
    top = "ED-Territory-Advisor"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(ROOT, "README.md"), f"{top}/README.md")
        z.write(os.path.join(ROOT, "CHANGES.md"), f"{top}/CHANGES.md")
        z.write(os.path.join(COVAS_SRC, "character-prompt.txt"), f"{top}/character-prompt.txt")
        for base, prefix in ((os.path.join(COVAS_SRC, "EDTerritory"), "EDTerritory"),
                             (SKILL_OUT, "elite-territory")):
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
    print("skill:", SKILL_OUT)
    print("zip:  ", build_zip())
