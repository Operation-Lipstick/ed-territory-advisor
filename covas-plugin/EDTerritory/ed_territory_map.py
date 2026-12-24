"""Territory map data.

Builds what the map page draws from live.db: every known system with its
controlling faction, influence, Powerplay power and state, where the reading
came from and how old it is. The same module serves the dashboard's Map
section, the standalone map (`ed_territory.py map`) and the EDMC plugin.

The map only reads. Nothing here feeds BGS scenarios, observations or the
simulator: data from EDDN, seed dumps and EDSM stays unverified display data.

Standard library only, so it runs inside COVAS:NEXT.
"""

from __future__ import annotations

import colorsys
import gzip
import json
import math
import os
import re
import threading
import time
from typing import Any

import ed_territory_core as core
import ed_territory_live as live

# Powerplay powers in legend order: twelve hues spaced evenly around the
# color wheel so no two look alike. EDDN and the Spansh dump spell Arissa
# Lavigny-Duval as "A. Lavigny-Duval"; that short form is the one kept.
POWERS = ("Archon Delaine", "Felicia Winters", "Zemina Torval", "Pranav Antal", "Edmund Mahon",
          "Li Yong-Rui", "Denton Patreus", "Aisling Duval", "Yuri Grom", "A. Lavigny-Duval",
          "Nakato Kaine", "Jerome Archer")
POWER_COLORS = ("#ff2020", "#ff8a00", "#ffe000", "#a8ff00", "#20e040", "#00ff9c",
                "#00e0ff", "#1f8fff", "#3050ff", "#a030ff", "#ff30e0", "#ff3d8a")
POWER_ALIASES = {"arissa lavigny-duval": "A. Lavigny-Duval", "arissa lavigny duval": "A. Lavigny-Duval"}
_POWER_LC = {p.lower(): p for p in POWERS}
PP_NONE, PP_UNKNOWN = -1, -2

OUR_COLOR, TARGET_COLOR = "#3ad7ff", "#ff2a2a"
RESERVED_HUES = (195.0, 0.0)      # auto colors keep away from ours (cyan) and the target (red)
RESERVED_GAP = 22.0
MAX_OVERRIDES = 500
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
# System names that may be handed to COVAS:NEXT in a chat message.
SAFE_NAME = re.compile(r"^[A-Za-z0-9 '\-.+()]{1,64}$")
MAX_ROUTE_BYTES = 1_000_000
GALAXY_LY = 70_000.0

# Source codes sent to the page, weakest first. -1 means not known.
SRC_CODE = {"seed": 0, "eddn": 1, "eddn2": 2, "squadron": 3, "own": 4}


# ----------------------------------------------------------------- powers ---

def canonical_power(name: Any) -> str | None:
    """One of the twelve power names, or None for anything else."""
    if not isinstance(name, str) or not name.strip():
        return None
    lc = " ".join(name.split()).lower()
    return _POWER_LC.get(lc) or POWER_ALIASES.get(lc)


def power_index(name: Any) -> int:
    p = canonical_power(name)
    return POWERS.index(p) if p else PP_UNKNOWN


# ----------------------------------------------------------------- colors ---

def _colors_path(data_dir: str | None) -> str:
    return os.path.join(data_dir or live.data_dir_default(), "map_colors.json")


def load_overrides(data_dir: str | None = None) -> dict[str, str]:
    """User color overrides, {faction name lower case: '#rrggbb'}."""
    try:
        with open(_colors_path(data_dir), encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k)[:80].lower(): v.lower() for k, v in list(raw.items())[:MAX_OVERRIDES]
            if isinstance(v, str) and HEX.match(v)}


def auto_color(name: str) -> str:
    """A stable, muted color from the name: the same faction gets the same
    color on every PC (FNV-1a hash), never close to ours or the target's."""
    h = 2166136261
    for ch in name.lower().encode("utf-8"):
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    hue = (h % 3600) / 10.0
    for r in RESERVED_HUES:
        d = (hue - r + 540) % 360 - 180
        if abs(d) < RESERVED_GAP:
            hue = (r + (RESERVED_GAP if d >= 0 else -RESERVED_GAP)) % 360
    sat = 0.40 + ((h >> 12) % 21) / 100        # 0.40 to 0.60
    lig = 0.42 + ((h >> 20) % 14) / 100
    r, g, b = colorsys.hls_to_rgb(hue / 360, lig, sat)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def faction_color(name: str, campaign: dict | None = None, overrides: dict | None = None) -> str:
    lc = (name or "").lower()
    camp = campaign or {}
    if lc and lc == (camp.get("our_faction") or "").lower():
        return OUR_COLOR
    if lc and lc == (camp.get("target_faction") or "").lower():
        return TARGET_COLOR
    if overrides and lc in overrides:
        return overrides[lc]
    return auto_color(name or "")


def colors(data_dir: str | None = None) -> dict:
    camp = core.load_campaign(data_dir)
    return {"our": {"faction": camp.get("our_faction"), "color": OUR_COLOR},
            "target": {"faction": camp.get("target_faction"), "color": TARGET_COLOR},
            "overrides": load_overrides(data_dir),
            "powers": dict(zip(POWERS, POWER_COLORS))}


def set_color(faction: str, color: str | None, data_dir: str | None = None) -> dict:
    """Override one faction's color in Faction mode; an empty color removes
    the override. Our faction and the target keep their fixed colors."""
    name = core_clean(faction, 80)
    if not name:
        return {"error": "Name a faction."}
    camp = core.load_campaign(data_dir)
    if name.lower() in ((camp.get("our_faction") or "").lower(), (camp.get("target_faction") or "").lower()):
        return {"error": "Our faction and the target keep their fixed colors."}
    over = load_overrides(data_dir)
    if color:
        if not isinstance(color, str) or not HEX.match(color):
            return {"error": "Color must look like #12ab9f."}
        over.pop(name.lower(), None)
        over[name.lower()] = color.lower()
        over = dict(list(over.items())[-MAX_OVERRIDES:])
    else:
        over.pop(name.lower(), None)
    path = _colors_path(data_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(over, fh, indent=1)
    os.replace(tmp, path)
    return {"ok": True, "faction": name, "color": faction_color(name, camp, over)}


def core_clean(v: Any, n: int) -> str:
    """Printable text without markup, at most n characters."""
    if not isinstance(v, str):
        return ""
    s = "".join(ch for ch in v if ch.isprintable() and ch not in "<>{}[]`\\|")
    return " ".join(s.split())[:n]


# ------------------------------------------------------- squadron readings ---

def ingest_squadron(conn, data_dir: str | None = None) -> int:
    """Write teammates' shared Powerplay readings into the map columns with
    source 'squadron'. Teammates share Powerplay state, not faction tables,
    so only the Powerplay half of a system is touched, and only for systems
    whose position is already known. Runs again only when the file changed."""
    path = os.path.join(data_dir or live.data_dir_default(), "team_observations.jsonl")
    try:
        mtime = str(os.path.getmtime(path))
    except OSError:
        return 0
    seen = conn.execute("SELECT value FROM meta WHERE key = 'squad_pp_mtime'").fetchone()
    if seen and seen[0] == mtime:
        return 0
    try:
        import ed_territory_sync as sync
        rows = sync.team_rows("observations", data_dir)
    except Exception:
        rows = []
    n = 0
    for r in rows:
        if not isinstance(r, dict) or r.get("kind") != "pp":
            continue
        name, ts = core_clean(r.get("system"), 64), r.get("pp_time")
        if not name or not isinstance(ts, str) or not TS.match(ts[:20]):
            continue
        t = live._epoch(ts[:20])
        if t is None or t > time.time() + 600:
            continue   # a future time would outrank every newer report, so it is refused
        if not conn.execute("SELECT 1 FROM systems WHERE name_lc = ? AND x IS NOT NULL", (name.lower(),)).fetchone():
            continue
        pp = {"controlling_power": canonical_power(r.get("power")), "state": core_clean(r.get("state"), 20) or None}
        _, took = live.write_map(conn, name, {"powerplay": pp}, ts[:20], "squadron", factions=False)
        n += 1 if took else 0
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('squad_pp_mtime', ?)", (mtime,))
    conn.commit()
    return n


# --------------------------------------------------------------- snapshot ---

def _meta(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _src_code(source: str | None, confirms: int | None) -> int:
    if source == "eddn" and (confirms or 0) >= 2:
        source = "eddn2"
    return SRC_CODE.get(source or "", -1)


def _empty_snapshot(campaign: dict) -> dict:
    return {"t": live._utc_now(), "epoch": "0", "full": True, "factions": {"name": [], "color": [], "allegiance": [], "government": []},
            "powers": {"name": list(POWERS), "color": list(POWER_COLORS)}, "pp_states": [],
            "sys": {k: [] for k in SYS_KEYS}, "campaign": _campaign_part(campaign), "seed": None}


SYS_KEYS = ("n", "x", "y", "z", "c", "inf", "run", "pop", "src", "upd", "pp", "ps", "psrc", "fl", "cc")


def _campaign_part(camp: dict) -> dict:
    return {"our_faction": camp.get("our_faction"), "target_faction": camp.get("target_faction"),
            "our_power": canonical_power(camp.get("our_power")), "target_power": canonical_power(camp.get("target_power")),
            "home_system": camp.get("home_system"), "targets": list(camp.get("targets") or [])[:200]}


def snapshot(data_dir: str | None = None, since: str | None = None, epoch: str | None = None) -> dict:
    """Everything the map draws, as compact columns (one list per field,
    index i is system i). With since (a 't' from an earlier snapshot) and the
    same epoch, only systems changed at or after that time; when the epoch
    differs (a seed was imported or removed) the full set is sent again.

    sys fields: n name, x y z position (ly), c controlling faction (index into
    factions, -1 none), inf and run controller and runner-up influence (0 to
    1), pop population, src faction data source (0 seed, 1 EDDN single, 2 EDDN
    confirmed, 3 squadron, 4 own journal, -1 unknown), upd epoch seconds of
    the faction data, pp power (index into powers, -1 no power, -2 Powerplay
    not known yet), ps Powerplay state (index into pp_states), psrc Powerplay
    source, fl state flags (1 conflict, 2 boom, 4 trouble), cc epoch seconds of
    the last control change (controller or power), 0 for none."""
    camp = core.load_campaign(data_dir)
    if not os.path.exists(live.db_path(data_dir)):
        return _empty_snapshot(camp)
    conn = live.connect(data_dir)
    try:
        try:
            ingest_squadron(conn, data_dir)
        except Exception:
            pass
        cur_epoch = _meta(conn, "map_epoch") or "0"
        full = not (since and TS.match(since) and epoch == cur_epoch)
        where = "x IS NOT NULL" + ("" if full else " AND changed >= ?")
        args: tuple = () if full else (since,)
        t = live._utc_now()
        rows = conn.execute(
            "SELECT name, x, y, z, controller, controller_inf, runner_up, population, source, confirms, updated, "
            f"power, pp_state, pp_source, flags, ctrl_changed FROM systems WHERE {where}", args).fetchall()
        finfo = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT name_lc, allegiance, government FROM factions")}
        seed = _meta(conn, "seed_import")
    finally:
        conn.close()
    over = load_overrides(data_dir)
    out: dict[str, list] = {k: [] for k in SYS_KEYS}
    fidx: dict[str, int] = {}
    fac: dict[str, list] = {"name": [], "color": [], "allegiance": [], "government": []}
    psidx: dict[str, int] = {}
    pp_states: list[str] = []
    for (name, x, y, z, ctrl, cinf, run, pop, src, confirms, upd, power, pstate, psrc, flags, cchg) in rows:
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (x, y, z)):
            continue
        c = -1
        if ctrl:
            lc = ctrl.lower()
            if lc not in fidx:
                fidx[lc] = len(fac["name"])
                info = finfo.get(lc, (None, None))
                fac["name"].append(ctrl)
                fac["color"].append(faction_color(ctrl, camp, over))
                fac["allegiance"].append(info[0])
                fac["government"].append(info[1])
            c = fidx[lc]
        if psrc is None:
            pp = PP_UNKNOWN
        elif not power:
            pp = PP_NONE
        else:
            pp = power_index(power)
        ps = -1
        if pstate and pp != PP_UNKNOWN:
            if pstate not in psidx:
                psidx[pstate] = len(pp_states)
                pp_states.append(pstate)
            ps = psidx[pstate]
        e = live._epoch(upd)
        ce = live._epoch(cchg) if cchg else None
        for k, v in (("n", name), ("x", round(x, 2)), ("y", round(y, 2)), ("z", round(z, 2)), ("c", c),
                     ("inf", round((cinf or 0) / 100, 3)), ("run", round((run or 0) / 100, 3)),
                     ("pop", int(pop or 0)), ("src", _src_code(src, confirms)), ("upd", int(e) if e else 0),
                     ("pp", pp), ("ps", ps), ("psrc", _src_code(psrc, confirms if psrc == "eddn" else 0)),
                     ("fl", int(flags or 0)), ("cc", int(ce) if ce else 0)):
            out[k].append(v)
    try:
        seed_info = json.loads(seed) if seed else None
    except ValueError:
        seed_info = None
    return {"t": t, "epoch": cur_epoch, "full": full, "factions": fac,
            "powers": {"name": list(POWERS), "color": list(POWER_COLORS)}, "pp_states": pp_states,
            "sys": out, "campaign": _campaign_part(camp), "seed": seed_info}


class SnapshotCache:
    """Keeps the full snapshot as JSON bytes for a few minutes, because
    building it for the whole populated galaxy takes seconds. The page loads
    the cached copy, then asks for changes since its time."""

    def __init__(self, data_dir: str | None, ttl: float = 300.0):
        self.data_dir = data_dir
        self.ttl = ttl
        self.lock = threading.Lock()
        self.built = 0.0
        self.epoch: str | None = None
        self.body: bytes = b""

    def _epoch_now(self) -> str:
        if not os.path.exists(live.db_path(self.data_dir)):
            return "0"
        conn = live.connect(self.data_dir)
        try:
            return _meta(conn, "map_epoch") or "0"
        finally:
            conn.close()

    def full(self) -> bytes:
        """The whole map. A copy that is only getting old, or the one kept on disk from the last run, is handed over at
        once and rebuilt behind it: building reads the whole database, up to minutes on a busy disk, and the page fetches
        what changed since its copy anyway."""
        ep = self._epoch_now()
        if not self.body:
            self._from_disk(ep)
        body = self.body
        if body and ep == self.epoch and time.time() - self.built <= self.ttl:
            return body
        if body and ep == self.epoch and time.time() - self.built < self.KEEP_S:
            if self.lock.acquire(blocking=False):     # one rebuild at a time
                def again() -> None:
                    try:
                        self._build()
                    finally:
                        self.lock.release()
                threading.Thread(target=again, daemon=True, name="ed-territory-map").start()
            return body
        with self.lock:
            if not self.body or ep != self.epoch or time.time() - self.built > self.ttl:
                self._build()
            return self.body

    def _build(self) -> None:
        snap = snapshot(self.data_dir)
        self.body = json.dumps(snap, separators=(",", ":")).encode("utf-8")
        self.epoch, self.built = snap["epoch"], time.time()
        try:
            path = self._path()
            with gzip.open(path + ".tmp", "wb", compresslevel=5) as fh:
                fh.write(json.dumps({"v": self.V, "epoch": self.epoch, "built": self.built}).encode() + b"\n" + self.body)
            os.replace(path + ".tmp", path)
        except OSError:
            pass                                      # only a quicker start is lost

    KEEP_S = 2 * 86400.0
    V = 1

    def _path(self) -> str:
        return os.path.join(os.path.dirname(live.db_path(self.data_dir)), "map_snapshot.gz")

    def _from_disk(self, epoch: str) -> None:
        try:
            with gzip.open(self._path(), "rb") as fh:
                head = json.loads(fh.readline(1000))
                if head.get("v") == self.V and head.get("epoch") == epoch and 0 <= time.time() - float(head["built"]) < self.KEEP_S:
                    self.body, self.epoch, self.built = fh.read(), epoch, float(head["built"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, EOFError):
            pass

    def clear(self) -> None:
        with self.lock:
            self.body = b""
            try:
                os.remove(self._path())
            except OSError:
                pass


# ---------------------------------------------------------------- details ---

def faction_presence(faction: str, data_dir: str | None = None) -> dict:
    """Focus mode: every system a faction is in, controlled or not, with its
    influence (0 to 1)."""
    name = core_clean(faction, 80)
    camp = core.load_campaign(data_dir)
    out: dict[str, Any] = {"faction": name, "color": faction_color(name, camp, load_overrides(data_dir)),
                           "n": [], "x": [], "y": [], "z": [], "inf": [], "ctrl": []}
    if not name or not os.path.exists(live.db_path(data_dir)):
        return out
    conn = live.connect(data_dir)
    try:
        rows = conn.execute(
            "SELECT s.name, s.x, s.y, s.z, p.influence, lower(coalesce(s.controller, '')) = p.faction_lc "
            "FROM presence p JOIN systems s ON s.name_lc = p.system_lc "
            "WHERE p.faction_lc = ? AND s.x IS NOT NULL", (name.lower(),)).fetchall()
    finally:
        conn.close()
    for n, x, y, z, inf, ctrl in rows:
        out["n"].append(n)
        out["x"].append(round(x, 2))
        out["y"].append(round(y, 2))
        out["z"].append(round(z, 2))
        out["inf"].append(round((inf or 0) / 100, 3))
        out["ctrl"].append(1 if ctrl else 0)
    return out


def power_summary(power: Any, data_dir: str | None = None) -> dict | None:
    """Side panel totals for one power: systems controlled, by Powerplay state,
    population, and this cycle's reinforcement and undermining where the feed
    reported them (the dumps don't carry them)."""
    p = canonical_power(power)
    if not p:
        return None
    out: dict[str, Any] = {"power": p, "color": POWER_COLORS[POWERS.index(p)], "systems": 0, "population": 0,
                           "states": {}, "reinforcement": 0, "undermining": 0, "cycle_systems": 0}
    if not os.path.exists(live.db_path(data_dir)):
        return out
    conn = live.connect(data_dir)
    try:
        rows = conn.execute("SELECT power, pp_state, population, pp_source, data FROM systems "
                            "WHERE power IS NOT NULL AND pp_source IS NOT NULL AND x IS NOT NULL").fetchall()
    finally:
        conn.close()
    for power_name, state, pop, psrc, data in rows:
        if canonical_power(power_name) != p:
            continue
        out["systems"] += 1
        out["population"] += int(pop or 0)
        key = state or "unknown"
        out["states"][key] = out["states"].get(key, 0) + 1
        if data and psrc == "eddn":
            try:
                pp = json.loads(data).get("powerplay") or {}
            except (ValueError, AttributeError):
                pp = {}
            r, u = pp.get("reinforcement"), pp.get("undermining")
            if isinstance(r, (int, float)) or isinstance(u, (int, float)):
                out["cycle_systems"] += 1
                out["reinforcement"] += int(r) if isinstance(r, (int, float)) and math.isfinite(r) else 0
                out["undermining"] += int(u) if isinstance(u, (int, float)) and math.isfinite(u) else 0
    out["states"] = dict(sorted(out["states"].items(), key=lambda kv: -kv[1]))
    return out


def team_positions(data_dir: str | None = None) -> list[dict]:
    """Teammates' last known systems, from the squadron's shared work log and
    observations: the newest row per commander whose system has a position."""
    try:
        import ed_territory_sync as sync
        rows = list(sync.team_log(data_dir)) + list(sync.team_rows("observations", data_dir))
    except Exception:
        return []
    latest: dict[str, tuple[str, str]] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        who, sysname, utc = core_clean(r.get("commander"), 40), core_clean(r.get("system"), 64), r.get("utc")
        if not who or not sysname or not isinstance(utc, str):
            continue
        if who not in latest or utc > latest[who][1]:
            latest[who] = (sysname, utc[:16])
    if not latest or not os.path.exists(live.db_path(data_dir)):
        return []
    conn = live.connect(data_dir)
    out = []
    try:
        for who, (sysname, utc) in sorted(latest.items()):
            row = conn.execute("SELECT name, x, y, z FROM systems WHERE name_lc = ? AND x IS NOT NULL",
                               (sysname.lower(),)).fetchone()
            if row:
                out.append({"commander": who, "system": row[0], "x": row[1], "y": row[2], "z": row[3], "utc": utc})
    finally:
        conn.close()
    return out[:50]


MAX_CHANGES = 200_000


def control_history(data_dir: str | None = None, days: Any = 90) -> dict:
    """Control changes over the last days (at most 90), oldest first, for the
    map's time slider: n system, at epoch seconds, pc the controlling faction
    before the change (index into fac, -1 none, -9 unchanged), pp the power
    before it (index into powers, -1 no power, -9 unchanged). From the changes
    the map stamps itself, plus controller changes in the confirmed feed
    history that came before that log."""
    try:
        days = max(1, min(int(days), live.HISTORY_DAYS))
    except (TypeError, ValueError):
        days = live.HISTORY_DAYS
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
    out: dict[str, Any] = {"t": live._utc_now(), "days": days, "from": None,
                           "fac": {"name": [], "color": []}, "n": [], "at": [], "pc": [], "pp": []}
    if not os.path.exists(live.db_path(data_dir)):
        return out
    camp = core.load_campaign(data_dir)
    over = load_overrides(data_dir)
    conn = live.connect(data_dir)
    try:
        names = {r[0]: r[1] for r in conn.execute("SELECT name_lc, name FROM systems WHERE x IS NOT NULL")}
        rows = [(r[0], r[1], r[2], r[3], True) for r in conn.execute(
            "SELECT system_lc, ts, prev_controller, prev_power FROM changes WHERE ts >= ? ORDER BY ts LIMIT ?",
            (cutoff, MAX_CHANGES))]
        logged = {}
        for key, ts, _, _, _ in rows:
            logged.setdefault(key, []).append(live._epoch(ts) or 0)
        prev: dict[str, str | None] = {}
        for key, upd, ctrl in conn.execute("SELECT system_lc, updated, controller FROM history WHERE updated >= ? "
                                           "ORDER BY system_lc, updated", (cutoff,)):
            if key in prev and (prev[key] or "").lower() != (ctrl or "").lower() and prev[key]:
                e = live._epoch(upd) or 0
                if not any(abs(e - x) < 120 for x in logged.get(key, [])):
                    rows.append((key, upd, prev[key], None, False))
            prev[key] = ctrl
    finally:
        conn.close()
    rows.sort(key=lambda r: r[1])
    fidx: dict[str, int] = {}
    for key, ts, pc, pp, has_power in rows[:MAX_CHANGES]:
        name, e = names.get(key), live._epoch(ts)
        if not name or not e:
            continue
        ci = -1
        if pc:
            lc = pc.lower()
            if lc not in fidx:
                fidx[lc] = len(out["fac"]["name"])
                out["fac"]["name"].append(pc)
                out["fac"]["color"].append(faction_color(pc, camp, over))
            ci = fidx[lc]
        if has_power:
            p = canonical_power(pp) if pp else None
            pi = POWERS.index(p) if p else PP_NONE
        else:
            pi = -9
        out["n"].append(name)
        out["at"].append(int(e))
        out["pc"].append(ci)
        out["pp"].append(pi)
    if out["at"]:
        out["from"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(out["at"][0]))
    return out


SOURCE_TEXT = {"own": "your own journal (verified)", "squadron": "squadron journals (verified)",
               "eddn2": "live feed, confirmed by two uploaders (unverified)",
               "eddn": "live feed, one report (unverified)", "seed": "seed dump (unverified)"}


def _source_text(source: str | None, confirms: int | None) -> str:
    if source == "eddn" and (confirms or 0) >= 2:
        source = "eddn2"
    return SOURCE_TEXT.get(source or "", "unknown")


def system_detail(name: str, data_dir: str | None = None) -> dict | None:
    """Side panel data for one system: every faction with influence and
    states, Powerplay, and where each part came from."""
    key = core_clean(name, 64).lower()
    if not key or not os.path.exists(live.db_path(data_dir)):
        return None
    conn = live.connect(data_dir)
    try:
        row = conn.execute(
            "SELECT name, x, y, z, population, controller, power, pp_state, updated, source, confirms, "
            "pp_source, pp_updated, data FROM systems WHERE name_lc = ?", (key,)).fetchone()
        if not row:
            return None
        pres = conn.execute("SELECT faction, influence, state FROM presence WHERE system_lc = ? "
                            "ORDER BY influence DESC", (key,)).fetchall()
    finally:
        conn.close()
    camp = core.load_campaign(data_dir)
    over = load_overrides(data_dir)
    pp: dict = {}
    conflicts: list = []
    if row[13] and row[11] == "eddn":
        try:
            d = json.loads(row[13])
            pp = {k: v for k, v in (d.get("powerplay") or {}).items()
                  if k in ("control_progress", "reinforcement", "undermining", "powers")}
            conflicts = d.get("conflicts") or []
        except ValueError:
            pass
    return {
        "name": row[0], "x": row[1], "y": row[2], "z": row[3], "population": row[4],
        "controller": row[5], "updated": row[8], "age": live.age_text(row[8]),
        "source": _source_text(row[9], row[10]),
        "verified": row[9] in ("own", "squadron"),
        "factions": [{"name": f, "influence": i, "states": [s for s in (st or "").split(",") if s],
                      "color": faction_color(f, camp, over)} for f, i, st in pres],
        "conflicts": conflicts,
        "powerplay": {"power": canonical_power(row[6]) if row[6] else None, "known": row[11] is not None,
                      "state": row[7], "source": _source_text(row[11], row[10] if row[11] == "eddn" else 0),
                      "updated": row[12], "age": live.age_text(row[12]), **pp},
        "is_target": key in {t.lower() for t in camp.get("targets") or []},
    }


def check_plot_name(name: Any, data_dir: str | None = None) -> str | None:
    """The system's stored name when it is safe to hand to COVAS:NEXT in a
    chat message: a plain system name pattern, and a system in the map data
    with a known position. Anything else (a crafted name from the live feed
    that reads like an instruction, say) is refused with None."""
    if not isinstance(name, str) or not SAFE_NAME.match(name.strip()):
        return None
    if not os.path.exists(live.db_path(data_dir)):
        return None
    conn = live.connect(data_dir)
    try:
        row = conn.execute("SELECT name FROM systems WHERE name_lc = ? AND x IS NOT NULL",
                           (name.strip().lower(),)).fetchone()
    finally:
        conn.close()
    if not row or not SAFE_NAME.match(row[0] or ""):
        return None
    return row[0]


def plot_message(name: str) -> str:
    return f"Plot a route to {name}."


def ask_message(name: str) -> str:
    return f"Brief me on the sector around {name}."


# ------------------------------------------------------------- bookmarks ---
BOOKMARKS_FILE = "map_bookmarks.json"
MAX_BOOKMARKS = 200
VIEW_KINDS = ("system", "faction", "power", "sector", "galaxy")
VIEW_OVERLAYS = ("targets", "recs", "conflicts", "states", "pp", "changes", "you", "team", "route", "grid", "systems")
HEIGHTS = (0, 25, 50, 100, 250)
_LIMIT = 100_000.0


def _vec(v: Any) -> list[float] | None:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return None
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or abs(x) > _LIMIT:
            return None
        out.append(round(float(x), 2))
    return out


def clean_view(v: Any) -> dict | None:
    """A map view from a bookmark or a map link, keeping only known fields with
    checked values: the selection, camera, flat or 3D, color mode, opacity,
    hidden powers, height filter and overlays. Never personal or squadron data."""
    if not isinstance(v, dict):
        return None
    cam = v.get("cam") if isinstance(v.get("cam"), dict) else {}
    pos, tgt = _vec(cam.get("pos")), _vec(cam.get("tgt"))
    if not pos or not tgt:
        return None
    out: dict[str, Any] = {"v": 1, "cam": {"pos": pos, "tgt": tgt},
                           "view": "flat" if v.get("view") == "flat" else "3d",
                           "color": "faction" if v.get("color") == "faction" else "power",
                           "op": "lead" if v.get("op") == "lead" else "inf",
                           "height": v.get("height") if v.get("height") in HEIGHTS else 0,
                           "hidden": sorted({h for h in (v.get("hidden") or [])[:20]
                                             if isinstance(h, int) and not isinstance(h, bool) and -2 <= h < len(POWERS)}),
                           "ov": {k: bool((v.get("ov") or {}).get(k)) for k in VIEW_OVERLAYS
                                  if isinstance(v.get("ov"), dict) and k in v["ov"]},
                           "sel": None}
    sel = v.get("sel")
    if isinstance(sel, dict) and sel.get("kind") in VIEW_KINDS:
        kind = sel["kind"]
        s: dict[str, Any] = {"kind": kind}
        if kind in ("system", "faction"):
            name = core_clean(sel.get("name"), 80)
            if not name:
                return out
            s["name"] = name
        elif kind == "power":
            p = canonical_power(sel.get("name"))
            if not p:
                return out
            s["name"] = p
        elif kind == "sector":
            ix, iz = sel.get("ix"), sel.get("iz")
            if not all(isinstance(n, int) and not isinstance(n, bool) and abs(n) <= 1000 for n in (ix, iz)):
                return out
            s.update(ix=ix, iz=iz, c=[ix * 100 + 50, 0, iz * 100 + 50])
        out["sel"] = s
    return out


def load_bookmarks(data_dir: str | None = None) -> list[dict]:
    try:
        with open(os.path.join(data_dir or live.data_dir_default(), BOOKMARKS_FILE), encoding="utf-8") as fh:
            rows = json.load(fh)
    except (OSError, ValueError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        view = clean_view(r.get("view")) if isinstance(r, dict) else None
        if view and isinstance(r.get("id"), str) and re.fullmatch(r"[0-9a-f]{12}", r["id"]):
            out.append({"id": r["id"], "name": core_clean(r.get("name"), 60) or "Bookmark",
                        "saved": r.get("saved") if isinstance(r.get("saved"), str) and TS.match(r["saved"]) else None,
                        "view": view})
    return out[:MAX_BOOKMARKS]


SQUAD_REFRESH = 60   # seconds between fetches of the campaign's shared bookmarks


def squad_bookmarks(data_dir: str | None = None, refresh: bool = False) -> dict:
    """Bookmarks shared with the squadron campaign, every view checked again
    with clean_view (they come from other people). refresh fetches them from
    the server, at most once a minute."""
    try:
        import ed_territory_sync as sync
    except Exception:
        return {"linked": False, "bookmarks": []}
    if not sync.linked(data_dir):
        return {"linked": False, "bookmarks": []}
    rows, at = sync.team_bookmarks(data_dir)
    note = None
    if refresh and time.time() - at > SQUAD_REFRESH:
        try:
            rows = sync.refresh_bookmarks(data_dir)
        except Exception as e:
            note = f"Could not reach the squadron server: {e}"
    out = []
    for r in rows:
        view = clean_view(r.get("view"))
        seq = r.get("seq")
        if not view or not isinstance(seq, int) or isinstance(seq, bool):
            continue
        out.append({"seq": seq, "name": core_clean(r.get("name"), 60) or "Bookmark",
                    "commander": core_clean(r.get("commander"), 40) or "a teammate",
                    "shared": core_clean(r.get("shared"), 16), "mine": r.get("mine") is True,
                    "id": r.get("id") if isinstance(r.get("id"), str) and re.fullmatch(r"[0-9a-f]{12}", r["id"]) else None,
                    "view": view})
    return {"linked": True, "bookmarks": out[:300], "can_remove_any": sync.can_edit(data_dir), "note": note}


def squad_action(body: Any, data_dir: str | None = None) -> dict:
    """share (id of one of your bookmarks) or unshare (seq of a shared one)."""
    body = body if isinstance(body, dict) else {}
    try:
        import ed_territory_sync as sync
    except Exception:
        return {"ok": False, "error": "Squadron sync is not available."}
    if not sync.linked(data_dir):
        return {"ok": False, "error": "Not in a squadron campaign. Join one first (/squad join)."}
    try:
        if body.get("action") == "share":
            hit = next((b for b in load_bookmarks(data_dir) if b["id"] == body.get("id")), None)
            if not hit:
                return {"ok": False, "error": "No such bookmark."}
            res = sync.share_bookmark(hit["id"], hit["name"], hit["view"], data_dir)
            return {**squad_bookmarks(data_dir), "ok": True, "seq": res.get("seq"),
                    "note": f"Shared \"{hit['name']}\" with the squadron."}
        if body.get("action") == "unshare":
            seq = body.get("seq")
            if not isinstance(seq, int) or isinstance(seq, bool):
                return {"ok": False, "error": "No such shared bookmark."}
            sync.unshare_bookmark(seq, data_dir)
            return {**squad_bookmarks(data_dir), "ok": True, "note": "Removed from the squadron."}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "Unknown action."}


def _save_bookmarks(rows: list[dict], data_dir: str | None) -> None:
    path = os.path.join(data_dir or live.data_dir_default(), BOOKMARKS_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def bookmark_action(body: Any, data_dir: str | None = None) -> dict:
    """add (name, view), rename (id, name) or delete (id). Names are the
    user's own text, cleaned and at most 60 characters."""
    body = body if isinstance(body, dict) else {}
    action = body.get("action")
    rows = load_bookmarks(data_dir)
    if action == "add":
        view = clean_view(body.get("view"))
        if not view:
            return {"ok": False, "error": "That view could not be saved."}
        if len(rows) >= MAX_BOOKMARKS:
            return {"ok": False, "error": f"At most {MAX_BOOKMARKS} bookmarks. Delete one first."}
        row = {"id": os.urandom(6).hex(), "name": core_clean(body.get("name"), 60) or "Bookmark",
               "saved": live._utc_now(), "view": view}
        rows.insert(0, row)
        _save_bookmarks(rows, data_dir)
        return {"ok": True, "bookmark": row, "bookmarks": rows}
    bid = body.get("id")
    hit = next((r for r in rows if r["id"] == bid), None) if isinstance(bid, str) else None
    if not hit:
        return {"ok": False, "error": "No such bookmark."}
    if action == "rename":
        name = core_clean(body.get("name"), 60)
        if not name:
            return {"ok": False, "error": "A bookmark needs a name."}
        hit["name"] = name
    elif action == "delete":
        rows.remove(hit)
    else:
        return {"ok": False, "error": "Unknown action."}
    _save_bookmarks(rows, data_dir)
    return {"ok": True, "bookmarks": rows}


# ------------------------------------------------------------------ route ---

def _point(name: Any, pos: Any) -> dict | None:
    n = core_clean(name, 64)
    if not n or not isinstance(pos, list) or len(pos) != 3:
        return None
    try:
        x, y, z = (float(v) for v in pos)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and abs(v) < GALAXY_LY for v in (x, y, z)):
        return None
    return {"name": n, "x": round(x, 3), "y": round(y, 3), "z": round(z, 3)}


def current_route(journal_dir: str | None = None) -> dict:
    """The plotted route from the game's NavRoute.json and where the
    commander is now, from the newest journal location."""
    jdir = journal_dir or core.journal_dir()
    route: list[dict] = []
    stamp = None
    path = os.path.join(jdir, "NavRoute.json")
    try:
        if os.path.getsize(path) <= MAX_ROUTE_BYTES:
            with open(path, encoding="utf-8") as fh:
                nav = json.load(fh)
            if isinstance(nav, dict):
                stamp = nav.get("timestamp") if isinstance(nav.get("timestamp"), str) else None
                for hop in (nav.get("Route") or [])[:1000]:
                    if isinstance(hop, dict):
                        p = _point(hop.get("StarSystem"), hop.get("StarPos"))
                        if p:
                            p["star"] = core_clean(hop.get("StarClass"), 8)
                            route.append(p)
    except (OSError, ValueError):
        pass
    here = None
    try:
        ev = core.last_location()
        if ev:
            here = _point(ev.get("StarSystem"), ev.get("StarPos"))
    except Exception:
        pass
    return {"route": route, "timestamp": stamp[:20] if stamp else None, "here": here}


# -------------------------------------------------------- recommendations ---
# Where to work next, from what the player or their squadron set: campaign
# targets, our faction and its rival, personal and squadron goals, and our
# Powerplay power. Each system says why and which missions to take. This reads
# the same display data as the rest of the map (unverified feed and dump data
# included), so it points the way; the advisor's briefs check the details.

REC_MAX = 60
REC_CAP = {"target": 50, "flip": 15, "defend": 12, "climb": 10, "goal": 8, "acquire": 10, "undermine": 10}
REC_TTL = 120.0                    # seconds a result is reused while the campaign file is unchanged
_rec_cache: dict[str, tuple] = {}
REC_SECTORS = 8
DEFEND_LEAD = 10.0                 # our lead under this many points is worth defending
CLIMB_GAP = 20.0                   # behind by up to this many points is worth pushing
PP_RANGE = {"Fortified": 20.0, "Stronghold": 30.0}   # light years a held system's acquisition range reaches
REC_VERB = {"target": "TARGET", "flip": "FLIP", "defend": "HOLD", "climb": "PUSH", "goal": "GOAL",
            "acquire": "ACQUIRE", "undermine": "UNDERMINE"}
GOAL_WORK = {"missions": "Missions for {f}", "trade": "Sell goods at a profit to {f}'s markets",
             "data": "Sell exploration data at {f}'s stations", "organic": "Sell organic data at {f}'s stations",
             "bounties": "Hand in bounty vouchers at {f}'s stations"}


def _support(f: str) -> list[str]:
    return [f"Missions for {f}", f"Trade at a profit to {f}'s markets", f"Sell exploration and organic data at {f}'s stations"]


def _bgs_rec(facs: list[tuple[str, float]], ours: str, target: str | None,
             is_target: bool) -> tuple[str, float, str, list[str]] | None:
    """(kind, score, reason, missions) from one system's factions, highest influence first, or None."""
    if not facs:
        return ("target", 60.0, "No faction data here yet. Jump in to read it.", []) if is_target else None
    lc = {n.lower(): (n, inf) for n, inf in facs}
    ctrl_name, ctrl_inf = facs[0]
    mine = lc.get(ours.lower()) if ours else None
    rival = lc.get(target.lower()) if target else None
    if mine and mine[0] == ctrl_name:
        second = facs[1] if len(facs) > 1 else ("nobody", 0.0)
        lead = round(ctrl_inf - second[1], 1)
        if mine[1] < core.RETREAT_LEVEL + 2:
            return ("defend", 90.0, f"{ours} controls but is down to {mine[1]:g}%.", _support(ours))
        if lead < DEFEND_LEAD:
            why = f"{ours} is tied with {second[0]}." if lead <= 0 else f"{ours} leads {second[0]} by only {lead:g} points."
            return ("defend", 85.0 - lead, why, _support(ours))
        if is_target:
            return ("target", 30.0, f"Held by {ours} with a {lead:g} point lead. Keep it steady.", _support(ours)[:1])
        return None
    if mine:
        gap = round(ctrl_inf - mine[1], 1)
        if gap <= core.CONFLICT_GAP:
            return ("target" if is_target else "flip", 95.0 - gap,
                    (f"{ours} is level with {ctrl_name}" if gap <= 0 else f"{ours} is {gap:g} points behind {ctrl_name}")
                    + ": a conflict can start.",
                    _support(ours) + ["An election is won with missions, trade and data. A war is won in conflict zones."])
        if gap <= CLIMB_GAP:
            return ("target" if is_target else "climb", 70.0 - gap, f"{ours} trails {ctrl_name} by {gap:g} points.",
                    _support(ours) + [f"Do no work for {ctrl_name}"])
        if is_target:
            others = [n for n, _ in facs if n not in (ctrl_name, mine[0])][:2]
            return ("target", 55.0, f"{ctrl_name} leads {ours} by {gap:g} points. Dilute it.",
                    [f"Missions for {ours}"] + [f"Also work for {o} to dilute {ctrl_name}" for o in others]
                    + [f"Avoid {ctrl_name}'s missions and markets"])
        return None
    if is_target:
        proxy = next((n for n, _ in facs if n != ctrl_name and (not rival or n != rival[0])), None)
        who = ours or "Our faction"
        return ("target", 50.0, f"{who} is not here. {ctrl_name} controls at {ctrl_inf:g}%.",
                ([f"Back {proxy}: missions, trade and data for them"] if proxy else [])
                + [f"Avoid {ctrl_name}'s missions and markets"])
    return None


def recommendations(data_dir: str | None = None) -> dict:
    """Cached for REC_TTL seconds while the campaign file is unchanged: the scan reads every system."""
    try:
        mtime = os.path.getmtime(core._campaign_path(data_dir))
    except OSError:
        mtime = 0.0
    key = data_dir or ""
    hit = _rec_cache.get(key)
    if hit and hit[0] == mtime and time.time() - hit[1] < REC_TTL:
        return hit[2]
    res = _recommendations(data_dir)
    _rec_cache[key] = (mtime, time.time(), res)
    return res


def _recommendations(data_dir: str | None) -> dict:
    camp = core.load_campaign(data_dir)
    ours = core_clean(camp.get("our_faction"), 80)
    target = core_clean(camp.get("target_faction"), 80) or None
    our_power = canonical_power(camp.get("our_power"))
    enemy_power = canonical_power(camp.get("target_power"))
    targets = [core_clean(t, 64) for t in (camp.get("targets") or [])[:50] if core_clean(t, 64)]
    goals = [(who, g) for who, g in (("Your goal", camp.get("goal_run")), ("Squadron goal", camp.get("squad_goal")))
             if isinstance(g, dict) and g.get("activity") in GOAL_WORK]
    basis = []
    if ours:
        basis.append(f"Our faction: {ours}" + (f", against {target}" if target else ""))
    if targets:
        basis.append(f"{len(targets)} campaign target{'s' if len(targets) != 1 else ''}")
    for who, g in goals:
        n = g.get("count") if isinstance(g.get("count"), int) and not isinstance(g.get("count"), bool) else "?"
        basis.append(f"{who}: {n} {g['activity']}"
                     + (f" for {core_clean(g.get('faction'), 80)}" if g.get("faction") else "")
                     + (f" in {core_clean(g.get('system'), 64)}" if g.get("system") else ""))
    if our_power:
        basis.append(f"Our power: {our_power}" + (f", against {enemy_power}" if enemy_power else ""))
    out: dict[str, Any] = {"recs": [], "sectors": [], "basis": basis, "hint": None}
    if not basis:
        out["hint"] = "Set your faction, campaign targets, a goal or your power in the advisor to get recommendations here."
        return out
    if not os.path.exists(live.db_path(data_dir)):
        out["hint"] = "No map data yet."
        return out

    conn = live.connect(data_dir)
    recs: dict[str, dict] = {}

    def add(slc: str, row: tuple, kind: str, score: float, reason: str, missions: list[str]) -> None:
        r = recs.get(slc)
        if r is None:
            recs[slc] = {"name": row[0], "x": round(row[1], 2), "y": round(row[2], 2), "z": round(row[3], 2),
                         "kind": kind, "verb": REC_VERB[kind], "score": round(score, 1),
                         "reasons": [reason], "missions": list(missions)}
            return
        if score > r["score"]:
            r.update(kind=kind, verb=REC_VERB[kind], score=round(score, 1))
            r["reasons"].insert(0, reason)
        elif reason not in r["reasons"]:
            r["reasons"].append(reason)
        r["missions"] += [m for m in missions if m not in r["missions"]]

    try:
        def systems(names_lc: list[str]) -> dict[str, tuple]:
            res = {}
            for k in range(0, len(names_lc), 500):
                part = names_lc[k:k + 500]
                for r in conn.execute("SELECT name_lc, name, x, y, z FROM systems "
                                      f"WHERE x IS NOT NULL AND name_lc IN ({','.join('?' * len(part))})", part):
                    res[r[0]] = r[1:]
            return res

        def factions_of(names_lc: list[str]) -> dict[str, list[tuple[str, float]]]:
            res: dict[str, list] = {}
            for k in range(0, len(names_lc), 500):
                part = names_lc[k:k + 500]
                for slc, fac, inf in conn.execute("SELECT system_lc, faction, influence FROM presence "
                                                  f"WHERE system_lc IN ({','.join('?' * len(part))})", part):
                    if fac and isinstance(inf, (int, float)) and math.isfinite(inf):
                        res.setdefault(slc, []).append((fac, round(float(inf), 1)))
            for v in res.values():
                v.sort(key=lambda t: -t[1])
            return res

        # campaign targets and our faction's own systems
        names = {t.lower() for t in targets}
        if ours:
            names |= {r[0] for r in conn.execute("SELECT system_lc FROM presence WHERE faction_lc = ?", (ours.lower(),))}
        tset = {t.lower() for t in targets}
        rows, facs = systems(sorted(names)), factions_of(sorted(names))
        for slc, row in rows.items():
            r = _bgs_rec(facs.get(slc, []), ours, target, slc in tset)
            if r:
                add(slc, row, r[0], r[1] + (100 if slc in tset else 0), r[2], r[3])   # targets the player chose come first

        # goals: the goal's system, or where its faction is closest to taking or losing control
        for who, g in goals:
            f = core_clean(g.get("faction"), 80) or ours
            work = GOAL_WORK[g["activity"]].format(f=f or "the goal faction")
            reason = f"{who}: {g['activity']}"
            if who == "Your goal":
                try:
                    reason += f", {max(0, int(g.get('count') or 0) - int(g.get('done') or 0))} to go"
                except (TypeError, ValueError):
                    pass
            gsys = core_clean(g.get("system"), 64)
            if gsys:
                row = systems([gsys.lower()]).get(gsys.lower())
                if row:
                    add(gsys.lower(), row, "goal", 75.0, reason, [work])
                continue
            if not f:
                continue
            fsys = [r[0] for r in conn.execute("SELECT system_lc FROM presence WHERE faction_lc = ?", (f.lower(),))]
            frows, ffacs = systems(fsys), factions_of(fsys)
            ranked = []
            for slc, row in frows.items():
                fl = ffacs.get(slc) or []
                mine = next((inf for n, inf in fl if n.lower() == f.lower()), None)
                if mine is None:
                    continue
                if fl[0][0].lower() == f.lower():
                    gap = mine - (fl[1][1] if len(fl) > 1 else 0.0)     # its lead
                else:
                    gap = fl[0][1] - mine                                 # how far behind
                ranked.append((gap, slc, row))
            for _, slc, row in sorted(ranked, key=lambda t: t[0])[:8]:
                add(slc, row, "goal", 65.0, reason, [work])

        # Powerplay: acquisitions and undermining in range of our Fortified and Stronghold systems
        if our_power:
            held, cand = [], []
            for name, x, y, z, power, pstate, pop in conn.execute(
                    "SELECT name, x, y, z, power, pp_state, population FROM systems "
                    "WHERE x IS NOT NULL AND pp_source IS NOT NULL"):
                p = canonical_power(power)
                if p == our_power and pstate in PP_RANGE:
                    held.append((name, x, y, z, pstate))
                elif not p and (pop or 0) > 0:
                    cand.append(("acquire", name, x, y, z, pop or 0, None))
                elif p and p != our_power and pstate == "Exploited" and (not enemy_power or p == enemy_power):
                    cand.append(("undermine", name, x, y, z, pop or 0, p))
            grid: dict[tuple, list] = {}
            for h in held:
                grid.setdefault((math.floor(h[1] / 30), math.floor(h[3] / 30)), []).append(h)
            picks: dict[str, list] = {"acquire": [], "undermine": []}
            for kind, name, x, y, z, pop, p in cand:
                best = None
                cx, cz = math.floor(x / 30), math.floor(z / 30)
                for dx in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for h in grid.get((cx + dx, cz + dz), ()):
                            d = math.dist((x, y, z), h[1:4])
                            if d <= PP_RANGE[h[4]] and (best is None or d < best[0]):
                                best = (d, h)
                if best:
                    picks[kind].append((best[0], pop, name, x, y, z, best[1], p))
            for d, pop, name, x, y, z, h, p in sorted(picks["acquire"], key=lambda t: (-t[1], t[0]))[:15]:
                add(name.lower(), (name, x, y, z), "acquire", 45.0,
                    f"Unoccupied, {d:.0f} ly from our {h[4].lower()} system {h[0]}.",
                    [f"Earn merits here for {our_power}: missions, trade, data and bounties count toward acquisition"])
            for d, pop, name, x, y, z, h, p in sorted(picks["undermine"], key=lambda t: (-t[1], t[0]))[:15]:
                add(name.lower(), (name, x, y, z), "undermine", 42.0 + (3 if enemy_power else 0),
                    f"{p} holds it (exploited), {d:.0f} ly from our {h[4].lower()} system {h[0]}.",
                    ["Undermine with power data and goods from settlements", "Holoscreen hacks", f"Hauling for {our_power}"])
    finally:
        conn.close()

    # Each kind keeps its best few, so one busy kind (a big faction's many systems) can't crowd out the rest.
    kept, per = [], {}
    for r in sorted(recs.values(), key=lambda r: -r["score"]):
        if per.get(r["kind"], 0) < REC_CAP[r["kind"]]:
            per[r["kind"]] = per.get(r["kind"], 0) + 1
            kept.append(r)
    ranked = kept[:REC_MAX]
    for r in ranked:
        r["missions"] = r["missions"][:6]
        r["reasons"] = r["reasons"][:3]
    sectors: dict[tuple, dict] = {}
    for r in ranked:
        k = (math.floor(r["x"] / 100), math.floor(r["z"] / 100))
        s = sectors.setdefault(k, {"ix": k[0], "iz": k[1], "n": 0, "score": 0.0, "top": r["name"]})
        s["n"] += 1
        s["score"] = round(s["score"] + r["score"], 1)
    out["recs"] = ranked
    out["sectors"] = sorted((s for s in sectors.values() if s["n"] >= 2), key=lambda s: -s["score"])[:REC_SECTORS]
    if not ranked:
        out["hint"] = "Nothing stands out right now for what is set."
    return out
