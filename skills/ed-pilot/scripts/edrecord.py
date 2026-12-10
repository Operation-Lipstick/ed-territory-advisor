"""
Record the player flying: raw mouse movement and buttons, every key press and release (with the Elite action it is
bound to), and what the ship did (Status.json flags, the compass dot about 10 times a second, new journal events).
Raw input is read with RIDEV_INPUTSINK, so the mouse counts are the same relative counts Elite receives.

  python edrecord.py                 record until the file %LOCALAPPDATA%\\EDPilot\\record\\STOP exists (or Ctrl+C)
  python edrecord.py --minutes 30    stop after 30 minutes at the latest

Writes %LOCALAPPDATA%\\EDPilot\\record\\<time>.jsonl, one JSON object per line:
  {"t":..,"k":"mouse","dx":..,"dy":..,"sx":..,"sy":..}   summed over 50 ms; sx/sy = running total since the start
  {"t":..,"k":"btn","b":"L down"} / {"t":..,"k":"wheel","v":120}
  {"t":..,"k":"key","scan":..,"ext":..,"up":..,"vk":..,"actions":[..]}
  {"t":..,"k":"ship","flags":..,"dot":{..},"glare":..}    every 100 ms
  {"t":..,"k":"journal","e":{..}}
Nothing leaves the PC. Keys are recorded wherever they are typed while it runs.
"""
import argparse, ctypes, ctypes.wintypes as wt, glob, json, os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edlive as E

OUT = os.path.join(os.path.dirname(E.DATA), 'record')
user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32')

class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [('usUsagePage', wt.USHORT), ('usUsage', wt.USHORT), ('dwFlags', wt.DWORD), ('hwndTarget', wt.HWND)]
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]; user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
WM_INPUT, RID_INPUT, RIDEV_INPUTSINK = 0x00FF, 0x10000003, 0x00000100
HDR = struct.calcsize('<IIQQ')                      # RAWINPUTHEADER on 64-bit: 24 bytes
BTN = {0x1: 'L down', 0x2: 'L up', 0x4: 'R down', 0x8: 'R up', 0x10: 'M down', 0x20: 'M up', 0x40: 'X1 down', 0x80: 'X1 up', 0x100: 'X2 down', 0x200: 'X2 up'}

def key_actions():
    """scan code (and extended flag) -> Elite actions bound to it on the keyboard."""
    b = E.Binds(); m = {}
    for node in b.root:
        for slot in ('Primary', 'Secondary'):
            s = node.find(slot)
            if s is None or s.get('Device') != 'Keyboard' or not s.get('Key'): continue
            n = s.get('Key').replace('Key_', '').lower()
            code = (E.EXT[n], True) if n in E.EXT else (E.SCAN[n], False) if n in E.SCAN else None
            if not code: continue
            mods = [x.get('Key').replace('Key_', '') for x in s.findall('Modifier')]
            m.setdefault(code, []).append(node.tag + ('(' + '+'.join(mods) + ')' if mods else ''))
    return m

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--minutes', type=float, default=60); a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    stop = os.path.join(OUT, 'STOP')
    if os.path.exists(stop): os.remove(stop)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    path = os.path.join(OUT, stamp + '.jsonl'); f = open(path, 'w', encoding='utf-8')
    # frames: the whole window at half size (JPEG, 5 a second) and the compass crop at full size (PNG, 10 a second),
    # named by the same t as the log lines
    fdir = os.path.join(OUT, stamp + '-frames'); os.makedirs(fdir, exist_ok=True)
    import mss, cv2, numpy as np
    sct = mss.mss(); last_full = 0.0
    t0 = time.time()
    def log(**kw): kw['t'] = round(time.time() - t0, 3); f.write(json.dumps(kw) + '\n')
    acts = key_actions()
    proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
    hwnd = user32.CreateWindowExW(0, 'STATIC', 'edrecord', 0, 0, 0, 0, 0, wt.HWND(-3), None, None, None)
    devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd), RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd))
    if not user32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)): sys.exit('RegisterRawInputDevices failed')
    win = E.Win(); eye = E.Eye(win)
    jfiles = sorted(glob.glob(os.path.join(E.ED, 'Journal.*.log')), key=os.path.getmtime)
    jf = open(jfiles[-1], encoding='utf-8'); jf.seek(0, 2)
    print('recording to', path, flush=True); print('stop: create', stop, flush=True)
    log(k='start', note='mouse sx/sy start at 0 = the stick where it was when recording began')
    msg = wt.MSG(); buf = ctypes.create_string_buffer(256); size = wt.UINT()
    dx = dy = sx = sy = 0; last_mouse = last_ship = time.time(); n_keys = 0
    end = t0 + a.minutes * 60
    try:
        while time.time() < end and not os.path.exists(stop):
            while user32.PeekMessageW(ctypes.byref(msg), hwnd, 0, 0, 1):
                if msg.message == WM_INPUT:
                    size.value = 256
                    got = user32.GetRawInputData(wt.HANDLE(msg.lParam), RID_INPUT, buf, ctypes.byref(size), HDR)
                    if got and got != 0xFFFFFFFF:
                        typ = struct.unpack_from('<I', buf.raw, 0)[0]
                        if typ == 0:                                         # mouse
                            fl, _, bf, bd, _, lx, ly, _ = struct.unpack_from('<HHHHIiiI', buf.raw, HDR)
                            if not (fl & 1): dx += lx; dy += ly; sx += lx; sy += ly
                            for bit, name in BTN.items():
                                if bf & bit: log(k='btn', b=name)
                            if bf & 0x400: log(k='wheel', v=ctypes.c_short(bd).value)
                        elif typ == 1:                                       # keyboard
                            mc, kf, _, vk, wm, _ = struct.unpack_from('<HHHHII', buf.raw, HDR)
                            ext = bool(kf & 2); up = bool(kf & 1); n_keys += 1
                            log(k='key', scan=mc, ext=ext, up=up, vk=vk, actions=acts.get((mc, ext), []))
                user32.TranslateMessage(ctypes.byref(msg)); user32.DispatchMessageW(ctypes.byref(msg))
            now = time.time()
            if now - last_mouse >= 0.05:
                if dx or dy: log(k='mouse', dx=dx, dy=dy, sx=sx, sy=sy)
                dx = dy = 0; last_mouse = now
            if now - last_ship >= 0.1:
                last_ship = now
                st = E.status()
                tt = round(now - t0, 3)
                try:
                    img, glare = eye.grab(); d, _ = eye.dot(img)
                    cv2.imwrite(os.path.join(fdir, f'{tt:09.3f}-compass.png'), img)
                except Exception: d, glare = None, None
                if now - last_full >= 0.2:
                    last_full = now
                    try:
                        x, y, cw, ch = win.client()
                        full = np.asarray(sct.grab(dict(left=x, top=y, width=cw, height=ch)))[:, :, :3]
                        cv2.imwrite(os.path.join(fdir, f'{tt:09.3f}-full.jpg'), cv2.resize(full, (cw // 2, ch // 2), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 75])
                    except Exception: pass
                log(k='ship', flags=st['Flags'] if st else None, gui=st.get('GuiFocus') if st else None,
                    dot=({kk: (float(v) if not isinstance(v, bool) else v) for kk, v in d.items()} if d else None),
                    glare=None if glare is None else round(glare, 3))
                for line in jf.readlines():
                    try: log(k='journal', e=json.loads(line))
                    except Exception: pass
                f.flush()
            time.sleep(0.004)
    except KeyboardInterrupt:
        pass
    finally:
        log(k='stop', keys=n_keys); f.close()
        if os.path.exists(stop): os.remove(stop)
        print('stopped,', n_keys, 'key events, log', path, flush=True)

if __name__ == '__main__':
    main()
