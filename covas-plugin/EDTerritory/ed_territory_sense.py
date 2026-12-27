"""Live sensors for the pilot: one always-running picture of every commander the game is writing for.

Step 1 of the live pilot (2026-12-12). Read-only: it sends no keys and changes no game file.

  journals   every journal written in the last few hours is tailed line by line and filed under its
             commander (the Commander or LoadGame event), so two games on one PC never mix
  status     Status.json is read whenever it changes (checked 5 times a second). Both games write the same
             file, so each reading is given to the commander whose balance matches, else to the commander
             whose journal moved last, and says which rule it used
  state      per commander: where, ship, fuel and its rate, flags, hull, route, last jump, scans, alerts
  alerts     conditions a reflex would act on later (fuel draining, overheating, hardpoints out with a jump
             ahead or during a charge, hardpoints redeploying, interdiction, danger, low fuel for the next jump,
             hull low). Each start and end is an event
  events     one numbered feed (journal events that matter, alerts, status changes) for since= polling
  video      ed_territory_vision.py, started here under a Python with numpy and OpenCV, watches every Elite
             window (also behind other windows) and reads the HUD; each window is matched to its commander by the
             first journal written after the game started. When an alert starts, or the compass cannot be found
             in flight, it is asked to save the last seconds it holds in memory to record/<cmdr>/frames/
  game state ed_territory_state.py: each journal line gets its companion file merged in (NavRoute, Market,
             Cargo and the rest), then updates the commander's trackers, which are saved in state.db with the
             station database and the danger history (stand-alone plan, Step 1)
  record     every status reading and event, as JSON lines, in %LOCALAPPDATA%/EDPilot/record/<cmdr>/<day>.jsonl
             (capped at 50 MB a day), for replay and learning

The dashboard starts one Sensor and serves it at /api/pilot/live. From a shell:
  python ed_territory_sense.py                 print the state of every commander once
  python ed_territory_sense.py --watch 60      print events and alerts as they happen for 60 s
  python ed_territory_sense.py --cmdr "Jameson" --watch 0     one commander, until Ctrl+C
"""
from __future__ import annotations

import calendar
import collections
import glob
import json
import os
import re
import sys
import threading
import time
from typing import Any

# Status.json Flags (bit, name) and Flags2 (Odyssey) from the Frontier journal manual.
FLAGS = [(0, "docked"), (1, "landed"), (2, "gear_down"), (3, "shields_up"), (4, "supercruise"),
         (5, "flight_assist_off"), (6, "hardpoints_out"), (7, "in_wing"), (8, "lights_on"),
         (9, "cargo_scoop_out"), (10, "silent_running"), (11, "scooping_fuel"), (12, "srv_handbrake"),
         (13, "srv_turret_view"), (14, "srv_turret_retracted"), (15, "srv_drive_assist"),
         (16, "mass_locked"), (17, "fsd_charging"), (18, "fsd_cooldown"), (19, "low_fuel"), (20, "overheating"),
         (21, "has_lat_long"), (22, "in_danger"), (23, "interdicted"), (24, "in_main_ship"), (25, "in_fighter"),
         (26, "in_srv"), (27, "analysis_mode"), (28, "night_vision"), (30, "fsd_jump")]
# Flags2 (Odyssey). Kept in their own list so nothing that reads the ship flags above changes meaning.
FLAGS2 = [(0, "on_foot"), (1, "in_taxi"), (2, "in_multicrew"), (3, "on_foot_in_station"), (4, "on_foot_on_planet"),
          (5, "aim_down_sight"), (6, "low_oxygen"), (7, "low_health"), (8, "cold"), (9, "hot"), (10, "very_cold"),
          (11, "very_hot"), (12, "glide_mode"), (13, "on_foot_in_hangar"), (14, "on_foot_social_space"),
          (15, "on_foot_exterior"), (16, "breathable_atmosphere"), (17, "telepresence_multicrew"),
          (18, "physical_multicrew"), (19, "fsd_hyperdrive_charging")]
GUI = {0: "cockpit", 1: "galactic power", 2: "left panel", 3: "comms panel", 4: "role panel",
       5: "station services", 6: "galaxy map", 7: "system map", 8: "orrery", 9: "FSS", 10: "SAA", 11: "codex"}

# Journal events kept in the feed (the rest only update the state).
FEED = {"Location", "FSDJump", "StartJump", "SupercruiseEntry", "SupercruiseExit", "SupercruiseDestinationDrop",
        "Docked", "Undocked", "DockingGranted", "DockingDenied", "DockingTimeout", "Touchdown", "Liftoff",
        "FuelScoop", "RefuelAll", "RefuelPartial", "ReservoirReplenished", "HeatWarning", "HeatDamage",
        "HullDamage", "ShieldState", "Interdicted", "EscapeInterdiction", "Interdiction", "UnderAttack",
        "ShipTargeted", "Died", "Resurrect", "FSSDiscoveryScan", "FSSAllBodiesFound", "Scan",
        "MultiSellExplorationData", "SellExplorationData", "RebootRepair", "Repair", "RepairAll",
        "MissionAccepted", "MissionCompleted", "MarketBuy", "MarketSell", "ShipyardSwap", "Loadout",
        "LoadGame", "Shutdown", "NavRoute", "NavRouteClear", "FSDTarget", "ApproachBody", "LeaveBody",
        "ApproachSettlement", "CargoTransfer", "LaunchFighter", "Bounty", "CommitCrime", "JetConeBoost",
        "Music"}
MUSIC_KEEP = {"Combat_Dogfight", "Combat_Unknown", "Interdiction", "DockingComputer", "Starport", "MainMenu",
              "Exploration", "Supercruise", "GalaxyMap", "SystemMap"}

JOURNAL_HOURS = 8          # journals written within this many hours are tailed
MAX_FILES = 8
MAX_LINE = 200_000
FEED_LEN = 600
RECORD_CAP = 50_000_000
FRAMES_CAP = 50_000_000   # alert pictures per commander per day (66 sets came to 42 MB in six hours)


def journal_dir() -> str:
    return os.environ.get("ED_JOURNAL_DIR") or os.path.join(
        os.path.expanduser("~"), "Saved Games", "Frontier Developments", "Elite Dangerous")


def record_dir() -> str:
    base = os.environ.get("ED_PILOT_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "EDPilot")
    return os.path.join(base, "record")


def _flags(n: int) -> list[str]:
    return [name for bit, name in FLAGS if n & (1 << bit)]


def _flags2(n: int) -> list[str]:
    return [name for bit, name in FLAGS2 if n & (1 << bit)]


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]", "_", name)[:60] or "unknown"


ASSIST_MIN_HEALTH = 0.2   # under this an assist malfunctions; a module revived by Reboot/Repair sits far below it


def module_state(mods: list, key: str) -> str:
    """none (not fitted), off (fitted, powered off), broken (0%), damaged (under ASSIST_MIN_HEALTH) or ok."""
    found = [m for m in mods if key in str(m.get("Item", "")).lower()]
    if not found:
        return "none"
    best = "none"
    order = ["none", "off", "broken", "damaged", "ok"]
    for m in found:
        h = float(m.get("Health", 1) if m.get("Health") is not None else 1)
        s = ("off" if m.get("On") is False else "broken" if h <= 0.001
             else "damaged" if h < ASSIST_MIN_HEALTH else "ok")
        if order.index(s) > order.index(best):
            best = s
    return best


# What pirates say on the npc channel while they line up an interdiction or attack, from every journal on this PC
# (12-2026). Lines they say after giving up ("Another empty cargo hold") and traders answering police scans are left out.
PIRATE_LINE = re.compile(
    r"tasty cargo|in your hold|big haul|next target|submit\b|rumour was right|pick your bones|choose death|"
    r"carrying anything|what you are carrying|i see all|i have you now|what are you hauling|in your cargo hold|"
    r"you're mine now|prepare yourself|treats do you carry|boil you up|what you have|now you die|"
    r"what we have here|something that i want|coming for you|time to die|no chance now", re.I)


class Commander:
    """Everything known about one commander, from their journal and the Status readings given to them."""

    def __init__(self, name: str):
        self.name = name
        self.fid: str | None = None
        self.journal: str | None = None
        self.journal_seen = 0.0          # wall time of the last journal line read
        self.status_seen = 0.0           # wall time of the last Status reading given to this commander
        self.balance: int | None = None
        self.ship: dict[str, Any] = {}
        self.where: dict[str, Any] = {}
        self.status: dict[str, Any] = {}
        self.flags: list[str] = []
        self.flags2: list[str] = []
        self.fuel_hist: collections.deque = collections.deque(maxlen=400)   # (t, fuel_main, flags int)
        self.reservoir_hits: collections.deque = collections.deque(maxlen=50)
        self.res_hist: collections.deque = collections.deque(maxlen=60)     # (t, reservoir t, flags int)
        self.burn_seen: tuple[float, float] = (0.0, 0.0)                     # (t, t/s) of the last overcharge burn
        self.last_jump: dict[str, Any] = {}
        self.hull: float | None = None
        self.shields_up: bool | None = None
        self.target: dict[str, Any] = {}
        self.scans: dict[str, Any] = {}
        self.music = ""
        self.alerts: dict[str, dict] = {}
        self.under_attack_t = 0.0
        self.interdicted_t = 0.0
        self.pirate: dict[str, Any] = {}      # last pirate threat heard on the npc channel: t, who, text
        self.hp_since = 0.0                                                 # when the hardpoints last came out
        self.hp_deploys: collections.deque = collections.deque(maxlen=50)   # times they came out with no threat
        self.dead = False
        self.shut = False                     # the game wrote Shutdown; cleared by the next LoadGame
        self.vision: dict[str, Any] = {}      # this commander's game window, from the vision process
        self.vision_pid: int | None = None

    # -------------------------------------------------------------- journal ---
    def journal_event(self, e: dict, now: float) -> None:
        ev = e.get("event")
        t = _event_time(e, now)
        # Lines read as they are written count from now. Old lines (read at start-up, when every commander's
        # journal is read at once) count from when they were written, so the commander who played last is
        # still picked after a restart, not whichever journal happened to be read last.
        self.journal_seen = max(self.journal_seen, now if now - t < 10 else t)
        now = t   # timed facts use when it happened, not when it was read
        if ev == "LoadGame":
            self.balance = e.get("Credits", self.balance)
            self.ship.update({"type": e.get("Ship_Localised") or e.get("Ship"), "name": e.get("ShipName"),
                              "ident": e.get("ShipIdent"), "tank_t": e.get("FuelCapacity")})
            if e.get("FuelLevel") is not None:
                self._fuel(now, float(e["FuelLevel"]), None)
            self.dead = False
            self.shut = False
        elif ev == "Shutdown":
            self.shut = True
        elif ev == "Loadout":
            mods = [m for m in e.get("Modules") or [] if isinstance(m, dict)]
            items = {str(m.get("Item", "")).lower(): m for m in mods}
            fsd = next((str(m.get("Item", "")).lower() for m in mods if m.get("Slot") == "FrameShiftDrive"), "")
            health = {m.get("Slot"): round(float(m.get("Health", 1)), 3) for m in mods if m.get("Health") is not None}
            sca = module_state(mods, "supercruiseassist")
            dc = module_state(mods, "dockingcomputer")
            scoop = module_state(mods, "fuelscoop")
            self.ship.update({
                "sca_state": sca, "docking_computer_state": dc, "fuel_scoop_state": scoop,
                "docking_computer_kind": ("advanced" if any("dockingcomputer_advanced" in k for k in items)
                                          else "standard" if dc != "none" else "none"),
                "type": e.get("Ship"), "name": e.get("ShipName"), "ident": e.get("ShipIdent"),
                "jump_ly": round(float(e.get("MaxJumpRange") or 0), 2),
                "tank_t": (e.get("FuelCapacity") or {}).get("Main"), "reservoir_cap_t": (e.get("FuelCapacity") or {}).get("Reserve"),
                "cargo_cap_t": e.get("CargoCapacity"), "rebuy": e.get("Rebuy"),
                "fsd": fsd, "overcharge_fsd": "overcharge" in fsd,
                # an assist counts only when it is on and healthy enough to work; at 0% it is fitted but does nothing
                "fuel_scoop": scoop in ("ok", "damaged"),   # a revived scoop still scoops (Calili, 2026-12-13)
                "supercruise_assist": sca == "ok",
                "docking_computer": (("advanced" if any("dockingcomputer_advanced" in k for k in items) else "standard")
                                     if dc == "ok" else "none"),
                "module_health_low": {k: v for k, v in health.items() if v < 0.8},
            })
            if e.get("HullHealth") is not None:
                self.hull = float(e["HullHealth"])
        elif ev in ("RebootRepair", "RepairAll"):
            # Reboot/Repair brings 0% modules back at minimal health (still unreliable); a station repair fixes all
            new = "damaged" if ev == "RebootRepair" else "ok"
            for k in ("sca_state", "docking_computer_state", "fuel_scoop_state"):
                if self.ship.get(k) in (("broken",) if ev == "RebootRepair" else ("broken", "damaged")):
                    self.ship[k] = new
            self.ship["supercruise_assist"] = self.ship.get("sca_state") == "ok"
            self.ship["fuel_scoop"] = self.ship.get("fuel_scoop_state") in ("ok", "damaged")
            self.ship["docking_computer"] = (self.ship.get("docking_computer_kind", "none")
                                             if self.ship.get("docking_computer_state") == "ok" else "none")
        elif ev in ("Location", "FSDJump", "CarrierJump"):
            self.where = {"system": e.get("StarSystem"), "address": e.get("SystemAddress"), "body": e.get("Body"),
                          "body_type": e.get("BodyType"), "station": e.get("StationName") if e.get("Docked") else None,
                          "docked": bool(e.get("Docked")), "pos": e.get("StarPos"), "since": e.get("timestamp")}
            if ev == "FSDJump":
                self.last_jump = {"system": e.get("StarSystem"), "ly": e.get("JumpDist"), "fuel_used_t": e.get("FuelUsed"),
                                  "time": e.get("timestamp"), "_t": now}
                if e.get("FuelLevel") is not None:
                    self._fuel(now, float(e["FuelLevel"]), None)
                self.scans = {}
            self.target.pop("next_star", None)
            if (self.target.get("route_next") or {}).get("system") == e.get("StarSystem"):
                self.target.pop("route_next", None)   # arrived: the old FSDTarget is this system
        elif ev == "StartJump" and e.get("JumpType") == "Hyperspace":
            self.target["next_star"] = {"system": e.get("StarSystem"), "class": e.get("StarClass")}
        elif ev == "Docked":
            self.where.update({"docked": True, "station": e.get("StationName"), "station_type": e.get("StationType"),
                               "services": e.get("StationServices")})
        elif ev == "Undocked":
            self.where.update({"docked": False, "station": None})
        elif ev in ("SupercruiseExit", "ApproachBody"):
            self.where["body"] = e.get("Body") or self.where.get("body")
        elif ev == "FuelScoop" and e.get("Total") is not None:
            self._fuel(now, float(e["Total"]), 1 << 11)   # marks the window as scooping
        elif ev in ("RefuelAll", "RefuelPartial"):
            pass   # Status.json carries the new level
        elif ev == "ReservoirReplenished":
            self.reservoir_hits.append(now)
            self._fuel(now, float(e.get("FuelMain") or 0), None)
        elif ev == "HullDamage" and not e.get("Fighter"):
            self.hull = float(e.get("Health") or 0)
        elif ev == "ShieldState":
            self.shields_up = bool(e.get("ShieldsUp"))
        elif ev in ("Interdicted", "EscapeInterdiction"):
            self.interdicted_t = now
        elif ev == "UnderAttack":
            self.under_attack_t = now
        elif ev == "ReceiveText" and e.get("Channel") == "npc":
            # Pirates announce themselves before they pull: on 12-11 every interdiction of one commander came
            # 7 to 140 s after lines like these from a named ship (lescud and Jalisack followed him for an hour).
            who = e.get("From_Localised") or e.get("From") or ""
            msg = str(e.get("Message_Localised") or e.get("Message") or "")
            if (who and "authority" not in who.lower() and "security" not in who.lower()
                    and PIRATE_LINE.search(msg)):
                self.pirate = {"t": now, "who": who, "text": msg}
        elif ev in ("NavRouteClear", "Resurrect", "LoadGame"):
            # A lost ship clears the route, and a new session only re-sends FSDTarget once the player targets
            # something: until then the last FSDTarget is not proof that a route exists.
            self.target.pop("route_next", None)
        elif ev == "FSDTarget":
            self.target["route_next"] = {"system": e.get("Name"), "class": e.get("StarClass"),
                                         "jumps_left": e.get("RemainingJumpsInRoute")}
        elif ev == "FSSDiscoveryScan":
            self.scans.update({"bodies": e.get("BodyCount"), "non_bodies": e.get("NonBodyCount"), "honked": True})
        elif ev == "FSSAllBodiesFound":
            self.scans["all_found"] = True
        elif ev == "Scan":
            self.scans["scanned"] = self.scans.get("scanned", 0) + 1
        elif ev == "Died":
            self.dead = True
        elif ev == "Resurrect":
            self.dead = False
        elif ev == "Music":
            self.music = e.get("MusicTrack") or ""

    # --------------------------------------------------------------- status ---
    def status_reading(self, st: dict, now: float, trust_balance: bool = True) -> None:
        self.status_seen = now
        fl = int(st.get("Flags") or 0)
        self.flags = _flags(fl)
        self.flags2 = _flags2(int(st.get("Flags2") or 0))
        if "hardpoints_out" in self.flags:
            if not self.hp_since:
                self.hp_since = now
                if not self._threat(now) and not self._scanners_only():
                    self.hp_deploys.append(now)   # out with nothing to fight: something deployed them
        else:
            self.hp_since = 0.0
        if "in_main_ship" in self.flags:   # the live flag beats an old ShieldState line in the journal
            self.shields_up = "shields_up" in self.flags
        # Only a reading matched by its balance may move the balance: a guessed one could belong to the other
        # game, and copying its balance here would make every later reading of that game match this commander.
        if st.get("Balance") is not None and trust_balance:
            self.balance = st["Balance"]
        fuel = st.get("Fuel") if isinstance(st.get("Fuel"), dict) else {}
        dest = st.get("Destination") if isinstance(st.get("Destination"), dict) else None
        self.status = {
            "time": st.get("timestamp"), "screen": GUI.get(st.get("GuiFocus"), st.get("GuiFocus")),
            "fuel_t": fuel.get("FuelMain"), "reservoir_t": fuel.get("FuelReservoir"), "cargo_t": st.get("Cargo"),
            "pips": [p / 2 for p in st["Pips"]] if isinstance(st.get("Pips"), list) else None,
            "fire_group": st.get("FireGroup"), "legal": st.get("LegalState"),
            "destination": ({"name": dest.get("Name_Localised") or dest.get("Name"), "body": dest.get("Body"),
                             "system": dest.get("System")} if dest else None),
            "lat": st.get("Latitude"), "lon": st.get("Longitude"), "alt_m": st.get("Altitude"),
            "heading": st.get("Heading"), "near_body": st.get("BodyName"),
        }
        if fuel.get("FuelMain") is not None:
            self._fuel(now, float(fuel["FuelMain"]), fl)
        if fuel.get("FuelReservoir") is not None:
            r = float(fuel["FuelReservoir"])
            if not self.res_hist or self.res_hist[-1][1] != r:
                self.res_hist.append((now, r, fl if fl is not None else -1))

    def _fuel(self, now: float, main: float, fl: int | None) -> None:
        self.fuel_hist.append((now, main, fl if fl is not None else -1))

    # -------------------------------------------------------------- derived ---
    def fuel_rate(self, window: float = 30.0) -> float | None:
        """Main tank change in tonnes per minute over the window, None when a jump or scoop is in it."""
        now = time.time()
        pts = [p for p in self.fuel_hist if now - p[0] <= window]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 8:
            return None
        jumped = self.last_jump.get("_t", 0) and now - self.last_jump["_t"] < window
        if jumped or any(p[2] >= 0 and p[2] & ((1 << 11) | (1 << 30) | (1 << 17)) for p in pts):
            return None
        return round((pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0]) * 60.0, 3)

    def overcharge_burn(self, now: float | None = None) -> float | None:
        """Reservoir burn in t/s when it has fallen faster than 0.1 t/s over the last 3 readings in a row
        (Supercruise Overcharge burns about 0.24 t/s; normal supercruise about 0.001 t/s). Refills (the
        reservoir jumping up) end a run, so a normal 1.08 t refill step never counts."""
        now = now or time.time()
        pts = [p for p in self.res_hist if now - p[0] <= 20]
        if len(pts) < 4:
            return None
        run = []
        for a, b in zip(pts, pts[1:]):
            dt = b[0] - a[0]
            rate = (a[1] - b[1]) / dt if dt > 0 else 0.0
            run = run + [rate] if rate > 0.1 and dt < 8 else []
        if len(run) >= 3 and now - pts[-1][0] < 10:
            return round(sum(run[-3:]) / 3, 3)
        return None

    def _threat(self, now: float) -> bool:
        return now - self.under_attack_t < 20 or now - self.interdicted_t < 60

    def _scanners_only(self) -> bool:
        """Hardpoints out in supercruise in analysis mode are the scanners (the discovery scan deploys them), and
        the game puts them away by itself when a jump charge starts: 21 jumps on 12-13 had them out after
        every arrival, for up to 5 minutes, and none was blocked. Never a problem, so never an alert."""
        f = set(self.flags)
        return "supercruise" in f and "analysis_mode" in f

    def conditions(self) -> dict[str, str]:
        """Alert name -> one line, for every condition true now."""
        now = time.time()
        f = set(self.flags)
        out: dict[str, str] = {}
        live = now - self.status_seen < 30
        # A single 1.08 t reservoir refill drops the main tank in one step and is normal, so the main-tank
        # rule needs 3 t/min over a full minute; the reservoir rate catches overcharge within seconds.
        rate = self.fuel_rate(window=60.0)
        hits = [t for t in self.reservoir_hits if now - t < 60]
        burn = self.overcharge_burn(now)
        if burn is not None:
            self.burn_seen = (now, burn)
        elif now - self.burn_seen[0] < 12:   # one burst refills the reservoir mid-way: keep it one alert
            burn = self.burn_seen[1]
        if burn is not None or (rate is not None and rate < -3.0) or len(hits) >= 4:
            why = (f"reservoir burning {burn:.2f} t/s" if burn is not None
                   else f"main tank falling {-rate:.2f} t/min" if rate is not None and rate < -3.0
                   else f"{len(hits)} reservoir refills in 60 s")
            out["fuel_draining"] = f"fuel draining: {why} with no jump or scoop" + (
                " (overcharge drive: boost in supercruise?)" if self.ship.get("overcharge_fsd") else "")
        if live and "overheating" in f:
            out["overheating"] = "overheating: heat over 100%"
        # Only while the drive is charging: in supercruise analysis mode the flag stays on harmlessly.
        if live and "hardpoints_out" in f and "fsd_charging" in f:
            out["hardpoints_block_fsd"] = "hardpoints out during a frame shift charge"
        # Deployed hardpoints cancel a supercruise charge at once, so the charging flag never shows with them out
        # (12-12: about 20 charges cancelled in normal space, weapons out for minutes, no charge seen). Warn
        # before the charge instead: out for 5 s with a route target or destination set and nothing to fight. Not
        # in supercruise in analysis mode: those are the scanners, which the game retracts itself.
        held = now - self.hp_since if self.hp_since else 0.0
        ahead = bool((self.target or {}).get("route_next") or self.status.get("destination"))
        if (live and "hardpoints_out" in f and held >= 5 and ahead and "fsd_charging" not in f
                and not ({"docked", "landed"} & f) and not self._threat(now) and not self._scanners_only()):
            out["hardpoints_block_jump"] = (f"hardpoints out {int(held)} s with a jump or destination ahead and no "
                                            f"threat: retract them, they cancel the frame shift drive")
        recent = [t for t in self.hp_deploys if now - t < 600]
        if len(recent) >= 3:
            out["hardpoints_redeploying"] = (f"hardpoints came out {len(recent)} times in 10 min with no threat: "
                                             f"something else is deploying them (COVAS fire presses?)")
        if live and "interdicted" in f:
            out["interdicted"] = "being interdicted"
        if live and "in_danger" in f:
            out["in_danger"] = "in danger"
        if now - self.under_attack_t < 20:
            out["under_attack"] = "under attack"
        if self.pirate and now - self.pirate["t"] < 300 and "docked" not in f:
            out["pirate_hunting"] = (f"pirate {self.pirate['who']} is hunting this ship: \"{self.pirate['text']}\" "
                                     f"(an interdiction followed within 5 minutes 15 times out of 16 on 12-11 and 12-12)")
        fuel = self.status.get("fuel_t")
        need = self.last_jump.get("fuel_used_t")
        if live and fuel is not None and need and "docked" not in f and fuel < float(need) * 1.15:
            out["fuel_low_for_jump"] = f"{fuel:.1f} t left, last jump used {float(need):.1f} t"
        elif live and "low_fuel" in f:
            out["fuel_low"] = "low fuel (game warning)"
        if live and fuel is not None and fuel <= 0 and "docked" not in f:
            out["fuel_empty"] = "main tank empty: reservoir only"
        if self.hull is not None and self.hull < 0.6 and not self.dead:
            out["hull_low"] = f"hull {self.hull:.0%}"
        if self.shields_up is False and live and "docked" not in f:
            out["shields_down"] = "shields down"
        return out

    def summary(self) -> dict:
        f = set(self.flags)
        f2 = set(self.flags2)
        state = ("game closed" if self.shut else "dead" if self.dead else "in taxi" if "in_taxi" in f2 else "on foot" if "on_foot" in f2
                 else "docked" if "docked" in f else "landed" if "landed" in f
                 else "jumping" if "fsd_jump" in f else "supercruise" if "supercruise" in f
                 else "normal space" if self.flags else "menu or unknown")
        now = time.time()
        return {
            "commander": self.name, "state": state, "flags": self.flags, "flags2": self.flags2, "music": self.music,
            "status_age_s": round(now - self.status_seen, 1) if self.status_seen else None,
            "journal_age_s": round(now - self.journal_seen, 1) if self.journal_seen else None,
            "balance": self.balance, "where": self.where, "ship": self.ship, "status": self.status,
            "fuel_rate_t_min": self.fuel_rate(), "hull": self.hull, "shields_up": self.shields_up,
            "last_jump": {k: v for k, v in self.last_jump.items() if not k.startswith("_")},
            "target": self.target, "scans": self.scans,
            "alerts": {k: v["text"] for k, v in self.alerts.items()},
            "hud": self.vision or None,
        }


class Vision:
    """The live video process (ed_territory_vision.py) seen from the sensor: starts it under a Python that has
    numpy and OpenCV, reads its state file, matches each game window to a commander, and asks it to save frames."""

    def __init__(self):
        self.proc = None
        self.error = ""
        self.python: list[str] | None = None
        self.state: dict = {}
        self.state_mtime = 0.0
        self.map: dict[int, str] = {}
        self.last_try = 0.0
        self.wanted = False   # only Start vision (or a goal) sets this; never saved, so the app always opens with it off
        self.journal_cmdr: dict[str, str | None] = {}
        self.asked: dict[tuple, float] = {}   # (cmdr, reason) -> when frames were last asked for
        self._frames_size: dict[str, tuple] = {}   # cmdr -> (day, counted at, bytes)

    def _dir(self) -> str:
        return os.path.join(os.path.dirname(record_dir()), "vision")

    def _find_python(self) -> list[str] | None:
        """sys.executable when it has numpy and cv2 (run from a shell), else Python 3.14 as the pad uses."""
        cands = []
        if os.path.basename(sys.executable).lower().startswith("python"):
            cands.append([sys.executable])
        try:
            import ed_territory_pad as tpad
            cands.append(tpad._python314())
        except Exception:
            cands.append(["py", "-3.14"])
        import subprocess
        for c in cands:
            try:
                r = subprocess.run(c + ["-c", "import numpy, cv2"], capture_output=True, text=True, timeout=40,
                                   env=_clean_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if r.returncode == 0:
                    return c
                self.error = "Python has no numpy or OpenCV: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:160]
            except (OSError, subprocess.SubprocessError) as e:
                self.error = f"could not run Python: {e}"[:200]
        return None

    def ensure(self, now: float) -> None:
        """Start the video process when it was asked for and is not running (checked every 30 s)."""
        alive = self.proc is not None and self.proc.poll() is None
        if not self.wanted:
            if alive:   # Stop was pressed while it was still starting
                self._ask_stop()
            return
        if alive:
            return
        if now - self.last_try < 30:
            return
        self.last_try = now
        if self.python is None:
            self.python = self._find_python()
            if self.python is None:
                return
        import subprocess
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ed_territory_vision.py")
        try:
            self.proc = subprocess.Popen(self.python + [script, "--parent", str(os.getpid())], env=_clean_env(),
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.error = ""
        except OSError as e:
            self.error = f"could not start: {e}"[:200]

    def start(self) -> None:
        """Start vision: the sensor's next tick starts the process."""
        self.error = ""
        self.last_try = 0.0
        self.wanted = True

    def _ask_stop(self) -> None:
        try:
            os.makedirs(self._dir(), exist_ok=True)
            open(os.path.join(self._dir(), "stop"), "w").close()
        except OSError:
            pass

    def stop(self, wait: float = 3.0) -> None:
        """Stop vision and keep it stopped. The process is ended if it does not leave by itself."""
        self.wanted = False
        self.error = ""
        self._ask_stop()
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.wait(wait)
        except Exception:   # still busy after the wait
            try:
                proc.kill()
                proc.wait(2)
            except Exception as e:
                self.error = f"could not stop: {e}"[:200]

    def read(self) -> bool:
        p = os.path.join(self._dir(), "state.json")
        try:
            m = os.path.getmtime(p)
            if m == self.state_mtime:
                return False
            with open(p, encoding="utf-8") as fh:
                self.state = json.load(fh)
            self.state_mtime = m
            return True
        except (OSError, ValueError):
            return False

    def _cmdr_of(self, path: str) -> str | None:
        if path not in self.journal_cmdr:
            name, lines = None, 0
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for _ in range(40):
                        ln = fh.readline()
                        if not ln:
                            break
                        lines += 1
                        if '"event":"Commander"' in ln or '"event":"LoadGame"' in ln:
                            e = json.loads(ln)
                            name = e.get("Name") or e.get("Commander")
                            break
            except (OSError, ValueError):
                pass
            if name is None and lines < 40:
                # Only a header so far: the game is still on its menus (it can sit there for minutes before the
                # player presses Continue). Look again next time instead of deciding there is no commander.
                return None
            self.journal_cmdr[path] = name
        return self.journal_cmdr[path]

    def match(self) -> dict[int, str]:
        """Each window's commander: the first journal the game wrote after it started (its name holds the local
        start time). Rewrites map.json for the video process when this changes."""
        out: dict[int, str] = {}
        journals = []
        for p in glob.glob(os.path.join(journal_dir(), "Journal.*.log")):
            mt = re.match(r"Journal\.(\d{4}-\d\d-\d\dT\d{6})\.\d+\.log$", os.path.basename(p))
            if mt:
                try:
                    journals.append((time.mktime(time.strptime(mt.group(1), "%Y-%m-%dT%H%M%S")), p))
                except (ValueError, OverflowError):
                    pass
        for w in self.state.get("windows") or []:
            st = w.get("started")
            if not st:
                continue
            after = sorted((t, p) for t, p in journals if t >= st - 120)
            for t, p in after[:3]:
                name = self._cmdr_of(p)
                if name:
                    out[int(w["pid"])] = name
                    break
        if out != self.map:
            self.map = out
            try:
                os.makedirs(self._dir(), exist_ok=True)
                tmp = os.path.join(self._dir(), "map.json.tmp")
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump({str(k): v for k, v in out.items()}, fh)
                os.replace(tmp, os.path.join(self._dir(), "map.json"))
            except OSError:
                pass
        return out

    def frames_today(self, cmdr: str, now: float) -> int:
        """Bytes of alert pictures saved today for this commander, recounted at most once a minute."""
        day = time.strftime("%Y%m%d", time.localtime(now))
        hit = self._frames_size.get(cmdr)
        if hit and hit[0] == day and now - hit[1] < 60:
            return hit[2]
        total = 0
        base = os.path.join(record_dir(), _safe(cmdr), "frames")
        try:
            for d in os.scandir(base):
                if d.is_dir() and d.name.startswith(day):
                    for f in os.scandir(d.path):
                        try:
                            total += f.stat().st_size
                        except OSError:
                            pass
        except OSError:
            pass
        self._frames_size[cmdr] = (day, now, total)
        return total

    def ask_frames(self, cmdr: str, pid: int, reason: str, now: float, every: float = 120.0) -> str | None:
        """Ask the video process to save the last seconds of this window. Returns the folder, or None when the
        same reason was asked for less than `every` seconds ago."""
        key = (cmdr, reason)
        if now - self.asked.get(key, 0) < every:
            return None
        if every > 0 and self.frames_today(cmdr, now) > FRAMES_CAP:   # an explicit look is never capped
            return None   # today's alert pictures are full; the event log carries on
        self.asked[key] = now
        folder = os.path.join(record_dir(), _safe(cmdr), "frames", time.strftime("%Y%m%d-%H%M%S") + "-" + _safe(reason).replace(" ", "_"))
        try:
            d = os.path.join(self._dir(), "requests")
            os.makedirs(d, exist_ok=True)
            tmp = os.path.join(d, f"{int(now * 1000)}-{pid}.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"pid": pid, "reason": reason, "folder": folder, "cmdr": cmdr}, fh)
            os.replace(tmp, tmp[:-4] + ".json")
        except OSError:
            return None
        return folder

    def info(self) -> dict:
        st = self.state
        age = round(time.time() - st["time"], 1) if st.get("time") else None
        running = bool(st.get("time")) and not st.get("stopped") and age is not None and age < 5
        return {"running": running and self.wanted, "wanted": self.wanted, "error": self.error, "age_s": age,
                "windows": [{"pid": w.get("pid"), "commander": self.map.get(int(w.get("pid") or 0)), "fps": w.get("fps"),
                             "client": w.get("client"), "error": w.get("error"), "buffer_s": w.get("buffer_s")}
                            for w in st.get("windows") or []],
                "training": st.get("training") or {"on": bool(_settings().get("vision_training"))}}


def _settings() -> dict:
    p = os.path.join(os.path.dirname(record_dir()), "settings.json")
    try:
        with open(p, encoding="utf-8") as fh:
            s = json.load(fh)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def set_training(on: bool, fps: float | None = None, gb: float | None = None) -> dict:
    """Switch training recording in settings.json (the file the pad setting uses too)."""
    p = os.path.join(os.path.dirname(record_dir()), "settings.json")
    s = _settings()
    s["vision_training"] = bool(on)
    if fps is not None:
        s["vision_training_fps"] = max(0.2, min(10.0, float(fps)))
    if gb is not None:
        s["vision_training_gb"] = max(0.5, min(200.0, float(gb)))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=1)
    for i in range(20):   # Windows refuses the swap while another process has the file open for a moment
        try:
            os.replace(tmp, p)
            break
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)
    return {"vision_training": s["vision_training"], "vision_training_fps": s.get("vision_training_fps", 2.0),
            "vision_training_gb": s.get("vision_training_gb", 5.0)}


def _clean_env() -> dict:
    """COVAS:NEXT's bundled Python sets variables that point a child Python at the wrong library."""
    return {k: v for k, v in os.environ.items()
            if not (k.upper().startswith(("PYTHON", "_MEI", "_PYI", "PYI_")) or k.upper() in ("TCL_LIBRARY", "TK_LIBRARY"))}


class Sensor:
    def __init__(self, interval: float = 0.2, record: bool = True, video: bool = True, act_on: bool = True,
                 state: bool = True):
        self.interval = interval
        self.record = record
        self.lock = threading.RLock()
        self.cmdrs: dict[str, Commander] = {}
        self.files: dict[str, dict] = {}          # path -> {offset, cmdr, partial}
        self.feed: collections.deque = collections.deque(maxlen=FEED_LEN)
        self.seq = 0
        self.status_mtime = 0.0
        self.status_who = {"commander": None, "how": None}
        self.thread: threading.Thread | None = None
        self.stop_flag = threading.Event()
        self._last_scan = 0.0
        self._rec_sizes: dict[str, int] = {}
        self.started = time.time()
        self.loaded = False              # True once every journal was read; before that the newest commander can change
        self.video = Vision() if video else None
        self._disengage: dict[str, bool] = {}
        self._hwnd: dict[str, int] = {}
        self._mapper = self.video or Vision()
        self._last_win = 0.0
        self.pilot = None
        self.agent = None                # ed_territory_agent.Runner, made by the dashboard
        self.on_journal: list = []       # callbacks (cmdr, event) for each NEW journal line (not the backlog)
        self.on_event: list = []         # callbacks (cmdr, kind, text, data) for each feed item; may run under
                                         # self.lock, so they must only queue work (the voice does)
        # Game state core: trackers per commander, saved in state.db. Without a store they still run in memory.
        import ed_territory_state as tstate
        self.state_error = ""
        store = None
        if state:
            try:
                store = tstate.Store()
            except Exception as e:   # a locked or broken state.db must not stop the sensor
                self.state_error = f"{type(e).__name__}: {e}"[:200]
        self.core = tstate.Core(store)
        if act_on:
            import ed_territory_act as act
            self.pilot = act.Pilot(self)

    # ------------------------------------------------------------ lifecycle ---
    def start(self) -> "Sensor":
        if self.thread and self.thread.is_alive():
            return self
        self.stop_flag.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="ed-pilot-sense")
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stop_flag.set()
        try:
            with self.lock:
                self.core.flush(force=True)
        except Exception:
            pass
        if self.agent:
            self.agent.stop_all()
        if self.pilot:
            for cmdr in list(getattr(self.pilot, "running", {}) or {}):
                try:
                    self.pilot.cancel(cmdr, "the sensor stopped")
                except Exception:
                    pass
        if self.video:
            self.video.stop()

    def _run(self) -> None:
        while not self.stop_flag.is_set():
            try:
                self.tick()
            except Exception as e:   # never let one bad read stop the sensor
                self._emit(None, "sensor_error", f"{type(e).__name__}: {e}", {})
            self.stop_flag.wait(self.interval)

    def tick(self) -> None:
        now = time.time()
        if now - self._last_scan > 2.0:
            self._scan_files(now)
            self._last_scan = now
        try:
            for path in list(self.files):
                self._tail(path, now)
            self._read_status(now)
        finally:
            self.loaded = True
        with self.lock:
            self.core.flush()
        self._check_alerts(now)
        if self.video:
            self._read_video(now)
        if now - self._last_win > 2.0:
            self._last_win = now
            self._update_windows()
        if self.pilot:
            try:
                self.pilot.tick(now)
            except Exception as e:
                self._emit(None, "sensor_error", f"pilot: {type(e).__name__}: {e}", {})

    # ---------------------------------------------------------------- video ---
    def _read_video(self, now: float) -> None:
        v = self.video
        v.ensure(now)
        if not v.wanted:   # off: no old readings may steer the pilot, and no frames may be asked for
            with self.lock:
                for c in self.cmdrs.values():
                    c.vision, c.vision_pid = {}, None
            return
        if not v.read():
            return
        pids = v.match()
        with self.lock:
            wins = {int(w.get("pid") or 0): w for w in v.state.get("windows") or []}
            for name, c in self.cmdrs.items():
                pid = next((p for p, n in pids.items() if n == name), None)
                c.vision_pid = pid
                w = wins.get(pid) if pid else None
                c.vision = ({"fps": w.get("fps"), "age_s": w.get("age_s"), "error": w.get("error"), "client": w.get("client"),
                             "buffer_s": w.get("buffer_s"), **(w.get("read") or {})} if w else {})
                if not w:
                    continue
                rd = w.get("read") or {}
                # The DISENGAGE prompt coming and going is worth a line in the feed.
                # It only exists in supercruise; elsewhere station lights fool the detector (103 flickers on 11 Dec).
                on = bool((rd.get("disengage") or {}).get("on")) and "supercruise" in c.flags
                if not on and isinstance(c.vision.get("disengage"), dict):
                    c.vision["disengage"] = {**c.vision["disengage"], "on": False}
                if on != self._disengage.get(name, False):
                    self._disengage[name] = on
                    self._emit(name, "hud", "DISENGAGE prompt showing" if on else "DISENGAGE prompt gone", {"disengage": on})
                # Something the readers cannot classify: in flight with a target, cockpit view, no compass dot.
                f = set(c.flags)
                flying = ({"supercruise"} & f or (c.flags and not {"docked", "landed", "fsd_jump"} & f)) \
                    and not {"in_srv", "in_fighter"} & f
                has_target = bool(c.status.get("destination") or (c.target or {}).get("route_next"))
                if (flying and has_target and c.status.get("screen") == "cockpit"
                        and float(rd.get("compass_missing_s") or 0) > 5):
                    folder = v.ask_frames(name, pid, "compass not found", now, every=300)
                    if folder:
                        self._emit(name, "snapshot", "compass dot not found for 5 s: frames saved", {"folder": folder})

    def _update_windows(self) -> None:
        """Which game window belongs to which commander: from the video process when it runs, else from a
        plain window search (no numpy needed), matched to journals the same way."""
        m = self._mapper
        info = m.info() if m is self.video else {"running": False}
        if not info.get("running"):
            try:
                import ed_territory_act as act
                m.state = {"windows": act.elite_windows(), "time": None}
            except Exception:
                return
        pids = m.match()
        hw = {int(w.get("pid") or 0): int(w.get("hwnd") or 0) for w in m.state.get("windows") or []}
        with self.lock:
            self._hwnd = {n: hw[p] for p, n in pids.items() if hw.get(p)}

    def set_vision(self, on: bool) -> dict:
        """The Pilot page's Start vision and Stop vision."""
        if not self.video:
            return {"error": "vision is not available here"}
        if on:
            self.video.start()
        else:
            self.video.stop()
        return {"video": self.video.info()}

    def window_of(self, cmdr: str) -> int | None:
        return self._hwnd.get(cmdr)

    def look(self, cmdr: str, timeout: float = 8.0) -> dict:
        """The newest frame of this commander's window, saved to disk by the video process, for an agent to see."""
        c = self.cmdrs.get(cmdr)
        if not self.video or not self.video.info().get("running"):
            return {"error": "the video is not running"}
        if not c or not c.vision_pid:
            return {"error": "no game window matched to this commander"}
        folder = self.video.ask_frames(cmdr, c.vision_pid, "look", time.time(), every=0)
        if not folder:
            return {"error": "could not ask the video process for a frame"}
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                names = os.listdir(folder)
            except OSError:
                names = []
            if "readings.json" in names:
                now_jpg = sorted(n for n in names if n.endswith("-now.jpg")) or sorted(n for n in names if n.endswith(".jpg"))
                if now_jpg:
                    try:
                        with open(os.path.join(folder, "readings.json"), encoding="utf-8") as fh:
                            rd = json.load(fh)
                    except (OSError, ValueError):
                        rd = None
                    return {"image": os.path.join(folder, now_jpg[-1]), "readings": rd}
            time.sleep(0.2)
        return {"error": f"no frame within {int(timeout)} s"}

    def _frames_for_alert(self, name: str, alert: str, now: float) -> None:
        c = self.cmdrs.get(name)
        if not (self.video and c and c.vision_pid):
            return
        folder = self.video.ask_frames(name, c.vision_pid, alert, now)
        if folder:
            self._emit(name, "snapshot", f"frames saved for {alert.replace('_', ' ')}", {"folder": folder, "alert": alert})

    # ------------------------------------------------------------- journals ---
    def _scan_files(self, now: float) -> None:
        paths = glob.glob(os.path.join(journal_dir(), "Journal.*.log"))
        fresh = [p for p in paths if now - os.path.getmtime(p) < JOURNAL_HOURS * 3600]
        fresh.sort(key=os.path.getmtime, reverse=True)
        keep = fresh[:MAX_FILES]
        # Oldest first, so a newer journal's events land last and win.
        for p in sorted(keep, key=os.path.getmtime):
            if p not in self.files:
                self.files[p] = {"offset": 0, "cmdr": None, "partial": "", "first": True}
        for p in list(self.files):
            if p not in keep:
                del self.files[p]
        self.files = dict(sorted(self.files.items(), key=lambda kv: os.path.getmtime(kv[0]) if os.path.exists(kv[0]) else 0))

    def _tail(self, path: str, now: float) -> None:
        info = self.files[path]
        try:
            size = os.path.getsize(path)
            if size < info["offset"]:
                info.update(offset=0, partial="")
            if size == info["offset"]:
                return
            with open(path, "rb") as fh:
                fh.seek(info["offset"])
                data = fh.read(min(size - info["offset"], 20_000_000))
            info["offset"] += len(data)
        except OSError:
            return
        text = info["partial"] + data.decode("utf-8", errors="replace")
        lines = text.split("\n")
        info["partial"] = lines.pop() if not text.endswith("\n") else ""
        if len(info["partial"]) > MAX_LINE:
            info["partial"] = ""
        first = info.pop("first", False)
        fresh: list[tuple[str, dict]] = []
        for ln in lines:
            ln = ln.strip()
            if not ln or len(ln) > MAX_LINE:
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            ev = e.get("event")
            if ev in tstate_companions():
                e = _merge(e, wait=not first)
            if ev in ("Commander", "LoadGame") and (e.get("Name") or e.get("Commander")):
                name = str(e.get("Name") or e.get("Commander"))
                info["cmdr"] = name
                with self.lock:
                    c = self.cmdrs.setdefault(name, Commander(name))
                    c.journal = os.path.basename(path)
                    c.fid = e.get("FID") or c.fid
            name = info.get("cmdr")
            if not name:
                continue
            with self.lock:
                c = self.cmdrs[name]
                c.journal_event(e, now)
                self.core.event(name, e)
                # Backlog read at start fills the state quietly; only new lines go to the feed.
                if not first and ev in FEED and (ev != "Music" or e.get("MusicTrack") in MUSIC_KEEP):
                    self._emit(name, "journal", _journal_line(e), {"event": ev, "raw": _trim(e)})
            if not first:
                fresh.append((name, e))
        for name, e in fresh:   # outside the lock: listeners may write files
            for cb in list(self.on_journal):
                try:
                    cb(name, e)
                except Exception as ex:
                    self._emit(name, "sensor_error", f"journal listener: {type(ex).__name__}: {ex}", {})

    # --------------------------------------------------------------- status ---
    def _read_status(self, now: float) -> None:
        p = os.path.join(journal_dir(), "Status.json")
        try:
            m = os.path.getmtime(p)
            if m == self.status_mtime:
                return
            with open(p, encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            return   # mid-write: the next tick reads it
        self.status_mtime = m
        if not isinstance(st, dict) or not st.get("timestamp"):
            return
        with self.lock:
            who, how = self._attribute(st, now)
            self.status_who = {"commander": who, "how": how}
            if not who:
                return
            c = self.cmdrs[who]
            before = set(c.flags) | {"2:" + x for x in c.flags2}
            screen = c.status.get("screen")
            c.status_reading(st, now, how.startswith("balance") or how == "only commander")
            self.core.status(who, st)
            if c.status.get("screen") != screen and screen is not None:
                self._emit(who, "screen", f"screen {c.status.get('screen')}", {"screen": c.status.get("screen")})
            after = set(c.flags) | {"2:" + x for x in c.flags2}
            changed = sorted(after - before), sorted(before - after)
            if changed[0] or changed[1]:
                on = [x.replace("2:", "") for x in changed[0]]
                off = [x.replace("2:", "") for x in changed[1]]
                txt = " ".join([f"+{x}" for x in on] + [f"-{x}" for x in off])
                self._emit(who, "flags", txt, {"on": on, "off": off})
            self._record(who, {"t": now, "kind": "status", "how": how, "status": st})

    def _attribute(self, st: dict, now: float) -> tuple[str | None, str]:
        if not self.cmdrs:
            return None, "no commander known yet"
        bal = st.get("Balance")
        if bal is not None:
            same = [n for n, c in self.cmdrs.items() if c.balance == bal]
            if len(same) == 1:
                return same[0], "balance"
            # A balance that just changed (a rebuy, a sale, a repair) matches nobody exactly. Two commanders'
            # balances are usually far apart, so the clearly nearest one is still a strong sign.
            near = sorted((abs(c.balance - bal), n) for n, c in self.cmdrs.items() if isinstance(c.balance, (int, float)))
            if near and (len(near) == 1 or near[1][0] > 10 * max(near[0][0], 1)):
                return near[0][1], "balance (nearest)"
        # The game that wrote Status.json usually wrote its journal in the same moment.
        recent = sorted(self.cmdrs.values(), key=lambda c: c.journal_seen, reverse=True)
        if recent and now - recent[0].journal_seen < 3:
            return recent[0].name, "journal moved with it"
        # Fuel close to one commander's last known level.
        fuel = (st.get("Fuel") or {}).get("FuelMain") if isinstance(st.get("Fuel"), dict) else None
        if fuel is not None:
            near = [(abs(c.fuel_hist[-1][1] - fuel), c.name) for c in self.cmdrs.values() if c.fuel_hist]
            near.sort()
            if near and near[0][0] < 0.5 and (len(near) == 1 or near[1][0] > 2):
                return near[0][1], "fuel level"
        if len(self.cmdrs) == 1:
            return next(iter(self.cmdrs)), "only commander"
        return recent[0].name, "newest journal (a guess)"

    # --------------------------------------------------------------- alerts ---
    def _check_alerts(self, now: float) -> None:
        with self.lock:
            for name, c in self.cmdrs.items():
                cond = c.conditions()
                for k, text in cond.items():
                    if k not in c.alerts:
                        c.alerts[k] = {"text": text, "since": now}
                        self._emit(name, "alert", text, {"alert": k, "on": True})
                        self._frames_for_alert(name, k, now)
                    else:
                        c.alerts[k]["text"] = text
                for k in [k for k in c.alerts if k not in cond]:
                    del c.alerts[k]
                    self._emit(name, "alert_end", k.replace("_", " ") + " cleared", {"alert": k, "on": False})

    # ----------------------------------------------------------------- feed ---
    def _emit(self, cmdr: str | None, kind: str, text: str, data: dict) -> None:
        with self.lock:
            self.seq += 1
            item = {"seq": self.seq, "t": time.time(), "cmdr": cmdr, "kind": kind, "text": text}
            item.update({k: v for k, v in data.items() if k != "raw"})
            self.feed.append(item)
        for cb in list(self.on_event):
            try:
                cb(cmdr, kind, text, data)
            except Exception:  # noqa: BLE001  a listener must never stop the sensor
                pass
        if cmdr:
            rec = dict(item)
            if "raw" in data:
                rec["raw"] = data["raw"]
            self._record(cmdr, rec)

    def _record(self, cmdr: str, obj: dict) -> None:
        if not self.record:
            return
        try:
            d = os.path.join(record_dir(), _safe(cmdr))
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, time.strftime("%Y-%m-%d") + ".jsonl")
            size = self._rec_sizes.get(p)
            if size is None:
                size = os.path.getsize(p) if os.path.exists(p) else 0
            if size > RECORD_CAP:
                return
            line = json.dumps(obj, separators=(",", ":"), default=str) + "\n"
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(line)
            self._rec_sizes[p] = size + len(line)
        except OSError:
            pass

    # ------------------------------------------------------------------ API ---
    def _pick(self, cmdr: str | None) -> str | None:
        names = sorted(self.cmdrs, key=lambda n: max(self.cmdrs[n].journal_seen, self.cmdrs[n].status_seen), reverse=True)
        return cmdr if cmdr in self.cmdrs else (names[0] if names else None)

    def game(self, cmdr: str | None = None, sections: list[str] | None = None) -> dict:
        """The game state core's sections for one commander (the newest by default)."""
        with self.lock:
            pick = self._pick(cmdr)
            if not pick:
                return {"commander": None, "sections": {}, "store_error": self.state_error}
            s = self.core.state(pick).get()
            keep = {k: v for k, v in s.items() if not sections or k in sections}
            return {"commander": pick, "commanders": sorted(self.cmdrs), "sections": json.loads(json.dumps(keep, default=str)),
                    "store": getattr(self.core.store, "path", None), "store_error": self.state_error}

    def controls(self):
        """The control boards (ed_territory_controls.Controls), made on first use."""
        if getattr(self, "_controls", None) is None:
            import ed_territory_controls as tcontrols
            self._controls = tcontrols.Controls(self)
        return self._controls

    def plotter(self, coords=None):
        """The galaxy map plotter (ed_territory_plot.Plotter), made on first use. coords(name) -> (x, y, z) or None
        sets how far a plot goes, for the map's flying time."""
        if getattr(self, "_plotter", None) is None:
            import ed_territory_plot as tplot
            self._plotter = tplot.Plotter(self, self.controls(), coords)
        elif coords is not None:
            self._plotter.coords = coords
        return self._plotter

    def targeter(self):
        """The in-system targeter (ed_territory_navread.Targeter: reads the left panel's Navigation list on screen,
        falls back to locking row by row), made on first use."""
        if getattr(self, "_targeter", None) is None:
            import ed_territory_navread as tnav
            self._targeter = tnav.Targeter(self, self.controls())
        return self._targeter

    def strip(self, cmdr: str | None = None) -> dict:
        """One line for the dashboard header: state, place, ship, fuel, cargo, route and alerts."""
        import ed_territory_state as tstate
        with self.lock:
            pick = self._pick(cmdr)
            if not pick:
                return {"commander": None}
            return tstate.strip(self.core.state(pick), self.cmdrs[pick].summary())

    def snapshot(self, cmdr: str | None = None, since: int = 0, limit: int = 120) -> dict:
        with self.lock:
            names = sorted(self.cmdrs, key=lambda n: max(self.cmdrs[n].journal_seen, self.cmdrs[n].status_seen), reverse=True)
            pick = cmdr if cmdr in self.cmdrs else (names[0] if names else None)
            feed = [x for x in self.feed if x["seq"] > since and (pick is None or x["cmdr"] in (pick, None))]
            return {
                "time": time.time(), "seq": self.seq, "running_s": round(time.time() - self.started),
                "commanders": [{"name": n, "state": self.cmdrs[n].summary()["state"],
                                "system": self.cmdrs[n].where.get("system"),
                                "ship": self.cmdrs[n].ship.get("name") or self.cmdrs[n].ship.get("type"),
                                "active_s": round(time.time() - max(self.cmdrs[n].journal_seen, self.cmdrs[n].status_seen), 1),
                                "alerts": len(self.cmdrs[n].alerts)} for n in names],
                "selected": pick, "status_from": self.status_who,
                "state": self.cmdrs[pick].summary() if pick else None,
                "events": feed[-limit:],
                "video": self.video.info() if self.video else {"running": False, "error": "off"},
                "pilot": self.pilot.info(pick) if (self.pilot and pick) else None,
            }


def tstate_companions() -> dict:
    import ed_territory_state as tstate
    return tstate.COMPANIONS


def _merge(e: dict, wait: bool) -> dict:
    import ed_territory_state as tstate
    return tstate.merge_companion(e, journal_dir(), wait=wait)


def _event_time(e: dict, default: float) -> float:
    ts = e.get("timestamp")
    try:
        return calendar.timegm(time.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return default


def _trim(e: dict) -> dict:
    """The event without its long lists, for the record."""
    out = {}
    for k, v in e.items():
        if isinstance(v, list) and len(v) > 20:
            out[k] = f"[{len(v)} items]"
        else:
            out[k] = v
    return out


def _journal_line(e: dict) -> str:
    ev = e.get("event")
    g = e.get
    if ev == "FSDJump":
        return f"arrived {g('StarSystem')}: {g('JumpDist', 0):.1f} ly, used {g('FuelUsed', 0):.2f} t, fuel {g('FuelLevel', 0):.1f} t"
    if ev == "StartJump":
        return f"jump to {g('StarSystem')} ({g('StarClass')})" if g("JumpType") == "Hyperspace" else "supercruise charge"
    if ev == "Docked":
        return f"docked at {g('StationName')}"
    if ev == "Undocked":
        return f"undocked from {g('StationName')}"
    if ev == "SupercruiseExit":
        return f"dropped at {g('Body')}"
    if ev == "SupercruiseEntry":
        return f"supercruise in {g('StarSystem')}"
    if ev == "FuelScoop":
        return f"scooped {g('Scooped', 0):.2f} t, tank {g('Total', 0):.1f} t"
    if ev == "ReservoirReplenished":
        return f"reservoir refilled, main tank {g('FuelMain', 0):.2f} t"
    if ev == "HullDamage":
        return f"hull {float(g('Health', 0)):.0%}"
    if ev == "Interdicted":
        return f"interdicted by {g('Interdictor')}" + (" (player)" if g("IsPlayer") else "")
    if ev == "EscapeInterdiction":
        return f"escaped interdiction by {g('Interdictor')}"
    if ev == "UnderAttack":
        return "under attack"
    if ev == "FSSDiscoveryScan":
        return f"discovery scan: {g('BodyCount')} bodies, {g('NonBodyCount')} other signals"
    if ev == "FSSAllBodiesFound":
        return f"all {g('Count')} bodies found in {g('SystemName')}"
    if ev == "Scan":
        return f"scanned {g('BodyName')}"
    if ev == "Music":
        return f"music {g('MusicTrack')}"
    if ev == "DockingGranted":
        return f"docking granted at {g('StationName')}, pad {g('LandingPad')}"
    if ev == "DockingDenied":
        return f"docking denied at {g('StationName')}: {g('Reason')}"
    if ev == "HeatWarning":
        return "heat warning"
    if ev == "ShieldState":
        return "shields up" if g("ShieldsUp") else "shields down"
    if ev == "Died":
        return "ship destroyed"
    if ev == "Resurrect":
        return f"rebuy: {g('Option')}, cost {g('Cost')}"
    if ev == "FSDTarget":
        return f"next jump {g('Name')} ({g('StarClass')}), {g('RemainingJumpsInRoute')} left"
    return str(ev)


# A dashboard and a shell can both ask for the same sensor.
_SENSOR: Sensor | None = None
_SENSOR_LOCK = threading.Lock()


def shared() -> Sensor:
    global _SENSOR
    with _SENSOR_LOCK:
        if _SENSOR is None:
            _SENSOR = Sensor().start()
        return _SENSOR


def running() -> Sensor | None:
    """The shared sensor if one was started, without starting one."""
    return _SENSOR


def stop_shared() -> None:
    """Stop the shared sensor (its reflexes, orders, goal sessions and video with it), so another process can own
    the game: two sensors would both act on the same alerts."""
    global _SENSOR
    with _SENSOR_LOCK:
        if _SENSOR is not None:
            _SENSOR.stop()
            _SENSOR = None


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Live sensors for the ED pilot (read-only)")
    ap.add_argument("--cmdr", default=None)
    ap.add_argument("--watch", type=float, default=None, help="print new events for this many seconds (0: until Ctrl+C)")
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--no-video", action="store_true", help="do not start the video process")
    a = ap.parse_args(argv)
    s = Sensor(record=not a.no_record, video=a.watch is not None and not a.no_video)
    s.tick()
    s.tick()
    time.sleep(0.3)
    s.tick()
    if a.watch is None:
        snap = s.snapshot(a.cmdr, since=10**12)
        if a.cmdr is None:
            snap["all"] = {n: c.summary() for n, c in s.cmdrs.items()}
            snap.pop("state", None)
        print(json.dumps(snap, indent=1, default=str))
        return 0
    s.start()
    seq = s.seq
    end = time.time() + a.watch if a.watch > 0 else float("inf")
    try:
        while time.time() < end:
            snap = s.snapshot(a.cmdr, since=seq)
            for e in snap["events"]:
                print(time.strftime("%H:%M:%S", time.localtime(e["t"])), e.get("cmdr") or "-", e["kind"], e["text"], flush=True)
            seq = snap["seq"]
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    s.stop()
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
