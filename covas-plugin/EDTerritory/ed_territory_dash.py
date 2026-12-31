"""Local dashboard for the territory advisor.

A small web server on this PC only (127.0.0.1) that serves the dashboard page
in dashboard/ and a JSON API over the same campaign files the plugin and the
Claude skill use. COVAS:NEXT starts it with the plugin; the command line can
start it on its own (`ed_territory.py dashboard`).

Security:
- listens on 127.0.0.1 only, so other machines cannot reach it
- every API call needs the secret key in dash_token.txt, sent in a custom
  header; other websites open in the browser cannot read it or send that
  header without a preflight this server never answers
- the Host header must be 127.0.0.1 or localhost on our port, which blocks
  DNS rebinding
- request bodies are capped and every text field is cleaned and shortened
- the page loads no outside scripts, styles or fonts (strict CSP)

Standard library only, so it runs inside COVAS:NEXT.
"""

from __future__ import annotations

import collections
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import ed_territory_core as core
import ed_territory_sim as sim
import ed_territory_sync as sync
import ed_territory_live as live
import ed_territory_map as tmap
import ed_territory_seed as tseed
import ed_territory_plans as tplans
import ed_territory_update as tupdate
import ed_territory_missions as tmissions
import ed_territory_active as tactive
import ed_territory_market as tmarket
import ed_territory_route as troute
import ed_territory_routes as troutes
import ed_territory_sysinfo as tsysinfo
import ed_territory_sysview as tsysview
import ed_territory_trip as ttrip
import ed_territory_bodies as tbodies
import ed_territory_pilot as tpilot
import ed_territory_sense as tsense
import ed_territory_pad as tpad
import ed_territory_link as tlink
import ed_territory_phone as tphone
import ed_territory_qr as tqr

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(HERE, "dashboard")
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          # Home-screen app on a phone (phone access, ed_territory_phone)
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon-180.png": ("icon-180.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"),
          # Territory map: the page on its own, and the module the dashboard's
          # Map section loads. three.js is vendored at a pinned version (r186).
          "/map.html": ("map.html", "text/html; charset=utf-8"),
          "/map/map.js": ("map/map.js", "text/javascript; charset=utf-8"),
          "/map/map.css": ("map/map.css", "text/css; charset=utf-8"),
          "/map/page.js": ("map/page.js", "text/javascript; charset=utf-8"),
          "/map/page.css": ("map/page.css", "text/css; charset=utf-8"),
          "/map/surface-worker.js": ("map/surface-worker.js", "text/javascript; charset=utf-8"),
          "/map/sysmap.js": ("map/sysmap.js", "text/javascript; charset=utf-8"),
          "/map/systemview.js": ("map/systemview.js", "text/javascript; charset=utf-8"),
          "/map/vendor/three.module.js": ("map/vendor/three.module.js", "text/javascript; charset=utf-8"),
          "/map/vendor/three.core.js": ("map/vendor/three.core.js", "text/javascript; charset=utf-8"),
          "/map/vendor/OrbitControls.js": ("map/vendor/OrbitControls.js", "text/javascript; charset=utf-8"),
          "/map/vendor/LICENSE": ("map/vendor/LICENSE", "text/plain; charset=utf-8")}
DEFAULT_PORT = 47715
MAX_BODY = 64_000
COMMS_KEEP = 300
SCENARIO_TTL = 600
SCENARIO_KEEP = 40   # cached scenarios, so many different system names cannot grow memory without end
VERSION = "2.14.6"

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class _Server(ThreadingHTTPServer):
    """ThreadingHTTPServer without address reuse. On Windows, reuse lets a second dashboard bind a port another one
    already holds, and the requests keep going to the first (seen 2026-12-13: a dashboard started from the command
    line shared COVAS:NEXT's port and every call came back "bad key"). Exclusive use makes the second one move on."""
    allow_reuse_address = False

    def server_bind(self) -> None:
        import socket
        excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if excl is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, excl, 1)
        super().server_bind()


def _clean(v: Any, n: int = 80) -> str:
    return sync.clean_text(v, n) if v is not None else ""


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN
        return default
    return max(lo, min(hi, f))


# ------------------------------------------------------------------ comms ---

WAIT_PLOT_S = 3 * 3600   # how long a plot clicked while the game was closed waits for the game


class Comms:
    """Recent lines for the comms panel: what the commander said or typed, what
    the assistant answered, results of local commands and live alerts."""

    def __init__(self) -> None:
        self.lines: collections.deque = collections.deque(maxlen=COMMS_KEEP)
        self.next_id = 1
        self.lock = threading.Lock()

    def add(self, who: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            self.lines.append({"id": self.next_id, "utc": time.strftime("%H:%M:%S", time.gmtime()),
                               "who": who, "text": text[:4000]})
            self.next_id += 1

    def since(self, after: int) -> list[dict]:
        with self.lock:
            return [l for l in self.lines if l["id"] > after]


# --------------------------------------------------------------- commands ---

# Every command the advisor understands, grouped by the plugin it is used in. The
# dashboard shows this list when you type / in its command box. "insert" is what a
# click puts in the box: dashboard commands run here, COVAS:NEXT lines go to the
# assistant as plain text, and the other groups are for reading (they run elsewhere).
DASH_COMMANDS = [   # in the order a session runs: where am I, the campaign, goals, the galaxy, the squadron
    ("/brief [system]", "System brief: factions, conflicts and the quiet moves", "/brief "),
    ("/region [system] [radius]", "Who holds what nearby", "/region "),
    ("/changes", "What moved since the last check", "/changes"),
    ("/campaign", "Campaign summary", "/campaign"),
    ("/targets", "List the campaign targets", "/targets"),
    ("/next", "The next target to fly to", "/next"),
    ("/target add|remove NAME", "Edit the target list", "/target add "),
    ("/plans", "Campaign plans and today's missions", "/plans"),
    ("/missions", "The best missions to take for the campaigns, nearest first", "/missions"),
    ("/active", "Missions you carry now, what they need and the nearest markets for their goods", "/active"),
    ("/review [system]", "Review the campaign plans on fresh data", "/review"),
    ("/goal", "Goal status", "/goal"),
    ("/goal start COUNT ACTIVITY", "Start a personal goal (missions, trade, data, organic, bounties)", "/goal start "),
    ("/goal stop", "Stop the personal goal", "/goal stop"),
    ("/sim [system]", "Run the BGS simulator for a system", "/sim "),
    ("/pp [system] [goal]", "Powerplay weeks (goal: hold, fortify, stronghold, acquire, undermine)", "/pp "),
    ("/live", "Galaxy feed status and alerts", "/live"),
    ("/live faction NAME", "Where a faction is present", "/live faction "),
    ("/live power NAME", "A power's systems by pressure", "/live power "),
    ("/squadron", "Squadron status", "/squadron"),
    ("/learnings", "What the simulator has learned", "/learnings"),
    ("/playbook [topic]", "Tactics", "/playbook "),
    ("/help", "This list as text", "/help"),
]
# COVAS:NEXT lines: only phrases from the plugin's CACHE_PHRASES (EDTerritory.py), which run the
# action straight away without the model choosing a tool. One per action, in the same order as above.
COVAS_COMMANDS = [
    ("brief me", "System brief for where you are", "brief me"),
    ("what changed", "What moved since the last check", "what changed"),
    ("campaign status", "Campaign summary", "campaign status"),
    ("list targets", "The target list", "list targets"),
    ("next target", "The next target to fly to", "next target"),
    ("station advice", "Docked: whose station it is and whose missions to take", "station advice"),
    ("check my missions", "Review your missions against the campaign", "check my missions"),
    ("campaign plans", "Today's missions for the active plans", "campaign plans"),
    ("best missions", "The best missions to take for the campaigns", "best missions"),
    ("active missions", "What your missions need and where to buy it", "active missions"),
    ("review the campaign", "Review the plans on fresh data", "review the campaign"),
    ("goal status", "How the goal is going", "goal status"),
    ("run the simulator", "BGS simulator for this system", "run the simulator"),
    ("powerplay outlook", "Powerplay weeks for this system", "powerplay outlook"),
    ("any alerts", "Galaxy feed status and alerts", "any alerts"),
    ("squadron status", "Squadron status", "squadron status"),
    ("whats the invite code", "The squadron invite code", "whats the invite code"),
    ("open the dashboard", "Open this dashboard", "open the dashboard"),
]
CLAUDE_COMMANDS = [   # the elite-territory skill's commands (ed_territory.py), in the same order as the dashboard's
    ("brief [system]", "System brief"), ("region CENTER", "Who holds what nearby"),
    ("changes", "What moved since the last check"),
    ("campaign", "Show or set campaign fields"), ("targets [add|remove|clear|next]", "The target list"),
    ("log SYSTEM FACTION ACTIVITY", "Log manual work"),
    ("active", "Missions you carry now, what they need and the nearest markets for their goods"),
    ("bodies", "Where each scanned planet and star in a system is now, from its orbit"),
    ("goto", "Resolve a station, outpost, settlement or planet in this system for the autopilot"),
    ("fix", "The ship's position in the system frame, and the distance and direction to every body"),
    ("course", "The ship's grid point, heading and line to the locked destination, from the Navigation panel"),
    ("align", "Point the ship at the locked destination by its grid heading, for the autopilot"),
    ("destdist", "The locked destination's distance in km, from the last Navigation panel reading"),
    ("scspeed", "Fit supercruise time against distance from your past legs, for the trip estimates"),
    ("tour", "Shortest visit to a system's bodies from where you are, legs to lock one by one"),
    ("sweep [--power P]", "Rank every rival system on a power's border"),
    ("plans [apply|review|switch|auto on|off]", "Campaign plans from a sweep, and the daily review"), ("goal [ACTIVITY COUNT]", "Personal or squadron goals"),
    ("simulate [system]", "Run strategies against a system or scenario"), ("scenario [system]", "Export a scenario from live data"),
    ("strategies", "List built-in strategies"), ("powerplay [system]", "Simulate Powerplay weeks"),
    ("live [action]", "The live EDDN feed"), ("map [open|seed]", "Open the map or fill it from a galaxy dump"),
    ("squadron [action]", "Create, join and run a squadron campaign"), ("rates", "What the squadron really does per hour"),
    ("outcome SYSTEM STRATEGY RESULT", "Record a real campaign result"), ("calibrate", "Refit the model from observations"),
    ("learnings", "What the model has learned"), ("pp-learning [feed|squadron]", "What the Powerplay model learns from"),
    ("playbook [topic]", "Tactics"), ("dashboard", "Open this dashboard without COVAS:NEXT"),
]


def command_groups(covas: bool) -> list[dict]:
    return [
        {"id": "dashboard", "title": "Dashboard", "note": "Runs here, in every plugin's dashboard.", "runnable": True,
         "items": [{"usage": u, "desc": d, "insert": i} for u, d, i in DASH_COMMANDS]},
        {"id": "covas", "title": "COVAS:NEXT",
         "note": ("Say it, or type it here without the /. Other wording works too." if covas else "Start COVAS:NEXT to use these. Say them, or type them here without the /."),
         "runnable": covas, "items": [{"usage": u, "desc": d, "insert": i} for u, d, i in COVAS_COMMANDS]},
        {"id": "claude", "title": "Claude skill", "note": "Ask Claude (with the elite-territory skill) in plain words; it runs these.",
         "runnable": False, "items": [{"usage": u, "desc": d, "insert": ""} for u, d in CLAUDE_COMMANDS]},
        {"id": "edmc", "title": "EDMC", "note": "No typed commands: it logs your work from the journal.", "runnable": False,
         "items": [{"usage": "Dashboard button", "desc": "In the EDMC window, opens this dashboard", "insert": ""},
                   {"usage": "File, Settings, EDTerritory tab", "desc": "Choose the data folder it shares with COVAS:NEXT", "insert": ""}]},
    ]


_w = max(len(u) for u, _, _ in DASH_COMMANDS) + 2
HELP = ("Local commands (start with / to run here even when COVAS:NEXT is connected):\n"
        + "\n".join(f"{u.ljust(_w)}{d}" for u, d, _ in DASH_COMMANDS if u != "/help")
        + "\nAnything else goes to the COVAS:NEXT assistant, which can also fly and control the ship.")


class Dashboard:
    def __init__(self, data_dir: str | None, send_to_covas: Callable[[str], None] | None = None,
                 context: Callable[[], dict] | None = None, port: int | None = None,
                 on_review: Callable[[str], None] | None = None):
        self.data_dir = data_dir or sim.data_dir_default()
        os.makedirs(self.data_dir, exist_ok=True)
        self.send_to_covas = send_to_covas
        self.context = context or self._live_context   # the COVAS:NEXT plugin passes its own
        self.on_review = on_review   # COVAS:NEXT speaks review results through this
        self.port = port or self._saved_port()
        self.token = self._token()
        self.comms = Comms()
        self._waiting_plot: dict | None = None   # a plot clicked while the game was closed: {system, cmdr, t}
        self._waiting_lock = threading.Lock()
        self.voice = None
        self.ears = None      # microphone listener (stand-alone app only)
        self.ai = None        # ed_territory_ai.Advisor when the stand-alone app hosts (Step 5)
        self.app_mode = False
        self.routes = troutes.RouteLog(self.data_dir)   # trip history and favourites; filled from start()
        self.trips = None     # ed_territory_trip.Trips, made in start() # True when the stand-alone app hosts this dashboard
  # ed_territory_voice.Voice when the stand-alone app hosts (Step 5)
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self._scn_cache: dict[str, tuple[float, dict]] = {}
        self._sim_lock = threading.Lock()
        self.map_cache = tmap.SnapshotCache(self.data_dir)
        tactive.DATA_DIR = self.data_dir
        self.link = tlink.Link(self.data_dir, lambda: (self.port, self.token), say=self._link_say)   # the iPhone app
        self.phone = tphone.Phone(self.data_dir)   # off until the player turns it on (Setup tab)
        self.seeder = tseed.Seeder(self.data_dir)

    # ----------------------------------------------------------- setup ---

    def _token(self) -> str:
        p = os.path.join(self.data_dir, "dash_token.txt")
        try:
            with open(p, encoding="utf-8") as fh:
                t = fh.read().strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{32,}", t):
                return t
        except OSError:
            pass
        t = secrets.token_urlsafe(32)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(t)
        return t

    def _saved_port(self) -> int:
        try:
            with open(os.path.join(self.data_dir, "dash_port.txt"), encoding="utf-8") as fh:
                p = int(fh.read().strip())
            if 1024 < p < 65536:
                return p
        except (OSError, ValueError):
            pass
        return DEFAULT_PORT

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/#k={self.token}"

    def start(self) -> "Dashboard":
        handler = _make_handler(self)
        last = None
        for p in range(self.port, self.port + 10):
            try:
                self.server = _Server(("127.0.0.1", p), handler)
                self.port = p
                break
            except OSError as e:
                last = e
        if not self.server:
            raise OSError(f"no free port near {self.port}: {last}")
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="ed-territory-dash")
        self.thread.start()
        # Phone access left on last time: point the tailnet entry at this run's port again.
        threading.Thread(target=self.phone.resume, args=(self.port,), daemon=True, name="ed-territory-phone").start()
        # Reviews the campaign plans after each tick when that is switched on.
        self._stop = threading.Event()
        tplans.start_watcher(self.data_dir, notify=self.review_note, stop=self._stop)
        tupdate.start_checker(self.data_dir, VERSION)
        # The pilot's virtual pad, when its setting is on: plugged in before Elite starts.
        threading.Thread(target=tpad.autostart, daemon=True, name="ed-territory-pad").start()
        # Live sensors for the Pilot tab: journals and Status.json read as they change (read-only).
        try:
            tsense.shared()
        except Exception:   # the dashboard must start even if the sensor cannot
            pass
        # Trips (Spansh and safe routes) followed stop by stop from the journal.
        self.trips = ttrip.Trips(self.data_dir, plot=lambda name, cmdr, why: self._plot(name, cmdr, "player", False, why),
                                 say=self._trip_say, sensor=tsense.running,
                                 warn=lambda t: self._trip_say(t, "obscured"), changed=self.routes.trip_changed)
        s = tsense.running()
        if s:
            s.on_journal.append(self.trips.on_journal)
            s.on_journal.append(self.routes.on_journal)
        self.routes.start()
        self.link.start()                      # only when a phone was paired before
        return self

    def _trip_say(self, text: str, key: str = "trip") -> None:
        self.comms.add("trip", text)
        if self.voice:
            try:
                self.voice.react(key, text)
            except Exception:  # noqa: BLE001
                pass

    def trip_action(self, body: dict) -> dict:
        if not self.trips:
            return {"error": "Trips start with the dashboard."}
        cmdr = _clean(body.get("cmdr"), 40) or None
        a = _clean(body.get("action"), 20)
        try:
            if a == "plan":
                return {"ok": True, "job": self.trips.plan(cmdr, _clean(body.get("kind"), 20), body.get("params") or {})}
            return self.trips.action(cmdr, a, body)
        except ttrip.TripError as e:
            return {"error": str(e)}

    def _link_say(self, text: str) -> None:
        self.comms.add("phone", text)
        if self.voice:
            try:
                self.voice.say("A phone wants to pair with the advisor.")
            except Exception:  # noqa: BLE001
                pass

    def link_action(self, body: dict) -> dict:
        """Settings, Phone, on this PC only: show a pairing code, approve a phone, remove one or all."""
        a, pid = _clean(body.get("action"), 12), body.get("id")
        try:
            if a == "code":
                c = self.link.code()
                return {"ok": True, "qr": tqr.rows(c["text"]), "text": c["text"], "seconds": c["seconds"]}
            if a in ("approve", "remove"):
                return getattr(self.link, a)(pid)
            if a == "removeall":
                return self.link.remove_all()
        except tlink.LinkError as e:
            return {"error": "The pairing ended. Show a new code." if str(e) == "gone" else str(e)}
        except OSError as e:
            return {"error": str(e)[:200]}
        return {"error": "bad request"}

    def routes_action(self, body: dict) -> dict:
        """The Trips page: plot a past route or a favourite again, star, name, or change what a route was for."""
        a, cmdr = _clean(body.get("action"), 20), _clean(body.get("cmdr"), 40) or None
        if a == "plot":
            name = self.routes.status(cmdr)["commander"]
            r = self.routes.get(name, body.get("id"))
            if not r:
                return {"error": "No such route."}
            if r.get("stops"):
                return self.trips.restore(name, r) if self.trips else {"error": "Trips start with the dashboard."}
            return self._plot(r["system"], name or None, why={"purpose": r.get("purpose"), "what": r.get("what") or r.get("name")})
        if a == "fav" and not body.get("id"):   # a typed or map system: its own spelling and place, when known
            system = tmap.check_plot_name(body.get("system"), self.data_dir) or _clean(body.get("system"), 64)
            body = dict(body, system=system, pos=tactive.system_pos(system, self.data_dir))
        return self.routes.action(cmdr, a, body)

    def stop(self, sensor: bool = False) -> None:
        """Stop serving. sensor=True also stops the live sensor this dashboard started (handing the game to
        another process, the stand-alone app); the plans watcher always stops."""
        if getattr(self, "_stop", None):
            self._stop.set()
        self.link.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        s = tsense.running()
        if s and self.trips and self.trips.on_journal in s.on_journal:
            s.on_journal.remove(self.trips.on_journal)
        if s and self.routes.on_journal in s.on_journal:
            s.on_journal.remove(self.routes.on_journal)
        if sensor:
            tsense.stop_shared()

    def page_url(self, page: str = "") -> str:
        """Address of a page of the dashboard (blank for the main one, or
        "map.html") with the access key in the fragment."""
        return f"http://127.0.0.1:{self.port}/{page}#k={self.token}"

    def open_window(self, page: str = "") -> str:
        """Open the dashboard (or one of its pages) in its own app window
        (Edge or Chrome), or the default browser when neither is found."""
        url = self.page_url(page)
        for exe in _browser_candidates():
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1500,920"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return "Dashboard opened."
            except OSError:
                continue
        webbrowser.open(url)
        return "Dashboard opened in the browser."

    # ------------------------------------------------------------ data ---

    @staticmethod
    def _live_context() -> dict:
        """Where the commander is, from the same source as the status strip, so the two always agree."""
        s = tsense.running()
        here = s.strip() if s else {}
        return {"system": here.get("system") or "", "station": here.get("station") or ""}

    def overview(self) -> dict:
        camp = core.load_campaign(self.data_dir)
        cfg = sync.load_cfg(self.data_dir)
        ctx = self.context() or {}
        return {
            "version": VERSION,
            "covas": bool(self.send_to_covas),
            "context": {k: _clean(v) for k, v in ctx.items() if isinstance(v, (str, int, float)) and v != ""},
            "tick": core.current_tick(self.data_dir, refresh=True),  # network at most every 5 min
            "campaign": {k: camp.get(k) for k in ("our_faction", "target_faction", "our_power", "target_power",
                                                   "goal", "home_system", "strategy", "strategy_started")},
            "targets": camp.get("targets") or [],
            "goal_run": camp.get("goal_run"),
            "squad_goal": camp.get("squad_goal"),
            "merits": camp.get("merits"),
            "merits_line": core.merits_line(self.data_dir),
            "squadron": {"linked": bool(cfg.get("token")), "name": cfg.get("campaign_name"),
                         "role": cfg.get("role"), "commander": cfg.get("commander"),
                         "can_edit": sync.can_edit(self.data_dir)},
            "live": live.stats(self.data_dir),
            "outbox": sync.pending(self.data_dir),
            "update": dict(tupdate.check(self.data_dir, VERSION, network=False), app=self.app_mode,
                           auto=tupdate.get_auto(self.data_dir)),
        }

    def work_log(self, limit: int = 200) -> list[dict]:
        rows = core.campaign_log(self.data_dir)[-limit:]
        out = []
        for r in reversed(rows):
            out.append({k: r.get(k) for k in ("time", "utc", "tick", "system", "faction", "activity", "kind",
                                              "note", "commander", "teammate", "carrier")})
        return out

    def system(self, name: str) -> dict:
        data = core.get_system(name or None, self.data_dir)
        if not data:
            return {"error": "No data for that system. Check the spelling, or jump there so the journal has it."}
        camp = core.load_campaign(self.data_dir)
        res = core.analyze(data, camp)
        res["powerplay_lines"] = core.powerplay_brief(res.get("powerplay"), camp)
        res["population"] = data.get("population")
        res["history"] = [{"updated": h.get("updated"), "controller": h.get("controller"),
                           "factions": [{"name": f.get("name"), "influence": f.get("influence")}
                                        for f in h.get("factions", [])]}
                          for h in live.history(data["system"], self.data_dir, limit=30)]
        return res

    def scenario(self, name: str, fresh: bool = False) -> dict:
        key = (name or "").strip().lower()
        hit = self._scn_cache.get(key)
        if hit and not fresh and time.time() - hit[0] < SCENARIO_TTL:
            return json.loads(json.dumps(hit[1]))
        scn = sim.scenario_from_system(name or None, core.load_campaign(self.data_dir), data_dir=self.data_dir)
        self._scn_cache[key] = (time.time(), scn)
        while len(self._scn_cache) > SCENARIO_KEEP:
            self._scn_cache.pop(min(self._scn_cache, key=lambda k: self._scn_cache[k][0]))
        return json.loads(json.dumps(scn))

    def powerplay(self, body: dict) -> dict:
        name = _clean(body.get("system"), 60)
        camp = core.load_campaign(self.data_dir)
        if not name:
            name = (self.context() or {}).get("system") or ""
        goal = body.get("goal") if body.get("goal") in sim.PP_GOALS else None
        mph = body.get("merits_per_hour")
        scn = sim.pp_scenario(name or None, camp, goal,
                              int(_num(body.get("commanders"), 1, 50, 3)),
                              _num(body.get("hours_per_day"), 0.1, 16, 1.5),
                              _num(mph, 50, 50000, 1500) if mph not in (None, "") else None,
                              data_dir=self.data_dir)
        weeks = int(_num(body.get("weeks"), 1, 12, 4))
        runs = int(_num(body.get("runs"), 20, 1000, 300))
        with self._sim_lock:
            res = sim.simulate_powerplay(scn, weeks=weeks, runs=runs, data_dir=self.data_dir)
        return {"scenario": scn, "result": res, "text": sim.format_powerplay(res)}

    def pp_learning(self, body: dict | None = None) -> dict:
        """Read, or with body {'feed': bool} set, whether Powerplay learns from the feed."""
        text = ""
        if body is not None:
            with self._sim_lock:
                text = sim.set_feed_learning(body.get("feed") is True, self.data_dir)
        pp = sim.load_model(self.data_dir)["powerplay"]
        return {"feed": bool(pp.get("learn_from_feed")), "learned_from": pp.get("learned_from") or {},
                "samples": pp.get("samples") or {}, "updated": pp.get("updated"), "text": text}

    def simulate(self, body: dict) -> dict:
        name = _clean(body.get("system"), 60)
        camp = core.load_campaign(self.data_dir)
        if not name:
            name = (self.context() or {}).get("system") or camp.get("home_system") or ""
        scn = self.scenario(name, fresh=bool(body.get("refresh")))
        sq = scn["squadron"]
        sq["commanders"] = _num(body.get("commanders"), 1, 50, sq["commanders"])
        sq["hours_per_day"] = _num(body.get("hours_per_day"), 0.1, 16, sq["hours_per_day"])
        if body.get("units_per_hour") not in (None, ""):  # blank keeps the measured rate
            sq["units_per_hour"] = _num(body.get("units_per_hour"), 0.5, 30, sq["units_per_hour"])
            sq["measured"] = False
        if body.get("goal") in ("flip", "remove"):
            scn["campaign"]["goal"] = body["goal"]
        names = {f["name"] for f in scn["factions"]}
        if body.get("our_faction") in names:
            scn["campaign"]["our_faction"] = body["our_faction"]
        if body.get("target_faction") in names:
            scn["campaign"]["target_faction"] = body["target_faction"]
        edits = body.get("influence") if isinstance(body.get("influence"), dict) else {}
        for f in scn["factions"]:
            if f["name"] in edits:
                f["influence"] = _num(edits[f["name"]], 0, 100, f["influence"])
        days = int(_num(body.get("days"), 1, 90, 30))
        runs = int(_num(body.get("runs"), 20, 1000, 300))
        with self._sim_lock:
            res = sim.simulate(scn, days=days, runs=runs, data_dir=self.data_dir, record=bool(body.get("record")))
            samples = sim.sample_runs(scn, days=days, data_dir=self.data_dir)
        return {"scenario": scn, "result": res, "samples": samples,
                "strategies": {k: v["description"] for k, v in sim.BUILTIN_STRATEGIES.items()}}

    def squadron(self) -> dict:
        if not sync.linked(self.data_dir):
            return {"linked": False}
        v = sync.pull(self.data_dir, force=True)
        cfg = sync.load_cfg(self.data_dir)
        if not v:
            return {"linked": True, "offline": True, "name": cfg.get("campaign_name"), "role": cfg.get("role")}
        g = v.get("goal") or None
        return {
            "linked": True, "name": _clean(v.get("name")), "me": {"commander": _clean(v["me"].get("commander"), 40),
                                                                 "role": v["me"].get("role")},
            "members": [{"commander": _clean(m.get("commander"), 40), "role": m.get("role")} for m in v.get("members", [])],
            "invite": sync.invite_text(v["join_code"], self.data_dir) if v.get("join_code") else None,
            "goal": None if not g else {"activity": _clean(g.get("activity"), 20), "count": g.get("count"),
                                         "done": g.get("done"), "faction": _clean(g.get("faction")),
                                         "by_commander": {_clean(k, 40): n for k, n in (g.get("by_commander") or {}).items()}},
        }

    # --------------------------------------------------------- changes ---

    def save_campaign(self, body: dict) -> dict:
        fields = {k: _clean(body.get(k), 120) for k in
                  ("our_faction", "target_faction", "our_power", "target_power", "goal", "home_system", "strategy")
                  if k in body}
        try:
            camp = core.update_campaign(self.data_dir, **fields)
        except PermissionError as e:
            return {"error": str(e)}
        return {"ok": True, "note": "Saved." + camp.get("_sync", "")}

    def set_targets(self, body: dict) -> dict:
        lst = body.get("targets")
        if not isinstance(lst, list):
            return {"error": "targets must be a list"}
        clean, seen = [], set()
        for t in lst[:200]:
            t = _clean(t, 60)
            if t and t.lower() not in seen:
                seen.add(t.lower())
                clean.append(t)
        try:
            core._require_edit(self.data_dir)  # noqa: SLF001
        except PermissionError as e:
            return {"error": str(e)}
        camp = core.load_campaign(self.data_dir)
        camp["targets"] = clean
        core.save_campaign(camp, self.data_dir)
        return {"ok": True, "note": "Targets saved." + core._share(self.data_dir)}  # noqa: SLF001

    def update_action(self, body: dict) -> dict:
        action = _clean(body.get("action"), 20)
        job = tupdate.check(self.data_dir, VERSION, network=False)["job"]
        try:
            if action == "check":
                return tupdate.check(self.data_dir, VERSION, force=True)
            if action == "download":
                return {"ok": True, "job": tupdate.start_download(self.data_dir, VERSION, app=self.app_mode)}
            if action == "install":
                if not self.app_mode:
                    return {"error": "Only the EDICT app installs updates by itself; use Install with Claude."}
                return {"ok": True, "note": tupdate.install_now(self.data_dir, job.get("folder", ""), job.get("version", ""))}
            if action == "auto":
                if not self.app_mode:
                    return {"error": "Only the EDICT app updates by itself."}
                tupdate.set_auto(self.data_dir, bool(body.get("on")))
                return {"ok": True, "note": "Updates install by themselves while the game is closed." if body.get("on")
                        else "Updates wait for you to press Install now."}
            if action == "prompt":
                if job.get("state") != "ready":
                    return {"error": "Download the update first."}
                return {"ok": True, "prompt": tupdate.claude_prompt(job["folder"], job["version"])}
            if action == "claude":
                return {"ok": True, "note": tupdate.open_in_claude(job.get("folder", ""), job.get("version", ""))}
            if action == "folder":
                return {"ok": True, "note": tupdate.open_folder(job.get("folder", ""))}
        except (ValueError, OSError) as e:
            return {"error": str(e)}
        return {"error": "unknown update action"}

    def review_note(self, text: str) -> None:
        self.comms.add("advisor", text)
        if self.on_review:
            try:
                self.on_review(text)
            except Exception:
                pass

    def plans(self) -> dict:
        return tplans.dashboard_view(self.data_dir)

    def plans_action(self, body: dict) -> dict:
        action = _clean(body.get("action"), 20)
        system = _clean(body.get("system"), 60)
        if action == "auto":
            return {"ok": True, "note": tplans.set_auto(bool(body.get("enabled")), self.data_dir)}
        if action == "review":
            if tplans.running():
                return {"ok": True, "note": "A review is already running."}

            def run():
                text = tplans.run_review(self.data_dir, system or None)
                self.comms.add("advisor", tplans.short_report(text, False) if text.startswith("Campaign review") else text)
            threading.Thread(target=run, daemon=True).start()
            return {"ok": True, "started": True,
                    "note": "Reviewing on fresh data. This takes up to a minute; the result shows below and in comms."}
        try:
            if action == "switch":
                return {"ok": True, "note": tplans.switch(system, self.data_dir)}
            if action in ("start", "pause", "remove"):
                status = {"start": "active", "pause": "paused", "remove": "remove"}[action]
                return {"ok": True, "note": tplans.set_status(system, status, self.data_dir)}
        except PermissionError as e:
            return {"error": str(e)}
        return {"error": "unknown plans action"}

    def goal(self, body: dict) -> dict:
        action = body.get("action")
        squad = bool(body.get("squadron"))
        act = _clean(body.get("activity"), 20).lower()
        fac, system = _clean(body.get("faction")), _clean(body.get("system"), 60)
        if action == "start":
            n = int(_num(body.get("count"), 1, 10000, 1))
            msg = core.set_squad_goal(act, n, fac, system, self.data_dir) if squad \
                else core.set_goal(act, n, fac, system, self.data_dir)
        elif action == "stop":
            if squad:
                msg = core.stop_squad_goal(self.data_dir)
            else:
                camp = core.load_campaign(self.data_dir)
                camp.pop("goal_run", None)
                core.save_campaign(camp, self.data_dir)
                msg = "Goal tracking stopped."
        else:
            msg = core.goal_status(self.data_dir)
        return {"ok": True, "note": msg}

    def squadron_action(self, body: dict) -> dict:
        a = body.get("action")
        arg = _clean(body.get("arg"), 80)
        if a == "create":
            return {"note": sync.create(arg, data_dir=self.data_dir)}
        if a == "join":
            return {"note": sync.join(arg, data_dir=self.data_dir)}
        if a == "leave":
            return {"note": sync.leave(self.data_dir)}
        if a == "new_code":
            return {"note": sync.invite(True, self.data_dir)}
        if a == "remove" and arg:
            return {"note": sync.remove(arg, self.data_dir)}
        if a in ("promote", "demote") and arg:
            return {"note": sync.set_role(arg, "officer" if a == "promote" else "member", self.data_dir)}
        if a == "sync":
            n = sync.flush(self.data_dir)
            sync.pull(self.data_dir, force=True)
            return {"note": f"Synced. {n} entries sent."}
        return {"error": "Unknown squadron action."}

    def log_work(self, body: dict) -> dict:
        act = _clean(body.get("activity"), 120)
        if not act:
            return {"error": "Say what was done."}
        core.log_op(_clean(body.get("system"), 60) or "?", _clean(body.get("faction")) or "?", act,
                    _clean(body.get("note"), 200), self.data_dir)
        return {"ok": True, "note": f"Logged {act}."}

    # ------------------------------------------------------------- map ---

    def map_plot(self, body: dict) -> dict:
        """Plot a route from the map. Only after the commander clicks, one
        route per click, and only for a name that passes the safety check.
        Without a game window the page copies the name instead."""
        name = tmap.check_plot_name(body.get("system"), self.data_dir)
        if not name:
            return {"ok": False, "error": "Refused: not a known system name."}
        return self._plot(name, why=body.get("why"))

    def _plot(self, name: str, cmdr: str | None = None, by: str = "player", fallback: bool = True,
              why: dict | None = None) -> dict:
        """Plot in the game by our own key presses (ed_territory_plot) when a game window is matched to the
        commander: the plotter opens the galaxy map and types the name into its search. COVAS:NEXT is never asked.
        Without a game window (fallback): the name is copied for the galaxy map search, and the plot waits and
        types itself in once the game is running and the commander is in the ship. No fallback: the error.
        why: {purpose, what}, kept in the trip history."""
        goal, why = why if isinstance(why, dict) else {}, "No game window found: start the game first."
        try:
            sens = tsense.shared()
            pick = sens._pick(cmdr)
            if pick and sens.window_of(pick):
                self.routes.expect(pick, name, goal.get("purpose"), goal.get("what"))
                r = sens.plotter(lambda n: tactive.system_pos(n, self.data_dir)).plot(pick, name, by)
                return {**r, "mode": "game", "system": r.get("system") or name}
            if pick and (sens.cmdrs.get(pick) and sens.cmdrs[pick].shut):
                why = "The game is closed."
        except Exception as e:
            why = f"The plotter failed: {e}"
        if not fallback:
            return {"ok": False, "mode": "game", "system": name, "text": why}
        self._wait_plot(name, cmdr, goal)
        return {"ok": True, "mode": "copy", "system": name, "waiting": True,
                "note": f"{why} The route to {name} will be typed into the galaxy map search and plotted when you are "
                        f"back in your ship (for the next {WAIT_PLOT_S // 3600} hours)."}

    def _wait_plot(self, name: str, cmdr: str | None, goal: dict | None = None) -> None:
        """Keep the last plot clicked without a game; one watcher thread plots it when the game is ready."""
        with self._waiting_lock:
            start = self._waiting_plot is None
            self._waiting_plot = {"system": name, "cmdr": cmdr, "t": time.time(), "why": goal}
        if start:
            threading.Thread(target=self._waiting_loop, daemon=True, name="ed-territory-plot-wait").start()

    def _waiting_loop(self) -> None:
        ready_since = 0.0
        while True:
            time.sleep(5)
            with self._waiting_lock:
                w = self._waiting_plot
                if not w or time.time() - w["t"] > WAIT_PLOT_S:
                    self._waiting_plot = None
                    return
            try:
                sens = tsense.running()
                pick = sens._pick(w["cmdr"]) if sens else None
                c = sens.cmdrs.get(pick) if pick else None
                ok = bool(c and not c.shut and sens.window_of(pick))
                if ok:
                    _, why = sens.plotter(lambda n: tactive.system_pos(n, self.data_dir)).check(pick, w["system"])
                    ok = why is None
            except Exception:
                ok = False
            if not ok:
                ready_since = 0.0
                continue
            # In the ship with a game window: give the game 10 s to settle after loading before pressing keys.
            ready_since = ready_since or time.time()
            if time.time() - ready_since < 10:
                continue
            with self._waiting_lock:
                if self._waiting_plot is not w:
                    continue          # a newer click replaced it: wait for that one instead
                self._waiting_plot = None
            r = self._plot(w["system"], w["cmdr"], "player", fallback=False, why=w["why"])
            self.comms.add("trip", r.get("text") or f"Plotted to {w['system']}.")
            return

    def active_plot(self, body: dict) -> dict:
        """Plot one leg of an active mission: a market or a mission station
        from the last active board (Ardent can name systems the map data
        lacks), else any name the map check passes. One route per click."""
        name = tactive.known_name(body.get("system"), self.data_dir) or tmap.check_plot_name(body.get("system"), self.data_dir)
        if not name:
            return {"ok": False, "error": "Refused: not a system from your active missions."}
        return self._plot(name, why=body.get("why"))

    def map_ask(self, body: dict) -> dict:
        """Ask the advisor about the sector around a system: one chat message
        to COVAS:NEXT after the commander clicks, same name check as plotting.
        Without COVAS:NEXT the brief runs here and comes back as text."""
        name = tmap.check_plot_name(body.get("system"), self.data_dir)
        if not name:
            return {"ok": False, "error": "Refused: not a known system name."}
        if self.send_to_covas:
            try:
                self.send_to_covas(tmap.ask_message(name))
                return {"ok": True, "mode": "covas", "system": name}
            except Exception:
                pass
        return {"ok": True, "mode": "local", "system": name, "reply": str(self.run_local(f"brief {name}"))[:4000]}

    def map_color(self, body: dict) -> dict:
        res = tmap.set_color(body.get("faction"), body.get("color") or None, self.data_dir)
        if res.get("ok"):
            self.map_cache.clear()
        return res

    def map_seed(self, body: dict) -> dict:
        """First-run seed choice and the same controls in settings: start
        (source spansh or edsm, keep, force), cancel, remove, status."""
        action = body.get("action")
        if action == "start":
            return self.seeder.start(str(body.get("source") or ""), keep=body.get("keep") is True,
                                     force=body.get("force") is True)
        if action == "cancel":
            return self.seeder.cancel()
        if action == "remove":
            return self.seeder.remove()
        return self.seeder.status()

    # -------------------------------------------------------- commands ---

    def command(self, text: str, instant: bool = False) -> dict:
        """instant=True only from the player's own chat box (and the player's microphone): instant commands then
        press keys as the player. Other callers (edcovas.ps1, Claude's pilot) never set it, so their text goes to
        COVAS:NEXT or the advisor and cannot press anything around the Fly mode rule."""
        text = (text or "").strip()[:500]
        if not text:
            return {"ok": False}
        local = text.startswith("/")
        if not local and instant:
            done = self.instant(text)
            if done:
                return done
        if not local and self.send_to_covas:
            try:
                self.send_to_covas(text)   # COVAS:NEXT echoes it back into comms
                return {"ok": True, "sent": "covas"}
            except Exception as e:
                self.comms.add("system", f"Could not reach COVAS:NEXT ({e}). Running it here instead.")
        self.comms.add("cmdr", text)
        if not local and self.ai:
            # The advisor AI (stand-alone app): may press and plot only for the player's own line (instant=True).
            r = self.ai.ask(text, None, may_act=instant)
            if r.get("ok"):
                return {"ok": True, "sent": "ai"}
            self.comms.add("advisor", r.get("text") or "No answer.")
            return {"ok": False, "sent": "ai", "text": r.get("text")}
        reply = self.run_local(text.lstrip("/"))
        self.comms.add("advisor", reply)
        return {"ok": True, "sent": "local"}

    def who(self, body: dict) -> str:
        """Who a press or plot counts as. The advisor AI counts as the player only while the player's own question
        that minted its act key is being answered; otherwise it is held to the pilot's rules (Fly mode)."""
        by = body.get("by")
        if by == "advisor":
            return "player" if self.ai and self.ai.may_act(str(body.get("act") or "")) else "agent"
        return "agent" if by == "agent" else "player"

    def instant(self, text: str, cmdr: str | None = None) -> dict | None:
        """Instant commands (Step 5): "gear down", "plot to Sol", "stop talking". None if the line is not one."""
        import ed_territory_commands as tcmd
        if not tcmd.parse(text):
            return None
        if getattr(self, "_commands", None) is None:
            self._commands = tcmd.Commands(
                lambda: tsense.shared().controls(),
                lambda name, who: self._plot(name, who, "player", fallback=False),
                lambda: self.voice,
                lambda who: tsense.shared().strip(who))
        self.comms.add("cmdr", text)
        r = self._commands.run(text, cmdr)
        self.comms.add("advisor", r.get("text") or "")
        return {"ok": bool(r.get("ok")), "sent": "instant", "text": r.get("text"), "command": r.get("command")}

    def run_local(self, text: str) -> str:
        words = text.split()
        if not words:
            return HELP
        cmd, rest = words[0].lower(), words[1:]
        arg = " ".join(rest)
        camp = core.load_campaign(self.data_dir)
        here = (self.context() or {}).get("system")
        try:
            if cmd in ("help", "?"):
                return HELP
            if cmd == "brief":
                data = core.get_system(arg or here or None, self.data_dir)
                if not data:
                    return "No data for that system."
                r = core.analyze(data, camp)
                return core.format_brief(r, core.powerplay_brief(r.get("powerplay"), camp))
            if cmd in ("sim", "simulate"):
                scn = self.scenario(arg or here or camp.get("home_system") or "")
                return sim.format_result(sim.simulate(scn, days=30, runs=200, data_dir=self.data_dir), top=4)
            if cmd in ("pp", "powerplay"):
                goal = rest[-1].lower() if rest and rest[-1].lower() in sim.PP_GOALS else None
                name = " ".join(rest[:-1] if goal else rest) or here or ""
                return self.powerplay({"system": name, "goal": goal})["text"]
            if cmd == "changes":
                return core.changes(self.data_dir)
            if cmd == "live":
                if rest and rest[0].lower() == "faction":
                    return live.format_presence(" ".join(rest[1:]), self.data_dir)
                if rest and rest[0].lower() == "power":
                    return live.format_power(" ".join(rest[1:]), self.data_dir)
                return live.format_status(self.data_dir)
            if cmd == "region":
                radius = 20.0
                if rest and re.fullmatch(r"\d+(\.\d+)?", rest[-1]):
                    radius = float(rest.pop())
                center = " ".join(rest) or here or camp.get("home_system")
                if not center:
                    return "Name a centre system."
                return core.format_region(core.region_scan(center, min(radius, 60.0),
                                                           camp.get("target_faction")))
            if cmd == "targets":
                return core.targets("list", "", self.data_dir)
            if cmd == "target" and rest and rest[0].lower() in ("add", "remove"):
                return core.targets(rest[0].lower(), " ".join(rest[1:]), self.data_dir)
            if cmd == "next":
                n = core.next_target(here, self.data_dir)
                return f"Next target: {n}." if n else "No target systems saved."
            if cmd == "goal":
                if rest and rest[0].lower() == "start" and len(rest) >= 3 and rest[1].isdigit():
                    return core.set_goal(rest[2].lower(), int(rest[1]), "", "", self.data_dir)
                if rest and rest[0].lower() == "stop":
                    return self.goal({"action": "stop"})["note"]
                return core.goal_status(self.data_dir)
            if cmd == "campaign":
                head = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in camp.items() if isinstance(v, str) and v)
                return f"Campaign: {head or 'not set'}. Targets: {', '.join(camp.get('targets', [])) or 'none'}."
            if cmd == "plans":
                if rest and rest[0].lower() == "auto" and len(rest) > 1:
                    return tplans.set_auto(rest[1].lower() in ("on", "yes", "true"), self.data_dir)
                return tplans.plans_text(self.data_dir, arg or None)
            if cmd == "missions":
                return tmissions.board_text(self.data_dir, limit=10)
            if cmd == "active":
                return tactive.board_text(self.data_dir, limit=10)
            if cmd == "review":
                return tplans.run_review(self.data_dir, arg or None)
            if cmd == "squadron":
                return sync.status(self.data_dir)
            if cmd == "learnings":
                return sim.learnings(self.data_dir)
            if cmd == "playbook":
                return core.playbook(arg or None)
        except Exception as e:
            return f"That failed: {e}"
        if self.send_to_covas:
            return "Unknown local command. Type /help, or leave out the / to ask the assistant."
        return "COVAS:NEXT is not connected, so only local commands work here. Type /help."


def _browser_candidates() -> list[str]:
    out = []
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = os.path.join(base, rel)
            if os.path.isfile(p):
                out.append(p)
    for name in ("msedge", "google-chrome", "chromium", "chrome"):
        p = shutil.which(name)
        if p:
            out.append(p)
    return out


# ---------------------------------------------------------------- server ---

def _make_handler(dash: Dashboard):
    class Handler(BaseHTTPRequestHandler):
        server_version = "EDTerritory"
        sys_version = ""

        def log_message(self, *args) -> None:  # keep COVAS:NEXT's log quiet
            pass

        # ------------------------------------------------------ helpers ---

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{dash.port}", f"localhost:{dash.port}") or dash.phone.host_ok(host)

        def _local(self) -> bool:
            """The request came from a browser on this PC, not through phone access."""
            host = (self.headers.get("Host") or "").lower()
            return host in (f"127.0.0.1:{dash.port}", f"localhost:{dash.port}") and not self.headers.get("X-ED-Phone")

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            return (origin is None or origin.lower() in (f"http://127.0.0.1:{dash.port}", f"http://localhost:{dash.port}")
                    or dash.phone.origin_ok(origin.lower()))

        def _auth(self) -> bool:
            given = self.headers.get("X-ED-Key") or ""
            return hmac.compare_digest(given.encode(), dash.token.encode())

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict | None:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if n < 0 or n > MAX_BODY:
                return None
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return None
            try:
                v = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError):
                return None
            return v if isinstance(v, dict) else None

        def _guard(self) -> bool:
            if not self._host_ok() or not self._origin_ok():
                self._send(403, b"forbidden", "text/plain")
                return False
            return True

        # ----------------------------------------------------- methods ---

        def do_GET(self) -> None:
            if not self._guard():
                return
            url = urllib.parse.urlsplit(self.path)
            if url.path in STATIC:
                name, ctype = STATIC[url.path]
                try:
                    with open(os.path.join(STATIC_DIR, name), "rb") as fh:
                        body = fh.read()
                except OSError:
                    self._send(404, b"missing", "text/plain")
                    return
                self._send(200, body, ctype, {"Content-Security-Policy": CSP})
                return
            if not url.path.startswith("/api/"):
                self._send(404, b"not found", "text/plain")
                return
            if not self._auth():
                self._json({"error": "bad key"}, 401)
                return
            q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            if url.path == "/api/map/snapshot" and not q.get("since"):
                try:  # the full set comes prebuilt from the cache
                    self._send(200, dash.map_cache.full(), "application/json; charset=utf-8")
                except Exception as e:
                    self._json({"error": str(e)[:300]}, 500)
                return
            try:
                self._json(self._get(url.path, q))
            except Exception as e:
                self._json({"error": str(e)[:300]}, 500)

        def do_POST(self) -> None:
            if not self._guard():
                return
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/phone/claim":   # the one call without the key: a phone trading the PC's code for it
                body = self._body()
                self._json(dash.phone.claim(str((body or {}).get("code") or "")[:12], dash.token))
                return
            if not self._auth():
                self._json({"error": "bad key"}, 401)
                return
            if path == "/api/phone/talk":
                self._json(self._talk())
                return
            body = self._body()
            if body is None:
                self._json({"error": "bad request"}, 400)
                return
            try:
                self._json(self._post(path, body))
            except Exception as e:
                self._json({"error": str(e)[:300]}, 500)

        def _talk(self) -> dict:
            """Hold-to-talk on the phone: one recorded line, turned into text here like the PC microphone's."""
            if not dash.ears:
                return {"error": "Talking runs in the EDICT app."}
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not (ctype.startswith("audio/") or ctype == "video/mp4"):
                return {"error": "bad request"}
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return {"error": "bad request"}
            if n <= 0 or n > tphone.MAX_AUDIO:
                return {"error": "That recording is too long."}
            raw = self.rfile.read(n)
            try:
                audio = tphone.decode_audio(raw)
            except Exception as e:  # noqa: BLE001
                return {"error": f"could not read the recording: {type(e).__name__}"}
            if len(audio) < 16000 * 0.35:
                return {"error": "Too short. Hold the button while you speak."}
            dash.ears.feed(audio[: 16000 * 15])
            return {"ok": True}

        def do_OPTIONS(self) -> None:  # no CORS for anyone
            self._send(403, b"forbidden", "text/plain")

        # ------------------------------------------------------ routes ---

        def _get(self, path: str, q: dict) -> Any:
            if path == "/api/commands":
                return {"groups": command_groups(bool(dash.send_to_covas))}
            if path == "/api/overview":
                return dash.overview()
            if path == "/api/comms":
                return {"lines": dash.comms.since(int(_num(q.get("after"), 0, 1e12, 0)))}
            if path == "/api/log":
                return {"rows": dash.work_log(int(_num(q.get("limit"), 1, 1000, 200)))}
            if path == "/api/system":
                return dash.system(_clean(q.get("name"), 60))
            if path == "/api/live/alerts":
                here = tmap.current_route().get("here") or {}
                hp = (here["x"], here["y"], here["z"]) if here.get("x") is not None else None
                alerts = live.recent_alerts(dash.data_dir, hours=_num(q.get("hours"), 1, 720, 72), limit=100)
                return {"alerts": live.place_alerts(alerts, dash.data_dir, hp), "here": here.get("name"),
                        "stats": live.stats(dash.data_dir)}
            if path == "/api/live/faction":
                return {"rows": live.presence(_clean(q.get("name")), dash.data_dir, limit=100)}
            if path == "/api/live/power":
                return {"rows": live.power_systems(_clean(q.get("name")), dash.data_dir, limit=100)}
            if path == "/api/live/region":
                return {"rows": live.region(_clean(q.get("name"), 60), _num(q.get("radius"), 1, 60, 20), dash.data_dir)}
            if path == "/api/squadron":
                return dash.squadron()
            if path == "/api/map/snapshot":
                return tmap.snapshot(dash.data_dir, since=_clean(q.get("since"), 20), epoch=_clean(q.get("epoch"), 40))
            if path == "/api/map/system":
                return tmap.system_detail(_clean(q.get("name"), 64), dash.data_dir) or {"error": "Unknown system."}
            if path == "/api/map/faction":
                return tmap.faction_presence(_clean(q.get("name")), dash.data_dir)
            if path == "/api/map/power":
                return tmap.power_summary(_clean(q.get("name")), dash.data_dir) or {"error": "unknown power"}
            if path == "/api/map/history":
                return tmap.control_history(dash.data_dir, q.get("days", 90))
            if path == "/api/map/bookmarks":
                return {"bookmarks": tmap.load_bookmarks(dash.data_dir),
                        "squad": tmap.squad_bookmarks(dash.data_dir, refresh=q.get("refresh") == "1")}
            if path == "/api/map/team":
                return {"team": tmap.team_positions(dash.data_dir)}
            if path == "/api/map/recs":
                return tmap.recommendations(dash.data_dir)
            if path == "/api/map/region/system":
                import ed_territory_region as tregion
                return tregion.detail(q.get("name") or "", dash.data_dir)
            if path == "/api/map/region":
                import ed_territory_region as tregion
                return tregion.plan({k: q.get(k) for k in ("center", "radius", "claim", "ls", "refresh")}, dash.data_dir)
            if path == "/api/trip":
                return dash.trips.status(_clean(q.get("cmdr"), 40) or None) if dash.trips else {"trip": None}
            if path == "/api/routes":
                return dash.routes.status(_clean(q.get("cmdr"), 40) or None)
            if path == "/api/sysinfo":
                return tsysinfo.info(_clean(q.get("name"), 64), dash.data_dir, dash.routes)
            if path == "/api/sysview":
                return tsysview.view(_clean(q.get("name"), 64), dash.data_dir, fresh=q.get("fresh") == "1")
            if path == "/api/map/route":
                return dict(tmap.current_route(), covas=bool(dash.send_to_covas))
            if path == "/api/missions":
                return tmissions.board(dash.data_dir)
            if path == "/api/pilot/map":
                return tpilot.system_map(dash.data_dir)
            if path == "/api/pilot/live":
                try:
                    since = max(0, int(q.get("since") or 0))
                except ValueError:
                    since = 0
                return tsense.shared().snapshot(_clean(q.get("cmdr"), 40) or None, since=since)
            # Game state core (stand-alone plan, Step 1): trackers, stations and danger history from state.db.
            if path == "/api/setup":
                import ed_territory_setup as tsetup
                import ed_territory_act as tact
                return tsetup.status(dash, dash.app_mode, tact._load_settings())
            if path == "/api/game/strip":
                return tsense.shared().strip(_clean(q.get("cmdr"), 40) or None)
            if path == "/api/game/state":
                secs = [x for x in (_clean(q.get("sections"), 200) or "").split(",") if x] or None
                return tsense.shared().game(_clean(q.get("cmdr"), 40) or None, secs)
            if path == "/api/game/stations":
                store = tsense.shared().core.store
                return {"stations": store.stations(_clean(q.get("q"), 60) or "", int(_num(q.get("limit"), 1, 500, 50)))
                        if store else []}
            # Voice (stand-alone plan, Step 5): only in the stand-alone app; COVAS:NEXT has its own.
            if path == "/api/voice":
                return dash.voice.status() if dash.voice else {
                    "available": False, "text": "Voice runs in the EDICT app (not inside COVAS:NEXT or EDMC)."}
            if path == "/api/link":
                return self._local() and dash.link.status() or {"error": "Pairing is done on the PC."}
            if path == "/api/phone":
                return dict(dash.phone.status(dash.port, check=q.get("check") == "1"), here=self._local(),
                            talk=bool(dash.ears))
            if path == "/api/listen":
                return dash.ears.status() if dash.ears else {
                    "available": False, "text": "Listening runs in the EDICT app (not inside COVAS:NEXT or EDMC)."}
            # Control boards (stand-alone plan, Step 2): one action list, gated by the live Status.json.
            if path == "/api/controls":
                return tsense.shared().controls().boards(_clean(q.get("cmdr"), 40) or None)
            if path == "/api/controls/binds":
                return tsense.shared().controls().check()
            if path == "/api/uikeys":
                return tsense.shared().controls().ui_keys()
            if path == "/api/game/danger":
                store = tsense.shared().core.store
                return {"danger": store.danger(_clean(q.get("cmdr"), 40) or None, _clean(q.get("system"), 64) or None,
                                               int(_num(q.get("limit"), 1, 1000, 100))) if store else []}
            if path == "/api/pilot":
                return tpilot.status(dash.data_dir)
            if path == "/api/pilot/settings":
                return tpad.status()
            if path == "/api/bodies/goto":
                return tbodies.goto(dash.data_dir, _clean(q.get("name"), 80))
            if path == "/api/bodies/tour":
                if q.get("next") == "1":
                    return tbodies.tour_next(dash.data_dir)
                tg = _clean(q.get("targets"), 400) or "landable"
                if tg.lower() not in ("landable", "planets", "stars", "all"):
                    tg = [x.strip() for x in tg.split(",") if x.strip()][:40]
                return tbodies.tour(dash.data_dir, _clean(q.get("system"), 64) or None, tg)
            if path == "/api/bodies":
                return tbodies.report(dash.data_dir, _clean(q.get("system"), 64) or None)
            if path == "/api/builds":
                return tactive.builds(data_dir=dash.data_dir)
            if path == "/api/shop":
                import ed_territory_shop as tshop
                return tshop.board(_clean(q.get("what"), 10), _clean(q.get("near"), 10), dash.data_dir)
            if path == "/api/active":
                return tactive.board(dash.data_dir, markets=q.get("markets") != "0")
            if path == "/api/market/best":
                return tmarket.best(dash.data_dir, refresh=q.get("refresh") == "1")
            if path == "/api/market/station":
                return tmarket.station(_num(q.get("id"), 1, 1e13, 0), _clean(q.get("system"), 64),
                                       _clean(q.get("station"), 80), dash.data_dir)
            if path == "/api/find":
                return tmarket.find(_clean(q.get("q"), 60), _clean(q.get("kind"), 10))
            if path == "/api/market/stations":
                return tmarket.search_stations(_clean(q.get("q"), 60), dash.data_dir, places=q.get("places") == "1")
            if path == "/api/market/system":
                return tmarket.system_markets(_clean(q.get("system"), 64), _clean(q.get("body"), 80),
                                              _clean(q.get("sector"), 64), dash.data_dir)
            if path == "/api/market/commodities":
                return {"rows": tmarket.commodities(dash.data_dir) + tmarket.materials(dash.data_dir),
                        "carriers": tmarket.carriers(dash.data_dir)}
            if path == "/api/market/material":
                try:
                    have = (tsense.shared().game(None, ["materials"]).get("sections") or {}).get("materials", {}).get("items")
                except Exception:
                    have = None
                return tmarket.material(_clean(q.get("key"), 80), dash.data_dir, have)
            if path == "/api/market/commodity":
                return tmarket.commodity(_clean(q.get("key"), 60), dash.data_dir, _clean(q.get("near"), 64) or None)
            if path == "/api/map/saferoute":
                pw = _clean(q.get("powers"), 10) or "rivals"
                fac = q.get("factions") not in ("0", "false")
                troute.warm(dash.data_dir)
                return {"jump_ship": troute.ship_jump_range(), "note": troute.NOTE,
                        "avoid": troute.enemies(dash.data_dir, pw, fac),
                        "standing": troute.standing_summary(dash.data_dir, pw, fac)}
            if path == "/api/map/colors":
                return tmap.colors(dash.data_dir)
            if path == "/api/map/seed":
                return dash.seeder.status()
            if path == "/api/pp_learning":
                return dash.pp_learning()
            if path == "/api/learnings":
                return {"text": sim.learnings(dash.data_dir), "model": sim.load_model(dash.data_dir),
                        "outcomes": sim.outcome_record(dash.data_dir)}
            if path == "/api/report":
                return {"text": core.last_report(dash.data_dir) or ""}
            if path == "/api/plans":
                return dash.plans()
            if path == "/api/playbook":
                return {"text": core.playbook(_clean(q.get("topic"), 40) or None)}
            return {"error": "unknown"}

        def _post(self, path: str, body: dict) -> Any:
            if path == "/api/pilot/settings":
                return tpad.set_pad_turning(bool(body.get("pad_turning")))
            if path == "/api/pilot/live/settings":
                return tsense.set_training(bool(body.get("training")),
                                           _num(body.get("fps"), 0.2, 10, 2) if body.get("fps") is not None else None,
                                           _num(body.get("gb"), 0.5, 200, 5) if body.get("gb") is not None else None)
            if path == "/api/pilot/vision":
                if not isinstance(body.get("on"), bool):
                    return {"error": "on must be true or false"}
                return tsense.shared().set_vision(body["on"])
            if path.startswith("/api/pilot/") and path.split("/")[3] in ("mode", "rule", "order", "decision", "look", "goal"):
                sens = tsense.shared()
                pilot = sens.pilot
                if not pilot:
                    return {"error": "the pilot is not running"}
                try:
                    if path == "/api/pilot/rule":
                        return pilot.set_rule(_clean(body.get("rule"), 40), bool(body.get("on")))
                    cmdr = _clean(body.get("cmdr"), 40)
                    if path == "/api/pilot/mode":
                        focus = body.get("may_focus")
                        return pilot.set_mode(cmdr, _clean(body.get("mode"), 12), None if focus is None else bool(focus))
                    if path == "/api/pilot/decision":
                        return pilot.decide(cmdr, str(body.get("choice") or ""), str(body.get("why") or ""))
                    if path == "/api/pilot/look":
                        return sens.look(cmdr)
                    if path in ("/api/pilot/goal", "/api/pilot/goal/stop"):
                        if sens.agent is None:
                            import ed_territory_agent as tagent
                            import ed_territory_act as tact
                            sens.agent = tagent.Runner(sens, f"http://127.0.0.1:{dash.port}", dash.token, tact._load_settings)
                        if path == "/api/pilot/goal/stop":
                            return {"goal": sens.agent.stop(cmdr)}
                        if pilot.mode(cmdr) != "fly":   # a goal flies: starting one is the player switching to fly
                            pilot.set_mode(cmdr, "fly")
                        started = sens.agent.start(cmdr, str(body.get("goal") or ""))
                        sens.set_vision(True)   # a goal sees the game through the video
                        return {"goal": started}
                    args = body.get("args") if isinstance(body.get("args"), dict) else {}
                    args = {str(k)[:20]: (v[:600] if isinstance(v, str) else v)
                            for k, v in list(args.items())[:6] if isinstance(v, (int, float, str))}
                    return pilot.order(cmdr, _clean(body.get("order"), 20), args)
                except ValueError as e:
                    return {"error": str(e)}
            if path == "/api/setup":
                import ed_territory_setup as tsetup
                import ed_territory_pad as tpad
                return tsetup.action(dash, dash.app_mode, body if isinstance(body, dict) else {},
                                     tpad.get_settings, tpad._save_settings)
            if path == "/api/ai/advise":
                # The advisor AI's read-only commands (ed_territory_ai_mcp.py): no comms lines, nothing changed.
                import ed_territory_ai_mcp as taimcp
                text = " ".join(str(body.get("text") or "").split())[:200]
                if not taimcp.read_only(text):
                    return {"error": "not an advisor command"}
                return {"text": dash.run_local(text)[:12000]}
            if path == "/api/target":
                # Lock a station, body or beacon in this system from the left panel's Navigation list (Controls tab).
                name = _clean(body.get("target"), 80)
                if not name:
                    return {"ok": False, "text": "No target named."}
                sens = tsense.shared()
                pick = sens._pick(_clean(body.get("cmdr"), 40) or None)
                if not pick or not sens.window_of(pick):
                    return {"ok": False, "text": "No game window found: start the game first."}
                return sens.targeter().lock(pick, name, dash.who(body))
            if path == "/api/plot":
                # A typed name, from the Controls tab or Claude's pilot: typed into the game's search box only,
                # never sent to COVAS:NEXT, so any name the keyboard can type is fine (the plotter checks that).
                return dash._plot(_clean(body.get("system"), 64), _clean(body.get("cmdr"), 40) or None,
                                  dash.who(body), fallback=False)
            if path in ("/api/voice", "/api/voice/say", "/api/voice/stop"):
                if not dash.voice:
                    return {"error": "Voice runs in the EDICT app."}
                if path == "/api/voice/stop":
                    dash.voice.stop()
                    return {"ok": True}
                if path == "/api/voice/say":
                    return {"ok": dash.voice.say(_clean(body.get("text"), 400) or "")}
                dash.voice.save(body if isinstance(body, dict) else {})
                return dash.voice.status()
            if path == "/api/builds":
                if not re.fullmatch(r"-?\d{1,20}", str(body.get("id"))):
                    return {"error": "bad request"}
                return tactive.hide_build(body["id"], bool(body.get("hide")), dash.data_dir)
            if path == "/api/link":
                return dash.link_action(body) if self._local() else {"error": "Pairing is done on the PC."}
            if path == "/api/phone":
                action = _clean(body.get("action"), 10)
                if action == "code":
                    return dash.phone.new_code()
                if not self._local():
                    return {"error": "Phone access is switched on and off on the PC."}
                if action == "on":
                    return dash.phone.turn_on(dash.port)
                if action == "off":
                    return dash.phone.turn_off(dash.port)
                return {"error": "bad request"}
            if path in ("/api/listen", "/api/listen/learn"):
                if not dash.ears:
                    return {"error": "Listening runs in the EDICT app."}
                if path == "/api/listen/learn":
                    return dash.ears.learn()
                return dash.ears.save(body if isinstance(body, dict) else {})
            if path == "/api/controls/press":
                try:
                    return tsense.shared().controls().press(_clean(body.get("cmdr"), 40) or None,
                                                            _clean(body.get("action"), 40),
                                                            dash.who(body))
                except ValueError as e:
                    return {"error": str(e)}
            if path == "/api/command":
                return dash.command(str(body.get("text") or ""), instant=body.get("instant") is True)
            if path == "/api/campaign":
                return dash.save_campaign(body)
            if path == "/api/targets":
                return dash.set_targets(body)
            if path == "/api/goal":
                return dash.goal(body)
            if path == "/api/squadron":
                return dash.squadron_action(body)
            if path == "/api/log":
                return dash.log_work(body)
            if path == "/api/simulate":
                return dash.simulate(body)
            if path == "/api/powerplay":
                return dash.powerplay(body)
            if path == "/api/pp_learning":
                return dash.pp_learning(body)
            if path == "/api/plans":
                return dash.plans_action(body)
            if path == "/api/update":
                return dash.update_action(body)
            if path == "/api/changes":
                return {"text": core.changes(dash.data_dir)}
            if path == "/api/map/plot":
                return dash.map_plot(body)
            if path == "/api/active/plot":
                return dash.active_plot(body)
            if path == "/api/market/sell_at":
                return tmarket.set_sell_at(body, dash.data_dir)
            if path == "/api/market/radius":
                return tmarket.set_radius(body.get("ly"), dash.data_dir)
            if path == "/api/market/carriers":
                return tmarket.set_carriers(body.get("on") is True, dash.data_dir)
            if path == "/api/market/compare":
                side = lambda v: v if isinstance(v, dict) else {}
                return tmarket.compare(side(body.get("a")), side(body.get("b")), dash.data_dir)
            if path == "/api/map/color":
                return dash.map_color(body)
            if path == "/api/trip":
                return dash.trip_action(body)
            if path == "/api/routes":
                return dash.routes_action(body)
            if path == "/api/map/saferoute":
                return troute.plan(body.get("system"), dash.data_dir, body.get("powers"),
                                   body.get("factions") is not False, body.get("jump"))
            if path == "/api/map/ask":
                return dash.map_ask(body)
            if path == "/api/map/bookmarks":
                if isinstance(body, dict) and body.get("action") in ("share", "unshare"):
                    return tmap.squad_action(body, dash.data_dir)
                return tmap.bookmark_action(body, dash.data_dir)
            if path == "/api/map/seed":
                return dash.map_seed(body)
            return {"error": "unknown"}

    return Handler
