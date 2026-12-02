"""Core logic for the Elite Dangerous territory advisor.

Shared by the COVAS:NEXT plugin (EDTerritory.py) and the command line tool
(scripts/ed_territory.py used by the Claude skill). Standard library only, so
it runs inside COVAS:NEXT without extra dependencies.

Data sources:
  Player journal files (local, always fresh for the system you are in)
  EDSM public API (any system, may lag by hours or days)
"""

from __future__ import annotations

import glob
import json
import os
import re
import time
import uuid
import urllib.parse
import urllib.request
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
USER_AGENT = "ed-territory-advisor/1.0"

# Thresholds below are community observed rules of thumb, not official numbers.
CONFLICT_GAP = 5.0          # factions this close in influence may go to conflict
EXPANSION_LEVEL = 75.0      # a faction at or above this tends to trigger Expansion
RETREAT_LEVEL = 2.5         # a faction below this risks Retreat
DOMINANT_LEVEL = 60.0       # above this, direct flips are slow; dilute first

NEGATIVE_STATES = {
    "Bust", "Famine", "Outbreak", "CivilUnrest", "Lockdown", "Retreat",
    "InfrastructureFailure", "PirateAttack", "Terrorism", "Blight",
    "Drought", "NaturalDisaster", "PublicHoliday",
}
CONFLICT_STATES = {"War", "CivilWar", "Election"}


# ---------------------------------------------------------------- journal ---

def journal_dir() -> str:
    override = os.environ.get("ED_JOURNAL_DIR")
    if override:
        return override
    home = os.path.expanduser("~")
    return os.path.join(home, "Saved Games", "Frontier Developments", "Elite Dangerous")


def _journal_files() -> list[str]:
    files = glob.glob(os.path.join(journal_dir(), "Journal.*.log"))
    return sorted(files, key=os.path.getmtime, reverse=True)


def last_location(max_files: int = 10) -> dict | None:
    """Most recent FSDJump, Location or CarrierJump event, newest journal first."""
    for path in _journal_files()[:max_files]:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"event":"FSDJump"' not in line and '"event":"Location"' not in line \
                    and '"event":"CarrierJump"' not in line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return None


def last_event(names: set[str], max_files: int = 3) -> dict | None:
    """Most recent journal event whose name is in `names`."""
    keys = [f'"event":"{n}"' for n in names]
    for path in _journal_files()[:max_files]:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            if any(k in line for k in keys):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
    return None


def _states(entries: list | None) -> list[str]:
    return [e.get("State", "") for e in (entries or []) if e.get("State")]


def system_from_journal(event: dict) -> dict:
    """Normalise a journal location event into the shared system shape."""
    controlling = event.get("SystemFaction", {}) or {}
    factions = []
    for f in event.get("Factions", []) or []:
        factions.append({
            "name": f.get("Name", "?"),
            "influence": round(float(f.get("Influence", 0)) * 100, 2),
            "government": f.get("Government", "?"),
            "allegiance": f.get("Allegiance", "?"),
            "state": f.get("FactionState", "None"),
            "active": _states(f.get("ActiveStates")),
            "pending": _states(f.get("PendingStates")),
            "recovering": _states(f.get("RecoveringStates")),
            "player_faction": bool(f.get("SquadronFaction")),
        })
    pp = {
        "controlling_power": event.get("ControllingPower"),
        "powers": event.get("Powers", []),
        "state": event.get("PowerplayState"),
        "control_progress": event.get("PowerplayStateControlProgress"),
        "reinforcement": event.get("PowerplayStateReinforcement"),
        "undermining": event.get("PowerplayStateUndermining"),
        "conflict_progress": event.get("PowerplayConflictProgress"),
    }
    return {
        "source": "journal",
        "timestamp": event.get("timestamp"),
        "system": event.get("StarSystem", "?"),
        "population": event.get("Population"),
        "security": event.get("SystemSecurity_Localised") or event.get("SystemSecurity"),
        "economy": event.get("SystemEconomy_Localised") or event.get("SystemEconomy"),
        "controlling_faction": controlling.get("Name"),
        "factions": factions,
        "conflicts": [
            {
                "type": c.get("WarType"),
                "status": c.get("Status"),
                "a": (c.get("Faction1") or {}).get("Name"),
                "a_days": (c.get("Faction1") or {}).get("WonDays"),
                "a_stake": (c.get("Faction1") or {}).get("Stake"),
                "b": (c.get("Faction2") or {}).get("Name"),
                "b_days": (c.get("Faction2") or {}).get("WonDays"),
                "b_stake": (c.get("Faction2") or {}).get("Stake"),
            }
            for c in event.get("Conflicts", []) or []
        ],
        "powerplay": pp,
    }


# ------------------------------------------------------------------- EDSM ---

def _get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def system_from_edsm(name: str) -> dict | None:
    q = urllib.parse.urlencode({"systemName": name, "showHistory": 0})
    data = _get_json(f"https://www.edsm.net/api-system-v1/factions?{q}")
    if not data or not data.get("factions"):
        return None
    factions = []
    raw = data.get("factions", [])
    newest = max((int(f.get("lastUpdate") or 0) for f in raw), default=0)
    for f in raw:
        # EDSM keeps factions that left or were not refreshed; drop anything
        # older than a day before the newest update, and zero influence.
        if newest and int(f.get("lastUpdate") or 0) < newest - 86400:
            continue
        if float(f.get("influence") or 0) <= 0:
            continue
        factions.append({
            "name": f.get("name", "?"),
            "influence": round(float(f.get("influence", 0)) * 100, 2),
            "government": f.get("government", "?"),
            "allegiance": f.get("allegiance", "?"),
            "state": f.get("state", "None"),
            "active": _states(f.get("activeStates")),
            "pending": _states(f.get("pendingStates")),
            "recovering": _states(f.get("recoveringStates")),
            "player_faction": bool(f.get("isPlayer")),
        })
    controlling = (data.get("controllingFaction") or {}).get("name")
    return {
        "source": "edsm",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(newest)) if newest else None,
        "system": data.get("name", name),
        "controlling_faction": controlling,
        "factions": factions,
        "conflicts": [],
        "powerplay": {},
    }


def edsm_population(name: str) -> int | None:
    try:
        q = urllib.parse.urlencode({"systemName": name, "showInformation": 1})
        data = _get_json(f"https://www.edsm.net/api-v1/system?{q}")
        return ((data or {}).get("information") or {}).get("population")
    except Exception:
        return None


def sphere(center: str, radius: float = 20.0) -> list[dict]:
    radius = max(1.0, min(float(radius), 100.0))
    q = urllib.parse.urlencode({
        "systemName": center, "radius": radius,
        "showInformation": 1, "showCoordinates": 0,
    })
    data = _get_json(f"https://www.edsm.net/api-v1/sphere-systems?{q}", timeout=30.0)
    out = []
    for s in data or []:
        info = s.get("information") or {}
        out.append({
            "system": s.get("name"),
            "distance": s.get("distance"),
            "controlling_faction": info.get("faction"),
            "faction_state": info.get("factionState"),
            "allegiance": info.get("allegiance"),
            "government": info.get("government"),
            "population": info.get("population") or 0,
        })
    return sorted(out, key=lambda s: s.get("distance") or 0)


def get_system(name: str | None) -> dict | None:
    """Journal data if `name` is empty or is the system you are in, else EDSM."""
    event = last_location()
    if event and (not name or event.get("StarSystem", "").lower() == name.lower()):
        return system_from_journal(event)
    if not name:
        return None
    return system_from_edsm(name)


# --------------------------------------------------------------- campaign ---

def _sync():
    """The squadron sync module, or None if it is missing."""
    try:
        import ed_territory_sync as sync
        return sync
    except ImportError:
        return None


def _require_edit(data_dir: str | None) -> None:
    s = _sync()
    if s:
        s.require_edit(data_dir)


def _share(data_dir: str | None) -> str:
    s = _sync()
    return s.push_settings(data_dir) if s else ""


def _queue(kind: str, row: dict, data_dir: str | None) -> None:
    s = _sync()
    if s:
        try:
            s.queue(kind, row, data_dir)
        except Exception:
            pass


def campaign_log(data_dir: str | None = None) -> list[dict]:
    """Own work log plus teammates' work when in a squadron campaign."""
    own = load_campaign(data_dir).get("log", [])
    s = _sync()
    team = s.team_log(data_dir) if s else []
    return sorted(own + team, key=lambda e: e.get("time", ""))


def _campaign_path(data_dir: str | None) -> str:
    base = data_dir or os.environ.get("ED_TERRITORY_DATA") or HERE
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "campaign.json")


def load_campaign(data_dir: str | None = None) -> dict:
    try:
        with open(_campaign_path(data_dir), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {"our_faction": None, "target_faction": None, "our_power": None,
                "target_power": None, "goal": None, "home_system": None,
                "targets": [], "log": []}


def save_campaign(camp: dict, data_dir: str | None = None) -> None:
    with open(_campaign_path(data_dir), "w", encoding="utf-8") as fh:
        json.dump(camp, fh, indent=2)


def update_campaign(data_dir: str | None = None, **fields) -> dict:
    """Save campaign fields. In a squadron campaign only the owner or an officer
    may do this (PermissionError otherwise); the result carries '_sync' with a
    note on whether it reached the squadron."""
    if any(v not in (None, "") for v in fields.values()):
        _require_edit(data_dir)
    camp = load_campaign(data_dir)
    if not any(v not in (None, "") for v in fields.values()):
        return camp
    for k, v in fields.items():
        if v not in (None, ""):
            if k == "strategy" and v != camp.get("strategy"):
                camp["strategy_started"] = time.strftime("%Y-%m-%d %H:%M")
            camp[k] = v
    save_campaign(camp, data_dir)
    camp["_sync"] = _share(data_dir)
    return camp


def log_op(system: str, faction: str, activity: str, note: str = "",
           data_dir: str | None = None) -> dict:
    camp = load_campaign(data_dir)
    entry = {"id": uuid.uuid4().hex, "time": time.strftime("%Y-%m-%d %H:%M"), "system": system,
             "faction": faction, "activity": activity, "note": note}
    camp.setdefault("log", []).append(entry)
    camp["log"] = camp["log"][-500:]
    save_campaign(camp, data_dir)
    _queue("work", entry, data_dir)
    return camp


# --------------------------------------------------------------- analysis ---

def _find(factions: list[dict], name: str | None) -> dict | None:
    if not name:
        return None
    for f in factions:
        if f["name"].lower() == name.lower():
            return f
    return None


def analyze(sysdata: dict, camp: dict | None = None) -> dict:
    camp = camp or {}
    factions = sorted(sysdata.get("factions", []), key=lambda f: -f["influence"])
    controller = _find(factions, sysdata.get("controlling_faction")) or (factions[0] if factions else None)
    ours = _find(factions, camp.get("our_faction"))
    target = _find(factions, camp.get("target_faction")) or controller

    notes: list[str] = []
    moves: list[str] = []

    if not factions:
        return {
            "system": sysdata.get("system"), "source": sysdata.get("source"),
            "timestamp": sysdata.get("timestamp"), "controlling_faction": None,
            "factions": [], "close_pairs": [],
            "notes": ["No minor factions here (unpopulated or no data)."],
            "moves": [], "powerplay": sysdata.get("powerplay") or {},
        }

    # pairs close enough to fight
    close_pairs = []
    for i, a in enumerate(factions):
        for b in factions[i + 1:]:
            gap = a["influence"] - b["influence"]
            if gap <= CONFLICT_GAP and a["influence"] > 3 and b["influence"] > 3:
                close_pairs.append((a["name"], b["name"], round(gap, 1)))

    for f in factions:
        cur = set(f["active"]) | {f["state"]}
        for st in sorted(cur & CONFLICT_STATES):
            notes.append(f"{f['name']} is in {st}.")
        for st in sorted(set(f["pending"]) & CONFLICT_STATES):
            notes.append(f"{f['name']} has {st} pending.")
        bad = sorted((cur | set(f["pending"])) & NEGATIVE_STATES)
        if bad:
            notes.append(f"{f['name']} has negative states: {', '.join(bad)}.")
        if "Expansion" in (cur | set(f["pending"])):
            notes.append(f"{f['name']} is expanding to a nearby system from here.")
        elif f["influence"] >= EXPANSION_LEVEL:
            notes.append(f"{f['name']} is at {f['influence']}% and can push an Expansion.")
        if 0 < f["influence"] < RETREAT_LEVEL:
            notes.append(f"{f['name']} is at {f['influence']}% and is near Retreat.")

    key_names = {x["name"] for x in (controller, ours, target) if x}
    key_pairs = [p for p in close_pairs if p[0] in key_names or p[1] in key_names]
    for a, b, gap in key_pairs:
        notes.append(f"{a} and {b} are {gap}% apart, a conflict can trigger.")
    if len(close_pairs) > len(key_pairs):
        notes.append(f"{len(close_pairs) - len(key_pairs)} other faction pairs are within "
                     f"{CONFLICT_GAP:g} points of each other.")

    for c in sysdata.get("conflicts", []):
        notes.append(
            f"{(c['type'] or 'conflict').title()} ({c['status'] or 'active'}): {c['a']} {c['a_days']} days vs "
            f"{c['b']} {c['b_days']} days. Stakes: {c['a_stake'] or 'none'} / {c['b_stake'] or 'none'}."
        )

    # recommendations
    if target and ours and target["name"] == ours["name"]:
        moves.append("Our faction controls this system. Hold it: keep a lead over 10 points "
                     "with steady missions and trade, and watch for rivals closing in.")
    elif target:
        tgt_inf = target["influence"]
        if ours:
            gap = round(tgt_inf - ours["influence"], 1)
            if gap <= CONFLICT_GAP:
                moves.append(
                    f"{ours['name']} is {gap} points behind {target['name']}. A conflict is close. "
                    "If it becomes an Election, win it with missions, trade and data only, no combat needed. "
                    "If it becomes a War or Civil War, conflict zones decide it, so plan for that or let it run "
                    "and pump influence after.")
            elif gap <= 20:
                moves.append(
                    f"Close the {gap} point gap: run missions for {ours['name']}, sell exploration and "
                    f"organic data at its stations, and trade at a profit to its markets. "
                    f"Do not touch {target['name']} directly yet.")
            else:
                moves.append(
                    f"{target['name']} leads {ours['name']} by {gap} points. Use dilution: work for "
                    f"{ours['name']} and also for one or two other minor factions here. Influence always "
                    f"sums to 100%, so every point they gain comes out of {target['name']}.")
        else:
            others = [f for f in factions if f["name"] != target["name"]]
            moves.append(
                f"Our faction is not present. Either build it in a nearby system to above 75% so it "
                f"expands here, or pick a proxy here to back. Best proxy candidate: "
                f"{others[0]['name'] if others else 'none'}.")
        if tgt_inf >= DOMINANT_LEVEL:
            moves.append(
                f"{target['name']} sits at {tgt_inf}%. Direct flips stall at this level. Spread positive work "
                "over several rival factions for a few days before going for a conflict.")
        if tgt_inf >= EXPANSION_LEVEL:
            moves.append(
                f"{target['name']} can expand from here. Keeping it under 75% stops it spreading to the region.")
        moves.append(
            f"Quiet pressure on {target['name']}: decline or let its missions fail sparingly, avoid "
            "trading at its markets, and route all profit to rivals. Keep daily volume moderate so the "
            "influence curve looks organic.")

    return {
        "system": sysdata.get("system"),
        "source": sysdata.get("source"),
        "timestamp": sysdata.get("timestamp"),
        "controlling_faction": controller["name"] if controller else None,
        "factions": [
            {k: f[k] for k in ("name", "influence", "government", "allegiance", "state", "pending")}
            for f in factions
        ],
        "close_pairs": close_pairs,
        "notes": notes,
        "moves": moves,
        "powerplay": sysdata.get("powerplay") or {},
    }


def powerplay_brief(pp: dict, camp: dict | None = None) -> list[str]:
    camp = camp or {}
    if not pp or not (pp.get("controlling_power") or pp.get("powers")):
        return ["No Powerplay data for this system (EDSM does not carry it; jump in for journal data)."]
    out = []
    ctrl = pp.get("controlling_power")
    state = pp.get("state")
    out.append(f"Powerplay: {ctrl or 'no controlling power'}, state {state or 'unknown'}.")
    if pp.get("control_progress") is not None:
        out.append(f"Control progress {round(float(pp['control_progress']) * 100, 1)}%.")
    if pp.get("reinforcement") is not None or pp.get("undermining") is not None:
        out.append(f"Reinforcement {pp.get('reinforcement') or 0}, undermining {pp.get('undermining') or 0} this cycle.")
    for c in pp.get("conflict_progress") or []:
        out.append(f"Acquisition race: {c.get('Power')} at {round(float(c.get('ConflictProgress', 0)) * 100, 1)}%.")
    our_power = camp.get("our_power")
    if our_power and ctrl and ctrl != our_power:
        out.append(f"Enemy power holds this system. Undermine with non-combat merits here: "
                   "power data and goods from settlements, holoscreen hacks, and hauling. "
                   "Undermining is strongest when the defenders are not reinforcing.")
    elif our_power and ctrl == our_power:
        out.append("Our power holds it. Reinforce with ethos-preferred activities to push it toward Fortified or Stronghold, "
                   "which extends range for new acquisitions.")
    elif our_power and not ctrl:
        out.append("Unoccupied or being acquired. If it is in range of our Fortified or Stronghold system, "
                   "acquisition merits here count.")
    return out


def region_scan(center: str, radius: float, faction: str | None = None) -> dict:
    systems = sphere(center, radius)
    populated = [s for s in systems if s.get("population")]
    held = [s for s in populated if faction and (s.get("controlling_faction") or "").lower() == faction.lower()]
    by_faction: dict[str, int] = {}
    for s in populated:
        cf = s.get("controlling_faction") or "none"
        by_faction[cf] = by_faction.get(cf, 0) + 1
    top = sorted(by_faction.items(), key=lambda kv: -kv[1])[:10]
    return {
        "center": center, "radius": radius,
        "populated": len(populated),
        "top_controllers": top,
        "faction": faction,
        "held_by_faction": held,
    }


# ---------------------------------------------------------------- targets ---

def targets(action: str, system: str = "", data_dir: str | None = None) -> str:
    """Manage the ordered list of campaign target systems."""
    camp = load_campaign(data_dir)
    lst: list[str] = camp.setdefault("targets", [])
    action = (action or "list").lower()
    if action in ("add", "remove", "clear"):
        try:
            _require_edit(data_dir)
        except PermissionError as e:
            return str(e)
    if action == "add" and system:
        if system.lower() not in [t.lower() for t in lst]:
            lst.append(system)
        save_campaign(camp, data_dir)
        return f"Added {system}. Targets: {', '.join(lst)}." + _share(data_dir)
    if action == "remove" and system:
        camp["targets"] = [t for t in lst if t.lower() != system.lower()]
        save_campaign(camp, data_dir)
        return f"Removed {system}. Targets: {', '.join(camp['targets']) or 'none'}." + _share(data_dir)
    if action == "clear":
        camp["targets"] = []
        save_campaign(camp, data_dir)
        return "Target list cleared." + _share(data_dir)
    return f"Targets: {', '.join(lst) or 'none'}."


def next_target(current_system: str | None, data_dir: str | None = None) -> str | None:
    """First target in the list that is not the current system."""
    camp = load_campaign(data_dir)
    for t in camp.get("targets", []):
        if not current_system or t.lower() != current_system.lower():
            return t
    return None


# ---------------------------------------------------------------- changes ---

def _snapshot_path(data_dir: str | None) -> str:
    return os.path.join(os.path.dirname(_campaign_path(data_dir)), "snapshot.json")


def report_path(data_dir: str | None) -> str:
    return os.path.join(os.path.dirname(_campaign_path(data_dir)), "report.txt")


def changes(data_dir: str | None = None, min_move: float = 1.0) -> str:
    """Compare every target system with the last snapshot (EDSM), save a new
    snapshot and a plain-text report. Runs without any AI model, so it can be
    scheduled after the daily tick."""
    camp = load_campaign(data_dir)
    systems = camp.get("targets") or []
    if camp.get("home_system") and camp["home_system"] not in systems:
        systems = [camp["home_system"]] + systems
    if not systems:
        return "No target systems saved."
    try:
        with open(_snapshot_path(data_dir), encoding="utf-8") as fh:
            old = json.load(fh)
    except (OSError, json.JSONDecodeError):
        old = {}
    new, lines = {}, []
    for name in systems:
        try:
            data = system_from_edsm(name)
        except Exception as e:  # network or EDSM outage
            lines.append(f"{name}: could not fetch ({e}).")
            continue
        if not data:
            lines.append(f"{name}: no data on EDSM.")
            continue
        cur = {f["name"]: {"inf": f["influence"], "states": sorted(set(f["active"]) | set(f["pending"]))}
               for f in data["factions"]}
        prev = old.get(name)
        pop = (prev or {}).get("population")
        if pop is None:
            pop = edsm_population(name)
        new[name] = {"controller": data["controlling_faction"], "factions": cur, "population": pop}
        if not prev:
            lines.append(f"{name}: first snapshot, controller {data['controlling_faction']}.")
            continue
        bits = []
        if prev.get("controller") != data["controlling_faction"]:
            bits.append(f"controller changed from {prev.get('controller')} to {data['controlling_faction']}")
        for fname, now in cur.items():
            was = prev["factions"].get(fname)
            if not was:
                bits.append(f"{fname} arrived at {now['inf']}%")
                continue
            d = round(now["inf"] - was["inf"], 1)
            if abs(d) >= min_move:
                bits.append(f"{fname} {'+' if d > 0 else ''}{d} to {now['inf']}%")
            for st in sorted(set(now["states"]) - set(was["states"])):
                bits.append(f"{fname} now {st}")
        for fname in set(prev["factions"]) - set(cur):
            bits.append(f"{fname} left")
        lines.append(f"{name}: " + ("; ".join(bits) if bits else "no real change") + ".")
        # A target flipped to us: record the real outcome for the strategy in use.
        if prev and prev.get("controller") != data["controlling_faction"] and camp.get("strategy") \
                and camp.get("our_faction") and data["controlling_faction"] == camp["our_faction"]:
            try:
                import ed_territory_sim as sim
                started = camp.get("strategy_started")
                days = None
                if started:
                    days = max(1, round((time.time() - time.mktime(time.strptime(started, "%Y-%m-%d %H:%M"))) / 86400))
                sim.record_outcome(name, camp["strategy"], True, days, "auto: controller flipped", data_dir)
                lines.append(f"{name}: recorded as a win for the '{camp['strategy']}' strategy.")
            except Exception:
                pass
    new["_time"] = time.strftime("%Y-%m-%d %H:%M")
    with open(_snapshot_path(data_dir), "w", encoding="utf-8") as fh:
        json.dump(new, fh, indent=1)
    # Feed the simulator: logged work since the last check vs influence seen.
    try:
        import ed_territory_sim as sim
        n = sim.record_observations(old, new, old.get("_time"), data_dir)
        if n:
            lines.append(f"Saved {n} observations for the simulator.")
    except Exception:
        pass
    report = f"Changes since last check ({time.strftime('%Y-%m-%d %H:%M')}):\n" + "\n".join(lines)
    with open(report_path(data_dir), "w", encoding="utf-8") as fh:
        fh.write(report)
    return report


def last_report(data_dir: str | None = None) -> str | None:
    try:
        with open(report_path(data_dir), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


# ------------------------------------------------------- station/mission ---

def faction_role(name: str | None, camp: dict, sysdata: dict | None = None) -> str:
    """ours, target, or rival (anything else)."""
    if not name:
        return "unknown"
    if camp.get("our_faction") and name.lower() == camp["our_faction"].lower():
        return "ours"
    if camp.get("target_faction") and name.lower() == camp["target_faction"].lower():
        return "target"
    if sysdata:
        ctrl = sysdata.get("controlling_faction")
        if not camp.get("target_faction") and ctrl and name.lower() == ctrl.lower():
            return "target"
    return "rival"


def station_advice(station: str | None, station_faction: str | None,
                   sysdata: dict | None, camp: dict) -> list[str]:
    out = []
    role = faction_role(station_faction, camp, sysdata)
    where = f"{station or 'This station'} is run by {station_faction or 'an unknown faction'}"
    if role == "ours":
        out.append(f"{where}, our faction. Sell data here, trade at a profit here, take its missions.")
    elif role == "target":
        out.append(f"{where}, the target. Do not sell data or trade here. Skip its missions.")
    elif role == "rival":
        out.append(f"{where}, a rival of the target. Selling data and profitable trade here dilutes the target.")
    else:
        out.append(f"{where}.")
    if sysdata and sysdata.get("factions"):
        take, skip = [], []
        for f in sysdata["factions"]:
            r = faction_role(f["name"], camp, sysdata)
            (skip if r == "target" else take).append(f["name"])
        ours_first = sorted(take, key=lambda n: faction_role(n, camp, sysdata) != "ours")
        out.append(f"On the mission board, take missions from: {', '.join(ours_first)}.")
        if skip:
            out.append(f"Skip missions from: {', '.join(skip)}.")
        out.append("Prefer missions with the highest influence reward (most plus signs).")
    return out


def mission_review(active: list[dict], camp: dict) -> list[str]:
    if not active:
        return ["No active missions."]
    by_role: dict[str, list[dict]] = {"ours": [], "rival": [], "target": [], "unknown": []}
    for m in active:
        by_role[faction_role(m.get("Faction"), camp)].append(m)
    out = [f"{len(active)} active missions: {len(by_role['ours'])} for our faction, "
           f"{len(by_role['rival'])} for rivals, {len(by_role['target'])} for the target."]
    for m in by_role["target"]:
        out.append(f"Helps the target: {m.get('LocalisedName') or m.get('Name')} "
                   f"(influence {m.get('Influence', '?')}). Completing it raises the target.")
    for m in by_role["ours"][:5]:
        dest = m.get("DestinationSystem") or "here"
        out.append(f"For us: {m.get('LocalisedName') or m.get('Name')} to {dest}, influence {m.get('Influence', '?')}.")
    return out


# ------------------------------------------------------------------ goals ---

GOAL_ACTIVITIES = {
    "missions": {"MissionCompleted"},
    "trade": {"MarketSell"},
    "data": {"SellExplorationData", "MultiSellExplorationData"},
    "organic": {"SellOrganicData"},
    "bounties": {"RedeemVoucher"},
}


def set_goal(activity: str, count: int, faction: str = "", system: str = "",
             data_dir: str | None = None) -> str:
    activity = activity.lower().strip()
    if activity not in GOAL_ACTIVITIES:
        return f"Unknown activity. Use one of: {', '.join(GOAL_ACTIVITIES)}."
    camp = load_campaign(data_dir)
    camp["goal_run"] = {"activity": activity, "count": max(1, int(count)), "done": 0,
                        "faction": faction or camp.get("our_faction") or "",
                        "system": system, "started": time.strftime("%Y-%m-%d %H:%M")}
    save_campaign(camp, data_dir)
    g = camp["goal_run"]
    scope = f" for {g['faction']}" if g["faction"] else ""
    scope += f" in {system}" if system else ""
    return f"Tracking {g['count']} {activity}{scope}. I will count them as you complete them."


def set_squad_goal(activity: str, count: int, faction: str = "", system: str = "",
                   data_dir: str | None = None) -> str:
    """A goal counted across every member of the squadron campaign."""
    s = _sync()
    if not s or not s.linked(data_dir):
        return "Not in a squadron campaign. Use a personal goal instead."
    activity = activity.lower().strip()
    if activity not in GOAL_ACTIVITIES:
        return f"Unknown activity. Use one of: {', '.join(GOAL_ACTIVITIES)}."
    try:
        _require_edit(data_dir)
    except PermissionError as e:
        return str(e)
    camp = load_campaign(data_dir)
    camp["squad_goal"] = {"activity": activity, "count": max(1, int(count)),
                          "faction": faction or camp.get("our_faction") or "", "system": system,
                          "started": s.utc_now()}
    save_campaign(camp, data_dir)
    return f"Squadron goal: {count} {activity} across everyone." + _share(data_dir)


def stop_squad_goal(data_dir: str | None = None) -> str:
    try:
        _require_edit(data_dir)
    except PermissionError as e:
        return str(e)
    camp = load_campaign(data_dir)
    camp["squad_goal"] = None
    save_campaign(camp, data_dir)
    return "Squadron goal stopped." + _share(data_dir)


def goal_status(data_dir: str | None = None) -> str:
    camp = load_campaign(data_dir)
    g = camp.get("goal_run")
    out = []
    if g:
        left = max(0, g["count"] - g["done"])
        out.append(f"{g['done']} of {g['count']} {g['activity']} done"
                   f"{' for ' + g['faction'] if g['faction'] else ''}. {left} to go.")
    s = _sync()
    if s and s.linked(data_dir) and camp.get("squad_goal"):
        view = s.pull(data_dir, force=True)
        sg = (view or {}).get("goal")
        if sg:
            out.append(f"Squadron: {sg['done']} of {sg['count']} {sg['activity']}, "
                       f"{max(0, sg['count'] - sg['done'])} to go.")
        else:
            out.append("Squadron goal set, but the server could not be reached.")
    return " ".join(out) or "No goal is being tracked."


def record_game_event(ev: dict, system: str | None, station_faction: str | None,
                      data_dir: str | None = None) -> dict | None:
    """Auto-log campaign-relevant work and advance the tracked goal.

    Returns {'done', 'count', 'finished', 'activity'} when the goal moved.
    """
    name = ev.get("event")
    activity = next((a for a, evs in GOAL_ACTIVITIES.items() if name in evs), None)
    if not activity:
        return None
    camp = load_campaign(data_dir)
    # Raw effort is kept on each entry so the simulator can learn from it.
    raw: dict = {"kind": activity}

    if activity == "missions":
        faction = ev.get("Faction") or "?"
        what = ev.get("LocalisedName") or ev.get("Name") or "mission"
        effects, plus = [], {}
        for fe in ev.get("FactionEffects") or []:
            infl = "".join(i.get("Influence", "") for i in fe.get("Influence") or [])
            if infl and fe.get("Faction"):
                effects.append(f"{fe.get('Faction')} {infl}")
                plus[fe["Faction"]] = plus.get(fe["Faction"], 0) + infl.count("+") - infl.count("-")
        note = "; ".join(effects)
        raw["effects"] = plus
    elif activity == "trade":
        faction = station_faction or "?"
        profit = (ev.get("SellPrice", 0) - ev.get("AvgPricePaid", 0)) * ev.get("Count", 0)
        what = f"sold {ev.get('Count')} {ev.get('Type_Localised') or ev.get('Type')}"
        note = f"profit {profit:,} cr"
        raw["value_cr"] = profit
    elif activity == "bounties":
        facs = [f.get("Faction", "") for f in ev.get("Factions") or [] if f.get("Faction")]
        faction = facs[0] if facs else (ev.get("Faction") or "?")
        what = f"redeemed {ev.get('Type', 'voucher')}"
        note = f"{ev.get('Amount', 0):,} cr"
        raw["value_cr"] = ev.get("Amount", 0)
    else:
        faction = station_faction or "?"
        what = f"sold {activity} data"
        value = ev.get("TotalEarnings") or ev.get("Value") or 0
        note = f"{value:,} cr"
        raw["value_cr"] = value

    entry = {"id": uuid.uuid4().hex, "time": time.strftime("%Y-%m-%d %H:%M"), "system": system or "?",
             "faction": faction, "activity": what, "note": note, "auto": True, **raw}
    camp.setdefault("log", []).append(entry)
    camp["log"] = camp["log"][-500:]

    moved = None
    g = camp.get("goal_run")
    if g and g["activity"] == activity and g["done"] < g["count"]:
        ok_faction = not g.get("faction") or g["faction"].lower() in (faction or "").lower()
        ok_system = not g.get("system") or (system or "").lower() == g["system"].lower()
        if ok_faction and ok_system:
            g["done"] += 1
            moved = {"done": g["done"], "count": g["count"], "activity": activity,
                     "finished": g["done"] >= g["count"]}
    save_campaign(camp, data_dir)
    _queue("work", entry, data_dir)
    return moved


# ------------------------------------------------------------- formatting ---

def format_brief(result: dict, pp_lines: list[str] | None = None, voice: bool = False) -> str:
    lines = []
    lines.append(f"{result.get('system')} ({result.get('source')}, data from {result.get('timestamp') or 'unknown'}).")
    lines.append(f"Controlling faction: {result.get('controlling_faction')}.")
    facs = result.get("factions", [])
    shown = facs[:4] if voice else facs
    for f in shown:
        extra = f", pending {', '.join(f['pending'])}" if f.get("pending") else ""
        lines.append(f"  {f['name']}: {f['influence']}%, {f['government']}, {f['state']}{extra}")
    if result.get("notes"):
        lines.append("Notes:")
        lines += [f"  {n}" for n in (result["notes"][:4] if voice else result["notes"])]
    if result.get("moves"):
        lines.append("Recommended:")
        lines += [f"  {m}" for m in (result["moves"][:3] if voice else result["moves"])]
    if pp_lines:
        lines.append("Powerplay:")
        lines += [f"  {p}" for p in pp_lines]
    return "\n".join(lines)


def format_region(scan: dict) -> str:
    lines = [f"Region around {scan['center']}, {scan['radius']} ly: {scan['populated']} populated systems."]
    lines.append("Top controlling factions:")
    lines += [f"  {name}: {n}" for name, n in scan["top_controllers"]]
    if scan.get("faction"):
        held = scan["held_by_faction"]
        lines.append(f"{scan['faction']} controls {len(held)} here:")
        lines += [f"  {s['system']} ({s['distance']} ly, state {s.get('faction_state')})" for s in held[:25]]
    return "\n".join(lines)


# --------------------------------------------------------------- playbook ---

def playbook(topic: str | None = None) -> str:
    path = os.path.join(HERE, "playbook.md")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return "playbook.md is missing next to ed_territory_core.py."
    sections = re.split(r"(?m)^## ", text)
    index = {}
    for s in sections[1:]:
        title, _, body = s.partition("\n")
        index[title.strip().lower()] = body.strip()
    if not topic:
        return "Playbook topics: " + ", ".join(sorted(index))
    t = topic.lower().strip()
    for title, body in index.items():
        if t in title:
            return f"{title}\n{body}"
    return "No such topic. Topics: " + ", ".join(sorted(index))
