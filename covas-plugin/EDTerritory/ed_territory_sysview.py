"""The system view: everything the game's system map shows for one system, for the Galaxy page (map/systemview.js).

Bodies, rings, belts and stations come from Spansh's record of the system. What the player's own journals hold and
Spansh does not (a body scanned today, a station docked at) is added. Who holds the system comes from the map data,
which the live feed keeps newer than a dump.

One request to Spansh per system, kept in the data folder's sysview folder. When Spansh cannot be reached, the kept
copy is used, however old, and the page says so.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import ed_territory_bodies as tbodies
import ed_territory_core as core
import ed_territory_live as live
import ed_territory_map as tmap

SEARCH = "https://spansh.co.uk/api/search?q={}"
FOLDER = "sysview"
KEEP = 200                      # systems kept on disk, newest first
TTL = 86400.0                   # ask Spansh again after a day
V = 1
NAME = re.compile(r"^[A-Za-z0-9 '\-.+()/]{1,64}$")
PULL_LS = 2.0                   # an orbital station belongs to a body within this many ls, or 1% of the distance


def _num(v: Any) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _get(url: str, limit: int = tbodies.SPANSH_MAX) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": core.USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("too large")
    return json.loads(raw)


def address_of(name: str, data_dir: str) -> tuple[int | None, str]:
    """(system address, the system's own spelling): the map data, the systems you have been to, then Spansh."""
    if os.path.exists(live.db_path(data_dir)):
        conn = live.connect(data_dir)
        try:
            row = conn.execute("SELECT address, name FROM systems WHERE name_lc = ?", (name.lower(),)).fetchone()
        finally:
            conn.close()
        if row and row[0]:
            return int(row[0]), row[1]
    for addr, n in core._read_json(core._side_file(data_dir, "addresses.json"), {}).items():
        if str(n).lower() == name.lower():
            return int(addr), n
    try:
        for r in _get(SEARCH.format(urllib.parse.quote(name)), 4_000_000).get("results") or []:
            rec = r.get("record") or {}
            if r.get("type") == "system" and str(rec.get("name", "")).lower() == name.lower() and isinstance(rec.get("id64"), int):
                return rec["id64"], rec["name"]
    except (OSError, ValueError, AttributeError):
        pass
    return None, name


# ------------------------------------------------------------------ bodies ---

def _rings(items: Any) -> list[dict]:
    return [{"name": str(r.get("name") or "")[:80], "type": r.get("type"), "inner_km": round(r["innerRadius"] / 1000),
             "outer_km": round(r["outerRadius"] / 1000), "mass": _num(r.get("mass")),
             "hotspots": (r.get("signals") or {}).get("signals") or {}}
            for r in items or [] if isinstance(r, dict) and _num(r.get("innerRadius")) and _num(r.get("outerRadius"))]


def _spansh_body(b: dict) -> dict | None:
    if not isinstance(b.get("bodyId"), int):
        return None
    kind = {"Star": "star", "Planet": "planet"}.get(b.get("type"), "barycentre")
    parents = [next(iter(p.values())) for p in b.get("parents") or [] if isinstance(p, dict) and p]
    out = {"id": b["bodyId"], "kind": kind, "name": b.get("name"), "sub": b.get("subType"), "main": bool(b.get("mainStar")),
           "parents": [p for p in parents if isinstance(p, int)], "ls": _num(b.get("distanceToArrival")),
           "gravity": _num(b.get("gravity")), "temp": _num(b.get("surfaceTemperature")), "pressure": _num(b.get("surfacePressure")),
           "earth_masses": _num(b.get("earthMasses")), "landable": b.get("isLandable"),
           "atmosphere": b.get("atmosphereType"), "atmosphere_mix": b.get("atmosphereComposition"),
           "volcanism": b.get("volcanismType"), "made_of": b.get("solidComposition"), "materials": b.get("materials"),
           "terraforming": b.get("terraformingState"), "reserve": b.get("reserveLevel"),
           "solar_masses": _num(b.get("solarMasses")), "solar_radius": _num(b.get("solarRadius")), "age": _num(b.get("age")),
           "spectral": b.get("spectralClass"), "luminosity": b.get("luminosity"),
           "radius_km": _num(b.get("radius")), "axis_au": _num(b.get("semiMajorAxis")), "period_d": _num(b.get("orbitalPeriod")),
           "ecc": _num(b.get("orbitalEccentricity")), "incl": _num(b.get("orbitalInclination")),
           "peri": _num(b.get("argOfPeriapsis")), "rot_d": _num(b.get("rotationalPeriod")),
           "tidal": b.get("rotationalPeriodTidallyLocked"), "tilt": _num(b.get("axialTilt")),
           "signals": (b.get("signals") or {}).get("signals"), "genuses": (b.get("signals") or {}).get("genuses"),
           "rings": _rings(b.get("rings")), "belts": _rings(b.get("belts")), "updated": str(b.get("updateTime") or "")[:10]}
    if kind == "star" and out["solar_radius"]:
        out["radius_km"] = out["solar_radius"] * 695_700
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def _journal_body(b: dict, parents: dict) -> dict:
    """A body only the player's journal has, in the same shape."""
    chain, p = [], parents.get(str(b["id"]))
    while p is not None and p not in chain and len(chain) < 12:
        chain.append(p)
        p = parents.get(str(p))
    orb = b.get("orbit") or {}
    rings = [{"name": str(r.get("Name") or "")[:80], "type": str(r.get("RingClass") or "").replace("eRingClass_", ""),
              "inner_km": round(r["InnerRad"] / 1000), "outer_km": round(r["OuterRad"] / 1000)}
             for r in b.get("Rings") or [] if _num(r.get("InnerRad")) and _num(r.get("OuterRad"))]
    star = b.get("kind") == "star"
    out = {"id": b["id"], "kind": b.get("kind"), "name": b.get("BodyName"), "parents": chain, "ls": _num(b.get("DistanceFromArrivalLS")),
           "sub": f"{b.get('StarType')} Star" if star else b.get("PlanetClass"), "spectral": b.get("StarType") if star else None,
           "main": star and not b.get("DistanceFromArrivalLS"), "radius_km": b["Radius"] / 1000 if _num(b.get("Radius")) else None,
           "gravity": b["SurfaceGravity"] / 9.80665 if _num(b.get("SurfaceGravity")) else None, "landable": b.get("Landable"),
           "earth_masses": _num(b.get("MassEM")), "solar_masses": _num(b.get("StellarMass")), "atmosphere": b.get("Atmosphere"),
           "terraforming": b.get("TerraformState"), "axis_au": orb["SemiMajorAxis"] / tbodies.AU if _num(orb.get("SemiMajorAxis")) else None,
           "period_d": orb["OrbitalPeriod"] / 86400 if _num(orb.get("OrbitalPeriod")) else None, "ecc": orb.get("Eccentricity"),
           "incl": orb.get("OrbitalInclination"), "own_scan": True,
           "belts" if star else "rings": rings}
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


# ---------------------------------------------------------------- stations ---

def _station(s: Any, body: int | None) -> dict | None:
    if not isinstance(s, dict) or not s.get("name") or "carrier" in str(s.get("type") or "").lower():
        return None
    pads = s.get("landingPads") if isinstance(s.get("landingPads"), dict) else {}
    pad = next((p.capitalize() for p in ("large", "medium", "small") if pads.get(p)), None)
    typ = str(s.get("type") or ("Settlement" if body is not None else "Station"))
    out = {"name": str(s["name"])[:80], "type": typ, "body": body, "surface": body is not None, "ls": _num(s.get("distanceToArrival")),
           "pad": pad, "economy": s.get("primaryEconomy"), "faction": s.get("controllingFaction"), "government": s.get("government"),
           "allegiance": s.get("allegiance"), "services": sorted(map(str, s.get("services") or []))[:60],
           "market_id": s.get("id") if isinstance(s.get("id"), int) else None, "market": bool(s.get("market")),
           "updated": str(s.get("updateTime") or "")[:10]}
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _own_stations(address: int, data_dir: str) -> list[dict]:
    """Stations the player docked at in this system (the state core keeps them)."""
    path = os.path.join(data_dir, "state.db")
    if not os.path.exists(path):
        return []
    import sqlite3
    conn = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=5)
    try:
        rows = conn.execute("SELECT market_id, name, type, dist_ls, pads, economies, faction, government, allegiance, seen, services "
                            "FROM station WHERE system_address = ?", (address,)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    def loads(v):
        try:
            return json.loads(v or "null")
        except ValueError:
            return None
    out = []
    for mid, name, typ, ls, pads, eco, fac, gov, alleg, seen, services in rows:
        if not name or "carrier" in str(typ or "").lower():
            continue
        if name.startswith("$EXT_PANEL_ColonisationShip"):
            name, typ = name.split(";", 1)[-1].strip(), "Colonisation ship"
        p, e = loads(pads) or {}, loads(eco) or []
        surface = str(typ or "").replace(" ", "").lower().startswith(tbodies.SURFACE_TYPES)
        s = {"name": name, "type": re.sub(r"(?<=[a-z])(?=[A-Z])", " ", typ or "Station"), "surface": surface, "ls": ls,
             "pad": next((k for k in ("Large", "Medium", "Small") if p.get(k)), None), "economy": e[0].get("name") if e else None,
             "faction": fac, "government": gov, "allegiance": alleg, "market_id": mid, "updated": str(seen or "")[:10],
             "market": "commodities" in (loads(services) or []), "own": True}
        out.append({k: v for k, v in s.items() if v not in (None, "")})
    return out


def _place(stations: list[dict], bodies: list[dict]) -> None:
    """Orbital stations come with their distance from the star, not their body: the nearest body at that distance."""
    planets = [b for b in bodies if b["kind"] == "planet" and "ls" in b]
    main = next((b["id"] for b in bodies if b.get("main")), None)
    main = main if main is not None else next((b["id"] for b in bodies if b["kind"] == "star"), None)
    for s in stations:
        if "body" in s:
            continue
        near = min(planets, key=lambda b: abs(b["ls"] - s["ls"]), default=None) if "ls" in s else None
        if near and abs(near["ls"] - s["ls"]) <= max(PULL_LS, near["ls"] * 0.01):
            s.update(body=near["id"], guessed=True)
        elif main is not None:
            s.update(body=main, guessed=True)


# --------------------------------------------------------------------- view ---

def _fetch(address: int, data_dir: str, fresh: bool) -> tuple[dict | None, float, str]:
    """(record, when it was fetched, a note). The record is {} when Spansh has never seen the system."""
    folder = os.path.join(data_dir, FOLDER)
    path = os.path.join(folder, f"{address}.json")
    kept = core._read_json(path, None)
    if not isinstance(kept, dict) or kept.get("v") != V:
        kept = None
    if kept and not fresh and time.time() - kept["at"] < TTL:
        return kept["sys"], kept["at"], ""
    try:
        d = _get(tbodies.SPANSH_URL.format(address)).get("system") or {}
    except urllib.error.HTTPError as e:
        if e.code != 404:
            return (kept["sys"], kept["at"], "Spansh did not answer; this is the kept copy.") if kept else (None, 0, "Spansh did not answer.")
        d = {}
    except (OSError, ValueError, AttributeError):
        return (kept["sys"], kept["at"], "Spansh could not be reached; this is the kept copy.") if kept else (None, 0, "Spansh could not be reached.")
    bodies = [b for b in (_spansh_body(x) for x in d.get("bodies") or [] if isinstance(x, dict)) if b]
    stations = [s for s in (_station(x, None) for x in d.get("stations") or []) if s]
    for x in d.get("bodies") or []:
        if isinstance(x, dict) and isinstance(x.get("bodyId"), int):
            stations += [s for s in (_station(y, x["bodyId"]) for y in x.get("stations") or []) if s]
    ctrl = d.get("controllingFaction") if isinstance(d.get("controllingFaction"), dict) else {}
    rec = {"name": d.get("name"), "body_count": d.get("bodyCount"), "population": d.get("population"), "allegiance": d.get("allegiance"),
           "government": d.get("government"), "economy": d.get("primaryEconomy"), "economy2": d.get("secondaryEconomy"),
           "security": d.get("security"), "faction": ctrl.get("name"), "power": d.get("controllingPower"), "power_state": d.get("powerState"),
           "updated": str(d.get("date") or "")[:10], "bodies": bodies, "stations": stations}
    rec = {k: v for k, v in rec.items() if v not in (None, "", "None")}
    now = time.time()
    os.makedirs(folder, exist_ok=True)
    core._write_json(path, {"v": V, "at": now, "sys": rec})
    old = sorted((os.path.join(folder, f) for f in os.listdir(folder)), key=os.path.getmtime, reverse=True)[KEEP:]
    for f in old:
        try:
            os.remove(f)
        except OSError:
            pass
    return rec, now, ""


def view(name: Any, data_dir: str, fresh: bool = False) -> dict:
    name = " ".join(str(name or "").split())
    if not NAME.match(name):
        return {"error": "Not a system name."}
    address, name = address_of(name, data_dir)
    if address is None:
        return {"error": f"{name} is not in the map data, your journals or Spansh."}
    rec, at, note = _fetch(address, data_dir, fresh)
    out = {**(rec or {}), "name": (rec or {}).get("name") or name, "address": address}
    bodies = list(out.pop("bodies", []))
    stations = [dict(s) for s in out.pop("stations", [])]

    own = tbodies.load(data_dir).get(str(address)) or {}
    have = {b["id"] for b in bodies}
    for b in (own.get("bodies") or {}).values():
        if b["id"] not in have and b.get("kind") in ("star", "planet") and b.get("BodyName"):
            bodies.append(_journal_body(b, own.get("parents") or {}))
    ids = {s.get("market_id") for s in stations}
    stations += [s for s in _own_stations(address, data_dir) if s["market_id"] not in ids]
    _place(stations, bodies)

    here = tmap.system_detail(name, data_dir) or {}          # newer than a dump: the live feed and your own journals
    pp = here.get("powerplay") or {}
    if here.get("population"):
        if not out.get("population"):     # settled since the dump was made: what it says about the government is out of date
            for k in ("security", "government", "allegiance", "economy", "economy2"):
                out.pop(k, None)
        out["population"] = here["population"]
    if here.get("controller"):
        out["faction"] = here["controller"]
    if pp.get("known"):
        out["power"], out["power_state"] = pp.get("power"), pp.get("state")
    if not bodies:
        note = note or "Nobody has scanned this system yet, so there are no bodies to show."
    elif out.get("body_count", 0) > sum(b["kind"] != "barycentre" for b in bodies):
        note = note or f"{sum(b['kind'] != 'barycentre' for b in bodies)} of {out['body_count']} bodies are known."
    return {**out, "bodies": sorted(bodies, key=lambda b: b["id"]), "stations": stations, "note": note,
            "fetched": time.strftime("%Y-%m-%d %H:%M", time.gmtime(at)) if at else None}
