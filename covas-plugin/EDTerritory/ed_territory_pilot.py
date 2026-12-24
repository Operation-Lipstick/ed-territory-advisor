"""Pilot view for the dashboard: the ship's state and where it is, at four scales.

  ship     Status.json flags, fuel, cargo, pips, destination, and the last Loadout (ship, jump range,
           supercruise assist and docking computer)
  route    the plotted route from NavRoute.json: where in it the ship is, the next jump, jumps and
           light years left
  system   the ship's place in the system frame (ed_territory_bodies.fix) and every placed body's
           offset from it in light seconds, for a top-down plot
  station  docked at, or the last docking request's answer since leaving
  autopilot the last lines the ed-pilot scripts (edgoto, edtour) wrote to their log

Reads files only; it sends no keys and changes nothing.
"""
from __future__ import annotations

import glob
import json
import math
import os
import time
from typing import Any

import ed_territory_bodies as tbodies
import ed_territory_core as core
import ed_territory_map as tmap
import ed_territory_sense as tsense

# Status.json Flags bits (Frontier journal manual)
FLAGS = [(0, "docked"), (1, "landed"), (2, "gear_down"), (3, "shields_up"), (4, "supercruise"),
         (5, "flight_assist_off"), (6, "hardpoints_out"), (7, "in_wing"), (8, "lights_on"),
         (9, "cargo_scoop_out"), (10, "silent_running"), (11, "scooping_fuel"), (16, "mass_locked"),
         (17, "fsd_charging"), (18, "fsd_cooldown"), (19, "low_fuel"), (20, "overheating"),
         (22, "in_danger"), (23, "interdicted"), (24, "in_main_ship"), (25, "in_fighter"),
         (26, "in_srv"), (27, "analysis_mode"), (28, "night_vision"), (30, "fsd_jump")]
GUI = {0: "cockpit", 1: "galactic power", 2: "left panel", 3: "comms panel", 4: "role panel",
       5: "station services", 6: "galaxy map", 7: "system map", 8: "orrery", 9: "FSS", 10: "SAA",
       11: "codex"}
MAX_LOG_LINES = 400


def _read_json(path: str) -> dict:
    try:
        if os.path.getsize(path) > 2_000_000:
            return {}
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _ship(jdir: str) -> dict:
    st = _read_json(os.path.join(jdir, "Status.json"))
    flags = int(st.get("Flags") or 0)
    out: dict[str, Any] = {"flags": [name for bit, name in FLAGS if flags & (1 << bit)],
                           "screen": GUI.get(st.get("GuiFocus"), str(st.get("GuiFocus"))),
                           "updated": st.get("timestamp")}
    fuel = st.get("Fuel") or {}
    if isinstance(fuel, dict):
        out["fuel_t"] = fuel.get("FuelMain")
        out["reservoir_t"] = fuel.get("FuelReservoir")
    for k_in, k_out in (("Cargo", "cargo_t"), ("LegalState", "legal"), ("Pips", "pips"),
                        ("Latitude", "lat"), ("Longitude", "lon"), ("Altitude", "alt_m"),
                        ("Heading", "heading"), ("BodyName", "near_body")):
        if k_in in st:
            out[k_out] = st[k_in]
    if isinstance(st.get("Pips"), list):
        out["pips"] = [p / 2 for p in st["Pips"]]
    dest = st.get("Destination")
    if isinstance(dest, dict):
        out["destination"] = {"name": dest.get("Name_Localised") or dest.get("Name"), "body_id": dest.get("Body"),
                              "system_address": dest.get("System")}
    out["state"] = ("docked" if flags & 1 else "landed" if flags & 2 else "supercruise" if flags & 16
                    else "jumping" if flags & (1 << 30) else "normal space")
    lo = core.last_event({"Loadout"}, max_files=5)
    if lo:
        mlist = [m for m in lo.get("Modules") or [] if isinstance(m, dict)]
        mods = {str(m.get("Item", "")).lower() for m in mlist}
        out["ship"] = lo.get("Ship")
        out["ship_name"] = lo.get("ShipName")
        out["jump_ly"] = round(float(lo.get("MaxJumpRange") or 0), 2)
        # fitted is not enough: a 0% or barely revived assist does nothing
        out["sca_state"] = tsense.module_state(mlist, "supercruiseassist")
        out["docking_computer_state"] = tsense.module_state(mlist, "dockingcomputer")
        out["supercruise_assist"] = out["sca_state"] == "ok"
        out["docking_computer"] = ("none" if out["docking_computer_state"] != "ok"
                                   else "advanced" if any("dockingcomputer_advanced" in m for m in mods) else "standard")
    return out


def _route() -> dict:
    r = tmap.current_route()
    hops = r.get("route") or []
    here = r.get("here") or {}
    name = str(here.get("name") or "").lower()
    idx = next((i for i, h in enumerate(hops) if str(h.get("name") or "").lower() == name), None)
    out: dict[str, Any] = {"here": here, "plotted": len(hops), "timestamp": r.get("timestamp")}
    if not hops:
        return out

    def dist(a: dict, b: dict) -> float:
        return math.dist((a["x"], a["y"], a["z"]), (b["x"], b["y"], b["z"]))
    start = idx if idx is not None else 0
    rest = hops[start:]
    left_ly = sum(dist(rest[i], rest[i + 1]) for i in range(len(rest) - 1))
    if idx is None and here.get("x") is not None:
        left_ly += dist(here, hops[0])
    out.update({"index": idx, "jumps_left": len(hops) - 1 - start if idx is not None else len(hops),
                "left_ly": round(left_ly, 2), "end": hops[-1].get("name"),
                "next": hops[start + 1].get("name") if idx is not None and start + 1 < len(hops) else (hops[0].get("name") if idx is None else None),
                "hops": [{"name": h.get("name"), "star": h.get("star")} for h in hops[:200]]})
    return out


def _station(jdir: str) -> dict:
    here = tbodies.where(jdir)
    out: dict[str, Any] = {"last_place": here.get("body"), "last_event": here.get("event"),
                           "docked": bool(here.get("still_there") and here.get("event") == "Docked")}
    ev = core.last_event({"DockingGranted", "DockingDenied", "DockingCancelled", "DockingTimeout", "Docked", "Undocked"})
    if ev:
        out["docking"] = {"event": ev.get("event"), "station": ev.get("StationName"), "pad": ev.get("LandingPad"),
                          "reason": ev.get("Reason"), "time": ev.get("timestamp")}
    return out


def _system(data_dir: str | None, jdir: str) -> dict:
    f = tbodies.fix(data_dir, jdir)
    if not f.get("ok"):
        return {"ok": False, "error": f.get("error")}
    # Stations, outposts and settlements under the body they are on or orbit: routes go to those.
    here = tbodies.where(jdir)
    addr = here.get("address")
    sysd = tbodies.load(data_dir, jdir).get(str(addr)) if isinstance(addr, int) else None
    fac = tbodies.facilities(sysd, jdir, addr) if sysd else []
    under: dict = {}
    for r in fac:
        if r.get("body_id") is not None:
            under.setdefault(r["body_id"], []).append(
                {"name": r["name"], "type": r.get("type"), "how": r.get("how"), "surface": r.get("surface"), "pad": r.get("pad"),
                 "market_id": r.get("market_id")})
    rows = []
    for b in f["bodies"][:80]:
        d = b["dir"]
        row = {"id": b.get("id"), "name": b["name"], "kind": b["kind"], "ls": b["ls"],
               "x": round(d[0] * b["ls"], 3), "y": round(d[1] * b["ls"], 3), "z": round(d[2] * b["ls"], 3)}
        if b.get("id") in under:
            row["stations"] = under[b["id"]]
        rows.append(row)
    placed = {r["id"] for r in rows}
    loose = [{"name": r["name"], "type": r.get("type"), "surface": r.get("surface"), "pad": r.get("pad"),
              "ls_from_star": r.get("ls_from_star"), "market_id": r.get("market_id")} for r in fac if r.get("body_id") not in placed]
    return {"ok": True, "system": f["system"], "ship": f["ship"], "bodies": rows, "unplaced": f["unplaced"],
            "stations_elsewhere": loose, "stations_total": len(fac)}


def _autopilot(limit: int = 14) -> dict:
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "EDPilot", "logs")
    files = sorted(glob.glob(os.path.join(base, "20*.log")))
    if not files:
        return {"lines": []}
    try:
        with open(files[-1], encoding="utf-8-sig", errors="replace") as fh:
            lines = fh.readlines()[-MAX_LOG_LINES:]
    except OSError:
        return {"lines": []}
    keep = []
    for ln in lines:
        parts = ln.rstrip("\r\n").split("\t")
        if len(parts) >= 4 and parts[1] in ("goto", "tour", "fly", "outcome"):
            keep.append({"time": parts[0][:8], "tag": parts[1], "text": parts[3][:200]})
    return {"lines": keep[-limit:], "file": os.path.basename(files[-1])}


def _frame(max_age: float = 120.0) -> dict:
    """The autopilot's own trip frame (ednav.ps1 writes it): origin where the approach started, axes the
    ship's attitude then, metres. Only while fresh: an old one belongs to a finished trip."""
    path = os.path.join(os.environ.get("LOCALAPPDATA", ""), "EDPilot", "nav.json")
    try:
        if time.time() - os.path.getmtime(path) > max_age or os.path.getsize(path) > 2_000_000:
            return {}
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def status(data_dir: str | None) -> dict:
    jdir = core.journal_dir()
    out: dict[str, Any] = {"time": time.time()}
    for key, fn in (("ship", lambda: _ship(jdir)), ("route", _route), ("station", lambda: _station(jdir)),
                    ("system", lambda: _system(data_dir, jdir)), ("autopilot", _autopilot), ("frame", _frame)):
        try:
            out[key] = fn()
        except Exception as e:   # one bad file must not blank the whole view
            out[key] = {"error": f"{type(e).__name__}: {e}"}
    return out


# ------------------------------------------------------------ system map ---
# The 3D system map: every scanned body where its orbit puts it now, each orbit's track, the
# stations the journal knows (placed at the planet they most likely orbit), the trip from where the
# ship started to its locked destination, and the ship along it.
#
# The ship's own position in open space is in no file. Docked, landed or just dropped, the journal
# names the place (exact to the drop distance). In supercruise the game says nothing until the drop,
# so the ship is drawn along the straight start-to-destination line by elapsed time against the
# measured supercruise time model (sc_minutes), and marked estimated.

ORBIT_POINTS = 96
TRIP_EVENTS = ("Location", "FSDJump", "CarrierJump", "Docked", "Undocked", "SupercruiseEntry",
               "SupercruiseExit", "ApproachBody", "Touchdown", "Liftoff")


def _trip_events(jdir: str, address: Any) -> list[dict]:
    files = sorted(glob.glob(os.path.join(jdir, "Journal.*.log")), key=os.path.getmtime)[-2:]
    out = []
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not any(f'"event":"{e}"' in line for e in TRIP_EVENTS):
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("event") in ("Location", "FSDJump", "CarrierJump"):
                        out = [] if ev.get("SystemAddress") != address else [ev]
                    elif out or ev.get("SystemAddress") == address:
                        out.append(ev)
        except OSError:
            continue
    return out


def system_map(data_dir: str | None) -> dict:
    jdir = core.journal_dir()
    now = time.time()
    here = tbodies.where(jdir)
    addr = here.get("address")
    if addr is None:
        return {"ok": False, "error": "Where the ship is is not in the journal yet."}
    store = tbodies.load(data_dir, jdir)
    tbodies.use_sc_fit(data_dir)       # this ship's measured supercruise times, when calibrated
    # Spansh's record of the system, fetched once in the background; its bodies win over the journal's.
    tbodies.ensure_spansh(data_dir, addr, store=store)
    sysd = store.get(str(addr))
    if not sysd or not sysd.get("bodies"):
        return {"ok": False, "error": f"No bodies known for {here.get('system')} yet: looking it up on Spansh. If Spansh has none, scan it (FSS or discovery scan)."}
    pos = tbodies.positions(sysd, now)
    had = dict(sysd.get("grid") or {})
    g = tbodies.grid(sysd)
    if data_dir and sysd.get("grid") != had:
        tbodies._save(data_dir, store)     # the cube size is fixed once chosen
    view = tbodies.system_view(sysd, now)
    info = {r["id"]: r for r in view["bodies"]}
    raw = sysd.get("bodies", {})
    parents = sysd.get("parents", {})

    belt_ids = {int(parents[k]) for k, b in raw.items() if b.get("kind") == "ring" and parents.get(k) is not None}
    bodies = []
    for bid, p in pos.items():
        b = raw.get(str(bid)) or {}
        r = info.get(bid, {})
        kind = b.get("kind") or r.get("kind") or ("belt" if bid in belt_ids else None)
        if kind == "belt":
            continue                   # drawn as a ring on the star it circles (rings below)
        row = {"id": bid, "name": r.get("short") or b.get("BodyName") or f"Body {bid}", "kind": kind,
               "class": r.get("class"), "parent": parents.get(str(bid)), "approx": p["approx"],
               "x": round(p["x"], 4), "y": round(p["y"], 4), "z": round(p["z"], 4),
               "radius_km": r.get("radius_km"), "landable": r.get("landable"), "gravity_g": r.get("gravity_g"),
               "grid": tbodies.to_grid(g, p["x"], p["y"], p["z"]), "src": b.get("src") or "journal"}
        rings = [[str(q.get("Name") or "").replace(str(b.get("BodyName") or ""), "").strip() or "Ring",
                  round(float(q["InnerRad"]) / tbodies.LS, 4), round(float(q["OuterRad"]) / tbodies.LS, 4),
                  "Belt" in str(q.get("Name") or "")]
                 for q in b.get("Rings") or [] if isinstance(q, dict) and q.get("InnerRad") and q.get("OuterRad")]
        if rings:
            row["rings"] = rings       # [name, inner ls, outer ls, belt?], drawn in the orbital plane
        orb = b.get("orbit")
        par = parents.get(str(bid))
        if orb and orb.get("OrbitalPeriod") and par is not None and int(par) in pos and not p["approx"]:
            pp = pos[int(par)]
            step = orb["OrbitalPeriod"] / ORBIT_POINTS
            track = []
            for k in range(ORBIT_POINTS):
                dx, dy, dz = tbodies.orbit_offset(orb, now + k * step)
                track.append([round(pp["x"] + dx / tbodies.LS, 4), round(pp["y"] + dy / tbodies.LS, 4),
                              round(pp["z"] + dz / tbodies.LS, 4)])
            row["orbit"] = track
        bodies.append(row)

    known = tbodies._known_stations(jdir, addr)
    stations = []
    st_pos: dict[str, tuple] = {}
    for s in tbodies.facilities(sysd, jdir, addr, now):
        bid = s.get("body_id")
        if bid is None or int(bid) not in pos:
            continue
        p = pos[int(bid)]
        st_pos[s["name"].lower()] = (p["x"], p["y"], p["z"])
        stations.append({"name": s["name"], "type": s.get("type"), "surface": bool(s.get("surface")),
                         "near": s.get("near"), "how": s.get("how"), "pad": s.get("pad"),
                         "x": round(p["x"], 4), "y": round(p["y"], 4), "z": round(p["z"], 4)})
    station_ids = {s.get("station_id"): k for k, s in known.items() if s.get("station_id") is not None}

    def place_of(ev: dict) -> tuple | None:
        name = str(ev.get("StationName") or (ev.get("Body") if ev.get("BodyType") == "Station" else "") or "").lower()
        if name and name in st_pos:
            return st_pos[name]
        bid = ev.get("BodyID")
        if bid in station_ids:
            return st_pos.get(station_ids[bid])
        if isinstance(bid, int) and bid in pos:
            p = pos[bid]
            return (p["x"], p["y"], p["z"])
        if ev.get("event") in ("Location", "FSDJump", "CarrierJump"):
            o = pos.get(tbodies.arrival_star(sysd))
            return (o["x"], o["y"], o["z"]) if o else None
        return None

    evs = _trip_events(jdir, addr)
    place, start, start_t, dropped = None, None, None, None
    for ev in evs:
        e = ev.get("event")
        if e == "SupercruiseEntry":
            start, start_t, dropped = place, tbodies._ts(ev.get("timestamp")), None
        elif e == "SupercruiseExit":
            place = place_of(ev) or place
            dropped = ev
        elif e in ("Location", "FSDJump", "CarrierJump", "Docked", "Undocked", "ApproachBody", "Touchdown", "Liftoff"):
            place = place_of(ev) or place

    st = _read_json(os.path.join(jdir, "Status.json"))
    flags = int(st.get("Flags") or 0)
    sc = bool(flags & 16)
    dest = st.get("Destination") if isinstance(st.get("Destination"), dict) else None
    dest_p, dest_name, dest_id = None, None, None
    if dest and dest.get("System") == addr:
        dest_name = dest.get("Name_Localised") or dest.get("Name")
        b = dest.get("Body")
        if isinstance(b, int) and b in pos:
            dest_p, dest_id = (pos[b]["x"], pos[b]["y"], pos[b]["z"]), b
            dest_name = info.get(b, {}).get("short") or dest_name
        elif str(dest_name or "").lower() in st_pos:
            dest_p = st_pos[str(dest_name).lower()]

    f = tbodies.fix(data_dir, jdir, now)
    ship = None
    if f.get("ok"):
        ship = {"x": f["ship"]["x"], "y": f["ship"]["y"], "z": f["ship"]["z"], "how": f["ship"]["how"],
                "error_ls": f["ship"]["error_ls"], "estimated": False}
    # The ship's own point from its distances to the bodies (Navigation panel), moved on by its velocity.
    live = tbodies.fix_from_panel(data_dir, store, jdir)
    vel = None
    if live.get("ok") and live.get("address") == addr:
        mo = live.get("motion")
        vel = mo["vel_ls_s"] if mo else tbodies.track_velocity(tbodies._read_track(data_dir, addr))
        age = now - live["t"]
        if age < (20 if sc else 300):
            dx = [v * age for v in vel] if vel else [0.0, 0.0, 0.0]
            ship = {"x": live["x"] + dx[0], "y": live["y"] + dx[1], "z": live["z"] + dx[2], "estimated": bool(vel and age > 1),
                    "error_ls": live.get("error_ls"), "fix_age_s": round(age, 1),
                    "how": f"distances to {live['bodies']} bodies {round(age)} s ago" + (", moved on by its velocity" if vel else "")
                           + (", side of the orbit plane from the last fix" if live.get("ambiguous") else "")}
            if vel:
                ship["vel_ls_s"] = vel
            if mo:
                ship["heading_err_deg"] = mo.get("heading_err_deg")
                ship["how"] += f"; heading from {mo['readings']} readings against every body's motion"
    def at_arrival(t_arr: float) -> tuple | None:
        # Bodies keep moving: aim the path where the destination will be when the ship gets there.
        if dest_id is None:
            return dest_p
        q = tbodies.positions(sysd, t_arr).get(dest_id)
        return (q["x"], q["y"], q["z"]) if q else dest_p

    trip = None
    if start and dest_p:
        d = math.dist(start, dest_p)
        expect_s = tbodies.sc_minutes(d) * 60
        if sc and start_t:
            prog = min(0.97, max(0.0, (now - start_t) / expect_s))
        elif dropped is not None:
            prog = 1.0 if place and math.dist(place, dest_p) < 1.0 else None
        else:
            prog = None
        arr = at_arrival((start_t if sc and start_t else now) + expect_s)
        trip = {"from": [round(v, 4) for v in start], "to": [round(v, 4) for v in arr], "to_now": [round(v, 4) for v in dest_p],
                "to_name": dest_name, "path": tbodies.grid_path(g, start, arr),
                "ls": round(d, 2), "expect_s": round(expect_s), "progress": None if prog is None else round(prog, 4),
                "started": start_t}
        if sc and prog is not None:
            ship = {"x": start[0] + (arr[0] - start[0]) * prog, "y": start[1] + (arr[1] - start[1]) * prog,
                    "z": start[2] + (arr[2] - start[2]) * prog, "estimated": True, "error_ls": None,
                    "how": f"supercruise: {round(prog * 100)}% of the way by elapsed time against about {round(expect_s / 60, 1)} min expected"}
    elif dest_p and ship:
        here_p = (ship["x"], ship["y"], ship["z"])
        arr = at_arrival(now + tbodies.sc_minutes(math.dist(here_p, dest_p)) * 60)
        trip = {"from": list(here_p), "to": [round(v, 4) for v in arr], "to_now": [round(v, 4) for v in dest_p],
                "to_name": dest_name, "path": tbodies.grid_path(g, here_p, arr),
                "ls": round(math.dist(here_p, arr), 2), "progress": 0.0, "planned": True}
    if ship and dest_p:
        # The live line: from the ship's point now to the destination's point when the ship arrives.
        here_p = (ship["x"], ship["y"], ship["z"])
        c = tbodies.course(sysd, here_p, ship.get("vel_ls_s"), dest_id, dest_p, now)
        line = {"from": [round(v, 4) for v in here_p], "to": [round(v, 4) for v in c["to"]], "ls": round(c["ls"], 2),
                "eta_s": c["eta_s"], "path": tbodies.grid_path(g, here_p, c["to"]),
                "from_grid": tbodies.to_grid(g, *here_p), "to_grid": tbodies.to_grid(g, *c["to"])}
        for k in ("speed_ls_s", "off_line_deg", "closing_ls_s"):
            if k in c:
                line[k] = round(c[k], 3)
        if trip is None:
            trip = {"from": line["from"], "to": line["to"], "to_now": [round(v, 4) for v in dest_p], "to_name": dest_name,
                    "path": line["path"], "ls": line["ls"], "progress": 0.0, "planned": True}
        trip["live"] = line
    if trip:
        trip["from_grid"] = tbodies.to_grid(g, *trip["from"]); trip["to_grid"] = tbodies.to_grid(g, *trip["to"])
    if ship:
        ship["grid"] = tbodies.to_grid(g, ship["x"], ship["y"], ship["z"])
    return {"ok": True, "system": sysd.get("name") or here.get("system"), "time": now,
            "frame": "light seconds from the system's centre (body 0); orbital plane is x-y", "grid": g,
            "spansh": sysd.get("spansh"), "bodies": bodies, "stations": stations, "ship": ship, "trip": trip,
            "supercruise": sc, "belts": sum(1 for b in bodies if b["kind"] == "ring"),
            "unplaced": sum(1 for b in bodies if b["approx"] and b["kind"] not in ("ring", "barycentre"))}
