"""Phone access: the dashboard on the player's own phone, through their own Tailscale network.

Off until the player turns it on in the Setup tab. On:
- `tailscale serve` publishes the dashboard at https://<this PC's tailnet name>:47443, reachable only from
  devices signed in to the same tailnet (serve, never funnel: if funnel is on for that port we refuse to run);
- the dashboard then also accepts that host name and its https origin (it still listens on 127.0.0.1 only);
- a phone pairs with a 6-digit code shown on the PC for 5 minutes and gets the dashboard key; five wrong tries
  end the code, and claims are rate limited.

What the phone adds on top of the normal page: hold-to-talk (the phone records, this PC turns the words into text
with the same local speech model as the microphone) and reading replies aloud on the phone.

Standard library only.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import threading
import time

SETTINGS = "phone.json"
PORT = 47443
CODE_S = 300
CODE_TRIES = 5
CLAIMS_PER_MIN = 10
MAX_AUDIO = 4_000_000            # about 4 minutes of phone AAC; lines are cut at 15 s anyway
NO_WINDOW = 0x08000000


def tailscale_exe() -> str | None:
    p = shutil.which("tailscale")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        q = os.path.join(base, "Tailscale", "tailscale.exe") if base else ""
        if q and os.path.isfile(q):
            return q
    return None


def _run(args: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 1, f"{type(e).__name__}: {e}"


class Phone:
    def __init__(self, data_dir: str, runner=_run, exe_fn=tailscale_exe):
        self.data_dir = data_dir
        self._runner = runner
        self._exe_fn = exe_fn
        self._lock = threading.Lock()
        self._code: dict | None = None          # {code, until, tries}
        self._claims: list[float] = []
        self.settings = self._load()
        self.host = self.settings.get("host") or ""
        self.note = ""

    # -------------------------------------------------------- settings ---
    def _path(self) -> str:
        return os.path.join(self.data_dir, SETTINGS)

    def _load(self) -> dict:
        try:
            with open(self._path(), encoding="utf-8") as fh:
                v = json.load(fh)
            if isinstance(v, dict):
                return {"enabled": v.get("enabled") is True, "host": str(v.get("host") or "")[:200]}
        except (OSError, ValueError):
            pass
        return {"enabled": False, "host": ""}

    def _save(self) -> None:
        tmp = self._path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.settings, fh)
        os.replace(tmp, self._path())

    # ------------------------------------------------------- tailscale ---
    def _ts(self, *args: str, timeout: float = 15) -> tuple[int, str]:
        exe = self._exe_fn()
        if not exe:
            return 127, "Tailscale is not installed on this PC."
        return self._runner([exe, *args], timeout)

    def tailnet_name(self) -> str:
        rc, out = self._ts("status", "--json")
        if rc != 0:
            return ""
        try:
            name = (json.loads(out).get("Self") or {}).get("DNSName") or ""
        except ValueError:
            return ""
        return name.rstrip(".").lower()

    def _serve_config(self) -> dict:
        rc, out = self._ts("serve", "status", "--json")
        if rc != 0:
            return {}
        try:
            v = json.loads(out or "{}")
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}

    def serve_state(self, local_port: int) -> dict:
        """Whether our tailnet-only serve entry exists and points at this dashboard, and whether funnel is on."""
        cfg = self._serve_config()
        host = self.host
        key = f"{host}:{PORT}"
        proxy = (((cfg.get("Web") or {}).get(key) or {}).get("Handlers") or {}).get("/", {}).get("Proxy", "")
        funnel = bool((cfg.get("AllowFunnel") or {}).get(key))
        want = (f"http://127.0.0.1:{local_port}", f"http://localhost:{local_port}")
        return {"serving": proxy in want, "proxy": proxy, "funnel": funnel}

    def turn_on(self, local_port: int) -> dict:
        host = self.tailnet_name()
        if not host:
            return self._fail("Tailscale is not running or not signed in on this PC.")
        self.host = host
        st = self.serve_state(local_port)
        if st["funnel"]:
            return self._fail(f"Funnel is on for port {PORT}, which would put the dashboard on the internet. "
                              f"Turn it off first: tailscale funnel --https={PORT} off")
        if st["proxy"] and not st["serving"]:
            return self._fail(f"Port {PORT} on this PC's tailnet name already serves something else ({st['proxy']}).")
        if not st["serving"]:
            rc, out = self._ts("serve", "--bg", f"--https={PORT}", f"http://127.0.0.1:{local_port}", timeout=30)
            if rc != 0:
                return self._fail("tailscale serve failed: " + out.strip()[:300])
        self.settings = {"enabled": True, "host": host}
        self._save()
        self.note = ""
        return self.status(local_port)

    def turn_off(self, local_port: int) -> dict:
        if self.host:
            st = self.serve_state(local_port)
            if st["serving"]:
                self._ts("serve", f"--https={PORT}", "off", timeout=30)
        self.settings = {"enabled": False, "host": self.host}
        self._save()
        with self._lock:
            self._code = None
        return self.status(local_port)

    def resume(self, local_port: int) -> None:
        """At app start: if phone access was on, make sure the serve entry points at this run's port."""
        if not self.settings.get("enabled"):
            return
        try:
            self.turn_on(local_port)
        except Exception as e:  # noqa: BLE001
            self.note = f"could not turn phone access back on: {e}"

    def _fail(self, text: str) -> dict:
        self.note = text
        return {"error": text}

    # ------------------------------------------------------ the guard ---
    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("enabled") and self.host)

    def host_ok(self, host: str) -> bool:
        return self.enabled and host in (f"{self.host}:{PORT}", self.host)

    def origin_ok(self, origin: str) -> bool:
        return self.enabled and origin in (f"https://{self.host}:{PORT}",)

    @property
    def url(self) -> str:
        return f"https://{self.host}:{PORT}/" if self.host else ""

    # -------------------------------------------------------- pairing ---
    def new_code(self) -> dict:
        if not self.enabled:
            return {"error": "Turn phone access on first."}
        with self._lock:
            code = f"{secrets.randbelow(1_000_000):06d}"
            self._code = {"code": code, "until": time.time() + CODE_S, "tries": 0}
        return {"code": code, "seconds": CODE_S}

    def claim(self, code: str, token: str) -> dict:
        now = time.time()
        with self._lock:
            self._claims = [t for t in self._claims if now - t < 60]
            if len(self._claims) >= CLAIMS_PER_MIN:
                return {"error": "Too many tries. Wait a minute."}
            self._claims.append(now)
            c = self._code
            if not self.enabled or not c or now > c["until"]:
                self._code = None
                return {"error": "No pairing code is waiting. Press Pair a phone on the PC first."}
            if not secrets.compare_digest(str(code or ""), c["code"]):
                c["tries"] += 1
                if c["tries"] >= CODE_TRIES:
                    self._code = None
                    return {"error": "Wrong code too many times. Make a new one on the PC."}
                return {"error": "Wrong code."}
            self._code = None
        return {"key": token}

    # --------------------------------------------------------- status ---
    def status(self, local_port: int, check: bool = True) -> dict:
        exe = self._exe_fn()
        out = {"enabled": self.enabled, "host": self.host, "url": self.url, "port": PORT,
               "tailscale": bool(exe), "note": self.note}
        if check and exe and self.host:
            st = self.serve_state(local_port)
            out.update(serving=st["serving"], funnel=st["funnel"])
        with self._lock:
            c = self._code
            if c and time.time() < c["until"]:
                out["code"] = c["code"]
                out["code_seconds"] = int(c["until"] - time.time())
        return out


def decode_audio(raw: bytes):
    """Phone recording (AAC in MP4 from iPhone Safari, or WebM/Opus, or WAV) to 16 kHz mono float32, through
    PyAV, which faster-whisper already brings. Done here rather than with faster-whisper's own helper, whose
    arguments do not match every PyAV version."""
    import io
    import av
    import numpy as np
    out = []
    with av.open(io.BytesIO(raw), mode="r") as box:
        if not box.streams.audio:
            raise ValueError("no audio in the recording")
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in box.decode(audio=0):
            for f in rs.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in rs.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    if not out:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(out).astype(np.float32) / 32768.0
