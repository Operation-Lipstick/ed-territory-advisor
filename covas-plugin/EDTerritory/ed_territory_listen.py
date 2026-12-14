"""Listening (stand-alone plan, Step 5): the microphone, push-to-talk and speech to text, all on this PC.

Off until the player turns it on in the Voice tab. Two ways to talk:
- push-to-talk (the default): hold a key, mouse side button or joystick button while speaking;
- always listening: a simple loudness detector starts and ends each line (headphones advised, and it does not
  listen while our own voice is speaking).

Speech becomes text with faster-whisper (a local model, nothing leaves the PC; audio is never saved). The text
goes to on_text, which the app sends to the instant commands and then the advisor. Pressing push-to-talk, or
starting to speak, cuts our own voice off (on_talk).

Needs the optional packages sounddevice and faster-whisper; without them the tab says what is missing.
"""
from __future__ import annotations

import collections
import ctypes
import json
import os
import queue
import threading
import time
from ctypes import wintypes
from typing import Any, Callable

SETTINGS = "listen.json"
RATE = 16000
BLOCK = 512                      # 32 ms
MIN_S, MAX_S = 0.35, 15.0        # shorter lines are ignored, longer ones cut
PREROLL_S = 0.3
SILENCE_END_S = 0.8
MODELS = {"tiny.en": "fastest, about 75 MB", "base.en": "good, about 145 MB", "small.en": "best, about 480 MB, slower"}
PROMPT = ("Elite Dangerous ship commands. Landing gear down. Deploy hardpoints. Cargo scoop. Supercruise. "
          "Frame shift drive. Boost. Heat sink. Plot a route to Sol. Status. Stop talking.")
# Whisper sometimes invents these from noise
JUNK = {"", "you", "thank you", "thank you.", "thanks for watching", "thanks for watching!", ".", "bye", "bye."}

DEFAULTS: dict[str, Any] = {"enabled": False, "mode": "ptt", "ptt": None, "device": None, "model": "base.en",
                            "sensitivity": 50}
SAFE_VK_SKIP = {0x01, 0x02}      # never left or right mouse button as push-to-talk
VK_NAMES = {0x04: "Middle mouse button", 0x05: "Mouse button 4", 0x06: "Mouse button 5", 0x08: "Backspace",
            0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl", 0x12: "Alt", 0x14: "Caps Lock", 0x1B: "Esc",
            0x20: "Space", 0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home", 0x25: "Left arrow",
            0x26: "Up arrow", 0x27: "Right arrow", 0x28: "Down arrow", 0x2D: "Insert", 0x2E: "Delete",
            0xA0: "Left Shift", 0xA1: "Right Shift", 0xA2: "Left Ctrl", 0xA3: "Right Ctrl", 0xA4: "Left Alt",
            0xA5: "Right Alt", 0xC0: "`", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
            0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'"}
# The modifier keys both report as the generic code too; learning keeps the side-specific one.
GENERIC_MODS = {0x10, 0x11, 0x12}


def vk_name(vk: int) -> str:
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x60 <= vk <= 0x69:
        return f"Numpad {vk - 0x60}"
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    return VK_NAMES.get(vk, f"Key {vk}")


def sounddevice_available() -> bool:
    try:
        import sounddevice  # noqa: F401
        return True
    except Exception:  # noqa: BLE001  (missing PortAudio raises OSError)
        return False


def whisper_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ buttons ---
class JOYINFOEX(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("dwXpos", wintypes.DWORD),
                ("dwYpos", wintypes.DWORD), ("dwZpos", wintypes.DWORD), ("dwRpos", wintypes.DWORD),
                ("dwUpos", wintypes.DWORD), ("dwVpos", wintypes.DWORD), ("dwButtons", wintypes.DWORD),
                ("dwButtonNumber", wintypes.DWORD), ("dwPOV", wintypes.DWORD), ("dwReserved1", wintypes.DWORD),
                ("dwReserved2", wintypes.DWORD)]


class Buttons:
    """Reads keys, mouse buttons and joystick buttons whichever window is in front (Elite, usually)."""

    def __init__(self):
        self.ok = os.name == "nt"
        if self.ok:
            self.user32 = ctypes.WinDLL("user32")
            self.user32.GetAsyncKeyState.restype = ctypes.c_short
            try:
                self.winmm = ctypes.WinDLL("winmm")
                self.winmm.joyGetPosEx.argtypes = [ctypes.c_uint, ctypes.POINTER(JOYINFOEX)]
            except OSError:
                self.winmm = None

    def key(self, vk: int) -> bool:
        return self.ok and bool(self.user32.GetAsyncKeyState(int(vk)) & 0x8000)

    def joy(self, joy: int) -> int:
        """Button bits of joystick `joy` (0-15), 0 when it is not there."""
        if not self.ok or not self.winmm:
            return 0
        info = JOYINFOEX()
        info.dwSize = ctypes.sizeof(JOYINFOEX)
        info.dwFlags = 0x80  # JOY_RETURNBUTTONS
        if self.winmm.joyGetPosEx(int(joy), ctypes.byref(info)) != 0:
            return 0
        return int(info.dwButtons)

    def held(self, spec: dict | None) -> bool:
        if not spec:
            return False
        if spec.get("kind") == "key":
            return self.key(spec.get("code", 0))
        if spec.get("kind") == "joy":
            return bool(self.joy(spec.get("joy", 0)) & (1 << int(spec.get("button", 0))))
        return False

    def snapshot(self) -> tuple[set[int], dict[int, int]]:
        keys = {vk for vk in range(1, 255) if vk not in SAFE_VK_SKIP and self.key(vk)}
        joys = {j: b for j in range(16) if (b := self.joy(j))}
        return keys, joys


# ------------------------------------------------------------- transcriber ---
class Transcriber:
    """faster-whisper, loaded on first use in its own thread."""

    def __init__(self, model: str = "base.en"):
        self.name = model if model in MODELS else "base.en"
        self.model = None
        self.state = "not loaded"
        self.error = ""
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self.model is not None:
                return self.model
            self.state = "loading"
            try:
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from faster_whisper import WhisperModel
                self.model = WhisperModel(self.name, device="cpu", compute_type="int8")
                self.state, self.error = "ready", ""
            except Exception as e:  # noqa: BLE001
                self.state, self.error = "failed", f"{type(e).__name__}: {e}"
                raise
            return self.model

    def text(self, audio, names: list[str] | None = None) -> str:
        """names: system and station names likely to be said; Whisper spells them right more often."""
        m = self.load()
        prompt = PROMPT
        if names:
            prompt += " Places: " + ", ".join(dict.fromkeys(n for n in names if n))[:600] + "."
        segs, _info = m.transcribe(audio, language="en", beam_size=1, vad_filter=False, without_timestamps=True,
                                   initial_prompt=prompt, condition_on_previous_text=False)
        out = [s.text.strip() for s in segs if getattr(s, "no_speech_prob", 0) < 0.6]
        t = " ".join(x for x in out if x).strip()
        return "" if t.lower() in JUNK else t


# ---------------------------------------------------------------- listener ---
class Listener:
    def __init__(self, data_dir: str, on_text: Callable[[str], Any] | None = None,
                 on_talk: Callable[[], Any] | None = None, speaking_fn: Callable[[], bool] | None = None,
                 names_fn: Callable[[], list[str]] | None = None):
        self.data_dir = data_dir
        self.on_text = on_text or (lambda t: None)
        self.on_talk = on_talk or (lambda: None)
        self.speaking_fn = speaking_fn or (lambda: False)
        self.names_fn = names_fn or (lambda: [])
        self.lock = threading.RLock()
        self.settings = self._load()
        self.buttons = Buttons()
        self.transcriber = Transcriber(self.settings["model"])
        self.state = "off"
        self.level_db = -90.0
        self.error = ""
        self.heard: collections.deque = collections.deque(maxlen=30)
        self.learning_until = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._work: queue.Queue = queue.Queue(maxsize=3)
        self._worker: threading.Thread | None = None
        self._frames: queue.Queue = queue.Queue(maxsize=400)

    # ---- settings
    def _path(self) -> str:
        return os.path.join(self.data_dir, SETTINGS)

    def _load(self) -> dict:
        s = dict(DEFAULTS)
        try:
            with open(self._path(), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                s.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        return self._clean(s)

    @staticmethod
    def _clean(s: dict) -> dict:
        s["enabled"] = s.get("enabled") is True
        s["mode"] = s.get("mode") if s.get("mode") in ("ptt", "auto") else "ptt"
        s["model"] = s.get("model") if s.get("model") in MODELS else "base.en"
        try:
            s["sensitivity"] = max(0, min(100, int(s.get("sensitivity", 50))))
        except (TypeError, ValueError):
            s["sensitivity"] = 50
        p = s.get("ptt")
        if isinstance(p, dict) and p.get("kind") == "key" and isinstance(p.get("code"), int) \
                and 0 < p["code"] < 255 and p["code"] not in SAFE_VK_SKIP:
            s["ptt"] = {"kind": "key", "code": p["code"], "name": vk_name(p["code"])}
        elif isinstance(p, dict) and p.get("kind") == "joy" and isinstance(p.get("joy"), int) \
                and isinstance(p.get("button"), int) and 0 <= p["joy"] < 16 and 0 <= p["button"] < 32:
            s["ptt"] = {"kind": "joy", "joy": p["joy"], "button": p["button"],
                        "name": f"Joystick {p['joy'] + 1} button {p['button'] + 1}"}
        else:
            s["ptt"] = None
        d = s.get("device")
        s["device"] = d if isinstance(d, int) and d >= 0 else None
        return s

    def save(self, changes: dict) -> dict:
        with self.lock:
            s = dict(self.settings)
            for k in DEFAULTS:
                if k in (changes or {}):
                    s[k] = changes[k]
            s = self._clean(s)
            old = self.settings
            self.settings = s
            tmp = self._path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f, indent=1)
            os.replace(tmp, self._path())
            if s["model"] != old["model"]:
                self.transcriber = Transcriber(s["model"])
        restart = (s["enabled"] != old["enabled"]) or s["device"] != old["device"]
        if restart:
            self.stop()
            if s["enabled"]:
                self.start()
        return self.status()

    # ---- run
    def start(self) -> "Listener":
        with self.lock:
            if not self.settings["enabled"] or (self._thread and self._thread.is_alive()):
                return self
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="edt-listen", daemon=True)
            self._thread.start()
            if not (self._worker and self._worker.is_alive()):
                self._worker = threading.Thread(target=self._transcribe_loop, name="edt-stt", daemon=True)
                self._worker.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=3)
        self._thread = None
        self.state = "off"
        self.level_db = -90.0

    def close(self) -> None:
        self.stop()
        try:
            self._work.put_nowait(None)
        except queue.Full:
            pass

    def _run(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as e:  # noqa: BLE001
            self.error = f"Listening needs the sounddevice package ({type(e).__name__})."
            self.state = "off"
            return

        def cb(indata, frames, t, status):  # PortAudio thread: only queue
            try:
                self._frames.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        try:
            stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                    device=self.settings["device"], callback=cb)
            stream.start()
        except Exception as e:  # noqa: BLE001
            self.error = f"Could not open the microphone: {e}"
            self.state = "off"
            return
        self.error = ""
        if self.transcriber.model is None and whisper_available():
            threading.Thread(target=self._preload, daemon=True).start()
        pre = collections.deque(maxlen=int(PREROLL_S * RATE / BLOCK))
        buf: list = []
        talking = False
        quiet_for = 0.0
        loud_run = 0
        floor = 0.003
        was_held = False
        held_since = 0.0
        try:
            while not self._stop.is_set():
                try:
                    f = self._frames.get(timeout=0.2)
                except queue.Empty:
                    continue
                rms = float(np.sqrt(np.mean(f * f))) + 1e-9
                self.level_db = round(20 * float(np.log10(rms)), 1)
                if self.learning_until:
                    self._learn_step()
                s = self.settings
                if s["mode"] == "ptt":
                    held = self.buttons.held(s["ptt"])
                    if held and not was_held:
                        self.on_talk()
                        buf = list(pre)
                        held_since = time.time()
                    if held:
                        buf.append(f)
                        self.state = "hearing you"
                        if len(buf) * BLOCK / RATE > MAX_S:
                            self._finish(buf)
                            buf = []
                    elif was_held:
                        if time.time() - held_since >= MIN_S:
                            self._finish(buf)
                        buf = []
                    if not held:
                        self.state = "waiting for push-to-talk" if s["ptt"] else "no push-to-talk button set"
                    was_held = held
                else:
                    if self.speaking_fn():          # never hear our own voice
                        talking, buf, loud_run = False, [], 0
                        self.state = "paused while the voice speaks"
                        pre.append(f)
                        continue
                    k = 4.0 - 2.5 * s["sensitivity"] / 100     # 4x the noise at 0, 1.5x at 100
                    start_at = max(floor * k, 0.006)
                    if not talking:
                        floor = 0.98 * floor + 0.02 * min(rms, 0.05)
                        loud_run = loud_run + 1 if rms > start_at else 0
                        if loud_run >= 3:
                            talking, quiet_for = True, 0.0
                            buf = list(pre)
                            self.on_talk()
                        self.state = "listening"
                    if talking:
                        buf.append(f)
                        self.state = "hearing you"
                        quiet_for = quiet_for + BLOCK / RATE if rms < start_at * 0.7 else 0.0
                        if quiet_for >= SILENCE_END_S or len(buf) * BLOCK / RATE > MAX_S:
                            self._finish(buf)
                            buf, talking, loud_run = [], False, 0
                pre.append(f)
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                pass
            self.state = "off"

    def _preload(self) -> None:
        try:
            self.transcriber.load()
        except Exception:  # noqa: BLE001  (state and error are kept on the transcriber)
            pass

    def _finish(self, buf: list) -> None:
        import numpy as np
        if not buf:
            return
        audio = np.concatenate(buf)
        secs = len(audio) / RATE
        if secs < MIN_S:
            return
        try:
            self._work.put_nowait(audio)
        except queue.Full:
            self._note("", "dropped: still working on the lines before")

    def feed(self, audio) -> None:
        """A whole line of 16 kHz mono float audio, as if heard (tests, and a future 'say it' upload)."""
        try:
            self._work.put_nowait(audio)
        except queue.Full:
            self._note("", "dropped: still working on the lines before")
        if not (self._worker and self._worker.is_alive()):
            self._worker = threading.Thread(target=self._transcribe_loop, name="edt-stt", daemon=True)
            self._worker.start()

    def _transcribe_loop(self) -> None:
        while True:
            audio = self._work.get()
            if audio is None:
                return
            if not whisper_available():
                self._note("", "speech to text needs the faster-whisper package")
                continue
            prev = self.state
            self.state = "working out what you said"
            t0 = time.time()
            try:
                try:
                    names = list(self.names_fn() or [])[:40]
                except Exception:  # noqa: BLE001
                    names = []
                text = self.transcriber.text(audio, names)
            except Exception as e:  # noqa: BLE001
                self._note("", f"speech to text failed: {type(e).__name__}: {e}")
                self.state = prev
                continue
            took = round(time.time() - t0, 2)
            if self.state == "working out what you said":
                self.state = prev
            if not text:
                self._note("", f"nothing clear heard ({took} s)")
                continue
            self._note(text, f"heard in {took} s")
            try:
                self.on_text(text)
            except Exception as e:  # noqa: BLE001
                self._note(text, f"could not act on it: {e}")

    def _note(self, text: str, what: str) -> None:
        self.heard.appendleft({"t": time.time(), "text": text, "note": what})

    # ---- learning a push-to-talk button
    def learn(self, seconds: float = 10.0) -> dict:
        """Watch for the next key or button the player presses and keep it as push-to-talk."""
        with self.lock:
            self._learn_base = self.buttons.snapshot()
            self.learning_until = time.time() + seconds
        if not (self._thread and self._thread.is_alive()):
            threading.Thread(target=self._learn_loop, daemon=True).start()
        return self.status()

    def _learn_loop(self) -> None:
        while self.learning_until:
            self._learn_step()
            time.sleep(0.03)

    def _learn_step(self) -> None:
        if time.time() > self.learning_until:
            self.learning_until = 0.0
            return
        keys, joys = self.buttons.snapshot()
        base_keys, base_joys = self._learn_base
        new_keys = keys - base_keys
        side = new_keys - GENERIC_MODS
        pick = None
        if side or new_keys:
            pick = {"kind": "key", "code": min(side or new_keys)}
        else:
            for j, b in joys.items():
                new = b & ~base_joys.get(j, 0)
                if new:
                    pick = {"kind": "joy", "joy": j, "button": (new & -new).bit_length() - 1}
                    break
        if not pick:
            self._learn_base = (keys & base_keys, {j: b & base_joys.get(j, 0) for j, b in joys.items()})
            return
        self.learning_until = 0.0
        self.save({"ptt": pick})

    # ---- status
    def devices(self) -> list[dict]:
        try:
            import sounddevice as sd
            out, seen = [], set()
            default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else None
            apis = sd.query_hostapis()
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] < 1:
                    continue
                api = apis[d["hostapi"]]["name"]
                if api not in ("MME", "Windows WASAPI") and os.name == "nt":
                    continue
                if (d["name"], api) in seen or api != "MME" or "Sound Mapper" in d["name"]:
                    continue   # MME lists every input once, with names Windows shows (cut at 31 characters);
                    #            the Sound Mapper is just "Windows default" again
                seen.add((d["name"], api))
                out.append({"id": i, "name": d["name"], "default": i == default_in})
            return out
        except Exception:  # noqa: BLE001
            return []

    def status(self) -> dict:
        s = self.settings
        return {"settings": s, "state": self.state if s["enabled"] else "off", "level_db": self.level_db,
                "error": self.error, "learning": bool(self.learning_until),
                "packages": {"sounddevice": sounddevice_available(), "faster_whisper": whisper_available()},
                "model": {"name": self.transcriber.name, "state": self.transcriber.state,
                          "error": self.transcriber.error},
                "models": [{"id": k, "label": f"{k} ({v})"} for k, v in MODELS.items()],
                "devices": self.devices(),
                "heard": list(self.heard)[:15]}
