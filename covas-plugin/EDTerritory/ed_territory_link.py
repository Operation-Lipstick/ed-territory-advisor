"""The advisor on the player's iPhone, with its own pairing: no EDRC, no Tailscale, no open port.

This PC keeps one outgoing connection to the advisor's pairing service (server/link). A phone joins the same room, and
every request it makes is answered from this PC's own dashboard. What protects it:

- Pairing: the QR code works once and for 10 minutes, and the player approves the phone's 4-digit number on this PC.
- This PC keeps its own list of approved phones. A phone only the service calls approved is refused.
- Each phone has a key from its QR code, behind the one-time link, which the service never sees. Phone and PC sign the
  start of every connection with it, so nobody in between can pose as either.
- Everything after that is encrypted from the phone to this PC (a fresh ECDH P-256 exchange mixed with the phone's key,
  then AES-256-GCM with a counter), so the service passes on what it cannot read, change, repeat or reorder.
- The player can remove one phone or all of them. Setup, updates and pairing cannot be changed from a phone.

The room's secret and the phones' keys are kept in link.dat, encrypted by Windows for this Windows user (DPAPI).
Standard library only; the cryptography is Windows' own (bcrypt.dll, crypt32.dll).
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

SERVER = "https://ed-advisor-link.ed-territory-sync.workers.dev"
FILE = "link.dat"
NEW = "new"                        # approved, has to show the key of a QR code on its first connection
KEEP_KEYS = 8                      # keys of the newest QR codes no phone has used yet
CHUNK = 128 * 1024
MAX_BODY = 4_000_000               # a hold-to-talk recording, the dashboard's own limit
MAX_WAITING = 40                   # requests one phone may have open
# What a paired phone may ask, and nothing else: a new route is out until it is added here. Left out on purpose: pairing
# and its codes, updates, changing Setup, key binds and the virtual pad, recording, map downloads, and goals for the pilot,
# which start a Claude session on this PC.
MAY_GET = frozenset("/api/" + x for x in """
    active bodies bodies/goto bodies/tour builds commands comms controls controls/binds find game/danger game/state game/stations game/strip
    learnings listen live/alerts live/faction live/power live/region log map/bookmarks map/colors map/faction map/history map/power
    map/recs map/region map/region/system map/route map/saferoute map/seed map/snapshot map/system map/team market/best
    market/commodities market/commodity market/material market/station market/stations market/system missions overview pilot
    pilot/live pilot/map pilot/settings plans playbook pp_learning report routes setup shop squadron sysinfo system sysview trip uikeys voice
    """.split())
MAY_POST = frozenset("/api/" + x for x in """
    active/plot builds campaign changes command controls/press goal listen log map/ask map/bookmarks map/color map/plot
    map/saferoute market/carriers market/compare market/radius market/sell_at phone/talk pilot/mode pilot/order pilot/rule pilot/vision plans
    plot powerplay pp_learning routes simulate squadron target targets trip voice voice/say voice/stop
    """.split())
PATH = re.compile(r"^/[A-Za-z0-9._~/-]{0,200}$")
QUERY = re.compile(r"^[A-Za-z0-9._~%&=+*,:;'()!-]{0,2000}$")
ID = re.compile(r"^[0-9a-f]{16}$")


class LinkError(ValueError):
    pass


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s: Any) -> bytes:
    s = str(s or "")
    if len(s) > 400 or not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise LinkError("bad text")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ------------------------------------------------------------ Windows' cryptography ---

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi(data: bytes, protect: bool) -> bytes:
    """Encrypt or decrypt for this Windows user."""
    crypt, kernel = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_wchar_p if protect else ctypes.c_void_p, ctypes.POINTER(_Blob),
                   ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    salt = b"ED Territory Advisor link v1"
    buf, ent = ctypes.create_string_buffer(data, len(data)), ctypes.create_string_buffer(salt, len(salt))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    eb = _Blob(len(salt), ctypes.cast(ent, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    if not fn(ctypes.byref(src), None, ctypes.byref(eb), None, None, 1, ctypes.byref(out)):
        raise OSError("Windows could not open the phone link's secrets")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


class _Auth(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("dwInfoVersion", ctypes.c_uint32), ("pbNonce", ctypes.c_char_p),
                ("cbNonce", ctypes.c_uint32), ("pbAuthData", ctypes.c_char_p), ("cbAuthData", ctypes.c_uint32),
                ("pbTag", ctypes.c_void_p), ("cbTag", ctypes.c_uint32), ("pbMacContext", ctypes.c_void_p),
                ("cbMacContext", ctypes.c_uint32), ("cbAAD", ctypes.c_uint32), ("cbData", ctypes.c_uint64),
                ("dwFlags", ctypes.c_uint32)]


_P, _U = ctypes.c_void_p, ctypes.c_uint32
_bc: Any = None


def _bcrypt():
    global _bc
    if _bc is None:
        d = ctypes.WinDLL("bcrypt")
        for name, args in {
            "BCryptOpenAlgorithmProvider": [_P, ctypes.c_wchar_p, ctypes.c_wchar_p, _U],
            "BCryptCloseAlgorithmProvider": [_P, _U],
            "BCryptSetProperty": [_P, ctypes.c_wchar_p, _P, _U, _U],
            "BCryptGenerateSymmetricKey": [_P, _P, _P, _U, ctypes.c_char_p, _U, _U],
            "BCryptEncrypt": [_P, ctypes.c_char_p, _U, _P, _P, _U, _P, _U, _P, _U],
            "BCryptDecrypt": [_P, ctypes.c_char_p, _U, _P, _P, _U, _P, _U, _P, _U],
            "BCryptDestroyKey": [_P],
            "BCryptGenerateKeyPair": [_P, _P, _U, _U],
            "BCryptFinalizeKeyPair": [_P, _U],
            "BCryptExportKey": [_P, _P, ctypes.c_wchar_p, _P, _U, _P, _U],
            "BCryptImportKeyPair": [_P, _P, ctypes.c_wchar_p, _P, ctypes.c_char_p, _U, _U],
            "BCryptSecretAgreement": [_P, _P, _P, _U],
            "BCryptDeriveKey": [_P, ctypes.c_wchar_p, _P, _P, _U, _P, _U],
            "BCryptDestroySecret": [_P],
        }.items():
            f = getattr(d, name)
            f.argtypes, f.restype = args, ctypes.c_uint32
        _bc = d
    return _bc


def _ok(status: int, what: str) -> None:
    if status:
        raise LinkError(f"{what} failed ({status:#010x})")


class Exchange:
    """One side of a fresh ECDH P-256 exchange. `public` is the point as browsers write it: 04, X, Y."""

    def __init__(self) -> None:
        d = _bcrypt()
        self.alg, self.key = _P(), _P()
        _ok(d.BCryptOpenAlgorithmProvider(ctypes.byref(self.alg), "ECDH_P256", None, 0), "key exchange")
        _ok(d.BCryptGenerateKeyPair(self.alg, ctypes.byref(self.key), 256, 0), "key exchange")
        _ok(d.BCryptFinalizeKeyPair(self.key, 0), "key exchange")
        buf, n = ctypes.create_string_buffer(72), _U()
        _ok(d.BCryptExportKey(self.key, None, "ECCPUBLICBLOB", buf, 72, ctypes.byref(n), 0), "key exchange")
        self.public = b"\x04" + buf.raw[8:72]

    def shared(self, other: bytes) -> bytes:
        """The shared X coordinate. Windows refuses a point that is not on the curve."""
        if len(other) != 65 or other[0] != 4:
            raise LinkError("not a public key")
        d, peer, sec, n = _bcrypt(), _P(), _P(), _U()
        blob = struct.pack("<II", 0x314B4345, 32) + other[1:]
        _ok(d.BCryptImportKeyPair(self.alg, None, "ECCPUBLICBLOB", ctypes.byref(peer), blob, len(blob), 0), "the other side's key")
        try:
            _ok(d.BCryptSecretAgreement(self.key, peer, ctypes.byref(sec), 0), "key exchange")
            out = ctypes.create_string_buffer(32)
            _ok(d.BCryptDeriveKey(sec, "TRUNCATE", None, out, 32, ctypes.byref(n), 0), "key exchange")
            return out.raw[:n.value][::-1]          # Windows gives the number lowest byte first
        finally:
            d.BCryptDestroySecret(sec)
            d.BCryptDestroyKey(peer)

    def __del__(self) -> None:
        try:
            _bcrypt().BCryptDestroyKey(self.key)
            _bcrypt().BCryptCloseAlgorithmProvider(self.alg, 0)
        except Exception:  # noqa: BLE001
            pass


class Sealer:
    """AES-256-GCM one way. The nonce is the message's number, so a repeated, missing or reordered message fails."""

    def __init__(self, key: bytes) -> None:
        d = _bcrypt()
        self.alg, self.key, self.n = _P(), _P(), 0
        _ok(d.BCryptOpenAlgorithmProvider(ctypes.byref(self.alg), "AES", None, 0), "encryption")
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        _ok(d.BCryptSetProperty(self.alg, "ChainingMode", mode, ctypes.sizeof(mode), 0), "encryption")
        _ok(d.BCryptGenerateSymmetricKey(self.alg, ctypes.byref(self.key), None, 0, key, len(key), 0), "encryption")

    def _run(self, fn, data: bytes, tag) -> bytes:
        nonce = self.n.to_bytes(12, "big")
        info = _Auth(cbSize=ctypes.sizeof(_Auth), dwInfoVersion=1, pbNonce=nonce, cbNonce=12, pbTag=ctypes.cast(tag, _P), cbTag=16)
        out, n = ctypes.create_string_buffer(max(1, len(data))), _U()
        _ok(fn(self.key, data, len(data), ctypes.byref(info), None, 0, out, len(data), ctypes.byref(n), 0), "decryption")
        self.n += 1
        return out.raw[:n.value]

    def seal(self, data: bytes) -> bytes:
        tag = ctypes.create_string_buffer(16)
        out = self._run(_bcrypt().BCryptEncrypt, data, tag)
        return out + tag.raw

    def open(self, data: bytes) -> bytes:
        if len(data) < 16:
            raise LinkError("too short")
        return self._run(_bcrypt().BCryptDecrypt, data[:-16], ctypes.create_string_buffer(data[-16:], 16))

    def __del__(self) -> None:
        try:
            _bcrypt().BCryptDestroyKey(self.key)
            _bcrypt().BCryptCloseAlgorithmProvider(self.alg, 0)
        except Exception:  # noqa: BLE001
            pass


def sign(key: str, *parts: str) -> str:
    return hmac.new(key.encode(), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


def session_keys(shared: bytes, key: str, phone_pub: str, pc_pub: str) -> tuple[bytes, bytes]:
    """HKDF-SHA256: (phone to PC, PC to phone). The QR code's key is mixed in, so breaking the exchange is not enough."""
    salt = hashlib.sha256(f"{phone_pub}\n{pc_pub}".encode()).digest()
    prk = hmac.new(salt, shared + key.encode(), hashlib.sha256).digest()
    return tuple(hmac.new(prk, info + b"\x01", hashlib.sha256).digest() for info in (b"advisor phone to pc", b"advisor pc to phone"))


# -------------------------------------------------------------------- the list of phones ---

class Book:
    """The phones the player approved at this PC. The service has its own list; only a phone on both may connect."""

    def __init__(self, d: dict | None = None) -> None:
        d = d or {}
        self.phones: dict[str, str] = dict(d.get("phones") or {})      # id -> its key, or NEW
        self.keys: list[str] = list(d.get("keys") or [])

    def data(self) -> dict:
        return {"phones": self.phones, "keys": self.keys}

    def new_key(self) -> str:
        key = b64(secrets.token_bytes(32))
        self.keys = (self.keys + [key])[-KEEP_KEYS:]
        return key

    def approve(self, pid: str) -> None:
        self.phones.setdefault(pid, NEW)

    def settle(self, listed: list[dict]) -> list[dict]:
        """The service's list as this PC sees it; phones that are gone there are forgotten here."""
        ids = {x["id"] for x in listed}
        self.phones = {k: v for k, v in self.phones.items() if k in ids}
        return [dict(x, approved=bool(x["approved"]) and x["id"] in self.phones) for x in listed]

    def check(self, pid: str, public: str, mac: str) -> str:
        """The phone's key when it may connect with this hello."""
        def shows(key: str) -> bool:
            return hmac.compare_digest(sign(key, "advisor hello", pid, public), mac)
        key = self.phones.get(pid)
        if key is None:
            raise LinkError("This phone isn't approved on the PC.")
        if key != NEW:
            if not shows(key):
                raise LinkError("This phone doesn't have the right key. Pair it again.")
            return key
        for k in self.keys:
            if shows(k):
                self.keys.remove(k)          # a QR code's key works for one phone
                self.phones[pid] = k
                return k
        raise LinkError("This phone doesn't have the key from the QR code. Pair it again.")


# --------------------------------------------------------------------- a small WebSocket ---

class Socket:
    """A WebSocket client: text, binary, ping and close, with the certificate checked. Raises OSError when it ends."""

    def __init__(self, url: str, timeout: float = 15) -> None:
        secure, rest = url.startswith("wss://"), url.split("://", 1)[1]
        host, _, path = rest.partition("/")
        name, _, port = host.partition(":")
        if not secure and name not in ("127.0.0.1", "localhost"):
            raise OSError("only encrypted connections")
        raw = socket.create_connection((name, int(port or (443 if secure else 80))), timeout)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=name) if secure else raw
        self.lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: ed-territory-advisor\r\n\r\n").encode())
        self.f = self.s.makefile("rb")
        status = self.f.readline(1000)
        head = {}
        while (ln := self.f.readline(4000)) not in (b"\r\n", b""):
            k, _, v = ln.decode("latin-1").partition(":")
            head[k.strip().lower()] = v.strip()
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        if b" 101 " not in status or head.get("sec-websocket-accept") != want:
            self.close()
            raise OSError(f"the pairing service answered {status[:40]!r}")

    def send(self, data: bytes | str, op: int | None = None) -> None:
        op = op if op is not None else (1 if isinstance(data, str) else 2)
        b = data.encode() if isinstance(data, str) else data
        n = len(b)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else struct.pack(">BH", 0xFE, n) if n < 65536 else struct.pack(">BQ", 0xFF, n))
        mask = os.urandom(4)
        long = (mask * (n // 4 + 1))[:n]
        body = (int.from_bytes(b, "little") ^ int.from_bytes(long, "little")).to_bytes(n, "little")
        with self.lock:
            self.s.sendall(head + mask + body)

    def _exact(self, n: int) -> bytes:
        b = self.f.read(n)
        if b is None or len(b) < n:
            raise OSError("the connection ended")
        return b

    def recv(self) -> tuple[int, bytes]:
        """The next whole message as (1 text, 2 binary, 8 close, 10 pong; its bytes)."""
        kind, parts = 0, []
        while True:
            a, b = self._exact(2)
            n = b & 0x7F
            n = struct.unpack(">H", self._exact(2))[0] if n == 126 else struct.unpack(">Q", self._exact(8))[0] if n == 127 else n
            if n > 8_000_000 or b & 0x80:
                raise OSError("a bad frame")
            data, op = self._exact(n), a & 15
            if op == 9:
                self.send(data, 10)
                continue
            if op in (8, 10):
                return op, data
            kind = op or kind
            parts.append(data)
            if sum(map(len, parts)) > 8_000_000:
                raise OSError("too large")
            if a & 0x80:
                return kind, b"".join(parts)

    def close(self) -> None:
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.s.close()
        except OSError:
            pass


# ---------------------------------------------------------------------- one phone's visit ---

class Visit:
    """An encrypted session with one phone: its requests in, the dashboard's answers out."""

    def __init__(self, link: "Link", ws: Socket, pid: str, up: bytes, down: bytes) -> None:
        self.link, self.ws, self.pid = link, ws, pid
        self.up, self.down = Sealer(up), Sealer(down)
        self.lock = threading.Lock()
        self.open: dict[int, dict] = {}
        self.busy = 0
        self.ended = False

    def take(self, data: bytes) -> None:
        m = self.up.open(data)
        kind, rid = m[0], int.from_bytes(m[1:5], "big")
        if kind == 1:
            head = json.loads(m[5:])
            n = head.get("n") or 0
            if not isinstance(n, int) or not 0 <= n <= MAX_BODY or self.busy + len(self.open) >= MAX_WAITING:
                self.answer(rid, 429, "application/json", b'{"error": "Too many requests at once."}')
                return
            r = {"head": head, "body": bytearray(), "n": n}
            if n:
                self.open[rid] = r
            else:
                self.go(rid, r)
        elif kind == 2 and rid in self.open:
            r = self.open[rid]
            r["body"] += m[5:]
            if len(r["body"]) >= r["n"]:
                del self.open[rid]
                self.go(rid, r)

    def go(self, rid: int, r: dict) -> None:
        with self.lock:
            self.busy += 1
        self.link.pool.submit(self.run, rid, r)

    def run(self, rid: int, r: dict) -> None:
        try:
            with self.lock:                        # it may have waited in line while the player removed this phone
                if self.ended:
                    return
            self.answer(rid, *self.link.ask(r["head"], bytes(r["body"][:r["n"]])))
        except OSError:
            pass                                   # the phone or the service went away
        except Exception as e:  # noqa: BLE001
            try:
                self.answer(rid, 502, "application/json", json.dumps({"error": f"The advisor could not answer ({type(e).__name__})."}).encode())
            except OSError:
                pass
        finally:
            with self.lock:
                self.busy -= 1

    def answer(self, rid: int, status: int, ctype: str, body: bytes) -> None:
        gz = len(body) > 1000 and ctype.split(";")[0].endswith(("json", "javascript", "css", "html", "plain"))
        if gz:
            z = zlib.compressobj(6, zlib.DEFLATED, 31)
            body = z.compress(body) + z.flush()
        i = rid.to_bytes(4, "big")
        self.send(b"\x03" + i + json.dumps({"s": status, "c": ctype, "n": len(body), "z": gz}).encode())
        for k in range(0, len(body), CHUNK):
            self.send(b"\x04" + i + body[k:k + CHUNK])

    def send(self, plain: bytes) -> None:
        with self.lock:                            # numbered and sent in the same order
            if self.ended:
                raise OSError("this visit is over")
            self.ws.send(bytes.fromhex(self.pid) + self.down.seal(plain))


# --------------------------------------------------------------------------- the link ---

class Link:
    def __init__(self, data_dir: str, dash: Callable[[], tuple[int, str]], server: str | None = None,
                 say: Callable[[str], None] | None = None) -> None:
        self.path = os.path.join(data_dir, FILE)
        self.dash = dash                           # () -> (port, key) of this PC's dashboard
        self.server = (server or os.environ.get("ED_TERRITORY_LINK_URL") or SERVER).rstrip("/")
        self.say = say or (lambda text: None)
        self.lock = threading.RLock()
        self.room: dict | None = None              # {server, pair, secret}
        self.book = Book()
        self.listed: list[dict] = []
        self.online = False
        self.note = ""
        self.ws: Socket | None = None
        self.visits: dict[str, Visit] = {}
        self.told: set[str] = set()                # waiting phones already announced
        self.code_until = 0.0
        self.halt: threading.Event | None = None
        self.pool = ThreadPoolExecutor(12, thread_name_prefix="ed-territory-link")
        self._load()

    # ------------------------------------------------------------------ storage ---
    def _load(self) -> None:
        try:
            with open(self.path, "rb") as fh:
                d = json.loads(dpapi(fh.read(), False))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self.note = "The saved phones could not be read, so they have to be paired again."
            return
        if d.get("server") == self.server and re.fullmatch(r"[0-9a-f]{32}", str(d.get("pair"))):
            self.room = {k: d[k] for k in ("server", "pair", "secret")}
            self.book = Book(d.get("book"))

    def _save(self) -> None:
        if not self.room:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(dpapi(json.dumps({**self.room, "book": self.book.data()}).encode(), True))
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ the service ---
    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.server + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "ed-territory-advisor"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read(200_000))
        except urllib.error.HTTPError as e:
            try:
                why = str(json.loads(e.read(4000)).get("error") or "")[:200]
            except (OSError, ValueError, AttributeError):
                why = ""
            raise LinkError("gone" if e.code == 403 else why or f"The pairing service answered {e.code}.") from None
        except (OSError, ValueError):
            raise LinkError("The pairing service can't be reached. Check this PC's internet connection.") from None

    def _room(self, do: str, pid: str = "") -> dict:
        if not self.room:
            raise LinkError("No phone is paired yet.")
        return self._post(f"/api/room/{self.room['pair']}/pc", {"secret": self.room["secret"], "do": do, "id": pid})

    # ------------------------------------------------------------------ the Phone page ---
    def status(self) -> dict:
        with self.lock:
            return {"paired": bool(self.room), "online": self.online, "note": self.note, "code_seconds": max(0, int(self.code_until - time.time())),
                    "phones": [{k: x.get(k) for k in ("id", "code", "approved", "online", "made")} for x in self.listed]}

    def code(self) -> dict:
        """A new QR code: {text, seconds}. Its key stays out of everything sent to the service."""
        got = None
        if self.room:
            try:
                got = self._room("link")
            except LinkError as e:
                if str(e) != "gone":
                    raise
                self._forget()
        if not got:
            r = self._post("/api/pc/new", {})
            if not re.fullmatch(r"[0-9a-f]{32}", str(r.get("pair"))) or not r.get("secret"):
                raise LinkError("The pairing service gave no room.")
            with self.lock:
                self.room, self.book = {"server": self.server, "pair": r["pair"], "secret": str(r["secret"])}, Book()
                self._save()
            got = self._room("link")
        with self.lock:
            key = self.book.new_key()
            self._save()
            self.code_until, self.note = time.time() + int(got["expires_in"]), ""
        self.start()
        return {"text": f"edadvisor://pair?p={self.room['pair']}&l={got['link']}&k={key}", "seconds": int(got["expires_in"])}

    def approve(self, pid: Any) -> dict:
        pid = self._id(pid)
        with self.lock:                            # here first: the phone says hello the moment the service tells it
            self.book.approve(pid)
            self.code_until = 0.0
        self._listed(self._room("approve", pid).get("phones"))
        return {"ok": True}

    def remove(self, pid: Any) -> dict:
        pid = self._id(pid)
        with self.lock:                            # here first: it is out even when the service can't be reached
            self.book.phones.pop(pid, None)
            self._save()
        self._end(pid)
        self._listed(self._room("remove", pid).get("phones"))
        return {"ok": True}

    def remove_all(self) -> dict:
        note = ""
        self.stop()                                # first, so the room's end is not taken for the service's doing
        try:
            if self.room:
                self._room("removeall")
        except LinkError as e:
            note = "" if str(e) == "gone" else "The phones are out, but the pairing service could not be told."
        self._forget()
        self.note = ""
        return {"ok": True, "note": note}

    @staticmethod
    def _id(pid: Any) -> str:
        if not ID.match(str(pid or "")):
            raise LinkError("No such phone.")
        return str(pid)

    def _forget(self) -> None:
        with self.lock:
            self.room, self.book, self.listed, self.online, self.code_until = None, Book(), [], False, 0.0
            try:
                os.remove(self.path)
            except OSError:
                pass

    def _listed(self, phones: Any) -> None:
        rows = [{"id": x["id"], "code": str(x.get("code") or "")[:4], "approved": x.get("approved") is True, "online": x.get("online") is True,
                 "made": x.get("made")} for x in phones or [] if isinstance(x, dict) and ID.match(str(x.get("id") or ""))][:50]
        with self.lock:
            self.listed = self.book.settle(rows)
            self._save()
            ok = {x["id"] for x in self.listed if x["approved"] and x["online"]}
            waiting = [x for x in self.listed if not x["approved"] and x["id"] not in self.told]
            self.told |= {x["id"] for x in waiting}
        for pid in [p for p in self.visits if p not in ok]:
            self._end(pid)
        for x in waiting:
            self.say(f"A phone showing {x['code']} wants to pair with the advisor. If it is yours, approve it under Settings, Phone.")

    def _end(self, pid: str) -> None:
        v = self.visits.pop(pid, None)
        if v:
            with v.lock:                           # an answer on its way out goes first, none after
                v.ended = True
                v.open.clear()

    # ------------------------------------------------------------------ the connection ---
    def start(self) -> None:
        with self.lock:
            if not self.room or (self.halt and not self.halt.is_set()):
                return
            self.halt = threading.Event()
            threading.Thread(target=self._stay, args=(self.halt,), daemon=True, name="ed-territory-link").start()

    def stop(self) -> None:
        with self.lock:
            if self.halt:
                self.halt.set()
            ws, self.ws, self.online = self.ws, None, False
        for pid in list(self.visits):
            self._end(pid)
        if ws:
            ws.close()

    def _stay(self, halt: threading.Event) -> None:
        tries = 0
        while not halt.is_set():
            began, wait = time.time(), 0
            try:
                end = self._session(halt)
                if halt.is_set():                  # stopped here, and maybe already replaced by a new pairing
                    return
                if end == "gone":
                    self._forget()
                    self.note = "The pairing ended. Pair the phone again."
                    halt.set()
                    return
                wait = 60 if end == "replaced" else 0      # another copy on this PC has the room: leave it
            except (OSError, ValueError):
                pass
            except Exception as e:  # noqa: BLE001
                self.note = f"The phone link stumbled ({type(e).__name__}) and starts again."
            finally:
                if not halt.is_set():
                    self.online = False
                    for pid in list(self.visits):
                        self._end(pid)
            tries = 0 if time.time() - began > 60 else tries + 1
            halt.wait(max(wait, min(60, 5 * 2 ** min(tries, 4))))

    def _session(self, halt: threading.Event) -> str:
        ws = Socket(f"{self.server.replace('http', 'ws', 1)}/api/room/{self.room['pair']}")
        with self.lock:
            if halt.is_set():
                ws.close()
                return ""
            self.ws = ws
        done = threading.Event()

        def pings() -> None:
            while not done.wait(30):
                try:
                    ws.send(b"", 9)
                except OSError:
                    return
        try:
            ws.send(json.dumps({"t": "hello", "role": "pc", "secret": self.room["secret"]}))
            ws.s.settimeout(80)                    # a ping goes out every 30 s, so silence means the line is dead
            threading.Thread(target=pings, daemon=True, name="ed-territory-link-ping").start()
            while not halt.is_set():
                op, data = ws.recv()
                if op == 1:
                    self._told(ws, json.loads(data))
                elif op == 2:
                    self._data(data)
                elif op == 8:
                    code = int.from_bytes(data[:2], "big") if len(data) >= 2 else 0
                    return "gone" if code in (4001, 4002) else "replaced" if code == 4000 else ""
            return ""
        finally:
            done.set()
            ws.close()

    def _told(self, ws: Socket, m: Any) -> None:
        if not isinstance(m, dict):
            return
        if m.get("t") == "status" and isinstance(m.get("phones"), list):
            self.online = True
            self._listed(m["phones"])
        elif m.get("t") == "msg" and isinstance(m.get("hello"), dict) and ID.match(str(m.get("from") or "")):
            pid, h = m["from"], m["hello"]
            self._end(pid)
            try:
                public, mac = str(h.get("e") or ""), str(h.get("mac") or "")
                with self.lock:
                    key = self.book.check(pid, public, mac)
                    self._save()
                mine = Exchange()
                pub = b64(mine.public)
                up, down = session_keys(mine.shared(unb64(public)), key, public, pub)
                self.visits[pid] = Visit(self, ws, pid, up, down)
                # signed over both halves, so the phone knows this PC answers this very hello
                ws.send(json.dumps({"t": "msg", "to": pid, "hello": {"e": pub, "mac": sign(key, "advisor answer", pid, public, pub)}}))
            except (LinkError, ValueError) as e:
                self._end(pid)
                ws.send(json.dumps({"t": "msg", "to": pid, "refused": str(e)[:200]}))

    def _data(self, data: bytes) -> None:
        pid = data[:8].hex()
        v = self.visits.get(pid)
        if not v:
            return
        try:
            v.take(data[8:])
        except (LinkError, ValueError, IndexError, KeyError, AttributeError):
            self._end(pid)                         # changed, repeated or made up: this visit is over, the phone starts a new one
            if self.ws:
                self.ws.send(json.dumps({"t": "msg", "to": pid, "again": True}))

    # ------------------------------------------------------------------ the dashboard ---
    def ask(self, head: dict, body: bytes) -> tuple[int, str, bytes]:
        """One request from an approved phone, asked of this PC's own dashboard."""
        method, path, query = head.get("m"), str(head.get("p") or ""), str(head.get("q") or "")
        if method not in ("GET", "POST") or not PATH.match(path) or not QUERY.match(query) or "//" in path \
                or any(x in (".", "..") for x in path.split("/")):
            return 400, "application/json", b'{"error": "bad request"}'
        page = method == "GET" and not path.lower().startswith("/api")      # the dashboard's own files
        if not page and path not in (MAY_GET if method == "GET" else MAY_POST):
            return 403, "application/json", b'{"error": "That setting stays on the PC."}'
        port, key = self.dash()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            ctype = str(head.get("c") or "application/json")
            c.request(method, path + ("?" + query if query else ""), body=body if method == "POST" else None,
                      headers={"X-ED-Key": key, "X-ED-Phone": "1", **({"Content-Type": ctype} if re.fullmatch(r"[\w.+/;= -]{1,80}", ctype) else {})})
            r = c.getresponse()
            return r.status, r.getheader("Content-Type") or "application/octet-stream", r.read()
        except ConnectionError:
            return 502, "application/json", b'{"error": "The advisor on the PC is not answering."}'
        finally:
            c.close()
