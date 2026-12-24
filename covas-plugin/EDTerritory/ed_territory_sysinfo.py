"""Everything known about one system, for the panel that opens when it is tapped on the Galaxy Map.

  Spansh        bodies, rings, stations and settlements (ed_territory_sysview)
  EDSM          security, permit, reserves, traffic, deaths, what its bodies are worth to scan
  your journals trips there, missions to it, building sites, trouble you had; EDMC and COVAS:NEXT read the same journals
  live feed     factions, influence, Powerplay (the panel shows those from /api/map/system)

Inara has no open data for systems, so the panel links to its page instead. Only the system's name is sent out."""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import ed_territory_core as core
import ed_territory_sysview as tsysview

EDSM = {"system": "https://www.edsm.net/api-v1/system?showInformation=1&showPermit=1&systemName={}",
        "traffic": "https://www.edsm.net/api-system-v1/traffic?systemName={}",
        "deaths": "https://www.edsm.net/api-system-v1/deaths?systemName={}",
        "value": "https://www.edsm.net/api-system-v1/estimated-value?systemName={}"}
TTL = 1800.0
KEEP = 200
_edsm: dict[str, tuple[float, dict]] = {}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": core.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read(400_000))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def edsm(name: str) -> dict:
    key = name.lower()
    got = _edsm.get(key)
    if got and time.time() - got[0] < TTL:
        return got[1]
    q = urllib.parse.quote(name)
    with ThreadPoolExecutor(4) as pool:
        r = dict(zip(EDSM, pool.map(lambda u: _get(u.format(q)), EDSM.values())))
    info, out = r["system"].get("information") or {}, {}
    if isinstance(info, dict):
        out = {k: info.get(v) for k, v in {"allegiance": "allegiance", "government": "government", "security": "security", "economy": "economy",
                                           "economy2": "secondEconomy", "reserve": "reserve", "population": "population",
                                           "state": "factionState"}.items()}
    if r["system"].get("requirePermit"):
        out["permit"] = r["system"].get("permitName") or "needed"
    for k in ("traffic", "deaths"):
        n = r[k].get(k)
        if isinstance(n, dict):
            out[k] = {x: int(n.get(x) or 0) for x in ("total", "week", "day")}
    first = r["traffic"].get("discovery")
    if isinstance(first, dict) and first.get("commander"):
        out["discovered"] = {"by": str(first["commander"])[:60], "on": str(first.get("date") or "")[:10]}
    if r["value"].get("estimatedValueMapped"):
        out["scan_value"], out["map_value"] = r["value"].get("estimatedValue"), r["value"]["estimatedValueMapped"]
        out["valuable"] = [{"name": str(b.get("bodyName") or "")[:80], "value": b.get("valueMax")} for b in r["value"].get("valuableBodies") or []
                           if isinstance(b, dict)][:12]
    page = str(r["traffic"].get("url") or "")
    if page.startswith("https://www.edsm.net/"):
        out["page"] = page
    out = {k: v for k, v in out.items() if v not in (None, "", "None")}
    if any(r.values()):                             # an answer, even an empty one; a failed call is asked again next time
        _edsm[key] = (time.time(), out)
        for old in sorted(_edsm, key=lambda k: _edsm[k][0])[:-KEEP]:
            del _edsm[old]
    return out


def yours(name: str, routes: Any, data_dir: str) -> dict:
    """What the player's own journals say about it."""
    lc, out = name.lower(), {"trips": 0, "last": None, "missions": [], "sites": [], "trouble": []}
    with routes.lock:
        for c in routes.cmdrs.values():
            for r in c["routes"]:
                if r["status"] == "arrived" and "trip" not in r and r["to"].lower() == lc:
                    out["trips"] += 1
                    out["last"] = max(out["last"] or 0, r["end"] or 0)
            out["missions"] += [m["title"] for m in c["missions"].values() if m["dest"].lower() == lc]
            out["sites"] += [s for k, s in c["sites"].items() if k.lower() == lc and s not in out["sites"]]
    path = os.path.join(data_dir, "state.db")
    if os.path.exists(path):
        import sqlite3
        conn = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=5)
        try:
            out["trouble"] = [{"t": t, "what": str(e or "")[:40], "n": n} for t, e, n in conn.execute(
                "SELECT substr(t, 1, 10) d, event, count(*) FROM danger WHERE lower(system) = ? GROUP BY d, event ORDER BY d DESC LIMIT 8", (lc,))]
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    out["missions"] = out["missions"][:12]
    return out


def info(name: Any, data_dir: str, routes: Any) -> dict:
    with ThreadPoolExecutor(1) as pool:
        ed = pool.submit(edsm, " ".join(str(name or "").split())) if tsysview.NAME.match(" ".join(str(name or "").split())) else None
        sv = tsysview.view(name, data_dir)
        e = ed.result() if ed else {}
    if sv.get("error") and not e:
        return sv
    sv.pop("error", None)
    name = sv.get("name") or str(name)
    out = {"name": name, "bodies": sv.get("bodies") or [], "stations": sv.get("stations") or [], "body_count": sv.get("body_count"),
           "note": sv.get("note") or "", "yours": yours(name, routes, data_dir)}
    # Bodies change rarely, governments do not: EDSM's word first here, Spansh's where EDSM has none.
    for k in ("allegiance", "government", "security", "economy", "economy2", "reserve", "population", "state"):
        out[k] = e.get(k) if e.get(k) is not None else sv.get(k)
    out.update({k: e[k] for k in ("permit", "traffic", "deaths", "discovered", "scan_value", "map_value", "valuable") if k in e})
    q, a = urllib.parse.quote_plus(name), sv.get("address")
    out["links"] = [["Inara", f"https://inara.cz/elite/starsystem/?search={q}"], ["EDSM", e.get("page") or f"https://www.edsm.net/en/search/systems/index/name/{q}"]] \
        + ([["Spansh", f"https://spansh.co.uk/system/{a}"]] if a else [])
    out["sources"] = [x for x in (f"Spansh, {sv['updated']}" if sv.get("updated") else "", "EDSM" if e else "", "your journals") if x]
    return {k: v for k, v in out.items() if v is not None}
