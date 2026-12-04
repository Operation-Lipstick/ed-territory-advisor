"""Outcome simulator for BGS takeover strategies and Powerplay weeks.

Frontier's real BGS and Powerplay formulas are not public. These are Monte
Carlo models built from community observations, with every constant kept in a
model file (model.json) that the learning step recalibrates from your own
logged work and the influence and Powerplay changes seen afterwards. Treat
results as a comparison between strategies on the same scenario, not as a
promise of exact days or merits.

What the BGS model uses:
  influence, population, station ownership and services, faction government
  and allegiance, active and pending states, running wars and elections with
  their score, the squadron's measured work rate and activity mix, and learned
  per-activity values.

What the Powerplay model uses:
  the system's Powerplay state, control progress, this week's reinforcement
  and undermining, acquisition progress per power, how far into the week it
  is, earlier weeks' totals, and the squadron's measured merits per hour.

Files (all in the campaign data folder unless a path is given):
  scenarios/<name>.json   scenario snapshots (see docs/SIMULATOR.md)
  model.json              tunable constants, updated by calibrate()
  observations.jsonl      (effort by activity, observed influence change) pairs
  outcomes.jsonl          real campaign results per strategy
  sim_history.jsonl       summary of every simulation run

Standard library only, so it runs inside COVAS:NEXT and EDMC.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import random
import statistics
import time
from typing import Any

import ed_territory_core as core

# ------------------------------------------------------------------ model ---

ACTIVITIES = ("missions", "trade", "data", "organic", "bounties", "black_market", "trade_buy", "crime")
# Work a squadron does for a faction; the rest only ever hurts a faction.
POSITIVE_ACTIVITIES = ("missions", "trade", "data", "organic", "bounties")
KIND_TO_ACTIVITY = {
    "missions": "missions", "mission_effects": "missions", "mission_failed": "missions",
    "trade": "trade", "data": "data", "organic": "organic", "bounties": "bounties",
    "black_market": "black_market", "trade_buy": "trade_buy", "crime": "crime",
}
CONFLICT_STATES = {"War", "CivilWar", "Election"}

DEFAULT_MODEL: dict[str, Any] = {
    "version": 2,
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
    # Learned from observations: how much one unit of each activity really
    # moves influence compared with a mission unit. 1.0 until there is data.
    "activity_factors": {a: 1.0 for a in ACTIVITIES},
    # What the squadron spends its time on when nothing has been measured yet.
    "activity_mix": {"missions": 0.5, "trade": 0.2, "data": 0.2, "bounties": 0.1},
    # Work that only helps the faction owning the station where it is done,
    # and the station service it needs.
    "station_work": {"trade": "market", "data": "cartographics", "organic": "genomics"},
    # When work is impossible for a faction (no station of theirs with that
    # service), the squadron does other work instead, at this efficiency.
    "switch_efficiency": 0.7,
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
    # Community rules of thumb for which kind of conflict two factions get.
    "conflict_type_rules": {"anarchy_no_election": True, "same_allegiance_civil_war": 2.0,
                            "different_allegiance_war": 2.0},
    "day_win_margin_units": 1.0,
    "opponent_conflict_units": 2.0,
    "loser_influence_penalty": 4.0,
    "stake_flips_control_prob": 0.6,
    # States. Multipliers on how much each activity moves the influence of a
    # faction while it is in that state. Starting guesses from community
    # testing; edit model.json to change them.
    "state_effects": {
        "Boom": {"trade": 1.5, "missions": 1.1},
        "Investment": {"missions": 1.1},
        "Bust": {"trade": 0.6},
        "CivilUnrest": {"bounties": 1.5, "trade": 0.8},
        "PirateAttack": {"bounties": 1.3},
        "Famine": {"trade": 0.8},
        "Outbreak": {"missions": 0.8},
        "Terrorism": {"missions": 0.8},
        "InfrastructureFailure": {"trade": 0.7},
        "Lockdown": {"missions": 0.2, "trade": 0.0, "data": 0.0, "organic": 0.0},
    },
    "state_days": [3, 8],            # how long a state lasts (remaining time is unknown, so drawn)
    "state_pending_days": 1,
    "expansion_level": 75.0,
    "expansion_days": 6,
    "expansion_influence_drop": 0.0,  # influence lost when an expansion ends (0 until measured)
    "retreat_level": 2.5,
    "retreat_days": 5,
    # Footprint (how visible the campaign is): weight per unit of each kind.
    "footprint_weights": {"negative": 3.0, "combat": 1.5, "spike": 1.0, "base": 0.1},
    # Measured squadron rates are used once this many hours of work are logged.
    "measured_min_hours": 3.0,
    # Powerplay 2.0. progress_per_merit is how far one net merit (reinforcement
    # minus undermining) moves the control progress bar, where 1.0 is a full
    # band. Starting guesses; calibrate_powerplay() refits them from the
    # progress the galaxy feed and your own jumps have seen.
    "powerplay": {
        "progress_per_merit": {"Exploited": 1 / 120000, "Fortified": 1 / 250000,
                               "Stronghold": 1 / 400000, "Acquisition": 1 / 120000},
        "upgrade_at": 1.0,
        "downgrade_below": 0.0,
        "merits_per_hour": 1500.0,
        "other_week_sd": 0.6,          # spread of other players' weekly totals (lognormal sigma)
        "squad_week_sd": 0.3,
        "samples": {},
        "updated": None,
        # Learn merit rates and other players' weekly pace from the live feed
        # too, not only from your own and teammates' jumps. Faster, but feed
        # reports are unverified: anyone can send them.
        "learn_from_feed": False,
        "learned_from": {},
    },
    # Learning bookkeeping
    "calibration": {"observations": 0, "prior_weight": 20.0, "updated": None, "activity_obs": {}},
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
                for kk, vv in v.items():
                    if isinstance(vv, dict) and isinstance(model[k].get(kk), dict):
                        model[k][kk].update(vv)
                    else:
                        model[k][kk] = vv
            else:
                model[k] = v
    except (OSError, json.JSONDecodeError):
        pass
    model["version"] = DEFAULT_MODEL["version"]
    return model


def save_model(model: dict, data_dir: str | None = None) -> None:
    path = _path(data_dir, "model.json")
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2)
    os.replace(tmp, path)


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
        if o.get("kind") == "pp":  # teammates' Powerplay readings, used by the Powerplay model only
            continue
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


# ------------------------------------------------------------ work units ---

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


def _parse_local(stamp: str | None) -> float | None:
    try:
        return time.mktime(time.strptime((stamp or "")[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        return None


def measured_rates(data_dir: str | None = None, gap_min: float = 45.0) -> dict:
    """What the squadron really does, from the work log (yours and teammates').

    Work entries are grouped into play sessions per commander (a gap over
    gap_min minutes starts a new one). Returns units per commander hour, the
    activity mix, missions per hour and the average + a mission gives the
    faction that offered it, and Powerplay merits per hour from your own
    merit log."""
    model = load_model(data_dir)
    by_cmdr: dict[str, list[tuple[float, dict]]] = {}
    for e in core.campaign_log(data_dir):
        if not e.get("kind"):
            continue
        t = _parse_local(e.get("time"))
        if t is not None:
            by_cmdr.setdefault(e.get("commander") or "you", []).append((t, e))
    hours = 0.0
    units = {a: 0.0 for a in POSITIVE_ACTIVITIES}
    missions = plus = 0
    for rows in by_cmdr.values():
        rows.sort(key=lambda r: r[0])
        start = prev = rows[0][0]
        for t, _ in rows[1:]:
            if t - prev > gap_min * 60:
                hours += (prev - start) / 3600 + 0.25
                start = t
            prev = t
        hours += (prev - start) / 3600 + 0.25
        for _, e in rows:
            act = KIND_TO_ACTIVITY.get(e.get("kind"))
            if act in units:
                units[act] += sum(v for v in work_units(e, model).values() if v > 0)
            if e.get("kind") == "missions":
                missions += 1
                plus += max(0, (e.get("effects") or {}).get(e.get("faction"), 0))
    total = sum(units.values())
    out = {
        "hours": round(hours, 1), "units": round(total, 1),
        "units_per_hour": round(total / hours, 2) if hours else None,
        "activity_mix": {a: round(v / total, 3) for a, v in units.items() if v > 0} if total else {},
        "missions_per_hour": round(missions / hours, 2) if hours else None,
        "avg_plus_per_mission": round(plus / missions, 2) if missions else None,
        "enough": hours >= model["measured_min_hours"] and total > 0,
    }
    out.update(_merit_rate(data_dir, gap_min))
    out["enough_merits"] = out.get("merit_hours", 0) >= model["measured_min_hours"]
    return out


def _merit_rate(data_dir: str | None, gap_min: float) -> dict:
    times = []
    for stamp, n in core.merit_events(data_dir):
        try:
            times.append((float(calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))), int(n)))
        except (ValueError, TypeError):
            continue
    if not times:
        return {"merit_hours": 0.0, "merits_per_hour": None}
    times.sort()
    hours, start, prev = 0.0, times[0][0], times[0][0]
    for t, _ in times[1:]:
        if t - prev > gap_min * 60:
            hours += (prev - start) / 3600 + 0.25
            start = t
        prev = t
    hours += (prev - start) / 3600 + 0.25
    merits = sum(n for _, n in times)
    return {"merit_hours": round(hours, 1), "merits_per_hour": round(merits / hours) if hours else None}


# --------------------------------------------------------------- scenario ---

def _edsm_stamp(s: dict) -> str:
    t = (s.get("updateTime") or {}).get("information") or ""
    return t.replace(" ", "T")[:19]


def station_picture(sysname: str, data_dir: str | None = None) -> tuple[dict[str, dict], str]:
    """Stations per owning faction, with services. EDSM first, then your own
    docking records override anything older. Returns ({faction: {'assets',
    'market', 'cartographics', 'genomics'}}, source text)."""
    stations: dict[str, dict] = {}
    try:
        st = core._get_json("https://www.edsm.net/api-system-v1/stations?" + core.urllib.parse.urlencode(
            {"systemName": sysname}))
        for s in (st or {}).get("stations", []):
            if "carrier" in str(s.get("type") or "").lower():
                continue
            owner = (s.get("controllingFaction") or {}).get("name")
            if not owner or not s.get("name"):
                continue
            other = {str(x).lower() for x in s.get("otherServices") or []}
            stations[s["name"].lower()] = {
                "faction": owner, "market": bool(s.get("haveMarket")),
                "cartographics": "universal cartographics" in other, "genomics": "vista genomics" in other,
                "time": _edsm_stamp(s), "from": "edsm"}
    except Exception:
        pass
    own = 0
    for s in core.docked_stations(sysname, data_dir):
        key = s["station"].lower()
        if key in stations and (stations[key]["time"] or "") > (s.get("time") or "")[:19]:
            continue
        stations[key] = {"faction": s.get("faction"), "market": s.get("market"),
                         "cartographics": s.get("cartographics"), "genomics": s.get("genomics"),
                         "time": (s.get("time") or "")[:19], "from": "docked"}
        own += 1
    per: dict[str, dict] = {}
    for s in stations.values():
        if not s["faction"]:
            continue
        p = per.setdefault(s["faction"], {"assets": 0, "market": 0, "cartographics": 0, "genomics": 0})
        p["assets"] += 1
        for k in ("market", "cartographics", "genomics"):
            p[k] += 1 if s.get(k) else 0
    if not stations:
        return per, "none"
    src = "EDSM" if not own else ("your docking" if own == len(stations) else f"EDSM and your docking ({own} stations)")
    return per, src


def _conflicts_from(data: dict) -> list[dict]:
    out = []
    for c in data.get("conflicts") or []:
        status = str(c.get("status") or "").lower()
        if status not in ("active", "pending") or not c.get("a") or not c.get("b"):
            continue
        ctype = str(c.get("type") or "war").lower().replace("civilwar", "civil_war")
        if ctype not in ("war", "civil_war", "election"):
            ctype = "war"
        out.append({"pair": [c["a"], c["b"]], "type": ctype, "status": status,
                    "won": [int(c.get("a_days") or 0), int(c.get("b_days") or 0)],
                    "stakes": [c.get("a_stake") or "", c.get("b_stake") or ""]})
    return out


def scenario_from_system(name: str | None, camp: dict | None = None, goal: str = "flip",
                         commanders: int = 3, hours_per_day: float = 1.5,
                         units_per_hour: float | None = None, data_dir: str | None = None) -> dict:
    """Build a scenario: journal if you are there, else EDSM, with station
    ownership from EDSM and your own docking. The EDDN live feed is not used,
    because scenarios are saved and planned on and its reports cannot be
    verified. Work per hour and the activity mix default to what the squadron
    has really done once enough work is logged."""
    camp = camp or {}
    data = core.get_system(name, data_dir, live_ok=False)
    if not data or not data.get("factions"):
        raise ValueError(f"No faction data for {name or 'the current system'}.")
    sysname = data["system"]
    population = data.get("population")
    if population is None:
        population = core.edsm_population(sysname)
    per, station_src = station_picture(sysname, data_dir)
    factions = []
    for f in data["factions"]:
        p = per.get(f["name"])
        fallback = 1 if f["name"] == data.get("controlling_faction") else 0
        factions.append({
            "name": f["name"], "influence": f["influence"], "government": f["government"],
            "allegiance": f["allegiance"],
            "states": sorted(set(f.get("active") or ([f["state"]] if f.get("state") not in (None, "None") else []))),
            "pending": sorted(set(f.get("pending") or [])),
            "assets": p["assets"] if p else fallback,
            "services": {k: p[k] for k in ("market", "cartographics", "genomics")} if p else None,
        })
    rates = measured_rates(data_dir)
    measured = rates["enough"]
    if units_per_hour is None:
        units_per_hour = rates["units_per_hour"] if measured else 4.0
    return {
        "format": "ed-territory-scenario/2",
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": data["source"],
        "data_time": data.get("timestamp"),
        "system": sysname,
        "population": population,
        "controlling_faction": data.get("controlling_faction"),
        "factions": factions,
        "conflicts": _conflicts_from(data),
        "stations_source": station_src,
        "campaign": {
            "our_faction": camp.get("our_faction"),
            "target_faction": camp.get("target_faction") or data.get("controlling_faction"),
            "goal": goal,
        },
        "squadron": {"commanders": commanders, "hours_per_day": hours_per_day,
                     "units_per_hour": round(float(units_per_hour), 2),
                     "activity_mix": rates["activity_mix"] if measured else None,
                     "measured": measured, "measured_hours": rates["hours"]},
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


def scenario_notes(scn: dict, model: dict | None = None) -> list[str]:
    """Plain-language facts about the scenario that change the result."""
    model = model or DEFAULT_MODEL
    out = []
    camp = scn.get("campaign", {})
    facs = {f["name"]: f for f in scn.get("factions", [])}
    ours = facs.get(camp.get("our_faction") or "")
    if ours is not None:
        if not ours.get("assets"):
            out.append(f"{ours['name']} owns no station here, so trade, data and organic sales cannot help it; "
                       "the squadron does missions and bounties for it instead.")
        else:
            sv = ours.get("services") or {}
            missing = [w for w, need in (("trade", "market"), ("exploration data", "cartographics"))
                       if sv and not sv.get(need)]
            if missing:
                out.append(f"{ours['name']}'s stations have no {' or '.join(missing)} service.")
        for s in ours.get("states") or []:
            eff = model["state_effects"].get(s)
            if eff:
                out.append(f"{ours['name']} is in {s}: " + ", ".join(
                    f"{a} counts {'x' + format(v, 'g') if v else 'for nothing'}" for a, v in eff.items()) + ".")
    for c in scn.get("conflicts") or []:
        a, b = c["pair"]
        out.append(f"{c['type'].replace('_', ' ').capitalize()} {c['status']} between {a} and {b}, "
                   f"{c['won'][0]} to {c['won'][1]} days.")
    sq = scn.get("squadron", {})
    if sq.get("measured"):
        out.append(f"Work rate and activity mix measured from {sq.get('measured_hours')} hours of logged play.")
    return out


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
        facs = scn["factions"]
        self.inf = {f["name"]: float(f["influence"]) for f in facs}
        self.assets = {f["name"]: int(f.get("assets", 0)) for f in facs}
        # None means services are unknown: assume a faction with a station has them.
        self.services = {f["name"]: (dict(f["services"]) if isinstance(f.get("services"), dict) else None)
                         for f in facs}
        self.gov = {f["name"]: str(f.get("government") or "") for f in facs}
        self.alleg = {f["name"]: str(f.get("allegiance") or "") for f in facs}
        self.controller = scn.get("controlling_faction") or max(self.inf, key=self.inf.get)
        self.scale = pop_scale(scn.get("population"), model)
        self.conflicts: list[dict] = []
        self.pending: list[dict] = []
        self.cooldown: dict[frozenset, int] = {}
        self.low_days: dict[str, int] = {}
        self.forced_types: dict = scn.get("overrides", {}).get("conflict_types", {})
        lo, hi = model["state_days"]
        self.active: dict[str, dict[str, int]] = {}
        self.pend_states: dict[str, dict[str, int]] = {}
        for f in facs:
            self.active[f["name"]] = {s: rng.randint(lo, hi) for s in f.get("states") or []
                                      if s not in CONFLICT_STATES and s != "None"}
            self.pend_states[f["name"]] = {s: model["state_pending_days"] for s in f.get("pending") or []
                                           if s not in CONFLICT_STATES and s != "None"}
        for c in scn.get("conflicts") or []:
            a, b = c["pair"]
            if a not in self.inf or b not in self.inf or self.busy(a) or self.busy(b):
                continue
            if c.get("status") == "pending":
                self.pending.append({"pair": (a, b), "type": c["type"], "wait": model["conflict_pending_days"]})
            else:
                won = [int(x) for x in c.get("won") or [0, 0]]
                self.conflicts.append({"pair": (a, b), "type": c["type"], "won": won, "day": sum(won)})

    def busy(self, f: str) -> bool:
        return any(f in c["pair"] for c in self.conflicts + self.pending)

    def normalise(self) -> None:
        for k in self.inf:
            self.inf[k] = max(self.inf[k], 0.0)
        tot = sum(self.inf.values()) or 1.0
        for k in self.inf:
            self.inf[k] = self.inf[k] * 100.0 / tot

    def can(self, f: str, need: str) -> bool:
        sv = self.services.get(f)
        if sv is None:
            return self.assets.get(f, 0) > 0
        return sv.get(need, 0) > 0

    def effort_factor(self, f: str, mix: dict[str, float]) -> float:
        """How much a unit of squadron effort really moves this faction today,
        given what work is possible for it, its states and learned values."""
        m = self.m
        tot = sum(mix.values()) or 1.0
        avail_w = avail_v = blocked = 0.0
        for a, share in mix.items():
            need = m["station_work"].get(a)
            if need and not self.can(f, need):
                blocked += share
                continue
            v = m["activity_factors"].get(a, 1.0)
            for s in self.active.get(f, {}):
                v *= m["state_effects"].get(s, {}).get(a, 1.0)
            avail_w += share
            avail_v += share * v
        if avail_w <= 0:
            return 0.0
        mean = avail_v / avail_w
        return (avail_v + blocked * m["switch_efficiency"] * mean) / tot

    def move_asset(self, lose: str, win: str) -> None:
        self.assets[lose] -= 1
        self.assets[win] = self.assets.get(win, 0) + 1
        if self.assets[lose] <= 0 and self.services.get(lose) is not None:
            self.services[lose] = {"market": 0, "cartographics": 0, "genomics": 0}
        sv = self.services.get(win)
        if sv is not None:
            sv["market"] = max(sv.get("market", 0), 1)

    def tick_states(self, notes: list[str]) -> None:
        lo, hi = self.m["state_days"]
        for f in list(self.inf):
            act, pend = self.active.setdefault(f, {}), self.pend_states.setdefault(f, {})
            for s in list(act):
                act[s] -= 1
                if act[s] <= 0:
                    del act[s]
                    notes.append(f"{s} ended for {f}.")
                    if s == "Expansion" and self.m["expansion_influence_drop"]:
                        self.inf[f] -= self.m["expansion_influence_drop"]
                        self.normalise()
            for s in list(pend):
                pend[s] -= 1
                if pend[s] <= 0:
                    del pend[s]
                    act[s] = self.m["expansion_days"] if s == "Expansion" else self.rng.randint(lo, hi)
                    notes.append(f"{f} entered {s}.")
            if self.inf[f] >= self.m["expansion_level"] and "Expansion" not in act and "Expansion" not in pend:
                pend["Expansion"] = self.m["state_pending_days"]
                notes.append(f"{f} is above {self.m['expansion_level']:g}% and expansion is pending.")


def _pick_type(world: _World, a: str, b: str) -> str:
    key = "|".join(sorted([a, b]))
    if key in world.forced_types:
        return world.forced_types[key]
    w = dict(world.m["conflict_type_weights"])
    rules = world.m.get("conflict_type_rules") or {}
    govs = (world.gov.get(a, "").lower(), world.gov.get(b, "").lower())
    if rules.get("anarchy_no_election") and any("anarchy" in g for g in govs):
        w["election"] = 0.0
    al = (world.alleg.get(a, ""), world.alleg.get(b, ""))
    if all(x and x != "?" for x in al):
        if al[0] == al[1]:
            w["civil_war"] = w.get("civil_war", 0) * rules.get("same_allegiance_civil_war", 1.0)
        else:
            w["war"] = w.get("war", 0) * rules.get("different_allegiance_war", 1.0)
    r = world.rng.random() * (sum(w.values()) or 1.0)
    for t, v in w.items():
        r -= v
        if r <= 0:
            return t
    return "war"


def _mix_for(scn: dict, model: dict) -> dict[str, float]:
    mix = (scn.get("squadron") or {}).get("activity_mix") or model["activity_mix"]
    return {a: float(v) for a, v in mix.items() if a in POSITIVE_ACTIVITIES and v and v > 0} or {"missions": 1.0}


def _run_once(scn: dict, strategy: dict, model: dict, days: int, budget: float,
              rng: random.Random, trace: list | None = None) -> dict:
    """One simulated campaign. With a trace list, each day's influence,
    controller, conflicts and state changes are appended to it (used by the
    dashboard replay)."""
    w = _World(scn, model, rng)
    camp = scn.get("campaign", {})
    target = camp.get("target_faction") or w.controller
    goal = camp.get("goal", "flip")
    ours = camp.get("our_faction")
    mix = _mix_for(scn, model)
    if ours not in w.inf:
        # No foothold: back the strongest non-target faction that holds assets.
        cands = sorted((f for f in w.inf if f != target),
                       key=lambda f: (0 if w.assets.get(f, 0) > 0 else 1, -w.inf[f]))
        ours = cands[0] if cands else None
    fp = model["footprint_weights"]
    footprint = 0.0
    neg_total = combat_total = 0.0
    success_day = None
    conflicts = len(w.conflicts)
    conflict_wins = 0
    sd = model["background_noise"] * w.scale
    factor_sum = 0.0

    for day in range(days):
        notes: list[str] = []
        ph = _phase(strategy, day)
        rivals = sorted((f for f in w.inf if f not in (target, ours)), key=lambda f: -w.inf[f])
        role_map = {"ours": ours, "rival1": rivals[0] if rivals else None,
                    "rival2": rivals[1] if len(rivals) > 1 else None,
                    "rival3": rivals[2] if len(rivals) > 2 else None}
        frozen = {f for c in w.conflicts for f in c["pair"]}
        our_conf = next((c for c in w.conflicts if ours in c["pair"]), None)
        effort = {f: 0.0 for f in w.inf}
        conflict_units = 0.0
        day_budget = budget * ph.get("budget_factor", 1.0)
        footprint += fp["base"] * day_budget
        footprint += fp["spike"] * max(0.0, day_budget - 1.5 * budget)
        day_factor = w.effort_factor(ours, mix) if ours in w.inf else 0.0
        factor_sum += day_factor

        if our_conf:
            # Whole squadron commits to the conflict.
            mode = ph.get("conflict_mode", "match")
            ctype = our_conf["type"]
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
                    effort[fac] += day_budget * share * w.effort_factor(fac, mix)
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

        # Resolve running conflicts
        for c in list(w.conflicts):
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
                        w.move_asset(lose, win)
                        if lose == w.controller and (w.assets[lose] == 0 or rng.random() < model["stake_flips_control_prob"]):
                            w.controller = win
                    w.inf[lose] -= model["loser_influence_penalty"]
                    w.inf[win] += model["loser_influence_penalty"]
                    w.normalise()
                w.cooldown[frozenset(c["pair"])] = model["conflict_cooldown_days"]
                w.conflicts.remove(c)

        # Pending conflicts become active
        for p in list(w.pending):
            p["wait"] -= 1
            if p["wait"] <= 0 and not any(set(p["pair"]) & set(c["pair"]) for c in w.conflicts):
                w.conflicts.append({"pair": p["pair"], "type": p["type"], "won": [0, 0], "day": 0})
                w.pending.remove(p)
                conflicts += 1

        # New conflict trigger (one a day at most)
        for k in list(w.cooldown):
            w.cooldown[k] -= 1
            if w.cooldown[k] <= 0:
                del w.cooldown[k]
        names = sorted(w.inf, key=lambda f: -w.inf[f])
        best = None
        for i, x in enumerate(names):
            for y in names[i + 1:]:
                if w.busy(x) or w.busy(y):
                    continue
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
            w.pending.append({"pair": (x, y), "type": _pick_type(w, x, y), "wait": model["conflict_pending_days"]})

        w.tick_states(notes)

        # Retreat
        for f in list(w.inf):
            if w.inf[f] < model["retreat_level"] and f != w.controller:
                w.low_days[f] = w.low_days.get(f, 0) + 1
                if w.low_days[f] >= model["retreat_days"] and w.assets.get(f, 0) == 0 and not w.busy(f):
                    del w.inf[f]
                    w.normalise()
            else:
                w.low_days.pop(f, None)

        done = (w.controller == ours) if goal == "flip" else (w.controller != target)
        if trace is not None:
            main = our_conf if our_conf in w.conflicts else next(
                (c for c in w.conflicts if target in c["pair"] or ours in c["pair"]), w.conflicts[0] if w.conflicts else None)
            pend = w.pending[0] if w.pending else None
            trace.append({
                "day": day + 1, "inf": {k: round(v, 2) for k, v in w.inf.items()},
                "controller": w.controller,
                "conflict": {"pair": list(main["pair"]), "type": main["type"], "won": list(main["won"])} if main else None,
                "conflicts": [{"pair": list(c["pair"]), "type": c["type"], "won": list(c["won"])} for c in w.conflicts],
                "pending": {"pair": list(pend["pair"]), "type": pend["type"]} if pend else None,
                "states": {f: sorted(s) for f, s in w.active.items() if s and f in w.inf},
                "notes": notes,
                "effort": {k: round(v, 2) for k, v in effort.items() if v},
                "conflict_units": round(conflict_units, 2),
                "work_factor": round(day_factor, 2),
            })
        if done and success_day is None:
            success_day = day + 1
            break

    ran = (success_day or days)
    return {
        "success": success_day is not None,
        "days": success_day,
        "footprint": footprint / max(1, ran),
        "negative": neg_total,
        "combat": combat_total,
        "conflicts": conflicts,
        "conflict_wins": conflict_wins,
        "final_target_influence": w.inf.get(target, 0.0),
        "proxy": ours,
        "work_factor": factor_sum / max(1, ran),
    }


def _budget(scn: dict, budget: float | None) -> float:
    if budget is not None:
        return budget
    sq = scn.get("squadron", {})
    return float(sq.get("commanders", 3)) * float(sq.get("hours_per_day", 1.5)) * float(sq.get("units_per_hour") or 4.0)


def simulate(scn: dict, strategies: dict[str, dict] | None = None, days: int = 30,
             runs: int = 400, budget: float | None = None, seed: int | None = None,
             data_dir: str | None = None, footprint_penalty: float = 0.15,
             record: bool = True) -> dict:
    model = load_model(data_dir)
    strategies = strategies or BUILTIN_STRATEGIES
    budget = _budget(scn, budget)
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
            "work_factor": round(statistics.mean(r["work_factor"] for r in res), 2),
        })
    rows.sort(key=lambda r: -r["score"])
    sq = scn.get("squadron", {})
    result = {
        "system": scn.get("system"), "days": days, "runs": runs, "budget_units_per_day": round(budget, 1),
        "model_observations": model["calibration"]["observations"], "results": rows,
        "notes": scenario_notes(scn, model),
        "measured": bool(sq.get("measured")), "activity_mix": _mix_for(scn, model),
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
    budget = _budget(scn, budget)
    seed = random.randrange(1 << 30) if seed is None else seed
    out = {}
    for name, strat in strategies.items():
        trace: list = []
        res = _run_once(scn, strat, model, days, budget, random.Random(seed), trace)
        out[name] = {"result": res, "days": trace}
    return {"seed": seed, "budget": budget, "runs": out}


def format_result(res: dict, top: int | None = None) -> str:
    rows = res["results"][:top] if top else res["results"]
    lines = [f"{res['system']}: {res['runs']} runs x {res['days']} days, budget {res['budget_units_per_day']:g} units/day"
             f"{' (measured from logged play)' if res.get('measured') else ''}, "
             f"model trained on {res['model_observations']} observations."]
    for i, r in enumerate(rows, 1):
        days = f"{r['median_days']:g} days" if r["median_days"] else "not within horizon"
        real = f", real {r['real_successes']}/{r['real_trials']}" if r["real_trials"] else ""
        lines.append(f"  {i}. {r['strategy']}: {round(r['success_chance'] * 100)}% success, median {days}, "
                     f"footprint {r['footprint_per_day']}/day{real}")
    if rows and rows[0].get("proxy"):
        lines.append(f"Backing: {rows[0]['proxy']}.")
    lines += res.get("notes") or []
    return "\n".join(lines)


# --------------------------------------------------------------- learning ---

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
    """Pair logged work between two snapshots with the influence change seen.
    Work is kept split by activity (u_missions, u_trade, ...) so calibration
    can learn what each kind of work is really worth."""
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
        units: dict[str, dict[str, float]] = {}
        for e in entries:
            if (e.get("system") or "").lower() != system.lower():
                continue
            act = KIND_TO_ACTIVITY.get(e.get("kind"))
            if not act:
                continue
            for f, u in work_units(e, model).items():
                d = units.setdefault(f, {})
                d[act] = d.get(act, 0.0) + u
        pop = now.get("population")
        for f, cur in now["factions"].items():
            was = prev["factions"].get(f)
            if not was:
                continue
            in_conflict = any(s in core.CONFLICT_STATES for s in cur["states"] + was["states"])
            by = units.get(f, {})
            row = {
                "time": time.strftime("%Y-%m-%d %H:%M"), "system": system, "faction": f,
                "population": pop, "units": round(sum(by.values()), 3),
                "delta": round(cur["inf"] - was["inf"], 3), "conflict": in_conflict,
            }
            for act, u in by.items():
                if u:
                    row["u_" + act] = round(u, 3)
            _append(data_dir, "observations.jsonl", row)
            core._queue("observations", row, data_dir)
            n += 1
    return n


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting for a small square system."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] for i in range(n)]


def calibrate(data_dir: str | None = None) -> str:
    """Refit influence_per_unit, background_noise and per-activity values.

    Every estimate is shrunk toward the built-in starting value with
    prior_weight pseudo-observations, so a handful of noisy days cannot swing
    the model wildly. Also refits the Powerplay model."""
    model = load_model(data_dir)
    sync = core._sync()
    if sync and sync.linked(data_dir):
        sync.pull(data_dir, force=True)
    obs = [o for o in _rows(data_dir, "observations") if not o.get("conflict")]
    pp_msg = calibrate_powerplay(data_dir)
    model = load_model(data_dir)  # calibrate_powerplay saved its part
    if not obs:
        return "No influence observations yet. Run 'changes' daily while logging work to collect them. " + pp_msg
    worked = [o for o in obs if o["units"]]
    # Noise only from systems where nobody logged work that day; otherwise a
    # faction moves just because the squadron pushed its rivals.
    busy = {(o["system"], o["time"]) for o in worked if o.get("time")}
    idle = [o for o in obs if not o["units"] and (o["system"], o.get("time")) not in busy]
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

    # Per activity: ridge regression of the influence change on work split by
    # activity, each coefficient pulled toward the overall k. A factor moves
    # off 1.0 only for activities with enough logged work behind them.
    split = [o for o in worked if any(o.get("u_" + a) for a in ACTIVITIES)]
    acts = [a for a in ACTIVITIES if sum(1 for o in split if o.get("u_" + a)) >= 5]
    factors = dict(DEFAULT_MODEL["activity_factors"])
    counts = {a: sum(1 for o in split if o.get("u_" + a)) for a in ACTIVITIES}
    if acts:
        n = len(acts)
        xtx = [[0.0] * n for _ in range(n)]
        xty = [0.0] * n
        for o in split:
            s = pop_scale(o.get("population"), model)
            x = [float(o.get("u_" + a) or 0.0) * s for a in acts]
            for i in range(n):
                xty[i] += x[i] * o["delta"]
                for j in range(n):
                    xtx[i][j] += x[i] * x[j]
        for i in range(n):
            xtx[i][i] += w0
            xty[i] += w0 * k
        coef = _solve(xtx, xty)
        if coef:
            for a, c in zip(acts, coef):
                factors[a] = round(max(0.2, min(3.0, c / k)), 3)
    old_k = model["influence_per_unit"]
    model["influence_per_unit"] = round(k, 4)
    model["background_noise"] = noise
    model["activity_factors"] = factors
    model["calibration"]["observations"] = len(obs)
    model["calibration"]["activity_obs"] = counts
    model["calibration"]["updated"] = time.strftime("%Y-%m-%d %H:%M")
    save_model(model, data_dir)
    moved = [f"{a} x{v:g}" for a, v in factors.items() if v != 1.0]
    return (f"Calibrated on {len(obs)} observations ({len(worked)} with logged work). "
            f"Influence per unit {old_k} -> {model['influence_per_unit']}, background noise {noise}."
            + (f" Activity values: {', '.join(moved)}." if moved else
               " Not enough split work yet to tell activities apart (5 observations each).")
            + " " + pp_msg)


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
    moved = [f"{a} x{v:g}" for a, v in model["activity_factors"].items() if v != 1.0]
    lines.append("Activity values compared with missions: " + (", ".join(moved) if moved else "not learned yet (all 1.0)."))
    lines.append(f"Observations collected: {len(obs)}. Simulations run: {len(sims)}.")
    r = measured_rates(data_dir)
    if r["hours"]:
        mix = ", ".join(f"{a} {round(v * 100)}%" for a, v in sorted(r["activity_mix"].items(), key=lambda kv: -kv[1]))
        lines.append(f"Squadron work measured over {r['hours']} hours: {r['units_per_hour'] or 0} units per commander hour"
                     f"{', ' + mix if mix else ''}"
                     f"{', ' + str(r['missions_per_hour']) + ' missions an hour' if r['missions_per_hour'] else ''}"
                     f"{', average +' + str(r['avg_plus_per_mission']) + ' per mission' if r['avg_plus_per_mission'] else ''}."
                     f"{'' if r['enough'] else ' Used by the simulator after ' + format(model['measured_min_hours'], 'g') + ' hours.'}")
    if r.get("merits_per_hour"):
        lines.append(f"Powerplay: {r['merits_per_hour']} merits an hour over {r['merit_hours']} hours of your own play.")
    pp = model["powerplay"]
    if pp.get("updated"):
        rates = ", ".join(f"{s} {round(1 / v):,} merits a band" for s, v in pp["progress_per_merit"].items() if v)
        lines.append(f"Powerplay model ({sum((pp.get('samples') or {}).values())} samples, {pp['updated']}): {rates}.")
    lines.append("Powerplay learns from " + ("your jumps, teammates' jumps and the live feed (unverified)."
                                            if pp.get("learn_from_feed") else "your own and teammates' jumps only."))
    if rec:
        lines.append("Real campaign record:")
        for s, rr in sorted(rec.items(), key=lambda kv: -kv[1]["trials"]):
            avg = f", avg {round(sum(rr['days']) / len(rr['days']), 1)} days" if rr["days"] else ""
            lines.append(f"  {s}: {rr['successes']}/{rr['trials']}{avg}")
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


# -------------------------------------------------------------- Powerplay ---
#
# Powerplay 2.0 in the journal: a controlled system has a state (Exploited,
# Fortified, Stronghold), a control progress bar where reaching 1.0 at the end
# of the week moves it up a state and dropping below 0 moves it down, and this
# week's reinforcement and undermining merit totals. An unclaimed system in
# range shows acquisition progress per power; the leader at or above 1.0 when
# the week ends takes it. These thresholds are community understanding.

PP_LADDER = ("Exploited", "Fortified", "Stronghold")
PP_GOALS = ("hold", "fortify", "stronghold", "acquire", "undermine")
WEEK_S = 7 * 86400


def _epoch(ts: str | None) -> float | None:
    try:
        return float(calendar.timegm(time.strptime((ts or "")[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def cycle_start(t: float | None = None) -> float:
    """Epoch of the Powerplay week (Thursday 07:00 UTC) containing t."""
    t = time.time() if t is None else t
    g = time.gmtime(t)
    stamp = calendar.timegm((g.tm_year, g.tm_mon, g.tm_mday, 7, 0, 0)) - ((g.tm_wday - 3) % 7) * 86400
    if stamp > t:
        stamp -= WEEK_S
    return float(stamp)


def _pp_norm(pp: dict) -> dict:
    """Make journal, own-record and live-feed Powerplay dicts look the same."""
    conflict = []
    for c in pp.get("conflict_progress") or []:
        if isinstance(c, dict) and c.get("Power"):
            try:
                conflict.append({"power": str(c["Power"]), "progress": float(c.get("ConflictProgress") or 0)})
            except (TypeError, ValueError):
                continue
    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    return {"state": pp.get("state"), "controlling_power": pp.get("controlling_power"),
            "control_progress": num(pp.get("control_progress")), "reinforcement": num(pp.get("reinforcement")) or 0.0,
            "undermining": num(pp.get("undermining")) or 0.0, "conflict": conflict,
            "powers": [str(p) for p in pp.get("powers") or []]}


def feed_learning(data_dir: str | None = None) -> bool:
    """Whether the Powerplay model also learns from the live feed."""
    return bool(load_model(data_dir)["powerplay"].get("learn_from_feed"))


def set_feed_learning(on: bool, data_dir: str | None = None) -> str:
    """Turn learning from the live feed on or off, then relearn from scratch
    so nothing learned from the feed is kept when it is switched off."""
    model = load_model(data_dir)
    model["powerplay"]["learn_from_feed"] = bool(on)
    save_model(model, data_dir)
    msg = calibrate_powerplay(data_dir)
    head = ("Powerplay now learns from your jumps, your teammates' jumps and the live feed. "
            "The feed is unverified: anyone can send reports, so a determined faker could skew the rates."
            if on else "Powerplay now learns only from your own and your teammates' jumps.")
    return head + " " + msg


def _team_pp(system: str | None, data_dir: str | None) -> list[dict]:
    """Teammates' Powerplay readings from the squadron sync, newest last."""
    s = core._sync()
    if not s:
        return []
    rows = [r for r in s.team_rows("observations", data_dir) if r.get("kind") == "pp"]
    if system:
        rows = [r for r in rows if str(r.get("system", "")).lower() == system.lower()]
    return sorted(rows, key=lambda r: r.get("pp_time") or "")


def _team_norm(r: dict) -> dict:
    return _pp_norm({"state": r.get("state"), "controlling_power": r.get("power"),
                     "control_progress": r.get("progress"), "reinforcement": r.get("reinf"),
                     "undermining": r.get("under")})


def _pp_readings(system: str, data_dir: str | None, feed: bool | None = None) -> list[tuple[float, dict, str]]:
    """(epoch, normalised pp, source) for a system, oldest first: your own
    jumps, teammates' jumps, and the live feed's history when feed learning
    is on (or feed=True)."""
    if feed is None:
        feed = feed_learning(data_dir)
    out, seen = [], set()

    def add(t, pp, src):
        key = (int(t), pp.get("control_progress"), pp.get("reinforcement"))
        if key not in seen:
            seen.add(key)
            out.append((t, pp, src))

    for r in (core.powerplay_seen(system, data_dir).get("rows") or []):
        t = _epoch(r.get("time"))
        if t:
            add(t, _pp_norm(r), "own")
    for r in _team_pp(system, data_dir):
        t = _epoch(r.get("pp_time"))
        if t:
            add(t, _team_norm(r), "team")
    live = core._live() if feed else None
    if live:
        for h in live.history(system, data_dir, limit=200):
            t = _epoch(h.get("updated"))
            if t and h.get("pp"):
                add(t, _pp_norm(h["pp"]), "live")
    out.sort(key=lambda r: r[0])
    return out


def _weekly_totals(readings: list[tuple[float, dict, str]], now: float) -> list[tuple[float, float]]:
    """(reinforcement, undermining) for each finished week, from the last
    reading seen in that week."""
    by_week: dict[float, tuple[float, float]] = {}
    current = cycle_start(now)
    for t, pp, _ in readings:
        c = cycle_start(t)
        if c < current:
            by_week[c] = (pp["reinforcement"], pp["undermining"])
    return [by_week[k] for k in sorted(by_week)]


def pp_scenario(system: str | None = None, camp: dict | None = None, goal: str | None = None,
                commanders: int = 3, hours_per_day: float = 1.5, merits_per_hour: float | None = None,
                data_dir: str | None = None) -> dict:
    """Powerplay picture of one system. Your current journal if you are there,
    else your own most recent jump into it, else the live feed (two-uploader
    confirmed, unverified). EDSM does not carry Powerplay 2.0 progress."""
    camp = camp or {}
    pp, source, when, verified, name = None, None, None, True, system
    loc = core.last_location()
    if loc and (not system or str(loc.get("StarSystem", "")).lower() == system.lower()):
        d = core.system_from_journal(loc)
        if d["powerplay"].get("state") or d["powerplay"].get("controlling_power"):
            pp, source, when, name = d["powerplay"], "your journal", loc.get("timestamp"), d["system"]
    if pp is None and system:
        rows = core.powerplay_seen(system, data_dir).get("rows") or []
        team = _team_pp(system, data_dir)
        mine_t = _epoch(rows[-1].get("time")) if rows else None
        team_t = _epoch(team[-1].get("pp_time")) if team else None
        if rows and (team_t is None or (mine_t or 0) >= team_t):
            pp, source, when = rows[-1], "your last jump there", rows[-1].get("time")
        elif team:
            r = team[-1]
            pp = {"state": r.get("state"), "controlling_power": r.get("power"), "control_progress": r.get("progress"),
                  "reinforcement": r.get("reinf"), "undermining": r.get("under")}
            source, when = f"{r.get('commander') or 'a teammate'}'s jump there", r.get("pp_time")
    if pp is None and system:
        live = core._live()
        rec = live.lookup(system, data_dir) if live else None
        if rec and (rec.get("powerplay") or {}).get("state"):
            pp, source, when, verified = rec["powerplay"], "live feed, unverified player reports", rec.get("timestamp"), False
            name = rec.get("system") or system
    if pp is None:
        raise ValueError(f"No Powerplay reading for {system or 'this system'} yet. Jump in once, or let the live feed hear it.")
    n = _pp_norm(pp)
    model = load_model(data_dir)
    if merits_per_hour is None:
        r = _merit_rate(data_dir, 45.0)
        merits_per_hour = r["merits_per_hour"] if r["merit_hours"] >= model["measured_min_hours"] and r["merits_per_hour"] \
            else model["powerplay"]["merits_per_hour"]
    ours, theirs = camp.get("our_power"), camp.get("target_power")
    if not goal:
        if n["controlling_power"] and n["controlling_power"] == ours:
            goal = "hold" if n["state"] == "Stronghold" else "fortify"
        elif n["controlling_power"]:
            goal = "undermine"
        else:
            goal = "acquire"
    t = _epoch(when) or time.time()
    now = time.time()
    readings = _pp_readings(name, data_dir)
    history = [list(x) for x in _weekly_totals(readings, now)][-8:]
    stale = cycle_start(t) < cycle_start(now)
    if stale:
        # The reading is from an earlier week: its totals have reset since,
        # and its progress is where that week's numbers had left it.
        r_now = u_now = 0.0
        conflict = [dict(c, progress=0.0) for c in n["conflict"]]
    else:
        r_now, u_now, conflict = n["reinforcement"], n["undermining"], n["conflict"]
    return {
        "format": "ed-territory-pp-scenario/1",
        "system": name, "source": source, "verified": verified, "data_time": when, "stale_week": stale,
        "state": n["state"], "controlling_power": n["controlling_power"],
        "control_progress": n["control_progress"], "reinforcement": r_now,
        "undermining": u_now, "conflict": conflict,
        "week_elapsed": round(min(1.0, max(0.0, (now - cycle_start(now)) / WEEK_S)), 3),
        # How far into its week the reading was taken, for the pace of other players.
        "data_elapsed": 0.0 if stale else round(min(1.0, max(0.0, (t - cycle_start(t)) / WEEK_S)), 3),
        "weekly_history": history,
        "campaign": {"our_power": ours, "target_power": theirs or n["controlling_power"], "goal": goal},
        "squadron": {"commanders": commanders, "hours_per_day": hours_per_day,
                     "merits_per_hour": round(float(merits_per_hour))},
    }


def _lognorm(rng: random.Random, mean: float, sigma: float) -> float:
    if mean <= 0:
        return 0.0
    return mean * math.exp(rng.gauss(-sigma * sigma / 2, sigma))


def _pp_rate(model: dict, state: str | None) -> float:
    r = model["powerplay"]["progress_per_merit"]
    return float(r.get(state or "", r.get("Exploited")) or 1e-5)


def simulate_powerplay(scn: dict, weeks: int = 4, runs: int = 400, seed: int | None = None,
                       data_dir: str | None = None, trace_runs: int = 1) -> dict:
    """Weekly Monte Carlo of one system's Powerplay state."""
    model = load_model(data_dir)
    ppm = model["powerplay"]
    rng = random.Random(seed)
    camp = scn["campaign"]
    ours, goal = camp.get("our_power"), camp.get("goal") or "hold"
    sq = scn["squadron"]
    squad_week = float(sq["commanders"]) * float(sq["hours_per_day"]) * 7 * float(sq["merits_per_hour"])
    data_elapsed = float(scn.get("data_elapsed", scn.get("week_elapsed")) or 0.0)
    # Early in a week a few hours of play would scale up to absurd weekly
    # totals, so the pace never assumes less than 30% of the week has passed.
    elapsed = max(0.3, data_elapsed)
    left = max(0.0, 1.0 - float(scn.get("week_elapsed") or 0.0))
    hist = scn.get("weekly_history") or []
    # Other players' pace: this week's totals so far, scaled to a full week,
    # blended with earlier weeks when there are any.
    r_rate = scn["reinforcement"] / elapsed
    u_rate = scn["undermining"] / elapsed
    if hist:
        hr, hu = sum(h[0] for h in hist) / len(hist), sum(h[1] for h in hist) / len(hist)
        r_rate, u_rate = ((r_rate + hr) / 2, (u_rate + hu) / 2) if data_elapsed > 0 else (hr, hu)
    acquisition = not scn.get("controlling_power")
    up, down, sdo, sds = ppm["upgrade_at"], ppm["downgrade_below"], ppm["other_week_sd"], ppm["squad_week_sd"]
    start_ctrl = scn.get("controlling_power")
    start_idx = PP_LADDER.index(scn["state"]) if scn.get("state") in PP_LADDER else (0 if start_ctrl else -1)
    our_role = "reinforce" if start_ctrl and start_ctrl == ours else ("undermine" if start_ctrl else "acquire")

    def met(idx: int, ctrl: str | None) -> bool:
        if goal == "hold":
            return ctrl == start_ctrl and idx >= start_idx
        if goal == "fortify":
            return ctrl == ours and idx >= 1
        if goal == "stronghold":
            return ctrl == ours and idx >= 2
        if goal == "acquire":
            return ctrl == ours
        return ctrl != start_ctrl or idx < start_idx  # undermine

    successes, when, traces = 0, [], []
    for run in range(runs):
        idx, ctrl = start_idx, start_ctrl
        prog = float(scn.get("control_progress") or 0.0)
        acq = {c["power"]: c["progress"] for c in scn.get("conflict") or []}
        acq_rates = {p: v / elapsed for p, v in acq.items()}
        trace = []
        ok_week = None
        held = True
        for wk in range(weeks):
            frac = left if wk == 0 else 1.0
            squad = _lognorm(rng, squad_week * frac, sds)
            if ctrl and idx >= 0:
                r = _lognorm(rng, r_rate * frac, sdo)
                u = _lognorm(rng, u_rate * frac, sdo)
                if ctrl == ours:
                    r += squad
                elif our_role == "undermine":
                    u += squad
                rate = _pp_rate(model, PP_LADDER[idx])
                prog += rate * (r - u)
                event = None
                if prog >= up and idx < len(PP_LADDER) - 1:
                    new = _pp_rate(model, PP_LADDER[idx + 1])
                    prog, idx = (prog - up) * new / rate, idx + 1
                    event = f"moved up to {PP_LADDER[idx]}"
                elif prog >= up:
                    prog = up
                elif prog < down:
                    if idx == 0:
                        event, ctrl, idx, prog = f"{ctrl} lost the system", None, -1, 0.0
                        acq, acq_rates = {}, {}
                    else:
                        new = _pp_rate(model, PP_LADDER[idx - 1])
                        prog, idx = max(0.0, up + prog * new / rate), idx - 1
                        event = f"dropped to {PP_LADDER[idx]}"
                trace.append({"week": wk + 1, "state": PP_LADDER[idx] if idx >= 0 else "Unoccupied",
                              "controller": ctrl, "progress": round(prog, 3), "reinforcement": round(r),
                              "undermining": round(u), "squad": round(squad), "event": event})
            else:
                rate = _pp_rate(model, "Acquisition")
                gains = {p: _lognorm(rng, v * frac, sdo) for p, v in acq_rates.items() if p != ours}
                for p, g in gains.items():
                    acq[p] = acq.get(p, 0.0) + g
                if ours:
                    acq[ours] = acq.get(ours, 0.0) + rate * squad
                lead = max(acq, key=acq.get) if acq else None
                event = None
                if lead and acq[lead] >= up:
                    ctrl, idx, prog = lead, 0, 0.0
                    event = f"{lead} acquired the system"
                trace.append({"week": wk + 1, "state": "Exploited" if ctrl else "Acquisition", "controller": ctrl,
                              "acquisition": {p: round(v, 3) for p, v in acq.items()}, "squad": round(squad),
                              "event": event})
                if ctrl:
                    acq, acq_rates = {}, {}
            if goal == "hold":
                held = held and met(idx, ctrl)
            elif met(idx, ctrl) and ok_week is None:
                ok_week = wk + 1
        if goal == "hold":
            ok_week = weeks if held else None
        if ok_week:
            successes += 1
            when.append(ok_week)
        if run < trace_runs:
            traces.append(trace)
    needed = _merits_needed(scn, model, goal, r_rate, u_rate, left)
    notes = []
    if not scn.get("verified", True):
        notes.append("Starting numbers come from the live feed: other players' reports that cannot be verified.")
    if scn.get("stale_week"):
        notes.append("The latest reading is from an earlier week, so this week's totals are unknown"
                     + ("; earlier weeks set the pace." if hist else "; other players are assumed idle."))
    elif data_elapsed < 0.3 and not hist:
        notes.append("Early in the week with no earlier weeks seen, so other players' pace is a rough guess.")
    if not ppm.get("updated"):
        notes.append("Powerplay rates are starting guesses until calibration has seen this week's progress move.")
    return {
        "system": scn["system"], "goal": goal, "weeks": weeks, "runs": runs, "role": our_role,
        "success_chance": round(successes / runs, 3), "median_weeks": statistics.median(when) if when else None,
        "squad_merits_per_week": round(squad_week), "merits_needed_this_week": needed,
        "others_per_week": {"reinforcement": round(r_rate), "undermining": round(u_rate)},
        "start": {"state": scn.get("state"), "controller": start_ctrl, "progress": scn.get("control_progress"),
                  "week_elapsed": scn.get("week_elapsed")},
        "source": scn.get("source"), "trace": traces[0] if traces else [], "notes": notes,
    }


def _merits_needed(scn: dict, model: dict, goal: str, r_rate: float, u_rate: float, left: float) -> int | None:
    """Squadron merits still needed this week, if other players keep their pace."""
    up, down = model["powerplay"]["upgrade_at"], model["powerplay"]["downgrade_below"]
    if not scn.get("controlling_power"):
        ours = scn["campaign"].get("our_power")
        mine = next((c["progress"] for c in scn.get("conflict") or [] if c["power"] == ours), 0.0)
        return max(0, round((up - mine) / _pp_rate(model, "Acquisition")))
    if scn.get("state") not in PP_LADDER or scn.get("control_progress") is None:
        return None
    rate = _pp_rate(model, scn["state"])
    prog = float(scn["control_progress"])
    net_rest = (r_rate - u_rate) * left
    if goal in ("fortify", "stronghold"):
        return max(0, round((up - prog) / rate - net_rest))
    if goal == "undermine":
        return max(0, round((prog - down) / rate + net_rest))
    return max(0, round(-(prog - down) / rate - net_rest))  # hold


def format_powerplay(res: dict) -> str:
    s = res["start"]
    prog = f", progress {round(s['progress'] * 100)}%" if isinstance(s.get("progress"), (int, float)) else ""
    lines = [f"{res['system']} Powerplay: {s.get('state') or 'unoccupied'}"
             f"{' for ' + s['controller'] if s.get('controller') else ''}{prog}, "
             f"{round((s.get('week_elapsed') or 0) * 100)}% into the week ({res['source']})."]
    med = f", median {res['median_weeks']:g} weeks" if res["median_weeks"] else ""
    lines.append(f"Goal {res['goal']} over {res['weeks']} weeks: {round(res['success_chance'] * 100)}%{med}. "
                 f"Squadron {res['squad_merits_per_week']:,} merits a week; others about "
                 f"{res['others_per_week']['reinforcement']:,} reinforcement and {res['others_per_week']['undermining']:,} "
                 "undermining a week.")
    if res.get("merits_needed_this_week") is not None:
        lines.append(f"Merits still needed this week: about {res['merits_needed_this_week']:,}.")
    lines += res.get("notes") or []
    return "\n".join(lines)


def calibrate_powerplay(data_dir: str | None = None) -> str:
    """Refit progress_per_merit per state from pairs of readings of the same
    system in the same week: the bar moves by rate x (change in reinforcement
    minus change in undermining). Uses your own jumps and the live feed's
    confirmed history; the median of many systems keeps a single bad report
    from moving it, and every estimate is shrunk toward the starting guess."""
    model = load_model(data_dir)
    ppm = model["powerplay"]
    feed = bool(ppm.get("learn_from_feed"))
    slopes: dict[str, list[float]] = {}
    sources: dict[str, int] = {}
    systems = {v.get("system") for v in core.powerplay_seen(None, data_dir).values() if v.get("system")}
    systems |= {r.get("system") for r in _team_pp(None, data_dir) if r.get("system")}
    live = core._live() if feed else None
    if live and hasattr(live, "pp_history_systems"):
        systems |= set(live.pp_history_systems(data_dir))
    lowered = {}
    for name in systems:
        lowered.setdefault(str(name).lower(), name)
    for name in lowered.values():
        rows = _pp_readings(name, data_dir, feed)
        for (t1, a, sa), (t2, b, sb) in zip(rows, rows[1:]):
            if cycle_start(t1) != cycle_start(t2) or a["state"] != b["state"]:
                continue
            if a["control_progress"] is None or b["control_progress"] is None or a["state"] not in PP_LADDER:
                continue
            dnet = (b["reinforcement"] - b["undermining"]) - (a["reinforcement"] - a["undermining"])
            dp = b["control_progress"] - a["control_progress"]
            if abs(dnet) < 500 or dp == 0:
                continue
            s = dp / dnet
            if 0 < s < 1e-3:
                slopes.setdefault(a["state"], []).append(s)
                src = "live" if "live" in (sa, sb) else ("team" if "team" in (sa, sb) else "own")
                sources[src] = sources.get(src, 0) + 1
    prior = DEFAULT_MODEL["powerplay"]["progress_per_merit"]
    # Always start from the starting guesses, so switching the feed off
    # leaves nothing behind that was learned from it.
    rates = dict(prior)
    counts = {}
    for st, xs in slopes.items():
        med = statistics.median(xs)
        n = len(xs)
        rates[st] = (prior[st] * 10 + med * n) / (10 + n)
        counts[st] = n
    r = _merit_rate(data_dir, 45.0)
    if r["merits_per_hour"] and r["merit_hours"] >= model["measured_min_hours"]:
        ppm["merits_per_hour"] = r["merits_per_hour"]
    ppm["progress_per_merit"] = rates
    ppm["samples"] = counts
    ppm["learned_from"] = sources
    ppm["updated"] = time.strftime("%Y-%m-%d %H:%M") if counts else ppm.get("updated")
    model["powerplay"] = ppm
    save_model(model, data_dir)
    where = "your jumps, teammates' jumps and the live feed" if feed else "your own and teammates' jumps only"
    if not counts:
        return f"Powerplay: no same-week progress pairs yet to learn from ({where})."
    names = {"own": "yours", "team": "teammates'", "live": "live feed"}
    by = ", ".join(f"{names[k]} {v}" for k, v in sources.items())
    return ("Powerplay rates from " + ", ".join(f"{k} {v} pairs" for k, v in counts.items())
            + f" ({by}). Learning from {where}.")
