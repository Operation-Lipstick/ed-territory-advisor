"""Safe routes: a jump route scored by the threat of every jump, for this
commander in particular.

Your standing comes from your own journal: which power you are pledged to
(with rank and merits), your reputation with the superpowers and with every
faction you have met, crimes you have not paid off, and where you were
interdicted, attacked or killed lately. Each system then gets a threat score
from 0 to 100 with its reasons: rival Powerplay territory (only when you are
pledged; worse in strongholds and fortified systems and for the campaign's
enemy power), a controlling faction that is the campaign's enemy, hostile to
you or has you wanted, low superpower reputation, Anarchy (no security), wars
and your own recent trouble there.

The search runs over the systems in the map data (populated systems), one
jump at a time within the ship's jump range, and a jump costs more the higher
its threat. So it takes the least threatening route, and every jump on it
says how threatening it is and why. Runs of low threat hops are joined into
legs the commander plots one at a time; a leg is only joined while its
straight line keeps clear of threatening systems, because the game plots its
own route between the ends.

Nothing here is a promise. Unpopulated systems are not in the data, other
commanders go where they like, and the game's own plotter picks the stars
inside each leg. Every answer carries that note.
"""
from __future__ import annotations

import calendar
import glob
import heapq
import json
import math
import os
import threading
import time
from typing import Any

import ed_territory_core as core
import ed_territory_live as live
import ed_territory_map as tmap

NOTE = ("Safe routes try to avoid enemy factions and powers. They can take more jumps, and safety "
        "is not guaranteed: it is space after all. Sometimes there is no way round.")
THREAT_COST = 40.0         # a jump at threat 100 counts as this many extra jumps
WEIGHT = 1.25              # weighted A*: a little longer than the best route, found far faster
MAX_EXPAND = 120_000
MAX_SECONDS = 8.0
JUMP_DEFAULT = 30.0
JUMP_MIN, JUMP_MAX = 5.0, 120.0
MAX_LEG_JUMPS = 40         # a joined leg never runs past this many jumps
POWER_MODES = ("rivals", "enemy", "none")
LONG_TRIP = 1500.0         # light years: past this the trip leaves populated space, where the search has no stars
LEVELS = ((10, "low"), (25, "moderate"), (50, "high"), (101, "extreme"))
DANGER = 25                # threat from here up counts as a dangerous jump (high or extreme)

# Threat weights, in points out of 100.
PP_STATE_THREAT = {"Stronghold": 35, "Fortified": 25, "Exploited": 15}
PP_UNKNOWN = 15
ENEMY_POWER_EXTRA = 10     # the campaign's enemy power, whose agents look for us in particular
UNPLEDGED_SHARE = 0.25     # power agents mostly leave unpledged commanders alone
REP_HOSTILE, REP_UNFRIENDLY = -35.0, -10.0
INCIDENT_DAYS = 30
JOURNAL_FILES = 60

_cache: dict[str, Any] = {}
_lock = threading.Lock()
CACHE_TTL = 120.0
_standing_cache: dict[str, Any] = {}


def level(score: float) -> str:
    for top, name in LEVELS:
        if score < top:
            return name
    return "extreme"


def ship_jump_range() -> float | None:
    """The ship's laden jump range from the newest Loadout event, if any."""
    try:
        ev = core.last_event({"Loadout"}, max_files=5)
    except Exception:
        return None
    try:
        v = float((ev or {}).get("MaxJumpRange") or 0)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if JUMP_MIN <= v <= 500 else None


# ------------------------------------------------------------- standing ---

STANDING_EVENTS = ('"event":"Powerplay"', '"event":"PowerplayJoin"', '"event":"PowerplayLeave"',
                   '"event":"PowerplayDefect"', '"event":"Reputation"', '"event":"FSDJump"', '"event":"Location"',
                   '"event":"CarrierJump"', '"event":"CommitCrime"', '"event":"PayBounties"', '"event":"PayFines"',
                   '"event":"Interdicted"', '"event":"UnderAttack"', '"event":"Died"', '"event":"EscapeInterdiction"',
                   '"event":"Resurrect"')


def _ts(s: Any) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, OverflowError):
        return 0.0


def standing(data_dir: str | None = None) -> dict:
    """This commander's standing, read from the newest journals (oldest first,
    so later events win): pledge, superpower and faction reputation, unpaid
    crimes, and recent trouble by system."""
    files = sorted(glob.glob(os.path.join(core.journal_dir(), "Journal.*.log")), key=os.path.getmtime)[-JOURNAL_FILES:]
    try:
        key = tuple((f, os.path.getmtime(f), os.path.getsize(f)) for f in files)
    except OSError:
        key = ()
    hit = _standing_cache.get("k")
    if hit and hit[0] == key:
        return _with_campaign(hit[1], data_dir)
    s: dict[str, Any] = {"pledged": None, "rank": None, "merits": None, "pledged_since": None,
                         "superpower": {}, "factions": {}, "wanted": {}, "incidents": {}, "files": len(files)}
    here = None
    cutoff = time.time() - INCIDENT_DAYS * 86400
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = [ln for ln in fh if any(k in ln for k in STANDING_EVENTS)]
        except OSError:
            continue
        for ln in lines:
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            name = ev.get("event")
            if name in ("FSDJump", "Location", "CarrierJump"):
                here = ev.get("StarSystem") or here
                for f in ev.get("Factions") or []:
                    if isinstance(f, dict) and f.get("Name") and isinstance(f.get("MyReputation"), (int, float)):
                        s["factions"][f["Name"].lower()] = {"name": f["Name"], "rep": round(float(f["MyReputation"]), 1)}
            elif name == "Powerplay":
                s["pledged"] = tmap.canonical_power(ev.get("Power"))
                s["rank"], s["merits"] = ev.get("Rank"), ev.get("Merits")
                s["pledged_since"] = ev.get("TimePledged")
            elif name == "PowerplayJoin":
                s["pledged"], s["rank"], s["merits"] = tmap.canonical_power(ev.get("Power")), 1, 0
            elif name == "PowerplayLeave":
                s["pledged"], s["rank"], s["merits"] = None, None, None
            elif name == "PowerplayDefect":
                s["pledged"], s["rank"], s["merits"] = tmap.canonical_power(ev.get("ToPower")), 1, 0
            elif name == "Reputation":
                s["superpower"] = {k: round(float(ev[k]), 1) for k in ("Federation", "Empire", "Alliance", "Independent")
                                   if isinstance(ev.get(k), (int, float))}
            elif name == "CommitCrime":
                fac = ev.get("Faction")
                if fac and (ev.get("Bounty") or ev.get("Fine")):
                    w = s["wanted"].setdefault(fac.lower(), {"name": fac, "bounty": 0, "fine": 0})
                    w["bounty"] += int(ev.get("Bounty") or 0)
                    w["fine"] += int(ev.get("Fine") or 0)
            elif name == "Resurrect":
                # Dying settles your fines and bounties: they are charged in the
                # rebuy (Cost), so nobody has you wanted afterwards.
                s["wanted"] = {}
            elif name in ("PayBounties", "PayFines"):
                if ev.get("AllFines"):
                    s["wanted"] = {}
                for fac in [ev.get("Faction")] + [f for f in ev.get("Factions") or [] if isinstance(f, str)]:
                    if fac:
                        s["wanted"].pop(fac.lower(), None)
            elif name in ("Interdicted", "UnderAttack", "Died") and here and _ts(ev.get("timestamp")) >= cutoff:
                if name == "UnderAttack" and ev.get("Target") not in (None, "You"):
                    continue
                kind = {"Interdicted": "interdicted", "UnderAttack": "attacked", "Died": "died"}[name]
                inc = s["incidents"].setdefault(here.lower(), {"system": here, "interdicted": 0, "attacked": 0, "died": 0,
                                                              "by_player": 0, "last": ""})
                inc[kind] += 1
                if name == "Interdicted" and ev.get("IsPlayer"):
                    inc["by_player"] += 1
                inc["last"] = str(ev.get("timestamp") or "")[:20]
    _standing_cache["k"] = (key, s)
    return _with_campaign(s, data_dir)


def _with_campaign(s: dict, data_dir: str | None) -> dict:
    """The journal's pledge, or the campaign's power when the journal has none."""
    out = dict(s)
    out["pledge_from"] = "journal" if s["pledged"] else None
    if not s["pledged"]:
        camp = core.load_campaign(data_dir)
        p = tmap.canonical_power(camp.get("our_power"))
        if p:
            out["pledged"], out["pledge_from"] = p, "campaign"
    return out


def power_relations(st: dict, avoid: list[str]) -> list[dict]:
    """Where you stand with each power."""
    rows = []
    for p in tmap.POWERS:
        if st.get("pledged") == p:
            rel = "yours"
            why = (f"Pledged, rank {st['rank']}, {st['merits']:,} merits" if isinstance(st.get("rank"), int)
                   and isinstance(st.get("merits"), int) else "Pledged") + (
                   " (from the campaign settings; no pledge seen in the journal)" if st.get("pledge_from") == "campaign" else "")
        elif st.get("pledged"):
            rel = "rival"
            why = "Its agents can treat you as an enemy in its territory, as a commander pledged to another power."
        else:
            rel = "neutral"
            why = "You are not pledged, so its agents mostly leave you alone."
        rows.append({"power": p, "relation": rel, "why": why, "avoided": p in avoid})
    return rows


def standing_summary(data_dir: str | None = None, powers: str = "rivals", factions: bool = True) -> dict:
    """Standing for the map's settings: power relations, superpower
    reputation, hostile factions, unpaid crimes and recent trouble."""
    st = standing(data_dir)
    en = enemies(data_dir, powers, factions, st)
    hostile = sorted((v for v in st["factions"].values() if v["rep"] <= REP_UNFRIENDLY), key=lambda v: v["rep"])[:25]
    inc = sorted(st["incidents"].values(), key=lambda v: v["last"], reverse=True)[:15]
    return {"pledged": st["pledged"], "pledge_from": st["pledge_from"], "rank": st["rank"], "merits": st["merits"],
            "powers": power_relations(st, en["powers"]), "superpower": st["superpower"],
            "hostile_factions": [{"name": v["name"], "rep": v["rep"], "level": "hostile" if v["rep"] <= REP_HOSTILE
                                  else "unfriendly"} for v in hostile],
            "wanted": list(st["wanted"].values())[:25], "incidents": inc, "journals": st["files"]}


# ---------------------------------------------------------------- systems ---

def _systems(data_dir: str | None) -> dict:
    """Every system with a position: coordinates, power and its state, and the
    controlling faction with its government and allegiance; cached briefly."""
    path = live.db_path(data_dir)
    empty = {"n": [], "x": [], "y": [], "z": [], "pw": [], "ps": [], "ctl": [], "ctln": [], "gov": [], "alg": [],
             "war": set(), "idx": {}}
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return empty
    key = data_dir or ""
    with _lock:
        hit = _cache.get(key)
        if hit and (hit["mtime"] == mtime or time.time() - hit["t"] < CACHE_TTL):
            return hit["data"]
    conn = live.connect(data_dir)
    try:
        rows = conn.execute("SELECT name, x, y, z, power, controller, pp_state FROM systems "
                            "WHERE x IS NOT NULL AND y IS NOT NULL AND z IS NOT NULL").fetchall()
        facs = {r[0]: (r[1] or "", r[2] or "") for r in conn.execute("SELECT name_lc, government, allegiance FROM factions")}
    finally:
        conn.close()
    d = {k: (v if not isinstance(v, (list, dict, set)) else type(v)()) for k, v in empty.items()}
    d["war"] = _wars(data_dir)
    for name, x, y, z, power, ctl, ps in rows:
        if not isinstance(name, str):
            continue
        gov, alg = facs.get((ctl or "").lower(), ("", ""))
        d["idx"][name.lower()] = len(d["n"])
        d["n"].append(name)
        d["x"].append(float(x)); d["y"].append(float(y)); d["z"].append(float(z))
        d["pw"].append(tmap.canonical_power(power) if power else None)
        d["ps"].append(ps or None)
        d["ctl"].append((ctl or "").lower())
        d["ctln"].append(ctl or "")
        d["gov"].append(gov or "")
        d["alg"].append(alg or "")
    with _lock:
        _cache[key] = {"mtime": mtime, "t": time.time(), "data": d}
    return d


_war_cache: dict[str, Any] = {}
WAR_TTL = 1800.0   # faction states change at the daily tick, and this scan is slow


def _wars(data_dir: str | None) -> set:
    """Systems with a war or civil war on, cached for half an hour."""
    key = data_dir or ""
    hit = _war_cache.get(key)
    if hit and time.time() - hit[0] < WAR_TTL:
        return hit[1]
    conn = live.connect(data_dir)
    try:
        war = {r[0] for r in conn.execute("SELECT DISTINCT system_lc FROM presence WHERE state LIKE '%War%'")}
    finally:
        conn.close()
    _war_cache[key] = (time.time(), war)
    return war


def warm(data_dir: str | None = None) -> None:
    """Load the systems in the background, so the first safe route is quick."""
    threading.Thread(target=lambda: _systems(data_dir), daemon=True).start()


def enemies(data_dir: str | None, powers: str = "rivals", factions: bool = True, st: dict | None = None) -> dict:
    """Who counts as an enemy: powers (every power but the one you are pledged
    to, only the campaign's enemy power, or none) and factions (the target
    faction and the factions our plans are unseating)."""
    camp = core.load_campaign(data_dir)
    st = st or standing(data_dir)
    ours = st.get("pledged")
    target = tmap.canonical_power(camp.get("target_power"))
    if powers == "rivals" and ours:
        pw = [p for p in tmap.POWERS if p != ours]
    elif powers in ("rivals", "enemy") and target:
        pw = [target]
    else:
        pw = []
    fac: list[str] = []
    if factions:
        if camp.get("target_faction"):
            fac.append(tmap.core_clean(camp["target_faction"], 80))
        for p in (camp.get("plans") or {}).values():
            if isinstance(p, dict) and p.get("unseat") and p.get("status") in ("active", "queued"):
                fac.append(tmap.core_clean(p["unseat"], 80))
    fac = [f for f in dict.fromkeys(fac) if f]
    why = []
    if powers == "rivals" and not ours:
        why.append("You are not pledged to a power, so only the target power is avoided" if target
                   else "You are not pledged and no target power is set, so no powers are avoided")
    return {"powers": pw, "factions": fac, "our_power": ours, "target_power": target, "notes": why}


class Threat:
    """Scores systems for one commander and one set of avoid settings."""

    def __init__(self, D: dict, st: dict, en: dict):
        self.D, self.st, self.en = D, st, en
        self.epw = set(en["powers"])
        self.efac = {f.lower(): f for f in en["factions"]}
        self.pledged = st.get("pledged")
        self.target_power = en.get("target_power")
        self.rep = st["factions"]
        self.wanted = st["wanted"]
        self.sup = st["superpower"]
        self.inc = st["incidents"]

    def score(self, i: int, reasons: list | None = None) -> int:
        D = self.D
        s = 0.0

        def add(points: float, why: str) -> None:
            nonlocal s
            s += points
            if reasons is not None:
                reasons.append(why)

        pw = D["pw"][i]
        if pw and pw == self.pledged:
            if reasons is not None:
                reasons.append(f"{pw} territory, your own power")
        elif pw and pw in self.epw:
            ps = D["ps"][i]
            base = PP_STATE_THREAT.get(ps, PP_UNKNOWN)
            extra = ENEMY_POWER_EXTRA if pw == self.target_power else 0
            what = f"{pw} territory" + (f" ({ps.lower()})" if ps else "") + (", the campaign's enemy power" if extra else "")
            if self.pledged:
                add(base + extra, f"{what}: its agents hunt commanders pledged to other powers")
            else:
                add((base + extra) * UNPLEDGED_SHARE, f"{what}: you are not pledged, so the risk is small")
        ctl = D["ctl"][i]
        if ctl:
            cname = D["ctln"][i]
            if ctl in self.efac:
                add(25, f"held by {cname}, the campaign's enemy")
            r = self.rep.get(ctl)
            if r and r["rep"] <= REP_HOSTILE:
                add(35, f"{cname} is hostile to you ({r['rep']:g}): its security attacks on sight")
            elif r and r["rep"] <= REP_UNFRIENDLY:
                add(10, f"{cname} is unfriendly to you ({r['rep']:g})")
            w = self.wanted.get(ctl)
            if w:
                add(30 if w["bounty"] else 10, f"you are {'wanted' if w['bounty'] else 'fined'} by {cname}")
            alg = D["alg"][i]
            sup = self.sup.get(alg) if alg in ("Federation", "Empire", "Alliance") else None
            if isinstance(sup, (int, float)) and sup <= REP_HOSTILE:
                add(15, f"{alg} system and your {alg} reputation is hostile ({sup:g})")
            elif isinstance(sup, (int, float)) and sup <= REP_UNFRIENDLY:
                add(5, f"{alg} system and your {alg} reputation is low ({sup:g})")
            if D["gov"][i] == "Anarchy":
                add(15, "Anarchy: no system security, pirates")
        name_lc = D["n"][i].lower()
        if name_lc in D["war"]:
            add(10, "a war is on here: conflict zones and patrols")
        inc = self.inc.get(name_lc)
        if inc:
            pts = min(40, 15 * inc["interdicted"] + 10 * inc["attacked"] + 25 * inc["died"] + 10 * inc["by_player"])
            bits = [f"{inc[k]} {k}" for k in ("interdicted", "attacked", "died") if inc[k]]
            add(pts, f"your trouble here in the last {INCIDENT_DAYS} days: {', '.join(bits)}"
                + (f" ({inc['by_player']} by players)" if inc["by_player"] else ""))
        return int(min(100, round(s)))

    def hop(self, i: int) -> dict:
        D = self.D
        why: list[str] = []
        sc = self.score(i, why)
        return {"name": D["n"][i], "x": round(D["x"][i], 2), "y": round(D["y"][i], 2), "z": round(D["z"][i], 2),
                "threat": sc, "level": level(sc), "why": why, "enemy": sc >= DANGER}


def _clamp_jump(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    return max(JUMP_MIN, min(JUMP_MAX, f))


def threat_of(names: list[str], data_dir: str | None = None, powers: str = "rivals", factions: bool = True) -> dict:
    """Threat for a few named systems, for the mission board."""
    D = _systems(data_dir)
    st = standing(data_dir)
    T = Threat(D, st, enemies(data_dir, powers, factions, st))
    out = {}
    for n in names:
        i = D["idx"].get(str(n).lower())
        if i is not None:
            h = T.hop(i)
            out[n] = {"threat": h["threat"], "level": h["level"], "why": h["why"]}
    return out


def _counts(hops: list[dict]) -> str:
    by = {}
    for h in hops:
        by[h["level"]] = by.get(h["level"], 0) + 1
    return ", ".join(f"{by[k]} {k}" for _, k in LEVELS if by.get(k))


def plan(dest: Any, data_dir: str | None = None, powers: Any = "rivals", factions: Any = True,
         jump: Any = None, here: dict | None = None) -> dict:
    """A route from where the commander is to `dest` (a system in the map
    data) with the least threat. `here` is {name, x, y, z}; read from the
    journal when left out."""
    name = tmap.check_plot_name(dest, data_dir)
    if not name:
        return {"ok": False, "error": "Refused: not a known system name."}
    powers = powers if powers in POWER_MODES else "rivals"
    if here is None:
        here = tmap.current_route().get("here")
    if not here or not all(isinstance(here.get(k), (int, float)) for k in ("x", "y", "z")):
        return {"ok": False, "error": "Your position is not known yet. Jump once with the game running so the journal shows it.",
                "note": NOTE}
    ship = ship_jump_range()
    J = _clamp_jump(jump) or (min(ship, JUMP_MAX) if ship else None) or JUMP_DEFAULT
    jump_from = "set" if _clamp_jump(jump) else ("ship" if ship else "default")
    st = standing(data_dir)
    en = enemies(data_dir, powers, factions is not False, st)
    D = _systems(data_dir)
    t = D["idx"].get(name.lower())
    if t is None:
        return {"ok": False, "error": "That system has no position in the map data."}
    X, Y, Z, N = D["x"], D["y"], D["z"], len(D["n"])
    T = Threat(D, st, en)
    threat = bytearray(T.score(i) for i in range(N))
    hostile = bytearray(1 if v >= DANGER else 0 for v in threat)

    sx, sy, sz = float(here["x"]), float(here["y"]), float(here["z"])
    s_idx = D["idx"].get(str(here.get("name") or "").lower())
    tx, ty, tz = X[t], Y[t], Z[t]
    direct_ly = math.dist((sx, sy, sz), (tx, ty, tz))
    direct_jumps = max(1, math.ceil(direct_ly / J))
    dest_hop = T.hop(t)
    base = {"ok": True, "system": name, "from": here.get("name") or "your position", "jump_ly": round(J, 2),
            "jump_from": jump_from, "direct_ly": round(direct_ly, 1), "direct_jumps": direct_jumps,
            "avoid": {"powers": en["powers"], "factions": en["factions"], "notes": en["notes"]},
            "pledged": st.get("pledged"), "pledge_from": st.get("pledge_from"),
            "dest": dest_hop, "dest_enemy": "; ".join(dest_hop["why"]) if dest_hop["threat"] >= LEVELS[0][0] else None,
            "note": NOTE}
    if s_idx == t:
        return dict(base, mode="here", hops=[], legs=[], jumps=0, enemy_hops=[], max_threat=0,
                    summary=f"You are already in {name}.")

    def direct(summary: str) -> dict:
        near = _near_line(D, hostile, (sx, sy, sz), (tx, ty, tz), J, t)
        return dict(base, mode="direct", jumps=direct_jumps, hops=[dest_hop], legs=[dest_hop],
                    enemy_hops=[T.hop(i) for i in near[:12]], max_threat=dest_hop["threat"],
                    summary=summary + (f" {len(near)} dangerous systems lie near its line." if near
                                       else " No dangerous systems lie near its line."))

    if direct_ly > LONG_TRIP:
        return direct(f"A {direct_ly:,.0f} ly trip leaves populated space, which is all safe routes know, so this is the "
                      "game's own route. To leave safely, plot a safe route to a quiet system on the edge of the bubble first.")

    # Grid of every system, cell size one jump, for neighbour lookups.
    cell = J
    grid: dict[tuple[int, int, int], list[int]] = {}
    for i in range(N):
        grid.setdefault((int(X[i] // cell), int(Y[i] // cell), int(Z[i] // cell)), []).append(i)
    J2 = J * J
    START = N   # a virtual node for where the commander is (it may be no system in the data)
    step = [1.0 + THREAT_COST * v / 100.0 for v in threat]
    step[t] = 1.0   # the destination is where you are going anyway; its threat is reported, not avoided

    def pos(i: int) -> tuple[float, float, float]:
        return (sx, sy, sz) if i == START else (X[i], Y[i], Z[i])

    def h(i: int) -> float:
        px, py, pz = pos(i)
        return math.sqrt((px - tx) ** 2 + (py - ty) ** 2 + (pz - tz) ** 2) / J

    g = {START: 0.0}
    came: dict[int, int] = {}
    openq = [(WEIGHT * h(START), 0.0, START)]
    closed = set()
    t0, found, expanded = time.time(), False, 0
    while openq:
        f, gc, u = heapq.heappop(openq)
        if u in closed:
            continue
        if u == t:
            found = True
            break
        closed.add(u)
        expanded += 1
        if expanded > MAX_EXPAND or (expanded % 2000 == 0 and time.time() - t0 > MAX_SECONDS):
            break
        ux, uy, uz = pos(u)
        cx, cy, cz = int(ux // cell), int(uy // cell), int(uz // cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for v in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        if v in closed or v == s_idx:
                            continue
                        ddx, ddy, ddz = X[v] - ux, Y[v] - uy, Z[v] - uz
                        if ddx * ddx + ddy * ddy + ddz * ddz > J2:
                            continue
                        ng = gc + step[v]
                        if ng < g.get(v, 1e18):
                            g[v] = ng
                            came[v] = u
                            heapq.heappush(openq, (ng + WEIGHT * h(v), ng, v))

    if not found:
        too_long = expanded > MAX_EXPAND or time.time() - t0 > MAX_SECONDS
        return direct("No safe route found (" + ("the search ran too long" if too_long
                      else "the route leaves the populated systems this map knows") + "). This is the game's own route.")

    path = []
    v = t
    while v != START:
        path.append(v)
        v = came[v]
    path.reverse()
    hops = [T.hop(i) for i in path]
    enemy_hops = [hp for hp, i in zip(hops, path) if hostile[i] and i != t]
    legs = _legs(D, hostile, path, (sx, sy, sz), J, t)
    extra = len(path) - direct_jumps
    on_way = hops[:-1]
    worst = max(on_way, key=lambda hp: hp["threat"]) if on_way else None
    mode = "exposed" if enemy_hops else "safe"
    if enemy_hops:
        summary = (f"No fully safe route: {len(enemy_hops)} of {len(path)} jumps are dangerous. "
                   f"This is the least threatening way.")
    else:
        summary = (f"{len(path)} jumps with no dangerous ones"
                   + (f" ({extra} more than the direct route)." if extra > 0 else ", no more than the direct route."))
    if on_way:
        summary += f" Threat on the way: {_counts(on_way)}; highest {worst['level']} at {worst['name']}."
    if dest_hop["threat"]:
        summary += f" {name} itself is {dest_hop['level']} threat."
    return dict(base, mode=mode, jumps=len(path), extra_jumps=max(0, extra), hops=hops,
                legs=[hops[k] for k in legs], enemy_hops=enemy_hops,
                max_threat=worst["threat"] if worst else 0, summary=summary)


def _hostile_grid(D: dict, hostile: bytearray, cell: float) -> dict:
    hg: dict[tuple[int, int, int], list[int]] = {}
    for i, hv in enumerate(hostile):
        if hv:
            hg.setdefault((int(D["x"][i] // cell), int(D["y"][i] // cell), int(D["z"][i] // cell)), []).append(i)
    return hg


def _clear(D: dict, hg: dict, a: tuple, b: tuple, clear: float, skip: int) -> bool:
    """True when no dangerous system lies within `clear` light years of the line a-b."""
    L = math.dist(a, b)
    steps = max(1, int(L / (clear * 0.8)) + 1)
    X, Y, Z = D["x"], D["y"], D["z"]
    c2 = clear * clear
    for k in range(steps + 1):
        f = k / steps
        px, py, pz = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f
        cx, cy, cz = int(px // clear), int(py // clear), int(pz // clear)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for i in hg.get((cx + dx, cy + dy, cz + dz), ()):
                        if i != skip and (X[i] - px) ** 2 + (Y[i] - py) ** 2 + (Z[i] - pz) ** 2 <= c2:
                            return False
    return True


def _legs(D: dict, hostile: bytearray, path: list[int], start: tuple, J: float, t: int) -> list[int]:
    """Positions in `path` where each plotted leg ends. A leg grows while the
    line from its start to the next hop keeps clear of dangerous systems by
    half a jump, so the game's plotter has no reason to pass through one."""
    clear = max(8.0, J * 0.5)
    hg = _hostile_grid(D, hostile, clear)
    ends, a, a_k = [], start, -1
    pt = lambda i: (D["x"][i], D["y"][i], D["z"][i])
    k = 0
    while k < len(path):
        last_ok = k
        j = k
        while j < len(path) and j - a_k <= MAX_LEG_JUMPS:
            if hostile[path[j]] and path[j] != t:
                if j == k:
                    last_ok = j       # a forced dangerous hop is its own leg
                break
            if j > k and not _clear(D, hg, a, pt(path[j]), clear, t):
                break
            last_ok = j
            j += 1
        ends.append(last_ok)
        a, a_k = pt(path[last_ok]), last_ok
        k = last_ok + 1
    return ends


def _near_line(D: dict, hostile: bytearray, a: tuple, b: tuple, J: float, skip: int) -> list[int]:
    clear = max(8.0, J * 0.5)
    hg = _hostile_grid(D, hostile, clear)
    L = math.dist(a, b)
    steps = max(1, int(L / (clear * 0.8)) + 1)
    seen: dict[int, float] = {}
    X, Y, Z = D["x"], D["y"], D["z"]
    for k in range(steps + 1):
        f = k / steps
        px, py, pz = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f
        cx, cy, cz = int(px // clear), int(py // clear), int(pz // clear)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for i in hg.get((cx + dx, cy + dy, cz + dz), ()):
                        if i != skip and i not in seen and (X[i] - px) ** 2 + (Y[i] - py) ** 2 + (Z[i] - pz) ** 2 <= clear * clear:
                            seen[i] = f
    return sorted(seen, key=lambda i: seen[i])
