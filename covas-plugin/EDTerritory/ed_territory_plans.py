"""Per-system campaign plans taken from a frontier sweep, and the daily review.

A sweep ranks systems; `apply` saves the chosen picks into the campaign as
plans (who to unseat, which faction to back, the strategy, the daily
missions, the Powerplay undermining). `review` then checks each plan
against fresh data, re-runs the strategy search from today, and says
whether to keep going, switch, or stop. Plans can be exported to a file
and imported by squadmates.
"""
from __future__ import annotations

import calendar
import copy
import glob
import json
import os
import random
import sqlite3
import threading
import time

import ed_territory_core as core
import ed_territory_sim as sim
import ed_territory_sweep as sw

FORMAT = "ed-territory-plans/1"
SWITCH_MARGIN = 0.10      # a new plan must beat the current one by this much success chance
MAX_CHECKS = 60


# ----------------------------------------------------------------- sweeps ---

def latest_sweep(data_dir: str | None = None, power: str | None = None) -> str | None:
    d = os.path.join(data_dir or sim.data_dir_default(), "sweeps")
    safe = "".join(c if c.isalnum() else "_" for c in power) if power else ""
    files = sorted(glob.glob(os.path.join(d, f"{safe}*.json" if safe else "*.json")), key=os.path.getmtime)
    return files[-1] if files else None


def load_sweep(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _strategy_defs(res: dict) -> dict:
    s = res.get("settings") or {}
    return sw.generate_strategies(int(s.get("strategies", 60)), int(s.get("seed", 1)), s.get("combat", "avoid"))


def _squad(res: dict) -> dict:
    s = res.get("settings") or {}
    return {"commanders": s.get("commanders", 3), "hours_per_day": s.get("hours_per_day", 1.5),
            "units_per_hour": s.get("units_per_hour", 4.0), "merits_per_hour": s.get("merits_per_hour", 1500),
            "activity_mix": s.get("activity_mix") or {"missions": 0.8, "data": 0.1, "trade": 0.1},
            "avg_plus": s.get("avg_plus", 2.0), "days": s.get("days", 30), "stealth": s.get("stealth", 0.4),
            "combat": s.get("combat", "avoid")}


def _budget(squad: dict) -> float:
    return float(squad["commanders"]) * float(squad["hours_per_day"]) * float(squad["units_per_hour"])


# ------------------------------------------------------------------ apply ---

def apply(res: dict, systems: list[str] | None = None, top: int = 8, data_dir: str | None = None,
          sweep_path: str = "", active: int = 1) -> str:
    """Save sweep picks as campaign plans and add them to the target list.
    Each plan assumes the whole squadron's time, so only `active` of them
    start now (BGS plans first, in ranking order); the rest wait in the
    queue until a review frees the squadron."""
    core._require_edit(data_dir)
    camp = core.load_campaign(data_dir)
    strategies = _strategy_defs(res)
    squad = _squad(res)
    combined = res.get("combined") or []
    if systems:
        want = [s.lower() for s in systems]
        by = {r["system"].lower(): r for r in combined}
        picks = [by[w] for w in want if w in by]
        missing = [s for s in systems if s.lower() not in by]
    else:
        picks, missing = combined[:top], []
    pp_by = {p["system"]: p for p in res.get("powerplay") or []}
    plans = camp.setdefault("plans", {})
    targets = camp.setdefault("targets", [])
    today = time.strftime("%Y-%m-%d")
    lines = []
    for r in picks:
        mp = r.get("mission_plan")
        pp = pp_by.get(r["system"], {})
        plans[r["system"]] = {
            "system": r["system"], "rival_power": r["power"], "pp_state": r["state"],
            "kind": "bgs+powerplay" if mp else "powerplay",
            "unseat": mp["target"] if mp else None, "backing": mp["backing"] if mp else None,
            "strategy": r["bgs_plan"] if mp else None,
            "strategy_def": strategies.get(r["bgs_plan"]) if mp else None,
            "success_chance": r["bgs_success"] if mp else None,
            "mission_plan": mp, "undermine": r.get("undermine"),
            "powerplay": {"success_chance": pp.get("success_chance"), "without_us": pp.get("without_us"),
                          "progress": pp.get("progress"), "orphans": pp.get("orphans", 0),
                          "orphan_names": pp.get("orphan_names", []), "nearest_ours": pp.get("nearest_ours"),
                          "border_ly": pp.get("border_ly")},
            "squad": squad, "started": today, "status": "queued", "order": len(lines) + 1,
            "sweep": os.path.basename(sweep_path) if sweep_path else "", "checks": [],
        }
        if r["system"].lower() not in [t.lower() for t in targets]:
            targets.append(r["system"])
        what = (f"unseat {mp['target']} by backing {mp['backing']} ({round(100 * r['bgs_success'])}%) and undermine "
                f"{r['power']}" if mp else f"undermine {r['power']} ({r['state']}), Powerplay only")
        lines.append(f"  {r['system']}: {what}")
    fresh = [plans[r["system"]] for r in picks]
    for p in sorted(fresh, key=lambda p: (p["kind"] != "bgs+powerplay", p["order"]))[:max(0, active)]:
        p["status"] = "active"
    lines = [f"{ln} [{p['status']}]" for ln, p in zip(lines, fresh)]
    if not camp.get("our_power"):
        camp["our_power"] = res.get("power")
    if not camp.get("goal"):
        camp["goal"] = f"Weaken the neighbours on {res.get('power')}'s border, missions first"
    core.save_campaign(camp, data_dir)
    note = core._share(data_dir)
    out = [f"Saved {len(picks)} campaign plans (day 1 is {today}):"] + lines
    if missing:
        out.append(f"Not in the sweep: {', '.join(missing)}.")
    out.append("Each plan assumes the whole squadron's time, so queued plans wait their turn; "
               "`plans resume SYSTEM` starts one early. Run `plans` for today's work and "
               "`plans review` after each daily tick.")
    return "\n".join(out) + (note or "")


# --------------------------------------------------------------- reading ---

def _day(plan: dict) -> int:
    try:
        t0 = time.mktime(time.strptime(plan["started"], "%Y-%m-%d"))
    except (KeyError, ValueError):
        return 1
    return max(1, int((time.time() - t0) // 86400) + 1)


def _phase_for(mp: dict, day: int) -> dict | None:
    for ph in mp.get("phases", []):
        a, _, b = ph["days"].partition(" to ")
        if int(a) <= day <= int(b or a):
            return ph
    return (mp.get("phases") or [None])[-1]


def _work_lines(mp: dict, ph: dict, indent: str = "    ") -> list[str]:
    L = []
    for w in ph["work"]:
        extra = []
        if w.get("data_mcr_per_day", 0) >= 0.5:
            extra.append(f"{w['data_mcr_per_day']:g} Mcr exploration data")
        if w.get("trade_mcr_per_day", 0) >= 0.5:
            extra.append(f"{w['trade_mcr_per_day']:g} Mcr trade profit")
        L.append(f"{indent}{w['faction']}: about {w['missions_per_day']:g} missions"
                 + (f", plus {' and '.join(extra)}" if extra else ""))
    if ph.get("abandon_per_day"):
        L.append(f"{indent}Against {mp['target']}: abandon about {ph['abandon_per_day']:g} of its courier missions")
    return L


def load(data_dir: str | None = None) -> dict:
    return core.load_campaign(data_dir).get("plans") or {}


def _find(plans: dict, system: str) -> dict | None:
    for k, v in plans.items():
        if k.lower() == system.lower():
            return v
    return None


def plans_text(data_dir: str | None = None, system: str | None = None) -> str:
    plans = load(data_dir)
    if not plans:
        return "No campaign plans saved. Run a sweep, then `plans apply`."
    if system:
        p = _find(plans, system)
        if not p:
            return f"No plan for {system}."
        return "\n".join(_detail(p))
    out = [f"Campaign plans ({len(plans)}), squad of {next(iter(plans.values()))['squad']['commanders']}; "
           "missions a day are for the whole squadron:"]
    for p in plans.values():
        out += _summary(p)
    return "\n".join(out)


def _summary(p: dict) -> list[str]:
    day = _day(p)
    when = f"day {day}" if p["status"] == "active" else (f"queue position {p.get('order', '?')}"
                                                           if p["status"] == "queued" else "")
    head = f"\n{p['system']} ({p['rival_power']}, {p['pp_state']}), {when + ', ' if when else ''}{p['status']}"
    last = (p.get("checks") or [None])[-1]
    if last:
        head += f"; last check {last['date']}: {last['advice']}"
    L = [head]
    if p["status"] != "active":
        return L
    mp = p.get("mission_plan")
    if mp:
        ph = _phase_for(mp, day)
        L.append(f"  Today: unseat {mp['target']} (backing {p['backing']}).")
        if ph:
            L += _work_lines(mp, ph)
        L.append(f"  Never work for {mp['target']}. Elections only; sit out any war.")
    u = p.get("undermine") or {}
    if u.get("needed_this_week"):
        L.append(f"  Powerplay: undermine {p['rival_power']}, about {u['needed_this_week']:,} merits still needed "
                 f"this week ({u.get('hours_each_this_week')} h each).")
    else:
        L.append(f"  Powerplay: undermine {p['rival_power']} with whatever time is left.")
    return L


def _detail(p: dict) -> list[str]:
    L = _summary(p)
    mp = p.get("mission_plan")
    if mp:
        L.append("\nFull mission plan:")
        L += sw.format_mission_plan(mp)
    u = p.get("undermine") or {}
    L.append(f"\nUndermining without combat: {u.get('activities', sw.UNDERMINE_KINDS)}. "
             "These are crimes in the system, so use a clean ship in Solo.")
    pp = p.get("powerplay") or {}
    if pp.get("orphans"):
        L.append(f"If it drops a tier, {pp['orphans']} exploited systems lose support: "
                 f"{', '.join(pp.get('orphan_names') or [])}.")
    for c in (p.get("checks") or [])[-7:]:
        L.append(f"  {c['date']}: {c['summary']}")
    return L


# ----------------------------------------------------------------- review ---

def _shift(strategy: dict, elapsed: int) -> dict:
    """The rest of a strategy, as if it started today."""
    s = copy.deepcopy(strategy)
    phases = []
    for ph in s.get("phases", []):
        if "until_day" in ph:
            left = int(ph["until_day"]) - elapsed
            if left <= 0:
                continue
            ph["until_day"] = left
        phases.append(ph)
    s["phases"] = phases or [copy.deepcopy(strategy["phases"][-1])]
    s["phases"][-1].pop("until_day", None)
    return s


def _fresh_scenario(system: str, data_dir: str | None) -> tuple[dict | None, str]:
    """Journal or EDSM first; the live feed only as a fallback, marked unverified."""
    try:
        scn = sim.scenario_from_system(system, data_dir=data_dir)
        return scn, scn.get("source") or "EDSM"
    except Exception:
        pass
    rec = _db_record(system, data_dir)
    if rec:
        scn = sw._bgs_scn(rec, {"commanders": 3, "hours_per_day": 1.5, "units_per_hour": 4.0})
        if scn:
            return scn, "live feed (unverified)"
    return None, "no data"


def _db_record(system: str, data_dir: str | None) -> dict | None:
    try:
        with sw._db(data_dir) as conn:
            row = conn.execute("SELECT name, x, y, z, population, power, pp_state, updated, data, controller "
                               "FROM systems WHERE name = ? COLLATE NOCASE", (system,)).fetchone()
    except (ValueError, sqlite3.Error):
        return None
    if not row:
        return None
    name, x, y, z, pop, power, state, updated, data, ctrl = row
    rec = {"name": name, "pos": (x, y, z), "population": pop, "power": power, "state": state,
           "updated": updated, "data": data, "controller": ctrl}
    sw.fill_factions([rec], data_dir)
    return rec


def _pp_now(p: dict, our_power: str, data_dir: str | None) -> dict | None:
    rec = _db_record(p["system"], data_dir)
    if not rec:
        return None
    sq = p["squad"]
    pscn = sw._pp_scn(rec, our_power, {"commanders": sq["commanders"], "hours_per_day": sq["hours_per_day"],
                                        "merits_per_hour": round(float(sq["merits_per_hour"]))})
    if not pscn:
        return None
    res = sim.simulate_powerplay(pscn, weeks=4, runs=300, seed=7, data_dir=data_dir, trace_runs=0)
    return {"power": rec["power"], "state": pscn["state"],
            "progress": pscn["control_progress"] if pscn["progress_known"] else None,
            "stale": pscn["stale_week"], "data_time": pscn["data_time"],
            "success_chance": res["success_chance"],
            "needed": res["merits_needed_this_week"] if pscn["progress_known"] else None}


def _evaluate(scn: dict, strategy: dict, backing: str, budget: float, days: int, runs: int,
              stealth: float, seed: int, data_dir: str | None = None) -> dict:
    rng = random.Random(seed)
    s2 = dict(scn, campaign=dict(scn["campaign"], our_faction=backing))
    model = sim.load_model(data_dir)
    res = [sim._run_once(s2, strategy, model, days, budget, rng) for _ in range(runs)]
    score, p, med, fp = sw._score(res, budget, stealth)
    return {"score": round(score, 3), "success_chance": round(p, 3), "median_days": med}


def _review_one(p: dict, our_power: str, runs: int, n_strategies: int, data_dir: str | None) -> dict:
    day = _day(p)
    sq = p["squad"]
    budget = _budget(sq)
    days_left = max(7, int(sq.get("days", 30)) - day + 1)
    check = {"date": time.strftime("%Y-%m-%d %H:%M"), "day": day}
    notes = []
    advice = "keep going"
    if p.get("mission_plan"):
        scn, src = _fresh_scenario(p["system"], data_dir)
        check["source"] = src
        if not scn:
            notes.append("No faction data for the system. Fly there so the journal records it, then review again.")
            advice = "fly in for data"
        else:
            inf = {f["name"]: f["influence"] for f in scn["factions"]}
            ctrl = scn["controlling_faction"]
            target, back = p["unseat"], p["backing"]
            check.update(controller=ctrl, target_inf=round(inf.get(target, 0.0), 1),
                         backing_inf=round(inf.get(back, 0.0), 1))
            prev = next((c for c in reversed(p.get("checks") or []) if c.get("target_inf") is not None), None)
            gap = check["target_inf"] - check["backing_inf"]
            trend = ""
            if prev:
                pg = prev["target_inf"] - prev["backing_inf"]
                trend = f", gap {'closing' if gap < pg - 0.2 else 'widening' if gap > pg + 0.2 else 'flat'} " \
                        f"({pg:+.1f} to {gap:+.1f})"
            notes.append(f"{target} {check['target_inf']:g}%, {back} {check['backing_inf']:g}%{trend}. Source: {src}.")
            for c in scn.get("conflicts") or []:
                if target in c["pair"] or back in c["pair"]:
                    kind = c["type"].replace("_", " ")
                    notes.append(f"{c['status'].title()} {kind}: {c['pair'][0]} vs {c['pair'][1]}, days won "
                                 f"{c['won'][0]} to {c['won'][1]}."
                                 + (" Run the plan's missions on each election day." if kind == "election"
                                    else " Sit it out; influence is frozen until it ends."))
            if not any(target in c["pair"] or back in c["pair"] for c in scn.get("conflicts") or []):
                # EDSM often has the states but no conflict record.
                st = {f["name"]: set(f.get("states") or []) | set(f.get("pending") or []) for f in scn["factions"]}
                for fac in (target, back):
                    hit = st.get(fac, set()) & {"Election", "War", "CivilWar"}
                    if hit:
                        kind = sorted(hit)[0]
                        notes.append(f"{fac} is in a{'n' if kind == 'Election' else ''} {kind.replace('CivilWar', 'civil war').lower()} now"
                                     + (". Run the plan's missions for the side you back on every election day; "
                                        "a won election takes an asset from the loser." if kind == "Election"
                                        else ". Sit it out; influence is frozen until it ends."))
                        break
            if ctrl and target and ctrl != target:
                advice = "won"
                notes.append(f"{target} no longer controls {p['system']} ({ctrl} does). Plan complete.")
                if "unverified" not in src:
                    try:
                        sim.record_outcome(p["system"], p["strategy"], True, day, "plans review", data_dir)
                    except Exception:
                        pass
            elif target in inf:
                scn["campaign"] = dict(scn["campaign"], target_faction=target, goal="unseat")
                seed = int(time.strftime("%Y%m%d"))
                cur_def = _shift(p["strategy_def"], day - 1) if p.get("strategy_def") else None
                cur = _evaluate(scn, cur_def, back, budget, days_left, runs, sq["stealth"], seed, data_dir) if cur_def else None
                strategies = sw.generate_strategies(n_strategies, seed % 997, sq.get("combat", "avoid"))
                found = sw._search_one((scn, strategies, sim.load_model(data_dir), days_left, budget, runs,
                                        sq["stealth"], seed, sq["activity_mix"], sq["avg_plus"]))
                best = found["best"][0] if found["best"] else None
                if cur:
                    check["keep_p"] = cur["success_chance"]
                    notes.append(f"Current plan from today: {round(100 * cur['success_chance'])}% in {days_left} days.")
                    planned = p.get("success_chance") or 0
                    if cur["success_chance"] < planned - 0.2:
                        notes.append(f"That is well below the {round(100 * planned)}% when planned: the fresh data "
                                     "(real station ownership, current states) is less favourable than the sweep's estimate.")
                if best:
                    check["best"] = {"strategy": best["strategy"], "backing": best["proxy"],
                                     "success_chance": best["success_chance"],
                                     "strategy_def": strategies[best["strategy"]], "plan": found["plan"]}
                    better = best["success_chance"] - (cur["success_chance"] if cur else 0)
                    same = best["strategy"] == p["strategy"] and best["proxy"] == back
                    if not same and better >= SWITCH_MARGIN:
                        advice = "switch"
                        notes.append(f"Better now: back {best['proxy']} with {best['strategy']}, "
                                     f"{round(100 * best['success_chance'])}%. `plans switch {p['system']}` adopts it.")
                    elif cur and cur["success_chance"] < 0.2 and best["success_chance"] < 0.2:
                        advice = "consider dropping"
                        notes.append("Neither the current plan nor any alternative reaches 20%. "
                                     "Consider moving the squadron's time to another target.")
    pp = _pp_now(p, our_power, data_dir)
    if pp:
        check.update(pp_state=pp["state"], pp_progress=pp["progress"])
        if pp["power"] and pp["power"] != p["rival_power"]:
            notes.append(f"Powerplay: {p['rival_power']} no longer holds it ({pp['power'] or 'nobody'} does).")
        elif pp["state"] != p["pp_state"]:
            notes.append(f"Powerplay: now {pp['state']} (was {p['pp_state']} when planned).")
        prog = f"progress {round(100 * pp['progress'])}%" if pp["progress"] is not None else "no progress reading"
        need = f", about {pp['needed']:,} merits still needed this week" if pp.get("needed") else ""
        notes.append(f"Powerplay: {pp['state']}, {prog}{need}; {round(100 * pp['success_chance'])}% to drop it "
                     f"in 4 weeks with us{' (reading from last week)' if pp['stale'] else ''}. Live feed, unverified.")
    check["advice"] = advice
    check["summary"] = f"{advice}. " + " ".join(notes)
    return check


def review(data_dir: str | None = None, system: str | None = None, runs: int = 150,
           n_strategies: int = 60) -> str:
    """Check every active plan against fresh data and say what to do next.
    Saves each check in the plan, and the whole report next to the campaign."""
    camp = core.load_campaign(data_dir)
    plans = camp.get("plans") or {}
    if not plans:
        return "No campaign plans saved. Run a sweep, then `plans apply`."
    chosen = [p for p in plans.values() if p["status"] == "active"
              and (not system or p["system"].lower() == system.lower())]
    if not chosen:
        return f"No active plan{' for ' + system if system else 's'}."
    out = [f"Campaign review {time.strftime('%Y-%m-%d %H:%M')}:"]
    for p in chosen:
        c = _review_one(p, camp.get("our_power") or "", runs, n_strategies, data_dir)
        p.setdefault("checks", []).append(c)
        p["checks"] = p["checks"][-MAX_CHECKS:]
        if c["advice"] == "won":
            p["status"] = "won"
        out.append(f"\n{p['system']} (day {c['day']}): {c['summary']}")
        if p["status"] == "active":
            out += _summary(p)[1:]
    # Save without overwriting work logged while the review ran.
    fresh = core.load_campaign(data_dir)
    fresh["plans"] = {**(fresh.get("plans") or {}), **{p["system"]: p for p in chosen}}
    core.save_campaign(fresh, data_dir)
    if any(p["status"] == "won" for p in chosen):
        queued = sorted((p for p in fresh["plans"].values() if p["status"] == "queued"),
                        key=lambda p: p.get("order", 99))
        if queued:
            out.append(f"\nThe squadron is free for the next plan: {queued[0]['system']}. "
                       f"`plans resume {queued[0]['system']}` starts it.")
    text = "\n".join(out)
    try:
        with open(os.path.join(os.path.dirname(core._campaign_path(data_dir)), "plans_review.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass
    return text


# ------------------------------------------------------------ edit plans ---

def switch(system: str, data_dir: str | None = None) -> str:
    """Adopt the alternative the last review recommended."""
    core._require_edit(data_dir)
    camp = core.load_campaign(data_dir)
    p = _find(camp.get("plans") or {}, system)
    if not p:
        return f"No plan for {system}."
    last = next((c for c in reversed(p.get("checks") or []) if c.get("best")), None)
    if not last:
        return f"No review has suggested anything for {p['system']} yet. Run `plans review {p['system']}`."
    b = last["best"]
    p.update(strategy=b["strategy"], strategy_def=b["strategy_def"], backing=b["backing"],
             success_chance=b["success_chance"], mission_plan=b["plan"], started=time.strftime("%Y-%m-%d"))
    p["checks"].append({"date": time.strftime("%Y-%m-%d %H:%M"), "day": 1, "advice": "switched",
                        "summary": f"switched to backing {b['backing']} with {b['strategy']}."})
    core.save_campaign(camp, data_dir)
    return f"{p['system']}: now backing {b['backing']} with {b['strategy']} " \
           f"({round(100 * b['success_chance'])}%), day 1 is today." + (core._share(data_dir) or "")


def set_status(system: str, status: str, data_dir: str | None = None) -> str:
    core._require_edit(data_dir)
    camp = core.load_campaign(data_dir)
    plans = camp.get("plans") or {}
    p = _find(plans, system)
    if not p:
        return f"No plan for {system}."
    if status == "remove":
        plans.pop(p["system"], None)
        camp["targets"] = [t for t in camp.get("targets", []) if t.lower() != p["system"].lower()]
        msg = f"Removed the plan for {p['system']}."
    else:
        if status == "active" and p["status"] == "queued":
            p["started"] = time.strftime("%Y-%m-%d")
        p["status"] = status
        msg = f"{p['system']}: {status}" + (f", day 1 is {p['started']}." if status == "active" else ".")
    core.save_campaign(camp, data_dir)
    return msg + (core._share(data_dir) or "")


def export(path: str, data_dir: str | None = None) -> str:
    camp = core.load_campaign(data_dir)
    plans = camp.get("plans") or {}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"format": FORMAT, "our_power": camp.get("our_power"), "exported": time.strftime("%Y-%m-%d"),
                   "plans": plans}, fh, indent=1)
    return f"Wrote {len(plans)} plans to {path}."


def import_file(path: str, data_dir: str | None = None) -> str:
    core._require_edit(data_dir)
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc.get("format") != FORMAT or not isinstance(doc.get("plans"), dict):
        raise ValueError("Not a plans file.")
    camp = core.load_campaign(data_dir)
    plans = camp.setdefault("plans", {})
    targets = camp.setdefault("targets", [])
    for name, p in doc["plans"].items():
        if not isinstance(p, dict) or not isinstance(name, str):
            continue
        plans[name[:60]] = p
        if name.lower() not in [t.lower() for t in targets]:
            targets.append(name[:60])
    if not camp.get("our_power") and doc.get("our_power"):
        camp["our_power"] = str(doc["our_power"])[:60]
    core.save_campaign(camp, data_dir)
    return f"Imported {len(doc['plans'])} plans." + (core._share(data_dir) or "")


# ------------------------------------------------- automatic tick review ---
#
# The dashboard (inside COVAS:NEXT, EDMC or on its own) and the EDMC plugin
# each start a watcher. When automatic review is on, the first one to see a
# new tick, once EDSM has had time to catch up, reviews the active plans. A
# lock file stops two watchers on one PC reviewing the same tick.

SETTINGS_FILE = "plans_settings.json"
LOCK_FILE = "plans_review.lock"
REVIEW_DELAY_S = 45 * 60      # EDSM needs a while to report the new tick
WATCH_EVERY_S = 300
LOCK_STALE_S = 30 * 60
_review_lock = threading.Lock()
_watchers: set[str] = set()


def _side(data_dir: str | None, name: str) -> str:
    return os.path.join(os.path.dirname(core._campaign_path(data_dir)), name)


def auto_settings(data_dir: str | None = None) -> dict:
    try:
        with open(_side(data_dir, SETTINGS_FILE), encoding="utf-8") as fh:
            s = json.load(fh)
    except (OSError, ValueError):
        s = {}
    return {"auto": bool(s.get("auto")), "reviewed_tick": s.get("reviewed_tick"), "last_run": s.get("last_run"),
            "last_kind": s.get("last_kind")}


def _save_settings(s: dict, data_dir: str | None) -> None:
    path = _side(data_dir, SETTINGS_FILE)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=1)
    os.replace(tmp, path)


def set_auto(enabled: bool, data_dir: str | None = None) -> str:
    s = auto_settings(data_dir)
    s["auto"] = bool(enabled)
    if enabled and not s.get("reviewed_tick"):
        # Start with the next tick, not the one already past.
        s["reviewed_tick"] = core.current_tick(data_dir)
    _save_settings(s, data_dir)
    if enabled:
        return (f"Automatic review is on: the active plans are reviewed about {REVIEW_DELAY_S // 60} minutes "
                "after each tick, while COVAS:NEXT, EDMC or the dashboard is running.")
    return "Automatic review is off. Run a review by hand from the dashboard or with `plans review`."


def last_report(data_dir: str | None = None) -> str:
    try:
        with open(_side(data_dir, "plans_review.txt"), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def running() -> bool:
    return _review_lock.locked()


def _take_file_lock(data_dir: str | None) -> bool:
    path = _side(data_dir, LOCK_FILE)
    try:
        if time.time() - os.path.getmtime(path) < LOCK_STALE_S:
            return False
        os.remove(path)
    except OSError:
        pass
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except OSError:
        return False


def _drop_file_lock(data_dir: str | None) -> None:
    try:
        os.remove(_side(data_dir, LOCK_FILE))
    except OSError:
        pass


def run_review(data_dir: str | None = None, system: str | None = None, kind: str = "manual", runs: int = 150) -> str:
    """Review now, one at a time across every watcher and window on this PC."""
    if not _review_lock.acquire(blocking=False):
        return "A review is already running."
    try:
        if not _take_file_lock(data_dir):
            return "A review is already running in another window or app."
        try:
            text = review(data_dir, system, runs)
        finally:
            _drop_file_lock(data_dir)
        s = auto_settings(data_dir)
        s["last_run"], s["last_kind"] = time.strftime("%Y-%m-%d %H:%M"), kind
        _save_settings(s, data_dir)
        return text
    finally:
        _review_lock.release()


def _tick_epoch(tick: str | None) -> float | None:
    if not tick:
        return None
    try:
        return float(calendar.timegm(time.strptime(tick, "%Y-%m-%d %H:%M")))
    except ValueError:
        return None


def review_due(data_dir: str | None = None) -> bool:
    s = auto_settings(data_dir)
    if not s["auto"]:
        return False
    tick = core.current_tick(data_dir)
    t = _tick_epoch(tick)
    if t is None or tick == s.get("reviewed_tick") or time.time() - t < REVIEW_DELAY_S:
        return False
    return any(p.get("status") == "active" for p in load(data_dir).values())


def after_tick(data_dir: str | None = None, notify=None) -> str | None:
    """Review once per tick when automatic review is on. Returns the report."""
    if not review_due(data_dir):
        return None
    s = auto_settings(data_dir)
    s["reviewed_tick"] = core.current_tick(data_dir)
    _save_settings(s, data_dir)
    text = run_review(data_dir, kind="after tick")
    if notify and text:
        try:
            notify(short_report(text))
        except Exception:
            pass
    return text


def short_report(text: str, after_tick: bool = True) -> str:
    """Each system's verdict in one line, for comms and voice."""
    out = []
    for block in text.split("\n\n")[1:]:
        first = block.strip().split("\n")[0]
        sysname, _, rest = first.partition(": ")
        if rest:
            out.append(f"{sysname}: {rest.split('. ')[0]}")
    head = "Campaign review after the tick. " if after_tick else "Campaign review done. "
    return (head + "; ".join(out) + ".") if out else text


def start_watcher(data_dir: str | None = None, notify=None, stop: threading.Event | None = None) -> None:
    """Background thread: checks every few minutes whether a tick review is due."""
    key = os.path.abspath(_side(data_dir, ""))
    if key in _watchers:
        return
    _watchers.add(key)

    def loop():
        while not (stop and stop.is_set()):
            try:
                core.current_tick(data_dir, refresh=True)
                after_tick(data_dir, notify)
            except Exception:
                pass
            if stop:
                stop.wait(WATCH_EVERY_S)
            else:
                time.sleep(WATCH_EVERY_S)
        _watchers.discard(key)
    threading.Thread(target=loop, daemon=True, name="ed-territory-plans").start()


# -------------------------------------------------------------- dashboard ---

def dashboard_view(data_dir: str | None = None) -> dict:
    plans = load(data_dir)
    rows = []
    order = {"active": 0, "queued": 1, "paused": 2}
    for p in sorted(plans.values(), key=lambda p: (order.get(p["status"], 3), p.get("order", 99))):
        last = (p.get("checks") or [None])[-1]
        mp = p.get("mission_plan")
        today = []
        if p["status"] == "active" and mp:
            ph = _phase_for(mp, _day(p))
            if ph:
                today = [ln.strip() for ln in _work_lines(mp, ph, "")]
        u = p.get("undermine") or {}
        rows.append({
            "system": p["system"], "rival_power": p["rival_power"], "pp_state": p["pp_state"], "kind": p["kind"],
            "status": p["status"], "day": _day(p) if p["status"] == "active" else None, "order": p.get("order"),
            "unseat": p.get("unseat"), "backing": p.get("backing"), "strategy": p.get("strategy"),
            "success_chance": p.get("success_chance"), "today": today,
            "undermine": {"needed": u.get("needed_this_week"), "hours_each": u.get("hours_each_this_week")},
            "last": {k: last.get(k) for k in ("date", "advice", "summary", "keep_p")} if last else None,
            "can_switch": bool(last and last.get("advice") == "switch" and last.get("best")),
        })
    return {"plans": rows, "auto": auto_settings(data_dir), "running": running(),
            "report": last_report(data_dir), "delay_min": REVIEW_DELAY_S // 60}
