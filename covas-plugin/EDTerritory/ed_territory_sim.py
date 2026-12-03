"""Outcome simulator for BGS takeover strategies.

Frontier's real BGS formula is not public. This is a Monte Carlo model built
from community observations, with every constant kept in a model file
(model.json) that the learning step recalibrates from your own logged work
and observed influence changes. Treat results as a comparison between
strategies on the same scenario, not as a promise of exact days.

Files (all in the campaign data folder unless a path is given):
  scenarios/<name>.json   scenario snapshots (see docs/SIMULATOR.md)
  model.json              tunable constants, updated by calibrate()
  observations.jsonl      (effort, observed influence change) pairs
  outcomes.jsonl          real campaign results per strategy
  sim_history.jsonl       summary of every simulation run

Standard library only, so it runs inside COVAS:NEXT.
"""

from __future__ import annotations

import json
import math
import os
import random
import statistics
import time
from typing import Any

import ed_territory_core as core

# ------------------------------------------------------------------ model ---

DEFAULT_MODEL: dict[str, Any] = {
    "version": 1,
    # How many effort units each kind of work is worth. One unit is about one
    # mission with a single + influence reward.
    "unit_values": {
        "mission_plus": 1.0,          # per + on a mission's influence reward
        "data_per_mcr": 0.4,          # exploration data, per million credits sold
        "organic_per_mcr": 0.15,      # organic data, per million credits
        "trade_profit_per_mcr": 0.5,  # trade profit, per million credits
        "bounty_per_mcr": 0.3,        # bounty vouchers, per million credits
        "trade_buy_per_mcr": 0.05,    # buying from a faction's market, per million spent
        "black_market_per_mcr": 0.5,  # black market profit, counted against the station's faction
        "murder": 0.5,                # per murder, against the victim's faction
        "carrier_factor": 0.5,        # bounties cashed at a fleet carrier count half
    },
    # Influence points gained per effort unit at the reference population.
    # Starting guess: a busy squadron day (about 18 units) moves a
    # million-population system by about 2 points and a tiny one by about 5.
    "influence_per_unit": 0.1,
    "pop_reference": 1_000_000,
    "pop_exponent": 0.25,            # smaller systems swing harder
    "pop_scale_min": 0.3,
    "pop_scale_max": 3.0,
    # Daily random movement per faction from other players and the sim itself.
    "background_noise": 0.6,
    # Effort the target's own supporters put in each day, in units.
    "target_support_units": 1.0,
    # Conflicts
    "conflict_gap": 5.0,
    "conflict_min_influence": 3.0,
    "conflict_pending_days": 1,
    "conflict_days_to_win": 4,
    "conflict_max_days": 7,
    "conflict_cooldown_days": 4,
    "conflict_type_weights": {"war": 0.5, "election": 0.33, "civil_war": 0.17},
    "day_win_margin_units": 1.0,
    "opponent_conflict_units": 2.0,
    "loser_influence_penalty": 4.0,
    "stake_flips_control_prob": 0.6,
    # States
    "expansion_level": 75.0,
    "retreat_level": 2.5,
    "retreat_days": 5,
    # Footprint (how visible the campaign is): weight per unit of each kind.
    "footprint_weights": {"negative": 3.0, "combat": 1.5, "spike": 1.0, "base": 0.1},
    # Learning bookkeeping
    "calibration": {"observations": 0, "prior_weight": 20.0, "updated": None},
}


def data_dir_default() -> str:
    appdata = os.environ.get("APPDATA", "")
    covas = os.path.join(appdata, "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def _path(data_dir: str | None, name: str) -> str:
    d = data_dir or os.environ.get("ED_TERRITORY_DATA") or data_dir_default()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)


def load_model(data_dir: str | None = None) -> dict:
    model = json.loads(json.dumps(DEFAULT_MODEL))
    try:
        with open(_path(data_dir, "model.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        for k, v in saved.items():
            if isinstance(v, dict) and isinstance(model.get(k), dict):
                model[k].update(v)
            else:
                model[k] = v
    except (OSError, json.JSONDecodeError):
        pass
    return model


def save_model(model: dict, data_dir: str | None = None) -> None:
    with open(_path(data_dir, "model.json"), "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2)


def _append(data_dir: str | None, name: str, row: dict) -> None:
    with open(_path(data_dir, name), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _read_jsonl(data_dir: str | None, name: str) -> list[dict]:
    try:
        with open(_path(data_dir, name), encoding="utf-8") as fh:
            return [json.loads(l) for l in fh if l.strip()]
    except (OSError, json.JSONDecodeError):
        return []


def _rows(data_dir: str | None, kind: str) -> list[dict]:
    """Own observations or outcomes plus teammates' ones from a squadron
    campaign. Observations of the same system, faction and day count once."""
    own = _read_jsonl(data_dir, f"{kind}.jsonl")
    sync = core._sync()
    team = sync.team_rows(kind, data_dir) if sync else []
    if kind != "observations":
        return own + team
    seen, out = set(), []
    for o in own + team:
        key = (o.get("system"), o.get("faction"), (o.get("utc") or o.get("time") or "")[:10])
        if key in seen:
            continue
        seen.add(key)
        out.append(o)
    return out


def pop_scale(population: float | None, model: dict) -> float:
    pop = max(float(population or model["pop_reference"]), 100.0)
    s = (model["pop_reference"] / pop) ** model["pop_exponent"]
    return max(model["pop_scale_min"], min(model["pop_scale_max"], s))


# --------------------------------------------------------------- scenario ---

def scenario_from_system(name: str | None, camp: dict | None = None, goal: str = "flip",
                         commanders: int = 3, hours_per_day: float = 1.5,
                         units_per_hour: float = 4.0) -> dict:
    """Build a scenario: journal if you are there, else EDSM. The EDDN live
    feed is not used, because scenarios are saved and planned on and its
    reports cannot be verified."""
    camp = camp or {}
    data = core.get_system(name, live_ok=False)
    if not data or not data.get("factions"):
        raise ValueError(f"No faction data for {name or 'the current system'}.")
    sysname = data["system"]
    population = data.get("population")
    assets: dict[str, int] = {}
    try:
        if population is None:
            info = core._get_json("https://www.edsm.net/api-v1/system?" + core.urllib.parse.urlencode(
                {"systemName": sysname, "showInformation": 1}))
            population = (info or {}).get("information", {}).get("population")
        st = core._get_json("https://www.edsm.net/api-system-v1/stations?" + core.urllib.parse.urlencode(
            {"systemName": sysname}))
        for s in (st or {}).get("stations", []):
            owner = (s.get("controllingFaction") or {}).get("name")
            if owner:
                assets[owner] = assets.get(owner, 0) + 1
    except Exception:
        pass
    factions = []
    for f in data["factions"]:
        factions.append({
            "name": f["name"], "influence": f["influence"], "government": f["government"],
            "allegiance": f["allegiance"], "states": sorted(set(f["active"]) | set(f["pending"])),
            "assets": assets.get(f["name"], 1 if f["name"] == data.get("controlling_faction") else 0),
        })
    return {
        "format": "ed-territory-scenario/1",
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": data["source"],
        "data_time": data.get("timestamp"),
        "system": sysname,
        "population": population,
        "controlling_faction": data.get("controlling_faction"),
        "factions": factions,
        "campaign": {
            "our_faction": camp.get("our_faction"),
            "target_faction": camp.get("target_faction") or data.get("controlling_faction"),
            "goal": goal,
        },
        "squadron": {"commanders": commanders, "hours_per_day": hours_per_day,
                     "units_per_hour": units_per_hour},
        "overrides": {},
    }


def save_scenario(scn: dict, path: str | None = None, data_dir: str | None = None) -> str:
    if not path:
        safe = "".join(c if c.isalnum() else "_" for c in scn["system"])
        path = _path(data_dir, os.path.join("scenarios", f"{safe}_{time.strftime('%Y%m%d_%H%M')}.json"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(scn, fh, indent=2)
    return path


def load_scenario(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        scn = json.load(fh)
    if "factions" not in scn:
        raise ValueError("Not a scenario file (no factions).")
    return scn


# ------------------------------------------------------------- strategies ---

BUILTIN_STRATEGIES: dict[str, dict] = {
    "direct": {
        "description": "All effort to our faction (or the best proxy). Conflicts: match whatever type comes up.",
        "phases": [{"alloc": {"ours": 1.0}, "conflict_mode": "match"}],
    },
    "dilution": {
        "description": "Half to our faction, half spread over the two strongest other rivals of the target.",
        "phases": [{"alloc": {"ours": 0.5, "rival1": 0.25, "rival2": 0.25}, "conflict_mode": "match"}],
    },
    "dilution_then_direct": {
        "description": "Dilute for the first week, then put everything on our faction.",
        "phases": [{"until_day": 7, "alloc": {"ours": 0.4, "rival1": 0.3, "rival2": 0.3}, "conflict_mode": "match"},
                   {"alloc": {"ours": 1.0}, "conflict_mode": "match"}],
    },
    "election_only": {
        "description": "Direct push, non-combat only. Wins elections; cannot fight wars.",
        "phases": [{"alloc": {"ours": 1.0}, "conflict_mode": "noncombat"}],
    },
    "combat_only": {
        "description": "Direct push, but conflicts are fought only in conflict zones.",
        "phases": [{"alloc": {"ours": 1.0}, "conflict_mode": "combat"}],
    },
    "starve_negative": {
        "description": "70% to our faction, 30% negative actions against the target. Faster, very visible.",
        "phases": [{"alloc": {"ours": 0.7}, "negative_target": 0.3, "conflict_mode": "match"}],
    },
    "quiet_minimum": {
        "description": "Half the effort, all positive, spread out. Slowest, smallest footprint.",
        "phases": [{"alloc": {"ours": 0.3, "rival1": 0.1, "rival2": 0.1}, "conflict_mode": "noncombat"}],
    },
}


def _phase(strategy: dict, day: int) -> dict:
    for ph in strategy.get("phases", []):
        if day < ph.get("until_day", 10**9):
            return ph
    return strategy["phases"][-1]


# ------------------------------------------------------------- simulation ---

class _World:
    def __init__(self, scn: dict, model: dict, rng: random.Random):
        self.m = model
        self.rng = rng
        self.inf = {f["name"]: float(f["influence"]) for f in scn["factions"]}
        self.assets = {f["name"]: int(f.get("assets", 0)) for f in scn["factions"]}
        self.controller = scn.get("controlling_faction") or max(self.inf, key=self.inf.get)
        self.scale = pop_scale(scn.get("population"), model)
        self.conflict: dict | None = None
        self.pending: dict | None = None
        self.cooldown: dict[frozenset, int] = {}
        self.low_days: dict[str, int] = {}
        self.forced_types: dict = scn.get("overrides", {}).get("conflict_types", {})

    def normalise(self) -> None:
        for k in self.inf:
            self.inf[k] = max(self.inf[k], 0.0)
        tot = sum(self.inf.values()) or 1.0
        for k in self.inf:
            self.inf[k] = self.inf[k] * 100.0 / tot


def _pick_type(world: _World, a: str, b: str) -> str:
    key = "|".join(sorted([a, b]))
    if key in world.forced_types:
        return world.forced_types[key]
    w = world.m["conflict_type_weights"]
    r = world.rng.random() * sum(w.values())
    for t, v in w.items():
        r -= v
        if r <= 0:
            return t
    return "war"


def _run_once(scn: dict, strategy: dict, model: dict, days: int, budget: float,
              rng: random.Random, trace: list | None = None) -> dict:
    """One simulated campaign. With a trace list, each day's influence,
    controller and conflict are appended to it (used by the dashboard replay)."""
    w = _World(scn, model, rng)
    camp = scn.get("campaign", {})
    target = camp.get("target_faction") or w.controller
    goal = camp.get("goal", "flip")
    ours = camp.get("our_faction")
    if ours not in w.inf:
        # No foothold: back the strongest non-target faction that holds assets.
        cands = sorted((f for f in w.inf if f != target),
                       key=lambda f: (0 if w.assets.get(f, 0) > 0 else 1, -w.inf[f]))
        ours = cands[0] if cands else None
    fp = model["footprint_weights"]
    footprint = 0.0
    neg_total = combat_total = 0.0
    success_day = None
    conflicts = 0
    conflict_wins = 0
    sd = model["background_noise"] * w.scale

    for day in range(days):
        ph = _phase(strategy, day)
        rivals = sorted((f for f in w.inf if f not in (target, ours)), key=lambda f: -w.inf[f])
        role_map = {"ours": ours, "rival1": rivals[0] if rivals else None,
                    "rival2": rivals[1] if len(rivals) > 1 else None}
        frozen = set(w.conflict["pair"]) if w.conflict else set()
        effort = {f: 0.0 for f in w.inf}
        conflict_units = 0.0
        day_budget = budget * ph.get("budget_factor", 1.0)
        footprint += fp["base"] * day_budget
        footprint += fp["spike"] * max(0.0, day_budget - 1.5 * budget)

        if w.conflict and ours in w.conflict["pair"]:
            # Whole squadron commits to the conflict.
            mode = ph.get("conflict_mode", "match")
            ctype = w.conflict["type"]
            fits = mode == "match" or (mode == "noncombat" and ctype == "election") or \
                (mode == "combat" and ctype in ("war", "civil_war"))
            conflict_units = day_budget if fits else 0.0
            if fits and ctype in ("war", "civil_war"):
                combat_total += conflict_units
                footprint += fp["combat"] * conflict_units
        else:
            for role, share in ph.get("alloc", {}).items():
                fac = role_map.get(role, role if role in w.inf else None)
                if fac and fac in effort:
                    effort[fac] += day_budget * share
            neg = day_budget * ph.get("negative_target", 0.0)
            if neg and target in effort:
                effort[target] -= neg
                neg_total += neg
                footprint += fp["negative"] * neg

        # Influence movement for factions not frozen in a conflict
        if target in effort and target not in frozen:
            effort[target] += model["target_support_units"]
        for f in w.inf:
            if f in frozen:
                continue
            w.inf[f] += effort[f] * model["influence_per_unit"] * w.scale + rng.gauss(0.0, sd)
        w.normalise()

        # Resolve the active conflict
        if w.conflict:
            c = w.conflict
            a, b = c["pair"]
            mine = a if a == ours else (b if b == ours else None)
            opp_units = max(0.0, rng.gauss(model["opponent_conflict_units"], model["opponent_conflict_units"] * 0.5))
            if mine:
                # diff is from our side's point of view; turn it into pair order.
                diff = conflict_units - opp_units
                if mine == b:
                    diff = -diff
            else:
                diff = rng.gauss(0.0, model["opponent_conflict_units"])
            # side 0 means pair[0] won the day, side 1 means pair[1] did.
            side = 0 if diff > model["day_win_margin_units"] else (1 if diff < -model["day_win_margin_units"] else None)
            if side is not None:
                c["won"][side] += 1
            c["day"] += 1
            if max(c["won"]) >= model["conflict_days_to_win"] or c["day"] >= model["conflict_max_days"]:
                if c["won"][0] != c["won"][1]:
                    win = a if c["won"][0] > c["won"][1] else b
                    lose = b if win == a else a
                    if mine:
                        conflict_wins += 1 if win == ours else 0
                    if w.assets.get(lose, 0) > 0:
                        w.assets[lose] -= 1
                        w.assets[win] = w.assets.get(win, 0) + 1
                        if lose == w.controller and (w.assets[lose] == 0 or rng.random() < model["stake_flips_control_prob"]):
                            w.controller = win
                    w.inf[lose] -= model["loser_influence_penalty"]
                    w.inf[win] += model["loser_influence_penalty"]
                    w.normalise()
                w.cooldown[frozenset(c["pair"])] = model["conflict_cooldown_days"]
                w.conflict = None

        # Pending conflict becomes active
        if w.pending:
            w.pending["wait"] -= 1
            if w.pending["wait"] <= 0 and not w.conflict:
                w.conflict = {"pair": w.pending["pair"], "type": w.pending["type"], "won": [0, 0], "day": 0}
                conflicts += 1
                w.pending = None

        # New conflict trigger
        for k in list(w.cooldown):
            w.cooldown[k] -= 1
            if w.cooldown[k] <= 0:
                del w.cooldown[k]
        if not w.conflict and not w.pending:
            names = sorted(w.inf, key=lambda f: -w.inf[f])
            best = None
            for i, x in enumerate(names):
                for y in names[i + 1:]:
                    if w.assets.get(x, 0) <= 0 or w.assets.get(y, 0) <= 0:
                        continue
                    if min(w.inf[x], w.inf[y]) < model["conflict_min_influence"]:
                        continue
                    if frozenset((x, y)) in w.cooldown:
                        continue
                    # names is sorted high to low, so x >= y. Close factions fight;
                    # so does anyone who has overtaken the controller.
                    overtook = y == w.controller and w.inf[x] > w.inf[y]
                    if w.inf[x] - w.inf[y] <= model["conflict_gap"] or overtook:
                        prio = (ours in (x, y)) * 2 + (target in (x, y))
                        if best is None or prio > best[0]:
                            best = (prio, x, y)
            if best:
                _, x, y = best
                w.pending = {"pair": (x, y), "type": _pick_type(w, x, y), "wait": model["conflict_pending_days"]}

        # Retreat
        for f in list(w.inf):
            if w.inf[f] < model["retreat_level"] and f != w.controller:
                w.low_days[f] = w.low_days.get(f, 0) + 1
                if w.low_days[f] >= model["retreat_days"] and w.assets.get(f, 0) == 0:
                    del w.inf[f]
                    w.normalise()
            else:
                w.low_days.pop(f, None)

        done = (w.controller == ours) if goal == "flip" else (w.controller != target)
        if trace is not None:
            c = w.conflict
            trace.append({
                "day": day + 1, "inf": {k: round(v, 2) for k, v in w.inf.items()},
                "controller": w.controller,
                "conflict": {"pair": list(c["pair"]), "type": c["type"], "won": list(c["won"])} if c else None,
                "pending": {"pair": list(w.pending["pair"]), "type": w.pending["type"]} if w.pending else None,
                "effort": {k: round(v, 2) for k, v in effort.items() if v},
                "conflict_units": round(conflict_units, 2),
            })
        if done and success_day is None:
            success_day = day + 1
            break

    return {
        "success": success_day is not None,
        "days": success_day,
        "footprint": footprint / max(1, (success_day or days)),
        "negative": neg_total,
        "combat": combat_total,
        "conflicts": conflicts,
        "conflict_wins": conflict_wins,
        "final_target_influence": w.inf.get(target, 0.0),
        "proxy": ours,
    }


def simulate(scn: dict, strategies: dict[str, dict] | None = None, days: int = 30,
             runs: int = 400, budget: float | None = None, seed: int | None = None,
             data_dir: str | None = None, footprint_penalty: float = 0.15,
             record: bool = True) -> dict:
    model = load_model(data_dir)
    strategies = strategies or BUILTIN_STRATEGIES
    sq = scn.get("squadron", {})
    if budget is None:
        budget = float(sq.get("commanders", 3)) * float(sq.get("hours_per_day", 1.5)) * float(sq.get("units_per_hour", 4.0))
    rng = random.Random(seed)
    record_by_strategy = outcome_record(data_dir)
    rows = []
    for name, strat in strategies.items():
        res = [_run_once(scn, strat, model, days, budget, rng) for _ in range(runs)]
        wins = [r for r in res if r["success"]]
        p = len(wins) / runs
        med = statistics.median([r["days"] for r in wins]) if wins else None
        fp = statistics.mean(r["footprint"] for r in res)
        real = record_by_strategy.get(name, {"trials": 0, "successes": 0})
        # Blend the simulated chance with real results (5 pseudo-trials of sim weight).
        blended = (p * 5 + real["successes"]) / (5 + real["trials"])
        score = blended - footprint_penalty * (fp / max(budget, 1e-6))
        rows.append({
            "strategy": name, "description": strat.get("description", ""),
            "success_chance": round(p, 3), "median_days": med,
            "footprint_per_day": round(fp, 2), "real_trials": real["trials"],
            "real_successes": real["successes"], "blended_chance": round(blended, 3),
            "score": round(score, 3), "proxy": res[0]["proxy"] if res else None,
            "avg_conflicts": round(statistics.mean(r["conflicts"] for r in res), 2),
        })
    rows.sort(key=lambda r: -r["score"])
    result = {
        "system": scn.get("system"), "days": days, "runs": runs, "budget_units_per_day": budget,
        "model_observations": model["calibration"]["observations"], "results": rows,
    }
    if record:
        _append(data_dir, "sim_history.jsonl", {
            "time": time.strftime("%Y-%m-%d %H:%M"), "system": scn.get("system"),
            "goal": scn.get("campaign", {}).get("goal"), "budget": budget, "days": days,
            "best": rows[0]["strategy"] if rows else None,
            "results": [{k: r[k] for k in ("strategy", "success_chance", "median_days", "footprint_per_day")} for r in rows],
        })
    return result


def sample_runs(scn: dict, days: int = 30, budget: float | None = None, seed: int | None = None,
                data_dir: str | None = None, strategies: dict[str, dict] | None = None) -> dict:
    """One traced run per strategy, all from the same seed, for watching day by day."""
    model = load_model(data_dir)
    strategies = strategies or BUILTIN_STRATEGIES
    sq = scn.get("squadron", {})
    if budget is None:
        budget = float(sq.get("commanders", 3)) * float(sq.get("hours_per_day", 1.5)) * float(sq.get("units_per_hour", 4.0))
    seed = random.randrange(1 << 30) if seed is None else seed
    out = {}
    for name, strat in strategies.items():
        trace: list = []
        res = _run_once(scn, strat, model, days, budget, random.Random(seed), trace)
        out[name] = {"result": res, "days": trace}
    return {"seed": seed, "budget": budget, "runs": out}


def format_result(res: dict, top: int | None = None) -> str:
    rows = res["results"][:top] if top else res["results"]
    lines = [f"{res['system']}: {res['runs']} runs x {res['days']} days, budget {res['budget_units_per_day']:g} units/day, "
             f"model trained on {res['model_observations']} observations."]
    for i, r in enumerate(rows, 1):
        days = f"{r['median_days']:g} days" if r["median_days"] else "not within horizon"
        real = f", real {r['real_successes']}/{r['real_trials']}" if r["real_trials"] else ""
        lines.append(f"  {i}. {r['strategy']}: {round(r['success_chance'] * 100)}% success, median {days}, "
                     f"footprint {r['footprint_per_day']}/day{real}")
    if rows and rows[0].get("proxy"):
        lines.append(f"Backing: {rows[0]['proxy']}.")
    return "\n".join(lines)


# --------------------------------------------------------------- learning ---

def work_units(entry: dict, model: dict) -> dict[str, float]:
    """Effort units per faction from one log entry (only entries with raw data)."""
    uv = model["unit_values"]
    kind = entry.get("kind")
    effects = entry.get("effects") or {}
    if kind in ("missions", "mission_effects", "mission_failed"):
        return {f: n * uv["mission_plus"] for f, n in effects.items()}
    if kind == "crime":
        return {f: n * uv["murder"] for f, n in effects.items()}
    if kind in ("cz", "bonds"):
        return {}  # conflict work decides conflict days, not influence
    if kind == "bounties" and effects:
        factor = uv["bounty_per_mcr"] * (uv["carrier_factor"] if entry.get("carrier") else 1.0)
        return {f: float(n) / 1e6 * factor for f, n in effects.items()}
    value = float(entry.get("value_cr") or 0) / 1e6
    per = {"trade": uv["trade_profit_per_mcr"], "data": uv["data_per_mcr"],
           "organic": uv["organic_per_mcr"], "bounties": uv["bounty_per_mcr"],
           "trade_buy": uv["trade_buy_per_mcr"], "black_market": -uv["black_market_per_mcr"]}.get(kind)
    if per is None or not entry.get("faction") or entry["faction"] == "?":
        return {}
    if kind == "bounties" and entry.get("carrier"):
        per *= uv["carrier_factor"]
    return {entry["faction"]: value * per}


def _in_window(e: dict, since: str | None, old_tick: str | None, new_tick: str | None) -> bool:
    """Work shows in the influence after the next tick. With tick stamps on
    both checks, work stamped from the older check's tick up to (not
    including) the newer one is what the new numbers reflect. Entries without
    a stamp fall back to the time of the last check."""
    if old_tick and new_tick and e.get("tick"):
        return old_tick <= e["tick"] < new_tick
    return not since or e.get("time", "") > since


def record_observations(old_snap: dict, new_snap: dict, since: str | None, data_dir: str | None = None,
                        old_tick: str | None = None, new_tick: str | None = None) -> int:
    """Pair logged work between two snapshots with the influence change seen."""
    if old_tick and new_tick and new_tick <= old_tick:
        return 0  # no tick between the checks, so influence cannot have moved yet
    model = load_model(data_dir)
    entries = [e for e in core.campaign_log(data_dir) if e.get("kind") and _in_window(e, since, old_tick, new_tick)]
    n = 0
    for system, now in new_snap.items():
        if system.startswith("_"):
            continue
        prev = old_snap.get(system)
        if not prev:
            continue
        units: dict[str, float] = {}
        for e in entries:
            if (e.get("system") or "").lower() != system.lower():
                continue
            for f, u in work_units(e, model).items():
                units[f] = units.get(f, 0.0) + u
        pop = now.get("population")
        for f, cur in now["factions"].items():
            was = prev["factions"].get(f)
            if not was:
                continue
            in_conflict = any(s in core.CONFLICT_STATES for s in cur["states"] + was["states"])
            row = {
                "time": time.strftime("%Y-%m-%d %H:%M"), "system": system, "faction": f,
                "population": pop, "units": round(units.get(f, 0.0), 3),
                "delta": round(cur["inf"] - was["inf"], 3), "conflict": in_conflict,
            }
            _append(data_dir, "observations.jsonl", row)
            core._queue("observations", row, data_dir)
            n += 1
    return n


def calibrate(data_dir: str | None = None) -> str:
    """Refit influence_per_unit and background_noise from observations.

    Shrinks toward the current value with prior_weight pseudo-observations,
    so a handful of noisy days cannot swing the model wildly.
    """
    model = load_model(data_dir)
    sync = core._sync()
    if sync and sync.linked(data_dir):
        sync.pull(data_dir, force=True)
    obs = [o for o in _rows(data_dir, "observations") if not o.get("conflict")]
    if not obs:
        return "No observations yet. Run 'changes' daily while logging work to collect them."
    worked = [o for o in obs if o["units"] > 0]
    # Noise only from systems where nobody logged work that day; otherwise a
    # faction moves just because the squadron pushed its rivals.
    busy = {(o["system"], o["time"]) for o in worked}
    idle = [o for o in obs if o["units"] == 0 and (o["system"], o["time"]) not in busy]
    # Always shrink toward the built-in starting values, so calibrating twice
    # on the same data gives the same answer.
    k0 = DEFAULT_MODEL["influence_per_unit"]
    w0 = model["calibration"]["prior_weight"]
    sxy = sxx = 0.0
    for o in worked:
        x = o["units"] * pop_scale(o.get("population"), model)
        sxy += x * o["delta"]
        sxx += x * x
    k = (k0 * w0 + sxy) / (w0 + sxx) if worked else k0
    k = max(0.02, min(3.0, k))
    noise0 = DEFAULT_MODEL["background_noise"]
    noise = model["background_noise"]
    if len(idle) >= 5:
        # Root mean square of population-normalised daily moves with no logged work.
        scaled = [o["delta"] / pop_scale(o.get("population"), model) for o in idle]
        measured = math.sqrt(sum(x * x for x in scaled) / len(scaled))
        noise = round((noise0 * w0 + measured * len(idle)) / (w0 + len(idle)), 3)
    old_k = model["influence_per_unit"]
    model["influence_per_unit"] = round(k, 4)
    model["background_noise"] = noise
    model["calibration"]["observations"] = len(obs)
    model["calibration"]["updated"] = time.strftime("%Y-%m-%d %H:%M")
    save_model(model, data_dir)
    return (f"Calibrated on {len(obs)} observations ({len(worked)} with logged work). "
            f"Influence per unit {old_k} -> {model['influence_per_unit']}, background noise {noise}.")


def record_outcome(system: str, strategy: str, success: bool, days: int | None = None,
                   note: str = "", data_dir: str | None = None) -> str:
    row = {"time": time.strftime("%Y-%m-%d %H:%M"), "system": system, "strategy": strategy,
           "success": bool(success), "days": days, "note": note}
    _append(data_dir, "outcomes.jsonl", row)
    core._queue("outcomes", row, data_dir)
    rec = outcome_record(data_dir).get(strategy, {})
    return f"Recorded. {strategy}: {rec.get('successes', 0)} of {rec.get('trials', 0)} real campaigns succeeded."


def outcome_record(data_dir: str | None = None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for o in _rows(data_dir, "outcomes"):
        r = out.setdefault(o["strategy"], {"trials": 0, "successes": 0, "days": []})
        r["trials"] += 1
        if o["success"]:
            r["successes"] += 1
            if o.get("days"):
                r["days"].append(o["days"])
    return out


def learnings(data_dir: str | None = None) -> str:
    model = load_model(data_dir)
    obs = _rows(data_dir, "observations")
    sims = _read_jsonl(data_dir, "sim_history.jsonl")
    rec = outcome_record(data_dir)
    lines = [f"Model: influence per unit {model['influence_per_unit']}, background noise {model['background_noise']}, "
             f"calibrated on {model['calibration']['observations']} observations "
             f"(last {model['calibration']['updated'] or 'never'})."]
    lines.append(f"Observations collected: {len(obs)}. Simulations run: {len(sims)}.")
    if rec:
        lines.append("Real campaign record:")
        for s, r in sorted(rec.items(), key=lambda kv: -kv[1]["trials"]):
            avg = f", avg {round(sum(r['days']) / len(r['days']), 1)} days" if r["days"] else ""
            lines.append(f"  {s}: {r['successes']}/{r['trials']}{avg}")
    else:
        lines.append("No real campaign results recorded yet.")
    best: dict[str, int] = {}
    for s in sims:
        if s.get("best"):
            best[s["best"]] = best.get(s["best"], 0) + 1
    if best:
        lines.append("Most often best in simulation: " + ", ".join(f"{k} ({v})" for k, v in
                                                                     sorted(best.items(), key=lambda kv: -kv[1])[:4]))
    return "\n".join(lines)
