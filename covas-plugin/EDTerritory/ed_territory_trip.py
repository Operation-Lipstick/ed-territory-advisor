"""Trips: multi-stop routes from Spansh or the safe route planner, followed leg by leg. Step 3 of the stand-alone
plan (docs/STANDALONE-PLAN.md), 2026-12-14.

A trip is a list of stops for one commander. It comes from
  Spansh       neutron highway, Road to Riches, exobiology, fleet carrier or trade (spansh.co.uk/api, a job that
               is polled until its result is ready; only the route's own parameters are sent), or
  safe         ed_territory_route's least-threatening route, whose legs are the stops.

The journal marks progress: arriving in a stop's system (FSDJump, CarrierJump, Location) moves the trip on to the
next stop. With Follow on, the next stop is plotted in the game a few seconds after arriving, through the same
key plotter as every other plot (ed_territory_plot), so it is the commander's own plot, started by switching
Follow on. Stops where there is work to do (Road to Riches and exobiology bodies, trade stations) wait for Plot
next; a fleet carrier's stops are only shown (carrier jumps are set in the carrier's own menu).

Behind the star: on every arrival with a plotted route (trip or not), the angle between the jump just made and the
next hop is checked. The game drops a ship on the near side of the arrival star, facing it, so a next system nearly
straight on is behind the star and the drive will not charge. Measured on the player's journals 2026-12-14
(tools/obscured_experiment.py, 375 jumps): under 15 degrees 80% of jumps were held up over a minute, 15 to 25
degrees about a third, past 45 degrees 6%; the four obscured refusals logged straight after arrival were at 20 to
23 degrees. Under OBSCURED_DEG the comms say so before the player charges.

Safety: every stop gets the safe planner's threat score, and after each plot the game's own jumps to the stop
are scored too. A dangerous stop or jump is said in the comms, with its reasons. A plot never starts while the
ship is interdicted or was attacked in the last moments.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

import ed_territory_core as core
from ed_territory_routes import TRIP_PURPOSE

SPANSH = "https://spansh.co.uk/api"
NAME = re.compile(r"^[A-Za-z0-9 '\-.+()/]{1,64}$")
POLL_S = 2.0
POLL_MAX_S = 180.0
SETTLE_S = 6.0          # after arriving, before the next plot: the game settles out of the jump
FILE = "trips.json"
OBSCURED_DEG = 25.0     # the next hop within this many degrees of straight on: likely behind the arrival star
LIKELY_DEG = 15.0

KINDS: dict[str, dict] = {
    "neutron": {"label": "Neutron highway", "path": "route", "auto": True, "plot": True},
    "riches": {"label": "Road to Riches", "path": "riches/route", "auto": False, "plot": True},
    "exobiology": {"label": "Exobiology", "path": "exobiology/route", "auto": False, "plot": True},
    "carrier": {"label": "Fleet carrier", "path": "fleetcarrier/route", "auto": False, "plot": False},
    "trade": {"label": "Trade", "path": "trade/route", "auto": False, "plot": True},
    "safe": {"label": "Safe route", "auto": True, "plot": True},
}


class TripError(ValueError):
    pass


def straight_on(prev: Any, here: Any, nxt: Any) -> float | None:
    """Degrees between the jump just made (prev to here) and the next one (here to nxt); None without positions."""
    try:
        a, b, c = ([float(v) for v in p][:3] for p in (prev, here, nxt))
    except (TypeError, ValueError):
        return None
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - b[i] for i in range(3)]
    nu, nv = math.hypot(*u), math.hypot(*v)
    if nu < 1e-6 or nv < 1e-6:
        return None
    cos = sum(u[i] * v[i] for i in range(3)) / (nu * nv)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


# ------------------------------------------------------------------ parameters ---

def _name(v: Any, what: str, need: bool = True) -> str | None:
    s = " ".join(str(v or "").split())
    if not s:
        if need:
            raise TripError(f"{what} is needed.")
        return None
    if not NAME.match(s):
        raise TripError(f"{what} has characters a system name does not have.")
    return s


def _num(v: Any, lo: float, hi: float, default: float, what: str) -> float:
    if v in (None, ""):
        return default
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise TripError(f"{what} must be a number.") from None
    if not lo <= n <= hi:
        raise TripError(f"{what} must be from {lo:g} to {hi:g}.")
    return n


def params(kind: str, p: dict) -> dict:
    """The form Spansh gets for one kind, from the dashboard's fields. Every value is checked; nothing else is sent."""
    p = p if isinstance(p, dict) else {}
    rng = lambda: _num(p.get("range"), 1, 150, 30, "Jump range")  # noqa: E731
    if kind == "neutron":
        return {"from": _name(p.get("from"), "From"), "to": _name(p.get("to"), "To"), "range": rng(),
                "efficiency": int(_num(p.get("efficiency"), 1, 100, 60, "Efficiency")),
                "supercharge_multiplier": 6 if str(p.get("supercharge")) == "6" else 4}
    if kind in ("riches", "exobiology"):
        out = {"from": _name(p.get("from"), "From"), "range": rng(),
               "radius": int(_num(p.get("radius"), 1, 1000, 25, "Search radius")),
               "max_results": int(_num(p.get("max_results"), 1, 1000, 30, "Systems")),
               "max_distance": int(_num(p.get("max_distance"), 1, 10_000_000, 1_000_000, "Distance from the star")),
               "min_value": int(_num(p.get("min_value"), 0, 100_000_000_000,
                                     1_000_000 if kind == "exobiology" else 300_000, "Minimum value")),
               "loop": 1 if p.get("loop") else 0, "avoid_thargoids": 1}
        to = _name(p.get("to"), "To", need=False)
        if to:
            out["to"] = to
        if kind == "riches":
            out["use_mapping_value"] = 1
        return out
    if kind == "carrier":
        dests = [d for d in (_name(x, "Destination", need=False) for x in (p.get("destinations") or [])) if d]
        if not dests:
            raise TripError("At least one destination is needed.")
        return {"source": _name(p.get("from"), "From"), "destinations": dests[:20],
                "capacity_used": int(_num(p.get("capacity_used"), 0, 25000, 0, "Cargo on the carrier")),
                "calculate_starting_fuel": 1}
    if kind == "trade":
        station = " ".join(str(p.get("station") or "").split())
        if not station or not NAME.match(station):
            raise TripError("Station is needed.")
        return {"system": _name(p.get("from"), "From"), "station": station,
                "starting_capital": int(_num(p.get("capital"), 0, 100_000_000_000, 1_000_000, "Credits")),
                "max_cargo": int(_num(p.get("cargo"), 1, 2000, 100, "Cargo space")),
                "max_hops": int(_num(p.get("hops"), 1, 10, 4, "Trades")),
                "max_hop_distance": _num(p.get("hop_ly"), 1, 500, 30, "Light years per trade"),
                "requires_large_pad": 1 if p.get("large_pad") else 0, "unique": 0, "permit": 0,
                "allow_prohibited": 0, "allow_planetary": 1 if p.get("planetary", True) else 0,
                "allow_player_owned": 0, "max_price_age": 2 * 86400}
    raise TripError("Unknown route kind.")


# -------------------------------------------------------------------- spansh ---

def _http(url: str, data: bytes | None = None) -> dict:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": core.USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read(20_000_000))


def spansh(kind: str, form: dict, http: Callable = _http, sleep: Callable = time.sleep) -> Any:
    """Ask Spansh for a route and wait for its result."""
    data = urllib.parse.urlencode(form, doseq=True).encode()
    try:
        j = http(f"{SPANSH}/{KINDS[kind]['path']}", data)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4000)).get("error")
        except Exception:  # noqa: BLE001
            msg = None
        raise TripError(f"Spansh refused the route: {msg or e.code}") from None
    if j.get("error"):
        raise TripError(f"Spansh refused the route: {j['error']}")
    job = str(j.get("job") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", job):
        raise TripError("Spansh gave no job.")
    t0 = time.time()
    while True:
        r = http(f"{SPANSH}/results/{job}")
        if r.get("status") == "ok":
            return r.get("result")
        if r.get("status") not in ("queued", None) or r.get("error"):
            raise TripError(f"Spansh could not make the route: {r.get('error') or r.get('status')}")
        if time.time() - t0 > POLL_MAX_S:
            raise TripError("Spansh took too long; try again later.")
        sleep(POLL_S)


def _xyz(d: dict) -> dict:
    out = {}
    for k in ("x", "y", "z"):
        try:
            out[k] = round(float(d.get(k)), 3)
        except (TypeError, ValueError):
            return {}
    return out


def _cr(n: Any) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    return f"{n / 1e6:,.1f} M cr" if n >= 1e6 else f"{n:,.0f} cr"


def stops(kind: str, result: Any) -> list[dict]:
    """Spansh's answer as stops: name, position, jumps to it, a note and, where there is work, its details."""
    out: list[dict] = []
    plot = KINDS[kind]["plot"]
    if kind == "neutron":
        for s in (result or {}).get("system_jumps") or []:
            out.append({"name": s.get("system"), **_xyz(s), "jumps": s.get("jumps"), "plot": plot,
                        "note": "neutron star: supercharge here" if s.get("neutron_star") else ""})
    elif kind in ("riches", "exobiology"):
        for s in result or []:
            bodies = []
            for b in s.get("bodies") or []:
                if kind == "exobiology":
                    v = sum(float(x.get("value") or 0) for x in b.get("landmarks") or [])
                    what = ", ".join(sorted({str(x.get("subtype") or x.get("type")) for x in b.get("landmarks") or []}))
                else:
                    v = float(b.get("estimated_mapping_value") or b.get("estimated_scan_value") or 0)
                    what = b.get("subtype") or b.get("type") or ""
                bodies.append({"name": b.get("name"), "what": what, "value": v,
                               "ls": round(float(b.get("distance_to_arrival") or 0))})
            total = sum(b["value"] for b in bodies)
            note = (f"{len(bodies)} bodies, about {_cr(total)}" if bodies else "")
            out.append({"name": s.get("name"), **_xyz(s), "jumps": s.get("jumps"), "plot": plot, "note": note,
                        "bodies": bodies[:30], "work": bool(bodies)})
    elif kind == "carrier":
        for s in (result or {}).get("jumps") or []:
            bits = [f"{float(s.get('distance') or 0):,.1f} ly", f"{s.get('fuel_used') or 0} t tritium"]
            if s.get("must_restock"):
                bits.append(f"restock {s.get('restock_amount') or '?'} t")
            out.append({"name": s.get("name"), **_xyz(s), "jumps": 1 if out else 0, "plot": False, "note": ", ".join(bits)})
    elif kind == "trade":
        for k, h in enumerate(result or []):
            src, dst = h.get("source") or {}, h.get("destination") or {}
            goods = "; ".join(f"{c.get('amount')} {c.get('name')}" for c in h.get("commodities") or [])
            if k == 0:
                out.append({"name": src.get("system"), **_xyz(src), "jumps": 0, "plot": plot, "station": src.get("station"),
                            "note": f"buy {goods} at {src.get('station')}", "work": True})
            else:
                out[-1]["note"] += f"; then buy {goods}"
            out.append({"name": dst.get("system"), **_xyz(dst), "jumps": None, "plot": plot, "station": dst.get("station"),
                        "note": f"sell at {dst.get('station')} ({float(h.get('distance') or 0):,.1f} ly, "
                                f"profit {_cr(h.get('total_profit'))})", "work": True})
    return [s for s in out if isinstance(s.get("name"), str) and NAME.match(s["name"])]


# --------------------------------------------------------------------- trips ---

class Trips:
    """The trips of every commander, kept in trips.json in the data folder."""

    def __init__(self, data_dir: str, plot: Callable[[str, str], dict], say: Callable[[str], None],
                 sensor: Callable[[], Any] | None = None, threat: Callable[[list[str]], dict] | None = None,
                 spansh_fn: Callable = spansh, timer: Callable = threading.Timer,
                 warn: Callable[[str], None] | None = None, changed: Callable[[str, dict], None] | None = None):
        self.changed = changed or (lambda key, trip: None)      # the trip history
        self.warn = warn or say
        self.last_pos: dict[str, list] = {}
        self.data_dir = data_dir
        self.plot_fn = plot
        self.say = say
        self.sensor = sensor or (lambda: None)
        self.threat = threat or self._threat
        self.spansh = spansh_fn
        self.timer = timer
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.trips: dict[str, dict] = self._load()

    # ---------------------------------------------------------------- storage ---
    def _path(self) -> str:
        return os.path.join(self.data_dir, FILE)

    def _load(self) -> dict:
        try:
            with open(self._path(), encoding="utf-8") as fh:
                d = json.load(fh)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        tmp = self._path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.trips, fh)
        os.replace(tmp, self._path())

    # ----------------------------------------------------------------- reading ---
    def _loading(self) -> bool:
        """The journals are still being read for the first time: with two commanders on this PC the newest one changes
        from file to file, so nobody is picked until it is done."""
        return not getattr(self.sensor(), "loaded", True)

    def _here(self, cmdr: str | None) -> tuple[str | None, dict]:
        s = self.sensor()
        if not s or self._loading():
            return cmdr, {}
        try:
            with s.lock:
                pick = s._pick(cmdr)
                st = s.core.state(pick).get() if pick else {}
            return pick, {"system": (st.get("location") or {}).get("system"), "pos": (st.get("location") or {}).get("pos"),
                          "jump": (st.get("ship") or {}).get("jump_ly"),
                          "hops": [h.get("system") for h in (st.get("route") or {}).get("hops") or []]}
        except Exception:  # noqa: BLE001
            return cmdr, {}

    def _who(self, cmdr: str | None) -> tuple[str | None, dict]:
        """_here, after giving the commander any route asked for before they were known."""
        pick, here = self._here(cmdr)
        if pick:
            self._adopt(pick, here.get("system"))
        return pick, here

    def _adopt(self, cmdr: str, system: str | None = None) -> None:
        """A route asked for while the journals are still being read is kept under no name. Move it to the commander
        once they are known, or nobody would find it. A trip of theirs that is newer stays."""
        with self.lock:
            job = self.jobs.pop("", None)
            if job:
                self.jobs[cmdr] = job
            t = self.trips.pop("", None)
            if not t:
                return
            mine = self.trips.get(cmdr)
            if mine and str(mine.get("created")) > str(t.get("created")):
                t = None
            else:
                if system and t["next"] == 0 and t["stops"][0]["name"].lower() == system.lower():
                    t["next"] = 1
                self.trips[cmdr] = t
            self._save()
        if t:
            self.changed(cmdr, t)

    def _threat(self, names: list[str]) -> dict:
        try:
            import ed_territory_route as troute
            return troute.threat_of(names, self.data_dir)
        except Exception:  # noqa: BLE001
            return {}

    def status(self, cmdr: str | None = None) -> dict:
        loading = self._loading()    # asked first, so a page told it is ready got the commander's own trip
        pick, here = self._who(cmdr)
        key = pick or ""
        with self.lock:
            return {"loading": loading, "commander": pick, "trip": self.trips.get(key), "job": self.jobs.get(key),
                    "kinds": {k: v["label"] for k, v in KINDS.items()},
                    "defaults": {"from": here.get("system") or "", "range": here.get("jump") or ""}}

    # ---------------------------------------------------------------- planning ---
    def plan(self, cmdr: str | None, kind: str, p: dict, run: Callable = None) -> dict:
        """Start a Spansh route (in the background) or a safe route; the trip replaces the commander's last one."""
        pick, here = self._who(cmdr)
        key = pick or ""
        if kind not in KINDS:
            raise TripError("Unknown route kind.")
        if kind == "safe":
            return self._plan_safe(key, here, p)
        form = params(kind, p)
        with self.lock:
            if (self.jobs.get(key) or {}).get("state") == "running":
                raise TripError("A route is already being made.")
            job = {"state": "running", "kind": kind, "note": f"Asking Spansh for a {KINDS[kind]['label']} route."}
            self.jobs[key] = job

        def work() -> None:
            try:
                st = stops(kind, self.spansh(kind, form))
                if len(st) < 1:
                    raise TripError("Spansh found no route for that.")
                t = self._start(key, kind, form, st, here)
                with self.lock:
                    self.jobs[key] = {"state": "ok", "kind": kind, "note": t["summary"]}
            except Exception as e:  # noqa: BLE001
                with self.lock:
                    self.jobs[key] = {"state": "error", "kind": kind,
                                      "note": str(e) if isinstance(e, TripError) else f"Spansh could not be reached ({type(e).__name__})."}
        (run or (lambda f: threading.Thread(target=f, daemon=True, name="ed-territory-trip").start()))(work)
        return dict(self.jobs.get(key) or job)

    def _plan_safe(self, key: str, here: dict, p: dict) -> dict:
        import ed_territory_route as troute
        dest = _name(p.get("to"), "To")
        here_xyz = None
        if here.get("system") and isinstance(here.get("pos"), (list, tuple)) and len(here["pos"]) >= 3:
            here_xyz = {"name": here["system"], "x": here["pos"][0], "y": here["pos"][1], "z": here["pos"][2]}
        r = troute.plan(dest, self.data_dir, p.get("powers") or "rivals", p.get("factions") is not False,
                        p.get("range") or None, here_xyz)
        if not r.get("ok", True) or not r.get("legs"):
            raise TripError(r.get("error") or "No safe route found.")
        names = [h["name"] for h in r["hops"]]
        st, last = [], -1
        for leg in r["legs"]:
            k = names.index(leg["name"]) if leg["name"] in names else last + 1
            st.append({"name": leg["name"], "x": leg.get("x"), "y": leg.get("y"), "z": leg.get("z"), "jumps": k - last,
                       "plot": True, "note": "", "threat": leg.get("threat", 0), "level": leg.get("level"),
                       "why": leg.get("why") or []})
            last = k
        t = self._start(key, "safe", {"to": dest}, st, here, summary=r.get("summary"))
        with self.lock:
            self.jobs[key] = {"state": "ok", "kind": "safe", "note": t["summary"]}
            return dict(self.jobs[key])

    def _start(self, key: str, kind: str, form: dict, st: list[dict], here: dict, summary: str | None = None) -> dict:
        if kind != "safe":
            th = self.threat([s["name"] for s in st])
            for s in st:
                t = th.get(s["name"]) or {}
                s.update(threat=t.get("threat", 0), level=t.get("level"), why=t.get("why") or [])
        nxt = 1 if st and here.get("system") and st[0]["name"].lower() == str(here["system"]).lower() else 0
        danger = [s for s in st if (s.get("threat") or 0) >= 25]
        total = sum(int(s["jumps"]) for s in st[nxt:] if isinstance(s.get("jumps"), int))
        if not summary:
            summary = f"{KINDS[kind]['label']}: {len(st) - nxt} stops" + (f", about {total} jumps" if total else "") + "."
        if danger:
            summary += " Dangerous stops: " + ", ".join(f"{s['name']} ({s['level']})" for s in danger[:5]) + "."
        with self.lock:
            t = self.trips[key] = {"kind": kind, "label": KINDS[kind]["label"], "form": form, "stops": st, "next": nxt,
                                   "follow": False, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                   "summary": summary, "log": []}
            self._save()
        self.changed(key, t)
        return t

    def restore(self, cmdr: str | None, old: dict) -> dict:
        """Start a trip from the history or the favourites again, from its first stop. It replaces the current trip."""
        pick, here = self._who(cmdr)
        if old.get("kind") not in KINDS or not old.get("stops"):
            return {"error": "That trip has no stops to follow."}
        self._start(pick or "", old["kind"], old.get("form") or {}, [dict(s) for s in old["stops"]], here)
        with self.lock:
            self.jobs.pop(pick or "", None)
        return {"ok": True, "trip": True, "text": f"{old.get('label') or 'Trip'} is ready: press Plot next or switch Follow on."}

    # ----------------------------------------------------------------- moving ---
    def _note(self, key: str, text: str) -> None:
        with self.lock:
            t = self.trips.get(key)
            if t is not None:
                t["log"] = (t.get("log") or [])[-19:] + [{"t": time.strftime("%H:%M:%S"), "text": text}]
                self._save()
        self.say(text)

    def on_journal(self, cmdr: str, e: dict) -> None:
        if e.get("event") == "FSDJump":
            self._behind_star(cmdr, e)
        if e.get("event") in ("FSDJump", "CarrierJump", "Location") and e.get("StarPos"):
            self.last_pos[cmdr] = e["StarPos"]
        if e.get("event") in ("FSDJump", "CarrierJump", "Location") and e.get("StarSystem"):
            self.arrived(cmdr, str(e["StarSystem"]))

    def _behind_star(self, cmdr: str, e: dict) -> None:
        prev, here = self.last_pos.get(cmdr), e.get("StarPos")
        if not prev or not here:
            return
        s = self.sensor()
        if not s:
            return
        try:
            with s.lock:
                hops = list((s.core.state(cmdr).get().get("route") or {}).get("hops") or [])
        except Exception:  # noqa: BLE001
            return
        names = [str(h.get("system") or "").lower() for h in hops]
        here_lc = str(e.get("StarSystem") or "").lower()
        if here_lc not in names:
            return
        k = names.index(here_lc)
        if k + 1 >= len(hops):
            return
        nxt = hops[k + 1]
        deg = straight_on(prev, here, nxt.get("pos"))
        if deg is None or deg >= OBSCURED_DEG:
            return
        how = "very likely" if deg < LIKELY_DEG else "likely"
        self.warn(f"Next jump to {nxt.get('system')} is {deg:.0f} degrees off straight ahead: it is {how} behind "
                  f"the star. Turn away from the star, about 30 degrees, before charging.")

    def arrived(self, cmdr: str, system: str) -> None:
        self._who(None)
        with self.lock:
            t = self.trips.get(cmdr)
            if not t or t["next"] >= len(t["stops"]):
                return
            names = [s["name"].lower() for s in t["stops"]]
            try:
                k = names.index(system.lower(), t["next"])
            except ValueError:
                return
            t["next"] = k + 1
            n = len(t["stops"])
            stop = t["stops"][k]
            follow = t["follow"]
            auto = KINDS[t["kind"]]["auto"]
            nxt = t["stops"][k + 1] if k + 1 < n else None
            self._save()
        self.changed(cmdr, t)
        if not nxt:
            with self.lock:
                t["follow"] = False
                self._save()
            self._note(cmdr, f"{t['label']} finished at {system}.")
            return
        text = f"{system}: stop {k + 1} of {n}." + (f" {stop['note']}." if stop.get("note") else "")
        if not follow:
            self._note(cmdr, text + f" Next is {nxt['name']}.")
        elif not nxt.get("plot"):
            self._note(cmdr, text + f" Next is {nxt['name']}; set it in the carrier's own menu.")
        elif auto and not stop.get("work"):
            self._note(cmdr, text + f" Plotting {nxt['name']} next.")
            self.timer(SETTLE_S, lambda: self.plot_next(cmdr, auto=True)).start()
        else:
            self._note(cmdr, text + f" When you are done here, Plot next goes to {nxt['name']}.")

    def _in_danger(self, cmdr: str) -> str | None:
        s = self.sensor()
        if not s:
            return None
        try:
            with s.lock:
                c = s.cmdrs.get(cmdr)
                if not c:
                    return None
                if "interdicted" in set(c.flags):
                    return "being interdicted"
                if c._threat(time.time()):
                    return "under attack or interdicted a moment ago"
        except Exception:  # noqa: BLE001
            return None
        return None

    def plot_next(self, cmdr: str | None, auto: bool = False) -> dict:
        pick, _ = self._who(cmdr)
        key = pick or ""
        with self.lock:
            t = self.trips.get(key)
            if not t:
                return {"ok": False, "text": "No trip: plan a route first."}
            if t["next"] >= len(t["stops"]):
                return {"ok": False, "text": "The trip is finished."}
            if auto and not t["follow"]:
                return {"ok": False, "text": "Follow was switched off."}
            stop = t["stops"][t["next"]]
        if not stop.get("plot"):
            return {"ok": False, "text": f"{stop['name']} is a carrier jump: set it in the carrier's own menu."}
        why = self._in_danger(key)
        if why:
            self._note(key, f"Not plotting {stop['name']}: {why}. Press Plot next when it is safe.")
            return {"ok": False, "text": why}
        r = self.plot_fn(stop["name"], key or None, {"purpose": TRIP_PURPOSE.get(t["kind"]), "what": t["label"]}) or {}
        text = r.get("text") or (f"Plotted {stop['name']}." if r.get("ok") else f"Could not plot {stop['name']}.")
        if r.get("ok"):
            text += self._leg_warning(key, stop["name"])
        self._note(key, text)
        return dict(r, text=text)

    def _leg_warning(self, key: str, dest: str) -> str:
        """The game's own jumps to the stop, scored like the stops are."""
        _, here = self._here(key or None)
        hops = [h for h in (here.get("hops") or [])[1:-1] if h]
        if not hops:
            return ""
        th = self.threat(hops)
        bad = [(h, th[h]) for h in hops if (th.get(h) or {}).get("threat", 0) >= 25]
        if not bad:
            return ""
        h, x = bad[0]
        why = "; ".join(x.get("why") or [])[:160]
        more = f" and {len(bad) - 1} more" if len(bad) > 1 else ""
        return f" The game's route passes {h} ({x.get('level')} threat{': ' + why if why else ''}){more}."

    def action(self, cmdr: str | None, a: str, body: dict) -> dict:
        pick, _ = self._who(cmdr)
        key = pick or ""
        if not pick and self._loading():
            return {"ok": False, "text": "Still reading your journals. Try again in a few seconds."}
        if a == "plot_next":
            return self.plot_next(key or None)
        with self.lock:
            t = self.trips.get(key)
            if a == "clear":
                self.trips.pop(key, None)
                self.jobs.pop(key, None)
                self._save()
                return {"ok": True, "text": "Trip cleared."}
            if not t:
                return {"ok": False, "text": "No trip: plan a route first."}
            if a == "follow":
                t["follow"] = bool(body.get("on"))
                self._save()
                return {"ok": True, "text": "Following: the next stop is plotted after each arrival." if t["follow"]
                        else "Not following: plot each stop yourself."}
            if a in ("skip", "back"):
                t["next"] = max(0, min(len(t["stops"]), t["next"] + (1 if a == "skip" else -1)))
                self._save()
                self.changed(key, t)
                nxt = t["stops"][t["next"]]["name"] if t["next"] < len(t["stops"]) else None
                return {"ok": True, "text": f"Next stop: {nxt}." if nxt else "The trip is finished."}
        return {"ok": False, "text": "Unknown trip action."}
