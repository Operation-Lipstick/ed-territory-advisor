"""Instant commands (stand-alone plan, Step 5): short orders that run at once, with no AI model.

"gear down", "lights", "deploy hardpoints", "boost", "heat sink", "pips to engines", "galaxy map",
"plot to Sol", "stop talking", "status". Typed in the dashboard's chat box now, spoken later.

The whole line must be a command (after "please" and a leading "ship" or "computer" are dropped), so
"should I boost?" is never taken as "boost". Toggles with a direction ("gear up", "lights off") press
only when the game's Status.json shows the other state, so saying "gear down" twice does not raise it.
Presses go through Controls.press as the player, with its game-state checks; plots through the Plotter.
"""
from __future__ import annotations

import re
from typing import Any, Callable

# Toggles: words, action id per place (ship, srv, foot), and the direction words. on = the lit state.
TOGGLES: list[tuple[str, dict[str, str], dict[str, bool]]] = [
    (r"(?:landing )?gear", {"ship": "gear"}, {"down": True, "up": False, "deploy": True, "retract": False}),
    (r"hardpoints?|weapons", {"ship": "hardpoints"},
     {"out": True, "deploy": True, "in": False, "away": False, "retract": False, "stow": False}),
    (r"(?:cargo )?scoop", {"ship": "scoop", "srv": "srv_cargo_scoop"},
     {"open": True, "out": True, "deploy": True, "close": False, "in": False, "retract": False}),
    (r"lights?|headlights|flash ?light|torch", {"ship": "lights", "srv": "srv_lights", "foot": "foot_flashlight"},
     {"on": True, "off": False}),
    (r"night ?vision", {"ship": "night_vision", "foot": "foot_night_vision"}, {"on": True, "off": False}),
    (r"silent running", {"ship": "silent"}, {"on": True, "off": False}),
    (r"handbrake", {"srv": "srv_handbrake"}, {"on": True, "off": False}),
    (r"drive assist", {"srv": "srv_drive_assist"}, {"on": True, "off": False}),
]
# Flight assist: the lit flag is "flight assist OFF", so the words are the other way round.
FA = (r"flight assist|fa", {"ship": "flight_assist"}, {"on": False, "off": True})
# Analysis and combat mode share one toggle: lit = analysis.
MODES = {"analysis mode": True, "analysis": True, "combat mode": False, "combat": False}

ONE_SHOTS: list[tuple[str, str]] = [
    (r"boost", "boost"),
    (r"(?:deploy |fire |use )?(?:a )?heat ?sink", "heat_sink"),
    (r"(?:fire |use )?chaff", "chaff"),
    (r"(?:use |fire )?(?:a )?shield ?cell", "shield_cell"),
    (r"(?:fire |charge |use )?ecm", "ecm"),
    (r"target(?: ahead)?|select target", "target_ahead"),
    (r"(?:target )?(?:the )?highest threat", "highest_threat"),
    (r"next (?:hostile|target|enemy)", "next_hostile"),
    (r"next subsystem|target subsystem", "next_subsystem"),
    (r"next fire ?group|switch fire ?group", "fire_group"),
    (r"(?:open (?:the )?)?galaxy map", "galaxy_map"),
    (r"(?:open (?:the )?)?system map", "system_map"),
    (r"(?:target )?next (?:jump|system)|target next jump", "next_route"),
    (r"(?:engage |charge )?(?:frame shift|fsd|hyperspace|jump)(?: drive)?|engage|punch it", "jump"),
    (r"(?:engage |enter )?supercruise", "supercruise"),
    (r"(?:open (?:the )?)?(?:fss|full spectrum scanner|scanner)", "fss"),
    (r"(?:full|all) stop|stop (?:the )?ship|throttle (?:to )?zero|zero throttle", "throttle_zero"),
    (r"(?:pips?|power) to (?:engines?|eng)", "pips_eng"),
    (r"(?:pips?|power) to (?:systems?|sys|shields?)", "pips_sys"),
    (r"(?:pips?|power) to (?:weapons?|wep|guns)", "pips_wep"),
    (r"(?:balance|reset|even) (?:the )?(?:pips?|power)", "pips_reset"),
    (r"recall (?:the )?ship|dismiss (?:the )?ship", "srv_recall"),
    (r"turret(?: view)?", "srv_turret"),
]

FILLER = re.compile(r"^(?:(?:ship|computer|covas|hey ship)[,.:!]?\s+)?(?:please\s+)?(.*?)(?:\s+please)?[.!?]*$", re.I)


def _core(text: str) -> str:
    """The line without "ship,", "please" and end punctuation, capitals kept (system names need them)."""
    t = " ".join(str(text or "").replace("’", "'").split())
    m = FILLER.match(t)
    return (m.group(1) if m else t).strip()


def parse(text: str) -> tuple[str, Any] | None:
    """('toggle', (places, want or None)), ('press', id), ('mode', bool), ('plot', name), ('target', name), ('stop', None),
    ('say', text), ('status', None), or None when the line is not an instant command."""
    core = _core(text)
    t = core.lower()
    if not t or len(t) > 80:
        return None
    m = (re.fullmatch(r"(?:plot|lay in|set)(?: a)?(?: (?:route|course))?(?: to| for)? (.+)", core, re.I)
         or re.fullmatch(r"(?:route|course|navigate) to (.+)", core, re.I))
    if m:
        return ("plot", m.group(1).strip())
    # An in-system target from the Navigation list ("target ahead" and the other combat phrases stay presses).
    m = (re.fullmatch(r"lock(?: on| onto| destination| course for)? (.+)", core, re.I)
         or re.fullmatch(r"target (?:the )?(?:station|starport|port|outpost|base|settlement|planet|moon|body|"
                         r"beacon|nav beacon) (.+)", core, re.I))
    if m and m.group(1).strip().lower() not in ("target", "it", "that", "on", "this"):
        return ("target", m.group(1).strip())
    if re.fullmatch(r"stop talking|shut up|be quiet|quiet|silence|enough|stop speaking", t):
        return ("stop", None)
    if re.fullmatch(r"status|status report|report|where am i|ship status", t):
        return ("status", None)
    for words, on in MODES.items():
        if re.fullmatch(rf"(?:switch to |go to |enter )?{words}", t):
            return ("mode", on)
    for pattern, places, dirs in TOGGLES + [FA]:
        d = "|".join(map(re.escape, dirs))
        m = (re.fullmatch(rf"(?:toggle |turn |switch )?(?:the )?(?:{pattern})(?: (?P<d>{d}))?", t)
             or re.fullmatch(rf"(?:turn |switch )?(?P<d>{d}) (?:the )?(?:{pattern})", t))
        if m:
            return ("toggle", (places, dirs[m.group("d")] if m.group("d") else None))
    for pattern, aid in ONE_SHOTS:
        if re.fullmatch(rf"(?:{pattern})", t):
            return ("press", aid)
    return None


class Commands:
    def __init__(self, controls_fn: Callable[[], Any], plot_fn: Callable[[str, str | None], dict],
                 voice_fn: Callable[[], Any] | None = None, strip_fn: Callable[[str | None], dict] | None = None,
                 target_fn: Callable[[str, str | None], dict] | None = None):
        self.target_fn = target_fn
        self.controls_fn = controls_fn
        self.plot_fn = plot_fn
        self.voice_fn = voice_fn or (lambda: None)
        self.strip_fn = strip_fn or (lambda cmdr: {})

    def run(self, text: str, cmdr: str | None = None) -> dict | None:
        """Runs the line if it is an instant command: {ok, text, command}. None when it is not one."""
        p = parse(text)
        if not p:
            return None
        kind, arg = p
        try:
            out = getattr(self, "_" + kind)(arg, cmdr)
        except Exception as e:  # noqa: BLE001  a command must answer, not crash the chat box
            out = {"ok": False, "text": f"That did not work: {type(e).__name__}: {e}"}
        out["command"] = kind
        voice = self.voice_fn()
        if voice and kind != "stop" and out.get("text"):
            voice.react("command", out["text"], cmdr)
        return out

    # -------------------------------------------------------------- kinds ---
    def _board(self, cmdr: str | None) -> dict:
        return self.controls_fn().boards(cmdr)

    @staticmethod
    def _row(board: dict, aid: str) -> dict | None:
        for g in board.get("groups") or []:
            for a in g["actions"]:
                if a["id"] == aid:
                    return a
        return None

    def _press_id(self, aid: str, cmdr: str | None) -> dict:
        r = self.controls_fn().press(cmdr, aid, "player")
        return {"ok": bool(r.get("ok")), "text": r.get("text") or r.get("error") or ""}

    def _press(self, aid: str, cmdr: str | None) -> dict:
        b = self._board(cmdr)
        if not b.get("commander"):
            return {"ok": False, "text": "No commander yet: start the game."}
        return self._press_id(aid, b["commander"])

    def _toggle(self, arg: tuple[dict, bool | None], cmdr: str | None) -> dict:
        places, want = arg
        b = self._board(cmdr)
        if not b.get("commander"):
            return {"ok": False, "text": "No commander yet: start the game."}
        aid = places.get(b.get("where") or "")
        if not aid:
            here = {"ship": "in the ship", "srv": "in the SRV", "foot": "on foot"}.get(b.get("where"), "here")
            return {"ok": False, "text": f"That control is not available {here}."}
        row = self._row(b, aid) or {}
        if want is not None and row.get("lit") is not None and bool(row["lit"]) == want:
            return {"ok": True, "text": f"{row.get('label', aid)} already {'on' if want else 'off'}.".replace(
                "Landing gear already on", "Landing gear already down").replace(
                "Landing gear already off", "Landing gear already up"), "unchanged": True}
        return self._press_id(aid, b["commander"])

    def _mode(self, analysis: bool, cmdr: str | None) -> dict:
        return self._toggle(({"ship": "hud_mode"}, analysis), cmdr)

    def _plot(self, name: str, cmdr: str | None) -> dict:
        r = self.plot_fn(name, cmdr)
        return {"ok": bool(r.get("ok")), "text": r.get("text") or r.get("error") or ""}

    def _target(self, name: str, cmdr: str | None) -> dict:
        if self.target_fn:
            r = self.target_fn(name, cmdr)
        else:
            import ed_territory_sense as tsense
            s = tsense.shared()
            pick = s._pick(cmdr)
            r = s.targeter().lock(pick, name, "player") if pick and s.window_of(pick) else \
                {"ok": False, "text": "No game window found: start the game first."}
        return {"ok": bool(r.get("ok")), "text": r.get("text") or r.get("error") or ""}

    def _stop(self, _arg, cmdr: str | None) -> dict:
        v = self.voice_fn()
        if v:
            v.stop()
        return {"ok": True, "text": "Quiet."}

    def _status(self, _arg, cmdr: str | None) -> dict:
        s = self.strip_fn(cmdr) or {}
        if not s.get("commander"):
            return {"ok": False, "text": "No commander yet: start the game."}
        bits = [f"{s['commander']}"]
        where = s.get("station") or s.get("settlement") or s.get("body")
        if s.get("system"):
            bits.append(f"in {s['system']}" + (f", at {where}" if where else ""))
        if s.get("state"):
            bits.append(str(s["state"]))
        if s.get("fuel_t") is not None and s.get("tank_t"):
            bits.append(f"fuel {s['fuel_t']:.1f} of {s['tank_t']:.0f} t")
        if s.get("hull") is not None:
            h = s["hull"]
            bits.append(f"hull {round(h * 100) if h <= 1 else round(h)}%")
        if s.get("next_system") and s.get("route_left"):
            bits.append(f"{s['route_left']} jumps left, next {s['next_system']}")
        alerts = s.get("alerts") or {}
        if alerts:
            bits.append("alerts: " + "; ".join(alerts.values() if isinstance(alerts, dict) else map(str, alerts)))
        return {"ok": True, "text": ", ".join(bits) + "."}
