"""The mission board: which missions to take, and where, to help the campaigns.

It joins what the advisor already knows: active campaign plans (who to back
and how many missions a day), the map's recommendations (targets, systems to
flip, hold or push, goals, Powerplay acquisitions and undermining), each
system's factions and their states, the stations you have docked at, and the
missions you carry now. Each row says which faction to work for, which
mission types count in that faction's state, whose missions to skip, and how
far it is from you. Closer work of the same value ranks first.

This reads map data, which includes unverified feed and dump data, so it
points the way; a brief of the system checks the details before a big push.
"""
from __future__ import annotations

import json
import math
import os
from typing import Any

import ed_territory_core as core
import ed_territory_live as live
import ed_territory_map as tmap
import ed_territory_plans as tplans

MAX_ROWS = 30
QUIET = ["Courier", "Cargo delivery", "Source and return", "Data delivery", "Passenger", "Salvage"]
COMBAT = ["Conflict zones", "Massacre", "Assassination", "Combat bonds hand in"]
DIST_WEIGHT = 25.0          # one score point per this many light years away, at most MAX_DIST_COST
MAX_DIST_COST = 30.0

# What counts in a faction's state, for the faction you work for. Only the
# well known effects; anything else is left to the brief.
STATE_TIPS = {
    "election": ("Election: courier, delivery, data and trade missions each count toward winning a day. "
                 "Combat does not count. Spread the work across every election day."),
    "war": ("War: only combat counts (conflict zones, combat missions). Quiet missions give it no "
            "influence until the war ends."),
    "civilwar": ("Civil war: only combat counts (conflict zones, combat missions). Quiet missions give it "
                 "no influence until it ends."),
    "lockdown": "Lockdown: some station services close; mission boards can be thin.",
    "retreat": "Retreat: any influence for it keeps it in the system. Every mission counts.",
    "boom": "Boom: trade to its markets counts for more.",
    "famine": "Famine: food delivery missions are offered and help it recover.",
    "outbreak": "Outbreak: medicine delivery missions are offered and help it recover.",
    "infrastructurefailure": "Infrastructure failure: delivery missions for machinery help it recover.",
    "civilunrest": "Civil unrest: bounty hunting for it helps it recover.",
}
CONFLICT_STATES = {"war", "civilwar"}


# The game's mission board tabs, and which of them each suggested kind of work falls under.
CATEGORIES = ["combat", "transportation", "freelance", "infiltration", "support", "thargoid"]
CAT_WORDS = [
    (("thargoid",), ["thargoid"]),
    (("any missions", "missions for", "missions,", "every mission"), ["combat", "transportation", "freelance",
                                                                     "infiltration", "support"]),
    (("hack", "settlement", "infiltrat", "sabotage", "theft", "heist"), ["infiltration"]),
    (("conflict", "massacre", "assassin", "combat", "bount", "kill"), ["combat"]),
    (("salvage", "exploration", "organic", "mining", "scan"), ["freelance"]),
    (("courier", "cargo", "delivery", "source and return", "passenger", "hauling", "trade", "goods", "smuggl"),
     ["transportation"]),
    (("rescue", "donat", "evacuat", "reboot"), ["support"]),
]


def categories(take: list[str]) -> list[str]:
    """Board tabs that the suggested work of one row falls under, in tab order."""
    got: set[str] = set()
    for t in take or []:
        low = str(t).lower()
        for words, cats in CAT_WORDS:
            if any(w in low for w in words):
                got.update(cats)
                break
    return [c for c in CATEGORIES if c in got]


def _norm(s: str) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def _presence(conn, slc: str) -> list[dict]:
    rows = conn.execute("SELECT faction, influence, state FROM presence WHERE system_lc = ? "
                        "ORDER BY influence DESC", (slc,)).fetchall()
    return [{"name": f, "influence": round(float(i), 1) if isinstance(i, (int, float)) else None,
             "states": [s for s in (st or "").split(",") if s]} for f, i, st in rows if f]


def _open_missions(data_dir: str | None) -> list[dict]:
    try:
        with open(core._side_file(data_dir, "missions_open.json"), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return []
    return [v for v in d.values() if isinstance(v, dict)] if isinstance(d, dict) else []


def _stations_for(system: str, faction: str | None, data_dir: str | None) -> list[str]:
    if not faction:
        return []
    try:
        rows = core.docked_stations(system, data_dir)
    except Exception:
        return []
    return [s["station"] for s in rows if (s.get("faction") or "").lower() == faction.lower()
            and s.get("missions") is not False][:4]


def _take(states: list[str], combat_ok: bool) -> tuple[list[str], list[str]]:
    """Mission types to take, and the state notes, for the faction we back."""
    keys = [_norm(s) for s in states]
    notes = [STATE_TIPS[k] for k in keys if k in STATE_TIPS]
    if any(k in CONFLICT_STATES for k in keys):
        return (COMBAT if combat_ok else []), notes + ([] if combat_ok else
                ["The plan sits out wars: pause here until it ends and work another system."])
    return list(QUIET), notes


def board(data_dir: str | None = None, here: dict | None = None) -> dict:
    camp = core.load_campaign(data_dir)
    ours = tmap.core_clean(camp.get("our_faction"), 80)
    target = tmap.core_clean(camp.get("target_faction"), 80)
    if here is None:
        here = tmap.current_route().get("here")
    pos = (here["x"], here["y"], here["z"]) if here and all(isinstance(here.get(k), (int, float)) for k in "xyz") else None

    rows: dict[str, dict] = {}
    never: dict[str, str] = {}
    if target:
        never[target.lower()] = f"{target}: the campaign's target faction"

    def row(name: str, score: float, source: str) -> dict:
        r = rows.get(name.lower())
        if r is None:
            r = rows[name.lower()] = {"system": name, "score": score, "sources": [source], "why": [], "work_for": None,
                                      "take": [], "skip": [], "states": [], "quota": None, "stations": [],
                                      "x": None, "y": None, "z": None, "dist": None, "verb": ""}
        else:
            r["score"] = max(r["score"], score)
            if source not in r["sources"]:
                r["sources"].append(source)
        return r

    # Active plans first: they carry today's mission count for the whole squadron.
    plans = tplans.dashboard_view(data_dir).get("plans") or []
    plan_raw = tplans.load(data_dir)
    for p in plans:
        if p["status"] != "active":
            continue
        raw = tplans._find(plan_raw, p["system"]) or {}
        r = row(p["system"], 300.0, "plan")
        r["verb"] = "PLAN"
        if p.get("unseat"):
            r["why"].append(f"Campaign plan, day {p.get('day')}: unseat {p['unseat']} by backing {p['backing']}.")
            r["work_for"] = p["backing"]
            never[p["unseat"].lower()] = f"{p['unseat']}: being unseated in {p['system']}"
            r["skip"].append(p["unseat"])
        else:
            r["why"].append(f"Campaign plan, day {p.get('day')}: undermine {p['rival_power']} (Powerplay only).")
        if p.get("today"):
            r["quota"] = p["today"]
        r["combat_ok"] = ((raw.get("strategy_def") or {}).get("phases") or [{}])[0].get("conflict_mode") != "noncombat"
        if p.get("undermine") and p["undermine"].get("needed"):
            r["why"].append(f"Powerplay: about {p['undermine']['needed']:,} undermining merits still needed this week.")

    # The map's recommendations: targets, flip, hold, push, goals, Powerplay.
    rec = tmap.recommendations(data_dir)
    for x in rec.get("recs") or []:
        r = row(x["name"], float(x.get("score") or 0), x.get("kind") or "rec")
        r["verb"] = r["verb"] or x.get("verb") or ""
        for w in x.get("reasons") or []:
            if w not in r["why"]:
                r["why"].append(w)
        r["x"], r["y"], r["z"] = x.get("x"), x.get("y"), x.get("z")
        r["rec_missions"] = x.get("missions") or []
        r["kind"] = x.get("kind")

    if not rows:
        return {"rows": [], "never": list(never.values()), "open": _review_open(data_dir, ours, never),
                "here": here.get("name") if here else None, "basis": rec.get("basis") or [],
                "hint": rec.get("hint") or "Set your faction, a target, a goal or your power, or start a campaign plan.",
                "note": ""}

    conn = live.connect(data_dir) if os.path.exists(live.db_path(data_dir)) else None
    try:
        for r in rows.values():
            slc = r["system"].lower()
            facs = _presence(conn, slc) if conn else []
            if r["x"] is None and conn:
                p = conn.execute("SELECT x, y, z FROM systems WHERE name_lc = ?", (slc,)).fetchone()
                if p and p[0] is not None:
                    r["x"], r["y"], r["z"] = p
            ctrl = facs[0]["name"] if facs else None
            kind = r.get("kind")
            if not r["work_for"]:
                if kind in ("acquire", "undermine"):
                    r["work_for"] = None
                elif ours and any(f["name"].lower() == ours.lower() for f in facs):
                    r["work_for"] = next(f["name"] for f in facs if f["name"].lower() == ours.lower())
                elif facs:
                    # Not ours here: back the strongest faction that is neither the controller we
                    # are diluting nor the target.
                    r["work_for"] = next((f["name"] for f in facs if f["name"] != ctrl and f["name"].lower() not in never),
                                         None)
                    if ctrl and ctrl.lower() not in [s.lower() for s in r["skip"]]:
                        r["skip"].append(ctrl)
            if target and any(f["name"].lower() == target.lower() for f in facs) and target not in r["skip"]:
                r["skip"].append(target)
            wf = next((f for f in facs if r["work_for"] and f["name"].lower() == r["work_for"].lower()), None)
            if kind in ("acquire", "undermine"):
                r["take"] = list(r.get("rec_missions") or [])
                if kind == "acquire":
                    r["take"].insert(0, "Any missions here (they earn acquisition merits)")
            elif not r["work_for"]:
                r["take"] = []
                r["states"] = ["No faction to back is known here yet. Jump in so the journal reads the factions."]
            else:
                take, notes = _take(wf["states"] if wf else [], r.get("combat_ok", True))
                r["take"] = take
                r["states"] = notes
            if wf:
                r["work_for_inf"] = wf["influence"]
            for f in facs:
                if f["name"].lower() == (ctrl or "").lower() and f["name"] not in r["skip"] and f["name"].lower() in never:
                    r["skip"].append(f["name"])
            r["stations"] = _stations_for(r["system"], r["work_for"], data_dir)
            if pos and r["x"] is not None:
                r["dist"] = round(math.dist(pos, (r["x"], r["y"], r["z"])), 1)
            r["rank"] = r["score"] - (min(MAX_DIST_COST, r["dist"] / DIST_WEIGHT) if r["dist"] is not None else 0)
    finally:
        if conn:
            conn.close()

    out_rows = []
    for r in sorted(rows.values(), key=lambda r: -r["rank"])[:MAX_ROWS]:
        out_rows.append({k: r.get(k) for k in ("system", "verb", "why", "work_for", "work_for_inf", "take", "skip",
                                                "states", "quota", "stations", "dist", "sources", "x", "y", "z")})
    try:
        import ed_territory_route as troute
        th = troute.threat_of([r["system"] for r in out_rows], data_dir)
    except Exception:
        th = {}
    for r in out_rows:
        r["threat"] = th.get(r["system"])
        r["categories"] = categories(r.get("take") or [])
        r["take_cats"] = [categories([t]) for t in r.get("take") or []]
    return {"rows": out_rows, "never": list(never.values()), "open": _review_open(data_dir, ours, never),
            "here": here.get("name") if here else None, "basis": rec.get("basis") or [], "hint": None,
            "note": "Map data includes unverified feed and dump data. Brief a system before a big push."}


def _review_open(data_dir: str | None, ours: str, never: dict) -> list[dict]:
    """Missions you carry now: which help, which hurt."""
    out = []
    for m in _open_missions(data_dir):
        fac = str(m.get("faction") or "")
        name = str(m.get("name") or "mission")
        nice = name.replace("Mission_", "").replace("_name", "").replace("_", " ").strip()
        if fac.lower() in never:
            verdict, why = "hurts", f"Completing it helps {fac}. Consider abandoning it."
        elif ours and fac.lower() == ours.lower():
            verdict, why = "helps", f"For {fac}, our faction."
        else:
            verdict, why = "neutral", f"For {fac}; neither ours nor an enemy."
        out.append({"mission": nice[:80], "faction": fac[:80], "system": str(m.get("system") or "")[:64],
                    "verdict": verdict, "why": why})
    order = {"hurts": 0, "helps": 1, "neutral": 2}
    return sorted(out, key=lambda r: order[r["verdict"]])[:40]


def board_text(data_dir: str | None = None, limit: int = 8) -> str:
    """The board as plain text, for COVAS:NEXT and the command line."""
    b = board(data_dir)
    if not b["rows"]:
        return b.get("hint") or "Nothing to recommend."
    L = [f"Best missions for the campaign{' from ' + b['here'] if b.get('here') else ''}:"]
    for r in b["rows"][:limit]:
        where = f"{r['system']}" + (f" ({r['dist']:g} ly)" if r.get("dist") is not None else "")
        who = (f"work for {r['work_for']}" if r.get("work_for")
               else "Powerplay" if r.get("verb") in ("ACQUIRE", "UNDERMINE") else "no faction to back known yet")
        L.append(f"- {where}: {who}. Take: {', '.join(r['take'][:4]) or 'nothing yet'}."
                 + (f" Skip: {', '.join(r['skip'])}." if r.get("skip") else ""))
        if r.get("quota"):
            L.append(f"  Today: {'; '.join(r['quota'])}")
    hurt = [m for m in b["open"] if m["verdict"] == "hurts"]
    if hurt:
        L.append(f"{len(hurt)} of your current missions help an enemy: "
                 + ", ".join(f"{m['mission']} for {m['faction']}" for m in hurt[:4]) + ".")
    return "\n".join(L)
