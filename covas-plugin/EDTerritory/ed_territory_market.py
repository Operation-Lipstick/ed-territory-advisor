"""Market tab: where to buy, what sells best at a station, two markets side by side,
and every station's rates.

Views, all for the dashboard:

- Best to sell at a station: any station, found by name, or one you docked at
  (by default the last one your campaign faction runs, Laconia Reclamation for
  FFMF). Every good it buys, ranked by profit per ton against the nearest
  market that sells it, with that market's alignment (controlling faction,
  allegiance, government and the campaign's view of it: ours, enemy or neutral).
- Commodity search: the nearest places to buy and to sell one good.
- Compare: two stations' markets side by side, with the profit each way.
- Station rates: everything one station buys and sells.

Goods that an active mission still needs are marked in every view.

Prices for stations you have docked at come from the game's own Market.json,
saved per station each time it changes (`market_snaps.json`), so they are as
fresh as your last visit. Everything else comes from players' uploads through
EDDN, read from Ardent Insight, with Spansh for stations Ardent lacks or has
older. They can be days or weeks old; every row says how old. Proper names and
categories of goods come from the game, else EDCD's FDevIDs list.
"""
from __future__ import annotations

import csv
import glob
import io
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import ed_territory_core as core
import ed_territory_active as act

ARDENT = act.ARDENT
SPANSH = "https://spansh.co.uk/api"
FDEVIDS = "https://raw.githubusercontent.com/EDCD/FDevIDs/master"
RADII = (30, 60, 100, 150, 200)  # ly choices for the seller search
DEFAULT_LY = 60
SELLERS_PER_GOOD = 5            # sellers kept per good (nearest first)
BEST_TTL = 20 * 60              # seconds a best-to-sell result is reused
LOOKUP_TTL = 30 * 60            # seconds one market lookup is reused
STATION_TTL = 6 * 3600          # station facts (faction, allegiance) change slowly
NAMES_TTL = 7 * 86400           # the commodity name list changes with game updates only
WORKERS = 4                     # parallel lookups, kept low to be kind to Ardent
JOURNAL_DAYS = 30

_lock = threading.Lock()
_mem: dict[str, tuple[float, Any]] = {}       # url -> (time, value)
_job: dict[str, Any] = {"state": "idle"}
_names: dict[str, Any] = {"t": 0.0, "map": {}, "by_name": {}}


# ------------------------------------------------------------- helpers ---

def _clean(v: Any, n: int = 80) -> str:
    return act._clean(v, n)


def _http_json(url: str) -> Any:
    return act._http_json(url)


def _get(url: str, ttl: float = LOOKUP_TTL) -> Any:
    """Web lookup with an in-memory cache shared by every view."""
    now = time.time()
    with _lock:
        hit = _mem.get(url)
        if hit and now - hit[0] < ttl:
            return hit[1]
    v = _http_json(url)
    with _lock:
        _mem[url] = (time.time(), v)
        if len(_mem) > 3000:
            for k, _ in sorted(_mem.items(), key=lambda kv: kv[1][0])[:1000]:
                _mem.pop(k, None)
    return v


def _age_days(ts: Any) -> float | None:
    t = act._ts(ts)
    return round((time.time() - t) / 86400, 1) if t else None


def _pad_text(p: Any) -> str:
    """Pad size as a word (Small, Medium, Large), never a single letter."""
    return act.pad_name(p)


def _pad_n(p: Any) -> int | None:
    try:
        n = int(p)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 3 else None


SURFACE_WORDS = ("crater", "surface", "settlement", "planetary")
TYPE_NAMES = {"onfootsettlement": "Settlement", "crateroutpost": "Surface outpost", "craterport": "Surface port",
              "surfacestation": "Surface port", "asteroidbase": "Asteroid base", "megaship": "Megaship",
              "planetaryconstructiondepot": "Surface construction site",
              "spaceconstructiondepot": "Space construction site"}


def _type_name(t: Any) -> str:
    raw = _clean(t, 40)
    return TYPE_NAMES.get(raw.lower().replace(" ", ""), raw) if raw else "Station"


def _is_surface(r: dict) -> bool:
    """On a planet's surface (settlements, surface ports and outposts) rather than in space."""
    t = str(r.get("stationType") or "").lower()
    return r.get("latitude") is not None or any(w in t for w in SURFACE_WORDS)


def _is_carrier(station_type: Any) -> bool:
    return "carrier" in str(station_type or "").lower()


def _cat(v: Any) -> str:
    """One spelling per category: the game writes 'Consumer items', EDCD 'Consumer Items'."""
    c = _clean(v, 40)
    return (c[:1].upper() + c[1:].lower()) if c else "Other"


def _ly(v: Any) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return DEFAULT_LY
    return min(RADII, key=lambda r: abs(r - v))


# ------------------------------------------------------ own snapshots ---

def _snaps_path(data_dir: str | None) -> str:
    return core._side_file(data_dir, "market_snaps.json")


def _prefs_path(data_dir: str | None) -> str:
    return core._side_file(data_dir, "market_prefs.json")


def _prefs(data_dir: str | None) -> dict:
    p = core._read_json(_prefs_path(data_dir), {})
    return p if isinstance(p, dict) else {}


def _save_prefs(data_dir: str | None, **kw) -> None:
    p = _prefs(data_dir)
    p.update(kw)
    core._write_json(_prefs_path(data_dir), p)


def snapshot(data_dir: str | None = None, jdir: str | None = None) -> dict:
    """Save the game's Market.json under its station, if it is new. Returns all saved stations."""
    snaps = core._read_json(_snaps_path(data_dir), {})
    if not isinstance(snaps, dict):
        snaps = {}
    mj = act._read_json(os.path.join(jdir or core.journal_dir(), "Market.json"))
    if isinstance(mj, dict) and mj.get("MarketID") and isinstance(mj.get("Items"), list):
        mid = str(mj["MarketID"])
        old = snaps.get(mid) or {}
        if str(mj.get("timestamp") or "") > str(old.get("timestamp") or ""):
            items = []
            for it in mj["Items"]:
                if not isinstance(it, dict):
                    continue
                key = act._commodity_key(it.get("Name"))
                if not key:
                    continue
                items.append({"key": key, "name": _clean(it.get("Name_Localised") or key, 60),
                              "category": _cat(it.get("Category_Localised")),
                              "buy": int(it.get("BuyPrice") or 0), "sell": int(it.get("SellPrice") or 0),
                              "stock": int(it.get("Stock") or 0), "demand": int(it.get("Demand") or 0)})
            snaps[mid] = {"market_id": int(mj["MarketID"]), "station": _clean(mj.get("StationName"), 80),
                          "system": _clean(mj.get("StarSystem"), 64), "timestamp": mj.get("timestamp"),
                          "items": items}
            try:
                core._write_json(_snaps_path(data_dir), snaps)
            except OSError:
                pass
    return snaps


# -------------------------------------------------------- commodity names ---

def _fdev_rows(data_dir: str | None) -> list[dict]:
    """EDCD FDevIDs commodity and rare commodity lists (symbol, category, name), cached a week."""
    path = core._side_file(data_dir, "commodity_names2.json")   # 2: rows say which goods are rare
    cached = core._read_json(path, {})
    if isinstance(cached, dict) and time.time() - cached.get("t", 0) < NAMES_TTL and cached.get("rows"):
        return cached["rows"]
    rows: list[dict] = []
    for f in ("commodity.csv", "rare_commodity.csv"):
        try:
            req = urllib.request.Request(f"{FDEVIDS}/{f}", headers={"User-Agent": core.USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as resp:
                text = resp.read(2_000_000).decode("utf-8", "replace")
            for r in csv.DictReader(io.StringIO(text)):
                if r.get("symbol") and r.get("name"):
                    rows.append({"key": act._norm(r["symbol"]), "name": _clean(r["name"], 60),
                                 "category": _cat(r.get("category")), "rare": f.startswith("rare")})
        except Exception:
            continue
    if rows:
        try:
            core._write_json(path, {"t": time.time(), "rows": rows})
        except OSError:
            pass
        return rows
    return (cached or {}).get("rows") or []


def names(data_dir: str | None = None) -> dict[str, dict]:
    """Commodity key -> proper name and category. The game's own names first,
    then EDCD's list, then Ardent's spaced names; rebuilt hourly."""
    with _lock:
        if time.time() - _names["t"] < 3600 and _names["map"]:
            return _names["map"]
    out: dict[str, dict] = {}
    ardent: set[str] = set()
    try:
        rows = _get(f"{ARDENT}/commodities", 24 * 3600)
    except Exception:
        rows = []
    for r in rows if isinstance(rows, list) else []:
        n = str(r.get("commodityName") or "")
        if " " in n and act._norm(n) not in out:
            out[act._norm(n)] = {"name": _clean(n, 60).capitalize(), "category": "Other"}
            ardent.add(act._norm(n))
    for r in _fdev_rows(data_dir):
        out[r["key"]] = {"name": r["name"], "category": _cat(r["category"]), **({"rare": True} if r.get("rare") else {})}
    for s in snapshot(data_dir).values():
        for it in s.get("items") or []:
            out[it["key"]] = {**out.get(it["key"], {}), "name": it["name"], "category": _cat(it["category"])}
    # Ardent's spaced names are only a fallback: drop one when a real symbol has the same name, else the list shows
    # the good twice and the copy finds nothing ("hardwarediagnosticsensor" against the real "diagnosticsensor").
    real = {v["name"].lower() for k, v in out.items() if k not in ardent}
    for k in [k for k in ardent if k in out and out[k]["name"].lower() in real]:
        del out[k]
    by_name = {v["name"].lower(): k for k, v in out.items()}
    with _lock:
        _names.update(t=time.time(), map=out, by_name=by_name)
    return out


def _key_for(name: Any) -> str:
    """Market symbol for a display name ('Agri-Medicines' -> 'agriculturalmedicines')."""
    names()
    n = str(name or "").strip().lower()
    return _names["by_name"].get(n) or act._norm(n)


def display(key: str, data_dir: str | None = None) -> dict:
    info = names(data_dir).get(key)
    if info:
        return info
    return {"name": key.capitalize(), "category": "Other"}


# ------------------------------------------------------ mission goods ---

def mission_goods(jdir: str | None = None) -> dict[str, list[dict]]:
    """Commodity key -> the active missions that still need it."""
    out: dict[str, list[dict]] = {}
    try:
        ms = act.active(jdir)
    except Exception:
        return out
    for m in ms:
        k = m.get("commodity_key")
        if not k or m.get("kind") not in ("source", "deliver"):
            continue
        need = m.get("need") or 0
        if m.get("kind") == "deliver" and (m.get("delivered") or 0) >= (m.get("count") or 0):
            continue
        out.setdefault(k, []).append({"title": m.get("title"), "need": need, "faction": m.get("faction"),
                                      "to": m.get("dest_station") or m.get("dest_system")})
    return out


_BUILD_CACHE: dict = {"at": 0.0, "goods": {}}


def build_goods(jdir: str | None = None) -> dict[str, list[dict]]:
    """Commodity key -> the unfinished builds (colony ships, construction sites) that still need it.
    Read from the journal at most every 20 seconds: market lists ask for it on every row set."""
    import time as _t
    if _t.time() - _BUILD_CACHE["at"] < 20 and jdir is None:
        return _BUILD_CACHE["goods"]
    out: dict[str, list[dict]] = {}
    try:
        bs = act.builds(jdir).get("builds") or []
    except Exception:
        bs = []
    for b in bs:
        if b.get("complete") or b.get("failed"):
            continue
        for c in b.get("commodities") or []:
            if c.get("left"):
                out.setdefault(c["key"], []).append({"mid": b.get("market_id"), "by": b.get("owner") or b.get("read_by"),
                                                     "site": b.get("station"), "system": b.get("system"),
                                                     "left": c["left"], "pct": c.get("pct")})
    if jdir is None:
        _BUILD_CACHE.update(at=_t.time(), goods=out)
    return out


def _mark(rows: list[dict], goods: dict) -> None:
    bg = build_goods()
    for r in rows:
        r["mission"] = goods.get(r["key"]) or None
        r["build"] = bg.get(r["key"]) or None


# -------------------------------------------------------- docked / prefs ---

def _docked(jdir: str | None = None) -> list[dict]:
    """Stations you docked at, newest first: market id, names, controlling faction."""
    files = sorted(glob.glob(os.path.join(jdir or core.journal_dir(), "Journal.*.log")),
                   key=os.path.getmtime, reverse=True)
    cutoff = time.time() - JOURNAL_DAYS * 86400
    seen: dict[str, dict] = {}
    order: list[dict] = []
    for path in files:
        try:
            if os.path.getmtime(path) < cutoff:
                break
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = [ln for ln in fh if '"Docked"' in ln]
        except OSError:
            continue
        for ln in reversed(lines):
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if not (ev.get("event") == "Docked" or (ev.get("event") == "Location" and ev.get("Docked"))):
                continue
            mid = str(ev.get("MarketID") or "")
            if not mid or mid in seen or _is_carrier(ev.get("StationType")):
                continue
            fac = ev.get("StationFaction") or {}
            row = {"market_id": int(mid), "station": _clean(ev.get("StationName"), 80),
                   "system": _clean(ev.get("StarSystem"), 64),
                   "faction": _clean(fac.get("Name") if isinstance(fac, dict) else fac),
                   "allegiance": _clean(ev.get("StationAllegiance"), 30) or None,
                   "government": _clean(ev.get("StationGovernment_Localised"), 30) or None,
                   "pad_n": (3 if (ev.get("LandingPads") or {}).get("Large") else 2
                             if (ev.get("LandingPads") or {}).get("Medium") else 1),
                   "at": ev.get("timestamp")}
            row["pad"] = _pad_text(row["pad_n"])
            seen[mid] = row
            order.append(row)
    return order


def sell_at(data_dir: str | None = None, jdir: str | None = None) -> dict | None:
    """The station the best-to-sell list is for: the saved choice (any station),
    else the last docked station your campaign faction runs, else the last docked one."""
    docked = _docked(jdir)
    want = _prefs(data_dir).get("sell_at")
    if isinstance(want, str):                   # older saved form: just the id
        want = {"market_id": want}
    if isinstance(want, dict) and want.get("market_id"):
        for d in docked:
            if str(d["market_id"]) == str(want["market_id"]):
                return d
        if want.get("station") and want.get("system"):
            pn = _pad_n(want.get("pad_n"))
            return {"market_id": int(want["market_id"]), "station": want["station"], "system": want["system"],
                    "faction": None, "pad": _pad_text(pn) if pn else "?", "pad_n": pn, "at": None}
        snap = snapshot(data_dir).get(str(want["market_id"]))
        if snap:
            return {"market_id": snap["market_id"], "station": snap["station"], "system": snap["system"],
                    "faction": None, "pad": "?", "at": snap.get("timestamp")}
    ours = str((core.load_campaign(data_dir) or {}).get("our_faction") or "").lower()
    if ours:
        for d in docked:
            if (d.get("faction") or "").lower() == ours:
                return d
    return docked[0] if docked else None


def _reset_job() -> None:
    with _lock:
        _job.clear()
        _job["state"] = "idle"


def set_sell_at(body: dict, data_dir: str | None = None) -> dict:
    """Pick the best-to-sell station: a docked one by id, or any station found by search."""
    try:
        mid = int(body.get("market_id"))
    except (TypeError, ValueError):
        return {"error": "Pick a station from the list."}
    st = _clean(body.get("station"), 80)
    sy = _clean(body.get("system"), 64)
    _save_prefs(data_dir, sell_at={"market_id": mid, "station": st or None, "system": sy or None,
                                   "pad_n": _pad_n(body.get("pad_n"))})
    _reset_job()
    return {"ok": True}


def set_radius(ly: Any, data_dir: str | None = None) -> dict:
    _save_prefs(data_dir, ly=_ly(ly))
    _reset_job()
    return {"ok": True, "ly": _ly(ly)}


def set_carriers(on: Any, data_dir: str | None = None) -> dict:
    _save_prefs(data_dir, carriers=bool(on))
    return {"ok": True, "carriers": bool(on)}


def carriers(data_dir: str | None = None) -> bool:
    return bool(_prefs(data_dir).get("carriers"))


def radius(data_dir: str | None = None) -> int:
    return _ly(_prefs(data_dir).get("ly") or DEFAULT_LY)


# --------------------------------------------------------- station facts ---

# What a station offers, as Ardent names it and as the game does.
SERVICES = (("missions", "Missions"), ("refuel", "Refuel"), ("repair", "Repair"), ("restock", "Restock"), ("shipyard", "Shipyard"),
            ("outfitting", "Outfitting"), ("universalCartographics", "Universal Cartographics"), ("blackMarket", "Black market"),
            ("materialTrader", "Material trader"), ("technologyBroker", "Technology broker"), ("interstellarFactors", "Interstellar Factors"),
            ("searchAndRescue", "Search and Rescue"), ("tuning", "Tuning"), ("crewLounge", "Crew lounge"))


def station_info(system: str, station: str | None = None) -> dict:
    """Controlling faction, allegiance and government of a station (Ardent, cached 6 h)."""
    if not system:
        return {}
    try:
        rows = _get(f"{ARDENT}/system/name/{urllib.parse.quote(system)}/stations", STATION_TTL)
    except Exception:
        return {}
    for r in rows if isinstance(rows, list) else []:
        if station and str(r.get("stationName") or "").lower() != station.lower():
            continue
        return {"faction": _clean(r.get("controllingFaction")) or None,
                "allegiance": _clean(r.get("allegiance"), 30) or "Independent",
                "government": _clean(r.get("government"), 30) or None,
                "economy": _clean(r.get("primaryEconomy"), 30) or None,
                "economy2": _clean(r.get("secondaryEconomy"), 30) or None,
                "market_id": r.get("marketId"), "ls": r.get("distanceToArrival"),
                "services": [name for k, name in SERVICES if r.get(k)],
                "body": _clean(r.get("bodyName"), 80) or None,
                "pad_n": _pad_n(r.get("maxLandingPadSize")), "type": _type_name(r.get("stationType")),
                "surface": _is_surface(r)}
    return {}


def _alignments(pairs: list[tuple[str, str]], data_dir: str | None) -> dict[tuple[str, str], dict]:
    """(system, station) -> facts plus the campaign view: ours, enemy (with why) or neutral."""
    camp = core.load_campaign(data_dir) or {}
    ours = str(camp.get("our_faction") or "").lower()
    target = str(camp.get("target_faction") or "").lower()
    systems = sorted({s for s, _ in pairs})
    view = act._alignment(systems, data_dir)
    with ThreadPoolExecutor(WORKERS) as ex:
        facts = dict(zip(pairs, ex.map(lambda p: station_info(*p), pairs)))
    docked = {(d["system"].lower(), d["station"].lower()): d for d in _docked()}
    out = {}
    for p in pairs:
        f = dict(facts.get(p) or {})
        d = docked.get((p[0].lower(), (p[1] or "").lower()))
        if d and not f.get("faction"):        # the web has no record; the game told us when you docked
            f.update(faction=d.get("faction"), allegiance=d.get("allegiance") or "Independent",
                     government=d.get("government"))
        v = view.get(p[0]) or {}
        # Labels come only from the factions you set in your campaign. Anything
        # else known against you (wanted, hostile, rival power) is a caution
        # line, not a label.
        fac = (f.get("faction") or "").lower()
        f["risk"] = [w for w in dict.fromkeys(v.get("enemy") or []) if "campaign target" not in w][:3]
        if fac and ours and fac == ours:
            f["stance"], f["stance_text"] = "yours", f"Run by {f['faction']}, the faction you back in your campaign: trading here helps it."
        elif fac and target and fac == target:
            f["stance"], f["stance_text"] = "target", f"Run by {f['faction']}, the campaign target you set: trading here helps it."
        else:
            f["stance"], f["stance_text"] = None, ""
        f["threat"] = (v.get("threat") or {}).get("threat")
        out[p] = f
    return out


def search_stations(q: str, data_dir: str | None = None, places: bool = False) -> dict:
    """Stations whose name starts with q (Ardent), nearest to you first. Fleet
    carriers left out. With places, also systems, planets and sectors."""
    q = (q or "").strip()
    if len(q) < 3:
        return {"rows": [], "places": [], "note": "Type at least 3 letters of a name."}
    try:
        rows = _get(f"{ARDENT}/search/station/name/{urllib.parse.quote(q)}", 3600)
    except Exception as e:
        rows = []
        err = f"Station search failed ({str(e)[:100]})."
        if not places:
            return {"rows": [], "error": err}
    hp = _here_pos()
    out = []
    for r in rows if isinstance(rows, list) else []:
        if _is_carrier(r.get("stationType")) or not r.get("marketId"):
            continue
        d = None
        if hp and r.get("systemX") is not None:
            d = round(math.dist(hp, (r["systemX"], r["systemY"], r["systemZ"])), 1)
        out.append({"kind": "station", "market_id": r["marketId"], "station": _clean(r.get("stationName"), 80),
                    "system": _clean(r.get("systemName"), 64), "type": _type_name(r.get("stationType")),
                    "pad": _pad_text(r.get("maxLandingPadSize")), "pad_n": _pad_n(r.get("maxLandingPadSize")),
                    "ly": d, "surface": _is_surface(r), "body": _clean(r.get("bodyName"), 80) or None,
                    "faction": _clean(r.get("controllingFaction")) or None})
    out.sort(key=lambda r: (r["ly"] is None, r["ly"] or 0, r["station"]))
    return {"rows": out[:25], "more": len(out) > 25,
            "places": search_places(q, data_dir) if places else []}


def find(q: str, kind: str) -> dict:
    """For the Galaxy Map's search as you type: stations (kind "markets", Ardent) or systems the map lacks (kind
    "systems", Spansh) whose name starts with q, with their place. One quick question each; the page works out the
    distances, since it knows where the ship is."""
    q = (q or "").strip()
    if len(q) < 3:
        return {"rows": []}
    try:
        if kind == "markets":
            rows = _get(f"{ARDENT}/search/station/name/{urllib.parse.quote(q)}", 3600)
            return {"rows": [{"name": _clean(r.get("stationName"), 80), "system": _clean(r.get("systemName"), 64), "type": _type_name(r.get("stationType")),
                              "pos": [r.get("systemX"), r.get("systemY"), r.get("systemZ")]} for r in rows if isinstance(rows, list)
                             and r.get("marketId") and not _is_carrier(r.get("stationType"))][:60]}
        res = _get(f"{SPANSH}/search?q={urllib.parse.quote(q)}", 3600)
        recs = [r.get("record") or {} for r in (res.get("results") or []) if isinstance(r, dict) and r.get("type") == "system"]
        return {"rows": [{"name": _clean(r.get("name"), 64), "pos": [r.get("x"), r.get("y"), r.get("z")]} for r in recs if r.get("name")][:30]}
    except Exception:  # noqa: BLE001
        return {"rows": []}


# -------------------------------------------- systems, planets, sectors ---

SECTOR_RE = re.compile(r"^(.+? sector) [a-z]{2}-[a-z] [a-h]", re.I)
SECTOR_MAX = 30                 # systems read for one sector's markets


def _here_pos() -> tuple | None:
    import ed_territory_map as tmap
    here = tmap.current_route().get("here") or {}
    return (here["x"], here["y"], here["z"]) if here.get("x") is not None else None


def _local_systems(prefix: str, data_dir: str | None, limit: int = 60) -> list[dict]:
    """Populated systems from the map data whose name starts with prefix."""
    try:
        import ed_territory_live as live
        if not os.path.exists(live.db_path(data_dir)):
            return []
        conn = live.connect(data_dir)
        try:
            esc = prefix.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = conn.execute("SELECT name, x, y, z FROM systems WHERE name_lc LIKE ? ESCAPE '\\' "
                                "AND COALESCE(population, 0) > 0 ORDER BY name_lc LIMIT ?",
                                (esc + "%", int(limit))).fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    return [{"name": r[0], "pos": (r[1], r[2], r[3]) if r[1] is not None else None} for r in rows]


def _dist(hp: tuple | None, pos: tuple | None) -> float | None:
    return round(math.dist(hp, pos), 1) if hp and pos and None not in pos else None


def search_places(q: str, data_dir: str | None = None) -> list[dict]:
    """Systems, planets and sectors whose name starts with q. Systems and
    sectors come from the map data (populated systems) and Spansh's search,
    planets from Spansh. Each opens the markets of its system (or sector)."""
    q = (q or "").strip()
    ql = q.lower()
    if len(q) < 3:
        return []
    hp = _here_pos()
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, name: str, system: str, pos: tuple | None = None, extra: dict | None = None) -> None:
        k = (kind, name.lower())
        if k in seen:
            return
        seen.add(k)
        out.append({"kind": kind, "name": name, "system": system, "ly": _dist(hp, pos), **(extra or {})})

    local = _local_systems(q, data_dir)
    sectors: dict[str, int] = {}
    for r in local:
        m = SECTOR_RE.match(r["name"])
        if m:
            sectors[m.group(1)] = sectors.get(m.group(1), 0) + 1
    m = re.match(r"^(.+? sector)\b", q, re.I)
    if m:
        name = m.group(1)
        cnt = len(_local_systems(name + " ", data_dir, 5000))
        sectors.setdefault(next((s for s in sectors if s.lower() == name.lower()), name.title()), cnt)
    for name, n in sorted(sectors.items(), key=lambda kv: -kv[1])[:3]:
        cnt = len(_local_systems(name + " ", data_dir, 5000))
        add("sector", name, "", None, {"count": cnt})
    try:
        res = _get(f"{SPANSH}/search?q={urllib.parse.quote(q)}", 3600)
    except Exception:
        res = {}
    for r in (res or {}).get("results") or [] if isinstance(res, dict) else []:
        rec = r.get("record") or {}
        name = _clean(rec.get("name"), 80)
        if not name or not name.lower().startswith(ql):
            continue
        if r.get("type") == "system":
            add("system", name, name, (rec.get("x"), rec.get("y"), rec.get("z")))
        elif r.get("type") == "body" and rec.get("system_name") and rec.get("name") != rec.get("system_name"):
            add("body", name, _clean(rec.get("system_name"), 64), None,
                {"landable": bool(rec.get("is_landable")), "subtype": _clean(rec.get("subtype"), 40) or None,
                 "star": "star" in str(rec.get("subtype") or "").lower() or "dwarf" in str(rec.get("subtype") or "").lower()})
    for r in local[:10]:
        add("system", r["name"], r["name"], r["pos"])
    # Exact matches first, then sectors, systems and planets, nearest first.
    rank = {"sector": 1, "system": 2, "body": 3}
    out.sort(key=lambda r: (r["name"].lower() != ql, rank[r["kind"]], r["ly"] is None, r["ly"] or 0, r["name"]))
    return out[:12]


def _system_rows(system: str, hp: tuple | None) -> list[dict]:
    rows = _get(f"{ARDENT}/system/name/{urllib.parse.quote(system)}/stations", STATION_TTL)
    out = []
    for r in rows if isinstance(rows, list) else []:
        if _is_carrier(r.get("stationType")) or not r.get("marketId"):
            continue
        pos = (r.get("systemX"), r.get("systemY"), r.get("systemZ"))
        out.append({"market_id": r["marketId"], "station": _clean(r.get("stationName"), 80),
                    "system": _clean(r.get("systemName"), 64) or system, "type": _type_name(r.get("stationType")),
                    "surface": _is_surface(r), "body": _clean(r.get("bodyName"), 80) or None,
                    "pad": _pad_text(r.get("maxLandingPadSize")), "pad_n": _pad_n(r.get("maxLandingPadSize")),
                    "ls": round(float(r.get("distanceToArrival") or 0)), "ly": _dist(hp, pos),
                    "faction": _clean(r.get("controllingFaction")) or None,
                    "updated": str(r.get("updatedAt") or "")[:10], "age_days": _age_days(r.get("updatedAt"))})
    out.sort(key=lambda r: (r["surface"], r["ls"], r["station"]))
    return out


def system_markets(system: str = "", body: str = "", sector: str = "", data_dir: str | None = None) -> dict:
    """Every market in a system (or every populated system of a sector), split
    into space stations and surface ones. A planet search marks the markets on
    that planet. Fleet carriers are left out: they move."""
    system, body, sector = (system or "").strip(), (body or "").strip(), (sector or "").strip()
    hp = _here_pos()
    sh = act.ship()
    if sector:
        local = _local_systems(sector + " ", data_dir, 5000)
        # The nearest populated systems first, so a big sector reads the part you can reach.
        local.sort(key=lambda r: (_dist(hp, r["pos"]) is None, _dist(hp, r["pos"]) or 0, r["name"]))
        total = len(local)
        names_ = [r["name"] for r in local]
        if not names_:
            try:
                found = _get(f"{ARDENT}/search/system/name/{urllib.parse.quote(sector)}", 3600)
            except Exception:
                found = []
            names_ = [_clean(r.get("systemName"), 64) for r in found if isinstance(r, dict)][:SECTOR_MAX + 1]
            total = len(names_)
        more = len(names_) > SECTOR_MAX
        names_ = names_[:SECTOR_MAX]
        if not names_:
            return {"error": f"No populated systems found in {sector}.", "ship": sh}
        with ThreadPoolExecutor(WORKERS) as ex:
            lists = list(ex.map(lambda n: _safe_rows(n, hp), names_))
        rows = [r for rs in lists for r in rs]
        rows.sort(key=lambda r: (r["ly"] is None, r["ly"] or 0, r["system"], r["surface"], r["ls"]))
        return {"kind": "sector", "name": sector, "systems": len(names_), "more": more, "total": total, "ship": sh,
                "rows": rows, "space": sum(not r["surface"] for r in rows), "surface": sum(r["surface"] for r in rows),
                "note": "" if rows else f"No markets known in the {len(names_)} populated systems of {sector}."}
    if not system:
        return {"error": "Pick a system, planet or sector.", "ship": sh}
    try:
        rows = _system_rows(system, hp)
    except Exception as e:
        return {"error": f"Market lookup for {system} failed ({str(e)[:100]}).", "ship": sh}
    if body:
        for r in rows:
            r["on_body"] = bool(r["body"]) and r["body"].lower() == body.lower()
        rows.sort(key=lambda r: (not r["on_body"], r["surface"], r["ls"]))
    on_body = sum(1 for r in rows if r.get("on_body"))
    note = "" if rows else f"No markets known in {system}."
    if body and rows and not on_body:
        note = f"No markets on {body} itself; these are the others in {system}."
    return {"kind": "body" if body else "system", "name": body or system, "system": system, "ship": sh,
            "rows": rows, "on_body": on_body, "space": sum(not r["surface"] for r in rows),
            "surface": sum(r["surface"] for r in rows), "note": note}


def _safe_rows(system: str, hp: tuple | None) -> list[dict]:
    try:
        return _system_rows(system, hp)
    except Exception:
        return []


# ------------------------------------------------------------- sellers ---

def _nearby(way: str, system: str, keys: tuple, pad: int, ly: int, carriers: bool) -> list[dict]:
    """Markets near a system that export (sell to you) or import (buy from you) a good. keys: the market symbol
    and, for a rare good, its spaced name too, which is how Ardent files the home station's stock."""
    out, seen = [], set()
    sell = way == "exports"
    for k in keys:
        url = (f"{ARDENT}/system/name/{urllib.parse.quote(system)}/commodity/name/"
               f"{urllib.parse.quote(k)}/nearby/{way}?maxDistance={int(ly)}")
        try:
            rows = act.ardent_search(lambda: _get(url))
        except Exception:
            rows = _spansh_nearby(way, system, k, ly)     # Ardent's commodity search was down on 12-21 (HTTP 500)
        for r in rows if isinstance(rows, list) else []:
            try:
                qty = int((r.get("stock") if sell else r.get("demand")) or 0)
                price = int((r.get("buyPrice") if sell else r.get("sellPrice")) or 0)
                p = int(r.get("maxLandingPadSize") or 0)
            except (TypeError, ValueError):
                continue
            if qty <= 0 or price <= 0 or p < pad or r.get("marketId") in seen:
                continue
            if _is_carrier(r.get("stationType")) and not carriers:
                continue
            seen.add(r.get("marketId"))
            out.append(_market_row(r, price=price, stock=qty) if sell else _market_row(r, price=price, demand=qty))
    out.sort(key=(lambda r: (r["ly"], r["ls"])) if sell else (lambda r: -r["price"]))
    return out


SPANSH_PAGE = 50                # nearest stations read per search
SPANSH_MAX = 64_000_000         # bytes read from one answer


def _spansh_nearby(way: str, system: str, key: str, ly: int) -> list[dict]:
    """The same search through Spansh's station search, for when Ardent fails. Rows come back in Ardent's
    shape so _nearby treats both alike. Raises when Spansh fails too."""
    name = (names().get(key) or {}).get("name") or key
    field = "supply" if way == "exports" else "demand"
    body = {"filters": {"market": [{"name": name, field: {"value": ["1", "999999999"], "comparison": "<=>"}}],
                        "distance": {"min": "0", "max": str(int(ly))}},
            "sort": [{"distance": {"direction": "asc"}}], "size": SPANSH_PAGE, "page": 0,
            "reference_system": system}
    raw = json.dumps(body, sort_keys=True)
    with _lock:
        hit = _mem.get("spansh " + raw)
        if hit and time.time() - hit[0] < LOOKUP_TTL:
            return hit[1]
    req = urllib.request.Request(f"{SPANSH}/stations/search", raw.encode("utf-8"),
                                 {"User-Agent": core.USER_AGENT, "Content-Type": "application/json",
                                  "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        # Each station carries its whole market, outfitting and shipyard (about 70 KB), so 100 stations passed
        # an 8 MB read on 12-21 and the cut text failed to parse.
        blob = resp.read(SPANSH_MAX + 1)
    if len(blob) > SPANSH_MAX:
        raise ValueError("Spansh's answer was too large to read")
    d = json.loads(blob.decode("utf-8"))
    rows = []
    for r in (d or {}).get("results") or []:
        m = next((x for x in r.get("market") or [] if str(x.get("commodity") or "").lower() == name.lower()), None)
        if not m:
            continue
        pad = 3 if r.get("has_large_pad") else 2 if r.get("medium_pads") else 1
        rows.append({"marketId": r.get("market_id"), "stationName": r.get("name"), "systemName": r.get("system_name"),
                     "systemX": r.get("system_x"), "systemY": r.get("system_y"), "systemZ": r.get("system_z"),
                     "bodyName": r.get("body_name"),
                     "stationType": r.get("type"), "maxLandingPadSize": pad,
                     "distanceToArrival": r.get("distance_to_arrival"), "distance": r.get("distance"),
                     "stock": m.get("supply"), "demand": m.get("demand"),
                     "buyPrice": m.get("buy_price"), "sellPrice": m.get("sell_price"),
                     "updatedAt": r.get("market_updated_at")})
    with _lock:
        _mem["spansh " + raw] = (time.time(), rows)
    return rows


def _sellers(system: str, key: str, pad: int, ly: int = DEFAULT_LY, carriers: bool = False, also: tuple = ()) -> list[dict]:
    return _nearby("exports", system, (key, *also), pad, ly, carriers)


def _buyers(system: str, key: str, pad: int, ly: int = DEFAULT_LY, carriers: bool = False, also: tuple = ()) -> list[dict]:
    return _nearby("imports", system, (key, *also), pad, ly, carriers)


def _market_row(r: dict, price: int, stock: int | None = None, demand: int | None = None) -> dict:
    return {"market_id": r.get("marketId"), "station": _clean(r.get("stationName"), 80),
            "system": _clean(r.get("systemName"), 64), "type": _clean(r.get("stationType"), 30),
            "pad": _pad_text(r.get("maxLandingPadSize")), "pad_n": _pad_n(r.get("maxLandingPadSize")),
            "ls": round(float(r.get("distanceToArrival") or 0)),
            "ly": round(float(r.get("distance") or 0), 1), "price": price, "stock": stock, "demand": demand,
            "updated": str(r.get("updatedAt") or "")[:10], "age_days": _age_days(r.get("updatedAt")),
            "carrier": _is_carrier(r.get("stationType"))}


# ------------------------------------------------------ station rates ---

def _ardent_market(mid: int, data_dir: str | None) -> tuple[list[dict], str | None] | None:
    try:
        rows = _get(f"{ARDENT}/market/{mid}/commodities")
    except Exception:
        return None
    if not isinstance(rows, list) or not rows:
        return None
    items, when = [], None
    for r in rows:
        key = act._norm(r.get("commodityName"))
        if not key:
            continue
        info = display(key, data_dir)
        items.append({"key": key, "name": info["name"], "category": info["category"],
                      "buy": int(r.get("buyPrice") or 0), "sell": int(r.get("sellPrice") or 0),
                      "stock": int(r.get("stock") or 0), "demand": int(r.get("demand") or 0)})
        when = max(when or "", str(r.get("updatedAt") or ""))
    return items, when


def _spansh_market(mid: int, data_dir: str | None) -> tuple[list[dict], str | None, dict] | None:
    try:
        d = _get(f"{SPANSH}/station/{mid}")
    except Exception:
        return None
    rec = (d or {}).get("record") if isinstance(d, dict) else None
    if not isinstance(rec, dict) or not isinstance(rec.get("market"), list) or not rec["market"]:
        return None
    items = []
    for r in rec["market"]:
        key = _key_for(r.get("commodity"))
        if not key:
            continue
        info = names(data_dir).get(key) or {"name": _clean(r.get("commodity"), 60),
                                             "category": _cat(r.get("category"))}
        items.append({"key": key, "name": info["name"], "category": info["category"],
                      "buy": int(r.get("buy_price") or 0), "sell": int(r.get("sell_price") or 0),
                      "stock": int(r.get("supply") or 0), "demand": int(r.get("demand") or 0)})
    meta = {"station": _clean(rec.get("name"), 80), "system": _clean(rec.get("system_name"), 64)}
    return items, rec.get("market_updated_at"), meta


def _station_facts(system: str, station_name: str, data_dir: str | None) -> dict:
    """What the station panel says besides prices: who runs it, its type, pads, economy and services."""
    if not system:
        return {}
    info = station_info(system, station_name)
    return {"station": station_name, "system": system, "align": _alignments([(system, station_name)], data_dir).get((system, station_name), {}),
            "pad_n": info.get("pad_n"), "pad": _pad_text(info["pad_n"]) if info.get("pad_n") else None,
            "type": info.get("type"), "body": info.get("body"), "surface": info.get("surface"), "ls": info.get("ls"),
            "economy": info.get("economy"), "economy2": info.get("economy2"), "services": info.get("services") or []}


def station(market_id: Any, system: str = "", station_name: str = "", data_dir: str | None = None) -> dict:
    """Everything one station buys and sells: your own saved copy first, else the
    newer of Ardent and Spansh. Without a market id (a mission names only the
    station and its system) the id is looked up by name."""
    try:
        mid = int(market_id or 0)
    except (TypeError, ValueError):
        return {"error": "Unknown station."}
    snaps = snapshot(data_dir)
    if mid <= 0:
        if not system or not station_name:
            return {"error": "Unknown station."}
        same = [k for k, v in snaps.items() if str(v.get("station") or "").lower() == station_name.lower()
                and str(v.get("system") or "").lower() == system.lower()]
        mid = int(same[0]) if same else int(station_info(system, station_name).get("market_id") or 0)
    snap = snaps.get(str(mid))
    if snap:
        items, source, when = snap["items"], "your last visit", snap.get("timestamp")
        system, station_name = snap["system"], snap["station"]
        for it in items:                        # names saved before the name list existed
            it.update({k: v for k, v in display(it["key"], data_dir).items() if not it.get(k) or it[k] == "Other"})
            it["category"] = _cat(it["category"])
    else:
        ar = _ardent_market(mid, data_dir) if mid > 0 else None
        sp = _spansh_market(mid, data_dir) if mid > 0 else None
        if ar and (not sp or str(ar[1] or "") >= str(sp[1] or "")):
            items, when = ar
            source = "players' uploads (EDDN via Ardent Insight)"
        elif sp:
            items, when, meta = sp
            source = "players' uploads (EDDN via Spansh)"
            system = system or meta["system"]
            station_name = station_name or meta["station"]
        else:
            return {"error": "No prices found for this station: nobody has uploaded its market yet, or the price services are down right now. Dock there and open its market once to keep your own copy.",
                    **_station_facts(system, station_name, data_dir)}
    sells = sorted([i for i in items if i["stock"] > 0 and i["buy"] > 0], key=lambda i: (i["category"], i["name"]))
    buys = sorted([i for i in items if i["demand"] > 0 and i["sell"] > 0 and not (i["stock"] > 0 and i["buy"] > 0)],
                  key=lambda i: (i["category"], i["name"]))
    goods = mission_goods()
    _mark(sells, goods)
    _mark(buys, goods)
    return {"pad_n": None, "pad": None, "type": None, "body": None, "surface": None, "align": {},
            **_station_facts(system, station_name, data_dir),
            "market_id": mid, "station": station_name, "system": system, "source": source,
            "updated": str(when or "")[:16].replace("T", " "), "age_days": _age_days(when),
            "sells": sells, "buys": buys, "items": items,
            "empty": len(items) - len(sells) - len(buys)}


# ------------------------------------------------------------ compare ---

def compare(a: dict, b: dict, data_dir: str | None = None) -> dict:
    """Two stations' markets side by side: each good's prices at both, and the
    profit per ton buying at one and selling at the other."""
    try:
        _save_prefs(data_dir, compare={"a": {k: a.get(k) for k in ("market_id", "station", "system")},
                                       "b": {k: b.get(k) for k in ("market_id", "station", "system")}})
    except OSError:
        pass
    sa = station(a.get("market_id"), a.get("system") or "", a.get("station") or "", data_dir)
    sb = station(b.get("market_id"), b.get("system") or "", b.get("station") or "", data_dir)
    for s, w in ((sa, "first"), (sb, "second")):
        if s.get("error"):
            return {"error": f"The {w} station: {s['error']}"}
    ia = {i["key"]: i for i in sa["items"]}
    ib = {i["key"]: i for i in sb["items"]}
    goods = mission_goods()
    rows = []
    for k in sorted(set(ia) | set(ib)):
        x, y = ia.get(k) or {}, ib.get(k) or {}
        info = x or y
        a_buy = x["buy"] if x.get("stock", 0) > 0 and x.get("buy", 0) > 0 else None
        b_buy = y["buy"] if y.get("stock", 0) > 0 and y.get("buy", 0) > 0 else None
        a_sell = x["sell"] if x.get("demand", 0) > 0 and x.get("sell", 0) > 0 else None
        b_sell = y["sell"] if y.get("demand", 0) > 0 and y.get("sell", 0) > 0 else None
        if not any((a_buy, b_buy, a_sell, b_sell)):
            continue
        rows.append({"key": k, "name": info["name"], "category": info["category"],
                     "a_buy": a_buy, "a_stock": x.get("stock") or 0, "a_sell": a_sell, "a_demand": x.get("demand") or 0,
                     "b_buy": b_buy, "b_stock": y.get("stock") or 0, "b_sell": b_sell, "b_demand": y.get("demand") or 0,
                     "ab": (b_sell - a_buy) if a_buy and b_sell else None,
                     "ba": (a_sell - b_buy) if b_buy and a_sell else None,
                     "mission": goods.get(k) or None, "build": build_goods().get(k) or None})
    pa, pb = act.system_pos(sa["system"], data_dir), act.system_pos(sb["system"], data_dir)
    head = lambda s: {k: s.get(k) for k in ("market_id", "station", "system", "source", "updated", "age_days", "align",
                                             "pad", "pad_n")}
    return {"a": head(sa), "b": head(sb), "rows": rows,
            "ly": round(math.dist(pa, pb), 1) if pa and pb else None,
            "categories": sorted({r["category"] for r in rows})}


# ------------------------------------------------------- best to sell ---

def _best_compute(target: dict, ly: int, data_dir: str | None) -> dict:
    sh = act.ship()
    pad = sh.get("pad") or 1
    cap = sh.get("cargo") or 0
    st = station(target["market_id"], target["system"], target["station"], data_dir)
    if st.get("error"):
        raise RuntimeError(st["error"])
    wanted = [i for i in st["sells"] + st["buys"] if i["demand"] > 0 and i["sell"] > 0]
    with _lock:
        _job.update(done=0, total=len(wanted))
    errors: list[str] = []

    def one(it: dict) -> dict | None:
        try:
            srcs = _sellers(target["system"], it["key"], pad, ly)
        except Exception as e:
            errors.append(f"{it['name']}: {str(e)[:80]}")
            srcs = []
        with _lock:
            _job["done"] = _job.get("done", 0) + 1
        srcs = [s for s in srcs if s["market_id"] != target["market_id"]][:SELLERS_PER_GOOD]
        if not srcs:
            return None
        near = srcs[0]
        return {"key": it["key"], "name": it["name"], "category": it["category"], "sell": it["sell"],
                "demand": it["demand"], "nearest": near, "sources": srcs,
                "profit": it["sell"] - near["price"],
                "best_profit": it["sell"] - min(s["price"] for s in srcs)}

    with ThreadPoolExecutor(WORKERS) as ex:
        rows = [r for r in ex.map(one, wanted) if r]
    pairs = sorted({(s["system"], s["station"]) for r in rows for s in r["sources"]})
    al = _alignments(pairs, data_dir)
    for r in rows:
        for s in r["sources"]:
            s["align"] = al.get((s["system"], s["station"]), {})
        units = min(x for x in (cap or 10**9, r["nearest"]["stock"] or 0, r["demand"] or 0))
        r["hold_profit"] = r["profit"] * units if r["profit"] > 0 else 0
    _mark(rows, mission_goods())
    rows.sort(key=lambda r: -r["profit"])
    return {"target": target, "target_source": st["source"], "target_updated": st["updated"],
            "target_age_days": st["age_days"], "ship": sh, "rows": rows, "searched_ly": ly,
            "skipped": len(wanted) - len(rows), "errors": errors[:10],
            "categories": sorted({r["category"] for r in rows}), "at": time.time()}


def _run(target: dict, ly: int, data_dir: str | None) -> None:
    try:
        res = _best_compute(target, ly, data_dir)
        with _lock:
            _job.update(state="ready", result=res, error=None)
    except Exception as e:
        with _lock:
            _job.update(state="error", error=str(e)[:300])


def best(data_dir: str | None = None, refresh: bool = False) -> dict:
    """Best goods to sell at the chosen station. Runs in the background and is
    polled: returns progress while working, then the ranked list."""
    target = sell_at(data_dir)
    ly = radius(data_dir)
    stations = [{"market_id": d["market_id"], "station": d["station"], "system": d["system"],
                 "pad": d["pad"], "pad_n": d["pad_n"], "faction": d.get("faction"),
                 "label": f"{d['station']}, {d['system']}"} for d in _docked()[:25]]
    if target and not any(s["market_id"] == target["market_id"] for s in stations):
        stations.insert(0, {"market_id": target["market_id"], "station": target["station"],
                            "system": target["system"], "label": f"{target['station']}, {target['system']}"})
    if not target:
        return {"state": "none", "stations": stations, "ly": ly, "radii": RADII, "ship": act.ship(),
                "compare": _prefs(data_dir).get("compare"),
                "note": "Dock at a station or find one by name: the list is for a station you trade at."}
    with _lock:
        same = (_job.get("target") or {}).get("market_id") == target["market_id"] and _job.get("ly") == ly
        fresh = _job.get("state") == "ready" and time.time() - (_job.get("result") or {}).get("at", 0) < BEST_TTL
        working = _job.get("state") == "working" and same
        if not working and (refresh or not same or not fresh):
            _job.clear()
            _job.update(state="working", target=target, ly=ly, done=0, total=0, started=time.time())
            threading.Thread(target=_run, args=(target, ly, data_dir), daemon=True).start()
        out = {k: v for k, v in _job.items() if k != "result"}
        if _job.get("state") == "ready":
            out["result"] = _job["result"]
    out.update(stations=stations, target=target, ly=ly, radii=RADII, compare=_prefs(data_dir).get("compare"),
               ship=act.ship())
    return out


# ---------------------------------------------------- commodity search ---

def commodities(data_dir: str | None = None) -> list[dict]:
    """Every commodity name for the search box."""
    nm = names(data_dir)
    return sorted(({"key": k, **v} for k, v in nm.items()), key=lambda d: d["name"])


WIDER_LY = (500, 1000)   # rare goods (Hardware Diagnostic Sensor: nearest station seller 263 ly out on 12-15)


def _widen(find, origin: str, key: str, pad: int, ly: int, **kw) -> tuple[list[dict], int]:
    """Markets within the chosen range; when there are none, the same search out to 500 and then 1000 ly."""
    rows = find(origin, key, pad, ly, **kw)
    for far in WIDER_LY:
        if rows or far <= ly:
            break
        rows, ly = find(origin, key, pad, far, **kw), far
    return rows[:12], ly


def commodity(key: str, data_dir: str | None = None, near: str | None = None) -> dict:
    """Where to buy and where to sell one good, nearest first, around you (or the sell station)."""
    key = act._norm(key)
    if not key:
        return {"error": "Type a commodity name."}
    import ed_territory_map as tmap
    here = (tmap.current_route().get("here") or {}).get("name")
    target = sell_at(data_dir)
    origin = near or here or (target or {}).get("system")
    if not origin:
        return {"error": "Your location is not known yet."}
    pad = act.ship().get("pad") or 1
    ly = radius(data_dir)
    info = display(key, data_dir)
    carriers = bool(_prefs(data_dir).get("carriers"))
    also = (info["name"].lower(),) if info.get("rare") and info["name"].lower() != key else ()
    try:
        srcs, buy_ly = _widen(_sellers, origin, key, pad, ly, carriers=carriers, also=also)
        dsts, sell_ly = _widen(_buyers, origin, key, pad, ly, carriers=carriers, also=also)
    except Exception as e:
        return {"error": f"Market lookup failed ({str(e)[:120]})."}
    al = _alignments(sorted({(r["system"], r["station"]) for r in srcs + dsts}), data_dir)
    for r in srcs + dsts:
        r["align"] = al.get((r["system"], r["station"]), {})
    at_target = None
    if target:
        snap = snapshot(data_dir).get(str(target["market_id"]))
        for it in (snap or {}).get("items") or []:
            if it["key"] == key:
                at_target = {"station": target["station"], "sell": it["sell"], "demand": it["demand"],
                             "buy": it["buy"], "stock": it["stock"]}
    return {"key": key, "name": info["name"], "category": info["category"], "origin": origin, "ly": ly,
            "buy_ly": buy_ly, "sell_ly": sell_ly, "carriers": carriers, "rare": bool(info.get("rare")),
            "buy_from": srcs, "sell_to": dsts, "at_target": at_target,
            "mission": mission_goods().get(key) or None, "build": build_goods().get(key) or None}


# ------------------------------------------------- engineering materials ---
# Not sold at markets: a material trader swaps one material for another of the same type. Which type a trader
# takes follows its station's economy. Guardian and Thargoid materials can't be traded at all.

TRADER_ECONOMY = {"Raw": ("Extraction", "Refinery"), "Manufactured": ("Industrial",),
                  "Encoded": ("HighTech", "Military")}
GRADE_CAP = {1: 300, 2: 250, 3: 200, 4: 150, 5: 100}
MAT_HOW = {
    "Raw": "Found on planet surfaces (drive the SRV, or mine outcrops and crystals) and in Raw material signal sources.",
    "Manufactured": "Dropped by ships you destroy, found in High Grade Emissions signals, wreckage and settlements.",
    "Encoded": "Scan ships, wakes, data points, beacons and Encoded emissions signals.",
}
SPECIAL_HOW = "A Guardian or Thargoid material: material traders don't take it. Collect it at Guardian sites or Thargoid sites and wrecks."


def _fdev_materials(data_dir: str | None) -> list[dict]:
    """EDCD FDevIDs material list: symbol, name, type, group and grade, cached a week."""
    path = core._side_file(data_dir, "material_names.json")
    cached = core._read_json(path, {})
    if isinstance(cached, dict) and time.time() - cached.get("t", 0) < NAMES_TTL and cached.get("rows"):
        return cached["rows"]
    rows: list[dict] = []
    try:
        req = urllib.request.Request(f"{FDEVIDS}/material.csv", headers={"User-Agent": core.USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read(500_000).decode("utf-8", "replace")
        for r in csv.DictReader(io.StringIO(text)):
            kind = str(r.get("type") or "")
            if not r.get("symbol") or not r.get("name") or kind not in TRADER_ECONOMY:
                continue
            grp = str(r.get("category") or "")
            rows.append({"symbol": str(r["symbol"]).lower(), "name": _clean(r["name"], 60), "kind": kind,
                         "group": "" if grp in ("", "None") else (f"Raw group {grp}" if kind == "Raw" else _clean(grp, 40)),
                         "grade": int(r.get("rarity") or 0) or None})
    except Exception:
        rows = []
    if rows:
        try:
            core._write_json(path, {"t": time.time(), "rows": rows})
        except OSError:
            pass
        return rows
    return (cached or {}).get("rows") or []


def materials(data_dir: str | None = None) -> list[dict]:
    """Every engineering material for the search box. Keys start with 'mat:' so Tungsten the material and
    Tungsten the commodity stay apart."""
    return [{"key": "mat:" + m["symbol"], "name": m["name"], "category": m["kind"] + " materials",
             "material": True, "grade": m["grade"], "group": m["group"]}
            for m in sorted(_fdev_materials(data_dir), key=lambda m: m["name"])]


def _traders(system: str, kind: str, pad: int) -> list[dict]:
    """Material traders for one type near a system, nearest first. Ardent gives the 20 nearest of every type."""
    rows = _get(f"{ARDENT}/system/name/{urllib.parse.quote(system)}/nearest/material-trader")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if r.get("primaryEconomy") not in TRADER_ECONOMY[kind]:
            continue
        try:
            if int(r.get("maxLandingPadSize") or 0) < pad:
                continue
        except (TypeError, ValueError):
            continue
        row = _market_row(r, price=0)
        row["economy"] = "High Tech" if r.get("primaryEconomy") == "HighTech" else _clean(r.get("primaryEconomy"), 20)
        out.append(row)
    out.sort(key=lambda r: (r["ly"], r["ls"]))
    return out[:8]


def material(key: str, data_dir: str | None = None, have: dict | None = None) -> dict:
    """One engineering material: its type and grade, how many you hold, how to get it, and the nearest material
    traders that take its type. have: the game state's materials items (journal name -> count)."""
    sym = str(key or "").lower().removeprefix("mat:")
    m = next((x for x in _fdev_materials(data_dir) if x["symbol"] == sym), None)
    if not m:
        return {"error": "Unknown material."}
    import ed_territory_map as tmap
    origin = (tmap.current_route().get("here") or {}).get("name")
    pad = act.ship().get("pad") or 1
    count = None
    if isinstance(have, dict):
        count = int((have.get(sym) or {}).get("count") or 0)
    out = {"key": "mat:" + sym, "name": m["name"], "material": True, "kind": m["kind"], "group": m["group"],
           "grade": m["grade"], "cap": GRADE_CAP.get(m["grade"]), "have": count, "origin": origin,
           "how": MAT_HOW[m["kind"]] if m["group"] else SPECIAL_HOW, "tradeable": bool(m["group"]),
           "trader_economy": " or ".join("High Tech" if e == "HighTech" else e for e in TRADER_ECONOMY[m["kind"]]),
           "traders": []}
    if not m["group"]:
        return out
    if not origin:
        out["error"] = "Your location is not known yet, so no traders were looked up."
        return out
    try:
        out["traders"] = _traders(origin, m["kind"], pad)
    except Exception as e:
        out["error"] = f"Trader lookup failed ({str(e)[:120]})."
    return out
