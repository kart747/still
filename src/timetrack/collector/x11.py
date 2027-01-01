"""Focused window and idle time on X11 (i3, XFCE, Cinnamon, MATE, KDE and GNOME on X11, ...).

Plain libX11 through ctypes, asked once a second: no extra package, and it also catches window
managers that announce focus changes late.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
from collections.abc import AsyncIterator
from ctypes import POINTER, byref, c_char_p, c_int, c_long, c_ubyte, c_ulong, c_void_p
from functools import cache

from .focus import Focus

POLL = 1.0
_ERROR_HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)
# a window can close between asking for it and reading it; Xlib's own handler would exit the process
_ignore_errors = _ERROR_HANDLER(lambda display, event: 0)


class _ScreenSaverInfo(ctypes.Structure):
    _fields_ = [("window", c_ulong), ("state", c_int), ("kind", c_int), ("til_or_since", c_ulong),
                ("idle", c_ulong), ("event_mask", c_ulong)]


def _lib(name: str, fallback: str) -> ctypes.CDLL:
    try:
        return ctypes.CDLL(ctypes.util.find_library(name) or fallback)
    except OSError as e:
        raise ConnectionError(f"{fallback} is not installed") from e


def parse_class(raw: bytes) -> str:
    """WM_CLASS is `instance\\0class\\0`; the class is the app."""
    parts = [p for p in raw.decode(errors="replace").split("\0") if p]
    return parts[-1] if parts else ""


def parse_title(raw: bytes) -> str:
    """Old programs only set WM_NAME, which marks its UTF-8 parts with ESC % G ... ESC % @."""
    return raw.replace(b"\x1b%G", b"").replace(b"\x1b%@", b"").rstrip(b"\0").decode(errors="replace")


class Display:
    def __init__(self, name: str | None = None):
        x = self.x = _lib("X11", "libX11.so.6")
        x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [c_char_p], c_void_p
        x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [c_void_p], c_ulong
        x.XInternAtom.argtypes, x.XInternAtom.restype = [c_void_p, c_char_p, c_int], c_ulong
        x.XFree.argtypes = [c_void_p]
        x.XCloseDisplay.argtypes = [c_void_p]
        x.XGetWindowProperty.argtypes = [
            c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong, POINTER(c_ulong), POINTER(c_int),
            POINTER(c_ulong), POINTER(c_ulong), POINTER(POINTER(c_ubyte))]
        x.XSetErrorHandler(_ignore_errors)
        self.d = x.XOpenDisplay(name.encode() if name else None)
        if not self.d:
            raise ConnectionError("cannot open the X display")
        self.root = x.XDefaultRootWindow(self.d)
        self._atoms: dict[str, int] = {}
        self.xss = None

    def _atom(self, name: str) -> int:
        if name not in self._atoms:
            self._atoms[name] = self.x.XInternAtom(self.d, name.encode(), 0)
        return self._atoms[name]

    def prop(self, window: int, name: str) -> bytes:
        """Raw property; 32-bit items come as C longs."""
        kind, fmt, n, left, data = c_ulong(), c_int(), c_ulong(), c_ulong(), POINTER(c_ubyte)()
        status = self.x.XGetWindowProperty(self.d, window, self._atom(name), 0, 4096, 0, 0, byref(kind),
                                           byref(fmt), byref(n), byref(left), byref(data))
        if status or not data:
            return b""
        try:
            size = ctypes.sizeof(c_long) if fmt.value == 32 else fmt.value // 8
            return ctypes.string_at(data, n.value * size)
        finally:
            self.x.XFree(data)

    def active(self) -> Focus | None:
        raw = self.prop(self.root, "_NET_ACTIVE_WINDOW")
        window = int.from_bytes(raw[:ctypes.sizeof(c_long)], "little") & 0xFFFFFFFF
        if not window:
            return None
        app = parse_class(self.prop(window, "WM_CLASS"))
        title = parse_title(self.prop(window, "_NET_WM_NAME") or self.prop(window, "WM_NAME"))
        if not app and not title:
            return None                                  # it closed just now
        return Focus(app or "unknown", title)

    def idle_seconds(self) -> float:
        if self.xss is None:
            self.xss = _lib("Xss", "libXss.so.1")
            self.xss.XScreenSaverQueryInfo.argtypes = [c_void_p, c_ulong, POINTER(_ScreenSaverInfo)]
        info = _ScreenSaverInfo()
        if not self.xss.XScreenSaverQueryInfo(self.d, self.root, byref(info)):
            raise ConnectionError("the X server has no screen saver extension")
        return info.idle / 1000


@cache
def display() -> Display:
    return Display()


async def events() -> AsyncIterator[Focus | None]:
    d = display()
    while True:
        yield d.active()
        await asyncio.sleep(POLL)
