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

EDSM_MAX = 4_000_000


def _get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        # EDSM replies are a few kilobytes; the cap keeps a broken or hostile reply from filling memory.
        return json.loads(resp.read(EDSM_MAX).decode("utf-8"))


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


def _live():
    try:
        import ed_territory_live as live
        return live
    except ImportError:
        return None


def _newer(a: dict | None, b: dict | None) -> dict | None:
    if not a or not b:
        return a or b
    return a if (a.get("timestamp") or "") >= (b.get("timestamp") or "") else b


def best_system(name: str, data_dir: str | None = None) -> dict | None:
    """For briefs (advice read to the commander): the live EDDN feed when it
    heard the system in the last 6 hours, otherwise whichever of EDDN and EDSM
    is newer. EDDN reports cannot be verified (anyone can post, and the
    uploader ID is whatever the sender claims), so live records are labelled
    unverified, and nothing that is saved or learned from (change report
    snapshots, simulator observations, campaign results) uses this function."""
    live = _live()
    rec = live.lookup(name, data_dir) if live else None
    if rec:
        age = time.time() - (live._epoch(rec.get("timestamp")) or 0)
        if age < 6 * 3600:
            return rec
    try:
        edsm = system_from_edsm(name)
    except Exception:
        if rec:
            return rec
        raise
    return _newer(rec, edsm)


def get_system(name: str | None, data_dir: str | None = None, live_ok: bool = True) -> dict | None:
    """Journal data if `name` is empty or is the system you are in, else the
    live feed or EDSM, whichever is fresher. live_ok=False skips the live feed
    for anything that is saved or planned on."""
    event = last_location()
    if event and (not name or event.get("StarSystem", "").lower() == name.lower()):
        return system_from_journal(event)
    if not name:
        return None
    return best_system(name, data_dir) if live_ok else system_from_edsm(name)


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
    # Write then swap, so COVAS:NEXT and the EDMC plugin sharing one folder
    # never read a half-written file.
    path = _campaign_path(data_dir)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(camp, fh, indent=2)
    os.replace(tmp, path)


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
            holds = controller is not None and controller["name"] == ours["name"]
            if gap < 0:
                # Our faction is ahead of the target: say so, and advise holding the lead.
                lead = -gap
                where = "controls this system and " if holds else ""
                if lead <= CONFLICT_GAP:
                    moves.append(
                        f"{ours['name']} {where}leads {target['name']} by only {lead} points, close enough for a "
                        "conflict to start. Push the lead past 10 points with missions, trade and data. "
                        "If an Election starts, win it the same way, no combat needed. If a War or Civil War "
                        "starts, conflict zones decide it, so plan for that or let it run and rebuild influence after.")
                elif lead < 10:
                    moves.append(
                        f"{ours['name']} {where}leads {target['name']} by {lead} points. That is outside conflict "
                        f"range ({CONFLICT_GAP:g} points) but thin: widen it past 10 with steady missions and "
                        "trade, and watch for the gap closing.")
                else:
                    moves.append(
                        f"{ours['name']} {where}leads {target['name']} by {lead} points. Hold it with steady "
                        "missions and trade, and watch for the gap closing.")
            elif gap == 0:
                moves.append(
                    f"{ours['name']} is level with {target['name']}. A conflict is close. "
                    "If it becomes an Election, win it with missions, trade and data only, no combat needed. "
                    "If it becomes a War or Civil War, conflict zones decide it, so plan for that or let it run "
                    "and pump influence after.")
            elif gap <= CONFLICT_GAP:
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
            # EDSM only: snapshots feed the simulator and record campaign
            # results, so unverifiable live reports must not reach them.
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
        pop = data.get("population") or (prev or {}).get("population")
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
    tick = current_tick(data_dir, refresh=True)
    if tick:
        new["_tick"] = tick
        if old.get("_tick") == tick:
            lines.append(f"No BGS tick since the last check (last tick {tick} UTC), so nothing new to learn yet.")
    with open(_snapshot_path(data_dir), "w", encoding="utf-8") as fh:
        json.dump(new, fh, indent=1)
    # Feed the simulator: logged work since the last check vs influence seen.
    try:
        import ed_territory_sim as sim
        n = sim.record_observations(old, new, old.get("_time"), data_dir,
                                    old_tick=old.get("_tick"), new_tick=new.get("_tick"))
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


# ----------------------------------------------------------------- the tick ---

TICK_URL = "https://tick.edcd.io/api/tick"
TICK_CHECK_S = 300


def _side_file(data_dir: str | None, name: str) -> str:
    return os.path.join(os.path.dirname(_campaign_path(data_dir)), name)


# Who hosts the dashboard, the game reader and event logging. The stand-alone app (ed_territory_app.py) writes
# app_alive.txt every 30 s while it runs; the COVAS:NEXT plugin and the EDMC plugin stand by while it is fresh.
APP_ALIVE = "app_alive.txt"
APP_FRESH_S = 90


def app_beat(data_dir: str | None) -> None:
    try:
        with open(_side_file(data_dir, APP_ALIVE), "w", encoding="utf-8") as fh:
            fh.write(str(int(time.time())))
    except OSError:
        pass


def app_running(data_dir: str | None) -> bool:
    try:
        with open(_side_file(data_dir, APP_ALIVE), encoding="utf-8") as fh:
            t = float(fh.read().strip() or 0)
    except (OSError, ValueError):
        return False
    return time.time() - t < APP_FRESH_S


def app_gone(data_dir: str | None) -> None:
    try:
        os.remove(_side_file(data_dir, APP_ALIVE))
    except OSError:
        pass


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: str, data) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _parse_tick(raw) -> str | None:
    """tick.edcd.io answers with a bare ISO time string; older mirrors used an
    object with 'time' or 'timestamp'. Returns UTC 'YYYY-MM-DD HH:MM' or None."""
    from datetime import datetime, timezone
    if isinstance(raw, dict):
        raw = raw.get("time") or raw.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        t = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")


def current_tick(data_dir: str | None = None, refresh: bool = False, timeout: float = 5.0) -> str | None:
    """Time of the last BGS tick in UTC, cached in tick.json. Only reaches the
    network when refresh is set and the cache is over five minutes old, so it
    is safe to call while handling game events."""
    path = _side_file(data_dir, "tick.json")
    cached = _read_json(path, {})
    if refresh and time.time() - float(cached.get("checked") or 0) > TICK_CHECK_S:
        try:
            req = urllib.request.Request(TICK_URL, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                tick = _parse_tick(json.loads(resp.read(200).decode("utf-8")))
            if tick:
                cached["tick"] = tick
        except Exception:
            pass  # keep the last known tick
        cached["checked"] = time.time()
        try:
            _write_json(path, cached)
        except OSError:
            pass
    return cached.get("tick")


# ------------------------------------------------------------ work logging ---
#
# Counting follows the journal format and the approach BGS-Tally made standard:
# mission influence per system and per faction with its direction, trade by
# market bracket, bounties per faction, conflict zone wins detected from kills
# shortly after arriving at one, and murders as negative work.

CZ_WINDOW_S = 300              # kills within 5 minutes of arriving count for that zone
SPACE_CZ = (("$warzone_pointrace_low", "low"), ("$warzone_pointrace_med", "medium"),
            ("$warzone_pointrace_high", "high"))
MURDER_CRIMES = {"murder", "onfoot_murder"}
_cz: dict[str, Any] = {"space": None, "ground": None, "counted": set()}


def _jtime(ev: dict) -> float:
    """Journal timestamp as epoch seconds (falls back to now)."""
    ts = ev.get("timestamp")
    if isinstance(ts, str):
        try:
            import calendar
            return float(calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")))
        except ValueError:
            pass
    return time.time()


def _remember_system(ev: dict, data_dir: str | None) -> None:
    addr, name = ev.get("SystemAddress"), ev.get("StarSystem")
    if not addr or not name:
        return
    path = _side_file(data_dir, "addresses.json")
    seen = _read_json(path, {})
    if seen.get(str(addr)) == name:
        return
    seen.pop(str(addr), None)
    seen[str(addr)] = name
    _write_json(path, dict(list(seen.items())[-3000:]))


def _system_for(addr, data_dir: str | None) -> str | None:
    if not addr:
        return None
    return _read_json(_side_file(data_dir, "addresses.json"), {}).get(str(addr))


def _open_missions(data_dir: str | None) -> dict:
    return _read_json(_side_file(data_dir, "missions_open.json"), {})


def _save_missions(missions: dict, data_dir: str | None) -> None:
    week_ago = time.time() - 8 * 86400
    keep = {k: v for k, v in missions.items() if v.get("t", 0) > week_ago}
    _write_json(_side_file(data_dir, "missions_open.json"), dict(list(keep.items())[-300:]))


def mission_effects(ev: dict, accepted_system: str | None, here: str | None,
                    data_dir: str | None = None) -> tuple[dict[str, dict[str, int]], str | None]:
    """Signed influence per system and faction from a MissionCompleted event.

    The journal gives the size as + marks (one to five) and the direction in
    'Trend' (UpGood, UpBad, DownGood, DownBad), so a mission that lowers a
    faction shows '+' with a Down trend. Each effect names the system it lands
    in, which can differ from where the mission was handed in.
    Returns ({system: {faction: points}}, conflict type or None)."""
    out: dict[str, dict[str, int]] = {}
    conflict = None
    giver = ev.get("Faction")
    name = (ev.get("Name") or "").lower()
    for fe in ev.get("FactionEffects") or []:
        fac = fe.get("Faction")
        if not fac:
            continue
        infl = fe.get("Influence") or []
        if not infl:
            # Election and war missions carry no influence; they score conflict days.
            if fac == giver and re.search(r"election|democracy", name):
                conflict = "election"
            elif fac == giver and re.search(r"war|assault|massacre|conflict", name):
                conflict = "war"
            continue
        for i in infl:
            mag = str(i.get("Influence") or "")
            n = min(5, mag.count("+") or mag.count("-"))
            if not n:
                continue
            trend = str(i.get("Trend") or "")
            sign = -1 if ("Down" in trend or (mag.count("-") and not mag.count("+"))) else 1
            where = _system_for(i.get("SystemAddress"), data_dir) or accepted_system or here or "?"
            fx = out.setdefault(where, {})
            fx[fac] = fx.get(fac, 0) + sign * n
    return out, conflict


def _ground_cz_size(reward: int) -> str:
    return "low" if reward <= 5000 else "medium" if reward <= 38000 else "high"


def _cycle_start() -> str:
    """Start of the current Powerplay week (Thursday 07:00 UTC)."""
    now = time.time()
    t = time.gmtime(now)
    days_back = (t.tm_wday - 3) % 7
    start = now - days_back * 86400
    s = time.gmtime(start)
    import calendar
    stamp = calendar.timegm((s.tm_year, s.tm_mon, s.tm_mday, 7, 0, 0))
    if stamp > now:
        stamp -= 7 * 86400
    return time.strftime("%Y-%m-%d", time.gmtime(stamp))


def _add_merits(camp: dict, ev: dict, system: str | None) -> None:
    n = int(ev.get("MeritsGained") or 0)
    if n <= 0:
        return
    cycle = _cycle_start()
    m = camp.get("merits") or {}
    if m.get("cycle") != cycle:
        m = {"cycle": cycle, "total": 0, "by_system": {}, "power": None}
    m["total"] += n
    if ev.get("Power"):
        m["power"] = ev["Power"]
    where = system or "?"
    m["by_system"][where] = m["by_system"].get(where, 0) + n
    if len(m["by_system"]) > 50:
        m["by_system"] = dict(sorted(m["by_system"].items(), key=lambda kv: -kv[1])[:50])
    camp["merits"] = m


def merits_line(data_dir: str | None = None) -> str:
    m = load_campaign(data_dir).get("merits") or {}
    if m.get("cycle") != _cycle_start() or not m.get("total"):
        return ""
    top = sorted(m["by_system"].items(), key=lambda kv: -kv[1])[:3]
    where = ", ".join(f"{s} {n}" for s, n in top)
    return f"Merits this week{' for ' + m['power'] if m.get('power') else ''}: {m['total']} ({where})."


def _work_entries(ev: dict, system: str | None, station_faction: str | None,
                  at_carrier: bool, data_dir: str | None) -> list[dict]:
    """Turn one journal event into zero or more log entries. The first entry of
    a 'missions', 'trade', 'data', 'organic' or 'bounties' kind is the one goals
    count."""
    name = ev.get("event")
    here = system or ev.get("StarSystem")

    if name == "MissionAccepted":
        missions = _open_missions(data_dir)
        missions[str(ev.get("MissionID"))] = {"system": here, "faction": ev.get("Faction"),
                                              "name": ev.get("Name"), "t": time.time(),
                                              "station": ev.get("_station")}
        _save_missions(missions, data_dir)
        return []

    if name in ("MissionCompleted", "MissionFailed", "MissionAbandoned"):
        missions = _open_missions(data_dir)
        opened = missions.pop(str(ev.get("MissionID")), None) or {}
        _save_missions(missions, data_dir)
        accepted = opened.get("system") or here
        faction = ev.get("Faction") or opened.get("faction") or "?"
        what = ev.get("LocalisedName") or ev.get("Name") or opened.get("name") or "mission"
        if name != "MissionCompleted":
            if faction == "?":
                return []
            return [{"kind": "mission_failed", "system": accepted or "?", "faction": faction,
                     "activity": f"{'failed' if name == 'MissionFailed' else 'abandoned'} {what}",
                     "note": f"{faction} -1", "effects": {faction: -1}}]
        by_system, conflict = mission_effects(ev, accepted, here, data_dir)
        main_sys = accepted if accepted in by_system else (next(iter(by_system), None) or accepted or "?")
        def note(fx):
            return "; ".join(f"{f} {'+' if n > 0 else ''}{n}" for f, n in fx.items())
        main = {"kind": "missions", "system": main_sys, "faction": faction, "activity": what,
                "note": note(by_system.get(main_sys, {})), "effects": by_system.get(main_sys, {})}
        if conflict:
            main["conflict"] = conflict
        if opened.get("station"):
            main["station"] = opened["station"]
        out = [main]
        for s, fx in by_system.items():
            if s != main_sys:
                out.append({"kind": "mission_effects", "system": s, "faction": faction,
                            "activity": f"{what} (effect here)", "note": note(fx), "effects": fx})
        return out

    if name == "MarketSell":
        count = int(ev.get("Count") or 0)
        profit = int(ev.get("TotalSale") or (ev.get("SellPrice", 0) * count)) - int(ev.get("AvgPricePaid") or 0) * count
        goods = f"{count} {ev.get('Type_Localised') or ev.get('Type')}"
        if ev.get("BlackMarket"):
            return [{"kind": "black_market", "system": here or "?", "faction": station_faction or "?",
                     "activity": f"black market sale of {goods}", "note": f"profit {profit:,} cr",
                     "value_cr": profit}]
        return [{"kind": "trade", "system": here or "?", "faction": station_faction or "?",
                 "activity": f"sold {goods}", "note": f"profit {profit:,} cr", "value_cr": profit,
                 "bracket": ev.get("DemandBracket")}]

    if name == "MarketBuy":
        cost = int(ev.get("TotalCost") or 0)
        return [{"kind": "trade_buy", "system": here or "?", "faction": station_faction or "?",
                 "activity": f"bought {ev.get('Count')} {ev.get('Type_Localised') or ev.get('Type')}",
                 "note": f"{cost:,} cr", "value_cr": cost, "bracket": ev.get("StockBracket")}]

    if name == "RedeemVoucher":
        vtype = str(ev.get("Type") or "").lower()
        if vtype == "bounty":
            per: dict[str, int] = {}
            for f in ev.get("Factions") or []:
                if f.get("Faction") and f.get("Amount"):
                    per[f["Faction"]] = per.get(f["Faction"], 0) + int(f["Amount"])
            if not per and ev.get("Faction"):
                per[ev["Faction"]] = int(ev.get("Amount") or 0)
            total = sum(per.values()) or int(ev.get("Amount") or 0)
            entry = {"kind": "bounties", "system": here or "?", "faction": next(iter(per), "?"),
                     "activity": "redeemed bounty vouchers", "note": f"{total:,} cr", "value_cr": total,
                     "effects": per}
            if at_carrier:
                entry["carrier"] = True
                entry["note"] += " at a fleet carrier (half effect)"
            return [entry]
        if vtype == "combatbond":
            amount = int(ev.get("Amount") or 0)
            fac = ev.get("Faction") or next((f.get("Faction") for f in ev.get("Factions") or [] if f.get("Faction")), "?")
            return [{"kind": "bonds", "system": here or "?", "faction": fac, "activity": "redeemed combat bonds",
                     "note": f"{amount:,} cr", "value_cr": amount}]
        return []

    if name in ("SellExplorationData", "MultiSellExplorationData", "SellOrganicData"):
        kind = "organic" if name == "SellOrganicData" else "data"
        value = int(ev.get("TotalEarnings") or ev.get("Value") or 0)
        if not value and name == "SellOrganicData":
            value = sum(int(b.get("Value", 0)) + int(b.get("Bonus", 0)) for b in ev.get("BioData") or [])
        return [{"kind": kind, "system": here or "?", "faction": station_faction or "?",
                 "activity": f"sold {kind} data", "note": f"{value:,} cr", "value_cr": value}]

    if name == "CommitCrime" and str(ev.get("CrimeType") or "").lower() in MURDER_CRIMES and ev.get("Faction"):
        fac = ev["Faction"]
        return [{"kind": "crime", "system": here or "?", "faction": fac,
                 "activity": "murder", "note": f"{fac} -1", "effects": {fac: -1}}]

    # Conflict zone context
    if name in ("FSDJump", "Location", "CarrierJump", "SupercruiseEntry"):
        _cz["space"] = None
        if name != "SupercruiseEntry":
            _cz["ground"] = None
        return []
    if name == "SupercruiseDestinationDrop":
        t = str(ev.get("Type") or "").lower()
        size = next((s for prefix, s in SPACE_CZ if t.startswith(prefix)), None)
        _cz["space"] = {"t": _jtime(ev), "size": size, "id": f"space:{here}:{ev.get('timestamp')}"} if size else None
        return []
    if name == "ApproachSettlement":
        _cz["space"] = None
        _cz["ground"] = {"t": _jtime(ev), "name": ev.get("Name") or "settlement"}
        return []
    if name == "FactionKillBond" and ev.get("AwardingFaction"):
        now, fac = _jtime(ev), ev["AwardingFaction"]
        sp, gr = _cz["space"], _cz["ground"]
        if sp and now - sp["t"] <= CZ_WINDOW_S:
            key, where, size = sp["id"], "space", sp["size"]
        elif gr and now - gr["t"] <= CZ_WINDOW_S:
            key, where = f"ground:{here}:{gr['name']}:{fac}", "ground"
            size = _ground_cz_size(int(ev.get("Reward") or 0))
        else:
            return []
        if key in _cz["counted"]:
            return []
        _cz["counted"].add(key)
        if len(_cz["counted"]) > 200:
            _cz["counted"] = set(list(_cz["counted"])[-100:])
        return [{"kind": "cz", "system": here or "?", "faction": fac,
                 "activity": f"{size} {where} conflict zone", "note": f"for {fac}", "intensity": size,
                 "where": where}]
    return []


# ------------------------------------------- what your own journal has seen ---
#
# Stations you dock at (who owns them and which services they have), the
# Powerplay readings of systems you jump into, and when merits were earned.
# All of it comes from your own game, so the simulator can plan on it.

STATION_KEEP = 4000
PP_KEEP_PER_SYSTEM = 30
SEEN_KEEP = 600
LOGGED_EVENTS = {
    "MissionAccepted", "MissionCompleted", "MissionFailed", "MissionAbandoned", "MarketSell",
    "MarketBuy", "RedeemVoucher", "SellExplorationData", "MultiSellExplorationData",
    "SellOrganicData", "CommitCrime", "FactionKillBond", "PowerplayMeritsGained",
}


def _utc_stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _already_seen(ev: dict, data_dir: str | None) -> bool:
    """True when this exact journal line was handled before. COVAS:NEXT and
    the EDMC plugin read the same journal, so without this a commander running
    both would log every mission twice."""
    import hashlib
    key = hashlib.sha1(json.dumps(ev, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]
    path = _side_file(data_dir, "seen_events.json")
    seen = _read_json(path, [])
    if not isinstance(seen, list):
        seen = []
    if key in seen:
        return True
    seen.append(key)
    try:
        _write_json(path, seen[-SEEN_KEEP:])
    except OSError:
        pass
    return False


def _record_station(ev: dict, data_dir: str | None) -> None:
    sysname, st = ev.get("StarSystem"), ev.get("StationName")
    if not sysname or not st or ev.get("StationType") == "FleetCarrier":
        return  # carriers belong to no faction
    services = {str(s).lower() for s in ev.get("StationServices") or []}
    path = _side_file(data_dir, "stations.json")
    seen = _read_json(path, {})
    key = f"{sysname.lower()}|{st.lower()}"
    seen.pop(key, None)
    seen[key] = {
        "system": sysname, "station": st, "faction": (ev.get("StationFaction") or {}).get("Name"),
        "type": ev.get("StationType"), "market": "commodities" in services,
        "cartographics": "exploration" in services, "genomics": "vistagenomics" in services,
        "missions": "missions" in services, "time": ev.get("timestamp") or _utc_stamp(),
    }
    _write_json(path, dict(list(seen.items())[-STATION_KEEP:]))


def docked_stations(system: str, data_dir: str | None = None) -> list[dict]:
    """Stations in a system as you last saw them when docking."""
    low = (system or "").lower()
    return [s for k, s in _read_json(_side_file(data_dir, "stations.json"), {}).items()
            if k.split("|", 1)[0] == low]


def _record_powerplay(ev: dict, data_dir: str | None) -> None:
    if not ev.get("StarSystem") or not (ev.get("PowerplayState") or ev.get("ControllingPower")):
        return
    pp = system_from_journal(ev)["powerplay"]
    pp["time"] = ev.get("timestamp") or _utc_stamp()
    path = _side_file(data_dir, "pp_seen.json")
    seen = _read_json(path, {})
    key = ev["StarSystem"].lower()
    rows = seen.pop(key, {"system": ev["StarSystem"], "rows": []})
    rows["rows"] = (rows["rows"] + [pp])[-PP_KEEP_PER_SYSTEM:]
    seen[key] = rows
    _write_json(path, dict(list(seen.items())[-1500:]))
    # Share the reading with the squadron so everyone's Powerplay model learns
    # from it. Sent as an observation row marked "pp"; the minute goes in the
    # faction slot because the server keeps one row per system, faction and day.
    t = str(pp["time"])
    if pp.get("control_progress") is not None or pp.get("conflict"):
        _queue("observations", {
            "kind": "pp", "utc": t[:10] + " " + t[11:16], "pp_time": t[:20],
            "system": ev["StarSystem"], "faction": "Powerplay " + t[11:16],
            "state": pp.get("state"), "power": pp.get("controlling_power"),
            "progress": pp.get("control_progress"), "reinf": pp.get("reinforcement"),
            "under": pp.get("undermining")}, data_dir)


def powerplay_seen(system: str | None = None, data_dir: str | None = None) -> dict:
    """Your own Powerplay readings: {system_lc: {'system', 'rows': [...]}}, or one system's."""
    seen = _read_json(_side_file(data_dir, "pp_seen.json"), {})
    if system is None:
        return seen
    return seen.get(system.lower()) or {}


def merit_events(data_dir: str | None = None) -> list[list]:
    """[[utc, merits], ...] for merits you earned, oldest first."""
    return _read_json(_side_file(data_dir, "merits_log.json"), [])


def record_game_event(ev: dict, system: str | None, station_faction: str | None,
                      data_dir: str | None = None, at_carrier: bool = False,
                      station: str | None = None) -> dict | None:
    """Auto-log campaign-relevant work and advance the tracked goal.

    Returns {'done', 'count', 'finished', 'activity'} when the goal moved.
    """
    name = ev.get("event")
    if name in ("FSDJump", "Location", "CarrierJump", "Docked"):
        try:
            _remember_system(ev, data_dir)
            if name == "Docked":
                _record_station(ev, data_dir)
            else:
                _record_powerplay(ev, data_dir)
        except OSError:
            pass
        if name != "Docked":
            live = _live()
            try:
                if live:  # a verified reading for the territory map
                    live.record_journal(ev, data_dir)
            except Exception:
                pass  # the map is extra; never let it break event handling
    if name in LOGGED_EVENTS and _already_seen(ev, data_dir):
        return None
    if name == "PowerplayMeritsGained":
        camp = load_campaign(data_dir)
        _add_merits(camp, ev, system)
        save_campaign(camp, data_dir)
        try:
            log = merit_events(data_dir)
            log.append([ev.get("timestamp") or _utc_stamp(), int(ev.get("MeritsGained") or 0)])
            _write_json(_side_file(data_dir, "merits_log.json"), log[-3000:])
        except (OSError, ValueError):
            pass
        return None
    if name == "MissionAccepted" and station:
        ev = dict(ev, _station=station)
    entries = _work_entries(ev, system, station_faction, at_carrier, data_dir)
    if not entries:
        return None
    camp = load_campaign(data_dir)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    tick = current_tick(data_dir)
    for e in entries:
        e.update({"id": uuid.uuid4().hex, "time": stamp, "auto": True})
        if tick:
            e["tick"] = tick
        camp.setdefault("log", []).append(e)
    camp["log"] = camp["log"][-500:]

    moved = None
    first = entries[0]
    activity = first["kind"] if first["kind"] in GOAL_ACTIVITIES else None
    g = camp.get("goal_run")
    if activity and g and g["activity"] == activity and g["done"] < g["count"]:
        faction = first.get("faction") or ""
        ok_faction = not g.get("faction") or g["faction"].lower() in faction.lower() \
            or g["faction"] in (first.get("effects") or {})
        ok_system = not g.get("system") or first.get("system", "").lower() == g["system"].lower()
        if ok_faction and ok_system:
            g["done"] += 1
            moved = {"done": g["done"], "count": g["count"], "activity": activity,
                     "finished": g["done"] >= g["count"]}
    save_campaign(camp, data_dir)
    for e in entries:
        _queue("work", e, data_dir)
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
