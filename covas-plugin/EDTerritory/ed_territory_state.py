"""Game state core: what the game has told us about each commander, kept in SQLite so it survives a restart.

Step 1 of the stand-alone plan (docs/STANDALONE-PLAN.md), 2026-12-13. Read-only: no keys, no game file changed.

The live sensor (ed_territory_sense.py) is the one journal tailer and Status.json watcher. For every journal line
it reads, it first merges the companion file the game wrote with it (merge_companion), then hands the event to
this commander's GameState. GameState keeps one section per subject:

  location     system, position, body, station, docked or landed, the system's allegiance, economy and powers
  ship         ship type, name, ident, jump range, fuel and cargo capacity, rebuy, modules (from Loadout)
  fuel         main tank, reservoir, capacity (Status.json and journal)
  cargo        hold contents (Cargo event, with Cargo.json merged)
  route        plotted route hops with positions and star classes (NavRoute.json), trimmed as you jump
  missions     active missions by id
  ranks        ranks and progress
  reputation   superpowers, and the factions met with your standing
  powerplay    pledged power, rank, merits
  materials    raw, manufactured and encoded materials
  engineers    engineer progress
  exploration  the current system: discovery scan, bodies scanned and mapped, signals
  target       the ship you have locked and what the scan showed
  market, outfitting, shipyard, modules, locker, backpack   the last companion file of each

Two tables sit beside the sections:
  stations     every station docked at: services, pads, economies, faction, distance, and docking denials
  danger       where UnderAttack, Interdicted, Interdiction (yours) and Died happened

From a shell:
  python ed_territory_state.py                     every section for the newest commander
  python ed_territory_state.py --stations Laconia  stations whose name or system contains the text
  python ed_territory_state.py --danger            danger history
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from typing import Any

# Journal event -> the companion file the game writes with it. The file holds the full lists the journal line
# leaves out (the journal's NavRoute and Market lines are bare).
COMPANIONS = {
    "NavRoute": "NavRoute.json", "NavRouteClear": "NavRoute.json", "Market": "Market.json",
    "Cargo": "Cargo.json", "ModuleInfo": "ModulesInfo.json", "Outfitting": "Outfitting.json",
    "Shipyard": "Shipyard.json", "ShipLocker": "ShipLocker.json", "Backpack": "Backpack.json",
    "FCMaterials": "FCMaterials.json",
}
COMPANION_TRIES = 3          # the file is usually written just before the journal line; wait a moment if not
COMPANION_WAIT = 0.05
MAX_COMPANION = 8_000_000    # bytes; Market.json at a big station is about 60 kB
SAVE_EVERY = 1.0             # seconds between saves of one commander's changed sections
DANGER_EVENTS = {"UnderAttack", "Interdicted", "Interdiction", "Died"}
SECTIONS = ("location", "ship", "fuel", "cargo", "route", "missions", "ranks", "reputation", "powerplay",
            "materials", "engineers", "exploration", "target", "market", "outfitting", "shipyard", "modules",
            "locker", "backpack")


def db_path() -> str:
    env = os.environ.get("ED_STATE_DB")
    if env:
        return env
    try:
        import ed_territory_live as live
        d = live.data_dir_default()
    except Exception:
        d = os.path.join(os.path.expanduser("~"), ".ed-territory")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "state.db")


# ------------------------------------------------------------ companion files ---

def merge_companion(e: dict, jdir: str, wait: bool = True) -> dict:
    """The event with its companion file's lists added, when the file was written for this same event (same
    timestamp). Keys the journal line already has are kept. `wait` (new lines only) allows a few short retries
    for a file not yet written; a backlog line never waits, since the file now holds a later event."""
    name = COMPANIONS.get(str(e.get("event")))
    if not name:
        return e
    p = os.path.join(jdir, name)
    for i in range(COMPANION_TRIES if wait else 1):
        try:
            if os.path.getsize(p) <= MAX_COMPANION:
                with open(p, encoding="utf-8") as fh:
                    f = json.load(fh)
                if isinstance(f, dict) and f.get("timestamp") == e.get("timestamp") and f.get("event") == e.get("event"):
                    out = dict(e)
                    for k, v in f.items():
                        out.setdefault(k, v)
                    out["_companion"] = name
                    return out
        except (OSError, ValueError):
            pass   # missing, or caught mid-write
        if wait and i < COMPANION_TRIES - 1:
            time.sleep(COMPANION_WAIT)
    return e


# ------------------------------------------------------------------- trackers ---

def _ship_label(key: Any) -> Any:
    """A readable ship name from the internal one when nothing better is known: panthermkii -> Panthermk II."""
    if not key:
        return key
    k = str(key)
    for a, b in (("mkiv", " Mk IV"), ("mkiii", " Mk III"), ("mkii", " Mk II"), ("mki", " Mk I")):
        if k.lower().endswith(a):
            return k[: -len(a)].replace("_", " ").title() + b
    return k.replace("_", " ").title()


def _loc(d: dict, *keys: str) -> Any:
    """The first localised name, else the plain one: _loc(e, 'Ship') reads Ship_Localised, then Ship."""
    for k in keys:
        v = d.get(k + "_Localised") or d.get(k)
        if v not in (None, ""):
            return v
    return None


class GameState:
    """Sections for one commander, updated from journal events and Status readings. `dirty` names the sections
    changed since the last save."""

    def __init__(self, name: str, saved: dict | None = None):
        self.name = name
        self.s: dict[str, Any] = {k: {} for k in SECTIONS}
        self.s["route"] = {"hops": []}
        self.s["missions"] = {"active": {}}
        for k, v in (saved or {}).items():
            if k in self.s and isinstance(v, dict):
                self.s[k] = v
        self.dirty: set[str] = set()
        self.saved_at = 0.0

    def get(self) -> dict:
        return self.s

    def _set(self, section: str, **kv: Any) -> None:
        sec = self.s[section]
        for k, v in kv.items():
            if sec.get(k) != v:
                sec[k] = v
                self.dirty.add(section)

    def _replace(self, section: str, value: dict) -> None:
        if self.s.get(section) != value:
            self.s[section] = value
            self.dirty.add(section)

    # --------------------------------------------------------------- status ---
    def status(self, st: dict) -> None:
        fuel = st.get("Fuel") if isinstance(st.get("Fuel"), dict) else {}
        if fuel.get("FuelMain") is not None:
            self._set("fuel", main_t=round(float(fuel["FuelMain"]), 2),
                      reservoir_t=round(float(fuel.get("FuelReservoir") or 0), 3))
        if st.get("Cargo") is not None:
            self._set("cargo", count=st.get("Cargo"))
        if st.get("LegalState"):
            self._set("location", legal=st.get("LegalState"))

    # -------------------------------------------------------------- journal ---
    def event(self, e: dict) -> None:
        ev = e.get("event")
        fn = getattr(self, "_ev_" + str(ev), None)
        if fn:
            fn(e)

    # where
    def _system_facts(self, e: dict) -> dict:
        fac = e.get("SystemFaction") if isinstance(e.get("SystemFaction"), dict) else {}
        return {
            "system": e.get("StarSystem"), "address": e.get("SystemAddress"), "pos": e.get("StarPos"),
            "allegiance": e.get("SystemAllegiance") or None, "economy": _loc(e, "SystemEconomy"),
            "government": _loc(e, "SystemGovernment"), "security": _loc(e, "SystemSecurity"),
            "population": e.get("Population"), "controlling_faction": fac.get("Name"),
            "faction_state": fac.get("FactionState"), "powers": e.get("Powers") or [],
            "controlling_power": e.get("ControllingPower"), "powerplay_state": e.get("PowerplayState"),
        }

    def _arrive(self, e: dict) -> None:
        loc = self._system_facts(e)
        loc.update({"body": e.get("Body"), "body_type": e.get("BodyType"), "docked": bool(e.get("Docked")),
                    "station": e.get("StationName") if e.get("Docked") else None,
                    "market_id": e.get("MarketID") if e.get("Docked") else None,
                    "landed": False, "since": e.get("timestamp"), "legal": self.s["location"].get("legal")})
        self._replace("location", loc)
        # faction standing from the system's faction list
        facs = e.get("Factions") if isinstance(e.get("Factions"), list) else []
        rep = dict(self.s["reputation"].get("factions") or {})
        for f in facs:
            if isinstance(f, dict) and f.get("Name") and f.get("MyReputation") is not None:
                rep[f["Name"]] = round(float(f["MyReputation"]), 1)
        if facs:
            self._set("reputation", factions=rep)
        # a new system starts a new exploration picture
        if self.s["exploration"].get("address") != e.get("SystemAddress"):
            self._replace("exploration", {"system": e.get("StarSystem"), "address": e.get("SystemAddress"),
                                          "bodies": {}, "honked": False})

    def _ev_Location(self, e: dict) -> None:
        self._arrive(e)

    def _ev_CarrierJump(self, e: dict) -> None:
        self._arrive(e)

    def _ev_FSDJump(self, e: dict) -> None:
        self._arrive(e)
        if e.get("FuelLevel") is not None:
            self._set("fuel", main_t=round(float(e["FuelLevel"]), 2))
        self._set("location", last_jump={"ly": e.get("JumpDist"), "fuel_used_t": e.get("FuelUsed"),
                                         "time": e.get("timestamp")})
        # trim the route up to the system reached
        hops = self.s["route"].get("hops") or []
        idx = next((i for i, h in enumerate(hops) if h.get("address") == e.get("SystemAddress")), None)
        if idx is not None:
            self._set("route", hops=hops[idx:])
        elif hops:
            self._set("route", hops=[])   # jumped off the plotted route
        if self.s["target"]:
            self._replace("target", {})   # a lock never survives a jump

    def _ev_Docked(self, e: dict) -> None:
        self._set("location", docked=True, station=e.get("StationName"), station_type=e.get("StationType"),
                  market_id=e.get("MarketID"), system=e.get("StarSystem") or self.s["location"].get("system"))

    def _ev_Undocked(self, e: dict) -> None:
        self._set("location", docked=False, station=None, market_id=None, station_type=None)

    def _ev_Touchdown(self, e: dict) -> None:
        self._set("location", landed=True, body=e.get("Body") or self.s["location"].get("body"),
                  lat=e.get("Latitude"), lon=e.get("Longitude"))

    def _ev_Liftoff(self, e: dict) -> None:
        self._set("location", landed=False)

    def _ev_SupercruiseEntry(self, e: dict) -> None:
        self._set("location", body=None, body_type=None, near_settlement=None)

    def _ev_SupercruiseExit(self, e: dict) -> None:
        self._set("location", body=e.get("Body"), body_type=e.get("BodyType"))

    def _ev_ApproachBody(self, e: dict) -> None:
        self._set("location", body=e.get("Body"), body_type="Planet")

    def _ev_LeaveBody(self, e: dict) -> None:
        self._set("location", near_settlement=None)

    def _ev_ApproachSettlement(self, e: dict) -> None:
        self._set("location", near_settlement=_loc(e, "Name"), body=e.get("BodyName") or self.s["location"].get("body"))

    # ship
    def _ev_LoadGame(self, e: dict) -> None:
        self._set("ship", type=_loc(e, "Ship"), name=e.get("ShipName") or None, ident=e.get("ShipIdent"),
                  ship_id=e.get("ShipID"), tank_t=e.get("FuelCapacity"))
        if e.get("FuelLevel") is not None:
            self._set("fuel", main_t=round(float(e["FuelLevel"]), 2), tank_t=e.get("FuelCapacity"))
        self._set("location", credits=e.get("Credits"), mode=e.get("GameMode"), odyssey=e.get("Odyssey"))

    def _ev_Loadout(self, e: dict) -> None:
        mods = [m for m in e.get("Modules") or [] if isinstance(m, dict)]
        cap = e.get("FuelCapacity") or {}
        prev = self.s["ship"]
        # Loadout gives only the internal name (panthermkii); LoadGame and ShipyardSwap give the readable one
        label = (prev.get("type") if prev.get("ship_id") == e.get("ShipID") and prev.get("type")
                 and str(prev.get("type")).lower() != str(e.get("Ship")).lower() else _ship_label(e.get("Ship")))
        self._replace("ship", {
            "type": label, "key": e.get("Ship"), "name": e.get("ShipName") or None, "ident": e.get("ShipIdent"), "ship_id": e.get("ShipID"),
            "jump_ly": round(float(e.get("MaxJumpRange") or 0), 2), "cargo_cap_t": e.get("CargoCapacity"),
            "tank_t": cap.get("Main"), "reservoir_cap_t": cap.get("Reserve"), "rebuy": e.get("Rebuy"),
            "hull_value": e.get("HullValue"), "modules_value": e.get("ModulesValue"), "unladen_t": e.get("UnladenMass"),
            "hull": e.get("HullHealth"),
            "modules": [{"slot": m.get("Slot"), "item": m.get("Item"), "on": m.get("On"), "health": m.get("Health"),
                         "priority": m.get("Priority"),
                         "engineering": ((m.get("Engineering") or {}).get("BlueprintName") if m.get("Engineering") else None)}
                        for m in mods],
            "since": e.get("timestamp"),
        })
        self._set("fuel", tank_t=cap.get("Main"), reservoir_cap_t=cap.get("Reserve"))

    def _ev_ShipyardSwap(self, e: dict) -> None:
        self._replace("ship", {"type": _loc(e, "ShipType"), "ship_id": e.get("ShipID"), "since": e.get("timestamp")})

    def _ev_ShipyardNew(self, e: dict) -> None:
        self._replace("ship", {"type": _loc(e, "ShipType"), "ship_id": e.get("NewShipID"), "since": e.get("timestamp")})

    def _ev_HullDamage(self, e: dict) -> None:
        if not e.get("Fighter") and e.get("PlayerPilot", True):
            self._set("ship", hull=round(float(e.get("Health") or 0), 3))

    def _ev_RepairAll(self, e: dict) -> None:
        self._set("ship", hull=1.0)

    def _ev_FuelScoop(self, e: dict) -> None:
        if e.get("Total") is not None:
            self._set("fuel", main_t=round(float(e["Total"]), 2))

    def _ev_RefuelAll(self, e: dict) -> None:
        tank = self.s["fuel"].get("tank_t")
        if tank:
            self._set("fuel", main_t=float(tank))

    # hold
    def _ev_Cargo(self, e: dict) -> None:
        if e.get("Vessel", "Ship") != "Ship":
            return   # the SRV's hold
        inv = e.get("Inventory")
        sec = {"count": e.get("Count", self.s["cargo"].get("count")), "since": e.get("timestamp")}
        if isinstance(inv, list):
            sec["items"] = [{"name": _loc(i, "Name"), "key": i.get("Name"), "count": i.get("Count"),
                             "stolen": bool(i.get("Stolen")), "mission": i.get("MissionID")}
                            for i in inv if isinstance(i, dict)]
        else:
            sec["items"] = self.s["cargo"].get("items") or []
        self._replace("cargo", sec)

    # route
    def _ev_NavRoute(self, e: dict) -> None:
        route = e.get("Route")
        if not isinstance(route, list):
            return   # bare journal line and no matching file: keep what we have
        self._replace("route", {"hops": [{"system": h.get("StarSystem"), "address": h.get("SystemAddress"),
                                           "pos": h.get("StarPos"), "star_class": h.get("StarClass")}
                                          for h in route if isinstance(h, dict)],
                                 "plotted": e.get("timestamp")})

    def _ev_NavRouteClear(self, e: dict) -> None:
        self._replace("route", {"hops": [], "cleared": e.get("timestamp")})

    def _ev_FSDTarget(self, e: dict) -> None:
        self._set("route", next_system=e.get("Name"), next_class=e.get("StarClass"),
                  jumps_left=e.get("RemainingJumpsInRoute"))

    # missions
    def _ev_Missions(self, e: dict) -> None:
        act = self.s["missions"].get("active") or {}
        ids = {str(m.get("MissionID")) for m in e.get("Active") or [] if isinstance(m, dict)}
        keep = {k: v for k, v in act.items() if k in ids}
        for m in e.get("Active") or []:
            if isinstance(m, dict) and str(m.get("MissionID")) not in keep:
                keep[str(m.get("MissionID"))] = {"name": m.get("Name"), "expires_s": m.get("Expires")}
        self._replace("missions", {"active": keep, "since": e.get("timestamp")})

    def _ev_MissionAccepted(self, e: dict) -> None:
        act = dict(self.s["missions"].get("active") or {})
        act[str(e.get("MissionID"))] = {
            "name": _loc(e, "LocalisedName", "Name"), "faction": e.get("Faction"), "expiry": e.get("Expiry"),
            "destination": e.get("DestinationSystem"), "station": e.get("DestinationStation"),
            "commodity": _loc(e, "Commodity"), "count": e.get("Count"), "target": e.get("Target"),
            "kill_count": e.get("KillCount"), "reward": e.get("Reward"), "influence": e.get("Influence"),
            "reputation": e.get("Reputation"), "wing": bool(e.get("Wing")), "accepted": e.get("timestamp"),
        }
        self._set("missions", active=act)

    def _mission_gone(self, e: dict) -> None:
        act = dict(self.s["missions"].get("active") or {})
        if act.pop(str(e.get("MissionID")), None) is not None:
            self._set("missions", active=act)

    _ev_MissionFailed = _ev_MissionAbandoned = _mission_gone   # MissionCompleted is below, with its rewards

    def _ev_MissionRedirected(self, e: dict) -> None:
        act = dict(self.s["missions"].get("active") or {})
        m = act.get(str(e.get("MissionID")))
        if m:
            act[str(e.get("MissionID"))] = dict(m, destination=e.get("NewDestinationSystem"),
                                                station=e.get("NewDestinationStation"), redirected=True)
            self._set("missions", active=act)

    # standing
    def _ev_Rank(self, e: dict) -> None:
        r = {k: v for k, v in e.items() if k not in ("timestamp", "event")}
        self._set("ranks", rank=r)

    def _ev_Progress(self, e: dict) -> None:
        self._set("ranks", progress={k: v for k, v in e.items() if k not in ("timestamp", "event")})

    def _ev_Promotion(self, e: dict) -> None:
        r = dict(self.s["ranks"].get("rank") or {})
        r.update({k: v for k, v in e.items() if k not in ("timestamp", "event")})
        self._set("ranks", rank=r)

    def _ev_Reputation(self, e: dict) -> None:
        self._set("reputation", superpowers={k: round(float(v), 1) for k, v in e.items()
                                             if k in ("Empire", "Federation", "Independent", "Alliance")})

    def _ev_Powerplay(self, e: dict) -> None:
        self._replace("powerplay", {"power": e.get("Power"), "rank": e.get("Rank"), "merits": e.get("Merits"),
                                    "pledged_s": e.get("TimePledged"), "since": e.get("timestamp")})

    def _ev_PowerplayJoin(self, e: dict) -> None:
        self._replace("powerplay", {"power": e.get("Power"), "rank": 1, "merits": 0, "since": e.get("timestamp")})

    def _ev_PowerplayLeave(self, e: dict) -> None:
        self._replace("powerplay", {"power": None, "left": e.get("Power"), "since": e.get("timestamp")})

    def _ev_PowerplayDefect(self, e: dict) -> None:
        self._replace("powerplay", {"power": e.get("ToPower"), "defected_from": e.get("FromPower"),
                                    "since": e.get("timestamp")})

    def _ev_PowerplayMerits(self, e: dict) -> None:
        self._set("powerplay", power=e.get("Power"), merits=e.get("TotalMerits"))

    def _ev_PowerplayRank(self, e: dict) -> None:
        self._set("powerplay", power=e.get("Power"), rank=e.get("Rank"))

    # materials
    def _mat_add(self, name: Any, cat: Any, n: Any, label: Any = None) -> None:
        if not name:
            return
        mats = dict(self.s["materials"].get("items") or {})
        key = str(name).lower()
        cur = dict(mats.get(key) or {"category": None, "count": 0})
        if cat:
            cur["category"] = str(cat).replace("$MICRORESOURCE_CATEGORY_", "").rstrip(";")
        if label:
            cur["label"] = label
        cur["count"] = max(0, int(cur.get("count") or 0) + int(n or 0))
        mats[key] = cur
        self._set("materials", items=mats)

    def _ev_Materials(self, e: dict) -> None:
        items = {}
        for cat in ("Raw", "Manufactured", "Encoded"):
            for m in e.get(cat) or []:
                if isinstance(m, dict) and m.get("Name"):
                    items[str(m["Name"]).lower()] = {"category": cat, "count": int(m.get("Count") or 0),
                                                     "label": m.get("Name_Localised")}
        self._replace("materials", {"items": items, "since": e.get("timestamp")})

    def _ev_MaterialCollected(self, e: dict) -> None:
        self._mat_add(e.get("Name"), e.get("Category"), e.get("Count"), e.get("Name_Localised"))

    def _ev_MaterialDiscarded(self, e: dict) -> None:
        self._mat_add(e.get("Name"), e.get("Category"), -int(e.get("Count") or 0))

    def _ev_MaterialTrade(self, e: dict) -> None:
        p, r = e.get("Paid") or {}, e.get("Received") or {}
        self._mat_add(p.get("Material"), p.get("Category"), -int(p.get("Quantity") or 0))
        self._mat_add(r.get("Material"), r.get("Category"), int(r.get("Quantity") or 0))

    def _ev_EngineerCraft(self, e: dict) -> None:
        for m in e.get("Ingredients") or []:
            if isinstance(m, dict):
                self._mat_add(m.get("Name"), None, -int(m.get("Count") or 0))

    def _ev_Synthesis(self, e: dict) -> None:
        for m in e.get("Materials") or []:
            if isinstance(m, dict):
                self._mat_add(m.get("Name"), None, -int(m.get("Count") or 0))

    def _ev_MissionCompleted(self, e: dict) -> None:   # ends the mission and adds its material rewards
        self._mission_gone(e)
        for m in e.get("MaterialsReward") or []:
            if isinstance(m, dict):
                self._mat_add(m.get("Name"), m.get("Category"), m.get("Count"), m.get("Name_Localised"))

    def _ev_EngineerProgress(self, e: dict) -> None:
        eng = dict(self.s["engineers"].get("by_name") or {})
        rows = e.get("Engineers") if isinstance(e.get("Engineers"), list) else [e]
        for r in rows:
            if isinstance(r, dict) and r.get("Engineer"):
                eng[r["Engineer"]] = {"progress": r.get("Progress"), "rank": r.get("Rank"),
                                      "rank_progress": r.get("RankProgress")}
        self._set("engineers", by_name=eng)

    # exploration of the current system
    def _ev_FSSDiscoveryScan(self, e: dict) -> None:
        self._set("exploration", honked=True, body_count=e.get("BodyCount"), non_bodies=e.get("NonBodyCount"),
                  progress=e.get("Progress"))

    def _ev_FSSAllBodiesFound(self, e: dict) -> None:
        self._set("exploration", all_found=True, body_count=e.get("Count") or self.s["exploration"].get("body_count"))

    def _body(self, name: Any) -> tuple[dict, dict] | None:
        if not name:
            return None
        bodies = dict(self.s["exploration"].get("bodies") or {})
        return bodies, dict(bodies.get(str(name)) or {})

    def _ev_Scan(self, e: dict) -> None:
        if e.get("SystemAddress") not in (None, self.s["exploration"].get("address")):
            return
        got = self._body(e.get("BodyName"))
        if not got:
            return
        bodies, b = got
        b.update({"id": e.get("BodyID"), "kind": e.get("PlanetClass") or e.get("StarType") or "belt cluster",
                  "star": bool(e.get("StarType")), "ls": round(float(e.get("DistanceFromArrivalLS") or 0), 1),
                  "landable": bool(e.get("Landable")), "terraform": e.get("TerraformState") or None,
                  "atmosphere": e.get("Atmosphere") or None, "first_discovery": e.get("WasDiscovered") is False,
                  "first_mapped": e.get("WasMapped") is False, "scan": e.get("ScanType")})
        bodies[str(e["BodyName"])] = b
        self._set("exploration", bodies=bodies)

    def _ev_SAAScanComplete(self, e: dict) -> None:
        got = self._body(e.get("BodyName"))
        if got:
            bodies, b = got
            b.update({"mapped": True, "efficient": int(e.get("ProbesUsed") or 99) <= int(e.get("EfficiencyTarget") or 0)})
            bodies[str(e["BodyName"])] = b
            self._set("exploration", bodies=bodies)

    def _signals(self, e: dict) -> None:
        got = self._body(e.get("BodyName"))
        if got:
            bodies, b = got
            b["signals"] = {str(_loc(s, "Type")): s.get("Count") for s in e.get("Signals") or [] if isinstance(s, dict)}
            if e.get("Genuses"):
                b["genuses"] = [_loc(g, "Genus") for g in e["Genuses"] if isinstance(g, dict)]
            bodies[str(e["BodyName"])] = b
            self._set("exploration", bodies=bodies)

    _ev_FSSBodySignals = _ev_SAASignalsFound = _signals

    # combat target
    def _ev_ShipTargeted(self, e: dict) -> None:
        if not e.get("TargetLocked"):
            self._replace("target", {})
            return
        t = dict(self.s["target"])
        t.update({k: v for k, v in {
            "ship": _loc(e, "Ship"), "pilot": _loc(e, "PilotName"), "rank": e.get("PilotRank"),
            "legal": e.get("LegalStatus"), "bounty": e.get("Bounty"), "faction": e.get("Faction"),
            "power": e.get("Power"), "shield": e.get("ShieldHealth"), "hull": e.get("HullHealth"),
            "subsystem": _loc(e, "Subsystem"), "stage": e.get("ScanStage"), "since": e.get("timestamp"),
        }.items() if v is not None})
        self._replace("target", t)

    def _ev_Died(self, e: dict) -> None:
        self._replace("target", {})
        self._set("ship", hull=0.0)

    # companion files kept as they are
    def _ev_Market(self, e: dict) -> None:
        if not isinstance(e.get("Items"), list):
            return
        self._replace("market", {
            "market_id": e.get("MarketID"), "station": e.get("StationName"), "system": e.get("StarSystem"),
            "time": e.get("timestamp"),
            "items": [{"name": _loc(i, "Name"), "category": _loc(i, "Category"), "buy": i.get("BuyPrice"),
                       "sell": i.get("SellPrice"), "stock": i.get("Stock"), "demand": i.get("Demand")}
                      for i in e["Items"] if isinstance(i, dict)]})

    def _ev_Outfitting(self, e: dict) -> None:
        if isinstance(e.get("Items"), list):
            self._replace("outfitting", {"market_id": e.get("MarketID"), "station": e.get("StationName"),
                                         "time": e.get("timestamp"),
                                         "items": [i.get("Name") for i in e["Items"] if isinstance(i, dict)]})

    def _ev_Shipyard(self, e: dict) -> None:
        if isinstance(e.get("PriceList"), list):
            self._replace("shipyard", {"market_id": e.get("MarketID"), "station": e.get("StationName"),
                                       "time": e.get("timestamp"),
                                       "ships": [{"type": _loc(s, "ShipType"), "price": s.get("ShipPrice")}
                                                 for s in e["PriceList"] if isinstance(s, dict)]})

    def _ev_ModuleInfo(self, e: dict) -> None:
        if isinstance(e.get("Modules"), list):
            self._replace("modules", {"time": e.get("timestamp"),
                                      "items": [{"slot": m.get("Slot"), "item": m.get("Item"), "power": m.get("Power"),
                                                 "priority": m.get("Priority")}
                                                for m in e["Modules"] if isinstance(m, dict)]})

    def _pack(self, e: dict, section: str) -> None:
        if any(isinstance(e.get(k), list) for k in ("Items", "Components", "Consumables", "Data")):
            self._replace(section, {"time": e.get("timestamp"), **{
                k.lower(): [{"name": _loc(i, "Name"), "count": i.get("Count")} for i in e.get(k) or [] if isinstance(i, dict)]
                for k in ("Items", "Components", "Consumables", "Data")}})

    def _ev_ShipLocker(self, e: dict) -> None:
        self._pack(e, "locker")

    def _ev_Backpack(self, e: dict) -> None:
        self._pack(e, "backpack")


# ---------------------------------------------------------------------- store ---

class Store:
    """state.db: sections per commander, the station database and the danger history. One connection shared by
    the sensor thread and the dashboard's request threads, behind a lock."""

    def __init__(self, path: str | None = None):
        self.path = path or db_path()
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS section (cmdr TEXT, name TEXT, value TEXT, updated REAL,
                                                PRIMARY KEY (cmdr, name));
            CREATE TABLE IF NOT EXISTS station (market_id INTEGER PRIMARY KEY, name TEXT, system TEXT,
                system_address INTEGER, type TEXT, dist_ls REAL, pads TEXT, services TEXT, economies TEXT,
                faction TEXT, faction_state TEXT, government TEXT, allegiance TEXT, seen TEXT,
                denied TEXT, denied_at TEXT);
            CREATE INDEX IF NOT EXISTS station_name ON station (name);
            CREATE INDEX IF NOT EXISTS station_system ON station (system);
            CREATE TABLE IF NOT EXISTS danger (cmdr TEXT, t TEXT, event TEXT, system TEXT, address INTEGER,
                body TEXT, detail TEXT, UNIQUE (cmdr, t, event));
            CREATE INDEX IF NOT EXISTS danger_system ON danger (system);
        """)
        self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # sections
    def load(self, cmdr: str) -> dict:
        with self.lock:
            rows = self.conn.execute("SELECT name, value FROM section WHERE cmdr=?", (cmdr,)).fetchall()
        out = {}
        for name, value in rows:
            try:
                out[name] = json.loads(value)
            except ValueError:
                pass
        return out

    def save(self, gs: GameState, force: bool = False) -> int:
        """Write the changed sections, at most once a second per commander unless forced. Returns how many."""
        now = time.time()
        if not gs.dirty or (not force and now - gs.saved_at < SAVE_EVERY):
            return 0
        names = sorted(gs.dirty)
        with self.lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO section (cmdr, name, value, updated) VALUES (?, ?, ?, ?)",
                [(gs.name, n, json.dumps(gs.s[n], separators=(",", ":"), default=str), now) for n in names])
            self.conn.commit()
        gs.dirty.clear()
        gs.saved_at = now
        return len(names)

    # stations
    def station_seen(self, e: dict) -> bool:
        """Docked, or Location while docked: one row per MarketID, kept only when newer than the stored one."""
        mid = e.get("MarketID")
        if not mid or not e.get("StationName"):
            return False
        ts = str(e.get("timestamp") or "")
        fac = e.get("StationFaction") if isinstance(e.get("StationFaction"), dict) else {}
        econ = [{"name": _loc(x, "Name"), "share": round(float(x.get("Proportion") or 0), 3)}
                for x in e.get("StationEconomies") or [] if isinstance(x, dict)]
        with self.lock:
            row = self.conn.execute("SELECT seen FROM station WHERE market_id=?", (mid,)).fetchone()
            if row and (row[0] or "") > ts:
                return False
            self.conn.execute("""
                INSERT INTO station (market_id, name, system, system_address, type, dist_ls, pads, services,
                                     economies, faction, faction_state, government, allegiance, seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market_id) DO UPDATE SET name=excluded.name, system=excluded.system,
                    system_address=excluded.system_address, type=excluded.type, dist_ls=excluded.dist_ls,
                    pads=COALESCE(excluded.pads, station.pads), services=excluded.services,
                    economies=excluded.economies, faction=excluded.faction, faction_state=excluded.faction_state,
                    government=excluded.government, allegiance=excluded.allegiance, seen=excluded.seen""",
                (mid, e.get("StationName"), e.get("StarSystem"), e.get("SystemAddress"), e.get("StationType"),
                 e.get("DistFromStarLS"), json.dumps(e["LandingPads"]) if isinstance(e.get("LandingPads"), dict) else None,
                 json.dumps(e.get("StationServices") or []), json.dumps(econ), fac.get("Name"), fac.get("FactionState"),
                 _loc(e, "StationGovernment"), e.get("StationAllegiance"), ts))
            self.conn.commit()
        return True

    def station_denied(self, e: dict) -> None:
        mid = e.get("MarketID")
        if not mid:
            return
        with self.lock:
            self.conn.execute("INSERT OR IGNORE INTO station (market_id, name, type) VALUES (?, ?, ?)",
                              (mid, e.get("StationName"), e.get("StationType")))
            self.conn.execute("UPDATE station SET denied=?, denied_at=? WHERE market_id=?",
                              (e.get("Reason"), e.get("timestamp"), mid))
            self.conn.commit()

    def stations(self, q: str = "", limit: int = 50) -> list[dict]:
        like = f"%{q.strip()}%"
        with self.lock:
            cur = self.conn.execute(
                "SELECT * FROM station WHERE name LIKE ? OR system LIKE ? ORDER BY seen DESC LIMIT ?",
                (like, like, max(1, min(500, int(limit)))))
            cols = [c[0] for c in cur.description]
            rows = cur.fetchall()
        out = []
        for r in rows:
            d = dict(zip(cols, r))
            for k in ("pads", "services", "economies"):
                try:
                    d[k] = json.loads(d[k]) if d.get(k) else None
                except ValueError:
                    d[k] = None
            out.append(d)
        return out

    # danger
    def danger_add(self, cmdr: str, e: dict, where: dict) -> bool:
        ev = e.get("event")
        if ev == "UnderAttack" and e.get("Target") not in (None, "You"):
            return False   # your fighter or crew, not you
        detail = {k: v for k, v in {
            "by": e.get("Interdictor") or e.get("KillerName") or e.get("Interdicted"),
            "player": e.get("IsPlayer"), "faction": e.get("Faction"), "power": e.get("Power"),
            "submitted": e.get("Submitted"), "success": e.get("Success"), "rank": e.get("CombatRank"),
            "killers": [k.get("Name") for k in e.get("Killers") or [] if isinstance(k, dict)] or None,
        }.items() if v is not None}
        with self.lock:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO danger (cmdr, t, event, system, address, body, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cmdr, e.get("timestamp"), ev, where.get("system"), where.get("address"), where.get("body"),
                 json.dumps(detail)))
            self.conn.commit()
            return cur.rowcount > 0

    def danger(self, cmdr: str | None = None, system: str | None = None, limit: int = 100) -> list[dict]:
        sql, args = "SELECT cmdr, t, event, system, address, body, detail FROM danger WHERE 1=1", []
        if cmdr:
            sql += " AND cmdr=?"
            args.append(cmdr)
        if system:
            sql += " AND system=?"
            args.append(system)
        sql += " ORDER BY t DESC LIMIT ?"
        args.append(max(1, min(1000, int(limit))))
        with self.lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [{"cmdr": r[0], "time": r[1], "event": r[2], "system": r[3], "address": r[4], "body": r[5],
                 "detail": json.loads(r[6] or "{}")} for r in rows]

    def danger_by_system(self, cmdr: str | None = None) -> dict[str, int]:
        sql = "SELECT system, COUNT(*) FROM danger" + (" WHERE cmdr=?" if cmdr else "") + " GROUP BY system"
        with self.lock:
            rows = self.conn.execute(sql, (cmdr,) if cmdr else ()).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}


class Core:
    """What the sensor holds: one GameState per commander and the store behind them."""

    def __init__(self, store: Store | None = None):
        self.store = store
        self.states: dict[str, GameState] = {}

    def state(self, cmdr: str) -> GameState:
        gs = self.states.get(cmdr)
        if gs is None:
            saved = self.store.load(cmdr) if self.store else {}
            gs = self.states[cmdr] = GameState(cmdr, saved)
        return gs

    def event(self, cmdr: str, e: dict) -> None:
        gs = self.state(cmdr)
        before = dict(gs.s["location"])
        gs.event(e)
        if not self.store:
            return
        ev = e.get("event")
        if ev == "Docked" or (ev == "Location" and e.get("Docked")):
            self.store.station_seen(e)
        elif ev == "DockingDenied":
            self.store.station_denied(e)
        elif ev in DANGER_EVENTS:
            # where it happened: the location before this event (Died does not move you)
            self.store.danger_add(cmdr, e, before if before.get("system") else gs.s["location"])

    def status(self, cmdr: str, st: dict) -> None:
        self.state(cmdr).status(st)

    def flush(self, force: bool = False) -> None:
        if self.store:
            for gs in self.states.values():
                self.store.save(gs, force)


def strip(gs: GameState | None, live: dict | None) -> dict:
    """One line of the dashboard header: the sensor's live summary joined with the stored sections."""
    s = gs.s if gs else {k: {} for k in SECTIONS}
    live = live or {}
    st = live.get("status") or {}
    loc, ship, fuel, route = s["location"], s["ship"], s["fuel"], s["route"]
    hops = route.get("hops") or []
    here = loc.get("address")
    left = (len(hops) - 1 if hops and hops[0].get("address") == here else len(hops)) if hops else None
    nxt = (hops[1] if len(hops) > 1 and hops[0].get("address") == here else hops[0] if hops else None)
    return {
        "commander": live.get("commander") or (gs.name if gs else None),
        "state": live.get("state"), "system": loc.get("system") or (live.get("where") or {}).get("system"),
        "body": loc.get("body"), "station": loc.get("station") if loc.get("docked") else None,
        "settlement": loc.get("near_settlement"),
        "ship": ship.get("name") or ship.get("type"), "ship_type": ship.get("type"),
        "fuel_t": st.get("fuel_t", fuel.get("main_t")), "tank_t": fuel.get("tank_t") or ship.get("tank_t"),
        "cargo_t": st.get("cargo_t", s["cargo"].get("count")), "cargo_cap_t": ship.get("cargo_cap_t"),
        "jump_ly": ship.get("jump_ly"), "hull": live.get("hull", ship.get("hull")),
        "route_left": left if left is not None else route.get("jumps_left"),
        "next_system": (nxt or {}).get("system") or route.get("next_system"),
        "next_class": (nxt or {}).get("star_class") or route.get("next_class"),
        "screen": st.get("screen"), "legal": st.get("legal") or loc.get("legal"),
        "destination": (st.get("destination") or {}).get("name"),
        "target": (s["target"] or {}).get("ship"), "target_legal": (s["target"] or {}).get("legal"),
        "alerts": live.get("alerts") or {}, "status_age_s": live.get("status_age_s"),
        "journal_age_s": live.get("journal_age_s"),
    }


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Game state core (read-only)")
    ap.add_argument("--cmdr", default=None)
    ap.add_argument("--stations", default=None, metavar="TEXT")
    ap.add_argument("--danger", action="store_true")
    a = ap.parse_args(argv)
    store = Store()
    if a.stations is not None:
        print(json.dumps(store.stations(a.stations), indent=1))
        return 0
    if a.danger:
        print(json.dumps(store.danger(a.cmdr), indent=1))
        return 0
    with store.lock:
        names = [r[0] for r in store.conn.execute(
            "SELECT cmdr FROM section GROUP BY cmdr ORDER BY MAX(updated) DESC").fetchall()]
    name = a.cmdr or (names[0] if names else None)
    if not name:
        print("Nothing stored yet: run the dashboard (or ed_territory_sense.py) while the game is running.")
        return 0
    print(json.dumps({"commander": name, **store.load(name)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
