"""Virtual Xbox pad for Elite Dangerous turning (ViGEmBus + vgamepad).

Keeps one virtual pad plugged in and listens on 127.0.0.1:47799 for one-line commands.
Every connection must start with  auth KEY  where KEY is the random key this server writes at start to
pad_token.txt in the pilot data folder (%LOCALAPPDATA%\\EDPilot, or ED_PILOT_DATA). That stops a web page
from steering the ship by sending a browser request to this port. The connection is closed at the first
line that is not a known command. Then:
  ping                       -> pong
  move YAW PITCH ROLL MS     -> sticks to those values (-1..1; pitch + is nose up), held MS, then centred
  center                     -> sticks centred
Replies "ok" when a move is done. Elite needs the pad plugged in BEFORE it starts, or it ignores the
whole custom binds file ("Missing devices: GamePad"), so start this before pressing Play.

Stick layout matches the binds the pilot adds: yaw = right stick X, pitch = left stick Y, roll = left stick X.
Run: py -3.14 edpad_server.py   (one copy only; a second exits because the port is taken)
"""
import hmac
import os
import secrets
import socket
import sys
import threading
import time

PORT = 47799
# Elite's pad pitch with Inverted 0: stick up is nose down, like a plane. Flip here if a test shows otherwise.
PITCH_SIGN = -1.0


def token_path() -> str:
    d = os.environ.get("ED_PILOT_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "EDPilot")
    return os.path.join(d, "pad_token.txt")


def write_token() -> str:
    """A fresh key for this run, in the user's own data folder (only this Windows account can read it)."""
    tok = secrets.token_hex(24)
    p = token_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="ascii") as fh:
        fh.write(tok)
    os.replace(tmp, p)
    return tok


def main() -> int:
    try:
        import vgamepad as vg
    except Exception as e:  # noqa: BLE001
        print(f"vgamepad is not installed: {e}", file=sys.stderr)
        return 2
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", PORT))
    except OSError:
        print("already running", file=sys.stderr)
        return 0
    srv.listen(4)
    token = write_token()
    pad = vg.VX360Gamepad()
    lock = threading.Lock()

    def clamp(v: float) -> float:
        return max(-1.0, min(1.0, v))

    def sticks(yaw: float, pitch: float, roll: float) -> None:
        pad.left_joystick_float(x_value_float=clamp(roll), y_value_float=clamp(PITCH_SIGN * pitch))
        pad.right_joystick_float(x_value_float=clamp(yaw), y_value_float=0.0)
        pad.update()

    sticks(0, 0, 0)

    def serve(conn: socket.socket) -> None:
        with conn:
            conn.settimeout(30)
            f = conn.makefile("rw", encoding="ascii", errors="replace", newline="\n")
            try:
                first = f.readline(200).split()
            except (OSError, ValueError):
                return
            if len(first) != 2 or first[0] != "auth" or not hmac.compare_digest(first[1], token):
                return   # no key, a wrong key, or a browser request: drop it without a word
            for line in f:
                p = line.split()
                if not p:
                    continue
                cmd = p[0].lower()
                try:
                    if cmd == "ping":
                        f.write("pong\n")
                    elif cmd == "center":
                        with lock:
                            sticks(0, 0, 0)
                        f.write("ok\n")
                    elif cmd == "move" and len(p) == 5:
                        yaw, pitch, roll = float(p[1]), float(p[2]), float(p[3])
                        ms = max(0, min(20000, int(float(p[4]))))
                        with lock:
                            sticks(yaw, pitch, roll)
                            time.sleep(ms / 1000.0)
                            sticks(0, 0, 0)
                        f.write("ok\n")
                    else:
                        f.write("error unknown command\n")
                        f.flush()
                        return
                except Exception as e:  # noqa: BLE001
                    with lock:
                        sticks(0, 0, 0)
                    f.write(f"error {e}\n")
                f.flush()

    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()


if __name__ == "__main__":
    sys.exit(main())
