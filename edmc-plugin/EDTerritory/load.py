"""ED Territory Advisor for EDMC (Elite Dangerous Market Connector).

Logs your BGS and Powerplay work into the same campaign folder that the
COVAS:NEXT plugin and the command line use, so squadron members who fly with
EDMC instead of COVAS:NEXT still feed the shared campaign and the simulator:
missions with their exact influence, trade, data, bounties, conflict zones,
murders and merits, the stations you dock at (owner and services), and the
Powerplay readings of the systems you jump into.

When COVAS:NEXT is running with the advisor on the same PC, this plugin stands
by so nothing is counted twice. Nothing is sent anywhere except to your
squadron's sync server, and only after you join a shared campaign.
"""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
# The shared modules sit next to this file in a built plugin, or in the
# COVAS:NEXT plugin folder when running from a checkout of the repository.
for _cand in (HERE, os.path.join(HERE, "..", "..", "covas-plugin", "EDTerritory")):
    if os.path.exists(os.path.join(_cand, "ed_territory_core.py")):
        sys.path.insert(0, os.path.abspath(_cand))
        break

try:
    from config import appname, config  # type: ignore  # EDMC
except ImportError:  # running outside EDMC (tests)
    appname, config = "EDMarketConnector", None

import ed_territory_core as core  # noqa: E402
import ed_territory_sim as sim  # noqa: E402

PLUGIN_NAME = "ED Territory"
VERSION = "2.13.0"
COVAS_FRESH_S = 180          # COVAS:NEXT writes a heartbeat every minute while the game runs
CONFIG_KEY = "edterritory_data_dir"
CONTEXT_EVENTS = {"Docked", "Location", "FSDJump", "CarrierJump", "SupercruiseEntry",
                  "SupercruiseDestinationDrop", "ApproachSettlement"}
WANTED = set(core.LOGGED_EVENTS) | CONTEXT_EVENTS

logger = logging.getLogger(f"{appname}.{os.path.basename(HERE)}")

_q: "queue.Queue[tuple | None]" = queue.Queue(maxsize=2000)
_stop = threading.Event()
_worker: threading.Thread | None = None
_dash = None
_state = {"station": None, "faction": None, "carrier": False, "logged": 0, "last": "",
          "standby": False, "error": ""}
_label: tk.Label | None = None
_dir_var: tk.StringVar | None = None


def data_dir() -> str:
    custom = (config.get_str(CONFIG_KEY) if config else "") or ""
    if custom.strip():
        return custom.strip()
    return os.environ.get("ED_TERRITORY_DATA") or sim.data_dir_default()


def covas_running(d: str) -> bool:
    try:
        with open(core._side_file(d, "covas_alive.txt"), encoding="utf-8") as fh:
            t = float(fh.read().strip() or 0)
    except (OSError, ValueError):
        return False
    return time.time() - t < COVAS_FRESH_S


def _handle(entry: dict, system: str | None, station: str | None, faction: str | None, carrier: bool) -> None:
    d = data_dir()
    if covas_running(d) or core.app_running(d):   # COVAS:NEXT or the Territory Advisor app logs this game
        _state["standby"] = True
        return
    _state["standby"] = False
    counts = entry.get("event") in core.LOGGED_EVENTS
    before = len(core.load_campaign(d).get("log") or []) if counts else 0
    core.record_game_event(entry, system, faction, d, at_carrier=carrier, station=station)
    if counts:
        log = core.load_campaign(d).get("log") or []
        if len(log) > before:
            _state["logged"] += len(log) - before
            _state["last"] = str(log[-1].get("activity") or log[-1].get("kind") or "")[:40]


def _work() -> None:
    while not _stop.is_set():
        try:
            item = _q.get(timeout=1.0)
        except queue.Empty:
            continue
        if item is None:
            break
        try:
            _handle(*item)
            _state["error"] = ""
        except Exception as e:  # never let one odd event stop logging
            _state["error"] = type(e).__name__
            logger.exception("ED Territory could not log an event")


# ------------------------------------------------------------ EDMC hooks ---

def plugin_start3(plugin_dir: str) -> str:
    global _worker
    _stop.clear()
    _worker = threading.Thread(target=_work, name="ed-territory", daemon=True)
    _worker.start()
    try:
        # Reviews the campaign plans after each tick when that is switched on
        # (COVAS:NEXT runs the same watcher; a lock file keeps it to one review).
        import ed_territory_plans as tplans
        tplans.start_watcher(data_dir(), stop=_stop)
    except Exception:
        logger.exception("ED Territory plan watcher did not start")
    return PLUGIN_NAME


def plugin_stop() -> None:
    _stop.set()
    try:
        _q.put_nowait(None)
    except queue.Full:
        pass
    if _dash is not None:
        try:
            _dash.stop()
        except Exception:
            pass


def journal_entry(cmdr, is_beta, system, station, entry, state):
    if is_beta or not isinstance(entry, dict):
        return None
    name = entry.get("event")
    if name == "Docked" or (name == "Location" and entry.get("Docked")):
        _state.update(station=entry.get("StationName"),
                      faction=(entry.get("StationFaction") or {}).get("Name"),
                      carrier=entry.get("StationType") == "FleetCarrier")
    elif name == "Undocked":
        _state.update(station=None, faction=None, carrier=False)
        return None
    if name not in WANTED:
        return None
    try:
        _q.put_nowait((dict(entry), system or entry.get("StarSystem"), _state["station"],
                       _state["faction"], _state["carrier"]))
    except queue.Full:
        logger.warning("ED Territory is behind; an event was skipped")
    return None


def _status_text() -> str:
    if _state["standby"]:
        return ("The Territory Advisor app is logging; standing by" if core.app_running(data_dir())
                else "COVAS:NEXT is logging; standing by")
    if _state["error"]:
        return f"Problem logging ({_state['error']}), see EDMC log"
    if _state["logged"]:
        return f"{_state['logged']} logged this session. Last: {_state['last']}"
    return "Watching for campaign work"


def _open_dashboard() -> None:
    """Start the dashboard inside EDMC. Commands typed there run as advisor
    commands, since there is no ship assistant to forward them to."""
    global _dash
    try:
        import ed_territory_dash as dash
        if _dash is None:
            _dash = dash.Dashboard(data_dir())
            _dash.start()
        _dash.open_window()
    except Exception:
        logger.exception("ED Territory dashboard did not start")
        _state["error"] = "dashboard"


def plugin_app(parent: tk.Frame) -> tk.Frame:
    global _label
    frame = tk.Frame(parent)
    tk.Label(frame, text="Territory:").grid(row=0, column=0, sticky=tk.W)
    _label = tk.Label(frame, text=_status_text(), anchor=tk.W)
    _label.grid(row=0, column=1, sticky=tk.EW)
    tk.Button(frame, text="Dashboard", command=_open_dashboard).grid(row=0, column=2, sticky=tk.E, padx=(6, 0))
    frame.columnconfigure(1, weight=1)

    def refresh() -> None:
        if _label is not None:
            _label["text"] = _status_text()
        frame.after(3000, refresh)

    frame.after(1000, refresh)
    return frame


def plugin_prefs(parent, cmdr, is_beta):
    global _dir_var
    import myNotebook as nb  # type: ignore  # EDMC
    frame = nb.Frame(parent)
    frame.columnconfigure(0, weight=1)
    _dir_var = tk.StringVar(value=(config.get_str(CONFIG_KEY) if config else "") or "")
    nb.Label(frame, text=f"ED Territory Advisor {VERSION}").grid(row=0, column=0, sticky=tk.W, padx=10, pady=(10, 4))
    nb.Label(frame, text="Campaign data folder. Leave blank to share it with COVAS:NEXT and the command line.").grid(
        row=1, column=0, sticky=tk.W, padx=10)
    nb.Entry(frame, textvariable=_dir_var, width=70).grid(row=2, column=0, sticky=tk.EW, padx=10, pady=4)
    nb.Label(frame, text=f"In use now: {data_dir()}").grid(row=3, column=0, sticky=tk.W, padx=10)
    nb.Label(frame, text="Join or create a squadron campaign from the dashboard (Squadron section).").grid(
        row=4, column=0, sticky=tk.W, padx=10, pady=(8, 0))
    return frame


def prefs_changed(cmdr, is_beta) -> None:
    if config is not None and _dir_var is not None:
        config.set(CONFIG_KEY, _dir_var.get().strip())
