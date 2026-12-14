"""Lock an in-system target (station, settlement, planet, star) by reading the left panel's Navigation list on
screen. Step 3 of the stand-alone plan (docs/STANDALONE-PLAN.md), 2026-12-14: the screen reading fallback, the
way COVAS:NEXT finds things by OCR.

The plain way (skills/ed-pilot/scripts/ednavlock.ps1) needs no screen: it steps down the list and locks each row
until Status.json's Destination names the target, about 2.5 s a row. This one reads the visible rows once with
the built-in Windows OCR engine (ed_territory_ocr.ps1), finds the cursor row (a solid orange bar) and the
target's row, presses Down or Up the difference, and locks:

  open     focus the game; open the left panel (FocusLeftPanel) unless GuiFocus already says it is open
  read     OCR the window; the list starts under its LOCATION header; each row's name is matched to the target
           with look-alike letters treated as one (O 0 D Q, I 1 L, S 5, B 8, Z 2, G 6), since OCR slips there
  move     UI Down or UI Up the difference; if the target is not among the visible rows, move to the last row
           and read again (the list scrolls), up to 4 pages
  lock     UI Select (the info card opens with LOCK DESTINATION highlighted), UI Select again
  check    Status.json Destination names the target within 2 s. If not, or if the list could not be read, the
           plain way from where the cursor is: lock each row in turn until it matches (up to 25 rows)
  close    UI Back, only when this opened the panel

The list is sorted by distance and changes as the ship moves, so rows are read, never counted from memory.
Read-only towards the game's files; presses keys only through the control boards' sender, in front.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import threading
import time
from typing import Any, Callable

import ed_territory_controls as tc

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ed_territory_ocr.ps1")
LOOK = str.maketrans({"0": "O", "D": "O", "Q": "O", "1": "I", "L": "I", "|": "I", "!": "I", "5": "S", "8": "B",
                      "2": "Z", "6": "G"})
MATCH = 0.78
CURSOR_FILL = 0.35
DIST = re.compile(r"^[\d.,\sIiOo]+(LS|Ls|ls|LY|ly)?$")
STEP_ROWS = 25
PAGES = 4


class TargetError(Exception):
    pass


# ----------------------------------------------------------------------- ocr ---

class Ocr:
    """One PowerShell process serving OCR requests (starting PowerShell and the engine costs about 2 s; a read
    after that about 0.5 s)."""

    def __init__(self, script: str = SCRIPT):
        self.script = script
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self) -> None:
        flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", self.script, "-Serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=flags)

    def read(self, image: str | None = None, hwnd: int | None = None, region: tuple = (0, 0, 0, 0),
             scale: float = 2.0) -> dict:
        req = {"image": image or "", "hwnd": int(hwnd or 0), "x": region[0], "y": region[1], "w": region[2],
               "h": region[3], "scale": scale}
        with self.lock:
            for attempt in (0, 1):
                if not self.proc or self.proc.poll() is not None:
                    self._start()
                try:
                    self.proc.stdin.write(json.dumps(req) + "\n")
                    self.proc.stdin.flush()
                    line = self.proc.stdout.readline()
                    if line:
                        out = json.loads(line.lstrip("﻿"))
                        if out.get("error"):
                            raise TargetError(out["error"])
                        return out
                except (OSError, ValueError):
                    pass
                self.close()
            raise TargetError("the screen reader did not answer")

    def close(self) -> None:
        if self.proc:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None


_OCR: Ocr | None = None


def ocr() -> Ocr:
    global _OCR
    if _OCR is None:
        _OCR = Ocr()
    return _OCR


# --------------------------------------------------------------------- reading ---

def norm(s: str) -> str:
    s = re.sub(r"[<>«»‹›]", " ", str(s or "")).upper()
    return re.sub(r"[^A-Z0-9|!]", "", s).translate(LOOK)


def similar(row: str, target: str) -> float:
    """How well a row read from the screen names the target, 0 to 1. Icons beside a name come out as stray
    letters around it, so the target is compared with the best-aligned part of a longer row; a row much shorter
    than the target (OCR dropped a word) scores by how much of the target it covers."""
    a, b = norm(row), norm(target)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    best = difflib.SequenceMatcher(None, a, b).ratio()
    n = len(b)
    if len(a) > n:
        for i in range(len(a) - n + 1):
            best = max(best, difflib.SequenceMatcher(None, a[i:i + n], b).ratio() - 0.02)
    elif len(a) < n:
        m = difflib.SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, n)
        best = max(best, (m.size / n) * 0.95)
    return best


def same(dest: str, target: str) -> bool:
    """Whether Status.json's Destination (exact text from the game) is the target: the same letters, or the target
    ending it ("Orbital Construction Site: Girard City" for "Girard City"). Never fuzzy, so body "A 4" is not "A 4 a"."""
    d = re.sub(r"[^a-z0-9]", "", str(dest or "").lower())
    t = re.sub(r"[^a-z0-9]", "", str(target or "").lower())
    return bool(t) and (d == t or (len(t) >= 6 and d.endswith(t)))


def rows(answer: dict) -> dict:
    """The Navigation list's visible rows from an OCR answer: {"rows": [{name, y, fill}], "cursor": index or
    None, "header": True when the LOCATION header was found}."""
    lines = answer.get("lines") or []
    W = float(answer.get("w") or 1280)
    head = None
    for ln in lines:
        t = str(ln.get("text") or "").upper()
        if "LOCATION" in t or "FILTERS" in t:
            if head is None or ln["y"] < head["y"]:
                head = ln
    if head is None:
        return {"rows": [], "cursor": None, "header": False}
    lo, hi = head["x"] - 0.02 * W, head["x"] + 0.30 * W
    cand = [ln for ln in lines if ln["y"] > head["y"] + head["h"] * 0.8 and lo <= ln["x"] <= hi
            and not DIST.match(str(ln.get("text") or "").strip()) and len(norm(ln.get("text"))) >= 2]
    cand.sort(key=lambda ln: ln["y"])
    out: list[dict] = []
    pitch = None
    for ln in cand:
        if out:
            gap = ln["y"] - out[-1]["y"]
            if gap < max(4, ln["h"] * 0.6):        # two pieces of one row
                out[-1]["name"] += " " + ln["text"]
                out[-1]["fill"] = max(out[-1]["fill"], ln.get("fill") or 0)
                continue
            if pitch and gap > pitch * 2.6:        # past the end of the list
                break
            pitch = gap if pitch is None else min(pitch, gap)
        out.append({"name": str(ln["text"]), "y": ln["y"], "fill": float(ln.get("fill") or 0)})
    cursor = None
    best = CURSOR_FILL
    for k, r in enumerate(out):
        mark = 0.3 if re.search(r"[<«‹].*[>»›]", r["name"]) else 0.0
        if r["fill"] + mark > best:
            best, cursor = r["fill"] + mark, k
    for r in out:
        r["name"] = re.sub(r"\s+", " ", re.sub(r"[<>«»‹›]", " ", r["name"])).strip()
    return {"rows": out, "cursor": cursor, "header": True}


def find(listing: dict, target: str) -> int | None:
    best, at = MATCH, None
    for k, r in enumerate(listing["rows"]):
        s = similar(r["name"], target)
        if s >= best:
            best, at = s, k
    return at


# --------------------------------------------------------------------- locking ---

class Targeter:
    """Locks in-system targets for the sensor's commanders, through the control boards' binds and key sender."""

    def __init__(self, sensor, controls: tc.Controls, reader: Callable[[int], dict] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.sensor = sensor
        self.controls = controls
        self.reader = reader or (lambda hwnd: ocr().read(hwnd=hwnd))
        self.sleep = sleep
        self.hwnd = None
        self.log: list[str] = []
        self._busy = threading.Lock()

    def _status(self, cmdr: str) -> dict:
        with self.sensor.lock:
            c = self.sensor.cmdrs.get(cmdr)
            return dict(c.status or {}) if c else {}

    def _dest(self, cmdr: str) -> str:
        return str((self._status(cmdr).get("destination") or {}).get("name") or "")

    def _press(self, bind_name: str, gap: float = 0.12, hold_ms: int = 60) -> None:
        name, b = self.controls.binds.usable("general", [bind_name])
        if not b:
            raise TargetError(f"{bind_name} has no keyboard or mouse bind")
        self.controls.sender.send(b, hold_ms, self.hwnd)
        self.sleep(gap)

    def _wait(self, test: Callable[[], bool], timeout: float) -> bool:
        t0 = time.time()
        while True:
            if test():
                return True
            if time.time() - t0 >= timeout:
                return False
            self.sleep(0.1)

    def _locked(self, cmdr: str, target: str, timeout: float = 2.0) -> bool:
        return self._wait(lambda: same(self._dest(cmdr), target), timeout)

    def check(self, cmdr: str | None, by: str = "player") -> tuple[str | None, str | None]:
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
        if "fsd_jump" in set(c.flags):
            return pick, "in hyperspace"
        screen = (c.status or {}).get("screen")
        if screen not in (None, "cockpit", "left panel"):
            return pick, f"close the {screen} first"
        pilot = getattr(s, "pilot", None)
        if by != "player" and (not pilot or pilot.mode(pick) != "fly"):
            return pick, f"{pick} is not in Fly mode"
        return pick, None

    def lock(self, cmdr: str | None, target: str, by: str = "player") -> dict:
        target = " ".join(str(target or "").split())[:80]
        if len(norm(target)) < 2:
            return {"ok": False, "text": "no target named"}
        with self._busy:
            self.log = []
            pick, why = self.check(cmdr, by)
            if why:
                return {"ok": False, "text": f"Not locked {target}: {why}"}
            if same(self._dest(pick), target):
                return {"ok": True, "text": f"{self._dest(pick)} is already the target", "already": True}
            self.hwnd = self.sensor.window_of(pick)
            if not self.hwnd:
                return {"ok": False, "text": f"Not locked {target}: no game window found for {pick}"}
            pilot = getattr(self.sensor, "pilot", None)
            may_focus = True if by == "player" else bool(pilot and pilot.may_focus(pick))
            with tc.Sender.lock:
                if not may_focus and self.controls.sender.front() != self.hwnd:
                    return {"ok": False, "text": f"Not locked {target}: the game is not in front (and may bring to front is off)"}
                if not self.controls.sender.focus(self.hwnd):
                    return {"ok": False, "text": f"Not locked {target}: Windows would not bring the game to the front"}
                opened = False
                try:
                    if self._status(pick).get("screen") != "left panel":
                        self._press("FocusLeftPanel", gap=0.3)
                        opened = True
                        if not self._wait(lambda: self._status(pick).get("screen") == "left panel", 3.0):
                            raise TargetError("the left panel did not open")
                        self.sleep(0.6)
                    r = self._by_reading(pick, target)
                    if not r:
                        r = self._by_stepping(pick, target)
                    if opened:
                        self._press("UI_Back", gap=0.2)
                    return dict(r, steps=self.log)
                except (TargetError, KeyError) as e:
                    return {"ok": False, "text": f"Lock of {target} stopped: {e}", "steps": self.log}

    def _select_lock(self) -> None:
        self._press("UI_Select", gap=0.4)
        self._press("UI_Select", gap=0.2)

    def _by_reading(self, cmdr: str, target: str) -> dict | None:
        t0 = time.time()
        for page in range(PAGES):
            try:
                listing = rows(self.reader(self.hwnd))
                if listing["header"] and find(listing, target) is None:
                    self.sleep(0.2)              # OCR sometimes drops a word: one more read of the same rows
                    again = rows(self.reader(self.hwnd))
                    if find(again, target) is not None:
                        listing = again
            except TargetError as e:
                self.log.append(f"screen reading failed: {e}")
                return None
            if not listing["header"] or not listing["rows"]:
                self.log.append("the Navigation list was not found on screen")
                return None
            cur = listing["cursor"]
            if cur is None:
                self.log.append(f"read {len(listing['rows'])} rows but not where the cursor is")
                return None
            at = find(listing, target)
            names = ", ".join(r["name"] for r in listing["rows"])
            self.log.append(f"page {page + 1}: {names}; cursor on row {cur + 1}" + (f", target on row {at + 1}" if at is not None else ""))
            if at is None:
                last = len(listing["rows"]) - 1
                if last <= cur and page:
                    break
                for _ in range(max(1, last - cur)):
                    self._press("UI_Down", gap=0.1)
                self.sleep(0.3)
                continue
            for _ in range(abs(at - cur)):
                self._press("UI_Down" if at > cur else "UI_Up", gap=0.1)
            self._select_lock()
            if self._locked(cmdr, target):
                return {"ok": True, "text": f"Locked {self._dest(cmdr)} by reading the screen in {time.time() - t0:.1f} s",
                        "how": "screen"}
            self.log.append(f"after the lock the destination is {self._dest(cmdr) or 'nothing'}")
            return None
        self.log.append("the target was not among the rows read")
        return None

    def _by_stepping(self, cmdr: str, target: str) -> dict:
        t0 = time.time()
        for i in range(STEP_ROWS + 1):
            if i:
                self._press("UI_Down", gap=0.1)
            self._select_lock()
            if self._locked(cmdr, target, 0.6):
                return {"ok": True, "text": f"Locked {self._dest(cmdr)} after {i} rows, {time.time() - t0:.1f} s",
                        "how": "stepping"}
        return {"ok": False, "text": f"No row matched {target} in {STEP_ROWS} rows. The list may be filtered."}
