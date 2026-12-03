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
"""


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
                      ("confirmed", "TEXT"), ("confirmed_at", "TEXT")):
        if col not in cols:  # live.db from 2.4.0
            conn.execute(f"ALTER TABLE systems ADD COLUMN {col} {kind}")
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
        updated = max(row[0] or "", ts)
        data = sysd if ts >= (row[0] or "") else latest
    else:
        if row and (row[0] or "") >= ts:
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

    pos = msg.get("StarPos") or [None, None, None]
    conn.execute(
        "INSERT OR REPLACE INTO systems (name_lc, name, address, x, y, z, population, controller, power, pp_state, "
        "updated, data, uploaders, confirms, confirmed, confirmed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, name, msg.get("SystemAddress"), pos[0], pos[1], pos[2], msg.get("Population"),
         data.get("controlling_faction"), pp.get("controlling_power"), pp.get("state"), updated,
         json.dumps(data, separators=(",", ":")), json.dumps(sorted(seen)[-10:]), confirms,
         json.dumps(confirmed, separators=(",", ":")) if confirmed else None, confirmed_at))
    conn.execute("DELETE FROM presence WHERE system_lc = ?", (key,))
    conn.executemany("INSERT OR REPLACE INTO presence VALUES (?,?,?,?,?,?)",
                     [(f["name"].lower(), key, f["name"], f["influence"], f.get("state"), updated)
                      for f in data.get("factions") or []])
    for level, text in alerts:
        conn.execute("INSERT INTO alerts (utc, level, system, text) VALUES (?,?,?,?)",
                     (_utc_now(), level, name, text))
    return alerts


def _set_meta(conn: sqlite3.Connection, **kv) -> None:
    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", [(k, str(v)) for k, v in kv.items()])


def prune(conn: sqlite3.Connection) -> None:
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - HISTORY_DAYS * 86400))
    conn.execute("DELETE FROM history WHERE updated < ?", (cutoff,))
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
        rows = conn.execute("SELECT utc, level, text FROM alerts WHERE utc >= ? ORDER BY id DESC LIMIT ?",
                            (cutoff, limit)).fetchall()
    finally:
        conn.close()
    return [{"utc": r[0], "level": r[1], "text": r[2]} for r in rows]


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
