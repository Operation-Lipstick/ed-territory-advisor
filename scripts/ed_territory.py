"""Command line front end for the territory advisor (used by the Claude skill).

  python ed_territory.py brief [SYSTEM] [--json]
  python ed_territory.py region CENTER [--radius 20] [--faction NAME]
  python ed_territory.py campaign [--our-faction X] [--target-faction Y] [--our-power P] [--target-power Q] [--goal G] [--home H]
  python ed_territory.py log SYSTEM FACTION ACTIVITY [--note N]
  python ed_territory.py playbook [TOPIC]

Campaign data is stored where COVAS:NEXT keeps it if the plugin is installed,
so Claude and the in-game assistant share one campaign.
"""

import argparse
import json
import os
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(SKILL_DIR, "covas-plugin", "EDTerritory")
sys.path.insert(0, CORE_DIR)

import ed_territory_core as core  # noqa: E402


def shared_data_dir() -> str:
    appdata = os.environ.get("APPDATA", "")
    covas = os.path.join(appdata, "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(SKILL_DIR, "data")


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


if __name__ == "__main__":
    main()
