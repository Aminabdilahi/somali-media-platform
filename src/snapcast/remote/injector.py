"""Synthesize mouse and keyboard input on this computer, through the OS's supported APIs.

* Windows: ``SendInput`` (user32). Windows itself blocks injected input into
  elevated windows unless SnapCast runs elevated, and never lets any program
  inject into the secure desktop (UAC prompts, Ctrl+Alt+Del, lock screen).
* Linux: the XTest extension (libXtst) on an X11 session. Wayland deliberately
  forbids applications from injecting input, so remote control is reported as
  unavailable there; the person can log in with an "Xorg"/"X11" session instead.

Coordinates arrive normalised (0..1) relative to the shared primary screen.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
import threading

from .keymap import KEYS, WIN_EXTENDED

BUTTONS = ("left", "middle", "right")


class InjectionUnavailable(Exception):
    """Remote control can't work on this computer; the message says why."""


class Injector:
    def move(self, x: float, y: float) -> None: ...
    def button(self, button: str, down: bool) -> None: ...
    def wheel(self, dx: int, dy: int) -> None: ...
    def key(self, code: str, down: bool) -> None: ...
    def text(self, text: str) -> None: ...
    def close(self) -> None: ...


def _clamp01(v: float) -> float:
    return 0.0 if v < 0 else 1.0 if v > 1 else float(v)


# ------------------------------------------------------------------------- Windows
class _WindowsInjector(Injector):
    INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
    MOVE, ABSOLUTE, WHEEL, HWHEEL = 0x0001, 0x8000, 0x0800, 0x01000
    BTN = {("left", True): 0x0002, ("left", False): 0x0004, ("right", True): 0x0008, ("right", False): 0x0010,
           ("middle", True): 0x0020, ("middle", False): 0x0040}
    KEYUP, UNICODE, EXTENDED = 0x0002, 0x0004, 0x0001

    def __init__(self) -> None:
        from ctypes import wintypes

        ulong_ptr = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self._MOUSEINPUT, self._KEYBDINPUT, self._INPUT = MOUSEINPUT, KEYBDINPUT, INPUT
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self._user32.SendInput.argtypes = (wintypes.UINT, ctypes.c_void_p, ctypes.c_int)
        self._user32.SendInput.restype = wintypes.UINT

    def _send(self, *inputs) -> None:
        arr = (self._INPUT * len(inputs))(*inputs)
        sent = self._user32.SendInput(len(inputs), ctypes.byref(arr), ctypes.sizeof(self._INPUT))
        if sent != len(inputs):
            raise OSError(ctypes.get_last_error(), "Windows blocked the input (the active window may be running "  # type: ignore[attr-defined]
                                                   "as administrator, or a UAC prompt is open).")

    def _mouse(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0):
        inp = self._INPUT(type=self.INPUT_MOUSE)
        inp.u.mi = self._MOUSEINPUT(dx, dy, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, 0)
        return inp

    def _kbd(self, vk: int, scan: int, flags: int):
        inp = self._INPUT(type=self.INPUT_KEYBOARD)
        inp.u.ki = self._KEYBDINPUT(vk, scan, flags, 0, 0)
        return inp

    def move(self, x: float, y: float) -> None:
        # Absolute coordinates on the primary monitor are 0..65535 whatever the DPI.
        self._send(self._mouse(self.MOVE | self.ABSOLUTE, round(_clamp01(x) * 65535), round(_clamp01(y) * 65535)))

    def button(self, button: str, down: bool) -> None:
        self._send(self._mouse(self.BTN[(button, down)]))

    def wheel(self, dx: int, dy: int) -> None:
        events = []
        if dy:
            events.append(self._mouse(self.WHEEL, data=-dy * 120))
        if dx:
            events.append(self._mouse(self.HWHEEL, data=dx * 120))
        if events:
            self._send(*events)

    def key(self, code: str, down: bool) -> None:
        vk = KEYS[code][0]
        flags = (0 if down else self.KEYUP) | (self.EXTENDED if vk in WIN_EXTENDED else 0)
        self._send(self._kbd(vk, 0, flags))

    def text(self, text: str) -> None:
        for ch in text:
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                unit = int.from_bytes(units[i:i + 2], "little")
                self._send(self._kbd(0, unit, self.UNICODE), self._kbd(0, unit, self.UNICODE | self.KEYUP))


# --------------------------------------------------------------------------- X11
class _X11Injector(Injector):
    def __init__(self, screen_px: tuple[int, int, int, int]) -> None:
        xlib = ctypes.util.find_library("X11")
        xtst = ctypes.util.find_library("Xtst")
        if not xlib or not xtst:
            raise InjectionUnavailable("Remote control needs the X11 test extension library (libXtst). "
                                       "Install it with: sudo apt install libxtst6   (Fedora: sudo dnf install libXtst)")
        self._x = ctypes.CDLL(xlib)
        self._t = ctypes.CDLL(xtst)
        self._x.XOpenDisplay.restype = ctypes.c_void_p
        self._x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self._x.XStringToKeysym.restype = ctypes.c_ulong
        self._x.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self._x.XKeysymToKeycode.restype = ctypes.c_ubyte
        self._x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._x.XKeycodeToKeysym.restype = ctypes.c_ulong
        self._x.XKeycodeToKeysym.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int]
        self._x.XFlush.argtypes = [ctypes.c_void_p]
        self._x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        for fn in ("XTestFakeMotionEvent", "XTestFakeButtonEvent", "XTestFakeKeyEvent"):
            getattr(self._t, fn).restype = ctypes.c_int
        self._t.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                 ctypes.c_ulong]
        self._t.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self._t.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self._dpy = self._x.XOpenDisplay(None)
        if not self._dpy:
            raise InjectionUnavailable("Could not connect to the X display (DISPLAY is not set or access is denied).")
        self._lock = threading.Lock()
        self._sx, self._sy, self._sw, self._sh = screen_px

    def _flush(self) -> None:
        self._x.XFlush(self._dpy)

    def move(self, x: float, y: float) -> None:
        px = self._sx + round(_clamp01(x) * (self._sw - 1))
        py = self._sy + round(_clamp01(y) * (self._sh - 1))
        with self._lock:
            self._t.XTestFakeMotionEvent(self._dpy, -1, px, py, 0)
            self._flush()

    def button(self, button: str, down: bool) -> None:
        with self._lock:
            self._t.XTestFakeButtonEvent(self._dpy, {"left": 1, "middle": 2, "right": 3}[button], int(down), 0)
            self._flush()

    def wheel(self, dx: int, dy: int) -> None:
        clicks = [(5 if dy > 0 else 4, abs(dy)), (7 if dx > 0 else 6, abs(dx))]
        with self._lock:
            for btn, n in clicks:
                for _ in range(min(n, 20)):
                    self._t.XTestFakeButtonEvent(self._dpy, btn, 1, 0)
                    self._t.XTestFakeButtonEvent(self._dpy, btn, 0, 0)
            self._flush()

    def _keycode(self, keysym: int) -> int:
        return int(self._x.XKeysymToKeycode(self._dpy, keysym))

    def key(self, code: str, down: bool) -> None:
        keysym = self._x.XStringToKeysym(KEYS[code][1].encode())
        kc = self._keycode(keysym) if keysym else 0
        if kc:
            with self._lock:
                self._t.XTestFakeKeyEvent(self._dpy, kc, int(down), 0)
                self._flush()

    def text(self, text: str) -> None:
        shift = self._keycode(self._x.XStringToKeysym(b"Shift_L"))
        with self._lock:
            for ch in text:
                cp = ord(ch)
                keysym = {"\n": 0xFF0D, "\t": 0xFF09}.get(ch, cp if cp < 0x100 else 0x01000000 | cp)
                kc = self._keycode(keysym)
                if not kc:
                    continue        # not on this keyboard layout
                need_shift = (self._x.XKeycodeToKeysym(self._dpy, kc, 0) != keysym
                              and self._x.XKeycodeToKeysym(self._dpy, kc, 1) == keysym)
                if need_shift and shift:
                    self._t.XTestFakeKeyEvent(self._dpy, shift, 1, 0)
                self._t.XTestFakeKeyEvent(self._dpy, kc, 1, 0)
                self._t.XTestFakeKeyEvent(self._dpy, kc, 0, 0)
                if need_shift and shift:
                    self._t.XTestFakeKeyEvent(self._dpy, shift, 0, 0)
            self._flush()

    def close(self) -> None:
        if self._dpy:
            self._x.XCloseDisplay(self._dpy)
            self._dpy = None


def create_injector(primary_screen_px: tuple[int, int, int, int]) -> Injector:
    """Return an injector for this computer or raise InjectionUnavailable with the reason."""
    if sys.platform.startswith("win"):
        return _WindowsInjector()
    if sys.platform.startswith("linux"):
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or (
                os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY")):
            raise InjectionUnavailable(
                "This computer uses a Wayland session, which does not allow any application to control the mouse "
                "and keyboard. Viewing and SnapCast management still work. For full control, log out and choose "
                "an \"Xorg\" / \"X11\" session on the login screen.")
        if not os.environ.get("DISPLAY"):
            raise InjectionUnavailable("No graphical X11 display is available on this computer.")
        return _X11Injector(primary_screen_px)
    raise InjectionUnavailable("Remote control is not supported on this operating system.")
