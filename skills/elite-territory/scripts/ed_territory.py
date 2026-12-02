"""Command line front end for the territory advisor (used by the Claude skill).

  python ed_territory.py brief [SYSTEM] [--json]
  python ed_territory.py region CENTER [--radius 20] [--faction NAME]
  python ed_territory.py campaign [--our-faction X] [--target-faction Y] [--our-power P] [--target-power Q] [--goal G] [--home H]
  python ed_territory.py log SYSTEM FACTION ACTIVITY [--note N]
  python ed_territory.py playbook [TOPIC]
  python ed_territory.py targets [list|add|remove|clear|next] [SYSTEM]
  python ed_territory.py goal [ACTIVITY COUNT] [--faction F] [--system S]
  python ed_territory.py changes        (no AI needed; safe to schedule after the daily tick)

Campaign data is stored where COVAS:NEXT keeps it if the plugin is installed,
so Claude and the in-game assistant share one campaign.
"""

import argparse
import json
import os
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The shared core sits in a different place depending on how this was installed.
_CORE_CANDIDATES = [
    os.path.join(SKILL_DIR, "covas-plugin", "EDTerritory"),                 # standalone skill
    os.path.join(SKILL_DIR, "..", "..", "covas-plugin", "EDTerritory"),     # Claude Code plugin / repo
    os.path.join(os.environ.get("APPDATA", ""), "com.covas-next.ui", "plugins", "EDTerritory"),  # COVAS:NEXT
]
for _c in _CORE_CANDIDATES:
    if os.path.isfile(os.path.join(_c, "ed_territory_core.py")):
        sys.path.insert(0, os.path.abspath(_c))
        break
else:
    sys.exit("ed_territory_core.py not found. Reinstall the skill or plugin.")

import ed_territory_core as core  # noqa: E402


def shared_data_dir() -> str:
    appdata = os.environ.get("APPDATA", "")
    covas = os.path.join(appdata, "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("brief")
    b.add_argument("system", nargs="?", default="")
    b.add_argument("--json", action="store_true")

    r = sub.add_parser("region")
    r.add_argument("center")
    r.add_argument("--radius", type=float, default=20)
    r.add_argument("--faction", default="")

    c = sub.add_parser("campaign")
    for f in ("our-faction", "target-faction", "our-power", "target-power", "goal", "home"):
        c.add_argument(f"--{f}", default="")

    lg = sub.add_parser("log")
    lg.add_argument("system")
    lg.add_argument("faction")
    lg.add_argument("activity")
    lg.add_argument("--note", default="")

    pb = sub.add_parser("playbook")
    pb.add_argument("topic", nargs="?", default="")

    t = sub.add_parser("targets")
    t.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove", "clear", "next"])
    t.add_argument("system", nargs="?", default="")

    sub.add_parser("changes")

    g = sub.add_parser("goal")
    g.add_argument("activity", nargs="?", default="")
    g.add_argument("count", nargs="?", type=int, default=0)
    g.add_argument("--faction", default="")
    g.add_argument("--system", default="")

    a = p.parse_args()
    data_dir = os.environ.get("ED_TERRITORY_DATA") or shared_data_dir()

    if a.cmd == "brief":
        data = core.get_system(a.system or None)
        if not data:
            sys.exit("No data for that system.")
        camp = core.load_campaign(data_dir)
        res = core.analyze(data, camp)
        if a.json:
            print(json.dumps(res, indent=2))
        else:
            print(core.format_brief(res, core.powerplay_brief(res.get("powerplay"), camp)))
    elif a.cmd == "region":
        camp = core.load_campaign(data_dir)
        print(core.format_region(core.region_scan(a.center, a.radius, a.faction or camp.get("target_faction"))))
    elif a.cmd == "campaign":
        fields = {
            "our_faction": a.our_faction, "target_faction": a.target_faction,
            "our_power": a.our_power, "target_power": a.target_power,
            "goal": a.goal, "home_system": a.home,
        }
        camp = core.update_campaign(data_dir, **fields)
        print(json.dumps(camp, indent=2))
    elif a.cmd == "log":
        core.log_op(a.system, a.faction, a.activity, a.note, data_dir)
        print("logged")
    elif a.cmd == "playbook":
        print(core.playbook(a.topic or None))
    elif a.cmd == "targets":
        if a.action == "next":
            loc = core.last_location() or {}
            print(core.next_target(loc.get("StarSystem"), data_dir) or "No target systems saved.")
        else:
            print(core.targets(a.action, a.system, data_dir))
    elif a.cmd == "changes":
        print(core.changes(data_dir))
    elif a.cmd == "goal":
        if a.activity and a.count:
            print(core.set_goal(a.activity, a.count, a.faction, a.system, data_dir))
        else:
            print(core.goal_status(data_dir))


if __name__ == "__main__":
    main()
