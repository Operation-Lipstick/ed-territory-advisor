"""Bring Elite Dangerous to the front before COVAS:NEXT plots a route.

COVAS:NEXT plots by pressing keys and typing the system name into the
galaxy map, so Elite has to be the foreground window. It asks Windows for
that itself, but Windows refuses a background program while you are using
another window (the foreground lock). When you click Plot in the dashboard,
the dashboard's window is in front, the request is refused, and the typed
name goes to the dashboard instead of the game: the route never appears.

So the dashboard brings Elite forward first, the way Windows allows: attach
to the input thread of the window in front, then switch. If that is still
refused, a single Alt tap (which counts as input for this process) unlocks
it. Nothing is done when Elite is already in front or not running.
"""
from __future__ import annotations

import sys
import time

GAME_TITLE = "Elite - Dangerous (CLIENT)"
GAME_CLASS = "FrontierDevelopmentsAppWinClass"


def _api():
    import ctypes
    import ctypes.wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.FindWindowW.restype = wt.HWND
    u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u.GetForegroundWindow.restype = wt.HWND
    u.SetForegroundWindow.argtypes = [wt.HWND]
    u.BringWindowToTop.argtypes = [wt.HWND]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u.IsIconic.argtypes = [wt.HWND]
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.c_void_p]
    u.GetWindowThreadProcessId.restype = wt.DWORD
    u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    u.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_void_p]
    k.GetCurrentThreadId.restype = wt.DWORD
    return u, k


def game_window() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        u, _ = _api()
    except Exception:
        return None
    return u.FindWindowW(GAME_CLASS, None) or u.FindWindowW(None, GAME_TITLE) or None


def focus_game(wait: float = 0.15) -> str:
    """'front' (it already was), 'focused', 'refused', 'not running' or
    'unsupported'."""
    if sys.platform != "win32":
        return "unsupported"
    try:
        u, k = _api()
    except Exception:
        return "unsupported"
    hwnd = u.FindWindowW(GAME_CLASS, None) or u.FindWindowW(None, GAME_TITLE)
    if not hwnd:
        return "not running"
    if u.GetForegroundWindow() == hwnd:
        return "front"
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)          # SW_RESTORE

    def attempt() -> bool:
        fg = u.GetForegroundWindow()
        me = k.GetCurrentThreadId()
        other = u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(other and other != me and u.AttachThreadInput(me, other, True))
        try:
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
        finally:
            if attached:
                u.AttachThreadInput(me, other, False)
        time.sleep(wait)
        return u.GetForegroundWindow() == hwnd

    if attempt():
        return "focused"
    # Alt down and up: Windows then treats this process as having had the
    # last input, which lifts the lock for the next switch.
    u.keybd_event(0x12, 0, 0, None)
    u.keybd_event(0x12, 0, 2, None)
    return "focused" if attempt() else "refused"
