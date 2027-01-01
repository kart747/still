"""Focused window through wlr-foreign-toplevel-management (Sway, Hyprland, river, labwc, Wayfire).

A minimal Wayland client: messages are `object id, size << 16 | opcode, arguments` in native byte
order, and only the registry and the toplevel manager are used. Opcodes are the order of the events
and requests in the protocol XML.
"""

from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator, Callable

from .focus import Focus

MANAGER = "zwlr_foreign_toplevel_manager_v1"
DISPLAY_ID, REGISTRY_ID, SYNC_ID, MANAGER_ID = 1, 2, 3, 4
TITLE, APP_ID, STATE, DONE, CLOSED = 0, 1, 4, 5, 6       # handle events
DESTROY = 7                                              # handle request
ACTIVATED = 2


def message(obj: int, opcode: int, body: bytes = b"") -> bytes:
    return struct.pack("=II", obj, (8 + len(body)) << 16 | opcode) + body


def string(text: str) -> bytes:
    raw = text.encode() + b"\0"
    return struct.pack("=I", len(raw)) + raw.ljust(-(-len(raw) // 4) * 4, b"\0")


def read_array(body: bytes, at: int = 0) -> bytes:
    n, = struct.unpack_from("=I", body, at)
    return body[at + 4:at + 4 + n]


def read_string(body: bytes, at: int = 0) -> str:
    return read_array(body, at).rstrip(b"\0").decode(errors="replace")


class WlrState:
    """Feed it events; `focus` is the active window as of the last complete update."""

    def __init__(self, send: Callable[[bytes], None]):
        self.send = send
        self.bound = False
        self.pending: dict[int, dict] = {}
        self.windows: dict[int, dict] = {}

    def start(self) -> None:
        self.send(message(DISPLAY_ID, 1, struct.pack("=I", REGISTRY_ID)))      # get_registry
        self.send(message(DISPLAY_ID, 0, struct.pack("=I", SYNC_ID)))          # sync

    def handle(self, obj: int, opcode: int, body: bytes) -> bool:
        """Apply one event; True if the focused window may have changed."""
        if obj == DISPLAY_ID and opcode == 0:
            raise ConnectionError(f"Wayland error: {read_string(body, 8)}")
        if obj == REGISTRY_ID and opcode == 0:
            name, = struct.unpack_from("=I", body)
            if read_string(body, 4) == MANAGER and not self.bound:
                self.bound = True
                self.send(message(REGISTRY_ID, 0, struct.pack("=I", name) + string(MANAGER)
                                  + struct.pack("=II", 1, MANAGER_ID)))
        elif obj == SYNC_ID and not self.bound:
            raise ConnectionError("this compositor does not tell apps which window is focused "
                                  "(no wlr-foreign-toplevel)")
        elif obj == MANAGER_ID:
            if opcode == 1:
                raise ConnectionError("the compositor stopped reporting windows")
            self.pending[struct.unpack("=I", body)[0]] = {"app_id": "", "title": "", "active": False}
        elif obj in self.pending:
            return self._window(obj, opcode, body)
        return False

    def _window(self, obj: int, opcode: int, body: bytes) -> bool:
        w = self.pending[obj]
        if opcode == TITLE:
            w["title"] = read_string(body)
        elif opcode == APP_ID:
            w["app_id"] = read_string(body)
        elif opcode == STATE:
            raw = read_array(body)
            w["active"] = ACTIVATED in struct.unpack(f"={len(raw) // 4}I", raw)
        elif opcode == DONE:
            self.windows.pop(obj, None)                  # the newest active window goes last
            self.windows[obj] = dict(w)
            return True
        elif opcode == CLOSED:
            del self.pending[obj]
            self.windows.pop(obj, None)
            self.send(message(obj, DESTROY))
            return True
        return False

    @property
    def focus(self) -> Focus | None:
        w = next((w for w in reversed(self.windows.values()) if w["active"]), None)
        return Focus(w["app_id"] or "unknown", w["title"]) if w else None


async def events() -> AsyncIterator[Focus | None]:
    from ..platforms import wayland_socket
    found = wayland_socket()
    if not found:
        raise ConnectionError("no Wayland session found")
    reader, writer = await asyncio.open_unix_connection(found[0])
    try:
        state = WlrState(writer.write)
        state.start()
        while True:
            obj, size = struct.unpack("=II", await reader.readexactly(8))
            if state.handle(obj, size & 0xFFFF, await reader.readexactly((size >> 16) - 8)):
                yield state.focus
    except asyncio.IncompleteReadError:
        raise ConnectionError("the compositor closed the connection") from None
    finally:
        writer.close()
