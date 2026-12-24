"""Voice for the Territory Advisor app (stand-alone plan, Step 5): text to speech and event reactions.

Off until the player turns it on (Voice tab), so nothing talks over COVAS:NEXT unasked.

Engines
  windows  Windows' own voices through SAPI (pywin32). Nothing to download.
  edge     Microsoft Edge's online voices through the edge-tts package, if it is installed. Lines are
           cached as mp3 in voice_cache/ and played through Windows' MCI. Falls back to windows for a
           line when Edge cannot be reached.
  auto     edge when edge-tts is installed, else windows.

Reactions
  Every reaction has a mode: speak (say it), quiet (keep it in the voice log only, for the AI later)
  or off. Sources: new journal lines (Sensor.on_journal), the sensor's alerts (Sensor.on_event), the
  EDDN listener's territory alerts and finished goals (App calls bgs() and goal()).

One line at a time on a worker thread; at most QUEUE_MAX lines wait (the oldest goes); the same
reaction is not repeated within its cooldown; stop() cuts the current line and clears the queue.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import importlib.util
import json
import os
import queue
import subprocess
import threading
import time
from typing import Any, Callable

SETTINGS = "voice.json"
CACHE_DIR = "voice_cache"
CACHE_CAP = 50_000_000          # bytes of cached Edge lines kept
QUEUE_MAX = 4
LOG_LEN = 200
EDGE_VOICES = ["en-GB-RyanNeural", "en-GB-SoniaNeural", "en-US-GuyNeural", "en-US-JennyNeural",
               "en-AU-WilliamNeural", "ja-JP-NanamiNeural", "ja-JP-KeitaNeural"]

DEFAULTS: dict[str, Any] = {"enabled": False, "engine": "auto", "voice": "", "rate": 0, "volume": 100,
                            "events": {}}


def _say_system(e: dict) -> str:
    return f"Arrived in {e.get('StarSystem')}." if e.get("StarSystem") else ""


def _first(*names: str) -> Callable[[dict], str]:
    return lambda e: next((str(e[n]) for n in names if e.get(n)), "")


# key, label for the Voice tab, default mode, cooldown s, text (journal: from the event; others: given text)
REACTIONS: list[tuple[str, str, str, float, Callable[[dict], str] | None]] = [
    # journal
    ("FSDJump", "Arrival after a jump", "speak", 0, _say_system),
    ("Docked", "Docked", "speak", 0, lambda e: f"Docked at {e.get('StationName')}." if e.get("StationName") else "Docked."),
    ("Undocked", "Undocked", "quiet", 0, lambda e: "Undocked."),
    ("DockingGranted", "Docking granted", "speak", 0,
     lambda e: f"Docking granted, pad {e.get('LandingPad')}." if e.get("LandingPad") else "Docking granted."),
    ("DockingDenied", "Docking denied", "speak", 0,
     lambda e: f"Docking denied: {str(e.get('Reason') or 'no reason given').replace('_', ' ').lower()}."),
    ("SupercruiseEntry", "Supercruise entry", "off", 0, lambda e: "Supercruise."),
    ("SupercruiseExit", "Supercruise exit", "quiet", 0,
     lambda e: f"Dropped at {e.get('Body')}." if e.get("Body") else "Dropped from supercruise."),
    ("Interdicted", "Interdicted", "speak", 20, lambda e: "Interdicted." + (" Submitted." if e.get("Submitted") else "")),
    ("EscapeInterdiction", "Escaped an interdiction", "speak", 20, lambda e: "Interdiction escaped."),
    ("UnderAttack", "Under attack", "speak", 30, lambda e: "Under attack."),
    ("ShieldState", "Shields up or down", "speak", 10,
     lambda e: "Shields back online." if e.get("ShieldsUp") else "Shields down."),
    ("HullDamage", "Hull damage", "speak", 30,
     lambda e: f"Hull at {round(float(e.get('Health') or 0) * 100)} percent." if e.get("PlayerPilot", True) else ""),
    ("MissionAccepted", "Mission accepted", "quiet", 0, lambda e: "Mission accepted."),
    ("MissionCompleted", "Mission completed", "speak", 0, lambda e: "Mission complete."),
    ("MissionFailed", "Mission failed", "speak", 0, lambda e: "Mission failed."),
    ("FSSAllBodiesFound", "All bodies found", "speak", 0, lambda e: "All bodies found in this system."),
    ("ReservoirReplenished", "Fuel reservoir refilled", "off", 0, lambda e: "Reservoir refilled."),
    ("Died", "Ship destroyed", "speak", 0, lambda e: "Ship destroyed."),
    # sensor alerts (text from the sensor)
    ("alert", "Sensor alerts (fuel, heat, hull, danger)", "speak", 60, None),
    # territory
    ("bgs", "Territory alerts (influence, conflicts, control)", "speak", 0, None),
    ("goal", "Campaign goal finished", "speak", 0, None),
    ("command", "Replies to instant commands (gear, plot to...)", "speak", 0, None),
    ("advisor", "Answers from the advisor AI", "speak", 0, None),
    ("trip", "Trip stops and legs (Spansh and safe routes)", "speak", 0, None),
    ("obscured", "Next jump likely behind the star (on arrival)", "speak", 0, None),
]
BY_KEY = {r[0]: r for r in REACTIONS}


# ------------------------------------------------------------------ engines ---

def edge_available() -> bool:
    return importlib.util.find_spec("edge_tts") is not None


def pywin32_available() -> bool:
    return importlib.util.find_spec("win32com") is not None


def windows_available() -> bool:
    """Windows voices work everywhere on Windows: through pywin32 if present, else through PowerShell."""
    return os.name == "nt"


PS_SPEECH = "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


_WIN_VOICES: list[str] | None = None


def windows_voices() -> list[str]:
    """Names of the installed Windows voices, read once (any thread: COM is set up here for this call)."""
    global _WIN_VOICES
    if _WIN_VOICES is None:
        try:
            if pywin32_available():
                import pythoncom
                import win32com.client
                pythoncom.CoInitialize()
                _WIN_VOICES = [t.GetDescription() for t in win32com.client.Dispatch("SAPI.SpVoice").GetVoices()]
            else:
                out = subprocess.run(["powershell", "-NoProfile", "-Command", PS_SPEECH +
                                      "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"],
                                     capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
                _WIN_VOICES = [x.strip() for x in out.stdout.splitlines() if x.strip()]
        except Exception:  # noqa: BLE001
            return []   # not cached, so the next look tries again
    return list(_WIN_VOICES)


class PowerShellEngine:
    """Windows voices without pywin32: System.Speech in a PowerShell process per line. The text goes in an
    environment variable, never into the command, so nothing in it can run as code. Stop kills the process."""
    name = "windows"

    def voices(self) -> list[str]:
        return windows_voices()

    def speak(self, text: str, voice: str, rate: int, volume: int, stopped: threading.Event) -> None:
        env = dict(os.environ, EDT_SAY=text, EDT_VOICE=voice or "",
                   EDT_RATE=str(max(-10, min(10, int(rate)))), EDT_VOL=str(max(0, min(100, int(volume)))))
        cmd = (PS_SPEECH + "if ($env:EDT_VOICE) { try { $s.SelectVoice($env:EDT_VOICE) } catch {} }; "
               "$s.Rate = [int]$env:EDT_RATE; $s.Volume = [int]$env:EDT_VOL; $s.Speak($env:EDT_SAY)")
        p = subprocess.Popen(["powershell", "-NoProfile", "-Command", cmd], env=env, creationflags=NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while p.poll() is None and time.time() - t0 < 120:
            if stopped.is_set():
                break
            time.sleep(0.05)
        if p.poll() is None:
            p.kill()


def windows_engine():
    return WindowsEngine() if pywin32_available() else PowerShellEngine()


class WindowsEngine:
    """SAPI on the worker thread (COM objects stay on the thread that made them)."""
    name = "windows"

    def __init__(self) -> None:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self.v = win32com.client.Dispatch("SAPI.SpVoice")

    def voices(self) -> list[str]:
        return [t.GetDescription() for t in self.v.GetVoices()]

    def speak(self, text: str, voice: str, rate: int, volume: int, stopped: threading.Event) -> None:
        if voice:
            for t in self.v.GetVoices():
                if t.GetDescription() == voice:
                    self.v.Voice = t
                    break
        self.v.Rate = max(-10, min(10, int(rate)))
        self.v.Volume = max(0, min(100, int(volume)))
        self.v.Speak(text, 1)                    # SVSFlagsAsync
        while not self.v.WaitUntilDone(100):
            if stopped.is_set():
                self.v.Speak("", 2)              # SVSFPurgeBeforeSpeak: cut it off
                return


class EdgeEngine:
    name = "edge"

    def __init__(self, cache: str) -> None:
        import ctypes
        self.cache = cache
        self.mci = ctypes.windll.winmm.mciSendStringW
        self.buf = ctypes.create_unicode_buffer(64)

    def voices(self) -> list[str]:
        return list(EDGE_VOICES)

    def _mci(self, cmd: str) -> str:
        self.mci(cmd, self.buf, 64, None)
        return self.buf.value

    def _file(self, text: str, voice: str, rate: int) -> str:
        key = hashlib.sha1(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()[:20]
        path = os.path.join(self.cache, key + ".mp3")
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
        import edge_tts
        os.makedirs(self.cache, exist_ok=True)
        tmp = path + ".part"
        asyncio.run(edge_tts.Communicate(text, voice or EDGE_VOICES[0], rate=f"{int(rate) * 10:+d}%").save(tmp))
        os.replace(tmp, path)
        _trim_cache(self.cache)
        return path

    def speak(self, text: str, voice: str, rate: int, volume: int, stopped: threading.Event) -> None:
        path = self._file(text, voice if voice in EDGE_VOICES or "Neural" in voice else "", rate)
        self._mci("close edtv")
        self._mci(f'open "{path}" type mpegvideo alias edtv')
        self._mci(f"setaudio edtv volume to {max(0, min(1000, int(volume) * 10))}")
        self._mci("play edtv")
        t0 = time.time()
        while self._mci("status edtv mode") == "playing" and time.time() - t0 < 120:
            if stopped.is_set():
                break
            time.sleep(0.05)
        self._mci("stop edtv")
        self._mci("close edtv")


def _trim_cache(folder: str) -> None:
    try:
        files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp3")]
        files.sort(key=os.path.getmtime)
        total = sum(os.path.getsize(f) for f in files)
        while files and total > CACHE_CAP:
            f = files.pop(0)
            total -= os.path.getsize(f)
            os.remove(f)
    except OSError:
        pass


# -------------------------------------------------------------------- voice ---

class Voice:
    def __init__(self, data: str, engines: dict[str, Callable[[], Any]] | None = None) -> None:
        self.data = data
        self.path = os.path.join(data, SETTINGS)
        self.settings = self._load()
        self.engines = engines or {"windows": windows_engine, "edge": lambda: EdgeEngine(os.path.join(data, CACHE_DIR))}
        self.q: queue.Queue = queue.Queue()
        self.stopped = threading.Event()
        self.quit = threading.Event()
        self.log: collections.deque = collections.deque(maxlen=LOG_LEN)
        self.last: dict[str, float] = {}
        self.lock = threading.Lock()
        self.speaking = ""
        self.error = ""
        self._voices: dict[str, list[str]] = {}   # filled on first status() call
        self.thread: threading.Thread | None = None

    # ---------------------------------------------------------- settings ---
    def _load(self) -> dict:
        s = json.loads(json.dumps(DEFAULTS))
        try:
            with open(self.path, encoding="utf-8") as fh:
                got = json.load(fh)
            if isinstance(got, dict):
                s.update({k: got[k] for k in DEFAULTS if k in got})
        except (OSError, ValueError):
            pass
        return s

    def save(self, changes: dict) -> dict:
        with self.lock:
            s = self.settings
            if "enabled" in changes:
                s["enabled"] = bool(changes["enabled"])
            if changes.get("engine") in ("auto", "windows", "edge"):
                s["engine"] = changes["engine"]
            if isinstance(changes.get("voice"), str):
                s["voice"] = changes["voice"][:120]
            for k, lo, hi in (("rate", -10, 10), ("volume", 0, 100)):
                if k in changes:
                    try:
                        s[k] = max(lo, min(hi, int(changes[k])))
                    except (TypeError, ValueError):
                        pass
            for k, mode in (changes.get("events") or {}).items():
                if k in BY_KEY and mode in ("speak", "quiet", "off"):
                    s["events"][k] = mode
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(s, fh, indent=1)
            os.replace(tmp, self.path)
            if not s["enabled"]:
                self.stop()
            return dict(s)

    def mode(self, key: str) -> str:
        return self.settings["events"].get(key) or BY_KEY[key][2]

    def engine_name(self) -> str:
        e = self.settings["engine"]
        if e == "auto":
            return "edge" if edge_available() else "windows"
        return e

    # ---------------------------------------------------------- reactions ---
    def journal(self, cmdr: str, e: dict) -> None:
        """Sensor.on_journal callback: a new journal line."""
        r = BY_KEY.get(e.get("event"))
        if not r or not r[4]:
            return
        try:
            text = r[4](e)
        except (TypeError, ValueError, KeyError):
            return
        if text:
            self.react(r[0], text, cmdr)

    def sensor_event(self, cmdr: str | None, kind: str, text: str, data: dict) -> None:
        """Sensor.on_event callback: only alerts are spoken from here."""
        if kind == "alert" and text:
            self.react("alert", text[0].upper() + text[1:] + ".", cmdr, sub=str(data.get("alert") or ""))

    def bgs(self, texts: list[str]) -> None:
        for t in texts:
            self.react("bgs", f"Territory alert. {t}")

    def goal(self, text: str) -> None:
        self.react("goal", text)

    def react(self, key: str, text: str, cmdr: str | None = None, sub: str = "") -> str:
        mode = self.mode(key)
        now = time.time()
        cool = BY_KEY[key][3]
        tag = key + ":" + sub
        spoken = mode == "speak" and bool(self.settings["enabled"])
        with self.lock:
            if cool and now - self.last.get(tag, 0) < cool:
                return "cooldown"
            self.last[tag] = now
            self.log.append({"t": now, "key": key, "mode": mode, "cmdr": cmdr, "text": text, "spoken": spoken})
        if spoken:
            self._queue(text)
            return "speak"
        return mode

    # ----------------------------------------------------------- speaking ---
    def say(self, text: str) -> bool:
        """A line from the player (test button) or later the AI; spoken even with reactions quiet."""
        text = " ".join(str(text or "").split())[:400]
        if not text:
            return False
        self._queue(text)
        return True

    def _queue(self, text: str) -> None:
        self.start()
        while self.q.qsize() >= QUEUE_MAX:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put(text)

    def stop(self) -> None:
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.stopped.set()

    def start(self) -> "Voice":
        if not self.thread or not self.thread.is_alive():
            self.quit.clear()
            self.thread = threading.Thread(target=self._worker, daemon=True, name="ed-territory-voice")
            self.thread.start()
        return self

    def close(self) -> None:
        self.quit.set()
        self.stop()
        self.q.put(None)

    def _make(self, name: str, made: dict) -> Any:
        if name not in made:
            made[name] = self.engines[name]()
        return made[name]

    def _worker(self) -> None:
        made: dict[str, Any] = {}
        while not self.quit.is_set():
            text = self.q.get()
            if text is None:
                break
            self.stopped.clear()
            s = dict(self.settings)
            name = self.engine_name()
            self.speaking = text
            try:
                try:
                    self._make(name, made).speak(text, s["voice"], s["rate"], s["volume"], self.stopped)
                except Exception as e:  # noqa: BLE001  Edge offline or not installed: Windows says it
                    if name == "windows":
                        raise
                    self.error = f"{name}: {type(e).__name__}: {e}"[:200]
                    self._make("windows", made).speak(text, "", s["rate"], s["volume"], self.stopped)
                else:
                    self.error = ""
            except Exception as e:  # noqa: BLE001
                self.error = f"{type(e).__name__}: {e}"[:200]
            finally:
                self.speaking = ""

    def voices(self, engine: str) -> list[str]:
        if engine == "edge":
            return list(EDGE_VOICES)
        if engine not in self._voices:
            self._voices[engine] = windows_voices() if windows_available() else []
        return self._voices[engine]

    # ------------------------------------------------------------ status ---
    def status(self) -> dict:
        with self.lock:
            s = json.loads(json.dumps(self.settings))
            log = list(self.log)[-30:]
        return {
            "settings": s,
            "engine": self.engine_name(),
            "engines": {"windows": windows_available(), "edge": edge_available(), "pywin32": pywin32_available()},
            "voices": {"windows": self.voices("windows"), "edge": self.voices("edge")},
            "speaking": self.speaking,
            "error": self.error,
            "reactions": [{"key": k, "label": lab, "mode": self.mode(k), "default": d} for k, lab, d, _, _ in REACTIONS],
            "log": log[::-1],
        }
