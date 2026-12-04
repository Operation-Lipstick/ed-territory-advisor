"""Seed the territory map from a nightly galaxy dump.

The map fills from EDDN, your journals and your squadron as you play. A seed
gives it the whole populated galaxy on day one. Every user picks:

- Spansh, full: factions, influence, states and Powerplay for every populated
  system (about 4.7 GB compressed). Power mode is complete straight away.
- EDSM, smaller: factions and influence, no Powerplay (about 540 MB).
- Live only: no download.

A seed is a cache. Rows are tagged source 'seed' and stamped with each
system's own update time from the dump, so they age honestly, and any newer
reading from the feed, a journal or the squadron replaces them. Seed rows can
be removed at any time without touching live rows.

The download is streamed straight into the importer and never kept unless
asked, so a 4.7 GB dump needs no 4.7 GB of disk. Rows are first written to a
staging file; a cancel or an error before the end leaves live.db untouched.

Seed data is unverified and display only: it never reaches BGS scenarios,
observations or the simulator.

Standard library only, so it runs inside COVAS:NEXT.
"""

from __future__ import annotations

import gzip
import io
import json
import math
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import zlib
from typing import Any, Callable

import ed_territory_live as live
import ed_territory_map as tmap

SOURCES = {
    "spansh": {"label": "Spansh, full (with Powerplay)", "url": "https://downloads.spansh.co.uk/galaxy_populated.json.gz",
               "size": "about 4.7 GB download", "max_bytes": 12_000_000_000, "powerplay": True,
               "credit": "Galaxy seed data from Spansh (spansh.co.uk)."},
    "edsm": {"label": "EDSM, smaller (no Powerplay)", "url": "https://www.edsm.net/dump/systemsPopulated.json.gz",
             "size": "about 540 MB download", "max_bytes": 3_000_000_000, "powerplay": False,
             "credit": "Galaxy seed data from EDSM (edsm.net)."},
}
USER_AGENT = "ED-Territory-Advisor (territory map seed)"
MAX_LINE = 64_000_000          # characters; real Spansh lines are a few MB at most
MAX_NAME = 64
MAX_FACTION = 80
MAX_FACTIONS = 40
MAX_POP = 10 ** 13
GALAXY_LY = 70_000.0
BATCH = 2000
_DROP = set("<>{}[]`\\|")
_TS = re.compile(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)")


class Cancelled(Exception):
    pass


# ------------------------------------------------------------- validation ---

def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def ok_system_name(v: Any) -> bool:
    return (isinstance(v, str) and 0 < len(v) <= MAX_NAME and v == v.strip() and v.isprintable()
            and not any(ch in _DROP for ch in v))


def _text(v: Any, n: int) -> str | None:
    """Short printable text without markup, or None."""
    if not isinstance(v, str):
        return None
    s = "".join(ch for ch in v if ch.isprintable() and ch not in _DROP)
    s = " ".join(s.split())[:n]
    return s or None


def _iso(v: Any, now: float) -> str | None:
    """A dump time (ISO text, 'YYYY-MM-DD HH:MM:SS' or epoch seconds) as
    YYYY-MM-DDTHH:MM:SSZ, never later than now."""
    t = None
    if _num(v) and 1.0e9 < v < 4.0e9:
        t = float(v)
    elif isinstance(v, str) and len(v) <= 40:
        m = _TS.match(v)
        if m:
            t = live._epoch(f"{m.group(1)}T{m.group(2)}")
    if t is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(t, now)))


def _states(lst: Any) -> list[str]:
    out = []
    for s in (lst or [])[:12] if isinstance(lst, list) else []:
        st = _text(s.get("state") if isinstance(s, dict) else s, 30)
        if st:
            out.append(st)
    return out


def parse_record(d: Any, fmt: str, now: float | None = None) -> dict | None:
    """One dump system as a staging row, or None when it fails validation.
    fmt is 'spansh' or 'edsm'. Influence is stored in percent (0 to 100), as
    the feed listener writes it; both dumps use fractions."""
    if not isinstance(d, dict) or not ok_system_name(d.get("name")):
        return None
    now = now or time.time()
    c = d.get("coords")
    if not isinstance(c, dict):
        return None
    pos = [c.get("x"), c.get("y"), c.get("z")]
    if not all(_num(v) and abs(v) < GALAXY_LY for v in pos):
        return None
    pop = d.get("population")
    pop = int(pop) if _num(pop) and 0 <= pop < MAX_POP else 0
    addr = d.get("id64")
    addr = addr if isinstance(addr, int) and not isinstance(addr, bool) and 0 <= addr < 2 ** 63 else None
    facs, newest = [], 0.0
    for f in (d.get("factions") or [])[:MAX_FACTIONS] if isinstance(d.get("factions"), list) else []:
        if not isinstance(f, dict):
            continue
        name, inf = _text(f.get("name"), MAX_FACTION), f.get("influence")
        if not name or not _num(inf) or not 0 <= inf <= 1:
            continue
        facs.append({"name": name, "influence": round(inf * 100, 2), "state": _text(f.get("state"), 30) or "None",
                     "active": _states(f.get("activeStates")), "pending": _states(f.get("pendingStates")),
                     "allegiance": _text(f.get("allegiance"), 30), "government": _text(f.get("government"), 30)})
        if _num(f.get("lastUpdate")):
            newest = max(newest, float(f["lastUpdate"]))
    cf = d.get("controllingFaction")
    ctrl = _text(cf.get("name"), MAX_FACTION) if isinstance(cf, dict) else None
    stamps = d.get("timestamps") if isinstance(d.get("timestamps"), dict) else {}
    date = _iso(d.get("date"), now)
    if fmt == "spansh":
        f_ts = _iso(stamps.get("factions"), now) or date
    else:
        f_ts = _iso(newest, now) if newest else date
    if not f_ts:
        return None
    has_pp, power, pstate, pp_ts = False, None, None, None
    if fmt == "spansh":
        raw = d.get("controllingPower")
        power = tmap.canonical_power(raw) if raw is not None else None
        has_pp = raw is None or power is not None   # an unknown power name stays "not known"
        pstate = _text(d.get("powerState"), 20)
        pp_ts = _iso(stamps.get("powerState"), now) or _iso(stamps.get("controllingPower"), now) or date or f_ts
    sysd = {"controlling_faction": ctrl, "factions": facs,
            "powerplay": {"controlling_power": power, "state": pstate}}
    return {"name": d["name"], "address": addr, "x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]),
            "population": pop, "sysd": sysd, "f_ts": f_ts, "has_pp": has_pp, "pp_ts": pp_ts}


def _cut(line: str) -> str:
    """Drop the bodies and stations lists, which the map never uses and which
    make up most of each Spansh line, when every field the map needs comes
    before them. Falls back to the whole line otherwise."""
    for key in (',"bodies":[', ',"stations":['):
        i = line.find(key)
        if i > 0 and line.rfind('"factions"', 0, i) > 0 and line.rfind('"date"', 0, i) > 0:
            return line[:i] + "}"
    return line


def sniff_format(d: dict) -> str:
    return "spansh" if ("timestamps" in d or "bodyCount" in d or "controllingPower" in d) else "edsm"


# -------------------------------------------------------------- streaming ---

class _Counter(io.RawIOBase):
    """Counts compressed bytes for progress, enforces the size cap and stops
    promptly on cancel. Optionally copies everything to a file (keep)."""

    def __init__(self, raw, job: "Job", max_bytes: int, copy=None):
        self.raw, self.job, self.max_bytes, self.copy = raw, job, max_bytes, copy

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        if self.job.cancel.is_set():
            raise Cancelled()
        data = self.raw.read(len(b))
        n = len(data)
        b[:n] = data
        self.job.read += n
        if self.job.read > self.max_bytes:
            raise ValueError("The download is larger than expected; stopped.")
        if self.copy and n:
            self.copy.write(data)
        return n


def _lines(text) -> Any:
    """Lines of the dump, skipping over any line longer than MAX_LINE."""
    while True:
        line = text.readline(MAX_LINE)
        if not line:
            return
        if len(line) >= MAX_LINE and not line.endswith("\n"):
            while True:  # drain the rest of the oversized line
                rest = text.readline(MAX_LINE)
                if not rest or rest.endswith("\n"):
                    break
            yield None
            continue
        yield line


class Job:
    """One seed run: state, phase and progress, read by the dashboard."""

    def __init__(self, source: str):
        self.source = source
        self.state = "running"          # running, done, unchanged, cancelled, error
        self.phase = "starting"         # starting, downloading, reading, saving, finished
        self.read = 0
        self.total = 0
        self.systems = 0
        self.skipped = 0
        self.saved = 0
        self.error = ""
        self.note = ""
        self.started = time.time()
        self.finished = 0.0
        self.cancel = threading.Event()

    def to_dict(self) -> dict:
        frac = None
        if self.phase in ("downloading", "reading") and self.total:
            frac = round(min(1.0, self.read / self.total) * 0.9, 3)
        elif self.phase == "saving" and self.systems:
            frac = round(0.9 + 0.1 * min(1.0, self.saved / self.systems), 3)
        elif self.state == "done":
            frac = 1.0
        return {"source": self.source, "state": self.state, "phase": self.phase, "read": self.read,
                "total": self.total, "progress": frac, "systems": self.systems, "skipped": self.skipped,
                "saved": self.saved, "error": self.error, "note": self.note,
                "seconds": round((self.finished or time.time()) - self.started)}


def _stage_path(data_dir: str) -> str:
    return os.path.join(data_dir, "seed_stage.db")


def _kept_path(data_dir: str, source: str) -> str:
    return os.path.join(data_dir, f"seed_{source}.json.gz")


def _remove_stage(path: str) -> None:
    for p in (path, path + "-wal", path + "-shm", path + "-journal"):
        try:
            os.remove(p)
        except OSError:
            pass


def stage(raw, data_dir: str, job: Job, max_bytes: int, fmt: str | None = None, copy=None) -> str:
    """Read a gzip dump stream into the staging file. Returns the format."""
    path = _stage_path(data_dir)
    _remove_stage(path)
    st = sqlite3.connect(path)
    st.execute("PRAGMA journal_mode=OFF")
    st.execute("PRAGMA synchronous=OFF")
    st.execute("CREATE TABLE rows (name TEXT, address INTEGER, x REAL, y REAL, z REAL, population INTEGER, "
               "sysd TEXT, f_ts TEXT, has_pp INTEGER, pp_ts TEXT)")
    batch: list[tuple] = []
    now = time.time()
    try:
        gz = gzip.GzipFile(fileobj=io.BufferedReader(_Counter(raw, job, max_bytes, copy), 1 << 20))
        text = io.TextIOWrapper(gz, encoding="utf-8", errors="replace")
        for line in _lines(text):
            if line is None:
                job.skipped += 1
                continue
            s = line.strip().rstrip(",")
            if not s.startswith("{"):
                continue  # the array's [ and ]
            try:
                d = json.loads(_cut(s))
            except ValueError:
                try:
                    d = json.loads(s)
                except ValueError:
                    job.skipped += 1
                    continue
            if fmt is None and isinstance(d, dict):
                fmt = sniff_format(d)
            rec = parse_record(d, fmt or "edsm", now)
            if not rec:
                job.skipped += 1
                continue
            batch.append((rec["name"], rec["address"], rec["x"], rec["y"], rec["z"], rec["population"],
                          json.dumps(rec["sysd"], separators=(",", ":")), rec["f_ts"], int(rec["has_pp"]), rec["pp_ts"]))
            job.systems += 1
            if len(batch) >= BATCH:
                st.executemany("INSERT INTO rows VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                batch.clear()
        if batch:
            st.executemany("INSERT INTO rows VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
        st.commit()
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as e:
        st.close()
        _remove_stage(path)
        raise ValueError(f"The dump could not be read ({type(e).__name__}).") from e
    except BaseException:
        st.close()
        _remove_stage(path)
        raise
    st.close()
    return fmt or "edsm"


def merge(data_dir: str, job: Job) -> int:
    """Copy staged rows into live.db under the precedence rule: a seed row
    never replaces a newer reading, and never a stronger one that is fresh.
    Not cancellable: once saving starts it runs to the end (about a minute)."""
    path = _stage_path(data_dir)
    st = sqlite3.connect(path)
    conn = live.connect(data_dir)
    n = 0
    try:
        cur = st.execute("SELECT name, address, x, y, z, population, sysd, f_ts, has_pp, pp_ts FROM rows ORDER BY rowid")
        while True:
            rows = cur.fetchmany(BATCH)
            if not rows:
                break
            for name, addr, x, y, z, pop, sysd, f_ts, has_pp, pp_ts in rows:
                s = json.loads(sysd)
                f, _ = live.write_map(conn, name, s, f_ts, "seed", (x, y, z), addr, pop, powerplay=False)
                p = False
                if has_pp:
                    _, p = live.write_map(conn, name, s, pp_ts, "seed", factions=False)
                n += 1 if (f or p) else 0
            job.saved += len(rows)
            conn.commit()
    finally:
        st.close()
        conn.close()
    return n


def _meta(conn, key: str) -> Any:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def seed_info(data_dir: str | None = None) -> dict | None:
    """What the last seed import was, or None."""
    if not os.path.exists(live.db_path(data_dir)):
        return None
    conn = live.connect(data_dir)
    try:
        raw = _meta(conn, "seed_import")
        rows = conn.execute("SELECT COUNT(*) FROM systems WHERE source = 'seed'").fetchone()[0]
    finally:
        conn.close()
    try:
        info = json.loads(raw) if raw else None
    except ValueError:
        info = None
    if info is None and not rows:
        return None
    return {**(info or {}), "seed_rows": rows}


def _bump_epoch(conn) -> None:
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('map_epoch', ?)", (str(time.time_ns()),))


# -------------------------------------------------------------------- run ---

def run(source: str, data_dir: str, job: Job | None = None, path: str | None = None,
        keep: bool = False, force: bool = False, opener: Callable | None = None) -> Job:
    """Import a seed. source is 'spansh' or 'edsm'. With path, read that local
    .json.gz instead of downloading. keep saves the download as
    seed_<source>.json.gz in the data folder. force skips If-Modified-Since."""
    job = job or Job(source)
    try:
        if source not in SOURCES:
            raise ValueError("Unknown seed source.")
        src = SOURCES[source]
        os.makedirs(data_dir, exist_ok=True)
        last_mod = None
        conn = live.connect(data_dir)
        try:
            prev = json.loads(_meta(conn, "seed_import") or "null") or {}
        except ValueError:
            prev = {}
        finally:
            conn.close()
        copy = None
        part = _kept_path(data_dir, source) + ".part"
        if path:
            job.phase = "reading"
            job.total = os.path.getsize(path)
            with open(path, "rb") as fh:
                fmt = stage(fh, data_dir, job, max(src["max_bytes"], job.total + 1), "spansh" if source == "spansh" else "edsm")
            origin = os.path.basename(path)
        else:
            job.phase = "downloading"
            req = urllib.request.Request(src["url"], headers={"User-Agent": USER_AGENT})
            if not force and prev.get("source") == source and prev.get("last_modified"):
                req.add_header("If-Modified-Since", prev["last_modified"])
            try:
                resp = (opener or urllib.request.urlopen)(req, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code == 304:
                    job.state, job.phase = "unchanged", "finished"
                    job.note = "The dump has not changed since the last import, so nothing was downloaded."
                    job.finished = time.time()
                    return job
                raise ValueError(f"The download failed (HTTP {e.code}).") from e
            with resp:
                size = int(resp.headers.get("Content-Length") or 0)
                if size > src["max_bytes"]:
                    raise ValueError("The dump is larger than expected; not downloaded.")
                job.total = size
                last_mod = resp.headers.get("Last-Modified")
                if keep:
                    copy = open(part, "wb")
                try:
                    fmt = stage(resp, data_dir, job, src["max_bytes"], source, copy)
                finally:
                    if copy:
                        copy.close()
            origin = src["url"]
        if job.cancel.is_set():
            raise Cancelled()
        job.phase = "saving"
        changed = merge(data_dir, job)
        conn = live.connect(data_dir)
        try:
            info = {"source": source, "format": fmt, "from": origin, "systems": job.systems, "skipped": job.skipped,
                    "changed": changed, "at": live._utc_now(), "last_modified": last_mod,
                    "powerplay": fmt == "spansh", "credit": src["credit"]}
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('seed_import', ?)", (json.dumps(info),))
            _bump_epoch(conn)
            conn.commit()
        finally:
            conn.close()
        if copy:
            os.replace(part, _kept_path(data_dir, source))
        job.state, job.phase = "done", "finished"
        job.note = f"Imported {job.systems:,} systems ({changed:,} saved, {job.skipped:,} skipped)."
    except Cancelled:
        job.state, job.phase = "cancelled", "finished"
        job.note = "Cancelled. Nothing was changed."
    except Exception as e:
        job.state, job.phase = "error", "finished"
        job.error = str(e)[:300] or type(e).__name__
    finally:
        _remove_stage(_stage_path(data_dir))
        if job.state != "done":
            try:
                os.remove(_kept_path(data_dir, source) + ".part")
            except OSError:
                pass
        job.finished = job.finished or time.time()
    return job


def remove_seed(data_dir: str) -> dict:
    """Delete seed data and keep everything from the feed, journals and the
    squadron. A row whose faction half came from the seed but whose
    Powerplay came from somewhere else keeps the Powerplay half, and the
    other way round."""
    if not os.path.exists(live.db_path(data_dir)):
        return {"ok": True, "removed": 0, "note": "There is no seed data."}
    conn = live.connect(data_dir)
    try:
        gone = [r[0] for r in conn.execute(
            "SELECT name_lc FROM systems WHERE source = 'seed' AND (pp_source IS NULL OR pp_source = 'seed')")]
        for i in range(0, len(gone), 500):
            part = gone[i:i + 500]
            marks = ",".join("?" * len(part))
            conn.execute(f"DELETE FROM presence WHERE system_lc IN ({marks})", part)
            conn.execute(f"DELETE FROM systems WHERE name_lc IN ({marks})", part)
        half = [r[0] for r in conn.execute("SELECT name_lc FROM systems WHERE source = 'seed'")]
        for i in range(0, len(half), 500):
            part = half[i:i + 500]
            marks = ",".join("?" * len(part))
            conn.execute(f"DELETE FROM presence WHERE system_lc IN ({marks})", part)
        now = live._utc_now()
        conn.execute("UPDATE systems SET source = NULL, controller = NULL, controller_inf = NULL, runner_up = NULL, "
                     "flags = 0, updated = NULL, changed = ? WHERE source = 'seed'", (now,))
        conn.execute("UPDATE systems SET power = NULL, pp_state = NULL, pp_source = NULL, pp_updated = NULL, "
                     "changed = ? WHERE pp_source = 'seed'", (now,))
        conn.execute("DELETE FROM meta WHERE key = 'seed_import'")
        _bump_epoch(conn)
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "removed": len(gone), "kept_partly": len(half),
            "note": f"Removed seed data for {len(gone):,} systems. Live, journal and squadron data kept."}


def choices() -> list[dict]:
    """The first-run options, in the order the page shows them."""
    return [{"id": "spansh", "label": SOURCES["spansh"]["label"], "size": SOURCES["spansh"]["size"],
             "recommended": True, "powerplay": True},
            {"id": "edsm", "label": SOURCES["edsm"]["label"], "size": SOURCES["edsm"]["size"],
             "recommended": False, "powerplay": False},
            {"id": "live", "label": "Live only (no download)", "size": "nothing to download",
             "recommended": False, "powerplay": True}]


class Seeder:
    """Runs one seed import at a time in the background for the dashboard."""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.job: Job | None = None
        self.lock = threading.Lock()

    def start(self, source: str, keep: bool = False, force: bool = False) -> dict:
        with self.lock:
            if self.job and self.job.state == "running":
                return {"error": "A seed import is already running.", "job": self.job.to_dict()}
            if source not in SOURCES:
                return {"error": "Pick spansh or edsm."}
            self.job = Job(source)
            job = self.job
        threading.Thread(target=run, args=(source, self.data_dir, job), kwargs={"keep": keep, "force": force},
                         daemon=True, name="ed-territory-seed").start()
        return {"ok": True, "job": job.to_dict()}

    def cancel(self) -> dict:
        job = self.job
        if not job or job.state != "running":
            return {"error": "No seed import is running."}
        if job.phase == "saving":
            return {"error": "Saving has started and finishes in about a minute; it cannot be cancelled now."}
        job.cancel.set()
        return {"ok": True}

    def status(self) -> dict:
        return {"job": self.job.to_dict() if self.job else None, "seed": seed_info(self.data_dir),
                "choices": choices()}

    def remove(self) -> dict:
        if self.job and self.job.state == "running":
            return {"error": "Wait for the running import to finish or cancel it first."}
        return remove_seed(self.data_dir)
