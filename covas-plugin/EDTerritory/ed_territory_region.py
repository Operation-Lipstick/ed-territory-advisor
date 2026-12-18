"""Region planner: which uncolonised systems around home to claim, and in what order.

The map's own data holds populated systems only. This module asks Spansh's system search for every known
system within a radius of a centre (home by default) and sorts them into:

- ours: controlled by the campaign's faction
- rival: controlled by the campaign's target faction
- colonised: populated or colonised by anyone else
- claimed: a colony being built there right now (someone else's claim, or ours)
- permit: nobody has it, but a permit locks it, so it can't be claimed
- open: nobody has it yet

Fresher readings from the map's own database (EDDN, journals, squadron) replace Spansh's population and
controller, since Spansh can be weeks behind on new colonies.

For every open system it then works out, with the player's own distances:

- claim range (ly): an open system is claimable now when a colonised system is within this distance
  (the claiming station's reach; 15 ly in the game today). The claiming station's controlling faction
  gets the new colony, so a system in reach of one of ours can be claimed for our faction.
- unlocks: open systems that are out of reach today and would come into reach once this one is colonised
- bodies within the arrival limit (ls): planets and stars no further than this from the arrival star,
  which is where stations and ports are cheap to supply
- rival pressure: target-faction systems within claim range, for squeezing them
- next to ours: one of our systems within claim range, so the new colony joins our block

and ranks them. Out-of-reach systems say which claim would bring them in.

Spansh answers are cached in region_cache.json in the data folder for six hours, per centre and radius;
changing the claim range or arrival limit only reranks, without a new download.

Standard library only.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import ed_territory_core as core

SEARCH_URL = "https://spansh.co.uk/api/systems/search"
USER_AGENT = "ED-Territory-Advisor (region planner)"
CACHE_FILE = "region_cache.json"
CACHE_TTL = 6 * 3600
CACHE_KEEP = 8                  # centres kept in the cache file
CACHE_V = 2                     # entries from an older layout are downloaded again
PAGE = 500
MAX_SYSTEMS = 3000
MAX_RADIUS = 100.0
MIN_RADIUS = 10.0
CREDIT = "System and body data from Spansh (spansh.co.uk), with newer readings from your own map data."
GOOD_BODIES = {"Earth-like world": ("Earth-like world", 6), "Water world": ("water world", 3),
               "Ammonia world": ("ammonia world", 2)}

_lock = threading.Lock()


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if math.isnan(f):
        return default
    return max(lo, min(hi, f))


def core_clean(v: Any, n: int) -> str | None:
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())[:n]
    return v or None


# --------------------------------------------------------------------------------------------- download ---

def _search_page(center: str, radius: float, page: int, timeout: float) -> dict:
    body = {"filters": {"distance": {"min": "0", "max": f"{radius:g}"}}, "reference_system": center,
            "sort": [{"distance": {"direction": "asc"}}], "size": PAGE, "page": page}
    req = urllib.request.Request(SEARCH_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(40_000_000).decode("utf-8", "replace"))


def _slim(r: dict) -> dict | None:
    """Keep only what the planner uses, so the cache stays small."""
    name = core_clean(r.get("name"), 64)
    try:
        x, y, z = float(r["x"]), float(r["y"]), float(r["z"])
    except (KeyError, TypeError, ValueError):
        return None
    if not name:
        return None
    bodies = []
    for b in r.get("bodies") or []:
        if not isinstance(b, dict):
            continue
        d = b.get("distance_to_arrival")
        bodies.append([core_clean(b.get("type"), 20) or "", core_clean(b.get("subtype"), 40) or "",
                       round(float(d), 1) if isinstance(d, (int, float)) else None,
                       1 if b.get("terraforming_state") == "Candidate for terraforming" else 0,
                       1 if b.get("is_main_star") else 0])
    return {"n": name, "x": x, "y": y, "z": z, "pop": int(r.get("population") or 0),
            "col": 1 if r.get("is_colonised") else 0, "being": 1 if r.get("is_being_colonised") else 0,
            "ctl": core_clean(r.get("controlling_minor_faction"), 80), "b": bodies,
            "upd": core_clean(r.get("updated_at"), 20), "permit": 1 if r.get("needs_permit") else 0,
            "info": {k: core_clean(r.get(f), 60) for k, f in (("allegiance", "allegiance"), ("government", "government"),
                     ("economy", "primary_economy"), ("economy2", "secondary_economy"), ("security", "security"),
                     ("power", "controlling_power"), ("power_state", "power_state"), ("region", "region"))
                     if core_clean(r.get(f), 60) and r.get(f) != "None"}}


def _cache_path(data_dir: str | None) -> str:
    return os.path.join(os.path.dirname(core._campaign_path(data_dir)), CACHE_FILE)


def _load_cache(data_dir: str | None) -> dict:
    try:
        with open(_cache_path(data_dir), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(data_dir: str | None, cache: dict) -> None:
    items = sorted(cache.items(), key=lambda kv: kv[1].get("at", 0), reverse=True)[:CACHE_KEEP]
    path = _cache_path(data_dir)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(items), f, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        pass


def fetch(center: str, radius: float, data_dir: str | None = None, refresh: bool = False,
          timeout: float = 45.0) -> dict:
    """Every known system within radius of center, from the cache when fresh. The radius is rounded up to
    the next 10 ly, so small slider moves reuse one download."""
    radius = min(MAX_RADIUS, max(MIN_RADIUS, math.ceil(radius / 10.0) * 10.0))
    key = f"{center.lower()}|{radius:g}"
    with _lock:
        cache = _load_cache(data_dir)
        hit = cache.get(key)
        fresh = lambda v: v.get("v") == CACHE_V and time.time() - v.get("at", 0) < CACHE_TTL
        if hit and not refresh and fresh(hit):
            return hit
        # a bigger cached radius around the same centre serves a smaller one
        if not refresh:
            for k, v in cache.items():
                c, _, r = k.rpartition("|")
                if c == center.lower() and float(r or 0) >= radius and fresh(v):
                    return v
    systems, page, count, ref = [], 0, None, None
    while True:
        d = _search_page(center, radius, page, timeout)
        if d.get("error"):
            raise RuntimeError(str(d["error"])[:200])
        res = d.get("results") or []
        count = d.get("count", count)
        if ref is None and isinstance(d.get("reference"), dict):
            ref = d["reference"]
        for r in res:
            s = _slim(r) if isinstance(r, dict) else None
            if s:
                systems.append(s)
        page += 1
        if not res or len(systems) >= min(MAX_SYSTEMS, count or 0) or len(res) < PAGE:
            break
    centre = None
    if isinstance(ref, dict) and all(isinstance(ref.get(k), (int, float)) for k in "xyz"):
        centre = {"n": core_clean(ref.get("name"), 64) or center, "x": ref["x"], "y": ref["y"], "z": ref["z"]}
    elif systems:
        s0 = systems[0]
        centre = {"n": s0["n"], "x": s0["x"], "y": s0["y"], "z": s0["z"]}
    if not centre:
        raise RuntimeError(f"Spansh does not know a system called {center}.")
    entry = {"v": CACHE_V, "at": time.time(), "center": centre, "radius": radius, "count": count, "systems": systems}
    with _lock:
        cache = _load_cache(data_dir)
        cache[key] = entry
        _save_cache(data_dir, cache)
    return entry


# ------------------------------------------------------------------------------------------------- plan ---

def _local_rows(names: list[str], data_dir: str | None) -> dict:
    """Population, controller and update time from the map's own database, by lower-case name."""
    try:
        import ed_territory_live as live
        if not os.path.exists(live.db_path(data_dir)):
            return {}
        conn = live.connect(data_dir)
    except Exception:
        return {}
    out = {}
    try:
        lc = [n.lower() for n in names]
        for i in range(0, len(lc), 500):
            part = lc[i:i + 500]
            q = "SELECT name_lc, population, controller, updated FROM systems WHERE name_lc IN (%s)" % ",".join("?" * len(part))
            for name_lc, pop, ctl, upd in conn.execute(q, part):
                out[name_lc] = (int(pop or 0), ctl, upd)
    except Exception:
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return out


def _dist(a: dict, b: dict) -> float:
    return math.sqrt((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2 + (a["z"] - b["z"]) ** 2)


def plan(params: dict, data_dir: str | None = None) -> dict:
    camp = core.load_campaign(data_dir)
    ours = core_clean(camp.get("our_faction"), 80)
    rival = core_clean(camp.get("target_faction"), 80)
    center = core_clean(params.get("center"), 64) or core_clean(camp.get("home_system"), 64)
    if not center:
        return {"ok": False, "error": "Set a home system in the advisor, or type a centre system."}
    radius = _num(params.get("radius"), MIN_RADIUS, MAX_RADIUS, 40.0)
    claim = _num(params.get("claim"), 1.0, 50.0, 15.0)
    max_ls = _num(params.get("ls"), 10.0, 1_000_000.0, 5000.0)
    try:
        got = fetch(center, radius, data_dir, refresh=params.get("refresh") in (True, "1", 1))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"Spansh answered {e.code}. Try again in a minute."}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"ok": False, "error": f"Could not reach Spansh ({getattr(e, 'reason', e)})."}
    except (RuntimeError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    c = got["center"]
    systems = [s for s in got["systems"] if _dist(s, c) <= radius + 1e-6]
    local = _local_rows([s["n"] for s in systems], data_dir)

    rows = []
    for s in systems:
        pop, ctl, upd = s["pop"], s["ctl"], None
        loc = local.get(s["n"].lower())
        if loc:
            if loc[0] or loc[1]:
                pop, ctl, upd = loc[0], loc[1] or ctl, loc[2]
        if ours and ctl == ours and (pop or s["col"]):
            kind = "ours"
        elif rival and ctl == rival and (pop or s["col"]):
            kind = "rival"
        elif pop or s["col"]:
            kind = "col"
        elif s["being"]:
            kind = "claimed"
        elif s.get("permit"):
            kind = "permit"
        else:
            kind = "open"
        rows.append({"s": s, "kind": kind, "ctl": ctl if kind != "open" else None, "pop": pop, "local": upd})

    settled = [r for r in rows if r["kind"] in ("ours", "rival", "col")]
    opens = [r for r in rows if r["kind"] == "open"]
    ours_rows = [r for r in rows if r["kind"] == "ours"]
    rival_rows = [r for r in rows if r["kind"] == "rival"]

    def within(r, group, lim):
        return [g for g in group if g is not r and _dist(r["s"], g["s"]) <= lim]

    for r in opens:
        near = min((_dist(r["s"], g["s"]) for g in settled), default=float("inf"))
        r["reach"] = near
        r["now"] = near <= claim
    reachable = {id(r) for r in opens if r["now"]}
    for r in opens:
        nb = within(r, opens, claim)
        r["unlocks"] = [o for o in nb if id(o) not in reachable]
        r["next_to"] = within(r, opens, claim)
        r["ours_near"] = within(r, ours_rows, claim)
        r["rival_near"] = within(r, rival_rows, claim)
        bodies = [b for b in r["s"]["b"] if b[2] is not None and b[2] <= max_ls]
        r["bodies_in"] = len(bodies)
        r["bodies_all"] = len(r["s"]["b"])
        r["far_body"] = max((b[2] for b in r["s"]["b"] if b[2] is not None), default=0.0)
        feats, bonus = [], 0.0
        for b in bodies:
            g = GOOD_BODIES.get(b[1])
            if g:
                feats.append(g[0]); bonus += g[1]
        terra = sum(b[3] for b in bodies)
        if terra:
            feats.append(f"{terra} terraformable"); bonus += min(3, terra)
        star = next((b[1] for b in r["s"]["b"] if b[4]), "")
        r["star"] = star
        r["feats"] = feats
        score = (4.0 * len(r["unlocks"]) + 1.2 * min(r["bodies_in"], 12) + bonus
                 + (6.0 if r["ours_near"] else 0.0) + 2.0 * min(3, len(r["rival_near"]))
                 - 0.08 * _dist(r["s"], c))
        if r["bodies_all"] and not r["bodies_in"]:
            score -= 3.0
        r["score"] = round(score, 1)

    # out of reach: which claimable system would bring it in range
    for r in opens:
        if r["now"]:
            r["via"] = None
            continue
        best = None
        for o in opens:
            if o["now"]:
                d = _dist(r["s"], o["s"])
                if d <= claim and (best is None or o["score"] > best["score"]):
                    best = o
        r["via"] = best["s"]["n"] if best else None

    def why(r) -> list[str]:
        out = []
        if r["now"]:
            out.append(f"Claimable now: a colonised system is {r['reach']:.1f} ly away.")
        elif r["via"]:
            out.append(f"Out of reach ({r['reach']:.1f} ly from the nearest colony). Claim {r['via']} first.")
        else:
            out.append(f"Out of reach: {r['reach']:.1f} ly from the nearest colony, more than one claim away.")
        if r["unlocks"]:
            out.append(f"Brings {len(r['unlocks'])} more open system{'s' if len(r['unlocks']) != 1 else ''} into reach.")
        if r["ours_near"]:
            out.append(f"Claim it from a {ours} station in {r['ours_near'][0]['s']['n']}"
                       + (f" (or {len(r['ours_near']) - 1} more of ours in range)" if len(r["ours_near"]) > 1 else "")
                       + f" and the new port is {ours}'s.")
        if r["rival_near"]:
            out.append(f"{len(r['rival_near'])} {rival} system{'s' if len(r['rival_near']) != 1 else ''} within {claim:g} ly.")
        if r["bodies_all"]:
            out.append(f"{r['bodies_in']} of {r['bodies_all']} bodies within {max_ls:g} ls of arrival"
                       + (f"; the furthest is {r['far_body']:,.0f} ls." if r["far_body"] > max_ls else "."))
        else:
            out.append("Bodies not scanned yet.")
        if r["feats"]:
            out.append("Has " + ", ".join(r["feats"]) + ".")
        return out

    ranked = sorted(opens, key=lambda r: (not r["now"], -r["score"]))
    picks = []
    for r in ranked[:40]:
        s = r["s"]
        picks.append({"name": s["n"], "x": s["x"], "y": s["y"], "z": s["z"], "now": r["now"], "score": r["score"],
                      "dist": round(_dist(s, c), 1), "reach": round(r["reach"], 1), "via": r["via"],
                      "unlocks": [o["s"]["n"] for o in r["unlocks"]][:12], "bodies_in": r["bodies_in"],
                      "bodies_all": r["bodies_all"], "star": r["star"], "why": why(r)})
    rank = {p["name"]: i + 1 for i, p in enumerate(picks)}
    out_sys = []
    for r in rows:
        s = r["s"]
        out_sys.append({"n": s["n"], "x": s["x"], "y": s["y"], "z": s["z"], "k": r["kind"],
                        "ctl": r["ctl"], "pop": r["pop"], "now": r.get("now", False), "rank": rank.get(s["n"], 0)})
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in ("ours", "rival", "col", "claimed", "permit", "open")}
    counts["claimable"] = len(reachable)
    return {"ok": True, "center": c, "radius": radius, "claim": claim, "ls": max_ls, "ours": ours, "rival": rival,
            "fetched": time.strftime("%Y-%m-%d %H:%M", time.localtime(got["at"])), "counts": counts,
            "systems": out_sys, "picks": picks, "credit": CREDIT,
            "basis": f"Score: 4 per open system it brings into reach, up to 1.2 per body within {max_ls:g} ls, "
                     f"bonuses for Earth-like, water and ammonia worlds and terraformables, +6 when one of our systems is within "
                     f"claim range (claimed from our station, the colony is ours), "
                     f"+2 per {rival or 'rival'} system within {claim:g} ly (up to 3), and a little less the further "
                     f"from {c['n']}."}


def detail(name: str, data_dir: str | None = None) -> dict:
    """One system from the cached regions, for the map's panel: its bodies by distance from the arrival star
    and what Spansh knows of its allegiance, government, economy and security."""
    name = core_clean(name, 64)
    if not name:
        return {"ok": False, "error": "No system name."}
    with _lock:
        cache = _load_cache(data_dir)
    for entry in sorted(cache.values(), key=lambda v: v.get("at", 0), reverse=True):
        for s in entry.get("systems") or []:
            if s.get("n", "").lower() == name.lower():
                bodies = sorted((b for b in s.get("b") or []), key=lambda b: (b[2] is None, b[2] or 0))
                return {"ok": True, "name": s["n"], "x": s["x"], "y": s["y"], "z": s["z"], "pop": s.get("pop", 0),
                        "ctl": s.get("ctl"), "permit": bool(s.get("permit")), "info": s.get("info") or {},
                        "updated": s.get("upd"), "bodies": [{"type": b[0], "sub": b[1], "ls": b[2], "terra": bool(b[3]),
                                                             "main": bool(b[4])} for b in bodies[:80]],
                        "more_bodies": max(0, len(bodies) - 80), "credit": CREDIT}
    return {"ok": False, "error": f"{name} is not in a planned region. Plan the region first."}
