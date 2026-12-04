"""Frontier sweep: run thousands of strategies against every rival system
along one power's border, and rank where to start.

Two layers, ranked separately and then together:

- Powerplay. Every rival-held system within reach of our power's space is
  played forward with the undermining goal. Its value is the system itself
  plus the rival exploited systems that would lose their only support if it
  dropped a tier (Fortified supports about 20 ly, Stronghold about 30 ly).
- BGS. Every one of those systems gets a strategy search: a few dozen
  generated strategies (dilution, starving, phased pushes, negative work,
  quiet budgets, conflict choices) are each played hundreds of times, with
  successive halving so the strong ones get the most runs. The goal is to
  unseat the controlling faction. The score is success minus a stealth
  penalty on footprint, so quiet plans win ties.

The data is the local galaxy database (seed plus the live feed). It is
unverified and station ownership is estimated, so the sweep is for scouting:
confirm a pick with `simulate SYSTEM` and a jump in before committing.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import random
import sqlite3
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import ed_territory_sim as sim

SUPPORT_RANGE = {"Fortified": 20.0, "Stronghold": 30.0}  # approx, from the playbook
TIER_DOWN = {"Stronghold": "Fortified", "Fortified": "Exploited"}


# ------------------------------------------------------------------ data ---

def _db(data_dir: str | None) -> sqlite3.Connection:
    d = data_dir or sim.data_dir_default()
    path = os.path.join(d, "live.db")
    if not os.path.exists(path):
        raise ValueError("No galaxy database yet. Load the galaxy seed from the dashboard map first.")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


def load_power_systems(data_dir: str | None = None) -> list[dict]:
    """Every system some power holds, with position and the stored record."""
    out = []
    with _db(data_dir) as conn:
        for name, x, y, z, pop, power, state, updated, data, ctrl in conn.execute(
                "SELECT name, x, y, z, population, power, pp_state, updated, data, controller FROM systems "
                "WHERE power IS NOT NULL AND power != '' AND x IS NOT NULL"):
            out.append({"name": name, "pos": (x, y, z), "population": pop, "power": power,
                        "state": state, "updated": updated, "data": data, "controller": ctrl})
    return out


def fill_factions(recs: list[dict], data_dir: str | None = None) -> None:
    """Systems known only from the seed have no faction table in their
    record; rebuild one from the presence table."""
    with _db(data_dir) as conn:
        info = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT name_lc, allegiance, government FROM factions")}
        for rec in recs:
            try:
                data = json.loads(rec["data"] or "{}")
            except ValueError:
                data = {}
            if len(data.get("factions") or []) >= 2:
                continue
            rows = conn.execute("SELECT faction, influence, state, updated FROM presence WHERE system_lc = ? "
                                "AND influence > 0", (rec["name"].lower(),)).fetchall()
            if len(rows) < 2:
                continue
            facs = []
            for name, inf, state, _ in rows:
                alleg, gov = info.get(name.lower(), ("", ""))
                facs.append({"name": name, "influence": inf, "government": gov or "", "allegiance": alleg or "",
                             "state": state or "None", "active": [state] if state else [], "pending": []})
            data.update({"factions": facs, "controlling_faction": rec.get("controller") or
                         max(facs, key=lambda f: f["influence"])["name"],
                         "population": data.get("population") or rec.get("population"),
                         "timestamp": data.get("timestamp") or max(r[3] or "" for r in rows) or None,
                         "source": data.get("source") or "seed"})
            rec["data"] = json.dumps(data)


def _dist(a, b) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


class _Grid:
    def __init__(self, items: list[dict], cell: float):
        self.cell = cell
        self.cells: dict[tuple, list[dict]] = {}
        for it in items:
            self.cells.setdefault(self._key(it["pos"]), []).append(it)

    def _key(self, p) -> tuple:
        return (int(p[0] // self.cell), int(p[1] // self.cell), int(p[2] // self.cell))

    def near(self, p, r: float):
        k = self._key(p)
        span = int(math.ceil(r / self.cell))
        for dx, dy, dz in itertools.product(range(-span, span + 1), repeat=3):
            for it in self.cells.get((k[0] + dx, k[1] + dy, k[2] + dz), ()):
                d = _dist(p, it["pos"])
                if d <= r:
                    yield it, d


def frontier(systems: list[dict], power: str, reach: float) -> tuple[list[dict], list[dict]]:
    """Rival systems within reach of any system our power holds."""
    ours = [s for s in systems if s["power"] == power]
    if not ours:
        raise ValueError(f"No systems held by {power} in the galaxy database.")
    grid = _Grid(ours, max(reach, 5.0))
    front = []
    for s in systems:
        if s["power"] == power:
            continue
        best = None
        for o, d in grid.near(s["pos"], reach):
            if best is None or d < best[1]:
                best = (o["name"], d)
        if best:
            front.append(dict(s, nearest_ours=best[0], border_ly=round(best[1], 1)))
    return ours, front


def cascades(systems: list[dict], targets: list[dict]) -> dict[str, dict]:
    """For each rival anchor in targets, which of its power's exploited
    systems would lose their only support if it dropped one tier."""
    anchors = [s for s in systems if s["state"] in SUPPORT_RANGE]
    agrid = _Grid(anchors, 30.0)
    exploited = {}
    for s in systems:
        if s["state"] != "Exploited":
            continue
        sup = [(a, d) for a, d in agrid.near(s["pos"], 30.0)
               if a["power"] == s["power"] and d <= SUPPORT_RANGE[a["state"]]]
        exploited[s["name"]] = (s, sup)
    out = {}
    for t in targets:
        if t["state"] not in SUPPORT_RANGE:
            continue
        lost = []
        after = SUPPORT_RANGE.get(TIER_DOWN[t["state"]], 0.0)
        for e, sup in exploited.values():
            if e["power"] != t["power"]:
                continue
            mine = [d for a, d in sup if a["name"] == t["name"]]
            if not mine or mine[0] <= after:
                continue
            if all(a["name"] == t["name"] for a, _ in sup):
                lost.append(e["name"])
        out[t["name"]] = {"orphans": len(lost), "orphan_names": sorted(lost)[:12]}
    return out


# ------------------------------------------------------- powerplay layer ---

def _pp_scn(rec: dict, ours: str, squad: dict) -> dict | None:
    try:
        data = json.loads(rec["data"] or "{}")
    except ValueError:
        return None
    pp = data.get("powerplay") or {}
    if not pp.get("state") and not rec.get("state"):
        return None
    n = sim._pp_norm(pp) if pp else {"state": rec["state"], "controlling_power": rec["power"],
                                      "control_progress": None, "reinforcement": 0.0, "undermining": 0.0,
                                      "conflict": []}
    n["state"] = n["state"] or rec["state"]
    n["controlling_power"] = n["controlling_power"] or rec["power"]
    now = time.time()
    t = sim._epoch(data.get("timestamp") or rec.get("updated")) or now
    stale = sim.cycle_start(t) < sim.cycle_start(now)
    has_progress = n["control_progress"] is not None
    return {
        "system": rec["name"], "source": "galaxy database (unverified)", "verified": False,
        "data_time": data.get("timestamp"), "stale_week": stale,
        "state": n["state"], "controlling_power": n["controlling_power"],
        # No progress reading: assume the middle of the band.
        "control_progress": n["control_progress"] if has_progress else 0.5,
        "progress_known": has_progress,
        "reinforcement": 0.0 if stale else n["reinforcement"],
        "undermining": 0.0 if stale else n["undermining"], "conflict": [],
        "week_elapsed": round(min(1.0, max(0.0, (now - sim.cycle_start(now)) / sim.WEEK_S)), 3),
        "data_elapsed": 0.0 if stale else round(min(1.0, max(0.0, (t - sim.cycle_start(t)) / sim.WEEK_S)), 3),
        "weekly_history": [],
        "campaign": {"our_power": ours, "target_power": n["controlling_power"], "goal": "undermine"},
        "squadron": squad,
    }


def _pp_one(args) -> dict | None:
    rec, ours, squad, weeks, runs, seed, data_dir, orphans = args
    scn = _pp_scn(rec, ours, squad)
    if not scn:
        return None
    res = sim.simulate_powerplay(scn, weeks=weeks, runs=runs, seed=seed, data_dir=data_dir, trace_runs=0)
    # The same weeks without us: what happens anyway.
    idle = dict(scn, squadron=dict(squad, commanders=0))
    base = sim.simulate_powerplay(idle, weeks=weeks, runs=runs, seed=seed, data_dir=data_dir, trace_runs=0)
    return {"rec": rec, "scn": scn, "res": res, "base": base["success_chance"], "orphans": orphans}


def powerplay_layer(front: list[dict], ours: str, casc: dict, squad: dict, weeks: int, runs: int,
                    seed: int, data_dir: str | None, workers: int | None = None) -> list[dict]:
    jobs = [(rec, ours, squad, weeks, runs, seed + i, data_dir, casc.get(rec["name"], {}).get("orphans", 0))
            for i, rec in enumerate(front)]
    workers = workers or max(1, (os.cpu_count() or 2) - 2)
    if workers == 1:
        done = [_pp_one(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            done = list(ex.map(_pp_one, jobs, chunksize=64))
    rows = []
    for d in done:
        if not d:
            continue
        rec, scn, res, orphans = d["rec"], d["scn"], d["res"], d["orphans"]
        squad_week = res["squad_merits_per_week"]
        others_u = res["others_per_week"]["undermining"]
        others_r = res["others_per_week"]["reinforcement"]
        # Cover: how much of the week's undermining would be ours. Our merits
        # hide best among other underminers; heavy reinforcement means the
        # defenders are watching.
        cover = others_u / (others_u + squad_week) if squad_week else 1.0
        watched = others_r / (others_r + squad_week) if squad_week else 0.0
        value = 1 + orphans
        # With no reading the start and the other players' pace are guesses
        # (and other players are assumed idle), so the chance is discounted.
        confidence = 1.0 if scn["progress_known"] and not scn["stale_week"] else (0.6 if scn["progress_known"] else 0.35)
        # What our squadron adds: the chance with us minus the chance without.
        # A system that falls anyway still earns a little, as cover for a
        # finishing push; one we decide earns the most.
        lift = max(0.0, res["success_chance"] - d["base"])
        score = (lift + 0.15 * res["success_chance"]) * value * (0.6 + 0.4 * cover) * (1 - 0.5 * watched) * confidence
        rows.append({
            "system": rec["name"], "power": rec["power"], "state": scn["state"],
            "progress": scn["control_progress"] if scn["progress_known"] else None,
            "border_ly": rec["border_ly"], "nearest_ours": rec["nearest_ours"],
            "success_chance": res["success_chance"], "without_us": d["base"], "lift": round(lift, 3),
            "median_weeks": res["median_weeks"],
            "merits_needed_this_week": res["merits_needed_this_week"] if scn["progress_known"] else None,
            "others_reinforcement": others_r, "others_undermining": others_u,
            "cover": round(cover, 2), "watched": round(watched, 2),
            "orphans": orphans, "orphan_names": casc.get(rec["name"], {}).get("orphan_names", []),
            "score": round(score, 3), "confidence": confidence, "data_time": scn["data_time"],
        })
    rows.sort(key=lambda r: -r["score"])
    return rows


# ------------------------------------------------------------- BGS layer ---

def _bgs_scn(rec: dict, squad: dict) -> dict | None:
    try:
        data = json.loads(rec["data"] or "{}")
    except ValueError:
        return None
    facs = data.get("factions") or []
    ctrl = data.get("controlling_faction")
    if len(facs) < 2 or not ctrl:
        return None
    factions = []
    # Some sources give influence as a fraction, some as a percentage.
    scale = 100.0 if sum(float(f.get("influence") or 0) for f in facs) <= 1.5 else 1.0
    for f in facs:
        inf = float(f.get("influence") or 0) * scale
        states = f.get("active") or ([f["state"]] if f.get("state") not in (None, "None", "") else [])
        # Station ownership is not in the database: the controller is given
        # two assets and any faction over 5% one, which is typical.
        assets = 2 if f["name"] == ctrl else (1 if inf >= 5.0 else 0)
        factions.append({"name": f["name"], "influence": inf, "government": f.get("government") or "",
                         "allegiance": f.get("allegiance") or "", "states": sorted(set(states)),
                         "pending": sorted(set(f.get("pending") or [])), "assets": assets, "services": None})
    return {
        "format": "ed-territory-scenario/2", "system": rec["name"],
        "population": data.get("population") or rec.get("population") or 1_000_000,
        "controlling_faction": ctrl, "factions": factions, "conflicts": sim._conflicts_from(data),
        "campaign": {"our_faction": None, "target_faction": ctrl, "goal": "unseat"},
        "squadron": squad, "overrides": {}, "data_time": data.get("timestamp"),
    }


def proxies(scn: dict, n: int = 3) -> list[str]:
    """Factions worth backing against the controller: the strongest ones
    with assets. Anarchies come last when combat is to be avoided, because
    they never get elections."""
    ctrl = scn["controlling_faction"]
    cands = [f for f in scn["factions"] if f["name"] != ctrl and f.get("assets")]
    cands.sort(key=lambda f: (f.get("government") == "Anarchy", -f["influence"]))
    return [f["name"] for f in cands[:n]]


def generate_strategies(count: int, seed: int = 7, combat: str = "avoid") -> dict[str, dict]:
    """The built-in strategies plus `count` generated ones covering opening
    length, how effort is split, negative work, budget and conflict choice.
    With combat "avoid", conflicts are only fought where missions decide them
    (elections) and the built-ins are switched to that too."""
    rng = random.Random(seed)
    modes = ("noncombat",) if combat == "avoid" else ("noncombat", "match", "combat")
    splits = {
        "direct": {"ours": 1.0},
        "dilute2": {"ours": 0.5, "rival1": 0.25, "rival2": 0.25},
        "dilute3": {"ours": 0.4, "rival1": 0.2, "rival2": 0.2, "rival3": 0.2},
        "rivals": {"rival1": 0.5, "rival2": 0.5},
        "rivals3": {"rival1": 0.34, "rival2": 0.33, "rival3": 0.33},
        "lean": {"ours": 0.7, "rival1": 0.3},
    }
    space = list(itertools.product(
        (0, 5, 7, 10, 14),                    # opening length in days (0 = single phase)
        list(splits),                          # opening split
        ("direct", "dilute2", "lean"),         # second phase split
        (0.0, 0.1, 0.2, 0.35),                 # negative share
        (0.5, 0.75, 1.0, 1.4),                 # budget factor
        modes,                                 # conflict mode
    ))
    rng.shuffle(space)
    out: dict[str, dict] = {}
    for k, v in sim.BUILTIN_STRATEGIES.items():
        if combat == "avoid":
            if any(ph.get("conflict_mode") == "combat" for ph in v["phases"]):
                continue
            v = dict(v, phases=[dict(ph, conflict_mode="noncombat") for ph in v["phases"]])
        out[k] = dict(v)
    base = len(out)
    for opening, s1, s2, neg, bf, mode in space:
        if len(out) >= count + base:
            break
        if opening == 0:
            name = f"{s1} neg{int(neg * 100)} x{bf:g} {mode}"
            phases = [{"alloc": splits[s1], "negative_target": neg, "budget_factor": bf, "conflict_mode": mode}]
        else:
            name = f"{s1} {opening}d then {s2} neg{int(neg * 100)} x{bf:g} {mode}"
            # The opening is the quiet part: negative work only in the strike.
            phases = [{"until_day": opening, "alloc": splits[s1], "budget_factor": min(bf, 1.0), "conflict_mode": mode},
                      {"alloc": splits[s2], "negative_target": neg, "budget_factor": bf, "conflict_mode": mode}]
        if name in out:
            continue
        out[name] = {"description": "generated", "phases": phases,
                     "traits": {"opening": opening, "split": s1, "strike": s2, "negative": neg,
                                "budget": bf, "conflict": mode}}
    return out


def _score(results: list[dict], budget: float, stealth: float) -> tuple[float, float, float | None, float]:
    wins = [r for r in results if r["success"]]
    p = len(wins) / len(results)
    fp = statistics.mean(r["footprint"] for r in results)
    med = statistics.median(r["days"] for r in wins) if wins else None
    return p - stealth * fp / max(budget, 1e-6), p, med, fp


MISSION_KINDS = ("courier, cargo and data delivery, source and return, passenger and salvage missions "
                 "(no combat; massacre, assassination and pirate hunts left out)")


def mission_plan(scn: dict, strategy: dict, proxy: str, budget: float, days: int, mix: dict,
                 avg_plus: float = 2.0) -> dict:
    """Turn a strategy into the missions a squadron would run each day.
    One effort unit is one + of influence on a mission reward, so a mission
    with ++ is two units."""
    target = scn["controlling_faction"]
    inf = {f["name"]: f["influence"] for f in scn["factions"]}
    rivals = sorted((f for f in inf if f not in (target, proxy)), key=lambda f: -inf[f])
    roles = {"ours": proxy, "rival1": rivals[0] if rivals else None,
             "rival2": rivals[1] if len(rivals) > 1 else None, "rival3": rivals[2] if len(rivals) > 2 else None}
    m_share = float(mix.get("missions", 0.5))
    uv = sim.DEFAULT_MODEL["unit_values"]
    d_share, t_share = float(mix.get("data", 0.0)), float(mix.get("trade", 0.0))
    phases, start = [], 0
    for ph in strategy["phases"]:
        end = min(int(ph.get("until_day", days)), days)
        if end <= start:
            continue
        units = budget * float(ph.get("budget_factor", 1.0))
        work = []
        for role, share in ph.get("alloc", {}).items():
            fac = roles.get(role, role if role in inf else None)
            if not fac:
                continue
            u = units * share
            work.append({"faction": fac, "influence": round(inf.get(fac, 0.0), 1),
                         "pluses_per_day": round(u * m_share, 1),
                         "missions_per_day": round(u * m_share / avg_plus, 1),
                         "other_units_per_day": round(u * (1 - m_share), 1),
                         # The non-mission share in credits: exploration data sold and trade profit made.
                         "data_mcr_per_day": round(u * d_share / uv["data_per_mcr"], 1),
                         "trade_mcr_per_day": round(u * t_share / uv["trade_profit_per_mcr"], 1)})
        neg = units * float(ph.get("negative_target", 0.0))
        phases.append({"days": f"{start + 1} to {end}", "work": work,
                       "abandon_per_day": round(neg, 1) if neg else 0.0,
                       "conflicts": ph.get("conflict_mode", "match")})
        start = end
    return {"system": scn["system"], "target": target, "target_influence": round(inf.get(target, 0.0), 1),
            "backing": proxy, "avg_plus": avg_plus, "mission_share": m_share, "phases": phases}


def format_mission_plan(p: dict) -> list[str]:
    worked = {w["faction"] for ph in p["phases"] for w in ph["work"]}
    how = f"by backing {p['backing']}" if p["backing"] in worked else \
        f"by raising its rivals until {p['backing']} overtakes it (no work for {p['backing']} itself)"
    L = [f"{p['system']}: unseat {p['target']} ({p['target_influence']:g}%) {how}."]
    for ph in p["phases"]:
        L.append(f"  Days {ph['days']}:")
        for w in ph["work"]:
            bits = [f"{w[k]:g} Mcr of {what}" for k, what in (("data_mcr_per_day", "exploration data sold"),
                                                                ("trade_mcr_per_day", "trade profit"))
                    if w.get(k, 0) >= 0.5]
            extra = f", plus about {' and '.join(bits)} at their stations" if bits else ""
            L.append(f"    {w['faction']} ({w['influence']:g}%): about {w['missions_per_day']:g} missions a day "
                     f"at {p['avg_plus']:g} + each ({w['pluses_per_day']:g} + a day){extra}")
        if ph["abandon_per_day"]:
            L.append(f"    Against {p['target']}: take about {ph['abandon_per_day']:g} of its delivery or courier missions "
                     "a day and abandon them (each counts about -1, no crime; spread them out)")
        L.append({"noncombat": "    Conflicts: fight elections only, with the same missions on each election day. "
                               "If a war starts, sit it out; nothing moves until it ends.",
                  "match": "    Conflicts: elections with missions; wars need conflict zones.",
                  "combat": "    Conflicts: wars only, in conflict zones."}.get(ph["conflicts"], ""))
    L.append(f"  Mission types: {MISSION_KINDS}. Take the ones whose influence goes to the faction above "
             f"in this system, and skip any that also give + to {p['target']}.")
    L.append(f"  Never: missions, trade or data sales for {p['target']}.")
    return L


def _search_one(args) -> dict:
    """Successive halving over every strategy and every faction worth
    backing, for one system."""
    scn, strategies, model, days, budget, runs, stealth, seed, mix, avg_plus = args
    rng = random.Random(seed)
    backs = proxies(scn) or [None]
    scns = {b: dict(scn, campaign=dict(scn["campaign"], our_faction=b)) for b in backs}
    alive = [(b, n) for b in backs for n in strategies]
    pool = {k: [] for k in alive}
    rounds = (max(8, runs // 6), max(16, runs // 3), runs)
    for i, n_runs in enumerate(rounds):
        for k in alive:
            need = n_runs - len(pool[k])
            pool[k] += [sim._run_once(scns[k[0]], strategies[k[1]], model, days, budget, rng) for _ in range(max(0, need))]
        ranked = sorted(alive, key=lambda k: -_score(pool[k], budget, stealth)[0])
        if i < len(rounds) - 1:
            alive = ranked[:max(3, len(ranked) // 3)]
    total_runs = sum(len(v) for v in pool.values())
    best = []
    for b, name in ranked[:5]:
        res = pool[(b, name)]
        sc, p, med, fp = _score(res, budget, stealth)
        best.append({"strategy": name, "backing": res[0]["proxy"], "score": round(sc, 3), "success_chance": round(p, 3),
                     "median_days": med, "footprint_per_day": round(fp, 2), "runs": len(res),
                     "negative_share": round(statistics.mean(r["negative"] for r in res) / max(budget * days, 1e-6), 3),
                     "combat_units": round(statistics.mean(r["combat"] for r in res), 1),
                     "conflicts": round(statistics.mean(r["conflicts"] for r in res), 2),
                     "proxy": res[0]["proxy"]})
    plan = None
    if best and best[0]["proxy"]:
        plan = mission_plan(scn, strategies[best[0]["strategy"]], best[0]["proxy"], budget, days, mix, avg_plus)
    return {"system": scn["system"], "controller": scn["controlling_faction"], "population": scn["population"],
            "best": best, "plan": plan, "strategies_tried": len(pool), "runs": total_runs}


def bgs_layer(front: list[dict], squad: dict, n_strategies: int, runs: int, days: int, stealth: float,
              seed: int, workers: int | None, data_dir: str | None, progress=None, combat: str = "avoid",
              avg_plus: float = 2.0) -> dict:
    model = sim.load_model(data_dir)
    strategies = generate_strategies(n_strategies, seed, combat)
    budget = float(squad["commanders"]) * float(squad["hours_per_day"]) * float(squad["units_per_hour"])
    mix = squad.get("activity_mix") or model["activity_mix"]
    jobs = []
    for i, rec in enumerate(front):
        scn = _bgs_scn(rec, squad)
        if scn:
            jobs.append((scn, strategies, model, days, budget, runs, stealth, seed * 1000 + i, mix, avg_plus))
    rows = []
    workers = workers or max(1, (os.cpu_count() or 2) - 2)
    if workers == 1 or len(jobs) < 4:
        for j in jobs:
            rows.append(_search_one(j))
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for k, r in enumerate(ex.map(_search_one, jobs, chunksize=2)):
                rows.append(r)
                if progress and k % 25 == 0:
                    progress(f"{k + 1}/{len(jobs)} systems searched")
    rows.sort(key=lambda r: -(r["best"][0]["score"] if r["best"] else -9))
    # Which kinds of plan win, across all systems.
    traits: dict[str, dict[str, int]] = {}
    for r in rows:
        if not r["best"]:
            continue
        t = strategies[r["best"][0]["strategy"]].get("traits")
        if not t:
            traits.setdefault("builtin", {}).setdefault(r["best"][0]["strategy"], 0)
            traits["builtin"][r["best"][0]["strategy"]] += 1
            continue
        for k, v in t.items():
            traits.setdefault(k, {}).setdefault(str(v), 0)
            traits[k][str(v)] += 1
    return {"systems": rows, "strategies": len(strategies), "budget": budget, "winning_traits": traits,
            "scenarios": sum(len(proxies(j[0]) or [None]) for j in jobs) * len(strategies),
            "runs": sum(r["runs"] for r in rows), "activity_mix": mix, "combat": combat}


UNDERMINE_KINDS = ("Odyssey settlement power data and power goods taken from the rival's settlements in the system; "
                   "holoscreen hacking at the rival's stations; check the Powerplay screen for the activities "
                   "that currently pay most")


def undermine_plan(r: dict, squad: dict) -> dict:
    """Merits a week and hours per commander for a Powerplay pick, done
    without combat."""
    per_week = float(squad["commanders"]) * float(squad["hours_per_day"]) * 7 * float(squad["merits_per_hour"])
    need = r.get("merits_needed_this_week")
    hours = round(need / float(squad["merits_per_hour"]) / max(1, int(squad["commanders"])), 1) if need else None
    return {"merits_per_week": round(per_week), "needed_this_week": need, "hours_each_this_week": hours,
            "activities": UNDERMINE_KINDS}


# ------------------------------------------------------------------ sweep ---

def sweep(power: str, reach: float = 20.0, rivals: list[str] | None = None,
          commanders: int = 3, hours_per_day: float = 1.5, units_per_hour: float = 4.0,
          merits_per_hour: float | None = None, n_strategies: int = 60, runs: int = 120, days: int = 30,
          weeks: int = 4, pp_runs: int = 400, stealth: float = 0.4, max_systems: int = 400,
          seed: int = 1, workers: int | None = None, data_dir: str | None = None, progress=None,
          combat: str = "avoid", avg_plus: float = 2.0, mix: dict | None = None) -> dict:
    t0 = time.time()
    # Missions first: most of the squadron's time on missions, the rest on
    # data and profitable trade, none on bounty hunting.
    mix = mix or ({"missions": 0.8, "data": 0.1, "trade": 0.1} if combat == "avoid" else None)
    systems = load_power_systems(data_dir)
    names = {s["power"].lower(): s["power"] for s in systems}
    power = names.get(power.lower(), power)
    ours, front = frontier(systems, power, reach)
    if rivals:
        want = {r.lower() for r in rivals}
        front = [s for s in front if s["power"].lower() in want or any(w in s["power"].lower() for w in want)]
    by_power: dict[str, dict[str, int]] = {}
    for s in front:
        by_power.setdefault(s["power"], {}).setdefault(s["state"] or "?", 0)
        by_power[s["power"]][s["state"] or "?"] += 1
    casc = cascades(systems, front)
    model = sim.load_model(data_dir)
    if merits_per_hour is None:
        merits_per_hour = model["powerplay"]["merits_per_hour"]
    pp_squad = {"commanders": commanders, "hours_per_day": hours_per_day, "merits_per_hour": round(float(merits_per_hour))}
    if progress:
        progress(f"{len(front)} rival systems within {reach:g} ly of {len(ours)} {power} systems")
    pp_rows = powerplay_layer(front, power, casc, pp_squad, weeks, pp_runs, seed, data_dir, workers)
    # BGS search on the systems that matter most: the best Powerplay picks
    # first, then the closest, up to max_systems.
    order = {r["system"]: i for i, r in enumerate(pp_rows)}
    picked = sorted(front, key=lambda s: (order.get(s["name"], 10**6), s["border_ly"]))[:max_systems]
    fill_factions(picked, data_dir)
    bgs_squad = {"commanders": commanders, "hours_per_day": hours_per_day, "units_per_hour": units_per_hour,
                 "activity_mix": mix}
    bgs = bgs_layer(picked, bgs_squad, n_strategies, runs, days, stealth, seed, workers, data_dir, progress,
                    combat, avg_plus)
    # Combined ranking: Powerplay value times how quietly the BGS can be
    # turned there too.
    bgs_by = {r["system"]: r for r in bgs["systems"]}
    combined = []
    for r in pp_rows:
        b = bgs_by.get(r["system"])
        bb = b["best"][0] if b and b["best"] else None
        bgs_part = max(0.0, bb["score"]) if bb else 0.0
        combined.append({"system": r["system"], "power": r["power"], "state": r["state"],
                         "pp_score": r["score"], "bgs_score": round(bgs_part, 3),
                         "score": round(r["score"] * (0.5 + bgs_part), 3),
                         "bgs_plan": bb["strategy"] if bb else None, "backing": bb["proxy"] if bb else None,
                         "bgs_success": bb["success_chance"] if bb else None,
                         "mission_plan": b.get("plan") if b and bb and bb["success_chance"] >= 0.5 else None,
                         "undermine": undermine_plan(r, pp_squad)})
    combined.sort(key=lambda r: -r["score"])
    return {
        "power": power, "reach": reach, "our_systems": len(ours), "frontier": len(front),
        "by_power": by_power, "powerplay": pp_rows, "bgs": bgs, "combined": combined,
        "settings": {"commanders": commanders, "hours_per_day": hours_per_day, "units_per_hour": units_per_hour,
                     "merits_per_hour": merits_per_hour, "strategies": n_strategies, "runs": runs, "days": days,
                     "weeks": weeks, "pp_runs": pp_runs, "stealth": stealth, "seed": seed, "combat": combat,
                     "avg_plus": avg_plus, "activity_mix": mix},
        "seconds": round(time.time() - t0, 1),
    }


def save(res: dict, data_dir: str | None = None) -> str:
    d = os.path.join(data_dir or sim.data_dir_default(), "sweeps")
    os.makedirs(d, exist_ok=True)
    safe = "".join(c if c.isalnum() else "_" for c in res["power"])
    path = os.path.join(d, f"{safe}_{time.strftime('%Y%m%d_%H%M')}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    return path


def format_sweep(res: dict, top: int = 15, plans: int = 5) -> str:
    b = res["bgs"]
    L = [f"Frontier sweep for {res['power']}: {res['frontier']} rival systems within {res['reach']:g} ly "
         f"of {res['our_systems']} of ours.",
         f"{b['scenarios']:,} system and strategy pairs, {b['runs']:,} simulated campaigns, "
         f"{len(res['powerplay'])} Powerplay forecasts, in {res['seconds']:g} s.", "",
         "Neighbours on the border:"]
    for p, st in sorted(res["by_power"].items(), key=lambda kv: -sum(kv[1].values())):
        L.append(f"  {p}: {sum(st.values())} systems ("
                 + ", ".join(f"{n} {k}" for k, n in sorted(st.items(), key=lambda kv: -kv[1])) + ")")
    L += ["", "Best places to start (Powerplay value x quiet BGS plan):"]
    for r in res["combined"][:top]:
        plan = f"BGS: back {r['backing']} with {r['bgs_plan']} ({round(r['bgs_success'] * 100)}%)"             if r["mission_plan"] else "BGS: no quiet plan in 30 days, Powerplay only"
        L.append(f"  {r['system']} ({r['power']}, {r['state']}): score {r['score']:g}. {plan}")
    L += ["", "Powerplay undermining picks:"]
    for r in res["powerplay"][:top]:
        prog = f", progress {round(r['progress'] * 100)}%" if r["progress"] is not None else ", no Powerplay reading, guessed"
        orph = f", {r['orphans']} exploited systems lose support if it drops" if r["orphans"] else ""
        L.append(f"  {r['system']} ({r['power']}, {r['state']}{prog}): {round(r['success_chance'] * 100)}% in "
                 f"{res['settings']['weeks']} weeks with us, {round(r['without_us'] * 100)}% without{orph}; others {r['others_reinforcement']:,} reinforcing, "
                 f"{r['others_undermining']:,} undermining a week; {r['border_ly']:g} ly from {r['nearest_ours']}")
    L += ["", "BGS picks (unseat the controller):"]
    for r in b["systems"][:top]:
        if not r["best"]:
            continue
        x = r["best"][0]
        med = f", median {x['median_days']:g} days" if x["median_days"] else ""
        L.append(f"  {r['system']} ({r['controller']}): back {x['proxy']} with {x['strategy']}, "
                 f"{round(x['success_chance'] * 100)}%{med}, footprint {x['footprint_per_day']:g}/day")
    L += ["", f"Mission plans for the top picks (squadron of {res['settings']['commanders']}, "
          f"{res['settings']['hours_per_day']:g} h a day each, {round(res['settings']['activity_mix'].get('missions', 0.5) * 100) if res['settings'].get('activity_mix') else 50}% "
          "of the time on missions):"]
    shown = 0
    for r in res["combined"]:
        if shown >= plans:
            break
        if not r["mission_plan"]:
            continue
        shown += 1
        L.append("")
        L += format_mission_plan(r["mission_plan"])
        u = r["undermine"]
        need = f"; about {u['needed_this_week']:,} merits still needed this week, {u['hours_each_this_week']:g} h for each commander"             if u["needed_this_week"] else ""
        L.append(f"  Powerplay at the same time: undermine {r['power']} here, about {u['merits_per_week']:,} merits a week{need}. "
                 f"Without combat: {u['activities']}. These are crimes in the system, so use a clean ship in Solo.")
    L += ["", "What wins across the border (count of systems where it was the best plan):"]
    for k, v in b["winning_traits"].items():
        L.append(f"  {k}: " + ", ".join(f"{a} {n}" for a, n in sorted(v.items(), key=lambda kv: -kv[1])))
    L += ["", "Data: local galaxy database, unverified; station ownership estimated. "
          "Confirm a pick with `simulate SYSTEM` after a jump in."]
    return "\n".join(L)
