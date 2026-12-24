"""edterritory: the tool server the advisor AI answers through (MCP over stdio, standard library only).

Started once by ed_territory_ai.py for the app's long-running advisor session, with ED_DASH_URL, ED_DASH_KEY and
ED_AI_ACT set (ED_AI_CMDR empty: the dashboard's selected commander). Every call goes to the Territory Advisor
dashboard. ED_AI_ACT is the session's act key: the dashboard lets control and plot count as the player's own press
(the Controls tab's gates still apply) only while the session answers a question from the player; otherwise they need
Fly mode like Claude's pilot.

Tools: game, advise, control, plot, target.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse

import ed_territory_pilot_mcp as pmcp

CMDR = os.environ.get("ED_AI_CMDR", "")
ACT = os.environ.get("ED_AI_ACT", "")
pmcp.URL = os.environ.get("ED_DASH_URL", pmcp.URL).rstrip("/")
pmcp.KEY = os.environ.get("ED_DASH_KEY", pmcp.KEY)
pmcp.CMDR = CMDR

ADVISE = ["brief", "sim", "pp", "changes", "live", "region", "targets", "next", "goal", "campaign", "plans",
          "missions", "active", "squadron", "learnings", "playbook"]


def read_only(text: str) -> bool:
    """An advisor command that only reads: known first word, and not goal start/stop or plans auto."""
    w = text.lower().split()
    if not w or w[0] not in ADVISE:
        return False
    if w[0] == "goal" and len(w) > 1:
        return False
    if w[0] == "plans" and len(w) > 1 and w[1] == "auto":
        return False
    return True


SECTIONS = ["location", "ship", "fuel", "cargo", "route", "missions", "ranks", "reputation", "powerplay", "materials",
            "engineers", "exploration", "target", "market", "outfitting", "shipyard", "modules", "locker", "backpack"]

TOOLS = [
    {"name": "game", "description": "The commander's game as it is now. With no sections: the status line (state, place, "
     "ship, fuel, cargo, jump range, next jump, target, alerts). With sections: those parts of the full game state, "
     "from: " + ", ".join(SECTIONS) + ".",
     "inputSchema": {"type": "object", "properties": {
         "sections": {"type": "string", "description": "optional comma list of sections"}}}},
    {"name": "advise", "description": "Run one of the advisor's own read-only commands and get its text. Commands: "
     "brief [SYSTEM] (factions, states and the first move there; default where the ship is), sim [SYSTEM] (30-day "
     "influence simulation), pp [SYSTEM] [reinforce|undermine|acquire] (Powerplay plan), changes (what moved since "
     "last time), live [faction NAME|power NAME] (galaxy feed), region [SYSTEM] [LY] (systems around), targets, next "
     "(next target system), goal (campaign goal progress), campaign (who we back and against whom), plans (today's "
     "plans), missions (best missions to take for the campaign), active (missions carried now, what they need and "
     "where to buy it), squadron, learnings, playbook [TOPIC].",
     "inputSchema": {"type": "object", "required": ["command"], "properties": {
         "command": {"type": "string", "description": "the command and its words, for example 'brief Sol'"}}}},
    {"name": "control", "description": "Press one control for the commander, by id, with the Controls tab's safety "
     "gates (no jump while docked, mass locked, charging or with hardpoints, gear or scoop out; no boost in "
     "supercruise; ship controls only in the ship). Toggles are confirmed from Status.json. Only when the commander "
     "asked for it in this message. Pass list=true to get every control id with its key, whether it is on and why "
     "it is blocked now.",
     "inputSchema": {"type": "object", "properties": {
         "control": {"type": "string", "description": "the control id, for example gear, hardpoints, lights"},
         "list": {"type": "boolean"}}}},
    {"name": "plot", "description": "Plot a route to a star system in the galaxy map (6 to 30 s), confirmed from "
     "NavRoute.json. Only when the commander asked for it in this message. Check the reply's system and jumps: the "
     "search can land on a similar name.",
     "inputSchema": {"type": "object", "required": ["system"], "properties": {
         "system": {"type": "string", "description": "the star system's exact name"}}}},
    {"name": "target", "description": "Lock a station, settlement, planet, star or nav beacon in the current system "
     "as the destination, from the left panel's Navigation list (reads the list on screen, else steps row by row; "
     "2 to 60 s), confirmed from Status.json. Only when the commander asked for it in this message.",
     "inputSchema": {"type": "object", "required": ["target"], "properties": {
         "target": {"type": "string", "description": "the name as the Navigation list shows it"}}}},
]


def t_game(a: dict) -> dict:
    secs = [s.strip() for s in str(a.get("sections") or "").split(",") if s.strip() in SECTIONS]
    if not secs:
        return pmcp._call("/api/game/strip?" + urllib.parse.urlencode({"cmdr": CMDR}))
    return pmcp._call("/api/game/state?" + urllib.parse.urlencode({"cmdr": CMDR, "sections": ",".join(secs)}))


def t_advise(a: dict) -> dict:
    text = " ".join(str(a.get("command") or "").split())[:200].lstrip("/")
    if not read_only(text):
        return {"error": "read-only commands only: " + ", ".join(ADVISE)}
    return pmcp._call("/api/ai/advise", {"text": text}, timeout=90)


def t_control(a: dict) -> dict:
    if a.get("list"):
        return pmcp.t_control({"list": True})
    if not a.get("control"):
        return {"error": "give a control id, or list=true"}
    return pmcp._call("/api/controls/press", {"cmdr": CMDR, "action": str(a["control"])[:40], "by": "advisor",
                                               "act": ACT}, timeout=20)


def t_plot(a: dict) -> dict:
    if not a.get("system"):
        return {"error": "give a system name"}
    return pmcp._call("/api/plot", {"cmdr": CMDR, "system": str(a["system"])[:64], "by": "advisor", "act": ACT},
                      timeout=60)


def t_target(a: dict) -> dict:
    if not a.get("target"):
        return {"error": "give a target name"}
    return pmcp._call("/api/target", {"cmdr": CMDR, "target": str(a["target"])[:80], "by": "advisor", "act": ACT},
                      timeout=90)


HANDLERS = {"game": t_game, "advise": t_advise, "control": t_control, "plot": t_plot, "target": t_target}


def handle(m: dict) -> dict | None:
    mid, method = m.get("id"), m.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": (m.get("params") or {}).get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "edterritory", "version": "1.0"},
            "instructions": "Territory Advisor: game state, the advisor's commands, controls and plotting."}}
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
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "isError": bool(isinstance(r, dict) and r.get("error")),
            "content": [{"type": "text", "text": json.dumps(r, default=str)[:20000]}]}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is not None and method:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}}
    return None


def main() -> None:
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
            pmcp._send(r)


if __name__ == "__main__":
    main()
