"""Market tab: where to buy, what sells best at your station, and every station's rates.

Three views, all for the dashboard:

- Best to sell at a station (by default the last station you docked at that
  your campaign faction controls, Laconia Reclamation for FFMF): every good it
  buys, ranked by profit per ton against the nearest market that sells it, with
  that market's alignment (controlling faction, allegiance, government and the
  campaign's view of it: ours, enemy or neutral).
- Commodity search: the nearest places to buy and to sell one good.
- Station rates: everything one station buys and sells.

Prices for stations you have docked at come from the game's own Market.json,
saved per station each time it changes (`market_snaps.json`), so they are as
fresh as your last visit. Everything else comes from players' uploads through
EDDN (Ardent Insight) and can be days or weeks old; every row says how old.
"""
from __future__ import annotations

import glob
import json
import math
import os
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import ed_territory_core as core
import ed_territory_active as act

ARDENT = act.ARDENT
SEARCH_LY = 60                  # how far around the sell station to look for sellers
SELLERS_PER_GOOD = 5            # sellers kept per good (nearest first)
BEST_TTL = 20 * 60              # seconds a best-to-sell result is reused
LOOKUP_TTL = 30 * 60            # seconds one Ardent lookup is reused
STATION_TTL = 6 * 3600          # station facts (faction, allegiance) change slowly
WORKERS = 4                     # parallel lookups, kept low to be kind to Ardent
JOURNAL_DAYS = 30

_lock = threading.Lock()
_mem: dict[str, tuple[float, Any]] = {}       # url -> (time, value)
_job: dict[str, Any] = {"state": "idle"}


# ------------------------------------------------------------- helpers ---

def _clean(v: Any, n: int = 80) -> str:
    return act._clean(v, n)


def _get(url: str, ttl: float = LOOKUP_TTL) -> Any:
    """Ardent lookup with an in-memory cache shared by every view."""
    now = time.time()
    with _lock:
        hit = _mem.get(url)
        if hit and now - hit[0] < ttl:
            return hit[1]
    v = act._http_json(url)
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
    try:
        return "SML"[max(1, min(3, int(p))) - 1]
    except (TypeError, ValueError):
        return "?"


def _is_carrier(station_type: Any) -> bool:
    return "carrier" in str(station_type or "").lower()


# ------------------------------------------------------ own snapshots ---

def _snaps_path(data_dir: str | None) -> str:
    return core._side_file(data_dir, "market_snaps.json")


def _prefs_path(data_dir: str | None) -> str:
    return core._side_file(data_dir, "market_prefs.json")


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
                              "category": _clean(it.get("Category_Localised"), 40) or "Other",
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


def names(data_dir: str | None = None) -> dict[str, dict]:
    """Commodity key -> display name and category, from every saved market."""
    out: dict[str, dict] = {}
    for s in snapshot(data_dir).values():
        for it in s.get("items") or []:
            out.setdefault(it["key"], {"name": it["name"], "category": it["category"]})
    return out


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
                lines = [ln for ln in fh if '"Docked"' in ln or ('"Location"' in ln and '"Docked"' in ln)]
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
                   "pad": _pad_text(3 if (ev.get("LandingPads") or {}).get("Large") else 2
                                    if (ev.get("LandingPads") or {}).get("Medium") else 1),
                   "at": ev.get("timestamp")}
            seen[mid] = row
            order.append(row)
    return order


def sell_at(data_dir: str | None = None, jdir: str | None = None) -> dict | None:
    """The station the best-to-sell list is for: the saved choice, else the last
    docked station your campaign faction controls, else the last docked one."""
    docked = _docked(jdir)
    pref = core._read_json(_prefs_path(data_dir), {})
    want = str((pref or {}).get("sell_at") or "")
    if want:
        for d in docked:
            if str(d["market_id"]) == want:
                return d
        snap = snapshot(data_dir).get(want)
        if snap:
            return {"market_id": snap["market_id"], "station": snap["station"], "system": snap["system"],
                    "faction": None, "pad": "?", "at": snap.get("timestamp")}
    ours = str((core.load_campaign(data_dir) or {}).get("our_faction") or "").lower()
    if ours:
        for d in docked:
            if (d.get("faction") or "").lower() == ours:
                return d
    return docked[0] if docked else None


def set_sell_at(market_id: Any, data_dir: str | None = None) -> dict:
    try:
        mid = int(market_id)
    except (TypeError, ValueError):
        return {"error": "Pick a station from the list."}
    core._write_json(_prefs_path(data_dir), {"sell_at": str(mid)})
    with _lock:
        _job.clear()
        _job["state"] = "idle"
    return {"ok": True}


# --------------------------------------------------------- station facts ---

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
                "body": _clean(r.get("bodyName"), 80) or None}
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
    out = {}
    for p in pairs:
        f = dict(facts.get(p) or {})
        v = view.get(p[0]) or {}
        why = list(dict.fromkeys(v.get("enemy") or []))
        fac = (f.get("faction") or "").lower()
        if fac and target and fac == target:
            why.insert(0, f"run by {f['faction']}, the campaign target")
        if fac and ours and fac == ours:
            f["stance"], f["stance_text"] = "ours", f"Run by {f['faction']}, our faction: trading here helps it."
        elif why:
            f["stance"], f["stance_text"] = "enemy", "Enemy: " + "; ".join(dict.fromkeys(why))[:200]
        else:
            f["stance"], f["stance_text"] = "neutral", "Neutral to the campaign."
        th = v.get("threat") or {}
        f["threat"] = th.get("threat")
        out[p] = f
    return out


# ------------------------------------------------------------- sellers ---

def _sellers(system: str, key: str, pad: int, ly: int = SEARCH_LY) -> list[dict]:
    url = (f"{ARDENT}/system/name/{urllib.parse.quote(system)}/commodity/name/"
           f"{urllib.parse.quote(key)}/nearby/exports?maxDistance={int(ly)}")
    rows = _get(url)
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            stock, price, p = int(r.get("stock") or 0), int(r.get("buyPrice") or 0), int(r.get("maxLandingPadSize") or 0)
        except (TypeError, ValueError):
            continue
        if stock <= 0 or price <= 0 or p < pad or _is_carrier(r.get("stationType")):
            continue
        out.append(_market_row(r, price=price, stock=stock))
    out.sort(key=lambda r: (r["ly"], r["ls"]))
    return out


def _buyers(system: str, key: str, pad: int, ly: int = SEARCH_LY) -> list[dict]:
    url = (f"{ARDENT}/system/name/{urllib.parse.quote(system)}/commodity/name/"
           f"{urllib.parse.quote(key)}/nearby/imports?maxDistance={int(ly)}")
    rows = _get(url)
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            demand, price, p = int(r.get("demand") or 0), int(r.get("sellPrice") or 0), int(r.get("maxLandingPadSize") or 0)
        except (TypeError, ValueError):
            continue
        if demand <= 0 or price <= 0 or p < pad or _is_carrier(r.get("stationType")):
            continue
        out.append(_market_row(r, price=price, demand=demand))
    out.sort(key=lambda r: -r["price"])
    return out


def _market_row(r: dict, price: int, stock: int | None = None, demand: int | None = None) -> dict:
    return {"market_id": r.get("marketId"), "station": _clean(r.get("stationName"), 80),
            "system": _clean(r.get("systemName"), 64), "type": _clean(r.get("stationType"), 30),
            "pad": _pad_text(r.get("maxLandingPadSize")), "ls": round(float(r.get("distanceToArrival") or 0)),
            "ly": round(float(r.get("distance") or 0), 1), "price": price, "stock": stock, "demand": demand,
            "updated": str(r.get("updatedAt") or "")[:10], "age_days": _age_days(r.get("updatedAt"))}


# ------------------------------------------------------ station rates ---

def station(market_id: Any, system: str = "", station_name: str = "", data_dir: str | None = None) -> dict:
    """Everything one station buys and sells. Your own saved copy first, else EDDN."""
    try:
        mid = int(market_id)
    except (TypeError, ValueError):
        return {"error": "Unknown station."}
    snap = snapshot(data_dir).get(str(mid))
    nm = names(data_dir)
    if snap:
        items, source, when = snap["items"], "your game (Market.json)", snap.get("timestamp")
        system, station_name = snap["system"], snap["station"]
    else:
        try:
            rows = _get(f"{ARDENT}/market/{mid}/commodities")
        except Exception as e:
            return {"error": f"No market data for this station ({str(e)[:80]})."}
        items, when = [], None
        for r in rows if isinstance(rows, list) else []:
            key = act._norm(r.get("commodityName"))
            info = nm.get(key) or {}
            items.append({"key": key, "name": info.get("name") or str(r.get("commodityName") or "").title(),
                          "category": info.get("category") or "Other",
                          "buy": int(r.get("buyPrice") or 0), "sell": int(r.get("sellPrice") or 0),
                          "stock": int(r.get("stock") or 0), "demand": int(r.get("demand") or 0)})
            when = max(when or "", str(r.get("updatedAt") or ""))
        source = "players' uploads (EDDN via Ardent Insight)"
    sells = sorted([i for i in items if i["stock"] > 0 and i["buy"] > 0], key=lambda i: (i["category"], i["name"]))
    buys = sorted([i for i in items if i["demand"] > 0 and i["sell"] > 0 and not (i["stock"] > 0 and i["buy"] > 0)],
                  key=lambda i: (i["category"], i["name"]))
    al = _alignments([(system, station_name)], data_dir).get((system, station_name), {}) if system else {}
    return {"market_id": mid, "station": station_name, "system": system, "source": source,
            "updated": str(when or "")[:16].replace("T", " "), "age_days": _age_days(when),
            "align": al, "sells": sells, "buys": buys,
            "empty": len(items) - len(sells) - len(buys)}


# ------------------------------------------------------- best to sell ---

def _best_compute(target: dict, data_dir: str | None) -> dict:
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
            srcs = _sellers(target["system"], it["key"], pad)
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
    rows.sort(key=lambda r: -r["profit"])
    return {"target": target, "target_source": st["source"], "target_updated": st["updated"],
            "target_age_days": st["age_days"], "ship": sh, "rows": rows, "searched_ly": SEARCH_LY,
            "skipped": len(wanted) - len(rows), "errors": errors[:10], "at": time.time()}


def _run(target: dict, data_dir: str | None) -> None:
    try:
        res = _best_compute(target, data_dir)
        with _lock:
            _job.update(state="ready", result=res, error=None)
    except Exception as e:
        with _lock:
            _job.update(state="error", error=str(e)[:300])


def best(data_dir: str | None = None, refresh: bool = False) -> dict:
    """Best goods to sell at the chosen station. Runs in the background and is
    polled: returns progress while working, then the ranked list."""
    target = sell_at(data_dir)
    stations = [{"market_id": d["market_id"], "label": f"{d['station']}, {d['system']}"} for d in _docked()[:25]]
    if not target:
        return {"state": "none", "stations": stations,
                "note": "Dock at a station first: the list is for a station you trade at."}
    with _lock:
        same = (_job.get("target") or {}).get("market_id") == target["market_id"]
        fresh = _job.get("state") == "ready" and time.time() - (_job.get("result") or {}).get("at", 0) < BEST_TTL
        working = _job.get("state") == "working"
        if not working and (refresh or not same or not fresh):
            _job.clear()
            _job.update(state="working", target=target, done=0, total=0, started=time.time())
            threading.Thread(target=_run, args=(target, data_dir), daemon=True).start()
        out = {k: v for k, v in _job.items() if k != "result"}
        if _job.get("state") == "ready":
            out["result"] = _job["result"]
    out["stations"] = stations
    out["target"] = target
    return out


# ---------------------------------------------------- commodity search ---

def commodities(data_dir: str | None = None) -> list[dict]:
    """Every commodity name for the search box."""
    nm = names(data_dir)
    try:
        rows = _get(f"{ARDENT}/commodities", 24 * 3600)
    except Exception:
        rows = []
    for r in rows if isinstance(rows, list) else []:
        k = act._norm(r.get("commodityName"))
        if k and k not in nm and " " not in str(r.get("commodityName")):
            nm[k] = {"name": str(r.get("commodityName")).title(), "category": "Other"}
    return sorted(({"key": k, **v} for k, v in nm.items()), key=lambda d: d["name"])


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
    try:
        srcs = _sellers(origin, key, pad)[:12]
        dsts = _buyers(origin, key, pad)[:12]
    except Exception as e:
        return {"error": f"Market lookup failed ({str(e)[:120]})."}
    al = _alignments(sorted({(r["system"], r["station"]) for r in srcs + dsts}), data_dir)
    for r in srcs + dsts:
        r["align"] = al.get((r["system"], r["station"]), {})
    info = names(data_dir).get(key) or {}
    at_target = None
    if target:
        snap = snapshot(data_dir).get(str(target["market_id"]))
        for it in (snap or {}).get("items") or []:
            if it["key"] == key:
                at_target = {"station": target["station"], "sell": it["sell"], "demand": it["demand"],
                             "buy": it["buy"], "stock": it["stock"]}
    return {"key": key, "name": info.get("name") or key.title(), "origin": origin, "ly": SEARCH_LY,
            "buy_from": srcs, "sell_to": dsts, "at_target": at_target}
