"""Command line front end for the territory advisor (used by the Claude skill).

  python ed_territory.py brief [SYSTEM] [--json]
  python ed_territory.py region CENTER [--radius 20] [--faction NAME]
  python ed_territory.py campaign [--our-faction X] [--target-faction Y] [--our-power P] [--target-power Q] [--goal G] [--home H]
  python ed_territory.py log SYSTEM FACTION ACTIVITY [--note N]
  python ed_territory.py playbook [TOPIC]
  python ed_territory.py targets [list|add|remove|clear|next] [SYSTEM]
  python ed_territory.py goal [ACTIVITY COUNT] [--faction F] [--system S]
  python ed_territory.py changes        (no AI needed; safe to schedule after the daily tick)
  python ed_territory.py squadron [status|create|join|leave|invite|new-code|remove|promote|demote|sync] [ARG]
  python ed_territory.py live [listen|status|system|faction|power|region|alerts|history] [ARG] [--minutes N] [--radius R]
  python ed_territory.py dashboard [--no-open] [--no-live]   (the dashboard without COVAS:NEXT)
  python ed_territory.py map [open|seed] [spansh|edsm|status|remove] [--file F] [--keep] [--force]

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
import ed_territory_sim as sim  # noqa: E402
import ed_territory_sync as sync  # noqa: E402
import ed_territory_live as live  # noqa: E402
import ed_territory_dash as dash  # noqa: E402
import ed_territory_seed as tseed  # noqa: E402


def shared_data_dir() -> str:
    appdata = os.environ.get("APPDATA", "")
    covas = os.path.join(appdata, "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def run_map_seed(a, data_dir: str) -> None:
    """ed_territory.py map seed spansh|edsm|status|remove"""
    import threading
    import time
    if a.what == "status":
        info = tseed.seed_info(data_dir)
        if not info:
            print("No seed imported. Choices: spansh (full, with Powerplay, about 4.7 GB download), "
                  "edsm (smaller, no Powerplay, about 540 MB), or live only (no download).")
        else:
            print(json.dumps(info, indent=2))
        return
    if a.what == "remove":
        print(tseed.remove_seed(data_dir)["note"])
        return
    job = tseed.Job(a.what)
    t = threading.Thread(target=tseed.run, args=(a.what, data_dir, job),
                         kwargs={"path": a.file or None, "keep": a.keep, "force": a.force}, daemon=True)
    t.start()
    print(f"Seeding the map from {tseed.SOURCES[a.what]['label']}. Ctrl+C cancels.", flush=True)
    try:
        while t.is_alive():
            t.join(5)
            d = job.to_dict()
            pct = f"{round(d['progress'] * 100)}%" if d["progress"] is not None else "..."
            print(f"  {d['phase']} {pct}, {d['systems']:,} systems read", flush=True)
    except KeyboardInterrupt:
        if job.phase == "saving":
            print("Saving has started; letting it finish.", flush=True)
        job.cancel.set()
        t.join()
    d = job.to_dict()
    print(d["note"] or d["error"] or d["state"])
    if d["state"] == "error":
        sys.exit(1)


def run_live(a, data_dir: str) -> None:
    if a.action == "listen":
        import time
        def show(msg, alerts):
            for level, text in alerts:
                print(("ALERT " if level == "major" else "note  ") + text, flush=True)
        lst = live.Listener(data_dir, on_message=show).start()
        print(f"Listening to EDDN, saving to {live.db_path(data_dir)}. Ctrl+C to stop.", flush=True)
        end = time.time() + a.minutes * 60 if a.minutes else None
        try:
            while end is None or time.time() < end:
                time.sleep(30)
                print(f"  heard {lst.heard:,} messages, kept {lst.kept:,} system reports", flush=True)
        except KeyboardInterrupt:
            pass
        lst.stop()
        time.sleep(1.5)
        print(live.format_status(data_dir))
        return
    if a.action in ("system", "faction", "power", "region", "history") and not a.arg:
        sys.exit(f"live {a.action} needs a name.")
    if a.action == "status":
        print(live.format_status(data_dir))
    elif a.action == "system":
        rec = live.lookup(a.arg, data_dir, unconfirmed=True)
        if not rec:
            sys.exit("Not heard live yet.")
        if not rec["confirmed"]:
            print("One report so far, not yet confirmed by a second player. Treat with care.")
        camp = core.load_campaign(data_dir)
        res = core.analyze(rec, camp)
        print(core.format_brief(res, core.powerplay_brief(res.get("powerplay"), camp)))
    elif a.action == "faction":
        print(live.format_presence(a.arg, data_dir, limit=50))
    elif a.action == "power":
        print(live.format_power(a.arg, data_dir, limit=30))
    elif a.action == "region":
        print(live.format_region(a.arg, a.radius, data_dir, limit=60))
    elif a.action == "alerts":
        rows = live.recent_alerts(data_dir, hours=24 * 7, limit=50)
        print("\n".join(f"{r['utc']} {r['level']}: {r['text']}" for r in rows) or "No alerts in the last week.")
    elif a.action == "history":
        for h in live.history(a.arg, data_dir, limit=30):
            top = ", ".join(f"{f} {i}" for f, i in sorted(h["inf"].items(), key=lambda kv: -kv[1])[:4])
            print(f"{h['updated']}: {h['controller']} controls; {top}")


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
    for f in ("our-faction", "target-faction", "our-power", "target-power", "goal", "home", "strategy"):
        c.add_argument(f"--{f}", default="")

    sc = sub.add_parser("scenario", help="export a scenario JSON from live data")
    sc.add_argument("system", nargs="?", default="")
    sc.add_argument("-o", "--out", default="")
    sc.add_argument("--goal", choices=["flip", "unseat"], default="flip")
    sc.add_argument("--commanders", type=int, default=3)
    sc.add_argument("--hours", type=float, default=1.5)
    sc.add_argument("--rate", type=float, default=None, help="work units per commander hour (default: measured, else 4)")

    si = sub.add_parser("simulate", help="run strategies against a scenario file or a system")
    si.add_argument("source", nargs="?", default="", help="scenario .json path, or a system name (empty: current)")
    si.add_argument("--strategies", default="", help="comma list of built-in names, and/or paths to strategy .json files")
    si.add_argument("--days", type=int, default=30)
    si.add_argument("--runs", type=int, default=400)
    si.add_argument("--budget", type=float, default=None, help="effort units per day (default from squadron)")
    si.add_argument("--seed", type=int, default=None)
    si.add_argument("--json", action="store_true")

    pw = sub.add_parser("powerplay", help="simulate Powerplay weeks for a system")
    pw.add_argument("system", nargs="?", default="", help="empty: where you are")
    pw.add_argument("--goal", choices=list(sim.PP_GOALS), default=None, help="default: picked from who controls it")
    pw.add_argument("--commanders", type=int, default=3)
    pw.add_argument("--hours", type=float, default=1.5)
    pw.add_argument("--merits", type=float, default=None, help="merits per commander hour (default: measured, else 1500)")
    pw.add_argument("--weeks", type=int, default=4)
    pw.add_argument("--runs", type=int, default=400)
    pw.add_argument("--seed", type=int, default=None)
    pw.add_argument("--json", action="store_true")

    sw = sub.add_parser("sweep", help="rank every rival system on a power's border with thousands of simulated plans")
    sw.add_argument("--power", default="", help="our power (default: the campaign's power)")
    sw.add_argument("--reach", type=float, default=20.0, help="ly from our systems that counts as the border")
    sw.add_argument("--rivals", default="", help="comma list of rival powers to keep (default: all)")
    sw.add_argument("--commanders", type=int, default=3)
    sw.add_argument("--hours", type=float, default=1.5)
    sw.add_argument("--rate", type=float, default=4.0, help="BGS work units per commander hour")
    sw.add_argument("--merits", type=float, default=None, help="merits per commander hour (default 1500)")
    sw.add_argument("--strategies", type=int, default=60, help="generated strategies per system, on top of the built-ins")
    sw.add_argument("--runs", type=int, default=120, help="runs for the strategies that survive to the last round")
    sw.add_argument("--days", type=int, default=30)
    sw.add_argument("--weeks", type=int, default=4)
    sw.add_argument("--stealth", type=float, default=0.4, help="footprint penalty; higher favours quieter plans")
    sw.add_argument("--max-systems", type=int, default=400, help="systems that get the BGS search")
    sw.add_argument("--workers", type=int, default=None)
    sw.add_argument("--seed", type=int, default=1)
    sw.add_argument("--top", type=int, default=15)
    sw.add_argument("--combat", choices=["avoid", "allow"], default="avoid",
                    help="avoid (default): missions first, elections only, no bounty hunting")
    sw.add_argument("--plus", type=float, default=2.0, help="average + of influence per mission, for mission counts")
    sw.add_argument("--plans", type=int, default=5, help="mission plans to print")
    sw.add_argument("--json", action="store_true")

    pn = sub.add_parser("plans", help="per-system campaign plans from a sweep, and the daily review")
    pn.add_argument("action", nargs="?", default="list",
                    choices=["list", "show", "apply", "review", "switch", "pause", "resume", "remove", "export", "import", "auto"])
    pn.add_argument("args", nargs="*", help="apply: systems (default the top picks). show/review/switch/pause/resume/remove: a system. export/import: a file")
    pn.add_argument("--from", dest="src", default="", help="sweep file for apply (default: the latest)")
    pn.add_argument("--top", type=int, default=8, help="apply: how many top picks when no systems are named")
    pn.add_argument("--runs", type=int, default=150, help="review: simulated runs per strategy")
    pn.add_argument("--active", type=int, default=1, help="apply: plans that start now; the rest wait in the queue")

    sub.add_parser("rates", help="what the squadron really does per hour, from the work log")
    pl = sub.add_parser("pp-learning", help="should the Powerplay model also learn from the live feed")
    pl.add_argument("source", nargs="?", choices=["feed", "squadron"],
                    help="feed: also learn from the live feed (faster, unverified). squadron: own and teammates' jumps only")
    sub.add_parser("strategies", help="list built-in strategies")
    sub.add_parser("calibrate", help="refit the model from collected observations")
    sub.add_parser("learnings", help="what the model has learned so far")

    oc = sub.add_parser("outcome", help="record a real campaign result")
    oc.add_argument("system")
    oc.add_argument("strategy")
    oc.add_argument("result", choices=["success", "fail"])
    oc.add_argument("--days", type=int, default=None)
    oc.add_argument("--note", default="")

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
    ac = sub.add_parser("active", help="missions you carry now, what they need, and the nearest markets for their goods")
    ac.add_argument("--json", action="store_true")
    bo = sub.add_parser("bodies", help="where each scanned body in a system is now, from its orbit in the journal")
    bo.add_argument("system", nargs="?", default="", help="system name; empty means where you are")
    bo.add_argument("--json", action="store_true")
    gt = sub.add_parser("goto", help="resolve a station, outpost, settlement or planet in this system for the autopilot")
    gt.add_argument("name")
    gt.add_argument("--json", action="store_true")
    sp = sub.add_parser("scspeed", help="measure this ship's supercruise times from past legs in the journals (fetches body data from Spansh)")
    sp.add_argument("--json", action="store_true")
    cc = sub.add_parser("course", help="for the autopilot: the ship's grid point from the last Navigation panel reading, its heading, and the line to the locked destination")
    cc.add_argument("--json", action="store_true")
    al = sub.add_parser("align", help="for the autopilot: point the ship at the locked destination by its grid heading (start, step, mark)")
    al.add_argument("step", choices=("start", "step", "mark"))
    al.add_argument("--tol", type=float, default=3.0, help="degrees off the line that count as pointed at it")
    al.add_argument("--keep", action="store_true", help="start: reuse the axes and turn rates measured earlier")
    al.add_argument("--heading", help="step: the ship's heading x,y,z measured another way (a planet's latitude and longitude); write it as --heading=x,y,z")
    al.add_argument("--dir", help="step: the direction to the destination x,y,z, with --heading")
    al.add_argument("--err", type=float, default=1.0, help="step: how well --heading is known, degrees")
    al.add_argument("--json", action="store_true")
    dd = sub.add_parser("destdist", help="for the autopilot: the locked destination's distance in km from the last Navigation panel reading")
    dd.add_argument("--json", action="store_true")
    fx = sub.add_parser("fix", help="the ship's position in the system frame and the distance and direction to every body")
    fx.add_argument("--json", action="store_true")
    to = sub.add_parser("tour", help="shortest visit to several bodies of a system from where you are; --next ticks off flown legs")
    to.add_argument("system", nargs="?", default="", help="system name; empty means where you are")
    to.add_argument("--targets", default="landable", help="landable, planets, stars, all, or body names separated by commas")
    to.add_argument("--next", action="store_true", help="show the saved tour with flown legs ticked and the next leg")
    to.add_argument("--json", action="store_true")

    g = sub.add_parser("goal")
    g.add_argument("activity", nargs="?", default="")
    g.add_argument("count", nargs="?", type=int, default=0)
    g.add_argument("--faction", default="")
    g.add_argument("--system", default="")
    g.add_argument("--squadron", action="store_true", help="a goal counted across the whole squadron campaign")
    g.add_argument("--stop", action="store_true")

    sq = sub.add_parser("squadron", help="shared campaign with other commanders")
    sq.add_argument("action", nargs="?", default="status",
                    choices=["status", "create", "join", "leave", "invite", "new-code", "remove", "promote", "demote", "sync"])
    sq.add_argument("arg", nargs="?", default="", help="create: campaign name. join: invite. remove/promote/demote: commander")
    sq.add_argument("--server", default="", help="squadron server address (create, or join with a bare code)")
    sq.add_argument("--commander", default="", help="your commander name if the journal has none")
    sq.add_argument("--create-key", default="", help="key for a server that only lets key holders create campaigns")

    lv = sub.add_parser("live", help="live galaxy data from the EDDN feed")
    lv.add_argument("action", nargs="?", default="status",
                    choices=["listen", "status", "system", "faction", "power", "region", "alerts", "history"])
    lv.add_argument("arg", nargs="?", default="", help="system, faction, power or region centre")
    lv.add_argument("--minutes", type=float, default=0, help="listen: stop after this long (0 runs until Ctrl+C)")
    lv.add_argument("--radius", type=float, default=30)

    mp = sub.add_parser("map", help="territory map data")
    mp.add_argument("action", nargs="?", default="open", choices=["open", "seed"],
                    help="open: show the map in its own window; seed: fill the map from a galaxy dump")
    mp.add_argument("what", nargs="?", default="status", choices=["spansh", "edsm", "status", "remove"],
                    help="spansh (full, with Powerplay, about 4.7 GB), edsm (smaller, no Powerplay), status or remove")
    mp.add_argument("--file", default="", help="import this local .json.gz instead of downloading")
    mp.add_argument("--keep", action="store_true", help="keep the downloaded file in the data folder")
    mp.add_argument("--force", action="store_true", help="download even if the dump has not changed")

    db = sub.add_parser("dashboard", help="open the dashboard without COVAS:NEXT")
    db.add_argument("--no-open", action="store_true", help="only print the address")
    db.add_argument("--no-live", action="store_true", help="do not listen to the EDDN feed meanwhile")
    mp.add_argument("--no-open", action="store_true", help="open: only print the address")
    mp.add_argument("--no-live", action="store_true", help="open: do not listen to the EDDN feed meanwhile")

    a = p.parse_args()
    data_dir = os.environ.get("ED_TERRITORY_DATA") or shared_data_dir()

    if a.cmd == "brief":
        data = core.get_system(a.system or None, data_dir)
        if not data:
            sys.exit("No data for that system.")
        camp = core.load_campaign(data_dir)
        res = core.analyze(data, camp)
        if a.json:
            print(json.dumps(res, indent=2))
        else:
            print(core.format_brief(res, core.powerplay_brief(res.get("powerplay"), camp)))
    elif a.cmd == "live":
        run_live(a, data_dir)
    elif a.cmd == "map" and a.action == "seed":
        run_map_seed(a, data_dir)
    elif a.cmd in ("dashboard", "map"):
        import time
        page = "map.html" if a.cmd == "map" else ""
        d = dash.Dashboard(data_dir).start()
        lst = None
        if not a.no_live:
            lst = live.Listener(data_dir, on_alert=lambda texts: [d.comms.add("alert", t) for t in texts]).start()
        print(f"Dashboard running at http://127.0.0.1:{d.port}/{page} (the key is in dash_token.txt). Ctrl+C to stop.", flush=True)
        if not a.no_open:
            print(d.open_window(page), flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            d.stop()
            if lst:
                lst.stop()
    elif a.cmd == "region":
        camp = core.load_campaign(data_dir)
        print(core.format_region(core.region_scan(a.center, a.radius, a.faction or camp.get("target_faction"))))
    elif a.cmd == "campaign":
        fields = {
            "our_faction": a.our_faction, "target_faction": a.target_faction,
            "our_power": a.our_power, "target_power": a.target_power,
            "goal": a.goal, "home_system": a.home, "strategy": a.strategy,
        }
        sync.pull(data_dir)
        try:
            camp = core.update_campaign(data_dir, **fields)
        except PermissionError as e:
            sys.exit(str(e))
        note = camp.pop("_sync", "")
        print(json.dumps(camp, indent=2))
        if note.strip():
            print(note.strip())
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
    elif a.cmd == "active":
        import ed_territory_active as tactive
        if a.json:
            print(json.dumps(tactive.board(data_dir), indent=1, default=str))
        else:
            print(tactive.board_text(data_dir, limit=20))
    elif a.cmd == "bodies":
        import ed_territory_bodies as tbodies
        view = tbodies.report(data_dir, a.system or None)
        print(json.dumps(view, indent=1) if a.json else tbodies.text(view, limit=60))
    elif a.cmd == "goto":
        import ed_territory_bodies as tbodies
        g = tbodies.goto(data_dir, a.name)
        print(json.dumps(g, indent=1) if a.json else tbodies.goto_text(g))
    elif a.cmd == "scspeed":
        import ed_territory_bodies as tbodies
        import ed_territory_core as tcore
        r = tbodies.sc_calibrate(data_dir, tcore.journal_dir())
        r.pop("legs_list", None); r.pop("residual_pct", None)
        if a.json:
            print(json.dumps(r, indent=1))
        elif not r.get("ok"):
            print(r.get("error"))
        else:
            print(f"Fitted on {r['legs']} supercruise legs ({r['range_ls'][0]:,} to {r['range_ls'][1]:,} ls); "
                  f"{r['legs_faster_than_model']} were faster than the fit, median error {r['median_err_pct']}%. "
                  f"Used up to {r['supported_ls']:,} ls; beyond that the old estimate, never faster.")
            print("Only legs flown by supercruise assist." if r.get("assist_only") else
                  f"All legs, mixed manual and assisted: {r.get('assist_legs', 0)} known assisted legs, {tbodies.SC_ASSIST_MIN} needed to fit on those alone.")
            for ls in (10, 100, 1000, 3000, 10000):
                tbodies.use_sc_fit(data_dir)
                print(f"  {ls:>6,} ls: {tbodies.sc_minutes(ls):.1f} min")
    elif a.cmd == "course":
        import ed_territory_bodies as tbodies
        c = tbodies.course_check(data_dir)
        if a.json:
            print(json.dumps(c, indent=1, default=str))
        elif not c.get("ok"):
            print(c.get("error"))
        else:
            hd = f"{c['off_line_deg']} deg off the line, closing {c.get('closing_ls_s')} ls/s" if "off_line_deg" in c else "heading needs a second reading"
            print(f"ship at grid {c['grid']} (within {c.get('error_ls')} ls, {c['bodies']} bodies); {c['to']} {c['ls']:,} ls away, about {round(c['eta_s'] / 60, 1)} min; {hd}")
    elif a.cmd == "align":
        import ed_territory_bodies as tbodies
        if a.step == "start":
            r = tbodies.align_start(a.tol, a.keep)
        elif a.step == "mark":
            r = tbodies.align_mark()
        elif a.heading and a.dir:
            r = tbodies.align_given_step([float(v) for v in a.heading.split(",")], [float(v) for v in a.dir.split(",")], a.err)
        else:
            r = tbodies.align_cli_step(data_dir)
        print(json.dumps(r, indent=1, default=str) if a.json else
              f"{r.get('do') or r.get('phase') or 'ok'}: {r.get('why') or ''} {r.get('keys') or ''}".strip())
    elif a.cmd == "destdist":
        import ed_territory_bodies as tbodies
        r = tbodies.panel_dest()
        print(json.dumps(r, indent=1) if a.json else (f"{r['to']}: {r['km']:,} km" if r.get("ok") else r.get("error")))
    elif a.cmd == "fix":
        import ed_territory_bodies as tbodies
        f = tbodies.fix(data_dir)
        print(json.dumps(f, indent=1) if a.json else tbodies.fix_text(f))
    elif a.cmd == "tour":
        import ed_territory_bodies as tbodies
        if a.next:
            plan = tbodies.tour_next(data_dir)
        else:
            tg = a.targets if a.targets.lower() in ("landable", "planets", "stars", "all") else                 [x.strip() for x in a.targets.split(",") if x.strip()]
            plan = tbodies.tour(data_dir, a.system or None, tg)
        print(json.dumps(plan, indent=1) if a.json else tbodies.tour_text(plan))
    elif a.cmd == "scenario":
        camp = core.load_campaign(data_dir)
        scn = sim.scenario_from_system(a.system or None, camp, a.goal, a.commanders, a.hours, a.rate, data_dir)
        print(sim.save_scenario(scn, a.out or None, data_dir))
    elif a.cmd == "simulate":
        src = a.source
        if src.lower().endswith(".json") and os.path.isfile(src):
            scn = sim.load_scenario(src)
        else:
            scn = sim.scenario_from_system(src or None, core.load_campaign(data_dir), data_dir=data_dir)
        strategies = None
        if a.strategies:
            strategies = {}
            for item in [s.strip() for s in a.strategies.split(",") if s.strip()]:
                if item.lower().endswith(".json"):
                    with open(item, encoding="utf-8") as fh:
                        st = json.load(fh)
                    strategies[st.get("name") or os.path.basename(item)] = st
                elif item in sim.BUILTIN_STRATEGIES:
                    strategies[item] = sim.BUILTIN_STRATEGIES[item]
                else:
                    sys.exit(f"Unknown strategy {item}. Built-in: {', '.join(sim.BUILTIN_STRATEGIES)}")
        res = sim.simulate(scn, strategies, a.days, a.runs, a.budget, a.seed, data_dir)
        print(json.dumps(res, indent=2) if a.json else sim.format_result(res))
    elif a.cmd == "powerplay":
        try:
            scn = sim.pp_scenario(a.system or None, core.load_campaign(data_dir), a.goal, a.commanders, a.hours,
                                  a.merits, data_dir)
        except ValueError as e:
            sys.exit(str(e))
        res = sim.simulate_powerplay(scn, a.weeks, a.runs, a.seed, data_dir)
        print(json.dumps(res, indent=2) if a.json else sim.format_powerplay(res))
    elif a.cmd == "sweep":
        import ed_territory_sweep as tsweep
        power = a.power or core.load_campaign(data_dir).get("our_power")
        if not power:
            sys.exit("Say which power: --power \"Aisling Duval\", or set it with campaign --our-power.")
        try:
            res = tsweep.sweep(power, a.reach, [r.strip() for r in a.rivals.split(",") if r.strip()] or None,
                               a.commanders, a.hours, a.rate, a.merits, a.strategies, a.runs, a.days, a.weeks,
                               400, a.stealth, a.max_systems, a.seed, a.workers, data_dir,
                               progress=lambda m: print(m, file=sys.stderr), combat=a.combat, avg_plus=a.plus)
        except ValueError as e:
            sys.exit(str(e))
        path = tsweep.save(res, data_dir)
        print(json.dumps(res, indent=1) if a.json else tsweep.format_sweep(res, a.top, a.plans) + f"\nSaved: {path}")
    elif a.cmd == "plans":
        import ed_territory_plans as tplans
        arg = " ".join(a.args).strip()
        try:
            if a.action == "apply":
                camp = core.load_campaign(data_dir)
                src = a.src or tplans.latest_sweep(data_dir, camp.get("our_power"))
                if not src:
                    sys.exit("No sweep saved yet. Run `sweep --power POWER` first.")
                print(tplans.apply(tplans.load_sweep(src), list(a.args) or None, a.top, data_dir, src, a.active))
            elif a.action == "review":
                print(tplans.run_review(data_dir, arg or None, runs=a.runs))
            elif a.action == "auto":
                if arg.lower() in ("on", "off"):
                    print(tplans.set_auto(arg.lower() == "on", data_dir))
                else:
                    s = tplans.auto_settings(data_dir)
                    print(f"Automatic review after each tick is {'on' if s['auto'] else 'off'}. "
                          f"Last review: {s.get('last_run') or 'never'}" + (f" ({s['last_kind']})." if s.get('last_kind') else "."))
            elif a.action == "switch":
                print(tplans.switch(arg, data_dir))
            elif a.action in ("pause", "resume", "remove"):
                print(tplans.set_status(arg, {"pause": "paused", "resume": "active"}.get(a.action, a.action), data_dir))
            elif a.action == "export":
                print(tplans.export(arg or "campaign_plans.json", data_dir))
            elif a.action == "import":
                print(tplans.import_file(arg, data_dir))
            else:
                print(tplans.plans_text(data_dir, arg or None))
        except (PermissionError, ValueError, OSError) as e:
            sys.exit(str(e))
    elif a.cmd == "pp-learning":
        if a.source:
            print(sim.set_feed_learning(a.source == "feed", data_dir))
        else:
            print("Powerplay learns from " + ("your jumps, teammates' jumps and the live feed (unverified)."
                                              if sim.feed_learning(data_dir) else "your own and teammates' jumps only."))
    elif a.cmd == "rates":
        r = sim.measured_rates(data_dir)
        print(json.dumps(r, indent=2))
    elif a.cmd == "strategies":
        for n, s in sim.BUILTIN_STRATEGIES.items():
            print(f"{n}: {s['description']}")
    elif a.cmd == "calibrate":
        print(sim.calibrate(data_dir))
    elif a.cmd == "learnings":
        print(sim.learnings(data_dir))
    elif a.cmd == "outcome":
        print(sim.record_outcome(a.system, a.strategy, a.result == "success", a.days, a.note, data_dir))
    elif a.cmd == "goal":
        if a.stop:
            if a.squadron:
                print(core.stop_squad_goal(data_dir))
            else:
                camp = core.load_campaign(data_dir)
                camp.pop("goal_run", None)
                core.save_campaign(camp, data_dir)
                print("Goal tracking stopped.")
        elif a.activity and a.count:
            if a.squadron:
                print(core.set_squad_goal(a.activity, a.count, a.faction, a.system, data_dir))
            else:
                print(core.set_goal(a.activity, a.count, a.faction, a.system, data_dir))
        else:
            print(core.goal_status(data_dir))
    elif a.cmd == "squadron":
        act, arg = a.action, a.arg.strip()
        if act == "status":
            print(sync.status(data_dir))
        elif act == "create":
            print(sync.create(arg, a.commander, a.server, data_dir, key=a.create_key))
        elif act == "join":
            if not arg:
                sys.exit("Give the invite, like ABCD-EFGH@server.")
            print(sync.join(arg, a.commander, a.server, data_dir))
        elif act == "leave":
            print(sync.leave(data_dir))
        elif act in ("invite", "new-code"):
            print(sync.invite(act == "new-code", data_dir))
        elif act == "sync":
            sent = sync.flush(data_dir)
            view = sync.pull(data_dir, force=True)
            print(f"Sent {sent} rows, {sync.pending(data_dir)} still waiting. "
                  + ("Pulled the latest from the squadron." if view else "Could not reach the server."))
        else:
            if not arg:
                sys.exit("Give the commander name.")
            if act == "remove":
                print(sync.remove(arg, data_dir))
            else:
                print(sync.set_role(arg, "officer" if act == "promote" else "member", data_dir))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as e:
        sys.exit(f"Error: {e}")
