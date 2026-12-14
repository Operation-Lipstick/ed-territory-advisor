"""Virtual Xbox pad for Elite Dangerous turning (ViGEmBus + vgamepad).

Keeps one virtual pad plugged in and listens on 127.0.0.1:47799 for one-line commands:
  ping                       -> pong
  move YAW PITCH ROLL MS     -> sticks to those values (-1..1; pitch + is nose up), held MS, then centred
  center                     -> sticks centred
Replies "ok" when a move is done. Elite needs the pad plugged in BEFORE it starts, or it ignores the
whole custom binds file ("Missing devices: GamePad"), so start this before pressing Play.

Stick layout matches the binds the pilot adds: yaw = right stick X, pitch = left stick Y, roll = left stick X.
Run: py -3.14 edpad_server.py   (one copy only; a second exits because the port is taken)
"""
import socket
import sys
import threading
import time

PORT = 47799
# Elite's pad pitch with Inverted 0: stick up is nose down, like a plane. Flip here if a test shows otherwise.
PITCH_SIGN = -1.0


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
            f = conn.makefile("rw", encoding="ascii", newline="\n")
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
