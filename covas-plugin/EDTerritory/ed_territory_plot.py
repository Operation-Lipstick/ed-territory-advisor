"""Plot a route in the galaxy map by key presses, each step checked against Status.json, the result confirmed from
NavRoute.json. Step 3 of the stand-alone plan (docs/STANDALONE-PLAN.md), 2026-12-14.

This replaces handing the plot to COVAS:NEXT as a chat message. The key sequence is the one COVAS:NEXT's own plotter
uses (lib/actions/Plotter.py), which works on the game's default galaxy map layout:

  open    close the system map if it is open, press Galaxy map, wait for GuiFocus 6 (if that fails: Back up to
          10 times and try once more)
  search  zoom in, UI Up (to the search field; when the map was already open: Left 3 times, Right, Up first),
          UI Select, type the name, Enter
  pick    UI Right, UI Select on the first result, zoom out, wait while the map flies there (3 s plus 1 s per
          1000 ly)
  plot    hold UI Select for 1 s
  check   NavRoute.json ends at the system (or Status.json's Destination names it) within the wait plus 4 s
  close   press Galaxy map again, only when the map was closed at the start

Rules on top of that: one plot at a time and never while the autopilot flies; only in the ship, not while
charging or in hyperspace; a system that already ends the route is not plotted again, because holding Plot on it
would cancel the route; only names the keyboard can type; the game window must be in front (a player's plot
brings it forward, Claude's only when "may bring to front" is ticked).
"""
from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable

import ed_territory_act as act
import ed_territory_controls as tc

# What each character of a system name is on the keyboard. Anything else is refused.
TYPE = {" ": ["space"], "-": ["minus"], ".": ["period"], "'": ["apostrophe"], "+": ["shift", "equals"],
        "(": ["shift", "9"], ")": ["shift", "0"], "/": ["slash"]}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    TYPE[_c] = [_c]

OPEN_WAIT_S = 4.0
RETRY_OPEN_WAIT_S = 5.0
CHECK_EXTRA_S = 4.0
MAX_PLOT_LY = 20000.0
BUSY_SCREENS = {"FSS", "SAA", "codex", "orrery", "galactic power"}


class PlotError(Exception):
    pass


def type_keys(name: str) -> list[list[str]]:
    out = []
    for ch in name.lower():
        if ch not in TYPE:
            raise PlotError(f"the name has a character the plotter cannot type: {ch!r}")
        out.append(TYPE[ch])
    return out


def zoom_wait(ly: float | None) -> float:
    """How long the galaxy map takes to fly to the result: COVAS:NEXT's timing."""
    return 5.0 if ly is None else 3.0 + int(ly / 1000)


def distance(a: Any, b: Any) -> float | None:
    try:
        return math.dist([float(v) for v in a][:3], [float(v) for v in b][:3])
    except (TypeError, ValueError):
        return None


class Plotter:
    """Plots for the sensor's commanders, through the control boards' binds and key sender."""

    def __init__(self, sensor, controls: tc.Controls, coords: Callable[[str], Any] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.sensor = sensor
        self.controls = controls
        self.coords = coords or (lambda name: None)
        self.sleep = sleep
        self.log: list[str] = []
        self.hwnd = None
        # One plot at a time: self.hwnd and self.log belong to the plot in progress, and a second plot
        # (another commander, or a double click) must not swap the window under it.
        self._busy = threading.Lock()

    # ---------------------------------------------------------------- reading ---
    def _c(self, cmdr: str):
        with self.sensor.lock:
            return self.sensor.cmdrs.get(cmdr)

    def _screen(self, cmdr: str) -> str | None:
        with self.sensor.lock:
            c = self.sensor.cmdrs.get(cmdr)
            return (c.status or {}).get("screen") if c else None

    def _route(self, cmdr: str) -> list[dict]:
        core = getattr(self.sensor, "core", None)
        if not core:
            return []
        with self.sensor.lock:
            return list((core.state(cmdr).get().get("route") or {}).get("hops") or [])

    def _here(self, cmdr: str) -> dict:
        core = getattr(self.sensor, "core", None)
        if not core:
            return {}
        with self.sensor.lock:
            return dict(core.state(cmdr).get().get("location") or {})

    def _dest_name(self, cmdr: str) -> str | None:
        with self.sensor.lock:
            c = self.sensor.cmdrs.get(cmdr)
            d = (c.status or {}).get("destination") if c else None
            return (d or {}).get("name")

    def _wait(self, test: Callable[[], bool], timeout: float) -> bool:
        t0 = time.time()
        while True:
            if test():
                return True
            if time.time() - t0 >= timeout:
                return False
            self.sleep(0.1)

    # ---------------------------------------------------------------- sending ---
    def _press(self, bind_name: str, hold_ms: int = 80, gap: float = 0.08) -> None:
        name, b = self.controls.binds.usable("general", [bind_name])
        if not b:
            raise PlotError(f"{bind_name} has no keyboard or mouse bind")
        self.controls.sender.send(b, hold_ms, self.hwnd)
        self.sleep(gap)

    def _type(self, name: str) -> None:
        for keys in type_keys(name):
            self.controls.sender.send({"device": "Keyboard", "keys": keys}, 30, self.hwnd)
            self.sleep(0.03)

    def _step(self, cmdr: str, text: str) -> None:
        self.log.append(text)
        if hasattr(self.sensor, "_emit"):
            self.sensor._emit(cmdr, "plot", text, {})

    # ------------------------------------------------------------------- plot ---
    def check(self, cmdr: str | None, system: str, by: str = "player") -> tuple[str, Any]:
        """(commander, None) when a plot may start, else (commander, reason)."""
        s = self.sensor
        with s.lock:
            pick = s._pick(cmdr) if hasattr(s, "_pick") else cmdr
            c = s.cmdrs.get(pick) if pick else None
        if not c:
            return pick, "no commander yet: start the game"
        for g in ("live", "ship"):
            why = tc.gate(c, g)
            if why:
                return pick, why
        f = set(c.flags)
        if "fsd_jump" in f:
            return pick, "in hyperspace"
        if "fsd_charging" in f:
            return pick, "the drive is charging (a new plot would change the jump target)"
        screen = (c.status or {}).get("screen")
        if screen in BUSY_SCREENS:
            return pick, f"close the {screen} first"
        pilot = getattr(s, "pilot", None)
        if pilot and pilot.running.get(pick):
            return pick, f"the autopilot is flying {pilot.running[pick]['name']} (stop it first)"
        if by != "player" and (not pilot or pilot.mode(pick) != "fly"):
            return pick, f"{pick} is not in Fly mode"
        try:
            type_keys(system)
        except PlotError as e:
            return pick, str(e)
        return pick, None

    def plot(self, cmdr: str | None, system: str, by: str = "player") -> dict:
        with self._busy:
            return self._plot(cmdr, system, by)

    def _plot(self, cmdr: str | None, system: str, by: str) -> dict:
        system = " ".join(str(system or "").split())
        self.log = []
        if not system:
            return {"ok": False, "text": "no system named"}
        pick, why = self.check(cmdr, system, by)
        if why:
            return {"ok": False, "text": f"Not plotted to {system}: {why}", "system": system}
        here = self._here(pick)
        if (here.get("system") or "").lower() == system.lower():
            return {"ok": False, "text": f"Already in {system}", "system": system}
        hops = self._route(pick)
        if hops and (hops[-1].get("system") or "").lower() == system.lower():
            return {"ok": True, "text": f"The route to {system} is already plotted ({len(hops) - 1} jumps)",
                    "system": system, "jumps": len(hops) - 1, "already": True}
        ly = distance(here.get("pos"), self.coords(system))
        if ly is not None and ly > MAX_PLOT_LY:
            return {"ok": False, "text": f"Not plotted to {system}: {ly:,.0f} ly is beyond the galaxy map's "
                                         f"{MAX_PLOT_LY:,.0f} ly limit", "system": system}
        self.hwnd = self.sensor.window_of(pick)
        if not self.hwnd:
            return {"ok": False, "text": f"Not plotted to {system}: no game window found for {pick}", "system": system}
        pilot = getattr(self.sensor, "pilot", None)
        may_focus = True if by == "player" else bool(pilot and pilot.may_focus(pick))
        with tc.Sender.lock:
            if not may_focus and self.controls.sender.front() != self.hwnd:
                return {"ok": False, "text": f"Not plotted to {system}: the game is not in front "
                                             "(and may bring to front is off)", "system": system}
            if not self.controls.sender.focus(self.hwnd):
                return {"ok": False, "text": f"Not plotted to {system}: Windows would not bring the game to the front",
                        "system": system}
            try:
                return self._run(pick, system, ly)
            except (PlotError, act.NotInFront, KeyError) as e:
                self._step(pick, f"plot stopped: {e}")
                return {"ok": False, "text": f"Plot to {system} stopped: {e}", "system": system, "steps": self.log}

    def _run(self, cmdr: str, system: str, ly: float | None) -> dict:
        before = self._route(cmdr)
        screen = self._screen(cmdr)
        if screen == "system map":
            self._press("SystemMapOpen")
            if not self._wait(lambda: self._screen(cmdr) != "system map", OPEN_WAIT_S):
                raise PlotError("the system map did not close")
        was_open = self._screen(cmdr) == "galaxy map"
        if not was_open:
            self._press("GalaxyMapOpen")
            if not self._wait(lambda: self._screen(cmdr) == "galaxy map", OPEN_WAIT_S):
                self._step(cmdr, "galaxy map did not open: backing out of menus and trying again")
                for _ in range(10):
                    self._press("UI_Back", 50, 0.05)
                self._press("GalaxyMapOpen")
                if not self._wait(lambda: self._screen(cmdr) == "galaxy map", RETRY_OPEN_WAIT_S):
                    raise PlotError("the galaxy map would not open (close any menu in the game first)")
            self.sleep(0.5)
        self._step(cmdr, f"galaxy map open, searching for {system}")
        self._press("CamZoomIn", gap=0.05)
        self._press("UI_Up", gap=0.05)
        if was_open:
            for _ in range(3):
                self._press("UI_Left", gap=0.05)
            self._press("UI_Right", gap=0.05)
            self._press("UI_Up", gap=0.05)
        self._press("UI_Select", gap=0.1)
        self._type(system)
        self.controls.sender.send({"device": "Keyboard", "keys": ["enter"]}, 60, self.hwnd)
        self.sleep(0.1)
        self._press("UI_Right", gap=0.5)
        self._press("UI_Select", gap=0.05)
        wait = zoom_wait(ly)
        self._press("CamZoomOut", gap=wait)
        self._step(cmdr, f"holding plot on {system}")
        self._press("UI_Select", hold_ms=1000, gap=0.05)

        def done() -> bool:
            hops = self._route(cmdr)
            if hops and hops != before and (hops[-1].get("system") or "").lower() == system.lower():
                return True
            return (self._dest_name(cmdr) or "").lower() == system.lower()

        ok = self._wait(done, wait + CHECK_EXTRA_S)
        if not was_open:
            self._press("GalaxyMapOpen")
            self._wait(lambda: self._screen(cmdr) != "galaxy map", OPEN_WAIT_S)
        hops = self._route(cmdr)
        if not ok:
            self._step(cmdr, f"no route to {system} appeared")
            return {"ok": False, "system": system, "steps": self.log,
                    "text": f"Plot to {system} not confirmed: NavRoute.json did not change. The search may have "
                            "found another system, or the map was still moving. Check the galaxy map."}
        jumps = max(0, len(hops) - 1) if hops and (hops[-1].get("system") or "").lower() == system.lower() else None
        dist = f"{ly:,.1f} ly, " if ly is not None else ""
        text = f"Route to {system} plotted ({dist}{jumps} jumps)" if jumps is not None else \
            f"{system} targeted (no route in NavRoute.json: in range for one jump, or the route is still being written)"
        self._step(cmdr, text)
        return {"ok": True, "text": text, "system": system, "jumps": jumps, "ly": ly, "steps": self.log}
