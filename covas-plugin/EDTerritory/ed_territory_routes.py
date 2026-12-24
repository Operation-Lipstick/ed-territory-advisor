"""Trip history: every route the player plotted, what it was for, and favourites to plot again.

Where a route comes from
  The journal writes NavRoute when a route is plotted, by hand in the galaxy map or by this app. Live, the sensor
  merges NavRoute.json into that line, so the destination is known at once. In older journals the line is empty: the
  destination is then the FSDTarget whose RemainingJumpsInRoute is 1.
  Planned trips (Spansh and safe routes, ed_territory_trip) are kept as one entry each, with their stops.

What it was for, strongest first ("src" on each route)
  you     the player picked the purpose in the Trips page
  plot    the button that plotted it said so (a mission's Plot, a build's market, a planned trip)
  did     what was done on arrival: a mission handed in, goods given to a construction site, a sale, a scan
  guess   the destination of a mission carried, or of a construction site docked at before; else travel

Kept in route_log.json in the data folder, per commander. At start the journals written since the last save are read,
so routes flown while the app was closed are there too; the first start reads them all.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import threading
import time
from typing import Any, Callable

import ed_territory_core as core

FILE = "route_log.json"
KEEP = 500                 # routes kept for each commander
KEEP_STOPS = 20            # planned trips that keep their stops, newest first
MAX_FAVS = 100
MAX_LINE = 400_000
MERGE_S = 2 * 3600         # a route plotted again to the same place within this time goes on as one route
REPLACED_S = 300           # an unflown route replaced this soon was a change of mind, not a trip
INTENT_S = 180             # how long a Plot button's purpose waits for the game's NavRoute
NAME = re.compile(r"^[A-Za-z0-9 '\-.+()/]{1,64}$")

PURPOSES = {"mission": "Mission", "colonisation": "Colonisation", "trade": "Trade", "exploration": "Exploration",
            "combat": "Combat", "campaign": "Campaign", "carrier": "Fleet carrier", "travel": "Travel"}
TRIP_PURPOSE = {"riches": "exploration", "exobiology": "exploration", "trade": "trade", "carrier": "carrier",
                "neutron": "travel", "safe": "travel"}
RANK = {"guess": 0, "did": 1, "plot": 2, "you": 3}

EXPLORE = ("SellExplorationData", "MultiSellExplorationData", "SellOrganicData", "ScanOrganic", "SAAScanComplete")
EVENTS = ("Commander", "LoadGame", "Location", "CarrierJump", "NavRoute", "NavRouteClear", "FSDTarget", "FSDJump", "Docked",
          "MissionAccepted", "MissionRedirected", "MissionCompleted", "MissionFailed", "MissionAbandoned", "CargoDepot",
          "ColonisationConstructionDepot", "ColonisationContribution", "MarketBuy", "MarketSell", "RedeemVoucher",
          "Bounty") + EXPLORE
_WANT = re.compile(r'"event"\s*:\s*"(?:' + "|".join(EVENTS) + r')"')


def _ts(s: Any) -> float:
    try:
        import calendar
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return 0.0


def _pos(p: Any) -> list | None:
    try:
        out = [round(float(v), 3) for v in p][:3]
        return out if len(out) == 3 and all(math.isfinite(v) for v in out) else None
    except (TypeError, ValueError):
        return None


def _dist(a: Any, b: Any) -> float | None:
    return round(math.dist(a, b), 1) if a and b else None


def _text(v: Any, n: int = 80) -> str:
    return " ".join(str(v or "").split())[:n]


def _site(name: Any) -> str:
    """A construction site's name without the game's own label codes."""
    s = str(name or "")
    if s.startswith("$EXT_PANEL_ColonisationShip"):
        s = "Colonisation ship: " + s.split(";", 1)[-1].strip()
    return _text(s)


def _blank() -> dict:
    return {"routes": [], "favs": [], "seen": 0.0, "seen_keys": [], "here": None, "pos": None, "open": None, "last": None,
            "target": None, "missions": {}, "sites": {}, "station": None, "bought": None, "n": 0}


class RouteLog:
    def __init__(self, data_dir: str, journal_dir: str | None = None, clock: Callable[[], float] = time.time):
        self.data_dir = data_dir
        self.jdir = journal_dir
        self.clock = clock
        self.lock = threading.RLock()
        self.ready = False
        self.queue: list[tuple[str, dict]] = []     # live lines that arrive while the old journals are read
        self.intents: dict[str, dict] = {}
        self.cmdrs: dict[str, dict] = self._load()

    # ---------------------------------------------------------------- storage ---
    def _path(self) -> str:
        return os.path.join(self.data_dir, FILE)

    def _load(self) -> dict:
        try:
            with open(self._path(), encoding="utf-8") as fh:
                d = json.load(fh)
            return {str(k): {**_blank(), **v} for k, v in d.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self) -> None:
        with self.lock:
            text = json.dumps(self.cmdrs)
            tmp = self._path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, self._path())

    def start(self) -> None:
        threading.Thread(target=self.catch_up, daemon=True, name="ed-territory-routes").start()

    def catch_up(self) -> None:
        """Read what the journals hold past the last save, then the live lines that came in meanwhile."""
        try:
            jdir = self.jdir or core.journal_dir()
            since = min((c["seen"] for c in self.cmdrs.values()), default=0.0)
            files = [f for f in glob.glob(os.path.join(jdir, "Journal.*.log")) if os.path.getmtime(f) >= since - 60]
            for path in sorted(files, key=os.path.basename):
                self._read(path)
        except OSError:
            pass
        with self.lock:
            for cmdr, e in self.queue:
                self._feed(cmdr, e)
            self.queue = []
            self.ready = True
            self._save()

    def _read(self, path: str) -> None:
        cmdr = None
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if len(line) > MAX_LINE or not _WANT.search(line):
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(e, dict):
                        continue
                    if e.get("event") in ("Commander", "LoadGame"):
                        cmdr = _text(e.get("Name") or e.get("Commander"), 40) or cmdr
                    if cmdr:
                        with self.lock:
                            self._feed(cmdr, e)
        except OSError:
            pass

    # ------------------------------------------------------------------- events ---
    def on_journal(self, cmdr: str, e: dict) -> None:
        if e.get("event") not in EVENTS:
            return
        with self.lock:
            if not self.ready:
                self.queue.append((cmdr, e))
                return
            if self._feed(cmdr, e):
                self._save()

    def expect(self, cmdr: str | None, system: str, purpose: Any, what: Any) -> None:
        """A Plot button is about to plot `system`: the route that follows gets this purpose."""
        if purpose in PURPOSES:
            with self.lock:
                self.intents[cmdr or ""] = {"to": system.lower(), "purpose": purpose, "what": _text(what), "t": self.clock()}

    def _feed(self, cmdr: str, e: dict) -> bool:
        """One journal line, in order. True when something worth saving changed."""
        c = self.cmdrs.setdefault(cmdr, _blank())
        t = _ts(e.get("timestamp"))
        key = f"{e.get('event')}|{e.get('MissionID') or e.get('Name') or e.get('StarSystem') or e.get('MarketID') or ''}"
        if t < c["seen"] or (t == c["seen"] and key in c["seen_keys"]):
            return False                       # read before (the live reader and the catch-up overlap)
        if t > c["seen"]:
            c["seen"], c["seen_keys"] = t, []
        c["seen_keys"].append(key)
        fn = getattr(self, "_on_" + str(e.get("event")), None)
        if fn:
            return bool(fn(cmdr, c, e, t))
        if e.get("event") in EXPLORE:
            return self._did(c, "exploration", "")
        return False

    def _on_Location(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        c["here"], c["pos"] = _text(e.get("StarSystem"), 64) or c["here"], _pos(e.get("StarPos")) or c["pos"]
        c["station"] = _site(e.get("StationName")) or None
        r = c["open"]
        if r and r["done"] and r["to"] and r["to"] == c["here"]:
            self._arrive(c, t)
        return True

    def _on_CarrierJump(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        return self._on_Location(cmdr, c, e, t)

    def _on_FSDTarget(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        left = e.get("RemainingJumpsInRoute")
        if not isinstance(left, int):
            return False
        c["target"] = [_text(e.get("Name"), 64), left, t]
        return self._apply_target(cmdr, c)

    def _apply_target(self, cmdr: str, c: dict) -> bool:
        r, tg = c["open"], c["target"]
        if not r or not tg or tg[2] < r["t"] - 2:
            return False
        changed = False
        if r["jumps"] is None:
            r["jumps"], changed = r["done"] + tg[1], True
        if not r["to"] and tg[1] == 1:
            self._resolve(cmdr, c, tg[0], None)
            changed = True
        return changed

    def _on_NavRoute(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        hops = [h for h in e.get("Route") or [] if isinstance(h, dict) and h.get("StarSystem")]
        self._close(c, t)
        c["n"] += 1
        c["open"] = {"id": f"{int(t)}-{c['n']}", "t": t, "from": c["here"], "to": None, "pos": None, "jumps": None, "ly": None,
                     "done": 0, "flown": 0.0, "status": "plotted", "end": None, "station": None, "purpose": "travel",
                     "what": "", "src": "guess", "active": t}
        if len(hops) > 1:
            pts = [_pos(h.get("StarPos")) for h in hops]
            r = c["open"]
            r["jumps"] = len(hops) - 1
            if all(pts):
                r["ly"] = round(sum(math.dist(a, b) for a, b in zip(pts, pts[1:])), 1)
            self._resolve(cmdr, c, _text(hops[-1]["StarSystem"], 64), pts[-1])
        else:
            self._apply_target(cmdr, c)
        return True

    def _on_NavRouteClear(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        # The game also clears the route while charging the last jump, so the next jump decides what this was.
        if c["open"]:
            c["open"]["cleared"] = t
        return False

    def _on_FSDJump(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        c["here"], c["pos"], c["station"] = _text(e.get("StarSystem"), 64), _pos(e.get("StarPos")), None
        r = c["open"]
        if not r:
            return True
        r["done"] += 1
        r["flown"] = round(r["flown"] + float(e.get("JumpDist") or 0), 1)
        r["status"], r["active"] = "flying", t
        if r["to"] == c["here"]:
            self._arrive(c, t)
        elif r.get("cleared"):
            if not r["to"]:
                self._resolve(cmdr, c, c["here"], c["pos"])
                self._arrive(c, t)
            else:
                self._close(c, t)
        return True

    def _on_Docked(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        c["here"] = _text(e.get("StarSystem"), 64) or c["here"]
        c["station"] = _site(e.get("StationName"))
        r = self._last(c)
        if r and not r["station"]:
            r["station"] = c["station"]
            return True
        return False

    # ---------------------------------------------------------- what it was for ---
    def _on_MissionAccepted(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        c["missions"][str(e.get("MissionID"))] = {"dest": _text(e.get("DestinationSystem"), 64),
                                                  "title": _text(e.get("LocalisedName") or e.get("Name"))}
        c["missions"] = dict(list(c["missions"].items())[-200:])
        return True

    def _on_MissionRedirected(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        m = c["missions"].get(str(e.get("MissionID")))
        if m and e.get("NewDestinationSystem"):
            m["dest"] = _text(e["NewDestinationSystem"], 64)
        return bool(m)

    def _on_MissionCompleted(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        m = c["missions"].pop(str(e.get("MissionID")), None) or {}
        title = m.get("title") or _text(e.get("LocalisedName"))
        self._did(c, "mission", title)
        self._fetched(c, "mission", f"Goods for {title}" if title else "")
        return True

    def _on_MissionFailed(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        return c["missions"].pop(str(e.get("MissionID")), None) is not None

    _on_MissionAbandoned = _on_MissionFailed

    def _on_CargoDepot(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        if e.get("UpdateType") not in ("Collect", "Deliver"):
            return False
        title = (c["missions"].get(str(e.get("MissionID"))) or {}).get("title", "")
        got = self._did(c, "mission", title)
        return (e["UpdateType"] == "Deliver" and self._fetched(c, "mission", f"Goods for {title}" if title else "")) or got

    def _on_ColonisationConstructionDepot(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        if not c["here"] or not c["station"]:
            return False
        if e.get("ConstructionComplete") or e.get("ConstructionFailed"):
            return c["sites"].pop(c["here"], None) is not None
        if c["sites"].get(c["here"]) == c["station"]:
            return False                       # written every few seconds while docked
        c["sites"][c["here"]] = c["station"]
        return True

    def _on_ColonisationContribution(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        site = c["station"] or ""
        got = self._did(c, "colonisation", site)
        return self._fetched(c, "colonisation", f"Goods for {site}" if site else "") or got

    def _on_MarketBuy(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        r = self._last(c)
        if r:
            c["bought"] = r["id"]
        return False

    def _on_MarketSell(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        good = _text(e.get("Type_Localised") or e.get("Type"), 40)
        got = self._did(c, "trade", f"Sold {good}")
        return self._fetched(c, "trade", f"Bought {good}") or got

    def _on_RedeemVoucher(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        return e.get("Type") in ("bounty", "CombatBond") and self._did(c, "combat", "")

    def _on_Bounty(self, cmdr: str, c: dict, e: dict, t: float) -> bool:
        return self._did(c, "combat", "")

    @staticmethod
    def _tag(r: dict, purpose: str, what: str, src: str) -> bool:
        # The first thing done on arrival names the trip; later work there does not rename it.
        if RANK[src] < RANK[r["src"]] or (src == "did" and r["src"] == "did"):
            return False
        r.update(purpose=purpose, what=what or (r["what"] if r["purpose"] == purpose else ""), src=src)
        return True

    def _did(self, c: dict, purpose: str, what: str) -> bool:
        r = self._last(c)
        return bool(r and self._tag(r, purpose, what, "did"))

    def _fetched(self, c: dict, purpose: str, what: str) -> bool:
        """The trip that ended with buying goods was for whatever those goods then went to."""
        b = self._by_id(c, c["bought"])
        c["bought"] = None
        return bool(b and self._tag(b, purpose, what, "did"))

    # ------------------------------------------------------------ route upkeep ---
    @staticmethod
    def _by_id(c: dict, rid: Any) -> dict | None:
        return next((r for r in reversed(c["routes"]) if r["id"] == rid), None) if rid else None

    def _last(self, c: dict) -> dict | None:
        """The route that brought the ship here, while it is still in that system."""
        r = self._by_id(c, c["last"])
        return r if r and r["to"] == c["here"] else None

    def _resolve(self, cmdr: str, c: dict, to: str, pos: list | None) -> None:
        """The open route's destination is known: join it to the last route when that went to the same place, and
        say what it is for."""
        r = c["open"]
        r["to"], r["pos"] = to, pos
        prev = next((x for x in reversed(c["routes"]) if "trip" not in x), None)
        if prev and prev["to"] == to and prev["status"] in ("stopped", "unflown") and r["t"] - prev["active"] < MERGE_S:
            c["routes"].remove(prev)
            total = r["jumps"] + prev["done"] if r["jumps"] is not None else None
            r.update(id=prev["id"], t=prev["t"], **{"from": prev["from"]}, done=r["done"] + prev["done"],
                     flown=round(r["flown"] + prev["flown"], 1), jumps=total,
                     ly=round(r["ly"] + prev["flown"], 1) if r["ly"] is not None else None,
                     purpose=prev["purpose"], what=prev["what"], src=prev["src"])
        want = self.intents.get(cmdr) or self.intents.get("")
        if want and want["to"] == to.lower() and self.clock() - want["t"] < INTENT_S:
            self.intents.pop(cmdr, None)
            self.intents.pop("", None)
            self._tag(r, want["purpose"], want["what"], "plot")
        if r["src"] != "guess":
            return
        titles = [m["title"] for m in c["missions"].values() if m["dest"] == to]
        if titles:
            self._tag(r, "mission", titles[0] + (f" and {len(titles) - 1} more" if len(titles) > 1 else ""), "guess")
        elif to in c["sites"]:
            self._tag(r, "colonisation", c["sites"][to], "guess")

    def _keep(self, c: dict, r: dict) -> None:
        r.pop("cleared", None)
        c["routes"].append(r)
        del c["routes"][:-KEEP]

    def _arrive(self, c: dict, t: float) -> None:
        r = c["open"]
        r.update(status="arrived", end=t, active=t, pos=r["pos"] or c["pos"])
        c["open"], c["last"] = None, r["id"]
        self._keep(c, r)

    def _close(self, c: dict, t: float) -> None:
        """The open route ended without arriving: another was plotted, or it was cleared."""
        r = c["open"]
        c["open"] = None
        if not r:
            return
        if r["done"]:
            if not r["to"]:                    # flown some way, destination never written: it ended where the ship is
                r["to"], r["pos"] = c["here"], c["pos"]
            r["status"] = "stopped"
        elif not r["to"] or r["to"] == c["here"] or t - r["t"] < REPLACED_S:
            return
        else:
            r["status"] = "unflown"
        r["end"] = t
        self._keep(c, r)

    # ------------------------------------------------------------- planned trips ---
    def trip_changed(self, cmdr: str, trip: dict) -> None:
        """A planned trip was made or moved on (ed_territory_trip): one entry for the whole trip."""
        stops = trip.get("stops") or []
        if not stops:
            return
        with self.lock:
            c = self.cmdrs.setdefault(cmdr, _blank())
            r = next((x for x in reversed(c["routes"]) if x.get("trip") == trip["created"]), None)
            if not r:
                t = _ts(trip["created"]) or self.clock()
                c["n"] += 1
                end = stops[-1]
                r = {"id": f"{int(t)}-{c['n']}", "t": t, "trip": trip["created"], "kind": trip["kind"], "label": trip["label"],
                     "from": c["here"], "to": end["name"], "pos": _pos([end.get("x"), end.get("y"), end.get("z")]),
                     "jumps": sum(s["jumps"] for s in stops if isinstance(s.get("jumps"), int)) or None, "ly": None,
                     "flown": 0.0, "station": end.get("station"), "purpose": TRIP_PURPOSE.get(trip["kind"], "travel"),
                     "what": trip["label"], "src": "plot", "form": trip.get("form") or {}, "stops": stops}
                c["routes"].append(r)
                del c["routes"][:-KEEP]
                for old in [x for x in c["routes"] if x.get("stops")][:-KEEP_STOPS]:
                    old.pop("stops")
            n = trip.get("next") or 0
            over = n >= len(stops)
            r.update(done=n, active=self.clock(), status="arrived" if over else "flying" if n else "plotted",
                     end=self.clock() if over else None)
            self._save()

    # ------------------------------------------------------------------- the page ---
    def status(self, cmdr: str | None) -> dict:
        with self.lock:
            name = cmdr if cmdr in self.cmdrs else max(self.cmdrs, key=lambda k: self.cmdrs[k]["seen"], default="")
            c = self.cmdrs.get(name) or _blank()
            rows = c["routes"] + ([c["open"]] if c["open"] and c["open"]["to"] else [])
            rows = sorted(rows, key=lambda r: -r["t"])
            starred = {f["system"].lower() for f in c["favs"] if not f.get("stops")}
            trips = {f.get("trip") for f in c["favs"] if f.get("stops")}
            out = [{**{k: v for k, v in r.items() if k not in ("stops", "form", "active", "cleared")},
                    "dist": _dist(c["pos"], r.get("pos")), "n_stops": len(r.get("stops") or []),
                    "fav": r["trip"] in trips if "trip" in r else r["to"].lower() in starred} for r in rows]
            favs = [{**{k: v for k, v in f.items() if k not in ("stops", "form")}, "dist": _dist(c["pos"], f.get("pos")),
                     "n_stops": len(f.get("stops") or [])} for f in c["favs"]]
            return {"commander": name, "commanders": sorted(self.cmdrs), "here": c["here"], "ready": self.ready,
                    "purposes": PURPOSES, "routes": out, "favs": favs}

    def _find(self, c: dict, rid: Any) -> dict | None:
        if c["open"] and c["open"]["id"] == rid:
            return c["open"]
        return self._by_id(c, rid)

    def get(self, cmdr: str, rid: Any) -> dict | None:
        """A route or a favourite by its id, with a planned trip's stops."""
        with self.lock:
            c = self.cmdrs.get(cmdr) or _blank()
            r = self._find(c, rid) or next((f for f in c["favs"] if f["id"] == rid), None)
            return dict(r, system=r.get("system") or r.get("to")) if r else None

    def action(self, cmdr: str | None, a: str, body: dict) -> dict:
        with self.lock:
            name = self.status(cmdr)["commander"]
            c = self.cmdrs.setdefault(name, _blank())
            rid = body.get("id")
            r = self._find(c, rid)
            if a == "purpose":
                if not r or body.get("purpose") not in PURPOSES:
                    return {"error": "No such route or purpose."}
                self._tag(r, body["purpose"], r["what"] if r["purpose"] == body["purpose"] else "", "you")
                text = f"Marked as {PURPOSES[r['purpose']].lower()}."
            elif a == "forget":
                if r and r is not c["open"]:
                    c["routes"].remove(r)
                text = "Taken off the history."
            elif a == "fav":
                if len(c["favs"]) >= MAX_FAVS:
                    return {"error": f"{MAX_FAVS} favourites is the most: remove one first."}
                if r and "trip" in r:
                    if not r.get("stops"):
                        return {"error": "That trip is too old to keep its stops. Plan it again, then star it."}
                    f = {k: r[k] for k in ("trip", "kind", "label", "form", "stops")}
                    f.update(system=r["to"], name=f"{r['label']} to {r['to']}")
                else:
                    system = r["to"] if r else _text(body.get("system"), 64)
                    if not NAME.match(system):
                        return {"error": "Type a system name."}
                    f = {"system": system, "name": _text(body.get("name")) or (r or {}).get("station") or system}
                have = any((x.get("trip") == f["trip"]) if "trip" in f else
                           (not x.get("stops") and x["system"].lower() == f["system"].lower()) for x in c["favs"])
                if have:
                    return {"ok": True, "text": "Already a favourite."}
                c["n"] += 1
                f.update(id=f"f{int(self.clock())}-{c['n']}", pos=(r or {}).get("pos") or _pos(body.get("pos")),
                         station=(r or {}).get("station"),
                         purpose=(r or {}).get("purpose") or (body.get("purpose") if body.get("purpose") in PURPOSES else "travel"))
                c["favs"].append(f)
                text = f"{f['name']} is a favourite."
            elif a == "unfav":
                if r:                          # the star on a history row
                    drop = [f for f in c["favs"] if (f.get("trip") == r["trip"] if "trip" in r else
                                                    not f.get("stops") and f["system"].lower() == r["to"].lower())]
                else:
                    drop = [f for f in c["favs"] if f["id"] == rid]
                c["favs"] = [f for f in c["favs"] if f not in drop]
                text = "Taken off the favourites."
            elif a == "rename":
                f = next((x for x in c["favs"] if x["id"] == rid), None)
                if not f or not _text(body.get("name")):
                    return {"error": "Type a name."}
                f["name"] = _text(body.get("name"))
                text = "Renamed."
            else:
                return {"error": "Unknown action."}
            self._save()
            return {"ok": True, "text": text}
