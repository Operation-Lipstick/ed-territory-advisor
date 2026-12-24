"""Goals for the pilot: start a Claude Code session in the background that flies one commander toward a goal.

Step 4 of the live pilot (2026-12-12). The Pilot tab's Goal box calls start(); this runs

    claude -p <brief> --agent <name> --mcp-config <edpilot> --strict-mcp-config
           --allowedTools mcp__edpilot Read(./**) --permission-mode dontAsk --output-format stream-json --verbose

in the agent's folder. The session sees the game only through the edpilot tool server (ed_territory_pilot_mcp.py),
which talks to this dashboard and is locked to the one commander, so it can never send to another game. Every line
the session writes goes to %LOCALAPPDATA%\\EDPilot\\record\\<commander>\\agent\\<time>.jsonl, and its words, tool calls
and decisions go to the sensor's event feed so the Pilot tab shows them.

Each run uses the player's Claude plan. Settings (settings.json): pilot_agent_dir (the folder with
.claude/agents/<name>.md; without one a built-in brief is used), pilot_agent_name (default pilot),
pilot_agent_model (optional), pilot_agent_writable (files in that folder the session may edit; default its notes and
manual copy, autopilot-notes.md and flight-manual.md). Every other file stays read-only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "EDPilot", "agent")
TAIL = 60
WRITABLE = ["autopilot-notes.md", "flight-manual.md"]   # default pilot_agent_writable

GENERIC_BRIEF = """You fly one Elite Dangerous commander through the edpilot tools, toward the goal you are given.
You see the ship only through state, wait and look, and act only through order and press. Record every decision with
decide (what you chose and why). Prefer behaviours (face, supercruise, jump, route) over raw presses. Never press boost
in supercruise. When the goal is done, or you are stuck after trying the known ways, say so in one short report and end."""


def _claude() -> str | None:
    p = shutil.which("claude")
    if p:
        return p
    for c in (os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe"),
              os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd")):
        if os.path.exists(c):
            return c
    return None


class Runner:
    """One goal at a time per commander."""

    def __init__(self, sensor, dash_url: str, dash_key: str, settings):
        self.sensor = sensor
        self.dash_url, self.dash_key = dash_url, dash_key
        self.settings = settings            # callable returning the settings dict
        self.runs: dict[str, dict] = {}
        self.lock = threading.Lock()

    # -------------------------------------------------------------- control ---
    def start(self, cmdr: str, goal: str) -> dict:
        goal = " ".join(str(goal or "").split())[:600]
        if not goal:
            raise ValueError("write a goal first")
        if cmdr not in self.sensor.cmdrs:
            raise ValueError(f"no commander {cmdr!r}")
        with self.lock:
            r = self.runs.get(cmdr)
            if r and r["proc"].poll() is None:
                raise ValueError(f"a goal is already running for {cmdr}: stop it first")
            exe = _claude()
            if not exe:
                raise ValueError("Claude Code (the claude command) was not found on this PC")
            s = self.settings()
            folder = s.get("pilot_agent_dir") or DEFAULT_DIR
            name = s.get("pilot_agent_name") or "pilot"
            if not os.path.isdir(folder):
                folder = HERE
            has_agent = os.path.exists(os.path.join(folder, ".claude", "agents", name + ".md"))
            import ed_territory_sense as sense
            rec = os.path.join(sense.record_dir(), sense._safe(cmdr), "agent")
            os.makedirs(rec, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            cfg = os.path.join(rec, f"{stamp}-mcp.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"mcpServers": {"edpilot": {
                    "command": sys.executable if _has_std(sys.executable) else "python",
                    "args": [os.path.join(HERE, "ed_territory_pilot_mcp.py")],
                    "env": {"ED_DASH_URL": self.dash_url, "ED_DASH_KEY": self.dash_key, "ED_PILOT_CMDR": cmdr}}}}, fh)
            brief = (f"Goal from the Pilot tab: {goal}\n\nCommander: {cmdr}. You are running in the background from the "
                     "Territory Advisor dashboard. Use only the edpilot tools to see and fly the ship (state, wait, look, "
                     "order, press, decide). Call decide for every choice you make, with the reason. Call state first.")
            # Files the session may change, relative to its folder: its notes and its manual, nothing else.
            writable = [w for w in (s.get("pilot_agent_writable") or WRITABLE)
                        if isinstance(w, str) and w and ".." not in w and not os.path.isabs(w)]
            allowed = ["mcp__edpilot", "Read(./**)"] + [f"{tool}(./{w})" for w in writable for tool in ("Edit", "Write")]
            if writable:
                brief += ("\n\nYou may edit only these files in this folder: " + ", ".join(writable) +
                          ". Add what this goal taught you before you end.")
            args = [exe, "-p", brief, "--mcp-config", cfg, "--strict-mcp-config",
                    "--allowedTools", *allowed, "--permission-mode", "dontAsk",
                    "--output-format", "stream-json", "--verbose"]
            if has_agent:
                args += ["--agent", name]
            else:
                args += ["--append-system-prompt", GENERIC_BRIEF]
            if s.get("pilot_agent_model"):
                args += ["--model", str(s["pilot_agent_model"])]
            # No API keys: the session runs on the player's Claude subscription login, never on billed API tokens.
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"))
                   and k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")}
            log = open(os.path.join(rec, f"{stamp}.jsonl"), "w", encoding="utf-8")
            proc = subprocess.Popen(args, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            run = {"proc": proc, "goal": goal, "started": time.time(), "agent": name if has_agent else "built-in brief",
                   "folder": folder, "log": log.name, "tail": [], "result": None, "session": None, "cost": None}
            self.runs[cmdr] = run
            threading.Thread(target=self._read, args=(cmdr, run, log), daemon=True, name="ed-pilot-agent").start()
        self.sensor._emit(cmdr, "goal", f"goal started: {goal}", {"agent": run["agent"]})
        return self.info(cmdr)

    def stop(self, cmdr: str) -> dict:
        r = self.runs.get(cmdr)
        if r and r["proc"].poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(r["proc"].pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            r["result"] = r["result"] or "stopped from the Pilot tab"
            self.sensor._emit(cmdr, "goal", "goal stopped from the Pilot tab", {})
            if self.sensor.pilot:
                self.sensor.pilot.cancel(cmdr, "goal stopped")
        return self.info(cmdr)

    def stop_all(self) -> None:
        for c in list(self.runs):
            self.stop(c)

    def info(self, cmdr: str) -> dict | None:
        r = self.runs.get(cmdr)
        if not r:
            return None
        running = r["proc"].poll() is None
        return {"goal": r["goal"], "running": running, "for_s": round(time.time() - r["started"]),
                "agent": r["agent"], "result": r["result"], "cost_usd": r["cost"], "log": r["log"],
                "tail": r["tail"][-25:]}


    # -------------------------------------------------------------- reading ---
    def _read(self, cmdr: str, run: dict, log) -> None:
        try:
            for raw in run["proc"].stdout:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                log.write(line + "\n")
                log.flush()
                try:
                    m = json.loads(line)
                except ValueError:
                    self._say(cmdr, run, "agent", line[:300])
                    continue
                self._event(cmdr, run, m)
        finally:
            log.close()
            code = run["proc"].wait()
            if not run["result"]:
                run["result"] = f"ended (exit {code})"
            self.sensor._emit(cmdr, "goal", f"goal ended: {run['result'][:300]}", {"exit": code})

    def _event(self, cmdr: str, run: dict, m: dict) -> None:
        t = m.get("type")
        if t == "system" and m.get("subtype") == "init":
            run["session"] = m.get("session_id")
        elif t == "assistant":
            for c in (m.get("message") or {}).get("content") or []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    self._say(cmdr, run, "agent", c["text"].strip()[:600])
                elif c.get("type") == "tool_use":
                    name = str(c.get("name", "")).replace("mcp__edpilot__", "")
                    if name == "decide":
                        continue   # decide shows itself through the dashboard as a decision
                    inp = json.dumps(c.get("input") or {}, separators=(",", ":"))
                    self._say(cmdr, run, "agent_tool", f"{name} {inp[:200]}", feed=name not in ("state", "wait"))
        elif t == "result":
            run["result"] = str(m.get("result") or m.get("subtype") or "done")[:1500]
            run["cost"] = m.get("total_cost_usd")

    def _say(self, cmdr: str, run: dict, kind: str, text: str, feed: bool = True) -> None:
        run["tail"].append({"t": time.time(), "kind": kind, "text": text})
        del run["tail"][:-TAIL]
        if feed:
            self.sensor._emit(cmdr, kind, text, {})


def _has_std(exe: str) -> bool:
    """COVAS:NEXT's bundled Python can run the tool server (standard library only); a frozen exe cannot."""
    return bool(exe) and os.path.basename(exe).lower().startswith("python")
