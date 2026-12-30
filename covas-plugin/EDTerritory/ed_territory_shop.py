"""The shopping list: everything your builds and missions still need, grouped by the market to buy it at.

Adds up what is left for every build and mission (your hold is taken off once), looks up who sells each good, and
picks the nearest market that suits: your ship fits its pad, it has enough in stock, and nothing is known against you
there. When one market sells several of the goods and is hardly further away than each good's own nearest seller, they
are bought there together, so there are fewer stops. Every good keeps its other markets, for the player to choose from.

A build can need twenty goods and one search can take ten seconds, so the searches run in the background: the page
asks again until nothing is pending, and shows what is known so far.
"""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import ed_territory_active as act
import ed_territory_market as market

KEEP = 20 * 60                  # seconds a search is reused
RETRY = 60                      # seconds before a search that failed is tried again
OTHERS = 8                      # other markets listed for each good
NEAR_LY, NEAR_PART = 10.0, 0.25     # a shared market may be this much further than the nearest one (the larger counts)

_lock = threading.Lock()
_found: dict[tuple, dict] = {}      # (good, system, pad, ly, carriers) -> {"t", "rows", "ly", "error"}
_busy: set[tuple] = set()
_pool: ThreadPoolExecutor | None = None
_views: dict[str, tuple[float, dict]] = {}      # system -> what the campaign and the threat map say of it


def needs(what: str = "all", near: str = "me", here: str | None = None, jdir: str | None = None,
          data_dir: str | None = None) -> list[dict]:
    """What is still to buy: one entry per good and place to measure from (you, or each build and hand-in), with what
    it is for. The hold is used up once, for missions first, since those have a deadline."""
    raw: list[dict] = []
    if what in ("all", "missions"):
        for m in act.active(jdir):
            left = (m.get("count") or 0) - (m.get("delivered") or 0)
            if m.get("commodity_key") and m.get("kind") in ("source", "deliver") and left > 0:
                raw.append({"key": m["commodity_key"], "name": m.get("commodity"), "left": left, "kind": "mission", "title": m["title"],
                            "system": m.get("dest_system") or m.get("from_system"), "left_s": m.get("left_s"), "who": m.get("cmdr")})
    if what in ("all", "builds"):
        for b in act.builds(jdir, data_dir=data_dir).get("builds") or []:
            for c in b.get("commodities") or []:
                if c.get("left"):
                    raw.append({"key": c["key"], "name": c.get("name"), "left": c["left"], "kind": "build", "title": b["station"],
                                "system": b.get("system"), "left_s": None, "who": b.get("owner")})
    hold = act.hold(jdir)
    out: dict[tuple, dict] = {}
    for r in raw:
        used = min(hold.get(r["key"], 0), r["left"])
        if used:
            hold[r["key"]] -= used
        n = r["left"] - used
        if n <= 0:
            continue
        ref = (r["system"] if near == "site" else here) or here or r["system"]
        if not ref:
            continue
        e = out.setdefault((r["key"], ref.lower()), {"key": r["key"], "name": r["name"] or r["key"], "ref": ref, "need": 0, "for": []})
        e["need"] += n
        e["for"].append({"kind": r["kind"], "title": r["title"], "system": r["system"], "need": n, "left_s": r["left_s"], "who": r["who"]})
    return list(out.values())


def _search(k: tuple, data_dir: str | None) -> None:
    key, ref, pad, ly, carriers = k
    rows, far, err = [], ly, None
    try:
        info = market.display(key, data_dir)
        also = (info["name"].lower(),) if info.get("rare") and info["name"].lower() != key else ()
        rows, far = market._widen(market._sellers, ref, key, pad, ly, carriers=carriers, also=also)
    except Exception as e:  # noqa: BLE001
        err = str(e)[:120] or type(e).__name__
    with _lock:
        _found[k] = {"t": time.time(), "rows": rows, "ly": far, "error": err}
        _busy.discard(k)
        if len(_found) > 600:
            for old, _ in sorted(_found.items(), key=lambda x: x[1]["t"])[:200]:
                _found.pop(old, None)


def _ask(k: tuple, data_dir: str | None) -> dict | None:
    """The search's answer; None while it runs. An answer that ran out is searched again."""
    global _pool
    with _lock:
        hit = _found.get(k)
        if hit and time.time() - hit["t"] < (RETRY if hit["error"] else KEEP):
            return hit
        if k not in _busy:
            _busy.add(k)
            _pool = _pool or ThreadPoolExecutor(market.WORKERS, thread_name_prefix="shop")
            _pool.submit(_search, k, data_dir)
    return None


def _view(systems: list[str], data_dir: str | None) -> dict[str, dict]:
    now = time.time()
    new = [s for s in systems if now - _views.get(s, (0, {}))[0] > 120]
    if new:
        for s, v in act._alignment(new, data_dir).items():
            _views[s] = (now, v)
    return {s: _views.get(s, (0, {}))[1] for s in systems}


def cost(r: dict, need: int, cap: int) -> float:
    """How far a market is, in ly, with something added for what makes it a worse choice."""
    c = float(r.get("ly") or 0) + min(40.0, (r.get("ls") or 0) / 5000)
    if (r.get("stock") or 0) < min(need, cap or need):      # not even one full hold
        c += 40
    elif (r.get("stock") or 0) < need:
        c += 5
    age = r.get("age_days")
    if age is None or age > act.STALE_DAYS:
        c += 10 if age is not None and age <= 60 else 25
    return c + (1000 if r.get("enemy") else 0)


def group(goods: list[dict], cap: int = 0) -> list[dict]:
    """Which market each good is bought at. goods: needs() entries with "rows", their sellers. Starts with the market
    that covers most goods, so shared ones come together; a good never goes further than NEAR_LY / NEAR_PART allow."""
    left: dict[int, dict[Any, float]] = {}
    for i, g in enumerate(goods):
        by = {(r["market_id"], g["ref"].lower()): cost(r, g["need"], cap) for r in g["rows"]}
        if by:
            best = min(by.values())
            left[i] = {m: c for m, c in by.items() if c <= best + max(NEAR_LY, best * NEAR_PART) and (c < 1000 or best >= 1000)}
    out = []
    while left:
        count: dict[Any, list[float]] = {}
        for by in left.values():
            for m, c in by.items():
                count.setdefault(m, []).append(c)
        pick = min(count, key=lambda m: (-len(count[m]), sum(count[m]), str(m)))
        mine = [i for i, by in left.items() if pick in by]
        for i in mine:
            del left[i]
        row = next(r for r in goods[mine[0]]["rows"] if r["market_id"] == pick[0])
        out.append({"market": {k: v for k, v in row.items() if k not in ("price", "stock", "demand")}, "ref": goods[mine[0]]["ref"],
                    "goods": [goods[i] for i in mine]})
    out.sort(key=lambda g: (bool(g["market"].get("enemy")), g["market"].get("ly") or 0, g["market"].get("ls") or 0))
    return out


def board(what: str = "all", near: str = "me", data_dir: str | None = None, jdir: str | None = None,
          here: str | None = None) -> dict:
    what = what if what in ("all", "builds", "missions") else "all"
    near = near if near in ("me", "site") else "me"
    if here is None:
        import ed_territory_map as tmap
        here = (tmap.current_route(jdir).get("here") or {}).get("name")
    sh = act.ship(jdir)
    cap, pad, ly, carriers = sh.get("cargo") or 0, sh.get("pad") or 3, market.radius(data_dir), market.carriers(data_dir)
    goods, missing, pending = [], [], []
    for n in needs(what, near, here, jdir, data_dir):
        hit = _ask((n["key"], n["ref"], pad, ly, carriers), data_dir)
        if hit is None:
            pending.append(n["name"])
        elif hit["rows"]:
            goods.append({**n, "rows": [dict(r) for r in hit["rows"]]})
        else:
            missing.append({**n, "why": "The market search failed; it is tried again in a minute." if hit["error"]
                            else f"No market within {hit['ly']:,} ly sells it to a ship your size."})
    view = _view(sorted({r["system"] for g in goods for r in g["rows"]}), data_dir)
    for g in goods:
        for r in g["rows"]:
            r["enemy"] = "; ".join(dict.fromkeys((view.get(r["system"]) or {}).get("enemy") or [])) or None
    act.note_markets({r["system"] for g in goods for r in g["rows"]})
    groups = group(goods, cap)
    for gr in groups:
        mid = gr["market"]["market_id"]
        rows = []
        for g in gr["goods"]:
            at = next(r for r in g["rows"] if r["market_id"] == mid)
            rows.append({"key": g["key"], "name": g["name"], "need": g["need"], "for": g["for"], "stock": at["stock"], "price": at["price"],
                         "cost": min(g["need"], at["stock"]) * at["price"], "short": at["stock"] < g["need"],
                         "others": sorted((r for r in g["rows"] if r["market_id"] != mid), key=lambda r: (bool(r["enemy"]), r["ly"], r["ls"]))[:OTHERS]})
        rows.sort(key=lambda r: -r["need"])
        gr["goods"] = rows
        gr["tonnes"] = sum(r["need"] for r in rows)
        gr["cost"] = sum(r["cost"] for r in rows)
        gr["runs"] = math.ceil(gr["tonnes"] / cap) if cap else None
    return {"groups": groups, "missing": missing, "pending": sorted(pending), "here": here, "what": what, "near": near,
            "ship": sh, "tonnes": sum(g["tonnes"] for g in groups)}
