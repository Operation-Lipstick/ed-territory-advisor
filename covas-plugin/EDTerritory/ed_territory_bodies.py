"""Where each body in a system is, worked out from its orbit.

The game keeps no file of body positions. It saves each body's orbit and moves
it with the game clock, so supercruise assist and planet motion are computed
live. The journal's Scan event carries the same orbit for every body you scan
(SemiMajorAxis, Eccentricity, OrbitalInclination, AscendingNode, Periapsis,
OrbitalPeriod and MeanAnomaly at the event's timestamp), and ScanBaryCentre
does the same for barycentres. With those this module places every scanned body
at any moment, with standard Kepler orbits, chained up through its parents.

Positions are worked out from the system's root (BodyID 0, the main star or
the main barycentre) and shown from the arrival star, in light seconds, in the frame the orbits are given in (the
journal does not say which plane that is). A body whose parent chain has a gap
(a barycentre never scanned) is placed as if the missing parent sat at the
root, and is marked `approx`.

What the journal does not give: the rotation angle of a planet (only its period
and axial tilt), and any orbit for stations.

Orbits are kept in `bodies.json` in the data folder, so a system stays known
after its journal is gone. Newer readings of the same body replace older ones.
"""
from __future__ import annotations

import calendar
import functools
import glob
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

LS = 299_792_458.0              # metres in a light second
CACHE_FILE = "bodies.json"
MAX_SYSTEMS = 2000              # systems kept in bodies.json, newest first
ORBIT_KEYS = ("SemiMajorAxis", "Eccentricity", "OrbitalInclination", "AscendingNode",
              "Periapsis", "OrbitalPeriod", "MeanAnomaly")
BODY_KEYS = ("BodyName", "PlanetClass", "StarType", "Subclass", "DistanceFromArrivalLS", "Radius",
             "MassEM", "StellarMass", "SurfaceGravity", "Landable", "TidalLock", "RotationPeriod",
             "AxialTilt", "TerraformState", "Atmosphere", "Volcanism", "SurfaceTemperature", "Rings")


def _ts(s: Any) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, OverflowError):
        return None


def _orbit(ev: dict) -> dict | None:
    if not all(isinstance(ev.get(k), (int, float)) for k in ORBIT_KEYS):
        return None
    t = _ts(ev.get("timestamp"))
    if t is None:
        return None
    o = {k: float(ev[k]) for k in ORBIT_KEYS}
    o["epoch"] = t
    return o


# ---------------------------------------------------------------- collecting

def _empty_system(name: str | None) -> dict:
    return {"name": name, "bodies": {}, "parents": {}, "updated": 0.0}


def absorb(store: dict, ev: dict) -> bool:
    """Take one journal event into `store` (system address -> system). True when it changed."""
    kind = ev.get("event")
    if kind not in ("Scan", "ScanBaryCentre"):
        return False
    addr, bid = ev.get("SystemAddress"), ev.get("BodyID")
    if not isinstance(addr, int) or not isinstance(bid, int):
        return False
    t = _ts(ev.get("timestamp")) or 0.0
    sys_ = store.setdefault(str(addr), _empty_system(ev.get("StarSystem")))
    if ev.get("StarSystem"):
        sys_["name"] = ev["StarSystem"]
    old = sys_["bodies"].get(str(bid))
    if old and old.get("src") == "spansh":
        # Spansh's record of this body wins (the rule: their data unless the area is unscanned there).
        # A scan only fills in what Spansh lacks.
        added = False
        for k in BODY_KEYS:
            if ev.get(k) is not None and k not in old:
                old[k] = ev[k]; added = True
        if not old.get("orbit") and _orbit(ev):
            old["orbit"] = _orbit(ev); added = True
        return added
    if old and old.get("seen", 0) > t:
        return False
    body = {"id": bid, "kind": "barycentre" if kind == "ScanBaryCentre" else
            ("star" if ev.get("StarType") else ("ring" if "Belt Cluster" in str(ev.get("BodyName", "")) else "planet")),
            "seen": t}
    for k in BODY_KEYS:
        if ev.get(k) is not None:
            body[k] = ev[k]
    orb = _orbit(ev)
    if orb:
        body["orbit"] = orb
    elif old and old.get("orbit"):
        body["orbit"] = old["orbit"]
    sys_["bodies"][str(bid)] = body
    # Parents run nearest first: the body orbits parents[0], which orbits parents[1], and so on.
    chain = [bid]
    for p in ev.get("Parents") or []:
        if isinstance(p, dict) and p:
            ptype, pid = next(iter(p.items()))
            if isinstance(pid, int):
                chain.append(pid)
                if ptype == "Null" and str(pid) not in sys_["bodies"]:
                    sys_["bodies"].setdefault(str(pid), {"id": pid, "kind": "barycentre", "seen": 0.0})
    for child, parent in zip(chain, chain[1:]):
        if child != parent:
            sys_["parents"][str(child)] = parent
    sys_["updated"] = max(sys_["updated"], t)
    return True


def collect(jdir: str, store: dict | None = None, since: float = 0.0) -> dict:
    """Read every Scan and ScanBaryCentre in the journals newer than `since` into `store`."""
    store = {} if store is None else store
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime)
    for path in files:
        try:
            if os.path.getmtime(path) < since:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"Scan' not in line:     # cheap filter; absorb() checks the event name
                        continue
                    try:
                        absorb(store, json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            continue
    return store


def _cache_path(data_dir: str) -> str:
    return os.path.join(data_dir, CACHE_FILE)


def load(data_dir: str | None, jdir: str | None = None) -> dict:
    """The saved orbits, brought up to date from the journals, and saved again when they changed."""
    store: dict = {}
    meta = {"read_to": 0.0}
    if data_dir:
        try:
            with open(_cache_path(data_dir), encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict) and isinstance(saved.get("systems"), dict):
                store = saved["systems"]
                meta["read_to"] = float(saved.get("read_to") or 0.0)
        except (OSError, ValueError, TypeError):
            pass
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    before = json.dumps(store, sort_keys=True) if data_dir else ""
    # Re-read the last day too: a journal still being written keeps its old mtime boundary.
    collect(jdir, store, since=max(0.0, meta["read_to"] - 86400))
    if data_dir:
        if len(store) > MAX_SYSTEMS:
            keep = sorted(store, key=lambda a: store[a].get("updated", 0), reverse=True)[:MAX_SYSTEMS]
            store = {a: store[a] for a in keep}
        if json.dumps(store, sort_keys=True) != before or not meta["read_to"]:
            _save(data_dir, store)
    return store


_save_lock = threading.Lock()


def _save(data_dir: str, store: dict) -> None:
    with _save_lock:
        try:
            os.makedirs(data_dir, exist_ok=True)
            tmp = _cache_path(data_dir) + f".{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"read_to": time.time(), "systems": store}, fh, separators=(",", ":"))
            os.replace(tmp, _cache_path(data_dir))
        except OSError:
            pass


# ---------------------------------------------------------------- Spansh
# Spansh keeps every body players have reported to EDDN, with the full orbit and the time each mean
# anomaly was measured (checked 12-10 on Col 285 Sector EN-N b9-0: orbits from 7 May put all 12 bodies
# within 35 km of where that day's scans did, so old records stay exact). One system is about 20 KB.
# Its units differ from the journal's: semi-major axis in AU, periods in days, radius in km, gravity in g.
SPANSH_URL = "https://spansh.co.uk/api/dump/{}"
SPANSH_MAX = 16_000_000          # bytes; the largest systems are a few MB
SPANSH_TTL = 7 * 86400           # look again after a week (new scans by others)
SPANSH_RETRY = 3600              # after a failure, wait an hour
SPANSH_V = 3                     # 2: stations kept; 3: each station keeps its market id. Older records are fetched again
AU = 149_597_870_700.0
_spansh_busy: set = set()
_spansh_lock = threading.Lock()


def _spansh_body(b: dict) -> tuple[dict, list] | None:
    bid = b.get("bodyId")
    if not isinstance(bid, int):
        return None
    kind = {"Star": "star", "Planet": "planet"}.get(b.get("type"), "barycentre")
    body: dict[str, Any] = {"id": bid, "kind": kind, "src": "spansh", "BodyName": b.get("name")}
    if kind == "star":
        body["StarType"] = str(b.get("spectralClass") or b.get("subType") or "")[:1] or None
        body["Subclass"] = b.get("spectralClass")
        if isinstance(b.get("solarRadius"), (int, float)):
            body["Radius"] = b["solarRadius"] * 695_700_000.0
        body["StellarMass"] = b.get("solarMasses")
    elif kind == "planet":
        body["PlanetClass"] = b.get("subType")
        if isinstance(b.get("radius"), (int, float)):
            body["Radius"] = b["radius"] * 1000.0
        if isinstance(b.get("gravity"), (int, float)):
            body["SurfaceGravity"] = b["gravity"] * 9.80665
        body["Landable"] = b.get("isLandable")
        body["MassEM"] = b.get("earthMasses")
        body["TerraformState"] = b.get("terraformingState")
        body["Atmosphere"] = b.get("atmosphereType")
    if isinstance(b.get("rotationalPeriod"), (int, float)):
        body["RotationPeriod"] = b["rotationalPeriod"] * 86400.0
    rings = [{"Name": r.get("name"), "RingClass": r.get("type"), "InnerRad": r.get("innerRadius"), "OuterRad": r.get("outerRadius")}
             for r in (b.get("belts") or []) + (b.get("rings") or []) if isinstance(r, dict)
             and isinstance(r.get("innerRadius"), (int, float)) and isinstance(r.get("outerRadius"), (int, float))]
    if rings:
        body["Rings"] = rings       # the journal's own field and units (metres), belts and rings together
    body["DistanceFromArrivalLS"] = b.get("distanceToArrival")
    body["AxialTilt"] = b.get("axialTilt")
    keys = ("semiMajorAxis", "orbitalEccentricity", "orbitalInclination", "ascendingNode", "argOfPeriapsis",
            "orbitalPeriod", "meanAnomaly")
    epoch = _ts(str((b.get("timestamps") or {}).get("meanAnomaly") or b.get("updateTime") or "").replace(" ", "T"))
    if all(isinstance(b.get(k), (int, float)) for k in keys) and epoch:
        body["orbit"] = {"SemiMajorAxis": b["semiMajorAxis"] * AU, "Eccentricity": b["orbitalEccentricity"],
                         "OrbitalInclination": b["orbitalInclination"], "AscendingNode": b["ascendingNode"],
                         "Periapsis": b["argOfPeriapsis"], "OrbitalPeriod": b["orbitalPeriod"] * 86400.0,
                         "MeanAnomaly": b["meanAnomaly"], "epoch": epoch}
    body = {k: v for k, v in body.items() if v is not None}
    chain = [bid]
    for p in b.get("parents") or []:
        if isinstance(p, dict) and p:
            pid = next(iter(p.values()))
            if isinstance(pid, int):
                chain.append(pid)
    return body, chain


def spansh_fetch(address: int, timeout: float = 25.0) -> dict | None:
    """One system from Spansh as {name, bodies, chains}; {} when Spansh has never seen it; None on failure."""
    import ed_territory_core as core
    req = urllib.request.Request(SPANSH_URL.format(int(address)), headers={"User-Agent": core.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(SPANSH_MAX + 1)
    except urllib.error.HTTPError as e:
        return {} if e.code == 404 else None
    except Exception:
        return None
    if len(raw) > SPANSH_MAX:
        return None
    try:
        sysd = json.loads(raw.decode("utf-8")).get("system") or {}
    except (ValueError, AttributeError):
        return None
    out = {"name": sysd.get("name"), "bodies": {}, "chains": [], "stations": []}
    for b in sysd.get("bodies") or []:
        got = _spansh_body(b) if isinstance(b, dict) else None
        if got:
            out["bodies"][got[0]["id"]] = got[0]
            out["chains"].append(got[1])
    for s in sysd.get("stations") or []:
        st = _spansh_station(s, None)
        if st:
            out["stations"].append(st)
    for b in sysd.get("bodies") or []:
        if isinstance(b, dict) and isinstance(b.get("bodyId"), int):
            for s in b.get("stations") or []:
                st = _spansh_station(s, b["bodyId"])
                if st:
                    out["stations"].append(st)
    return out


def _spansh_station(s: Any, body_id: int | None) -> dict | None:
    """One station, outpost, settlement or megaship from a Spansh dump. Fleet carriers are left out:
    they move. Surface places come listed under their body; orbital ones only with their distance from
    the arrival star (measured at updateTime), so their body is matched later by that distance."""
    if not isinstance(s, dict) or not s.get("name"):
        return None
    typ = str(s.get("type") or "")
    if "carrier" in typ.lower():
        return None
    ls = s.get("distanceToArrival")
    pads = s.get("landingPads") if isinstance(s.get("landingPads"), dict) else {}
    pad = "L" if pads.get("large") else "M" if pads.get("medium") else "S" if pads.get("small") else None
    return {"name": str(s["name"])[:80], "type": typ or None, "body_id": body_id,
            "ls_from_star": float(ls) if isinstance(ls, (int, float)) and ls > 0 else None,
            "t": _ts(str(s.get("updateTime") or "").replace(" ", "T")) or None, "pad": pad,
            "market": bool(s.get("market")),
            "market_id": s.get("id") if isinstance(s.get("id"), int) else None,
            "lat": s.get("latitude") if isinstance(s.get("latitude"), (int, float)) else None,
            "lon": s.get("longitude") if isinstance(s.get("longitude"), (int, float)) else None,
            # Listed under a body with no type yet: a settlement not fully reported (Spansh lists only
            # surface places under bodies).
            "surface": any(w in typ.lower().replace(" ", "") for w in SURFACE_TYPES) or (body_id is not None and not typ)}


def merge_spansh(store: dict, address: int, sp: dict) -> int:
    """Put Spansh's bodies into the store, over the journal's. Returns how many bodies it gave."""
    sys_ = store.setdefault(str(address), _empty_system(sp.get("name")))
    for bid, body in sp.get("bodies", {}).items():
        old = sys_["bodies"].get(str(bid)) or {}
        merged = dict(body)
        for k, v in old.items():        # keep what only the scan has (e.g. a belt the dump lacks)
            if k not in merged and k not in ("src",):
                merged[k] = v
        merged["seen"] = old.get("seen", 0.0)
        sys_["bodies"][str(bid)] = merged
    if "stations" in sp:
        sys_["stations"] = sp["stations"]
    for chain in sp.get("chains", []):
        for child, parent in zip(chain, chain[1:]):
            if child != parent:
                sys_["parents"][str(child)] = parent
                sys_["bodies"].setdefault(str(parent), {"id": parent, "kind": "barycentre", "seen": 0.0})
    return len(sp.get("bodies", {}))


def ensure_spansh(data_dir: str | None, address: Any, store: dict | None = None, wait: bool = False) -> None:
    """Fetch Spansh's record of a system once (again after a week), in the background unless wait.
    The result is merged into bodies.json; the next load() sees it."""
    if not isinstance(address, int):
        return
    store = store if store is not None else (load(data_dir) if data_dir else {})
    meta = (store.get(str(address)) or {}).get("spansh") or {}
    age = time.time() - float(meta.get("checked") or 0)
    if meta.get("ok") and int(meta.get("v") or 1) < SPANSH_V:
        age = SPANSH_TTL           # an older record without stations: fetch again
    if age < (SPANSH_TTL if meta.get("ok") else SPANSH_RETRY):
        return
    with _spansh_lock:
        if address in _spansh_busy:
            return
        _spansh_busy.add(address)

    def run() -> None:
        try:
            sp = spansh_fetch(address)
            st = load(data_dir) if data_dir else store
            sys_ = st.setdefault(str(address), _empty_system(sp.get("name") if sp else None))
            n = merge_spansh(st, address, sp) if sp else 0
            sys_["spansh"] = {"checked": time.time(), "ok": sp is not None, "bodies": n, "v": SPANSH_V,
                              "stations": len((sp or {}).get("stations") or [])}
            if data_dir:
                _save(data_dir, st)
        finally:
            with _spansh_lock:
                _spansh_busy.discard(address)

    if wait:
        run()
    else:
        threading.Thread(target=run, name="spansh", daemon=True).start()


# ------------------------------------------------------------ system grid
# A fixed 3D grid for each system: origin at body 0 (the main star, or the barycentre the main stars
# orbit), axes the orbits' own reference frame, cubes of one size. Neither the origin nor the axes move
# while the game runs, and the cube size is kept in the store, so a body's grid coordinates at a given
# moment, and any path drawn on the grid, stay the same.


def reach(system: dict, bid: int, depth: int = 0) -> float:
    """The farthest a body ever gets from the centre, light seconds: the apoapsis a(1+e) of each orbit
    up its parent chain, added."""
    if depth > 20:
        return 0.0
    b = system.get("bodies", {}).get(str(bid)) or {}
    orb = b.get("orbit")
    own = orb["SemiMajorAxis"] * (1 + min(max(orb["Eccentricity"], 0.0), 0.999999)) / LS if orb else 0.0
    par = system.get("parents", {}).get(str(bid))
    return own + (reach(system, int(par), depth + 1) if par is not None else 0.0)


def edge(system: dict) -> float:
    """The system's edge, light seconds from the centre: the largest reach of any body with an orbit."""
    out = 0.0
    for k, b in system.get("bodies", {}).items():
        ring = max((float(r.get("OuterRad") or 0) for r in b.get("Rings") or [] if isinstance(r, dict)), default=0.0) / LS
        if b.get("orbit") or ring:
            out = max(out, reach(system, int(k)) + ring)    # a star's belt can reach past its planets
    return out


def _nice(x: float) -> float:
    if x <= 0:
        return 1.0
    p = 10 ** math.floor(math.log10(x))
    for m in (1, 2, 5, 10):
        if m * p >= x:
            return m * p
    return 10 * p


GRID_CELLS = 10                  # cubes from the centre to the edge along each axis, about


def grid(system: dict) -> dict:
    """The system's grid: centre body, edge, cube size and how many cubes each way. The cube size is
    stored the first time and only grows (if new bodies push the edge past the grid), so it holds."""
    e = edge(system)
    g = system.get("grid") or {}
    step = float(g.get("step") or 0)
    if not step or e > step * (GRID_CELLS * 2):
        step = _nice(max(e, 1.0) / GRID_CELLS)
        system["grid"] = {"step": step}
    root = system.get("bodies", {}).get("0") or {}
    return {"centre_id": 0, "centre_kind": root.get("kind") or "star", "centre_name": root.get("BodyName"),
            "edge_ls": round(e, 2), "step_ls": step, "cells": max(1, math.ceil(e / step)),
            "axes": "x and y in the orbits' reference plane, z across it; origin body 0"}


def to_grid(g: dict, x: float, y: float, z: float) -> list[float]:
    """Light seconds from the centre to grid units (cubes)."""
    s = g["step_ls"]
    return [round(x / s, 3), round(y / s, 3), round(z / s, 3)]


def grid_path(g: dict, a: tuple, b: tuple, max_points: int = 400) -> list[list[float]]:
    """The straight path from a to b marked where it crosses each grid plane, so every point is a grid
    coordinate you can check off as the ship passes it. Light seconds."""
    s = g["step_ls"]
    ts = {0.0, 1.0}
    for k in range(3):
        lo, hi = sorted((a[k], b[k]))
        if hi - lo < 1e-12:
            continue
        n0, n1 = math.ceil(lo / s), math.floor(hi / s)
        for n in range(n0, n1 + 1):
            ts.add((n * s - a[k]) / (b[k] - a[k]))
            if len(ts) > max_points:
                break
    pts = sorted(t for t in ts if 0.0 <= t <= 1.0)
    return [[round(a[k] + (b[k] - a[k]) * t, 4) for k in range(3)] for t in pts]


# ---------------------------------------------------------------- the ship's point in the grid
#
# The ship gets its own x, y, z on the system grid the same way the bodies do, so the course is a line
# from its point to the destination's point, recomputed as both move. The game writes no ship position
# in space, but the Navigation panel lists the distance from the ship to every body. Each distance puts
# the ship on a sphere round a body whose position we know (its orbit, at that moment); where four or
# more spheres meet is the ship (trilateration, least squares). Near a planet Status.json's altitude
# gives one more exact distance (radius + altitude).

_UNIT_LS = {"ls": 1.0, "au": 149_597_870_700.0 / LS, "km": 1000.0 / LS, "m": 1.0 / LS, "mm": 1e6 / LS}


def parse_distance(text: Any) -> float | None:
    """'1,234.5 Ls', '96155LS', '0.64 AU', '12.3 km', '850 m' to light seconds (None if no number)."""
    import re
    m = re.search(r"([0-9][0-9,.\s]*)\s*(ls|au|km|mm|m)\b", str(text or "").lower().replace("l s", "ls"))
    if not m:
        return None
    num = m.group(1).replace(",", "").replace(" ", "")
    try:
        return float(num) * _UNIT_LS[m.group(2)]
    except ValueError:
        return None


def match_body(system: dict, name: str) -> int | None:
    """A Navigation panel row's name to a body id: full name, short name, or the row's tail."""
    q = " ".join(str(name or "").lower().split())
    if not q:
        return None
    sysname = str(system.get("name") or "").lower()
    best = None
    for k, b in (system.get("bodies") or {}).items():
        full = str(b.get("BodyName") or "").lower()
        short = full[len(sysname):].strip() if sysname and full.startswith(sysname) else full
        if q in (full, short) or (short and q.endswith(" " + short) and len(short) > 1):
            if best is None or len(short) > best[1]:
                best = (int(k), len(short))
    return best[0] if best else None


def _lsq(pts: list, ds: list, ws: list, start: list, iters: int = 40) -> tuple[list, float]:
    """Gauss-Newton for the point whose distances to pts are ds (weights ws). Returns point, rms ls."""
    x = list(start)
    for _ in range(iters):
        jtj = [[0.0] * 3 for _ in range(3)]
        jtr = [0.0] * 3
        for p, d, w in zip(pts, ds, ws):
            v = [x[k] - p[k] for k in range(3)]
            r = math.sqrt(sum(c * c for c in v)) or 1e-9
            u = [c / r for c in v]
            res = r - d
            for i in range(3):
                jtr[i] += w * u[i] * res
                for j in range(3):
                    jtj[i][j] += w * u[i] * u[j]
        for i in range(3):
            jtj[i][i] += 1e-9 * (jtj[i][i] + 1.0)
        step = _solve3(jtj, jtr)
        if step is None:
            break
        x = [x[k] - step[k] for k in range(3)]
        if math.sqrt(sum(c * c for c in step)) < 1e-7:
            break
    rms = math.sqrt(sum(w * (math.dist(x, p) - d) ** 2 for p, d, w in zip(pts, ds, ws)) / max(sum(ws), 1e-12))
    return x, rms


def _spread(pts: list, ws: list, x: list) -> float | None:
    """How far the fix could be off (1 sigma, ls) from the bodies' layout and the panel's rounding:
    the square root of the largest variance along any direction, from (J^T W J)^-1."""
    m = [[0.0] * 3 for _ in range(3)]
    for p, w in zip(pts, ws):
        v = [x[k] - p[k] for k in range(3)]
        r = math.sqrt(sum(c * c for c in v)) or 1e-9
        u = [c / r for c in v]
        for i in range(3):
            for j in range(3):
                m[i][j] += w * u[i] * u[j]
    cols = [_solve3(m, [1.0 if k == i else 0.0 for k in range(3)]) for i in range(3)]
    if any(c is None for c in cols):
        return None
    tr = sum(cols[i][i] for i in range(3))
    return math.sqrt(max(tr, 0.0))


def _solve3(a: list, b: list) -> list | None:
    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    d = det(a)
    if abs(d) < 1e-30:
        return None
    out = []
    for c in range(3):
        m = [row[:] for row in a]
        for r in range(3):
            m[r][c] = b[r]
        out.append(det(m) / d)
    return out


def locate(system: dict, dists: dict, t: float | None = None, guess: Any = None) -> dict:
    """The ship's point (ls from body 0, and in grid cubes) from {body id: distance ls} measured at time t.
    Bodies lie close to one plane, so a point and its mirror across that plane can fit almost equally:
    both are tried and the one nearer the guess (the last fix moved on by its velocity) wins when the
    distances cannot tell them apart; 'ambiguous' says so."""
    t = time.time() if t is None else t
    pos = positions(system, t)
    pts, ds, ws, used = [], [], [], []
    for bid, d in dists.items():
        p = pos.get(int(bid))
        if p is None or p.get("approx") or d is None or d < 0:
            continue
        pts.append((p["x"], p["y"], p["z"]))
        ds.append(float(d))
        sig = max(0.005, float(d) * 0.0005)      # the panel rounds to 3 to 4 significant figures
        ws.append(1.0 / (sig * sig))
        used.append(int(bid))
    if len(pts) < 4:
        return {"ok": False, "error": f"{len(pts)} placed bodies with distances; a point needs 4 or more (3 leave a mirror twin).", "used": used}
    # Many starts round the bodies (above, below and all round them), then keep the best fit.
    inv = [1.0 / max(d, 1e-3) for d in ds]
    c = [sum(p[k] * w for p, w in zip(pts, inv)) / sum(inv) for k in range(3)]
    r0 = min(ds)
    starts = [[c[0], c[1], c[2] + sz * r0] for sz in (1.0, -1.0)]
    for i in range(8):
        a = i * math.pi / 4
        for sz in (0.5, -0.5):
            starts.append([c[0] + math.cos(a) * r0, c[1] + math.sin(a) * r0, c[2] + sz * r0])
    if guess is not None:
        starts.append(list(guess))
    cands = sorted((_lsq(pts, ds, ws, st)[::-1] for st in starts), key=lambda r: r[0])
    best_rms, best = cands[0]
    # A mirror twin that fits about as well leaves the side of the plane open.
    alt = [x for rms, x in cands[1:] if rms < max(best_rms * 3, 0.05) and math.dist(x, best) > 0.01 * max(ds)]
    ambiguous = bool(alt)
    if ambiguous and guess is not None:
        best = min([best] + alt, key=lambda x: math.dist(x, guess))
    err = _spread(pts, ws, best)
    g = grid(system)
    return {"ok": True, "t": t, "x": best[0], "y": best[1], "z": best[2], "grid": to_grid(g, *best),
            "rms_ls": round(best_rms, 4), "error_ls": None if err is None else round(err, 3),
            "bodies": len(used), "used": used, "ambiguous": ambiguous}


def track_velocity(fixes: list) -> list | None:
    """ls per second from the last two fixes at least 2 s apart (straight flight between them)."""
    if len(fixes) < 2:
        return None
    b = fixes[-1]
    for a in reversed(fixes[:-1]):
        dt = b["t"] - a["t"]
        if dt >= 2:
            return [(b[k] - a[k]) / dt for k in ("x", "y", "z")]
    return None


def course(system: dict, ship: tuple, vel: Any, dest_id: Any, dest_p: tuple, t: float) -> dict:
    """The line from the ship's point to the destination's point where it will be on arrival, the
    destination's own x, y, z, and how far the ship's heading (its velocity) is off that line."""
    target = dest_p
    for _ in range(4):                    # arrival time depends on the distance, which depends on it
        dist = math.dist(ship, target)
        t_arr = t + sc_minutes(dist) * 60
        if dest_id is not None:
            q = positions(system, t_arr).get(int(dest_id))
            if q:
                target = (q["x"], q["y"], q["z"])
    line = [target[k] - ship[k] for k in range(3)]
    dist = math.sqrt(sum(c * c for c in line))
    out = {"to": list(target), "line": line, "ls": dist, "eta_s": round(t_arr - t)}
    if vel:
        sp = math.sqrt(sum(c * c for c in vel))
        if sp > 1e-9 and dist > 1e-9:
            cosang = sum(a * b for a, b in zip(vel, line)) / (sp * dist)
            out["speed_ls_s"] = sp
            out["off_line_deg"] = math.degrees(math.acos(max(-1.0, min(1.0, cosang))))
            out["closing_ls_s"] = sp * cosang
    return out


def solve_motion(system: dict, readings: list, guess: Any = None, iters: int = 30) -> dict:
    """The ship's point and velocity together from several readings [{t, dists: {body id: ls}}].
    Each distance is measured against where that body was at that reading's moment (its orbit), so the
    bodies' own motion is part of the fit. Unknowns: the ship's point at the last reading and its velocity
    (straight, steady flight over the readings). Every distance in every reading counts, so the noise of
    the panel's rounding averages out instead of being doubled as when two separate fixes are subtracted."""
    obs = []
    t_ref = max(r["t"] for r in readings)
    for r in readings:
        pos = positions(system, r["t"])
        for bid, d in r["dists"].items():
            p = pos.get(int(bid))
            if p is None or p.get("approx") or d is None:
                continue
            sig = max(0.005, float(d) * 0.0005)
            obs.append(((p["x"], p["y"], p["z"]), float(d), 1.0 / (sig * sig), r["t"] - t_ref))
    if len({o[3] for o in obs}) < 2 or len(obs) < 8:
        return {"ok": False, "error": "needs at least two readings with 4 or more bodies each"}
    if guess is None:
        last = [r for r in readings if r["t"] == t_ref][0]
        f1 = locate(system, last["dists"], last["t"])
        first = min(readings, key=lambda r: r["t"])
        f0 = locate(system, first["dists"], first["t"], [f1["x"], f1["y"], f1["z"]] if f1.get("ok") else None)
        if not (f0.get("ok") and f1.get("ok")):
            return {"ok": False, "error": "could not place the ship at the first or last reading"}
        dt = t_ref - first["t"]
        guess = [f1["x"], f1["y"], f1["z"]] + [(f1[k] - f0[k]) / dt for k in ("x", "y", "z")]
    x = list(guess)
    for _ in range(iters):
        n = 6
        jtj = [[0.0] * n for _ in range(n)]
        jtr = [0.0] * n
        for p, d, w, dt in obs:
            v = [x[k] + x[3 + k] * dt - p[k] for k in range(3)]
            r = math.sqrt(sum(c * c for c in v)) or 1e-9
            u = [c / r for c in v]
            jrow = u + [c * dt for c in u]
            res = r - d
            for i in range(n):
                jtr[i] += w * jrow[i] * res
                for j in range(n):
                    jtj[i][j] += w * jrow[i] * jrow[j]
        for i in range(n):
            jtj[i][i] += 1e-12 * (jtj[i][i] + 1.0)
        step = _solve_n(jtj, jtr)
        if step is None:
            break
        x = [x[i] - step[i] for i in range(n)]
        if max(abs(c) for c in step) < 1e-9:
            break
    cov = _inverse(jtj)
    vel = x[3:]
    sp = math.sqrt(sum(c * c for c in vel))
    dir_err = None
    if cov and sp > 1e-12:
        vv = sum(cov[3 + k][3 + k] for k in range(3))
        dir_err = math.degrees(math.atan2(math.sqrt(max(vv, 0.0)), sp))
    g = grid(system)
    return {"ok": True, "t": t_ref, "x": x[0], "y": x[1], "z": x[2], "grid": to_grid(g, x[0], x[1], x[2]),
            "vel_ls_s": vel, "speed_ls_s": sp, "heading": [c / sp for c in vel] if sp > 1e-12 else None,
            "heading_err_deg": dir_err, "readings": len(readings), "distances": len(obs)}


def _solve_n(a: list, b: list) -> list | None:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[piv][c]) < 1e-300:
            return None
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] for i in range(n)]


def _inverse(a: list) -> list | None:
    n = len(a)
    cols = [_solve_n(a, [1.0 if k == i else 0.0 for k in range(n)]) for i in range(n)]
    if any(c is None for c in cols):
        return None
    return [[cols[j][i] for j in range(n)] for i in range(n)]


NAVDIST = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EDPilot", "navdist.json")
TRACK_MAX = 30
MOTION_WINDOW = 30.0             # seconds of readings fitted together for the heading (steady flight)
ALIGN_WINDOW = 120.0             # after a turn ends: every reading since then, up to this


def fix_from_panel(data_dir: str | None, store: dict | None = None, jdir: str | None = None,
                   path: str | None = None, max_age: float = 600.0, since: float = 0.0) -> dict:
    """Read the Navigation panel distances the pilot wrote (navdist.json: {time, address, rows:[{name, text}]}),
    place the ship and add the fix to the system's track (gridtrack.json in the data folder)."""
    try:
        with open(path or NAVDIST, encoding="utf-8") as f:
            nd = json.load(f)
    except (OSError, ValueError):
        return {"ok": False, "error": "no Navigation panel reading yet"}
    t = float(nd.get("time") or 0)
    if time.time() - t > max_age:
        return {"ok": False, "error": "the last Navigation panel reading is old"}
    store = store if store is not None else load(data_dir, jdir)
    sysd = store.get(str(nd.get("address")))
    if not sysd:
        return {"ok": False, "error": "the reading's system has no bodies known"}
    dists = {}
    for r in nd.get("rows") or []:
        bid = match_body(sysd, r.get("name"))
        d = r.get("ls") if isinstance(r.get("ls"), (int, float)) else parse_distance(r.get("text"))
        if bid is not None and d is not None:
            dists[bid] = d
    if nd.get("altitude_body") and isinstance(nd.get("altitude_m"), (int, float)):
        # Near a planet: its radius plus the altitude Status.json gives, an exact distance to its centre.
        bid = match_body(sysd, nd["altitude_body"])
        rad = (sysd.get("bodies", {}).get(str(bid)) or {}).get("Radius") if bid is not None else None
        if rad:
            dists[bid] = (float(rad) + float(nd["altitude_m"])) / LS
    track = _read_track(data_dir, nd.get("address"))
    guess = None
    if track:
        last = track[-1]
        vel = track_velocity(track) or [0, 0, 0]
        guess = [last[k] + vel[i] * (t - last["t"]) for i, k in enumerate(("x", "y", "z"))]
    f = locate(sysd, dists, t, guess)
    if f.get("ok") and data_dir and not any(abs(p["t"] - t) < 1e-6 for p in track):
        track.append({"t": t, "x": f["x"], "y": f["y"], "z": f["z"], "rms_ls": f["rms_ls"], "n": f["bodies"],
                      "d": {str(k): v for k, v in dists.items()}})
        _write_track(data_dir, nd.get("address"), track[-TRACK_MAX:])
    f["address"] = nd.get("address")
    f["rows"] = [{"name": r.get("name"), "text": r.get("text")} for r in nd.get("rows") or []]
    # Heading: fit the ship's point and velocity to every distance of the readings in the last 30 s,
    # each against where its body was at that reading's moment.
    # Only readings after `since` (the end of the last turn): the fit assumes straight flight.
    # With `since` every reading after it counts (up to ALIGN_WINDOW): straight flight is known there.
    win = ALIGN_WINDOW if since > 0 else MOTION_WINDOW
    recent = [p for p in track if t - p["t"] <= win and p["t"] >= since and p.get("d")]
    if len(recent) >= 2 and recent[-1]["t"] - recent[0]["t"] >= 2:
        m = solve_motion(sysd, [{"t": p["t"], "dists": {int(k): v for k, v in p["d"].items()}} for p in recent])
        if m.get("ok"):
            f["motion"] = {k: m[k] for k in ("vel_ls_s", "speed_ls_s", "heading", "heading_err_deg", "readings")}
    return f


def course_check(data_dir: str | None, jdir: str | None = None, since: float = 0.0) -> dict:
    """For the autopilot while supercruise assist flies: the ship's point from the last Navigation panel
    reading, its heading from the readings of the last 30 s, and the line to the locked destination's
    point on arrival. Says how far the heading is off that line and whether the ship is closing."""
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    store = load(data_dir, jdir)
    use_sc_fit(data_dir)
    f = fix_from_panel(data_dir, store, jdir, max_age=120, since=since)
    if not f.get("ok"):
        return f
    addr = f.get("address")
    sysd = store.get(str(addr)) or {}
    st = _status(jdir)
    dest = st.get("Destination") if isinstance(st.get("Destination"), dict) else None
    if not dest or dest.get("System") != addr:
        return {"ok": False, "error": "no destination locked in this system", "fix": f}
    t = f["t"]
    pos = positions(sysd, t)
    did, dp = dest.get("Body"), None
    if isinstance(did, int) and did in pos and not pos[did].get("approx"):
        dp = (pos[did]["x"], pos[did]["y"], pos[did]["z"])
    else:
        s = _known_stations(jdir, addr).get(str(dest.get("Name_Localised") or dest.get("Name") or "").lower()) or {}
        pr = _station_proxy(sysd, s.get("ls_from_star"), t) if s.get("ls_from_star") else None
        if pr:
            did, dp = pr["id"], (pos[pr["id"]]["x"], pos[pr["id"]]["y"], pos[pr["id"]]["z"])
    if dp is None:
        return {"ok": False, "error": "the destination's point is not known", "fix": f}
    mo = f.get("motion") or {}
    c = course(sysd, (f["x"], f["y"], f["z"]), mo.get("vel_ls_s"), did, dp, t)
    g = grid(sysd)
    out = {"ok": True, "t": t, "grid": f["grid"], "error_ls": f.get("error_ls"), "bodies": f.get("bodies"),
           "to": dest.get("Name_Localised") or dest.get("Name"), "to_grid": to_grid(g, *c["to"]),
           "ls": round(c["ls"], 2), "eta_s": c["eta_s"], "readings": mo.get("readings", 1)}
    for k in ("off_line_deg", "closing_ls_s", "speed_ls_s"):
        if k in c:
            out[k] = round(c[k], 3)
    if mo.get("heading_err_deg") is not None:
        out["heading_err_deg"] = round(mo["heading_err_deg"], 3)
    if mo.get("heading"):
        out["heading"] = mo["heading"]
    out["dir"] = _unit(c["line"])                       # unit vector from the ship to the destination on arrival
    # Distance to the destination: the panel's own figure for it when it lists it (a station's grid point is
    # only its host body's), else the grid's.
    pk = _panel_km(f.get("rows"), out["to"])
    out["dest_km"] = round(pk if pk is not None else c["ls"] * LS / 1000.0, 2)
    out["dest_km_src"] = "panel" if pk is not None else "grid"
    return out


def _panel_km(rows: Any, name: Any) -> float | None:
    """The destination's distance in km from the Navigation panel rows ({name, text}), by name."""
    q = " ".join(str(name or "").lower().split())
    if not q:
        return None
    for r in rows or []:
        n = " ".join(str(r.get("name") or "").lower().split())
        if n and (n == q or n.startswith(q) or q.startswith(n) and len(n) >= 6):
            d = parse_distance(r.get("text"))
            if d is not None:
                return d * LS / 1000.0
    return None


def panel_dest(jdir: str | None = None, path: str | None = None, max_age: float = 120.0) -> dict:
    """The locked destination's distance from the last Navigation panel reading, in km. For the last stretch to
    a station in normal space, where a grid fix is too coarse: the panel prints the station's own distance."""
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    try:
        with open(path or NAVDIST, encoding="utf-8") as fh:
            nd = json.load(fh)
    except (OSError, ValueError):
        return {"ok": False, "error": "no Navigation panel reading yet"}
    if time.time() - float(nd.get("time") or 0) > max_age:
        return {"ok": False, "error": "the last Navigation panel reading is old"}
    dest = _status(jdir).get("Destination")
    name = (dest or {}).get("Name_Localised") or (dest or {}).get("Name") if isinstance(dest, dict) else None
    if not name:
        return {"ok": False, "error": "no destination locked"}
    km = _panel_km(nd.get("rows"), name)
    if km is None:
        return {"ok": False, "error": f"{name} is not in the panel reading", "to": name}
    return {"ok": True, "to": name, "km": round(km, 2), "t": nd.get("time")}


# ---------------------------------------------------------------- pointing the ship by the grid
#
# The method (2026-12-10): the grid is the ship's GPS. Fly forward, see how the ship's x, y, z changes
# against the bodies' and the destination's own moving x, y, z: that trajectory is where the nose points.
# Turn toward the destination's coordinates, then switch on supercruise assist. No compass.
#
# The trajectory gives the nose's direction but not which way is the ship's "up". So the first time, one
# short pitch up and one short yaw right are each followed by a fresh heading: the way the nose moved is the
# ship's up and right on the grid, and the angle over the time held is each turn rate. From then on every
# turn is worked out (pitch, then yaw) and checked by a new heading, and the axes are carried through each
# turn and squared up against every measured heading.

ALIGN_FILE = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EDPilot", "align.json")
ALIGN_TOL = 3.0          # degrees off the line that count as pointed at the destination
ALIGN_HEAD_ERR = 3.0     # a heading is used only when known to this many degrees
ALIGN_CAL_MS = 1500      # first pitch and yaw holds
ALIGN_MAX_MS = 8000      # longest single hold; a bigger turn is finished on the next step
ALIGN_MAX_TURNS = 10


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v] if n > 1e-15 else None


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b)))))


def _perp(v, n):
    """v with its part along unit n taken out, made unit."""
    d = _dot(v, n)
    return _unit([v[k] - d * n[k] for k in range(3)])


def ship_axes(h0, h1, pitch_s, h2, yaw_s) -> dict | None:
    """The ship's axes on the grid from three headings: before, after a pitch-up hold of pitch_s, after a
    yaw-right hold of yaw_s. 'up' is where pitch up moves the nose, 'right' where yaw right moves it."""
    h0, h1, h2 = _unit(h0), _unit(h1), _unit(h2)
    if not (h0 and h1 and h2):
        return None
    ap, ay = _angle(h0, h1), _angle(h1, h2)
    if ap < 1.0 or ay < 1.0:
        return {"ok": False, "pitch_deg": ap, "yaw_deg": ay}
    up = _perp([h1[k] - h0[k] for k in range(3)], h0)     # the way the nose went on pitch up
    rmeas = _perp([h2[k] - h1[k] for k in range(3)], h1)  # the way it went on yaw right
    fwd = h2
    r = math.radians(ap)                                  # up turned with the pitch: up1 = cos a up - sin a h0
    up = _perp([math.cos(r) * up[k] - math.sin(r) * h0[k] for k in range(3)], fwd)   # yaw keeps it; square it up
    right = _unit(_cross(fwd, up))
    if _dot(right, rmeas) < 0:
        right = [-c for c in right]
    return {"ok": True, "fwd": fwd, "up": up, "right": right,
            "pitch_dps": ap / pitch_s, "yaw_dps": ay / yaw_s}


def turn_to(ax: dict, target) -> dict:
    """Pitch then yaw that put the nose on the unit vector target, as key holds, and the axes after them."""
    d = _unit(target)
    f, u, r = _dot(ax["fwd"], d), _dot(ax["up"], d), _dot(ax["right"], d)
    p = math.degrees(math.atan2(u, f))                    # pitch: brings the target into the fwd-right plane
    y = math.degrees(math.atan2(r, math.hypot(f, u)))     # then yaw onto it
    out = {"off_deg": _angle(ax["fwd"], d), "pitch_deg": p, "yaw_deg": y, "keys": []}
    lead = float(ax.get("lead_ms") or 0)                 # learned: what a hold loses to the ship's spin-up
    ms_p = min(ALIGN_MAX_MS, round(abs(p) / ax["pitch_dps"] * 1000 + lead)) if ax["pitch_dps"] > 0 and abs(p) >= 0.3 else 0
    ms_y = min(ALIGN_MAX_MS, round(abs(y) / ax["yaw_dps"] * 1000 + lead)) if ax["yaw_dps"] > 0 and abs(y) >= 0.3 else 0
    if ms_p >= 60:
        out["keys"].append({"action": "PitchUpButton" if p > 0 else "PitchDownButton", "ms": ms_p})
    if ms_y >= 60:
        out["keys"].append({"action": "YawRightButton" if y > 0 else "YawLeftButton", "ms": ms_y})
    # Axes after the holds actually sent (a capped hold turns less).
    pa = math.radians(math.copysign(max(0.0, ms_p - lead) / 1000 * ax["pitch_dps"], p)) if ms_p >= 60 else 0.0
    ya = math.radians(math.copysign(max(0.0, ms_y - lead) / 1000 * ax["yaw_dps"], y)) if ms_y >= 60 else 0.0
    fw, up, rt = ax["fwd"], ax["up"], ax["right"]
    fw1 = [math.cos(pa) * fw[k] + math.sin(pa) * up[k] for k in range(3)]
    up1 = [math.cos(pa) * up[k] - math.sin(pa) * fw[k] for k in range(3)]
    fw2 = [math.cos(ya) * fw1[k] + math.sin(ya) * rt[k] for k in range(3)]
    rt2 = [math.cos(ya) * rt[k] - math.sin(ya) * fw1[k] for k in range(3)]
    out["after"] = dict(ax, fwd=fw2, up=up1, right=rt2)
    return out


def align_step(state: dict, c: dict, now: float | None = None) -> tuple[dict, dict]:
    """One step of pointing the ship at the destination. state: what has been measured so far (from
    align_start). c: course_check's answer since the last turn ended (heading, heading_err_deg, dir).
    Returns (action, new state). Actions: read (another panel reading is needed), turn (send the keys, then
    align_mark), aligned, fail."""
    st = dict(state)
    tol = float(st.get("tol") or ALIGN_TOL)
    h, err, d = c.get("heading"), c.get("heading_err_deg"), c.get("dir")
    if not c.get("ok") or not d:
        return {"do": "read", "why": c.get("error") or "no course"}, st
    if not h or err is None or err > ALIGN_HEAD_ERR:
        return {"do": "read", "why": "heading not known well enough yet" if h else "heading needs another reading"}, st
    h = _unit(h)
    off = _angle(h, d)
    phase = st.get("phase") or "h0"
    ax = st.get("axes")
    if phase != "hp" and phase != "hy" and off <= tol:
        st["phase"] = "done"
        return {"do": "aligned", "off_deg": round(off, 2), "heading_err_deg": round(err, 2)}, st
    if st.get("turns", 0) >= ALIGN_MAX_TURNS:
        return {"do": "fail", "why": f"still {off:.1f} degrees off after {ALIGN_MAX_TURNS} turns"}, st

    def turn(keys, why, nxt):
        st["phase"], st["since"], st["turns"] = nxt, None, st.get("turns", 0) + 1
        st["sent"] = keys
        return {"do": "turn", "keys": keys, "why": why, "off_deg": round(off, 2)}, st

    if phase == "h0" and not ax:
        st["h0"] = h
        ms = int(st.get("cal_ms") or ALIGN_CAL_MS)
        return turn([{"action": "PitchUpButton", "ms": ms}], "measure the pitch: hold pitch up", "hp")
    if phase == "hp":
        ms = int(st["sent"][0]["ms"])
        if _angle(st["h0"], h) < 1.0:                     # barely moved: hold longer
            if ms * 2 > ALIGN_MAX_MS:
                return {"do": "fail", "why": "pitch up does not turn the ship"}, st
            st["h0"] = h
            return turn([{"action": "PitchUpButton", "ms": ms * 2}], "pitch hold too short, longer", "hp")
        st["h1"], st["pitch_ms"] = h, ms
        return turn([{"action": "YawRightButton", "ms": int(st.get("cal_ms") or ALIGN_CAL_MS)}], "measure the yaw: hold yaw right", "hy")
    if phase == "hy":
        ms = int(st["sent"][0]["ms"])
        if _angle(st["h1"], h) < 1.0:
            if ms * 2 > ALIGN_MAX_MS:
                return {"do": "fail", "why": "yaw right does not turn the ship"}, st
            st["h1"] = h
            return turn([{"action": "YawRightButton", "ms": ms * 2}], "yaw hold too short, longer", "hy")
        ax = ship_axes(st["h0"], st["h1"], st["pitch_ms"] / 1000, h, ms / 1000)
        if not ax or not ax.get("ok"):
            return {"do": "fail", "why": "could not work out the ship's axes"}, st
        st["axes"] = ax
        if off <= tol:
            st["phase"] = "done"
            return {"do": "aligned", "off_deg": round(off, 2), "heading_err_deg": round(err, 2)}, st
    else:
        # After a turn: the measured heading is the truth. Learn the rates from how far it really turned,
        # then square the carried axes up against it.
        prev, pred = st.get("prev_fwd"), ax.get("fwd")
        if prev and pred:
            want, got = _angle(prev, pred), _angle(prev, h)
            if want > 5:
                k = max(0.5, min(2.0, got / want))
                ax["pitch_dps"] *= 0.5 + 0.5 * k
                ax["yaw_dps"] *= 0.5 + 0.5 * k
            elif want > 0.5:
                # Small turns show the spin-up: short holds fall short (or run on). Learn a lead per hold.
                k = got / want
                if k < 0.8:
                    ax["lead_ms"] = min(500.0, float(ax.get("lead_ms") or 0) + 60)
                elif k > 1.25:
                    ax["lead_ms"] = max(-300.0, float(ax.get("lead_ms") or 0) - 60)
        up = _perp(ax["up"], h) or ax["up"]
        rt = _unit(_cross(h, up))
        if _dot(rt, ax["right"]) < 0:
            rt = [-v for v in rt]
        ax = dict(ax, fwd=h, up=up, right=rt)
    t = turn_to(ax, d)
    st["axes"] = t["after"]
    st["prev_fwd"] = h
    if not t["keys"]:
        st["phase"] = "done"
        return {"do": "aligned", "off_deg": round(off, 2), "heading_err_deg": round(err, 2)}, st
    return turn(t["keys"], f"turn to the destination: pitch {t['pitch_deg']:.1f}, yaw {t['yaw_deg']:.1f} degrees", "check")


def _align_load(path: str | None = None) -> dict:
    try:
        with open(path or ALIGN_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _align_save(st: dict, path: str | None = None) -> None:
    p = path or ALIGN_FILE
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    os.replace(p + ".tmp", p)


def align_start(tol: float = ALIGN_TOL, keep: bool = False, path: str | None = None) -> dict:
    """Begin pointing the ship. keep: reuse the axes and rates measured earlier this trip (a second, tighter
    pass) and only check the heading again."""
    old = _align_load(path) if keep else {}
    st = {"phase": "check" if old.get("axes") else "h0", "since": time.time(), "tol": tol, "turns": 0}
    if old.get("axes"):
        st["axes"] = old["axes"]
    _align_save(st, path)
    return {"ok": True, "phase": st["phase"], "tol": tol}


def align_mark(path: str | None = None) -> dict:
    """The keys of the last turn have been sent and the turn has ended: headings count from now."""
    st = _align_load(path)
    st["since"] = time.time()
    _align_save(st, path)
    return {"ok": True, "since": st["since"]}


def align_given_step(heading: list, direction: list, err: float, path: str | None = None) -> dict:
    """One align step with the heading measured another way: near a planet the ship's live latitude, longitude
    and altitude (Status.json) give its point in the planet's frame, two of them a few seconds apart its heading,
    and the port's latitude and longitude the direction to it. Same state and actions as align_cli_step."""
    st = _align_load(path)
    if not st:
        return {"do": "fail", "why": "align was not started"}
    c = {"ok": True, "heading": heading, "heading_err_deg": err, "dir": _unit(direction)}
    act, st = align_step(st, c)
    _align_save(st, path)
    return act


def align_cli_step(data_dir: str | None, jdir: str | None = None, path: str | None = None) -> dict:
    st = _align_load(path)
    if not st:
        return {"do": "fail", "why": "align was not started"}
    if st.get("since") is None:
        return {"do": "fail", "why": "the last turn was not marked as done (align mark)"}
    c = course_check(data_dir, jdir, since=float(st["since"]))
    act, st = align_step(st, c)
    _align_save(st, path)
    for k in ("dest_km", "ls", "grid"):
        if k in c:
            act[k] = c[k]
    return act


def _track_path(data_dir: str) -> str:
    return os.path.join(data_dir, "gridtrack.json")


def _read_track(data_dir: str | None, address: Any) -> list:
    if not data_dir:
        return []
    try:
        with open(_track_path(data_dir), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    return d.get("track", []) if d.get("address") == address else []


def _write_track(data_dir: str, address: Any, track: list) -> None:
    tmp = _track_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"address": address, "track": track}, f)
    os.replace(tmp, _track_path(data_dir))


# ---------------------------------------------------------------- orbits

def _solve_kepler(m: float, e: float) -> float:
    """Eccentric anomaly E for mean anomaly m (radians), by Newton's method."""
    ecc = m if e < 0.8 else math.pi
    for _ in range(50):
        f = ecc - e * math.sin(ecc) - m
        step = f / (1 - e * math.cos(ecc))
        ecc -= step
        if abs(step) < 1e-12:
            break
    return ecc


def orbit_offset(orb: dict, t: float) -> tuple[float, float, float]:
    """Position in metres of a body relative to what it orbits, at unix time t."""
    a, e = orb["SemiMajorAxis"], min(max(orb["Eccentricity"], 0.0), 0.999999)
    period = orb["OrbitalPeriod"]
    m_deg = orb["MeanAnomaly"]
    if period:
        m_deg += 360.0 * (t - orb["epoch"]) / period
    m = math.radians(m_deg % 360.0)
    ecc = _solve_kepler(m, e)
    nu = 2 * math.atan2(math.sqrt(1 + e) * math.sin(ecc / 2), math.sqrt(1 - e) * math.cos(ecc / 2))
    r = a * (1 - e * math.cos(ecc))
    i = math.radians(orb["OrbitalInclination"])
    node = math.radians(orb["AscendingNode"])
    u = nu + math.radians(orb["Periapsis"])
    x = r * (math.cos(node) * math.cos(u) - math.sin(node) * math.sin(u) * math.cos(i))
    y = r * (math.sin(node) * math.cos(u) + math.cos(node) * math.sin(u) * math.cos(i))
    z = r * math.sin(u) * math.sin(i)
    return x, y, z


def positions(system: dict, t: float | None = None) -> dict[int, dict]:
    """Every known body's position at time t (default now), in light seconds from the root."""
    t = time.time() if t is None else t
    bodies, parents = system.get("bodies", {}), system.get("parents", {})
    out: dict[int, dict] = {}

    def place(bid: int, depth: int = 0) -> tuple[tuple[float, float, float], bool]:
        if bid in out:
            p = out[bid]
            return (p["x"] * LS, p["y"] * LS, p["z"] * LS), p["approx"]
        body = bodies.get(str(bid)) or {}
        parent = parents.get(str(bid))
        if parent is None or depth > 20:
            # The root sits at the origin. Anything else with no known parent can't be placed
            # exactly, but an orbit still says how far it is from the origin.
            base, approx = (0.0, 0.0, 0.0), bid != 0
        else:
            base, approx = place(parent, depth + 1)
        orb = body.get("orbit")
        if orb:
            dx, dy, dz = orbit_offset(orb, t)
        else:
            dx = dy = dz = 0.0
            approx = approx or (parent is not None)
        pos = (base[0] + dx, base[1] + dy, base[2] + dz)
        out[bid] = {"x": pos[0] / LS, "y": pos[1] / LS, "z": pos[2] / LS, "approx": approx}
        return pos, approx

    for key in list(bodies):
        place(int(key))
    return out


def find(store: dict, query: Any) -> dict | None:
    """A system by address or name (any case)."""
    if query is None:
        return None
    q = str(query).strip()
    if q in store:
        return store[q]
    ql = q.lower()
    for s in store.values():
        if str(s.get("name") or "").lower() == ql:
            return s
    return None


def _short(name: str | None, system: str | None) -> str | None:
    if name and system and name.lower().startswith(system.lower() + " "):
        return name[len(system) + 1:]
    return name


def arrival_star(system: dict) -> int:
    """The star you arrive at (DistanceFromArrivalLS 0), else the root."""
    stars = [int(k) for k, b in system.get("bodies", {}).items()
             if b.get("kind") == "star" and b.get("DistanceFromArrivalLS") == 0]
    return min(stars) if stars else 0


def system_view(system: dict, t: float | None = None) -> dict:
    """A system's stars and planets with positions now, from the arrival star, nearest first.

    Barycentres and belt clusters are left out of the list: they place the others but
    are not somewhere to fly to.
    """
    t = time.time() if t is None else t
    pos = positions(system, t)
    origin = arrival_star(system)
    o = pos.get(origin, {"x": 0.0, "y": 0.0, "z": 0.0, "approx": False})
    rows = []
    for key, b in system.get("bodies", {}).items():
        bid = int(key)
        if b.get("kind") in ("barycentre", "ring"):
            continue
        p = pos.get(bid, {})
        x, y, z = p.get("x", 0.0) - o["x"], p.get("y", 0.0) - o["y"], p.get("z", 0.0) - o["z"]
        d = math.sqrt(x * x + y * y + z * z)
        sg, rad, rot = b.get("SurfaceGravity"), b.get("Radius"), b.get("RotationPeriod")
        rows.append({
            "id": bid, "name": b.get("BodyName") or f"Body {bid}",
            "short": _short(b.get("BodyName"), system.get("name")) or f"Body {bid}",
            "kind": b.get("kind"), "class": b.get("PlanetClass") or b.get("StarType"),
            "parent": system.get("parents", {}).get(key),
            "x_ls": round(x, 3), "y_ls": round(y, 3), "z_ls": round(z, 3),
            "from_arrival_ls": round(d, 3), "approx": bool(p.get("approx") or o.get("approx")),
            "has_orbit": bool(b.get("orbit")), "landable": b.get("Landable"),
            "gravity_g": round(sg / 9.80665, 2) if isinstance(sg, (int, float)) else None,
            "radius_km": round(rad / 1000) if isinstance(rad, (int, float)) else None,
            "rotation_h": round(rot / 3600, 2) if isinstance(rot, (int, float)) else None,
            "orbit_days": round(b["orbit"]["OrbitalPeriod"] / 86400, 2) if b.get("orbit") else None,
            "arrival_ls_at_scan": b.get("DistanceFromArrivalLS"),
        })
    rows.sort(key=lambda r: (r["from_arrival_ls"], r["id"]))
    return {"system": system.get("name"), "at": t, "origin_id": origin, "bodies": rows,
            "note": "Light seconds from the arrival star now, worked out from each body's orbit. "
                    "approx: a parent in the chain was never scanned, so the place is a guess."}


def distance(system: dict, a: Any, b: Any, t: float | None = None) -> float | None:
    """Light seconds between two bodies (by id or name) at time t."""
    pos = positions(system, t)

    def pick(q: Any) -> int | None:
        if isinstance(q, int) or (isinstance(q, str) and q.isdigit()):
            return int(q)
        ql = str(q).lower()
        for key, b in system.get("bodies", {}).items():
            n = str(b.get("BodyName") or "").lower()
            if n == ql or (_short(n, str(system.get("name") or "").lower()) or "") == ql:
                return int(key)
        return None

    ia, ib = pick(a), pick(b)
    if ia not in pos or ib not in pos:
        return None
    pa, pb = pos[ia], pos[ib]
    return math.sqrt((pa["x"] - pb["x"]) ** 2 + (pa["y"] - pb["y"]) ** 2 + (pa["z"] - pb["z"]) ** 2)


def text(view: dict, limit: int = 25) -> str:
    """A short spoken or printed summary."""
    rows = view.get("bodies") or []
    if not rows:
        return f"No scanned bodies known for {view.get('system') or 'that system'}. Scan it with the FSS first."
    lines = [f"{view['system']}: {len(rows)} bodies, light seconds from the arrival star now."]
    for r in rows[:limit]:
        extra = []
        if r.get("class"):
            extra.append(str(r["class"]))
        if r.get("landable"):
            extra.append(f"landable {r['gravity_g']} g")
        if r.get("approx"):
            extra.append("approx")
        lines.append(f"{r['short']}: {r['from_arrival_ls']:,.0f} ls" + (f" ({', '.join(extra)})" if extra else ""))
    if len(rows) > limit:
        lines.append(f"and {len(rows) - limit} more.")
    return "\n".join(lines)


def report(data_dir: str | None, system: Any = None, jdir: str | None = None, t: float | None = None) -> dict:
    """The bodies of `system` (name or address; default where you are now) with positions at time t."""
    store = load(data_dir, jdir)
    if not system:
        import ed_territory_core as core
        here = core.last_location() or {}
        system = here.get("SystemAddress") or here.get("StarSystem")
    found = find(store, system)
    if not found:
        return {"system": str(system or ""), "at": time.time() if t is None else t, "bodies": [],
                "known_systems": len(store),
                "note": "No scans of that system in the journal. Scan it with the FSS (or honk) first."}
    view = system_view(found, t)
    view["known_systems"] = len(store)
    return view


# ---------------------------------------------------------------- tours

TOUR_FILE = "tour.json"
DWELL_MIN = 5.0                 # minutes spent at each stop (scan, land, look) before moving on
WHERE_EVENTS = ("FSDJump", "Location", "CarrierJump", "SupercruiseExit", "ApproachBody", "Docked", "Touchdown")


# ---------------------------------------------------------------- supercruise speed from past legs
#
# Speed is distance over time. Every supercruise leg in the journals starts and ends at a known point on its
# system's grid (an arrival star after a jump, a station undocked from, a body lifted off from or dropped
# at) with a timestamp at each end, so each one measures how long this ship takes to cover that distance.
# Fitted over all legs, that replaces the generic guess in sc_minutes.

SC_FILE = "sc_speed.json"
SC_FORMS = ("sqrt", "log")
SC_QUANTILE = 0.3              # the model sits where about 30% of past legs were faster


def sc_legs(data_dir: str | None, jdir: str, fetch: bool = True, max_systems: int = 60) -> list[dict]:
    """Every supercruise leg with both ends on a known point: {system, from, to, ls, s, t}."""
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime)
    raw, place, start = [], None, None
    for path in files:
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"event":"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                e = ev.get("event")
                if e == "FSDJump":
                    place = None
                    start = {"kind": "star", "ev": ev}
                elif e == "SupercruiseEntry":
                    start = {"kind": "place", "ev": ev, "place": place} if place else None
                elif e == "SupercruiseExit":
                    if start and ev.get("BodyType") not in (None, "Null") and ev.get("SystemAddress") == start["ev"].get("SystemAddress"):
                        raw.append((start, ev))
                    start = None
                    place = {"body_id": ev.get("BodyID"), "name": ev.get("Body"), "type": ev.get("BodyType")}
                elif e in ("Docked", "Undocked"):
                    place = {"station": ev.get("StationName"), "type": "Station"}
                elif e in ("Touchdown", "Liftoff", "ApproachBody") and isinstance(ev.get("BodyID"), int):
                    place = {"body_id": ev["BodyID"], "name": ev.get("Body"), "type": "Planet"}
                elif e in ("Shutdown", "Died", "Resurrect", "LoadGame", "Location"):
                    start = None
                    if e == "Location":
                        place = ({"station": ev.get("StationName"), "type": "Station"} if ev.get("Docked")
                                 else {"body_id": ev.get("BodyID"), "type": ev.get("BodyType")} if isinstance(ev.get("BodyID"), int) else None)
    store = load(data_dir, jdir)
    addrs = []
    for st, ex in raw:
        a = ex.get("SystemAddress")
        if isinstance(a, int) and a not in addrs:
            addrs.append(a)
    if fetch and data_dir:
        for a in addrs[:max_systems]:
            ensure_spansh(data_dir, a, store=store, wait=True)
        store = load(data_dir, jdir)
    known_cache: dict = {}
    out = []
    for st, ex in raw:
        a = ex["SystemAddress"]
        sysd = store.get(str(a))
        if not sysd or not sysd.get("bodies"):
            continue
        t0, t1 = _ts(st["ev"].get("timestamp")), _ts(ex.get("timestamp"))
        if not t0 or not t1 or t1 <= t0:
            continue
        if a not in known_cache:
            known_cache[a] = _known_stations(jdir, a)
        def point(pl: dict | None, t: float) -> tuple | None:
            if not pl:
                return None
            pos = positions(sysd, t)
            if pl.get("station"):
                s = known_cache[a].get(str(pl["station"]).lower()) or {}
                pr = _station_proxy(sysd, s.get("ls_from_star"), t) if s.get("ls_from_star") else None
                bid = pr["id"] if pr else None
            elif pl.get("type") == "Station":
                s = known_cache[a].get(str(pl.get("name") or "").lower()) or {}
                pr = _station_proxy(sysd, s.get("ls_from_star"), t) if s.get("ls_from_star") else None
                bid = pr["id"] if pr else None
            else:
                bid = pl.get("body_id")
            p = pos.get(int(bid)) if bid is not None else None
            return None if p is None or p.get("approx") else (p["x"], p["y"], p["z"])
        if st["kind"] == "star":
            p0 = positions(sysd, t0).get(arrival_star(sysd))
            p0 = None if p0 is None or p0.get("approx") else (p0["x"], p0["y"], p0["z"])
        else:
            p0 = point(st.get("place"), t0)
        p1 = point({"body_id": ex.get("BodyID"), "name": ex.get("Body"), "type": ex.get("BodyType")}, t1)
        if p0 is None or p1 is None:
            continue
        out.append({"system": ex.get("StarSystem"), "from": st["kind"], "to": ex.get("Body"), "ls": math.dist(p0, p1),
                    "s": t1 - t0, "t": t1})
    return out


OUTCOMES = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EDPilot", "memory", "outcomes.jsonl")
SC_ASSIST_MIN = 5              # assisted legs needed before the fit uses only them


def _assist_times(path: str | None = None) -> list[float]:
    """When the pilot finished a leg flown by supercruise assist (goto or tour-leg outcomes that worked)."""
    out = []
    try:
        fh = open(path or OUTCOMES, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for line in fh:
            if '"ok"' not in line or "supercruise assist" not in line:
                continue
            try:
                r = json.loads(line)
                if r.get("result") == "ok" and r.get("action") in ("goto", "tour-leg"):
                    out.append(time.mktime(time.strptime(str(r["time"])[:19], "%Y-%m-%dT%H:%M:%S")))   # local time
            except (ValueError, KeyError, OverflowError):
                continue
    return out


def _sc_model(form: str, a: float, b: float, c: float, ls: float) -> float:
    """Seconds for a leg of ls light seconds."""
    if form == "sqrt":
        return a + b * math.sqrt(max(ls, 0.0))
    return a + b * math.log1p(max(ls, 0.0) / c)


def sc_calibrate(data_dir: str | None, jdir: str, fetch: bool = True) -> dict:
    """Fit seconds against distance over this commander's legs and save it (sc_speed.json). Legs from a
    jump that drop at the arrival star within 20 s are left out. A leg can only be slower than the ship can fly
    (waiting or scanning in supercruise, an interdiction, a detour, a dropped and resumed approach), never
    faster, so the fit follows the fast edge: the model is beaten by about SC_QUANTILE of the legs."""
    legs = [l for l in sc_legs(data_dir, jdir, fetch) if l["ls"] >= 1.0 and l["s"] >= 5]
    # Supercruise assist always flies (12-10), so fit on the legs it flew once there are enough: a leg
    # whose drop came up to 5 minutes before a goto or tour-leg outcome that worked (docking comes after).
    done = _assist_times()
    for l in legs:
        l["assist"] = any(0 <= d - l["t"] <= 300 for d in done)
    assisted = [l for l in legs if l["assist"]]
    mixed = len(assisted) < SC_ASSIST_MIN
    if not mixed:
        legs = assisted
    if len(legs) < 5:
        return {"ok": False, "error": f"only {len(legs)} usable supercruise legs", "legs": legs}
    lns = [(l["ls"], math.log(l["s"])) for l in legs]
    def score(f, a, b, c):
        tot = 0.0               # pinball loss on log seconds at SC_QUANTILE
        for x, y in lns:
            r = y - math.log(max(_sc_model(f, a, b, c, x), 1.0))
            tot += SC_QUANTILE * r if r >= 0 else (SC_QUANTILE - 1.0) * r
        return tot / len(lns)
    best = None
    for f in SC_FORMS:
        for c in ((1.0,) if f == "sqrt" else (10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0)):
            for a in range(0, 121, 4):
                for bi in range(1, 400):
                    b = bi * (0.25 if f == "sqrt" else 1.0)
                    sc = score(f, a, b, c)
                    if best is None or sc < best[0]:
                        best = (sc, f, float(a), b, c)
    sc, f, a, b, c = best
    res = []
    for l in legs:
        m = _sc_model(f, a, b, c, l["ls"])
        res.append(round((m - l["s"]) / l["s"] * 100, 1))
    longest = sorted(l["ls"] for l in legs)
    supported = longest[-5] if len(longest) >= 5 else longest[-1]     # 5 legs at least this long
    faster = sum(1 for l in legs if l["s"] < _sc_model(f, a, b, c, l["ls"]))
    out = {"ok": True, "form": f, "a": a, "b": b, "c": c, "legs": len(legs), "assist_only": not mixed, "assist_legs": len(assisted), "quantile": SC_QUANTILE, "supported_ls": round(supported, 1),
           "legs_faster_than_model": faster, "median_err_pct": round(sorted(abs(x) for x in [((_sc_model(f, a, b, c, l["ls"]) - l["s"]) / l["s"] * 100) for l in legs])[len(legs) // 2], 1),
           "updated": time.time(), "range_ls": [round(min(l["ls"] for l in legs), 1), round(max(l["ls"] for l in legs), 1)]}
    if data_dir:
        tmp = os.path.join(data_dir, SC_FILE + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
        os.replace(tmp, os.path.join(data_dir, SC_FILE))
    out["legs_list"] = legs
    out["residual_pct"] = res
    return out


_SC_FIT: dict = {}


def use_sc_fit(data_dir: str | None) -> None:
    """Load the commander's fitted supercruise times for sc_minutes (call when the data folder is known)."""
    global _SC_FIT
    try:
        with open(os.path.join(data_dir or "", SC_FILE), encoding="utf-8") as fh:
            fit = json.load(fh)
        _SC_FIT = fit if fit.get("ok") else {}
    except (OSError, ValueError):
        _SC_FIT = {}


def sc_minutes(ls: float) -> float:
    """Rough supercruise minutes for a hop of this many light seconds, assist flying.
    Measured 2026-12-10: 3,036 ls took about 4.5 min from SUPERCRUISE ASSIST ACTIVE to orbit. The old
    0.5 + sqrt/40 (the market planner's model) said 1.9 min for that."""
    guess = 1.0 + math.sqrt(max(0.0, float(ls))) / 15.0
    if _SC_FIT:
        fit = _sc_model(_SC_FIT["form"], _SC_FIT["a"], _SC_FIT["b"], _SC_FIT["c"], float(ls)) / 60.0
        if float(ls) <= float(_SC_FIT.get("supported_ls") or 0):
            return fit                   # inside the distances this ship has flown often enough
        return max(fit, guess)           # beyond them, never faster than the guess
    return guess


def where(jdir: str | None = None) -> dict:
    """The ship's last known place: system, and the body or station it was last at.

    No file gives the ship's position inside a system, so the last body it arrived at,
    approached, docked or landed on stands in for it.
    """
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime, reverse=True)[:5]
    left = False
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            # Undocked or Liftoff after the last Docked or Touchdown: the ship has left (12-10: edgoto said
            # "already docked" while the ship was in supercruise far from the station).
            if '"Undocked"' in line or '"Liftoff"' in line:
                left = True
                continue
            if not any(f'"{e}"' in line for e in WHERE_EVENTS):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") not in WHERE_EVENTS:
                continue
            out = {"event": ev["event"], "system": ev.get("StarSystem"), "address": ev.get("SystemAddress"),
                   "body_id": ev.get("BodyID"), "body": ev.get("Body") or ev.get("StationName"),
                   "body_type": ev.get("BodyType"), "time": _ts(ev.get("timestamp"))}
            if ev["event"] == "Docked":
                out["body_type"] = "Station"
            out["still_there"] = ev["event"] in ("Docked", "Touchdown") and not left
            if out["body_type"] == "Station" and isinstance(ev.get("DistFromStarLS"), (int, float)):
                out["station_ls"] = ev["DistFromStarLS"]
            return out
    return {}


def _pick_targets(rows: list[dict], targets: Any) -> list[dict]:
    if isinstance(targets, (list, tuple)):
        want = {str(t).lower() for t in targets}
        return [r for r in rows if r["short"].lower() in want or r["name"].lower() in want or str(r["id"]) in want]
    mode = str(targets or "landable").lower()
    if mode == "all":
        return list(rows)
    if mode == "stars":
        return [r for r in rows if r["kind"] == "star"]
    if mode == "planets":
        return [r for r in rows if r["kind"] == "planet"]
    return [r for r in rows if r.get("landable")]


def _path_len(order: list[int], dist) -> float:
    return sum(dist(a, b) for a, b in zip(order, order[1:]))


def _order(start: int, stops: list[int], dist) -> list[int]:
    """An open path from start through every stop: nearest neighbour, then 2-opt."""
    dist = functools.cache(dist)     # each distance places every body on its orbit: asked for once, Sol takes 0.3 s, not 36
    left, path = set(stops), [start]
    while left:
        nxt = min(left, key=lambda s: (dist(path[-1], s), s))
        path.append(nxt)
        left.remove(nxt)
    improved = True
    while improved:
        improved = False
        for i in range(1, len(path) - 1):
            for j in range(i + 1, len(path)):
                cand = path[:i] + path[i:j + 1][::-1] + path[j + 1:]
                if _path_len(cand, dist) < _path_len(path, dist) - 1e-6:
                    path, improved = cand, True
    return path


def _station_proxy(system: dict, station_ls: Any, at: float) -> dict | None:
    """The body a station probably orbits: the one whose distance from the arrival star, at the
    time the station's distance was read, is closest to it, if within 1% (at least 2 ls)."""
    if not isinstance(station_ls, (int, float)) or station_ls <= 0:
        return None
    view = system_view(system, at)
    best = min((r for r in view["bodies"] if r["kind"] == "planet" and not r["approx"]),
               key=lambda r: abs(r["from_arrival_ls"] - station_ls), default=None)
    if not best:
        return None
    off = abs(best["from_arrival_ls"] - station_ls)
    return {"id": best["id"], "short": best["short"], "off": off} if off <= max(2.0, 0.01 * station_ls) else None


def tour(data_dir: str | None, system: Any = None, targets: Any = "landable", jdir: str | None = None,
         t: float | None = None, dwell_min: float = DWELL_MIN, save: bool = True) -> dict:
    """Plan the shortest visit to several bodies of one system, starting where the ship is.

    Each leg's distance is worked out with the target where it will be when the ship
    gets there (bodies keep moving while you fly). The result names each body as the
    Navigation panel does, so the pilot can lock it (ednavlock.ps1 -Name) and let
    supercruise assist fly the leg.
    """
    t = time.time() if t is None else t
    store = load(data_dir, jdir)
    here = where(jdir)
    sysd = find(store, system or here.get("address") or here.get("system"))
    if not sysd:
        return {"ok": False, "error": "No scans of that system in the journal. Scan it with the FSS (or honk) first."}
    view = system_view(sysd, t)
    rows = view["bodies"]
    by_id = {r["id"]: r for r in rows}
    in_system = here.get("address") is not None and store.get(str(here["address"])) is sysd
    START = -1
    anchor = view["origin_id"]       # the body the start sits at (or measures from)
    station_ls = None                # set when only the station's distance from the star is known
    start_name = by_id.get(anchor, {}).get("short")
    note = None
    if in_system and here.get("body_id") in by_id:
        anchor, start_name = here["body_id"], by_id[here["body_id"]]["short"]
    elif in_system and here.get("body_type") == "Station":
        start_name = here.get("body")
        proxy = _station_proxy(sysd, here.get("station_ls"), here.get("time") or t)
        if proxy is not None:
            anchor = proxy["id"]
            note = (f"{start_name} is placed at {proxy['short']}: its distance from the star "
                    f"({here['station_ls']:,.0f} ls) matched within {proxy['off']:,.1f} ls when you were there. "
                    "Stations have no orbit in the journal, so this is a best guess.")
        elif isinstance(here.get("station_ls"), (int, float)):
            station_ls = float(here["station_ls"])
            note = (f"{start_name} has no orbit in the journal and no body matches its distance from the star, "
                    f"so the first leg is a lower bound from its {station_ls:,.0f} ls.")
        else:
            note = f"{start_name}'s place is not known; the tour starts from the arrival star."
            start_name = by_id.get(anchor, {}).get("short")
    elif in_system:
        note = "Your last place in this system has no known orbit; the tour starts from the arrival star."
    else:
        note = "You are not in this system; the tour starts from its arrival star."
    # Already there: the body you are at, or the arrival star when the tour starts from it.
    at_start = anchor if (in_system and here.get("body_id") == anchor) or         (anchor == view["origin_id"] and station_ls is None and note and "arrival star" in note) else None
    stops = [r["id"] for r in _pick_targets(rows, targets) if r["id"] != at_start]
    if not stops:
        return {"ok": False, "system": sysd.get("name"), "error": "No bodies match. Try targets planets, stars or all, "
                "or name the bodies.", "start": here}

    def pos_at(bid: int, when: float) -> tuple[float, float, float]:
        p = positions(sysd, when)[anchor if bid == START else bid]
        return p["x"], p["y"], p["z"]

    def hop(a: int, b: int, dep: float, arr: float) -> float:
        if a == START and station_ls is not None:
            return abs(by_id[b]["from_arrival_ls"] - station_ls)
        return math.dist(pos_at(a, dep), pos_at(b, arr))

    order = _order(START, stops, lambda a, b: hop(a, b, t, t))
    legs, clock, total_ls = [], t, 0.0
    for a, b in zip(order, order[1:]):
        # Where the target is when the ship gets there: iterate twice on the travel time.
        ls = hop(a, b, clock, clock)
        for _ in range(2):
            ls = hop(a, b, clock, clock + sc_minutes(ls) * 60)
        mins = sc_minutes(ls)
        r = by_id[b]
        legs.append({"n": len(legs) + 1, "from": start_name if a == START else by_id[a]["short"],
                     "to": r["short"], "lock_name": r["name"], "body_id": b, "ls": round(ls, 2),
                     "minutes": round(mins, 1), "kind": r["kind"], "class": r["class"],
                     "landable": r.get("landable"), "gravity_g": r.get("gravity_g"), "approx": r["approx"]})
        total_ls += ls
        clock += (mins + dwell_min) * 60
    start_id = anchor
    start_note = note
    plan = {"ok": True, "system": sysd.get("name"), "address": next(a for a, s in store.items() if s is sysd),
            "created": t, "start": {"id": start_id, "name": start_name},
            "targets": targets if isinstance(targets, str) else list(targets), "legs": legs,
            "total_ls": round(total_ls, 1), "total_minutes": round(sum(l["minutes"] for l in legs) + dwell_min * len(legs), 1),
            "note": start_note,
            "how": "Lock each leg's body in the left panel Navigation tab (ednavlock.ps1 -Name '<lock_name>' -Exact), "
                   "then supercruise assist flies it. Positions give order and distance, not steering: no file holds "
                   "the ship's place or heading inside a system."}
    if save and data_dir:
        try:
            with open(os.path.join(data_dir, TOUR_FILE), "w", encoding="utf-8") as fh:
                json.dump(plan, fh, indent=1)
        except OSError:
            pass
    return plan


def tour_next(data_dir: str | None, jdir: str | None = None) -> dict:
    """The saved tour with the legs already flown ticked off from the journal, and the next leg."""
    try:
        with open(os.path.join(data_dir or "", TOUR_FILE), encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError):
        return {"ok": False, "error": "No tour planned. Plan one first."}
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    reached: set[int] = set()
    addr = int(plan["address"])
    for path in sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime):
        try:
            if os.path.getmtime(path) < plan["created"] - 60:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"SupercruiseExit"' not in line and '"ApproachBody"' not in line and '"Touchdown"' not in line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("SystemAddress") == addr and (_ts(ev.get("timestamp")) or 0) >= plan["created"] \
                            and isinstance(ev.get("BodyID"), int):
                        reached.add(ev["BodyID"])
        except OSError:
            continue
    for leg in plan["legs"]:
        leg["done"] = leg["body_id"] in reached
    nxt = next((l for l in plan["legs"] if not l["done"]), None)
    plan["next"] = nxt
    plan["done_count"] = sum(1 for l in plan["legs"] if l["done"])
    return plan


def _ls_text(ls: float) -> str:
    if ls < 1e-6:
        return "beside the start"
    if ls < 1:
        return f"{ls * 299_792:,.0f} km"
    return f"{ls:,.1f} ls" if ls < 100 else f"{ls:,.0f} ls"


def tour_text(plan: dict, limit: int = 30) -> str:
    if not plan.get("ok"):
        return plan.get("error") or "No tour."
    legs = plan["legs"]
    head = (f"Tour of {plan['system']} from {plan['start']['name']}: {len(legs)} stops, "
            f"{plan['total_ls']:,.0f} ls, about {plan['total_minutes']:.0f} minutes with {DWELL_MIN:.0f} at each stop.")
    lines = [head] + ([plan["note"]] if plan.get("note") else [])
    for l in legs[:limit]:
        mark = "done " if l.get("done") else ""
        extra = f", landable {l['gravity_g']} g" if l.get("landable") else ""
        lines.append(f"{mark}{l['n']}. {l['to']}: {_ls_text(l['ls'])}, {l['minutes']} min ({l['class']}{extra})"
                     + (" approx" if l.get("approx") else ""))
    if plan.get("next"):
        lines.append(f"Next: lock {plan['next']['lock_name']}.")
    elif "next" in plan:
        lines.append("Tour finished.")
    return "\n".join(lines)


# ---------------------------------------------------------------- go to one place

STATION_EVENTS = ("Docked", "Location", "ApproachSettlement", "SupercruiseExit")


def _known_stations(jdir: str, address: int) -> dict[str, dict]:
    """Stations and settlements in one system seen in the journal: name -> facts."""
    out: dict[str, dict] = {}
    for path in sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if str(address) not in line or not any(f'"{e}"' in line for e in STATION_EVENTS):
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("SystemAddress") != address:
                        continue
                    kind = ev.get("event")
                    if isinstance(ev.get("MarketID"), int) and (ev.get("StationName") or ev.get("Name")):
                        nm = ev.get("StationName") or ev.get("Name")
                        out.setdefault(nm.lower(), {"name": nm})["market_id"] = ev["MarketID"]
                    if kind == "ApproachSettlement":
                        name = ev.get("Name")
                        if name:
                            out.setdefault(name.lower(), {"name": name})["body_id"] = ev.get("BodyID")
                            out[name.lower()].update(surface=True, body=ev.get("BodyName"))
                            if isinstance(ev.get("Latitude"), (int, float)) and isinstance(ev.get("Longitude"), (int, float)):
                                out[name.lower()].update(lat=ev["Latitude"], lon=ev["Longitude"])
                    elif kind in ("Docked", "Location") and (ev.get("StationName") or ev.get("Docked")):
                        name = ev.get("StationName")
                        if name:
                            r = out.setdefault(name.lower(), {"name": name})
                            if isinstance(ev.get("DistFromStarLS"), (int, float)):
                                r["ls_from_star"] = ev["DistFromStarLS"]
                            if ev.get("StationType"):
                                r["type"] = ev["StationType"]
                    elif kind == "SupercruiseExit" and ev.get("BodyType") == "Station" and ev.get("Body"):
                        out.setdefault(ev["Body"].lower(), {"name": ev["Body"]})["station_id"] = ev.get("BodyID")
        except OSError:
            continue
    return out


def facilities(sysd: dict | None, jdir: str | None, address: Any, t: float | None = None) -> list[dict]:
    """Every station, outpost, surface port and settlement known in a system, each with the body it is on
    or orbits: Spansh's list (fetched with the bodies) plus what the journal saw. A surface place carries
    its body; an orbital station's body is the one at its distance from the arrival star (how "orbits"),
    or failing a match within 1%, the nearest by that distance (how "near"). Fleet carriers are left out."""
    t = time.time() if t is None else t
    sysd = sysd or {}
    out: dict[str, dict] = {}
    for s in sysd.get("stations") or []:
        if isinstance(s, dict) and s.get("name"):
            out[s["name"].lower()] = dict(s, src="spansh")
    if jdir and isinstance(address, int):
        for k, s in _known_stations(jdir, address).items():
            r = out.setdefault(k, {"name": s["name"], "src": "journal"})
            for f in ("type", "ls_from_star", "body_id", "market_id"):
                if r.get(f) is None and s.get(f) is not None:
                    r[f] = s[f]
            if s.get("surface"):
                r["surface"] = True
    if not sysd.get("bodies"):
        return sorted(out.values(), key=lambda r: r["name"])
    view = system_view(sysd, t)
    by_id = {r["id"]: r for r in view["bodies"]}
    planets = [r for r in view["bodies"] if r["kind"] == "planet" and not r["approx"]]
    rows = []
    for r in out.values():
        r = dict(r)
        typ = str(r.get("type") or "").lower().replace(" ", "")
        r["surface"] = bool(r.get("surface")) or any(w in typ for w in SURFACE_TYPES)
        bid = r.get("body_id")
        if isinstance(bid, int) and bid in by_id:
            r["how"] = "on" if r["surface"] else "orbits"
        elif r.get("ls_from_star"):
            at = r.get("t") or t
            pr = _station_proxy(sysd, r["ls_from_star"], at)
            if pr:
                bid, r["how"] = pr["id"], "orbits"
            elif planets:
                v = system_view(sysd, at)["bodies"] if r.get("t") else view["bodies"]
                near = min((q for q in v if q["kind"] == "planet" and not q["approx"]),
                           key=lambda q: abs(q["from_arrival_ls"] - r["ls_from_star"]), default=None)
                if near:
                    bid, r["how"] = near["id"], "near"
        r["body_id"] = bid if isinstance(bid, int) and bid in by_id else None
        r["near"] = by_id[r["body_id"]]["short"] if r["body_id"] is not None else None
        r.pop("t", None)
        rows.append(r)
    rows.sort(key=lambda r: (r["body_id"] is None, r["surface"], r.get("ls_from_star") or 0, r["name"]))
    return rows


def _status(jdir: str) -> dict:
    try:
        with open(os.path.join(jdir, "Status.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def fix(data_dir: str | None, jdir: str | None = None, t: float | None = None) -> dict:
    """Where the ship is in the system frame, and the vector from it to every known body.

    The frame is the one positions() uses: light seconds from the system's root body, axes from the
    orbital elements in the journal scans. No file gives the ship's own coordinates in open space, so it
    is pinned to the best anchor there is, and the error of that anchor is said:
      near a planet, Status.json has Latitude, Longitude, Altitude and PlanetRadius: the ship is within
      PlanetRadius + Altitude of that body's centre (the body's spin phase is not in the journal, so
      the direction from the centre is unknown);
      otherwise the last arrival in the journal (SupercruiseExit, ApproachBody, Docked, Touchdown) puts
      it at that body, or at a station's matching planet (a station's own orbit is not in the journal),
      within the drop distance (about 0.1 ls).
    In supercruise between bodies the anchor is the last one left behind and the error grows with time;
    the result says so.
    """
    t = time.time() if t is None else t
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    here = where(jdir)
    addr = here.get("address")
    if addr is None:
        return {"ok": False, "error": "Where the ship is is not in the journal yet."}
    store = load(data_dir, jdir)
    sysd = store.get(str(addr))
    if not sysd:
        return {"ok": False, "error": f"No scanned bodies for {here.get('system')}: scan the system first (FSS or discovery scan)."}
    pos = positions(sysd, t)
    view = system_view(sysd, t)
    by_id = {r["id"]: r for r in view["bodies"]}
    st = _status(jdir)
    flags = int(st.get("Flags") or 0)
    supercruise = bool(flags & (1 << 4))
    anchor, how, err_ls = None, None, None
    if "Latitude" in st and st.get("BodyName"):
        bn = str(st["BodyName"]).lower()
        hit = next((r for r in view["bodies"] if str(r.get("name") or "").lower() == bn), None)
        if hit:
            anchor = hit["id"]
            radius_m = float(st.get("PlanetRadius") or 0.0)
            alt_m = float(st.get("Altitude") or 0.0)
            err_ls = (radius_m + alt_m) / LS
            how = (f"Status.json: {st['BodyName']} at latitude {st['Latitude']:.3f}, longitude {st['Longitude']:.3f}, "
                   f"altitude {alt_m / 1000:,.1f} km")
    if anchor is None:
        bid = here.get("body_id")
        if bid in by_id:
            anchor, how, err_ls = bid, f"journal: {here['event']} at {by_id[bid]['short']}", 0.1
        elif here.get("body_type") == "Station" or here.get("body"):
            known = _known_stations(jdir, addr).get(str(here.get("body") or "").lower(), {})
            pr = _station_proxy(sysd, known.get("ls_from_star") or here.get("station_ls"), here.get("time") or t)
            if pr:
                anchor = pr["id"]
                how = f"journal: {here['event']} at {here.get('body')}, which orbits {pr['short']}"
                err_ls = 0.1 + pr["off"]
    if anchor is None or anchor not in pos:
        return {"ok": False, "error": f"The ship's last place ({here.get('body') or here.get('event')}) matches no scanned body."}
    if supercruise:
        how += "; in supercruise since, so the ship has moved on from there"
        err_ls = None
    sx, sy, sz = pos[anchor]["x"], pos[anchor]["y"], pos[anchor]["z"]
    rows = []
    unplaced = 0
    for bid, p in pos.items():
        if p["approx"] and bid != anchor:
            unplaced += 1          # parent unknown: its place in the frame is a guess, so leave it out
            continue
        dx, dy, dz = p["x"] - sx, p["y"] - sy, p["z"] - sz
        d = math.sqrt(dx * dx + dy * dy + dz * dz)
        r = by_id.get(bid, {})
        rows.append({"id": bid, "name": r.get("short") or r.get("name") or str(bid), "kind": r.get("kind"),
                     "ls": round(d, 2),
                     "dir": [round(dx / d, 4), round(dy / d, 4), round(dz / d, 4)] if d > 1e-9 else [0, 0, 0],
                     "approx": p["approx"]})
    rows.sort(key=lambda r: r["ls"])
    return {"ok": True, "system": here.get("system"), "frame": "light seconds from the root body",
            "ship": {"x": round(sx, 3), "y": round(sy, 3), "z": round(sz, 3), "anchor": by_id.get(anchor, {}).get("short"),
                     "how": how, "error_ls": None if err_ls is None else round(err_ls, 4)},
            "bodies": rows, "unplaced": unplaced}


def fix_text(f: dict, limit: int = 30) -> str:
    if not f.get("ok"):
        return f.get("error", "No fix.")
    sh = f["ship"]
    err = "unknown (moving in supercruise)" if sh["error_ls"] is None else f"within {sh['error_ls']:g} ls"
    out = [f"{f['system']}: ship at x {sh['x']:,.2f}  y {sh['y']:,.2f}  z {sh['z']:,.2f} ls ({f['frame']}), {err}",
           f"  from {sh['how']}"]
    if f.get("unplaced"):
        out.append(f"  ({f['unplaced']} bodies left out: what they orbit is not in the journal)")
    for r in f["bodies"][:limit]:
        d = r["dir"]
        out.append(f"  {r['name']:<14} {r['ls']:>12,.2f} ls  dir ({d[0]:+.3f}, {d[1]:+.3f}, {d[2]:+.3f}){'  approx' if r['approx'] else ''}")
    return "\n".join(out)


SURFACE_TYPES = ("settlement", "crateroutpost", "craterport", "onfootsettlement", "surface", "planetary")


def goto(data_dir: str | None, name: str, jdir: str | None = None, t: float | None = None,
         markets: bool = True) -> dict:
    """Resolve a destination in the current system for the autopilot.

    Returns what to lock (a BodyID for a scanned body, else the name to find in the
    Navigation panel), what kind of place it is (station, surface port or settlement,
    planet or star), how far it is from the ship's last known place, a rough time, and
    how arrival shows in the journal.
    """
    t = time.time() if t is None else t
    if jdir is None:
        import ed_territory_core as core
        jdir = core.journal_dir()
    q = str(name or "").strip()
    if not q:
        return {"ok": False, "error": "Name a station, outpost, settlement or planet in this system."}
    here = where(jdir)
    addr = here.get("address")
    if addr is None:
        return {"ok": False, "error": "Where the ship is is not in the journal yet."}
    use_sc_fit(data_dir)
    store = load(data_dir, jdir)
    if data_dir and isinstance(addr, int):
        # Plan on Spansh's bodies too (waits for the lookup the first time in a system, up to 25 s).
        ensure_spansh(data_dir, addr, store=store, wait=True)
        store = load(data_dir, jdir)
    sysd = store.get(str(addr))
    view = system_view(sysd, t) if sysd else {"bodies": [], "origin_id": 0}
    by_id = {r["id"]: r for r in view["bodies"]}
    ql = q.lower()
    sysname = (here.get("system") or "").lower()

    # Where the ship is now, as a point: its body, or a docked station's matching body.
    here_pos = None
    here_ls = None
    if sysd:
        pos_now = positions(sysd, t)
        if here.get("body_id") in by_id:
            p = pos_now[here["body_id"]]
            here_pos = (p["x"], p["y"], p["z"])
        elif here.get("body_type") == "Station":
            here_ls = here.get("station_ls")
            proxy = _station_proxy(sysd, here_ls, here.get("time") or t)
            if proxy:
                p = pos_now[proxy["id"]]
                here_pos = (p["x"], p["y"], p["z"])
    else:
        pos_now = {}

    def dist_to_body(bid: int) -> tuple[float | None, bool]:
        if bid not in pos_now:
            return None, False
        p = pos_now[bid]
        if here_pos is not None:
            return math.dist(here_pos, (p["x"], p["y"], p["z"])), False
        if here_ls is not None:
            return abs(by_id[bid]["from_arrival_ls"] - float(here_ls)), True
        return by_id[bid]["from_arrival_ls"] if bid in by_id else None, True

    out: dict = {"ok": True, "system": here.get("system"), "address": addr, "query": q,
                 "from": here.get("body"), "docked": here.get("event") == "Docked" or
                 (here.get("event") == "Location" and here.get("body_type") == "Station")}

    # A scanned body (planet, moon, star) by short name, full name or id.
    body = None
    for r in view["bodies"]:
        if ql in (r["short"].lower(), r["name"].lower(), str(r["id"])) or ql == f"{sysname} {r['short'].lower()}":
            body = r
            break
    if body:
        ls, rough = dist_to_body(body["id"])
        out.update(kind="star" if body["kind"] == "star" else "planet", lock_name=body["name"], body_id=body["id"],
                   arrive="ApproachBody or SupercruiseExit at the body", landable=body.get("landable"),
                   gravity_g=body.get("gravity_g"))
    else:
        # A station, outpost or settlement: from the journal, then from Ardent's station list.
        fac = {r["name"].lower(): r for r in facilities(sysd, jdir, addr, t)}
        st = fac.get(ql) or next((v for k, v in fac.items() if ql in k), None)
        if not st and markets and here.get("system"):
            try:
                import ed_territory_market as tmarket
                rows = tmarket.system_markets(here["system"]).get("rows") or []
                row = next((r for r in rows if str(r.get("station", "")).lower() == ql), None) or \
                    next((r for r in rows if ql in str(r.get("station", "")).lower()), None)
                if row:
                    st = {"name": row["station"], "ls_from_star": row.get("ls"), "type": row.get("type"),
                          "surface": bool(row.get("surface")), "body": row.get("body"), "pad": row.get("pad")}
            except Exception:
                st = None
        if not st:
            out.update(kind="unknown", lock_name=q, body_id=None, arrive="SupercruiseExit",
                       note="Not a scanned body and not a station known here; the Navigation panel is searched by name.")
            return out
        surface = bool(st.get("surface")) or any(w in str(st.get("type", "")).lower() for w in SURFACE_TYPES)
        out.update(kind="surface" if surface else "station", lock_name=st["name"], body_id=None,
                   station_type=st.get("type"), pad=st.get("pad"), on_body=st.get("body"),
                   arrive="glide out of orbital cruise, then SupercruiseExit" if surface else
                   "SupercruiseExit at the station (supercruise assist drops by itself)")
        if surface:
            # The port's latitude and longitude: the journal's ApproachSettlement from any visit, else Spansh.
            ks = _known_stations(jdir, addr).get(st["name"].lower()) or {}
            sp_st = next((x for x in (sysd or {}).get("stations") or [] if isinstance(x, dict)
                          and str(x.get("name", "")).lower() == st["name"].lower() and x.get("lat") is not None), None)
            if ks.get("lat") is not None:
                out.update(lat=ks["lat"], lon=ks["lon"], latlon_src="journal")
            elif sp_st:
                out.update(lat=sp_st["lat"], lon=sp_st["lon"], latlon_src="spansh")
        ls = None
        rough = True
        planet = None
        if st.get("body"):
            planet = next((r for r in view["bodies"] if r["name"].lower() == str(st["body"]).lower()), None)
        if planet is None and st.get("body_id") in by_id:
            planet = by_id[st["body_id"]]
        if planet is None and sysd and isinstance(st.get("ls_from_star"), (int, float)):
            pr = _station_proxy(sysd, st["ls_from_star"], t)
            planet = by_id.get(pr["id"]) if pr else None
        if planet is not None:
            ls, rough = dist_to_body(planet["id"])
            out["near_body"] = planet["short"]
        elif isinstance(st.get("ls_from_star"), (int, float)):
            ref = here_ls if here_ls is not None else (
                math.dist(here_pos, (pos_now[view["origin_id"]]["x"], pos_now[view["origin_id"]]["y"],
                                     pos_now[view["origin_id"]]["z"])) if here_pos is not None else 0.0)
            ls = abs(float(st["ls_from_star"]) - float(ref))
    if (out["docked"] and here.get("still_there")
            and str(out.get("lock_name", "")).lower() == str(here.get("body") or "").lower()):
        out.update(here=True, ls=0.0, minutes=0.0, rough=False)
        return out
    if ls is not None:
        out.update(ls=round(ls, 2), minutes=round(sc_minutes(ls), 1), rough=rough)
    else:
        out.update(ls=None, minutes=None, rough=True)
    return out


def goto_text(g: dict) -> str:
    if not g.get("ok"):
        return g.get("error") or "Cannot go there."
    if g.get("here"):
        return f"You are docked at {g['lock_name']} already."
    what = {"planet": "planet", "star": "star", "station": "station", "surface": "surface port or settlement",
            "unknown": "place"}[g["kind"]]
    dist = "distance not known" if g.get("ls") is None else \
        f"{'about ' if g.get('rough') else ''}{_ls_text(g['ls'])}, about {g['minutes']} min in supercruise"
    s = f"{g['lock_name']} ({what}) from {g.get('from') or 'here'}: {dist}."
    if g.get("near_body"):
        s += f" It is by {g['near_body']}."
    if g.get("note"):
        s += " " + g["note"]
    return s
