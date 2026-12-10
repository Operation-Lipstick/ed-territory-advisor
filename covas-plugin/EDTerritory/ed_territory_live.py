"""Live galaxy data from EDDN, the Elite Dangerous Data Network.

Every player running an uploader (EDMC, EDDiscovery, EDO Materials Helper
and others) sends their journal's system arrivals to EDDN, and EDDN relays
them to anyone who listens. Each arrival carries every faction's influence and
states, conflicts, and the system's Powerplay state with reinforcement and
undermining totals. This module listens, keeps the latest picture of every
populated system it hears in a local SQLite file (live.db), keeps a history
for the campaign's systems, and raises alerts when something important moves.

Listening is read only and anonymous: nothing is sent to EDDN. Coverage is
whatever players fly through, so busy systems update many times a day and
quiet ones may go days without a report.

Uses pyzmq when it is installed (COVAS:NEXT bundles it) and otherwise a small
built-in ZeroMQ subscriber, so the command line needs no extra packages.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import socket
import sqlite3
import struct
import threading
import time
import zlib
from typing import Any, Callable, Iterator

import ed_territory_core as core

RELAY_HOST, RELAY_PORT = "eddn.edcd.io", 9500
LOCATION_EVENTS = {"FSDJump", "Location", "CarrierJump"}
MAX_AGE_S = 3600          # ignore reports older than an hour (replays, old journals)
SILENCE_S = 180           # reconnect if the relay goes quiet this long
COMMIT_S = 5              # batch database writes
WATCH_RELOAD_S = 60       # re-read the campaign for targets and factions
SWING_ALERT = 2.0         # influence points that make a watched move worth an alert
HISTORY_DAYS = 90
MAX_ALERTS = 500
CONFLICTS = {"War", "CivilWar", "Election"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS systems (
  name_lc TEXT PRIMARY KEY, name TEXT, address INTEGER, x REAL, y REAL, z REAL,
  population INTEGER, controller TEXT, power TEXT, pp_state TEXT, updated TEXT, data TEXT,
  uploaders TEXT, confirms INTEGER DEFAULT 0, confirmed TEXT, confirmed_at TEXT);
CREATE INDEX IF NOT EXISTS systems_power ON systems(power);
CREATE TABLE IF NOT EXISTS presence (
  faction_lc TEXT, system_lc TEXT, faction TEXT, influence REAL, state TEXT, updated TEXT,
  PRIMARY KEY (faction_lc, system_lc));
CREATE INDEX IF NOT EXISTS presence_system ON presence(system_lc);
CREATE TABLE IF NOT EXISTS history (system_lc TEXT, updated TEXT, controller TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS history_system ON history(system_lc, updated);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, utc TEXT, level TEXT, system TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS changes (system_lc TEXT, ts TEXT, prev_controller TEXT, prev_power TEXT,
                                    controller TEXT, power TEXT);
CREATE INDEX IF NOT EXISTS changes_ts ON changes(ts);
CREATE TABLE IF NOT EXISTS factions (
  name_lc TEXT PRIMARY KEY, name TEXT, allegiance TEXT, government TEXT, updated TEXT);
"""

# Columns the territory map reads, added in 2.8.0. One row per system keeps
# the strongest recent reading: source says where the faction picture came
# from and pp_source where the Powerplay picture came from (they can differ,
# because teammates share Powerplay readings but not faction tables).
MAP_COLUMNS = (("source", "TEXT"), ("runner_up", "REAL"), ("controller_inf", "REAL"),
               ("flags", "INTEGER DEFAULT 0"), ("pp_source", "TEXT"), ("pp_updated", "TEXT"), ("ctrl_changed", "TEXT"),
               ("changed", "TEXT"))

# Sources, weakest first. "eddn2" is an EDDN picture repeated by a second
# uploader ID. A newer reading from a weaker source replaces a stronger one
# only once the stronger one is a day older than it (about one BGS tick).
SOURCE_RANK = {"seed": 0, "eddn": 1, "eddn2": 2, "squadron": 3, "own": 4}
STRONG_HOLD_S = 24 * 3600

# State flags kept per system for the map: any faction at war or election,
# booming or expanding, or in a troubled state.
FLAG_CONFLICT, FLAG_BOOM, FLAG_TROUBLE = 1, 2, 4
_CONFLICT_N = {"war", "civilwar", "election"}
_BOOM_N = {"boom", "expansion", "investment"}
_TROUBLE_N = {"lockdown", "civilunrest", "famine", "outbreak", "bust", "drought", "blight",
              "pirateattack", "terrorism", "naturaldisaster", "infrastructurefailure", "retreat"}


# ------------------------------------------------------------------ files ---

def data_dir_default() -> str:
    env = os.environ.get("ED_TERRITORY_DATA")
    if env:
        return env
    covas = os.path.join(os.environ.get("APPDATA", ""), "com.covas-next.ui")
    if os.path.isdir(covas):
        return os.path.join(covas, "plugin_data", "EDTerritory")
    return os.path.join(os.path.expanduser("~"), ".ed-territory")


def db_path(data_dir: str | None = None) -> str:
    d = data_dir or data_dir_default()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "live.db")


def connect(data_dir: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(data_dir), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(systems)")}
    for col, kind in (("uploaders", "TEXT"), ("confirms", "INTEGER DEFAULT 0"),
                      ("confirmed", "TEXT"), ("confirmed_at", "TEXT")) + MAP_COLUMNS:
        if col not in cols:  # live.db from 2.4.0, or from before the map
            conn.execute(f"ALTER TABLE systems ADD COLUMN {col} {kind}")
    if "pp_source" not in cols:
        # Every row written before 2.8.0 came from EDDN, and an EDDN arrival
        # always says who holds the system in Powerplay.
        conn.execute("UPDATE systems SET source = 'eddn' WHERE source IS NULL")
        conn.execute("UPDATE systems SET pp_source = 'eddn', pp_updated = updated WHERE source = 'eddn'")
        conn.execute("UPDATE systems SET changed = updated WHERE changed IS NULL")
        conn.execute(
            "UPDATE systems SET controller_inf = (SELECT p.influence FROM presence p WHERE p.system_lc = "
            "systems.name_lc AND p.faction_lc = lower(systems.controller)), runner_up = (SELECT MAX(p.influence) "
            "FROM presence p WHERE p.system_lc = systems.name_lc AND p.faction_lc != lower(coalesce(systems.controller, ''))) "
            "WHERE controller_inf IS NULL")
        conn.commit()
    conn.execute("CREATE INDEX IF NOT EXISTS systems_xz ON systems(x, z)")
    conn.execute("CREATE INDEX IF NOT EXISTS systems_changed ON systems(changed)")
    return conn


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _epoch(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return float(calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def age_text(ts: str | None) -> str:
    e = _epoch(ts)
    if e is None:
        return "unknown age"
    mins = max(0, int((time.time() - e) / 60))
    if mins < 60:
        return f"{mins} min ago"
    if mins < 48 * 60:
        return f"{mins // 60} h ago"
    return f"{mins // 1440} days ago"


# ------------------------------------------------------------ the network ---

class _Quiet(Exception):
    """The relay sent nothing for too long; reconnect."""


def _frames_pyzmq(stop: threading.Event) -> Iterator[bytes | None]:
    import zmq  # type: ignore
    ctx = zmq.Context.instance()
    s = ctx.socket(zmq.SUB)
    s.setsockopt(zmq.SUBSCRIBE, b"")
    s.setsockopt(zmq.RCVTIMEO, 1000)
    s.setsockopt(zmq.LINGER, 0)
    s.connect(f"tcp://{RELAY_HOST}:{RELAY_PORT}")
    try:
        while not stop.is_set():
            try:
                yield s.recv()
            except zmq.Again:
                yield None
    finally:
        s.close(0)


def _frames_builtin(stop: threading.Event) -> Iterator[bytes | None]:
    """Minimal ZeroMQ (ZMTP 3.0, NULL security) SUB client: greeting, READY
    with Socket-Type SUB, subscribe to everything, then read message frames."""
    sock = socket.create_connection((RELAY_HOST, RELAY_PORT), timeout=30)
    try:
        sock.sendall(b"\xff" + b"\x00" * 8 + b"\x7f" + bytes([3, 0]) + b"NULL".ljust(20, b"\x00") + b"\x00" * 32)
        body = b"\x05READY" + b"\x0bSocket-Type" + struct.pack(">I", 3) + b"SUB"
        sock.sendall(bytes([0x04, len(body)]) + body)
        sock.sendall(b"\x00\x01\x01")  # subscribe, empty topic
        sock.settimeout(1.0)
        buf = bytearray()
        greeted = False
        while not stop.is_set():
            try:
                chunk = sock.recv(65536)
                if not chunk:
                    raise ConnectionError("relay closed the connection")
                buf += chunk
            except socket.timeout:
                yield None
                continue
            if not greeted:
                if len(buf) < 64:
                    continue
                if buf[0] != 0xFF or buf[9] != 0x7F:
                    raise ConnectionError("not a ZeroMQ peer")
                del buf[:64]
                greeted = True
            while True:
                if len(buf) < 2:
                    break
                flags = buf[0]
                if flags & 0x02:
                    if len(buf) < 9:
                        break
                    size, head = struct.unpack(">Q", bytes(buf[1:9]))[0], 9
                else:
                    size, head = buf[1], 2
                if size > 1024 * 1024:
                    raise ConnectionError("frame too large")
                if len(buf) < head + size:
                    break
                frame = bytes(buf[head:head + size])
                del buf[:head + size]
                if not flags & 0x04:  # skip commands (READY, PING)
                    yield frame
    finally:
        sock.close()


def frames(stop: threading.Event) -> Iterator[bytes | None]:
    """Raw EDDN messages, or None about once a second while waiting."""
    try:
        import zmq  # noqa: F401  # type: ignore
        source = _frames_pyzmq
    except ImportError:
        source = _frames_builtin
    last = time.time()
    for f in source(stop):
        if f is not None:
            last = time.time()
        elif time.time() - last > SILENCE_S:
            raise _Quiet()
        yield f


MAX_MESSAGE = 1_000_000   # decompressed bytes; real arrivals are a few kilobytes


def parse(raw: bytes, now: float | None = None) -> dict | None:
    """A live-galaxy system arrival with faction data, or None. The timestamp
    is rebuilt from the parsed time and numbers are coerced, so nothing but
    validated values leaves this function in those fields."""
    try:
        z = zlib.decompressobj()
        text = z.decompress(raw, MAX_MESSAGE)
        if z.unconsumed_tail or len(text) >= MAX_MESSAGE:
            return None  # oversized or a decompression bomb
        env = json.loads(text)
    except (zlib.error, ValueError):
        return None
    if not isinstance(env, dict):
        return None
    ref = str(env.get("$schemaRef") or "")
    if not ref.endswith("/schemas/journal/1") and not ref.endswith("/schemas/journal/1#"):
        return None  # other schemas, and /test feeds
    msg = env.get("message") or {}
    if msg.get("event") not in LOCATION_EVENTS or not msg.get("StarSystem"):
        return None
    if not msg.get("Factions") and not msg.get("ControllingPower"):
        return None
    version = str((env.get("header") or {}).get("gameversion") or "")
    if version.startswith(("2.", "3.")):
        return None  # Legacy galaxy
    ts = msg.get("timestamp")
    t = _epoch(ts) if isinstance(ts, str) and len(ts) <= 25 else None
    now = now or time.time()
    if t is None or t < now - MAX_AGE_S or t > now + 600:
        return None
    msg = dict(msg)
    # Never later than when it arrived, so a forged future time cannot lock
    # out later reports.
    msg["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(t, now)))
    try:
        msg["Population"] = int(msg["Population"]) if msg.get("Population") is not None else None
        msg["SystemAddress"] = int(msg["SystemAddress"]) if msg.get("SystemAddress") is not None else None
        pos = msg.get("StarPos")
        msg["StarPos"] = [float(v) for v in pos][:3] if isinstance(pos, list) and len(pos) == 3 else [None] * 3
        if not all(v is None or math.isfinite(v) for v in msg["StarPos"]):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    uploader = (env.get("header") or {}).get("uploaderID")
    msg["_uploader"] = str(uploader)[:64] if uploader else ""
    return msg


# ------------------------------------------------------------- the store ---

class Watch:
    """What the campaign cares about, re-read from campaign.json now and then."""

    def __init__(self, data_dir: str | None):
        self.data_dir = data_dir
        self.loaded = 0.0
        self.systems: set[str] = set()
        self.factions: dict[str, str] = {}
        self.powers: dict[str, str] = {}

    def refresh(self) -> None:
        if time.time() - self.loaded < WATCH_RELOAD_S:
            return
        self.loaded = time.time()
        camp = core.load_campaign(self.data_dir)
        self.systems = {t.lower() for t in camp.get("targets") or []}
        if camp.get("home_system"):
            self.systems.add(camp["home_system"].lower())
        self.factions = {k: camp[k] for k in ("our_faction", "target_faction") if camp.get(k)}
        self.powers = {k: camp[k] for k in ("our_power", "target_power") if camp.get(k)}


def _states(f: dict) -> set[str]:
    return set(f.get("active") or []) | set(f.get("pending") or [])


def compare(old: dict | None, new: dict, watch: Watch) -> list[tuple[str, str]]:
    """Alerts for one system update: (level, text). Level 'major' is worth
    saying out loud; 'info' is kept for when the commander asks."""
    out: list[tuple[str, str]] = []
    if not old:
        return out  # first report of a system: nothing to compare with
    name = new["system"]
    watched = name.lower() in watch.systems
    ours, theirs = watch.factions.get("our_faction"), watch.factions.get("target_faction")
    now_f = {f["name"]: f for f in new.get("factions") or []}
    was_f = {f["name"]: f for f in (old or {}).get("factions") or []}
    if old and watched and old.get("controlling_faction") and new.get("controlling_faction") \
            and old["controlling_faction"] != new["controlling_faction"]:
        out.append(("major", f"{name}: control passed from {old['controlling_faction']} to {new['controlling_faction']}."))
    for fac in (ours, theirs):
        if not fac or fac not in now_f:
            continue
        fresh = _states(now_f[fac]) - (_states(was_f[fac]) if fac in was_f else set())
        for st in sorted(fresh & CONFLICTS):
            out.append(("major", f"{name}: {fac} is going to {st.replace('CivilWar', 'civil war').lower()}."))
        for st in sorted(fresh & {"Expansion", "Retreat"}):
            out.append(("info", f"{name}: {fac} now has {st}."))
        if watched and old and fac in was_f:
            d = round(now_f[fac]["influence"] - was_f[fac]["influence"], 1)
            if fac == theirs and d >= SWING_ALERT:
                out.append(("info", f"{name}: {fac} up {d} to {now_f[fac]['influence']}%. Someone is working for them."))
            if fac == ours and d <= -SWING_ALERT:
                out.append(("info", f"{name}: {fac} down {abs(d)} to {now_f[fac]['influence']}%."))
    pp_new, pp_old = new.get("powerplay") or {}, (old or {}).get("powerplay") or {}
    our_power = watch.powers.get("our_power")
    if our_power and pp_new.get("controlling_power") == our_power:
        u, r = pp_new.get("undermining") or 0, pp_new.get("reinforcement") or 0
        ou, orr = pp_old.get("undermining") or 0, pp_old.get("reinforcement") or 0
        if u > r and not ou > orr and u > 0:
            out.append(("major", f"{name}: {our_power} is being undermined, {u:,} against {r:,} reinforcement."))
    if old and watched and pp_old.get("controlling_power") != pp_new.get("controlling_power") \
            and (pp_old.get("controlling_power") or pp_new.get("controlling_power")):
        out.append(("major", f"{name}: Powerplay control changed from {pp_old.get('controlling_power') or 'none'} "
                             f"to {pp_new.get('controlling_power') or 'none'}."))
    return out


def _same_key(sysd: dict) -> str:
    """Everything a consumer can see except when and from where, so a repeat
    only counts when the whole record matches."""
    return json.dumps({k: v for k, v in sysd.items() if k not in ("timestamp", "source", "confirmed")},
                      sort_keys=True, separators=(",", ":"))


def _compact(sysd: dict) -> dict:
    return {"inf": {f["name"]: f["influence"] for f in sysd.get("factions") or []},
            "states": {f["name"]: sorted(_states(f)) for f in sysd.get("factions") or [] if _states(f)},
            "pp": {k: v for k, v in (sysd.get("powerplay") or {}).items() if v not in (None, [], "")}}


_DROP = set("<>{}[]`\\|")


def _clean(v: Any) -> Any:
    """EDDN text comes from other players' uploaders and reaches the assistant,
    so names are shortened and stripped of markup, like teammate data."""
    if isinstance(v, str):
        s = "".join(ch for ch in v if ch.isprintable() and ch not in _DROP)
        return " ".join(s.split())[:80]
    if isinstance(v, list):
        return [_clean(x) for x in v[:40]]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in list(v.items())[:40]}
    return v


def source_rank(source: str | None, confirms: int | None = 0) -> int:
    """How much a reading is trusted, for the map's precedence rule."""
    if source == "eddn" and (confirms or 0) >= 2:
        source = "eddn2"
    return SOURCE_RANK.get(source or "", -1)


def may_replace(old_rank: int, old_ts: str | None, new_rank: int, new_ts: str | None,
                hold_s: float = STRONG_HOLD_S) -> bool:
    """Whether a new reading replaces the one kept. Never an older reading
    over a newer one; a weaker reading only once the stronger one is old."""
    if old_rank < 0 or not old_ts:
        return True
    if not new_ts or new_ts < old_ts:
        return False
    if new_rank >= old_rank:
        return True
    a, b = _epoch(old_ts), _epoch(new_ts)
    return a is not None and b is not None and b - a >= hold_s


def _norm_state(s: Any) -> str:
    return "".join(str(s or "").split()).lower()


def map_fields(sysd: dict) -> tuple[float | None, float | None, int]:
    """(controller influence, runner-up influence, state flags) for one system."""
    facs = sysd.get("factions") or []
    ctrl = (sysd.get("controlling_faction") or "").lower()
    cinf = next((f.get("influence") for f in facs if (f.get("name") or "").lower() == ctrl), None)
    run = max((f.get("influence") or 0.0 for f in facs if (f.get("name") or "").lower() != ctrl), default=None)
    flags = 0
    for f in facs:
        states = {_norm_state(x) for x in list(f.get("active") or []) + list(f.get("pending") or []) + [f.get("state")]}
        if states & _CONFLICT_N:
            flags |= FLAG_CONFLICT
        if states & _BOOM_N:
            flags |= FLAG_BOOM
        if states & _TROUBLE_N:
            flags |= FLAG_TROUBLE
    return cinf, run, flags


def _state_text(f: dict) -> str:
    """Every state a faction is in, for the presence table."""
    out: list[str] = []
    for x in [f.get("state")] + list(f.get("active") or []) + list(f.get("pending") or []):
        if x and x != "None" and x not in out:
            out.append(str(x))
    return ",".join(out[:8])


def write_map(conn: sqlite3.Connection, name: str, sysd: dict, ts: str, source: str,
              pos: Any = None, address: Any = None, population: Any = None,
              confirms: int = 0, factions: bool = True, powerplay: bool = True) -> tuple[bool, bool]:
    """Save one reading into the map columns if the precedence rule allows.
    factions=False or powerplay=False leaves that half alone (a reading that
    carries no faction table, or no Powerplay). Returns (factions taken,
    Powerplay taken). The caller commits."""
    key = name.lower()
    conn.execute("INSERT OR IGNORE INTO systems (name_lc, name) VALUES (?, ?)", (key, name))
    row = conn.execute("SELECT source, updated, confirms, pp_source, pp_updated, controller, power FROM systems "
                       "WHERE name_lc = ?", (key,)).fetchone()
    new_rank = source_rank(source, confirms)
    take_f = factions and may_replace(source_rank(row[0], row[2]), row[1], new_rank, ts)
    take_p = powerplay and may_replace(source_rank(row[3], row[2] if row[3] == "eddn" else 0), row[4], new_rank, ts)
    pos = pos if isinstance(pos, (list, tuple)) and len(pos) == 3 else (None, None, None)
    conn.execute("UPDATE systems SET name = ?, x = coalesce(?, x), y = coalesce(?, y), z = coalesce(?, z), "
                 "address = coalesce(?, address) WHERE name_lc = ?", (name, pos[0], pos[1], pos[2], address, key))
    if take_f:
        cinf, run, flags = map_fields(sysd)
        conn.execute("UPDATE systems SET population = coalesce(?, population), controller = ?, updated = ?, source = ?, "
                     "controller_inf = ?, runner_up = ?, flags = ? WHERE name_lc = ?",
                     (population, sysd.get("controlling_faction"), ts, source, cinf, run, flags, key))
        conn.execute("DELETE FROM presence WHERE system_lc = ?", (key,))
        conn.executemany("INSERT OR REPLACE INTO presence VALUES (?,?,?,?,?,?)",
                         [(f["name"].lower(), key, f["name"], f.get("influence"), _state_text(f), ts)
                          for f in sysd.get("factions") or [] if f.get("name")])
        conn.executemany(
            "INSERT INTO factions VALUES (?,?,?,?,?) ON CONFLICT(name_lc) DO UPDATE SET name = excluded.name, "
            "allegiance = excluded.allegiance, government = excluded.government, updated = excluded.updated "
            "WHERE factions.updated IS NULL OR factions.updated <= excluded.updated",
            [(f["name"].lower(), f["name"], f.get("allegiance"), f.get("government"), ts)
             for f in sysd.get("factions") or [] if f.get("name")])
    if take_p:
        pp = sysd.get("powerplay") or {}
        conn.execute("UPDATE systems SET power = ?, pp_state = ?, pp_source = ?, pp_updated = ? WHERE name_lc = ?",
                     (pp.get("controlling_power"), pp.get("state"), source, ts, key))
    # A control change: the controlling faction or the power differs from what was
    # known before (not from nothing). Stamped with the reading's time for the map's
    # "recent control changes" overlay.
    flipped = False
    if take_f and row[0] is not None:
        old, new = (row[5] or "").lower(), (sysd.get("controlling_faction") or "").lower()
        flipped = bool(old and new and old != new)
    if take_p and row[3] is not None:
        old_p = (row[6] or "").lower()
        new_p = ((sysd.get("powerplay") or {}).get("controlling_power") or "").lower()
        flipped = flipped or old_p != new_p
    if flipped:
        conn.execute("UPDATE systems SET ctrl_changed = ? WHERE name_lc = ?", (ts, key))
        # The map's time slider replays these: what controlled the system before ts.
        new_c = sysd.get("controlling_faction") if take_f else row[5]
        new_p = (sysd.get("powerplay") or {}).get("controlling_power") if take_p else row[6]
        conn.execute("INSERT INTO changes VALUES (?,?,?,?,?,?)", (key, ts, row[5], row[6], new_c, new_p))
    if take_f or take_p:
        conn.execute("UPDATE systems SET changed = ? WHERE name_lc = ?", (_utc_now(), key))
    return take_f, take_p


def record_journal(ev: dict, data_dir: str | None = None) -> bool:
    """Save the commander's own arrival (FSDJump, Location, CarrierJump) for
    the map as a verified reading. Never used for BGS scenarios: those read the
    journal directly. Returns True when anything was saved."""
    if ev.get("event") not in LOCATION_EVENTS or not ev.get("StarSystem"):
        return False
    if not ev.get("Factions") and not ev.get("Population") and not ev.get("ControllingPower"):
        return False  # an empty system on the way somewhere
    t = _epoch(ev.get("timestamp")) if isinstance(ev.get("timestamp"), str) else None
    if t is None:
        return False
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(t, time.time())))
    sysd = _clean(core.system_from_journal(ev))
    pos = ev.get("StarPos")
    try:
        pos = [float(v) for v in pos] if isinstance(pos, list) and len(pos) == 3 else None
        if pos and not all(math.isfinite(v) for v in pos):
            pos = None
        pop = int(ev["Population"]) if ev.get("Population") is not None else None
        addr = int(ev["SystemAddress"]) if ev.get("SystemAddress") is not None else None
    except (TypeError, ValueError, OverflowError):
        return False
    conn = connect(data_dir)
    try:
        f, p = write_map(conn, sysd["system"], sysd, ts, "own", pos, addr, pop)
        conn.commit()
    finally:
        conn.close()
    return f or p


def store(conn: sqlite3.Connection, msg: dict, watch: Watch) -> list[tuple[str, str]]:
    """Save one arrival. Returns the alerts it raised."""
    sysd = _clean(core.system_from_journal(msg))
    sysd["source"] = "eddn"
    if not sysd.get("system") or not msg.get("timestamp"):
        return []
    name = sysd["system"]
    key = name.lower()
    ts = msg["timestamp"]
    uploader = msg.get("_uploader") or ""
    row = conn.execute("SELECT updated, data, uploaders, confirms, confirmed, confirmed_at "
                       "FROM systems WHERE name_lc = ?", (key,)).fetchone()
    latest = json.loads(row[1]) if row and row[1] else None
    confirmed = json.loads(row[4]) if row and row[4] else None
    confirmed_at = row[5] if row else None
    # When the feed last spoke about this system. The updated column can hold
    # a newer reading from the commander's own journal or a seed.
    feed_ts = ((latest or {}).get("timestamp") or (row[0] if row else "")) or ""
    # Anyone can post to EDDN and the uploader ID is whatever the sender
    # claims, so no report can be verified. Requiring a second, different
    # uploader ID to repeat the same numbers filters out buggy clients and
    # one-off bad data; it does not stop a determined forger. That is why live
    # data is only used for labelled advice and alerts, never for change
    # report snapshots, simulator scenarios, observations or campaign results.
    if latest is not None and _same_key(latest) == _same_key(sysd):
        seen = set(json.loads(row[2] or "[]"))
        if not uploader or uploader in seen:
            return []  # the same uploader repeating itself proves nothing
        seen.add(uploader)
        confirms = int(row[3] or 1) + 1
        updated = max(feed_ts, ts)
        data = sysd if ts >= feed_ts else latest
    else:
        if row and feed_ts >= ts:
            return []  # an older report that disagrees with what we have
        seen = {uploader} if uploader else set()
        confirms = 1
        updated, data = ts, sysd
    data["timestamp"] = updated

    alerts: list[tuple[str, str]] = []
    pp = data.get("powerplay") or {}
    if confirms >= 2 and (confirmed is None or _compact(confirmed) != _compact(data)):
        names = {f["name"] for f in data.get("factions") or []}
        interesting = key in watch.systems or names & set(watch.factions.values()) \
            or pp.get("controlling_power") in set(watch.powers.values())
        if interesting:
            conn.execute("INSERT INTO history VALUES (?,?,?,?)",
                         (key, updated, data.get("controlling_faction"),
                          json.dumps(_compact(data), separators=(",", ":"))))
            alerts = compare(confirmed, data, watch)
        confirmed, confirmed_at = data, updated
    elif confirms >= 2 and confirmed is not None:
        confirmed["timestamp"], confirmed_at = updated, updated  # same picture, seen again

    # The map columns (controller, power, presence) follow the precedence
    # rule, so a fresh reading from the commander's own journal is not
    # overwritten by a feed report hours later. The feed's own columns always
    # follow the feed.
    write_map(conn, name, data, updated, "eddn", msg.get("StarPos"), msg.get("SystemAddress"),
              msg.get("Population"), confirms=confirms)
    conn.execute("UPDATE systems SET data = ?, uploaders = ?, confirms = ?, confirmed = ?, confirmed_at = ? "
                 "WHERE name_lc = ?",
                 (json.dumps(data, separators=(",", ":")), json.dumps(sorted(seen)[-10:]), confirms,
                  json.dumps(confirmed, separators=(",", ":")) if confirmed else None, confirmed_at, key))
    for level, text in alerts:
        conn.execute("INSERT INTO alerts (utc, level, system, text) VALUES (?,?,?,?)",
                     (_utc_now(), level, name, text))
    return alerts


def _set_meta(conn: sqlite3.Connection, **kv) -> None:
    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", [(k, str(v)) for k, v in kv.items()])


def prune(conn: sqlite3.Connection) -> None:
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - HISTORY_DAYS * 86400))
    conn.execute("DELETE FROM history WHERE updated < ?", (cutoff,))
    conn.execute("DELETE FROM changes WHERE ts < ?", (cutoff,))
    conn.execute("DELETE FROM alerts WHERE id <= (SELECT MAX(id) FROM alerts) - ?", (MAX_ALERTS,))
    conn.commit()


# ------------------------------------------------------------ the listener ---

class Listener:
    """Background EDDN listener. on_alert gets a list of major alert texts."""

    def __init__(self, data_dir: str | None = None,
                 on_alert: Callable[[list[str]], None] | None = None,
                 on_message: Callable[[dict, list[tuple[str, str]]], None] | None = None):
        self.data_dir = data_dir
        self.on_alert = on_alert
        self.on_message = on_message
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.heard = 0
        self.kept = 0

    def start(self) -> "Listener":
        self.thread = threading.Thread(target=self.run, name="ed-territory-eddn", daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        conn = connect(self.data_dir)
        prune(conn)
        watch = Watch(self.data_dir)
        backoff = 5.0
        while not self.stop_event.is_set():
            try:
                _set_meta(conn, connected="yes", connected_at=_utc_now())
                conn.commit()
                last_commit = time.time()
                for raw in frames(self.stop_event):
                    if raw is not None:
                        self.heard += 1
                        msg = parse(raw)
                        if msg:
                            watch.refresh()
                            alerts = store(conn, msg, watch)
                            self.kept += 1
                            backoff = 5.0
                            if self.on_message:
                                self.on_message(msg, alerts)
                            major = [t for lvl, t in alerts if lvl == "major"]
                            if major and self.on_alert:
                                try:
                                    self.on_alert(major)
                                except Exception:
                                    pass
                    if time.time() - last_commit >= COMMIT_S:
                        _set_meta(conn, last_message=_utc_now(), heard=self.heard, kept=self.kept)
                        conn.commit()
                        last_commit = time.time()
            except Exception as e:  # network trouble: wait and reconnect
                try:
                    _set_meta(conn, connected="no", last_error=f"{type(e).__name__}: {e}"[:200])
                    conn.commit()
                except sqlite3.Error:
                    pass
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, 300.0)
        try:
            _set_meta(conn, connected="no")
            conn.commit()
        finally:
            conn.close()


# --------------------------------------------------------------- queries ---

def _read(data_dir: str | None) -> sqlite3.Connection | None:
    if not os.path.exists(db_path(data_dir)):
        return None
    return connect(data_dir)


def lookup(name: str, data_dir: str | None = None, unconfirmed: bool = False) -> dict | None:
    """Live record for a system in the shared system shape. By default only a
    picture repeated under two different uploader IDs; with unconfirmed=True
    the latest report, marked 'confirmed': False when nobody has repeated it.
    Either way it is unverified player data (see store())."""
    conn = _read(data_dir)
    if not conn:
        return None
    try:
        row = conn.execute("SELECT confirmed, data, confirms FROM systems WHERE name_lc = ?",
                           (name.strip().lower(),)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    if row[0] and not unconfirmed:
        sysd = json.loads(row[0])
        sysd["confirmed"] = True
    elif unconfirmed and row[1]:
        sysd = json.loads(row[1])
        sysd["confirmed"] = int(row[2] or 0) >= 2
    else:
        return None
    sysd["source"] = ("live feed, unverified player reports" if sysd["confirmed"]
                      else "live feed, one unverified player report")
    return sysd


def presence(faction: str, data_dir: str | None = None, limit: int = 40) -> list[dict]:
    conn = _read(data_dir)
    if not conn:
        return []
    try:
        rows = conn.execute(
            "SELECT s.name, p.influence, p.state, s.controller, p.updated FROM presence p "
            "JOIN systems s ON s.name_lc = p.system_lc WHERE p.faction_lc = ? "
            "ORDER BY p.influence DESC LIMIT ?", (faction.strip().lower(), limit)).fetchall()
    finally:
        conn.close()
    return [{"system": r[0], "influence": r[1], "state": r[2], "controls": (r[3] or "").lower() == faction.strip().lower(),
             "updated": r[4]} for r in rows]


def power_systems(power: str, data_dir: str | None = None, limit: int = 40) -> list[dict]:
    """Systems a power controls, most under threat first."""
    conn = _read(data_dir)
    if not conn:
        return []
    try:
        rows = conn.execute("SELECT name, data, updated FROM systems WHERE lower(power) = ?",
                            (power.strip().lower(),)).fetchall()
    finally:
        conn.close()
    out = []
    for name, data, updated in rows:
        pp = (json.loads(data).get("powerplay") or {})
        u, r = pp.get("undermining") or 0, pp.get("reinforcement") or 0
        out.append({"system": name, "state": pp.get("state"), "progress": pp.get("control_progress"),
                    "undermining": u, "reinforcement": r, "updated": updated})
    out.sort(key=lambda s: (s["undermining"] - s["reinforcement"]), reverse=True)
    return out[:limit]


def region(center: str, radius: float, data_dir: str | None = None) -> list[dict]:
    """Systems heard live within radius of a system whose position is known."""
    conn = _read(data_dir)
    if not conn:
        return []
    try:
        c = conn.execute("SELECT x, y, z FROM systems WHERE name_lc = ?", (center.strip().lower(),)).fetchone()
        if not c or c[0] is None:
            return []
        rows = conn.execute(
            "SELECT name, x, y, z, controller, power, updated FROM systems WHERE x BETWEEN ? AND ? "
            "AND y BETWEEN ? AND ? AND z BETWEEN ? AND ?",
            (c[0] - radius, c[0] + radius, c[1] - radius, c[1] + radius, c[2] - radius, c[2] + radius)).fetchall()
    finally:
        conn.close()
    out = []
    for name, x, y, z, ctrl, power, updated in rows:
        d = math.dist((x, y, z), c)
        if d <= radius:
            out.append({"system": name, "distance": round(d, 1), "controller": ctrl, "power": power, "updated": updated})
    return sorted(out, key=lambda s: s["distance"])


def recent_alerts(data_dir: str | None = None, hours: float = 24, limit: int = 10) -> list[dict]:
    conn = _read(data_dir)
    if not conn:
        return []
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))
    try:
        rows = conn.execute("SELECT utc, level, text, system FROM alerts WHERE utc >= ? ORDER BY id DESC LIMIT ?",
                            (cutoff, limit)).fetchall()
    finally:
        conn.close()
    return [{"utc": r[0], "level": r[1], "text": r[2], "system": r[3] or None} for r in rows]


def place_alerts(alerts: list[dict], data_dir: str | None = None, here: tuple | None = None) -> list[dict]:
    """Add to each alert its system's distance from you (ly, when both
    positions are known) and the powers it concerns: the power holding the
    system and any power named in the text. The map opens on just those."""
    conn = _read(data_dir)
    if not conn:
        return alerts
    try:
        powers = [r[0] for r in conn.execute("SELECT DISTINCT power FROM systems WHERE power IS NOT NULL")]
        for a in alerts:
            row = None
            if a.get("system"):
                row = conn.execute("SELECT name, x, y, z, power FROM systems WHERE name_lc = ?",
                                   (a["system"].lower(),)).fetchone()
            text = a.get("text") or ""
            named = [p for p in powers if p and p in text]
            held = row[4] if row and row[4] else None
            a["powers"] = list(dict.fromkeys(([held] if held else []) + named))
            if row:
                a["system"] = row[0]
            a["ly"] = (round(math.dist(here, (row[1], row[2], row[3])), 1)
                       if here and row and row[1] is not None else None)
    finally:
        conn.close()
    return alerts


def history(name: str, data_dir: str | None = None, limit: int = 20) -> list[dict]:
    conn = _read(data_dir)
    if not conn:
        return []
    try:
        rows = conn.execute("SELECT updated, controller, data FROM history WHERE system_lc = ? "
                            "ORDER BY updated DESC LIMIT ?", (name.strip().lower(), limit)).fetchall()
    finally:
        conn.close()
    return [{"updated": r[0], "controller": r[1], **json.loads(r[2])} for r in rows]


def pp_history_systems(data_dir: str | None = None, limit: int = 3000) -> list[str]:
    """Systems with Powerplay progress in the confirmed history, for learning
    how far a merit moves the control bar."""
    conn = _read(data_dir)
    if not conn:
        return []
    try:
        rows = conn.execute("SELECT DISTINCT system_lc FROM history WHERE data LIKE '%\"control_progress\"%' "
                            "LIMIT ?", (limit,)).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def stats(data_dir: str | None = None) -> dict[str, Any]:
    conn = _read(data_dir)
    if not conn:
        return {}
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        meta["systems"] = conn.execute("SELECT COUNT(*) FROM systems").fetchone()[0]
        day = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
        meta["systems_24h"] = conn.execute("SELECT COUNT(*) FROM systems WHERE updated >= ?", (day,)).fetchone()[0]
    finally:
        conn.close()
    return meta


# ------------------------------------------------------------ formatting ---

def format_status(data_dir: str | None = None, alerts: int = 5) -> str:
    st = stats(data_dir)
    if not st:
        return "The live feed has not run yet. It starts with COVAS:NEXT, or run 'live listen'."
    camp = core.load_campaign(data_dir)
    lines = [f"Live feed: {'connected' if st.get('connected') == 'yes' else 'not connected'}, "
             f"{st['systems']:,} systems known, {st['systems_24h']:,} updated in the last 24 h "
             f"(last message {age_text(st.get('last_message'))})."]
    watched = [s for s in ([camp.get("home_system")] + list(camp.get("targets") or [])) if s]
    for name in watched[:8]:
        rec = lookup(name, data_dir, unconfirmed=True)
        if rec:
            note = "" if rec["confirmed"] else " (one report so far, unconfirmed)"
            lines.append(f"  {rec['system']}: {rec.get('controlling_faction')} controls, heard {age_text(rec['timestamp'])}{note}.")
        else:
            lines.append(f"  {name}: not heard yet.")
    al = recent_alerts(data_dir, limit=alerts)
    if al:
        lines.append("Alerts, last 24 h (from unverified player reports):")
        lines += [f"  {a['text']} ({age_text(a['utc'])})" for a in al]
    else:
        lines.append("No alerts in the last 24 h.")
    return "\n".join(lines)


def format_presence(faction: str, data_dir: str | None = None, limit: int = 15) -> str:
    rows = presence(faction, data_dir, limit=200)
    if not rows:
        return f"No live reports of {faction} yet. Coverage grows as players fly through its systems."
    held = sum(1 for r in rows if r["controls"])
    lines = [f"{faction}: present in {len(rows)} systems heard live, controls {held}."]
    for r in rows[:limit]:
        lines.append(f"  {r['system']}: {r['influence']}%{' (controls)' if r['controls'] else ''}, "
                     f"{r['state'] or 'None'}, {age_text(r['updated'])}")
    return "\n".join(lines)


def format_power(power: str, data_dir: str | None = None, limit: int = 10) -> str:
    rows = power_systems(power, data_dir, limit=500)
    if not rows:
        return f"No live reports of systems controlled by {power} yet."
    lines = [f"{power}: {len(rows)} controlled systems heard live. Most under pressure first:"]
    for r in rows[:limit]:
        prog = f", progress {round(r['progress'] * 100)}%" if isinstance(r["progress"], (int, float)) else ""
        lines.append(f"  {r['system']}: {r['state'] or '?'}{prog}, undermining {r['undermining']:,} "
                     f"vs reinforcement {r['reinforcement']:,}, {age_text(r['updated'])}")
    return "\n".join(lines)


def format_region(center: str, radius: float, data_dir: str | None = None, limit: int = 25) -> str:
    rows = region(center, radius, data_dir)
    if not rows:
        return f"No live data around {center} yet (its position is learned once someone reports it)."
    lines = [f"Heard live within {radius:g} ly of {center}: {len(rows)} systems."]
    for r in rows[:limit]:
        pw = f", {r['power']}" if r["power"] else ""
        lines.append(f"  {r['system']} ({r['distance']} ly): {r['controller'] or '?'}{pw}, {age_text(r['updated'])}")
    return "\n".join(lines)
