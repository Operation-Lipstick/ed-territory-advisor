"""Active missions: what you carry now, what each one needs, and where to get it.

Reads the game's journal (MissionAccepted, the Missions list at login,
CargoDepot progress, completions, failures and abandons) plus Cargo.json and
the newest Loadout, so it knows the ship's pad size, cargo space and what is
already in the hold.

For a mission that needs goods you have to find (Collect, Mining, or a wing
delivery still short), it asks Ardent Insight (EDDN market data) for the
nearest markets that sell the commodity and ranks them by the whole trip: you
to the market, the market to the mission's station, the station's distance
from its star, how many runs your hold needs, the price, how old the market
reading is, and the threat and campaign standing of the market's system.
Each mission comes with its legs, ready to plot one at a time (the game
takes one destination at a time).

Market data comes from players' uploads, so stock and prices can be days or
weeks old; the age is shown on every market.
"""
from __future__ import annotations

import calendar
import glob
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import ed_territory_core as core

ARDENT = "https://api.ardent-insight.com/v2"
SEARCH_LY = 100                 # how far around you (and the destination) to look for markets
CACHE_TTL = 15 * 60             # seconds a market lookup is reused
MAX_SOURCES = 8
MAX_ACTIVE = 40
MAX_LEFT_S = 60 * 86400       # a longer time left than this is not a real deadline
JOURNAL_DAYS = 9                # missions last at most about a week
STALE_DAYS = 14                 # market readings older than this are marked stale
ENEMY_THREAT = 10              # threat from "low" up: something known against you there
SAFE_NAME = re.compile(r"^[A-Za-z0-9 '\-.+()\[\]]{1,64}$")

LARGE = {"anaconda", "belugaliner", "cutter", "federation_corvette", "type7", "type9", "type9_military",
         "orca", "panthermkii"}
SMALL = {"sidewinder", "eagle", "hauler", "adder", "empire_eagle", "viper", "viper_mkiv", "cobramkiii",
         "cobramkiv", "cobramkv", "dolphin", "diamondback", "diamondbackxl", "empire_courier", "vulture"}

# Mission name stems to a kind. Order matters: the first match wins.
KINDS = [
    ("collect", "source"), ("mining", "source"), ("delivery", "deliver"), ("courier", "courier"),
    ("salvage", "salvage"), ("passenger", "passenger"), ("sightseeing", "passenger"),
    ("longdistanceexpedition", "passenger"), ("massacre", "combat"), ("assassinat", "combat"),
    ("disable", "combat"), ("onfoot", "onfoot"), ("altruism", "donate"), ("rescue", "rescue"),
    ("scan", "scan"), ("piracy", "combat"), ("smuggle", "deliver"),
]

# The mission board's own tabs. Thargoid work is matched first (Mission_TW_...), then
# on-foot infiltration, then the rest by name stem, then by kind.
CATEGORIES = ["combat", "transportation", "freelance", "infiltration", "support", "thargoid"]
CAT_STEMS = [
    ("thargoid", "thargoid"), ("missiontw", "thargoid"), ("tw_", "thargoid"),
    ("onfootmassacre", "combat"), ("onfootassassinat", "combat"), ("onfootkill", "combat"),
    ("onfootreboot", "support"), ("onfootreactivat", "support"), ("reboot", "support"),
    ("onfoot", "infiltration"), ("hack", "infiltration"), ("heist", "infiltration"),
    ("theft", "infiltration"), ("sabotage", "infiltration"), ("covert", "infiltration"),
    ("smuggle", "transportation"), ("mining", "freelance"),
]
KIND_CAT = {"source": "transportation", "deliver": "transportation", "courier": "transportation",
            "salvage": "freelance", "passenger": "transportation", "combat": "combat",
            "onfoot": "infiltration", "donate": "support", "rescue": "support", "scan": "freelance",
            "other": "freelance"}


def _category(name: Any, kind: str) -> str:
    raw = str(name or "").lower()
    n = _norm(raw)
    for stem, cat in CAT_STEMS:
        if (stem in raw) if "_" in stem else (stem in n):
            return cat
    return KIND_CAT.get(kind, "freelance")
KIND_TEXT = {
    "source": "Buy (or mine) the goods and bring them in",
    "deliver": "Carry the cargo you were given to the destination",
    "courier": "Fly the data to the destination",
    "salvage": "Find the salvage and bring it in",
    "passenger": "Fly the passengers to the destination",
    "combat": "Combat",
    "onfoot": "On-foot mission",
    "donate": "Donate credits at the mission giver",
    "rescue": "Rescue",
    "scan": "Scan",
    "other": "Mission",
}


def _norm(s: Any) -> str:
    return "".join(c for c in str(s or "").lower() if c.isalnum())


def _clean(v: Any, n: int = 80) -> str:
    if not isinstance(v, str):
        return ""
    return "".join(c for c in v if c.isprintable() and c not in "<>")[:n].strip()


def _kind(name: str) -> str:
    n = _norm(name)
    for stem, kind in KINDS:
        if stem in n:
            return kind
    return "other"


def _ts(s: Any) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return 0.0


def _commodity_key(sym: Any) -> str:
    """'$AgronomicTreatment_Name;' -> 'agronomictreatment' (the market symbol)."""
    s = str(sym or "")
    if s.startswith("$"):
        s = s[1:]
    s = s.split(";")[0]
    if s.lower().endswith("_name"):   # Market.json writes '$indium_name;', missions '$Indium_Name;'
        s = s[:-5]
    return _norm(s)


# ------------------------------------------------------------- journal ---

PLACE_EVENTS = ("Location", "FSDJump", "CarrierJump", "Docked", "Undocked", "ApproachBody", "LeaveBody",
                "Touchdown", "ApproachSettlement")


def _track_place(place: dict, ev: dict) -> None:
    """Keep where you are (system, body, station or settlement) as the journal moves you.

    The journal never names where a mission came from, so the place at the
    moment of MissionAccepted is the best record of it.
    """
    name = ev.get("event")
    if name in ("FSDJump", "CarrierJump", "Location"):
        if ev.get("StarSystem"):
            place["system"] = str(ev["StarSystem"])
        body = ev.get("Body") if name != "FSDJump" else None
        if body != place.get("body"):
            place["settlement"] = None
        place["body"] = str(body) if body and ev.get("BodyType") != "Star" else None
        place["station"] = str(ev["StationName"]) if ev.get("Docked") and ev.get("StationName") else None
    elif name == "Docked":
        if ev.get("StarSystem"):
            place["system"] = str(ev["StarSystem"])
        place["station"] = str(ev.get("StationName") or "") or None
    elif name == "Undocked":
        place["station"] = None
    elif name in ("ApproachBody", "Touchdown"):
        if ev.get("StarSystem"):
            place["system"] = str(ev["StarSystem"])
        if ev.get("Body") and ev.get("Body") != place.get("body"):
            place["body"], place["settlement"] = str(ev["Body"]), None
    elif name == "ApproachSettlement":
        place["settlement"] = str(ev.get("Name_Localised") or ev.get("Name") or "") or None
        if ev.get("BodyName"):
            place["body"] = str(ev["BodyName"])
    elif name == "LeaveBody":
        place["body"] = place["settlement"] = None


def _place_text(p: dict | None) -> str | None:
    """'Station, System', 'Settlement on Body, System', 'Body, System' or 'System'."""
    if not p or not p.get("system"):
        return None
    sysname = _clean(p["system"], 64)
    if p.get("station"):
        return f"{_clean(p['station'], 80)}, {sysname}"
    if p.get("settlement") and p.get("body"):
        return f"{_clean(p['settlement'], 80)} on {_clean(p['body'], 80)}, {sysname}"
    if p.get("body"):
        return f"{_clean(p['body'], 80)}, {sysname}"
    return sysname


def _journal_lines(jdir: str, days: int = JOURNAL_DAYS) -> list[str]:
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime)
    cutoff = time.time() - days * 86400
    want = ('"event":"MissionAccepted"', '"event":"MissionCompleted"', '"event":"MissionFailed"',
            '"event":"MissionAbandoned"', '"event":"MissionRedirected"', '"event":"Missions"',
            '"event":"CargoDepot"', '"event":"Commander"', '"event":"LoadGame"') + tuple(f'"event":"{n}"' for n in PLACE_EVENTS)
    out = []
    for path in files:
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                out.extend(line for line in fh if any(w in line for w in want))
        except OSError:
            continue
    return out


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def ship_name(code: Any) -> str | None:
    """'anaconda_mkii' -> 'Anaconda Mk II', 'type9_military' -> 'Type9 Military'."""
    c = str(code or "").strip()
    if not c:
        return None
    m = re.match(r"^(.*?)[ _]?mk[ _]?(i{1,3}|iv|v)$", c, re.I)
    base, mk = (m.group(1), m.group(2).upper()) if m else (c, "")
    words = [w.capitalize() for w in re.split(r"[_ ]+", base) if w]
    return _clean(" ".join(words) + (f" Mk {mk}" if mk else ""), 40) or None


PAD_NAMES = ("Small", "Medium", "Large")


def pad_name(p) -> str:
    """Landing pad size 1, 2 or 3 as a word: Small, Medium, Large ("?" when unknown)."""
    try:
        return PAD_NAMES[max(1, min(3, int(p))) - 1]
    except (TypeError, ValueError):
        return "?"


def ship(jdir: str | None = None) -> dict:
    """Pad size, cargo space and jump range from the newest Loadout."""
    try:
        ev = core.last_event({"Loadout"}, max_files=8) or {}
    except Exception:
        ev = {}
    model = str(ev.get("Ship") or "").lower()
    # Newer hulls add a suffix (anaconda_mkii and so on), so match the start.
    big = any(model == s or model.startswith(s + "_") or model.startswith(s + "mk") for s in LARGE)
    small = model in SMALL
    pad = 3 if big else 1 if small else 2 if model else 3
    try:
        jump = float(ev.get("MaxJumpRange") or 0) or None
    except (TypeError, ValueError):
        jump = None
    try:
        cap = int(ev.get("CargoCapacity") or 0)
    except (TypeError, ValueError):
        cap = 0
    return {"model": _clean(ev.get("Ship_Localised"), 40) or ship_name(ev.get("Ship")), "pad": pad,
            "pad_text": pad_name(pad), "cargo": cap, "jump": round(jump, 1) if jump else None,
            "known": bool(model)}


def hold(jdir: str | None = None) -> dict[str, int]:
    """Commodity key -> units in the ship's hold now, from Cargo.json."""
    d = _read_json(os.path.join(jdir or core.journal_dir(), "Cargo.json")) or {}
    out: dict[str, int] = {}
    if d.get("Vessel", "Ship") != "Ship":
        return out
    for it in d.get("Inventory") or []:
        if isinstance(it, dict):
            k = _commodity_key(it.get("Name"))
            try:
                out[k] = out.get(k, 0) + int(it.get("Count") or 0)
            except (TypeError, ValueError):
                pass
    return out


BUILD_DAYS = 120          # how far back the journal is read for construction sites


def _station_label(name: Any, localised: Any = None) -> str:
    """'$EXT_PANEL_ColonisationShip; Whitford Gateway' -> 'Colonisation ship: Whitford Gateway'."""
    n = str(localised or name or "").strip()
    if n.startswith("$EXT_PANEL_ColonisationShip"):
        return "Colonisation ship: " + n.split(";", 1)[-1].strip()
    return n


def _is_site(name: str, stype: str) -> bool:
    """A colony ship or a construction site (orbital or planetary), not a finished station."""
    n = str(name or "")
    return (n.startswith("Colonisation ship:") or "Construction Site" in n or "ConstructionDepot" in str(stype or "")
            or n.startswith("$EXT_PANEL_ColonisationShip"))


_CLAIMS: dict = {}


def _claimers(jdir: str) -> dict[str, str]:
    """System -> the commander whose claim on it is newest, from every journal (claims are older than the build
    window). Each file is read once per change."""
    best: dict[str, tuple] = {}
    for path in glob.glob(os.path.join(jdir, "Journal.*.log")):
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        hit = _CLAIMS.get(path)
        if not hit or hit[0] != mt:
            found, cmdr = [], None
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if '"event":"LoadGame"' in line or '"event":"Commander"' in line:
                            try:
                                ev = json.loads(line)
                                cmdr = _clean(ev.get("Commander") or ev.get("Name"), 60) or cmdr
                            except ValueError:
                                pass
                        elif '"event":"ColonisationSystemClaim"' in line:
                            try:
                                ev = json.loads(line)
                                found.append((_ts(ev.get("timestamp")), _norm(ev.get("StarSystem")), cmdr))
                            except ValueError:
                                pass
            except OSError:
                continue
            hit = _CLAIMS[path] = (mt, found)
        for t, sysn, cmdr in hit[1]:
            if cmdr and t >= best.get(sysn, (0, None))[0]:
                best[sysn] = (t, cmdr)
    return {k: v[1] for k, v in best.items()}


# -- the player's own changes to the list: builds they hid, and builds the journal cannot show yet --

def _build_name(station: Any) -> str:
    """'Orbital Construction Site: Penrose Gateway' and 'Penrose Gateway' are the same place."""
    return _norm(str(station or "").split(":", 1)[-1])


DATA_DIR: str | None = None      # set by the dashboard, for callers that have no data folder to pass (market tags)


def _local_builds(data_dir: str | None) -> dict:
    d = _read_json(core._side_file(data_dir or DATA_DIR, "builds_local.json"))
    d = d if isinstance(d, dict) else {}
    return {"hidden": [str(x) for x in d.get("hidden") or []], "added": [x for x in d.get("added") or [] if isinstance(x, dict)]}


def _save_local_builds(data_dir: str | None, d: dict) -> None:
    path = core._side_file(data_dir or DATA_DIR, "builds_local.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=1)
    os.replace(path + ".tmp", path)


def hide_build(market_id: Any, hide: bool, data_dir: str | None = None) -> dict:
    """Takes a build off the list, or puts it back."""
    d, k = _local_builds(data_dir), str(market_id)[:24]
    d["hidden"] = [x for x in d["hidden"] if x != k] + ([k] if hide else [])
    _save_local_builds(data_dir, d)
    return {"ok": True}


def add_build(station: str, system: str, needs: dict[str, int], owner: str | None = None, data_dir: str | None = None,
              at: str | None = None) -> dict:
    """Notes a site the journal cannot show yet: the game writes a site's list only once a commander docks there.
    needs: commodity name as the game shows it -> tonnes. The journal's own reading replaces it."""
    import zlib
    import ed_territory_market as market
    keys = {_norm(v.get("name")): k for k, v in market.names().items()}
    rows = []
    for name, need in needs.items():
        k = keys.get(_norm(name)) or _commodity_key(name)
        rows.append({"key": k, "name": _clean(name, 60), "need": int(need)})
    d = _local_builds(data_dir)
    new = {"market_id": -(zlib.crc32(f"{_norm(system)}|{_build_name(station)}".encode()) or 1), "station": _clean(station, 120),
           "system": _clean(system, 80), "owner": owner, "commodities": rows,
           "read_at": at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    d["added"] = [x for x in d["added"] if x.get("market_id") != new["market_id"]] + [new]
    _save_local_builds(data_dir, d)
    return new


def builds(jdir: str | None = None, now: float | None = None, data_dir: str | None = None) -> dict:
    """Construction sites (colony ships, orbital and surface construction sites) from the journal: for each, every
    commodity with the amount needed, delivered, still to bring, in your hold and the percentage, and the build's
    total. The game's ColonisationConstructionDepot event (written while docked at a site and on its market screen)
    carries the whole list; the newest one per site wins. Progress is delivered tonnes over needed tonnes, the same
    figure the game shows.
    Only builds to work on are listed, one entry per site. Left out: finished and failed ones, sites in systems whose
    claim was released, other people's sites you only docked at (no claim of yours, nothing delivered) and the ones
    the player hid (returned apart, in "hidden"). Sites the player added by hand stay until the journal has them."""
    jdir = jdir or core.journal_dir()
    now = now or time.time()
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime)
    cutoff = now - BUILD_DAYS * 86400
    last: dict[int, dict] = {}
    where: dict[int, dict] = {}
    gave: dict[int, dict[str, int]] = {}
    gave_by: dict[int, dict] = {}    # market id -> commander -> tonnes delivered
    released: dict[str, float] = {}
    claimed: dict[str, float] = {}
    docks: list[tuple] = []          # (time, system, market id, station, type) for every dock, to see a colony ship replaced
    for path in files:
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        cmdr = None
        with fh:
            for line in fh:
                if '"event":"Colonisation' not in line and '"event":"Docked"' not in line and '"event":"LoadGame"' not in line \
                        and '"event":"Commander"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                e = ev.get("event")
                if e in ("LoadGame", "Commander"):
                    cmdr = _clean(ev.get("Commander") or ev.get("Name"), 60) or cmdr
                elif e == "Docked" and ev.get("MarketID"):
                    docks.append((_ts(ev.get("timestamp")), _norm(ev.get("StarSystem")), int(ev["MarketID"]),
                                  _station_label(ev.get("StationName"), ev.get("StationName_Localised")),
                                  str(ev.get("StationType") or "")))
                    where[int(ev["MarketID"])] = {"station": _clean(_station_label(ev.get("StationName"), ev.get("StationName_Localised")), 120),
                                                  "system": _clean(ev.get("StarSystem"), 80), "type": _clean(ev.get("StationType"), 40)}
                elif e == "ColonisationConstructionDepot" and ev.get("MarketID"):
                    # Both commanders' games write here; the newest by time wins, not by file order
                    ev["_cmdr"] = cmdr
                    old = last.get(int(ev["MarketID"]))
                    if old is None or _ts(ev.get("timestamp")) >= _ts(old.get("timestamp")):
                        last[int(ev["MarketID"])] = ev
                elif e == "ColonisationContribution" and ev.get("MarketID"):
                    g = gave.setdefault(int(ev["MarketID"]), {})
                    gb = gave_by.setdefault(int(ev["MarketID"]), {})
                    for c in ev.get("Contributions") or []:
                        if isinstance(c, dict):
                            k = _commodity_key(c.get("Name"))
                            try:
                                g[k] = g.get(k, 0) + int(c.get("Amount") or 0)
                                gb[cmdr] = gb.get(cmdr, 0) + int(c.get("Amount") or 0)
                            except (TypeError, ValueError):
                                pass
                elif e == "ColonisationSystemClaimRelease":
                    released[_norm(ev.get("StarSystem"))] = _ts(ev.get("timestamp"))
                elif e == "ColonisationSystemClaim":
                    claimed[_norm(ev.get("StarSystem"))] = _ts(ev.get("timestamp"))
    held = hold(jdir)
    owners = _claimers(jdir)
    out = []
    finished: set[tuple] = {(dsys, _norm(dname)) for _, dsys, _, dname, dtype in docks if not _is_site(dname, dtype)}
    for mid, ev in last.items():
        w = where.get(mid, {})
        sysn = _norm(w.get("system"))
        if sysn and released.get(sysn, 0) > claimed.get(sysn, 0):
            continue
        rows = []
        for r in ev.get("ResourcesRequired") or []:
            if not isinstance(r, dict):
                continue
            try:
                need, got = int(r.get("RequiredAmount") or 0), int(r.get("ProvidedAmount") or 0)
            except (TypeError, ValueError):
                continue
            if need <= 0:
                continue
            k = _commodity_key(r.get("Name"))
            rows.append({"name": _clean(r.get("Name_Localised") or k, 60), "key": k, "need": need, "done": min(got, need),
                         "left": max(0, need - got), "pct": round(100.0 * min(got, need) / need, 1),
                         "in_hold": held.get(k, 0), "price": r.get("Payment"), "yours": gave.get(mid, {}).get(k, 0)})
        if not rows:
            continue
        need = sum(r["need"] for r in rows)
        done = sum(r["done"] for r in rows)
        rows.sort(key=lambda r: (r["left"] == 0, -r["left"]))
        t = _ts(ev.get("timestamp"))
        complete, became = bool(ev.get("ConstructionComplete")), None
        if not complete and str(w.get("station") or "").startswith("Colonisation ship:"):
            # When the colony ship finishes, the game swaps it for the new port under a new market id and writes no
            # final status for the ship. A later dock in that system at a finished station means it is done.
            for dt, dsys, dmid, dname, dtype in docks:
                if dt > (t or 0) and dsys == sysn and dmid != mid and not _is_site(dname, dtype):
                    complete, became = True, _clean(dname, 120)
                    break
        elif not complete:
            # A construction site becomes the finished station of the same name.
            for dt, dsys, dmid, dname, dtype in docks:
                if dt > (t or 0) and dsys == sysn and not _is_site(dname, dtype) and _norm(dname) == _build_name(w.get("station")):
                    complete, became = True, _clean(dname, 120)
                    break
        if complete or ev.get("ConstructionFailed"):
            finished.add((sysn, _build_name(w.get("station"))))
            continue
        if sysn not in owners and not gave_by.get(mid):
            continue
        out.append({"market_id": mid, "station": w.get("station") or f"Construction site {mid}", "system": w.get("system"),
                    "type": w.get("type"), "need": need, "done": done, "left": need - done,
                    "pct": round(100.0 * done / need, 2) if need else 0.0,
                    "game_pct": round(100.0 * float(ev.get("ConstructionProgress") or 0), 2),
                    "complete": complete, "became": became, "failed": bool(ev.get("ConstructionFailed")),
                    "read_at": ev.get("timestamp"), "age_h": round((now - t) / 3600, 1) if t else None,
                    "read_by": ev.get("_cmdr"), "commodities": rows,
                    "owner": owners.get(sysn) or max((gave_by.get(mid) or {None: 0}).items(), key=lambda x: x[1])[0]
                             or ev.get("_cmdr"),
                    "goods_done": sum(1 for r in rows if r["left"] == 0)})
    local = _local_builds(data_dir)
    have = {(_norm(b["system"]), _build_name(b["station"])) for b in out} | finished
    for a in local["added"]:
        if (_norm(a.get("system")), _build_name(a.get("station"))) in have:
            continue
        rows = [{"name": r["name"], "key": r["key"], "need": r["need"], "done": 0, "left": r["need"], "pct": 0.0,
                 "in_hold": held.get(r["key"], 0), "price": None, "yours": 0} for r in a.get("commodities") or []]
        rows.sort(key=lambda r: -r["left"])
        need, t = sum(r["need"] for r in rows), _ts(a.get("read_at"))
        out.append({"market_id": a["market_id"], "station": a["station"], "system": a["system"], "type": None, "need": need,
                    "done": 0, "left": need, "pct": 0.0, "game_pct": 0.0, "complete": False, "became": None, "failed": False,
                    "read_at": a.get("read_at"), "age_h": round((now - t) / 3600, 1) if t else None, "read_by": None,
                    "by_hand": True, "commodities": rows, "owner": a.get("owner"), "goods_done": 0})
    # one entry per site: the newest reading wins
    seen: dict[tuple, dict] = {}
    for b in sorted(out, key=lambda b: -(_ts(b["read_at"]) or 0)):
        seen.setdefault((_norm(b["system"]), _build_name(b["station"])), b)
    out = list(seen.values())
    hidden = [{"market_id": b["market_id"], "station": b["station"], "system": b["system"]}
              for b in out if str(b["market_id"]) in local["hidden"]]
    out = [b for b in out if str(b["market_id"]) not in local["hidden"]]
    return {"builds": out, "hidden": hidden, "in_hold": sum(held.values()),
            "note": "From the newest construction status in your journal: it updates each time you dock at a site or "
                    "open its market, so dock or reopen it to refresh. Delivered counts everyone's deliveries."}


def active(jdir: str | None = None, now: float | None = None) -> list[dict]:
    """Missions you carry now, oldest first, from the journal."""
    jdir = jdir or core.journal_dir()
    now = now or time.time()
    # Two commanders can play from this PC and share the journal folder: each has their own missions, place and
    # login list, or one's login would drop the other's missions.
    missions: dict[tuple, dict] = {}
    logins: dict[Any, tuple] = {}
    places: dict[Any, dict] = {}
    cmdr = None
    for line in _journal_lines(jdir):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        name = ev.get("event")
        if name in ("Commander", "LoadGame"):
            cmdr = _clean(ev.get("Commander") or ev.get("Name"), 60) or cmdr
            continue
        place = places.setdefault(cmdr, {"system": None, "body": None, "station": None, "settlement": None})
        mid = (cmdr, str(ev.get("MissionID"))) if ev.get("MissionID") else None
        if name in PLACE_EVENTS:
            _track_place(place, ev)
        elif name == "MissionAccepted" and mid:
            missions[mid] = {"id": mid[1], "cmdr": cmdr, "accepted": ev.get("timestamp"), "ev": ev, "delivered": 0, "collected": 0,
                             "total": None, "from": dict(place) if place["system"] else None}
        elif name in ("MissionCompleted", "MissionFailed", "MissionAbandoned") and mid:
            missions.pop(mid, None)
        elif name == "MissionRedirected" and mid in missions:
            e = missions[mid]["ev"]
            e["DestinationSystem"] = ev.get("NewDestinationSystem") or e.get("DestinationSystem")
            e["DestinationStation"] = ev.get("NewDestinationStation") or e.get("DestinationStation")
        elif name == "CargoDepot" and mid in missions:
            m = missions[mid]
            for k_src, k_dst in (("ItemsDelivered", "delivered"), ("ItemsCollected", "collected"),
                                 ("TotalItemsToDeliver", "total")):
                try:
                    if ev.get(k_src) is not None:
                        m[k_dst] = int(ev[k_src])
                except (TypeError, ValueError):
                    pass
        elif name == "Missions":
            on = [a for a in ev.get("Active") or [] if isinstance(a, dict) and a.get("MissionID")]
            logins[cmdr] = ({str(a["MissionID"]) for a in on}, _ts(ev.get("timestamp")))
            for a in on:
                if "Colonisation" in str(a.get("Name") or ""):
                    continue        # "Construct primary port": the build itself is in the Builds list
                k = (cmdr, str(a["MissionID"]))
                if k not in missions:
                    missions[k] = {"id": k[1], "cmdr": cmdr, "accepted": None, "delivered": 0, "collected": 0, "total": None,
                                   "ev": {"Name": a.get("Name"), "LocalisedName": a.get("Name_Localised"), "_expires_in": a.get("Expires"),
                                          "_login": ev.get("timestamp")}}
    # The login list is the game's own word: drop what it did not carry then, unless accepted after that login.
    for k in list(missions):
        carried, login_t = logins.get(k[0], (None, 0.0))
        acc = _ts(missions[k].get("accepted"))
        if carried is not None and k[1] not in carried and (acc or 0) < login_t:
            missions.pop(k)
    several = len({k[0] for k in missions}) > 1
    carry = hold(jdir)
    out = []
    for m in missions.values():
        e = m["ev"]
        exp = _ts(e.get("Expiry"))
        if not exp and e.get("_expires_in") is not None:
            exp = _ts(e.get("_login")) + float(e.get("_expires_in") or 0)
        if exp and exp < now:
            continue
        kind = _kind(e.get("Name"))
        ckey = _commodity_key(e.get("Commodity")) if e.get("Commodity") else ""
        try:
            count = int(e.get("Count") or 0)
        except (TypeError, ValueError):
            count = 0
        total = m["total"] or count
        delivered = m["delivered"]
        in_hold = carry.get(ckey, 0) if ckey else 0
        need = max(0, total - delivered - (in_hold if kind in ("source", "deliver") else 0)) if total else 0
        title = _clean(e.get("LocalisedName") or str(e.get("Name") or "").replace("_name", "")
                       .replace("Mission_", "").replace("MISSION_", "").replace("_", " "), 100)
        out.append({
            "id": m["id"], "cmdr": m["cmdr"] if several else None, "title": title or "Mission", "kind": kind, "what": KIND_TEXT[kind],
            "category": _category(e.get("Name"), kind),
            "faction": _clean(e.get("Faction")), "target_faction": _clean(e.get("TargetFaction")),
            "commodity": _clean(e.get("Commodity_Localised")) or None, "commodity_key": ckey or None,
            "count": total or None, "delivered": delivered, "in_hold": in_hold, "need": need,
            "dest_system": _clean(e.get("DestinationSystem"), 64) or None,
            "dest_station": _clean(e.get("DestinationStation"), 80) or None,
            "expires": e.get("Expiry") or None, "left_s": int(exp - now) if exp else None,
            "reward": e.get("Reward"), "wing": bool(e.get("Wing")),
            "influence": _clean(e.get("Influence"), 8), "reputation": _clean(e.get("Reputation"), 8),
            "kills": e.get("KillCount"), "passengers": e.get("PassengerCount"),
            "accepted": m.get("accepted"), "partial": not e.get("Faction"),
            "from_system": _clean((m.get("from") or {}).get("system"), 64) or None,
            "from_body": _clean((m.get("from") or {}).get("body"), 80) or None,
            "from_station": _clean((m.get("from") or {}).get("station")
                                   or (m.get("from") or {}).get("settlement"), 80) or None,
            "from_place": _place_text(m.get("from")),
        })
    out.sort(key=lambda r: (r["left_s"] is None, r["left_s"] or 0))
    return out[:MAX_ACTIVE]


# -------------------------------------------------------------- markets ---

def _cache_path(data_dir: str | None) -> str:
    return core._side_file(data_dir, "market_cache.json")


def _http_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": core.USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(8_000_000).decode("utf-8"))


def _cached(data_dir: str | None, key: str, fetch) -> Any:
    path = _cache_path(data_dir)
    cache = _read_json(path) or {}
    hit = cache.get(key)
    if isinstance(hit, dict) and time.time() - hit.get("t", 0) < CACHE_TTL:
        return hit["v"]
    v = fetch()
    cache = {k: c for k, c in cache.items() if isinstance(c, dict) and time.time() - c.get("t", 0) < CACHE_TTL}
    cache[key] = {"t": time.time(), "v": v}
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
    except OSError:
        pass
    return v


ARDENT_REST = 600               # s to leave Ardent's commodity search alone after a server error
_ardent_down_until = 0.0


def ardent_search(fetch) -> Any:
    """One Ardent commodity search. After a server error the next ones fail at once for a while, so a page of
    missions goes straight to Spansh instead of waiting up to 7 s for each error (it was down 12-21 and 12-22)."""
    global _ardent_down_until
    if time.time() < _ardent_down_until:
        raise OSError("Ardent's market search is down")
    try:
        return fetch()
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            _ardent_down_until = time.time() + ARDENT_REST
        raise


def sellers_near(system: str, commodity_key: str, data_dir: str | None = None, ly: int = SEARCH_LY) -> list[dict]:
    """Markets selling the commodity within ly of a system: Ardent Insight, or Spansh when Ardent fails."""
    if not system or not commodity_key:
        return []
    url = (f"{ARDENT}/system/name/{urllib.parse.quote(system)}/commodity/name/"
           f"{urllib.parse.quote(commodity_key)}/nearby/exports?maxDistance={int(ly)}")

    def fetch():
        try:
            return ardent_search(lambda: _http_json(url))
        except Exception:
            import ed_territory_market as market
            return market._spansh_nearby("exports", system, commodity_key, ly)
    got = _cached(data_dir, f"sell|{system.lower()}|{commodity_key}|{ly}", fetch)
    return got if isinstance(got, list) else []


def system_pos(name: str, data_dir: str | None = None) -> tuple | None:
    """A system's position: the map data first, then Ardent."""
    if not name:
        return None
    try:
        import ed_territory_live as live
        if os.path.exists(live.db_path(data_dir)):
            conn = live.connect(data_dir)
            try:
                p = conn.execute("SELECT x, y, z FROM systems WHERE name_lc = ?", (name.lower(),)).fetchone()
            finally:
                conn.close()
            if p and p[0] is not None:
                return tuple(float(v) for v in p)
    except Exception:
        pass
    try:
        d = _cached(data_dir, f"sys|{name.lower()}",
                    lambda: _http_json(f"{ARDENT}/system/name/{urllib.parse.quote(name)}"))
        if isinstance(d, dict) and d.get("systemX") is not None:
            return (float(d["systemX"]), float(d["systemY"]), float(d["systemZ"]))
    except Exception:
        pass
    return None


def _sc_minutes(ls: Any) -> float:
    """Rough supercruise time to a station this far from the star."""
    try:
        ls = float(ls or 0)
    except (TypeError, ValueError):
        ls = 0.0
    return 0.5 + math.sqrt(max(0.0, ls)) / 40.0


def _jumps(ly: float, jump: float) -> int:
    return 0 if ly < 0.05 else max(1, math.ceil(ly / max(jump, 5.0)))


def _alignment(systems: list[str], data_dir: str | None) -> dict:
    """Campaign view of each market's system: our faction there, the target
    in control, and the route threat."""
    out = {s: {"notes": [], "penalty": 0.0, "threat": None, "enemy": []} for s in systems}
    try:
        camp = core.load_campaign(data_dir)
    except Exception:
        camp = {}
    ours = str(camp.get("our_faction") or "").lower()
    target = str(camp.get("target_faction") or "").lower()
    try:
        import ed_territory_live as live
        if os.path.exists(live.db_path(data_dir)):
            conn = live.connect(data_dir)
            try:
                for s in systems:
                    rows = conn.execute("SELECT faction, influence FROM presence WHERE system_lc = ? "
                                        "ORDER BY influence DESC", (s.lower(),)).fetchall()
                    names = [str(f or "") for f, _ in rows]
                    if not names:
                        continue
                    ctrl = names[0].lower()
                    if target and ctrl == target:
                        out[s]["notes"].append(f"Controlled by {names[0]}, the campaign target: its markets earn it trade influence.")
                        out[s]["penalty"] += 6.0
                        out[s]["enemy"].append(f"controlled by {names[0]}, the campaign target")
                    if ours and ours in (n.lower() for n in names):
                        out[s]["notes"].append(f"{camp.get('our_faction')} is here: buying at its stations helps it a little.")
                        out[s]["penalty"] -= 1.0
            finally:
                conn.close()
    except Exception:
        pass
    try:
        import ed_territory_route as troute
        th = troute.threat_of(systems, data_dir)
        for s, t in th.items():
            out[s]["threat"] = t
            out[s]["penalty"] += float(t.get("threat") or 0) / 10.0
            if float(t.get("threat") or 0) >= ENEMY_THREAT:
                out[s]["enemy"].extend(str(w) for w in (t.get("why") or [])[:3])
    except Exception:
        pass
    return out


def sources(m: dict, here: dict | None, data_dir: str | None = None, sh: dict | None = None) -> dict:
    """Ranked markets for one mission that needs goods."""
    sh = sh or ship()
    key = m.get("commodity_key")
    if not key:
        return {"rows": [], "note": "This mission does not name a commodity."}
    need = m.get("need") or 0
    dest = m.get("dest_system")
    pos = (here["x"], here["y"], here["z"]) if here and all(isinstance(here.get(k), (int, float)) for k in "xyz") else None
    dpos = system_pos(dest, data_dir) if dest else None
    found: dict[Any, dict] = {}
    errs = []
    for origin in [o for o in ((here or {}).get("name"), dest) if o]:
        if origin == dest and pos and dpos and math.dist(pos, dpos) < SEARCH_LY / 2 and found:
            continue
        try:
            for r in sellers_near(origin, key, data_dir):
                if isinstance(r, dict) and r.get("marketId") is not None:
                    found[r["marketId"]] = r
        except Exception as e:
            errs.append(f"{origin}: {e}")
    if not found:
        msg = "No market data could be fetched." if errs else f"No market within {SEARCH_LY} ly sells {m.get('commodity')}."
        return {"rows": [], "note": msg + (" " + "; ".join(errs)[:200] if errs else "")}

    jump = sh.get("jump") or 25.0
    cap = sh.get("cargo") or 0
    now = time.time()
    rows = []
    for r in found.values():
        st = str(r.get("stationType") or "")
        if st.lower() in ("fleetcarrier", "carrier") or "carrier" in st.lower():
            continue
        try:
            pad = int(r.get("maxLandingPadSize") or 0)
            stock = int(r.get("stock") or 0)
            price = int(r.get("buyPrice") or 0)
        except (TypeError, ValueError):
            continue
        if stock <= 0 or pad < sh["pad"]:
            continue
        sys_name = _clean(r.get("systemName"), 64)
        spos = (r.get("systemX"), r.get("systemY"), r.get("systemZ"))
        if not all(isinstance(v, (int, float)) for v in spos):
            continue
        d_here = math.dist(pos, spos) if pos else None
        d_dest = math.dist(spos, dpos) if dpos else None
        runs = max(1, math.ceil(need / cap)) if cap and need else 1
        buy = min(need, stock) if need else stock
        age_d = (now - _ts(r.get("updatedAt"))) / 86400 if r.get("updatedAt") else None
        minutes = (_jumps(d_here or 0, jump) + _sc_minutes(r.get("distanceToArrival"))
                   + (runs * 2 - 1) * (_jumps(d_dest or 0, jump) + 1.0)
                   + (runs - 1) * _sc_minutes(r.get("distanceToArrival")))
        cost = buy * price
        # priced for the whole need: by what is in stock, a nearly empty market looked the cheapest
        score = minutes + (need or buy) * price / 100_000.0
        notes = []
        if need and stock < need:
            score += 15 + 30 * (1 - stock / need)
            notes.append(f"Only {stock:,} in stock; you need {need:,}.")
        if age_d is not None and age_d > STALE_DAYS:
            score += min(20.0, age_d / 14)
            notes.append(f"Market reading is {int(age_d)} days old.")
        rows.append({
            "market_id": r.get("marketId"),
            "system": sys_name, "station": _clean(r.get("stationName"), 80), "type": _clean(st, 30),
            "body": _clean(r.get("bodyName"), 80) or None,
            "pad": pad_name(pad), "pad_n": pad, "ls": round(float(r.get("distanceToArrival") or 0)),
            "stock": stock, "price": price, "cost": cost, "runs": runs,
            "dist_here": round(d_here, 1) if d_here is not None else None,
            "dist_dest": round(d_dest, 1) if d_dest is not None else None,
            "jumps": (_jumps(d_here or 0, jump), _jumps(d_dest or 0, jump)) if pos and dpos else None,
            "minutes": round(minutes), "updated": str(r.get("updatedAt") or "")[:10],
            "age_days": round(age_d, 1) if age_d is not None else None, "notes": notes,
            "_score": score, "x": spos[0], "y": spos[1], "z": spos[2],
        })
    rows.sort(key=lambda r: r["_score"])
    rows = rows[:MAX_SOURCES * 2]
    al = _alignment(sorted({r["system"] for r in rows}), data_dir)
    for r in rows:
        a = al.get(r["system"]) or {}
        r["_score"] += a.get("penalty", 0.0)
        r["notes"] = list(a.get("notes") or []) + r["notes"]
        r["threat"] = a.get("threat")
        r["enemy"] = "; ".join(dict.fromkeys(a.get("enemy") or [])) or None
    rows.sort(key=lambda r: r["_score"])
    for r in rows:
        r.pop("_score", None)
    return {"rows": rows[:MAX_SOURCES], "note": None,
            "searched": f"Markets within {SEARCH_LY} ly of you" + (" and the destination" if dest else "")}


# ---------------------------------------------------------------- board ---

def _legs(m: dict, best: dict | None, here_name: str | None) -> list[dict]:
    legs = []
    if best:
        legs.append({"to": best["system"], "station": best["station"], "market_id": best.get("market_id"), "enemy": best.get("enemy"),
                     "why": f"Buy {min(m['need'], best['stock']):,} {m['commodity']}"
                            + (f" ({best['runs']} runs with your hold)" if best.get("runs", 1) > 1 else "")})
    if m.get("dest_system"):
        legs.append({"to": m["dest_system"], "station": m.get("dest_station"),
                     "why": "Hand in" if m["kind"] in ("source", "deliver", "courier", "salvage", "passenger")
                     else "Mission destination"})
    for lg in legs:
        lg["here"] = bool(here_name and lg["to"].lower() == here_name.lower())
        lg["plottable"] = bool(SAFE_NAME.match(lg["to"] or ""))
    return legs


def _verdict(m: dict, data_dir: str | None) -> tuple[str, str]:
    try:
        camp = core.load_campaign(data_dir)
    except Exception:
        camp = {}
    ours = str(camp.get("our_faction") or "")
    target = str(camp.get("target_faction") or "")
    fac = m.get("faction") or ""
    if target and fac.lower() == target.lower():
        return "hurts", f"Completing it helps {fac}, the campaign target. Consider abandoning it."
    if ours and fac.lower() == ours.lower():
        return "helps", f"For {fac}, our faction."
    if ours and m.get("target_faction") and m["target_faction"].lower() == ours.lower():
        return "helps", f"Its effects land on {ours}, our faction."
    return "neutral", f"For {fac or 'an unknown faction'}; neither ours nor the target."


_last: dict[str, Any] = {"names": {}, "market_names": {}, "t": 0.0}


def board(data_dir: str | None = None, jdir: str | None = None, here: dict | None = None,
          markets: bool = True) -> dict:
    """Every active mission with its requirements, goal verdict, legs and,
    for goods to find, the ranked markets."""
    import ed_territory_map as tmap
    if here is None:
        here = tmap.current_route(jdir).get("here")
    sh = ship(jdir)
    ms = active(jdir)
    names: dict[str, str] = {}      # lower case -> name, from the game's own journal
    market_names: dict[str, str] = {}   # from players' uploads: checked harder before plotting
    for m in ms:
        m["verdict"], m["why"] = _verdict(m, data_dir)
        m["sources"] = None
        best = None
        if markets and m["kind"] in ("source", "deliver") and m.get("commodity_key") and m.get("need"):
            if m["kind"] == "source" or m["delivered"] < (m.get("count") or 0):
                m["sources"] = sources(m, here, data_dir, sh)
                rows = m["sources"].get("rows") or []
                best = next((r for r in rows if not r.get("enemy")), rows[0] if rows else None)
                for r in m["sources"].get("rows") or []:
                    market_names[r["system"].lower()] = r["system"]
        m["legs"] = _legs(m, best, (here or {}).get("name"))
        for lg in m["legs"]:
            if lg["to"] == m.get("dest_system") or lg["to"] == (here or {}).get("name"):
                names[lg["to"].lower()] = lg["to"]          # the game's own names
            else:
                market_names.setdefault(lg["to"].lower(), lg["to"])
        if m.get("dest_system"):
            dp = system_pos(m["dest_system"], data_dir)
            m["dest_dist"] = round(math.dist((here["x"], here["y"], here["z"]), dp), 1) \
                if dp and here and here.get("x") is not None else None
    _last["names"] = names
    _last["market_names"] = market_names
    _last["t"] = time.time()
    return {"missions": ms, "ship": sh, "here": (here or {}).get("name"),
            "note": "Market stock and prices come from players' uploads to EDDN (via Ardent Insight); "
                    "check the age on each market. The game plots one destination at a time, so plot each leg in turn."}


def _looks_like_system(n: str) -> bool:
    """A system name shape, not a sentence: no sentence breaks, few words,
    and procedural names carry a number."""
    words = n.split()
    if not words or len(words) > 7 or re.search(r"[.]\s|[.]$|\s{2}", n):
        return False
    return any(ch.isdigit() for ch in n) or len(words) <= 3


_shop: dict[str, tuple[float, str]] = {}        # lower case -> (time, name): the shopping list's markets


def note_markets(names: set[str]) -> None:
    """Systems the shopping list has shown, so their Plot buttons work."""
    now = time.time()
    for k in [k for k, v in list(_shop.items()) if now - v[0] > 3600]:
        _shop.pop(k, None)
    _shop.update({n.lower(): (now, n) for n in names if n})


def known_name(name: Any, data_dir: str | None = None) -> str | None:
    """A name from the last board or shopping list, safe to put in a plot message.

    Names from the journal are the game's own. Market system names come from
    players' uploads, so they must also look like a system name and have a
    known position. The stored name is returned, never the caller's text."""
    if not isinstance(name, str):
        return None
    lc = name.strip().lower()
    last = _last if time.time() - _last.get("t", 0) < 3600 else {}
    n = (last.get("names") or {}).get(lc)
    if n and SAFE_NAME.match(n):
        return n
    t, shop = _shop.get(lc, (0.0, None))
    n = (last.get("market_names") or {}).get(lc) or (shop if time.time() - t < 3600 else None)
    if n and SAFE_NAME.match(n) and _looks_like_system(n) and system_pos(n, data_dir):
        return n
    return None


def _left(s: int | None) -> str:
    if s is None:
        return "no expiry known"
    h, mnt = divmod(max(0, s) // 60, 60)
    return f"{h} h {mnt} min left" if h else f"{mnt} min left"


def board_text(data_dir: str | None = None, limit: int = 6) -> str:
    """Active missions as plain text, for COVAS:NEXT and the command line."""
    b = board(data_dir)
    if not b["missions"]:
        return "No active missions found in the journal."
    L = [f"{len(b['missions'])} active mission{'s' if len(b['missions']) != 1 else ''}"
         + (f", from {b['here']}" if b.get("here") else "") + ":"]
    for m in b["missions"][:limit]:
        line = f"- {m['title']} for {m['faction'] or '?'} ({_left(m['left_s'])}"
        if m.get("reward"):
            line += f", {int(m['reward']):,} cr"
        line += ")."
        if m.get("commodity") and m.get("count"):
            line += f" Needs {m['count']:,} {m['commodity']}; delivered {m['delivered']:,}, in hold {m['in_hold']:,}, still to get {m['need']:,}."
        if m.get("dest_system"):
            line += f" To {m.get('dest_station') or '?'} in {m['dest_system']}."
        elif m.get("from_place"):
            line += f" Hand in where you took it: {m['from_place']}."
        if m["verdict"] == "hurts":
            line += " " + m["why"]
        L.append(line)
        src = (m.get("sources") or {}).get("rows") or []
        if m.get("commodity") and m.get("need"):
            L.append(f"  Needs {m['need']:,} more {m['commodity']}.")
        safe = [r for r in src if not r.get("enemy")]
        for r in (safe or src)[:3]:
            L.append(f"  Buy at {r['station']}" + (f" on {r['body']}" if r.get("body") else "") + f", {r['system']} ({r['dist_here']} ly from you, {r['ls']:,} ls, Pad: {r['pad']}): "
                     f"{r['stock']:,} in stock at {r['price']:,} cr, data {r['updated']}."
                     + (f" ENEMY ground, avoid: {r['enemy']}." if r.get("enemy") else ""))
        bad = [r for r in src if r.get("enemy")]
        if bad and safe:
            L.append("  Avoid (enemy): " + "; ".join(f"{r['station']}, {r['system']} ({r['enemy']})" for r in bad[:4]) + ".")
        if m.get("sources") and not src:
            L.append(f"  {m['sources'].get('note')}")
    return "\n".join(L)
