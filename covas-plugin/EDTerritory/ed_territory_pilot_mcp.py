"""edpilot: the tool server a Claude session flies one commander through (MCP over stdio, standard library only).

Started by ed_territory_agent.py for a goal from the Pilot tab, with ED_DASH_URL, ED_DASH_KEY and ED_PILOT_CMDR set.
Every call goes to the Territory Advisor dashboard, so the one running pilot (ed_territory_act) does the sending, with
its rules: keys only to that commander's own window, only while it is in front, reflexes always on. The commander is
fixed by ED_PILOT_CMDR: this server cannot see or touch any other game.

Tools: state, wait, order, press, control, plot, look, decide.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("ED_DASH_URL", "http://127.0.0.1:47715").rstrip("/")
KEY = os.environ.get("ED_DASH_KEY", "")
CMDR = os.environ.get("ED_PILOT_CMDR", "")
QUIET = {"key", "agent", "agent_tool", "decision", "goal"}   # events that do not end a wait

TOOLS = [
    {"name": "state", "description": "The ship as it is now: status, place, fuel and its rate, alerts, flags, target and "
     "route, last jump, ship and modules, HUD readings (compass, DISENGAGE, glare), autopilot mode and running order, "
     "and the newest events. Call this first and whenever you need a fresh picture.",
     "inputSchema": {"type": "object", "properties": {"events": {"type": "integer", "description": "how many recent events (default 12, max 60)"}}}},
    {"name": "wait", "description": "Sleep until something happens: an order finishes, an alert starts or ends, a reflex acts, "
     "the ship jumps, docks, is interdicted or attacked, or any other game event. Returns those events and a fresh state. "
     "Use this instead of calling state in a loop.",
     "inputSchema": {"type": "object", "properties": {
         "seconds": {"type": "integer", "description": "longest wait, 1 to 300 (default 60)"},
         "kinds": {"type": "string", "description": "optional comma list of event kinds that end the wait (for example order_done,alert); default: any game event"}}}},
    {"name": "order", "description": "Run a behaviour and, by default, wait for it to finish. Orders: stop, throttle "
     "(args pct 0-100), face (turn until the compass target is ahead and centred), supercruise, jump (one route jump: "
     "target, face, charge, arrive, throttle zero), route (jump until the route ends or fuel is short). Needs the "
     "commander in Fly mode and its window in front (or 'may bring to front' ticked).",
     "inputSchema": {"type": "object", "required": ["order"], "properties": {
         "order": {"type": "string", "enum": ["stop", "throttle", "face", "supercruise", "jump", "route"]},
         "pct": {"type": "integer"},
         "wait": {"type": "boolean", "description": "wait for the result (default true)"},
         "timeout": {"type": "integer", "description": "seconds to wait for the result (default 180, max 1800)"}}}},
    {"name": "press", "description": "Press bound game actions in order (names from the binds file, for example "
     "UI_Down, UI_Select, UI_Back, FocusLeftPanel, GalaxyMapOpen, SetSpeedZero, PitchUpButton@1500 for a 1.5 s hold), "
     "for menus and anything without a behaviour. Waits for the presses to finish.",
     "inputSchema": {"type": "object", "required": ["actions"], "properties": {
         "actions": {"type": "string", "description": "comma list, up to 30"},
         "hold_ms": {"type": "integer"}, "gap_ms": {"type": "integer"}}}},
    {"name": "control", "description": "Press one control from the dashboard's control boards, by id, with its safety "
     "gates (no jump while docked, mass locked, charging or with hardpoints, gear or scoop out; no boost in supercruise; "
     "ship controls only in the ship, SRV ones in the SRV, on-foot ones on foot). Toggles are confirmed from "
     "Status.json. Ids: gear, hardpoints, scoop, lights, night_vision, flight_assist, silent, hud_mode, throttle_zero, "
     "throttle_up, throttle_down, boost, pips_eng, pips_sys, pips_wep, pips_reset, target_ahead, highest_threat, "
     "next_hostile, next_subsystem, fire_group, heat_sink, chaff, shield_cell, ecm, galaxy_map, system_map, next_route, "
     "jump, supercruise, fss, left_panel, right_panel, comms_panel, ui_back, srv_drive_assist, srv_handbrake, "
     "srv_lights, srv_turret, srv_recall, srv_cargo_scoop, foot_flashlight, foot_night_vision, foot_shields, "
     "foot_primary, foot_secondary, foot_holster, foot_medkit, foot_battery. Pass list=true instead to get every "
     "control with its key, whether it is on, and why it is blocked now. Needs Fly mode.",
     "inputSchema": {"type": "object", "properties": {
         "control": {"type": "string", "description": "the control id"},
         "list": {"type": "boolean", "description": "list the controls instead of pressing"}}}},
    {"name": "plot", "description": "Plot a route to a star system in the galaxy map: opens the map, searches the "
     "name, selects the first result, holds Plot, confirms from NavRoute.json and closes the map again. Takes 6 to 30 "
     "s. Refused while charging, in hyperspace, off the ship or with a menu like the FSS open; a system that already "
     "ends the route is left alone (plotting it again would cancel the route). Check the reply's system and jumps: "
     "the search can land on a similar name. Needs Fly mode.",
     "inputSchema": {"type": "object", "required": ["system"], "properties": {
         "system": {"type": "string", "description": "the star system's exact name"}}}},
    {"name": "look", "description": "A picture of the game window as it is now (from the video in memory). Use it when the "
     "state cannot tell you something: a menu, a dialogue, what blocks the view.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "decide", "description": "Record a decision in the Pilot tab: what you chose and why. Call it for every "
     "choice (destination, route, trade, repair, how to handle a problem) before acting on it.",
     "inputSchema": {"type": "object", "required": ["choice", "why"], "properties": {
         "choice": {"type": "string"}, "why": {"type": "string"}}}},
]


# ------------------------------------------------------------------- http ---
def _call(path: str, body: dict | None = None, timeout: float = 15) -> dict:
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-ED-Key": KEY, "Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except ValueError:
            return {"error": f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError) as e:
        return {"error": f"the dashboard did not answer ({e}); is Territory Advisor running?"}


def _live(since: int = 0) -> dict:
    return _call("/api/pilot/live?" + urllib.parse.urlencode({"cmdr": CMDR, "since": since}))


def _compact(d: dict, n_events: int = 12) -> dict:
    if d.get("error"):
        return d
    s = d.get("state") or {}
    out = {"commander": d.get("selected"), "state": s.get("state"), "where": s.get("where"),
           "status": s.get("status"), "fuel_rate_t_min": s.get("fuel_rate_t_min"), "hull": s.get("hull"),
           "alerts": s.get("alerts"), "flags": s.get("flags"), "target": s.get("target"),
           "last_jump": s.get("last_jump"), "ship": s.get("ship"), "scans": s.get("scans"),
           "hud": s.get("hud"), "pilot": {k: v for k, v in (d.get("pilot") or {}).items() if k not in ("rules", "decisions", "goal")},
           "readings_age_s": {"status": s.get("status_age_s"), "journal": s.get("journal_age_s")},
           "seq": d.get("seq")}
    ev = d.get("events") or []
    out["events"] = [{"t": time.strftime("%H:%M:%S", time.localtime(e["t"])), "kind": e["kind"], "text": e["text"]}
                     for e in ev[-max(0, min(60, n_events)):]]
    return out


# ------------------------------------------------------------------ tools ---
def t_state(a: dict) -> dict:
    return _compact(_live(), int(a.get("events") or 12))


def t_wait(a: dict, kinds: set | None = None, seconds: float | None = None) -> dict:
    seconds = max(1.0, min(300.0, float(seconds or a.get("seconds") or 60)))
    kinds = kinds or {k.strip() for k in str(a.get("kinds") or "").split(",") if k.strip()} or None
    first = _live()
    if first.get("error"):
        return first
    seq = int(first.get("seq") or 0)
    got: list = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        time.sleep(1.0)
        d = _live(seq)
        if d.get("error"):
            return d
        new = [e for e in d.get("events") or [] if int(e.get("seq") or 0) > seq] or (d.get("events") or [])
        seq = int(d.get("seq") or seq)
        got += new
        if any((e["kind"] in kinds) if kinds else (e["kind"] not in QUIET) for e in new):
            break
    out = _compact(_live(), 0)
    out["waited_s"] = round(time.time() - t0, 1)
    out["events"] = [{"t": time.strftime("%H:%M:%S", time.localtime(e["t"])), "kind": e["kind"], "text": e["text"]} for e in got[-40:]]
    return out


def _order(order: str, args: dict, wait: bool, timeout: float) -> dict:
    before = _live()
    seq = int(before.get("seq") or 0)
    r = _call("/api/pilot/order", {"cmdr": CMDR, "order": order, "args": args})
    if r.get("error"):
        return r
    if not wait or order == "stop":
        return {"started": order, "pilot": {k: v for k, v in r.items() if k not in ("rules", "decisions", "goal")}}
    t0 = time.time()
    seen: list = []
    while time.time() - t0 < timeout:
        time.sleep(0.7)
        d = _live(seq)
        if d.get("error"):
            return d
        ev = d.get("events") or []
        seq = int(d.get("seq") or seq)
        seen += ev
        done = [e for e in ev if e["kind"] == "order_done" and e["text"].startswith(order + ":")]
        if done:
            out = _compact(d, 0)
            out["result"] = done[-1]["text"]
            out["events"] = [{"t": time.strftime("%H:%M:%S", time.localtime(e["t"])), "kind": e["kind"], "text": e["text"]}
                             for e in seen[-30:] if e["kind"] not in ("key",)]
            return out
    return {"result": f"{order} still running after {int(timeout)} s; call wait or state, or order stop"}


def t_order(a: dict) -> dict:
    o = str(a.get("order") or "")
    args = {"pct": int(a["pct"])} if o == "throttle" and a.get("pct") is not None else {}
    return _order(o, args, a.get("wait", True) is not False, max(5.0, min(1800.0, float(a.get("timeout") or 180))))


def t_press(a: dict) -> dict:
    args = {"actions": str(a.get("actions") or "")[:600]}
    for k in ("hold_ms", "gap_ms"):
        if a.get(k) is not None:
            args[k] = int(a[k])
    return _order("press", args, True, 120)


def t_control(a: dict) -> dict:
    if a.get("list"):
        d = _call("/api/controls?" + urllib.parse.urlencode({"cmdr": CMDR}))
        if d.get("error"):
            return d
        return {"where": d.get("where"), "in_front": d.get("in_front"), "busy": d.get("busy"),
                "controls": [{"id": x["id"], "board": g["label"], "key": x["key"], "on": x["lit"],
                              "blocked": x["blocked"] or (None if x["bound"] else x.get("why_unbound"))}
                             for g in d.get("groups") or [] for x in g["actions"]]}
    if not a.get("control"):
        return {"error": "give a control id, or list=true"}
    return _call("/api/controls/press", {"cmdr": CMDR, "action": str(a["control"])[:40], "by": "agent"}, timeout=20)


def t_plot(a: dict) -> dict:
    if not a.get("system"):
        return {"error": "give a system name"}
    return _call("/api/plot", {"cmdr": CMDR, "system": str(a["system"])[:64], "by": "agent"}, timeout=60)


def t_look(a: dict):
    r = _call("/api/pilot/look", {"cmdr": CMDR}, timeout=20)
    if r.get("error") or not r.get("image"):
        return r if r.get("error") else {"error": "no picture came back"}
    with open(r["image"], "rb") as fh:
        data = base64.b64encode(fh.read()).decode()
    return [{"type": "image", "data": data, "mimeType": "image/jpeg"},
            {"type": "text", "text": json.dumps({"file": r["image"], "readings": r.get("readings")})}]


def t_decide(a: dict) -> dict:
    return _call("/api/pilot/decision", {"cmdr": CMDR, "choice": str(a.get("choice") or "")[:400],
                                         "why": str(a.get("why") or "")[:800]})


HANDLERS = {"state": t_state, "wait": t_wait, "order": t_order, "press": t_press, "control": t_control, "plot": t_plot, "look": t_look, "decide": t_decide}


# -------------------------------------------------------------------- mcp ---
def _send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def handle(m: dict) -> dict | None:
    mid, method = m.get("id"), m.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": (m.get("params") or {}).get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "edpilot", "version": "1.0"},
            "instructions": f"Flies CMDR {CMDR} through the Territory Advisor pilot. Locked to this commander."}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = m.get("params") or {}
        fn = HANDLERS.get(p.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "result": {"isError": True, "content": [{"type": "text", "text": "unknown tool"}]}}
        try:
            r = fn(p.get("arguments") or {})
        except Exception as e:
            r = {"error": f"{type(e).__name__}: {e}"}
        if isinstance(r, list):
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": r}}
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "isError": bool(isinstance(r, dict) and r.get("error")),
            "content": [{"type": "text", "text": json.dumps(r, default=str)}]}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is not None and method:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}}
    return None   # notifications


def main() -> None:
    if not CMDR:
        sys.stderr.write("ED_PILOT_CMDR is not set\n")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        r = handle(m)
        if r is not None:
            _send(r)


if __name__ == "__main__":
    main()
