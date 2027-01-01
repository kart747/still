"""KDE and GNOME over D-Bus, and lock and sleep from logind.

On Wayland neither desktop tells an app about other windows, so a small script runs inside the
desktop: a KWin script loaded on the spot, or a GNOME Shell extension (see `install_gnome_extension`).
"""

from __future__ import annotations

import ast
import asyncio
import shutil
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from .focus import Focus

EXTENSIONS = Path(__file__).parent.parent / "extensions"
KWIN_SCRIPT = EXTENSIONS / "kwin" / "main.js"
GNOME_UUID = "still@timetrack.dev"
IFACE = "dev.timetrack.Focus"
PATH = "/dev/timetrack/Focus"
BUS = "org.freedesktop.DBus"


async def _connect(system: bool = False):
    from dbus_fast import BusType
    from dbus_fast.aio import MessageBus
    try:
        return await MessageBus(bus_type=BusType.SYSTEM if system else BusType.SESSION).connect()
    except Exception as e:                               # dbus-fast raises many kinds here
        raise ConnectionError(f"no {'system' if system else 'session'} D-Bus: {e}") from e


async def _call(bus, dest: str, path: str, iface: str, member: str, signature: str = "", *body) -> list:
    from dbus_fast import Message, MessageType
    reply = await bus.call(Message(destination=dest, path=path, interface=iface, member=member,
                                   signature=signature, body=list(body)))
    if reply.message_type is MessageType.ERROR:
        raise ConnectionError(f"{member}: {reply.error_name}")
    return reply.body


async def _match(bus, rule: str) -> None:
    await _call(bus, BUS, "/org/freedesktop/DBus", BUS, "AddMatch", "s", rule)


def _focus(app: str, title: str) -> Focus | None:
    return Focus(app or "unknown", title) if app or title else None


async def _stream(bus, queue: asyncio.Queue, name: str) -> AsyncIterator[Focus | None]:
    """Yield what arrives in the queue until the desktop (its bus name) goes away."""
    def watch(msg) -> None:
        if msg.member == "NameOwnerChanged" and msg.body[:1] == [name]:
            queue.put_nowait(ConnectionError(f"{name} restarted"))

    bus.add_message_handler(watch)
    await _match(bus, f"type='signal',sender='{BUS}',member='NameOwnerChanged',arg0='{name}'")
    while True:
        item = await queue.get()
        if isinstance(item, Exception):
            raise item
        yield item


async def kde_events() -> AsyncIterator[Focus | None]:
    from dbus_fast import Message, MessageType
    bus = await _connect()
    queue: asyncio.Queue = asyncio.Queue()

    def on_message(msg):
        if msg.message_type is MessageType.METHOD_CALL and msg.interface == IFACE and msg.member == "Changed":
            queue.put_nowait(_focus(*map(str, msg.body[:2])))
            return Message.new_method_return(msg)
        return None

    async def scripting(member: str, signature: str = "", *body) -> list:
        return await _call(bus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", member, signature, *body)

    try:
        bus.add_message_handler(on_message)
        await _call(bus, BUS, "/org/freedesktop/DBus", BUS, "RequestName", "su", IFACE, 4)
        await scripting("unloadScript", "s", "still")    # left over from a collector that crashed
        await scripting("loadScript", "ss", str(KWIN_SCRIPT), "still")
        await scripting("start")
        async for focus in _stream(bus, queue, "org.kde.KWin"):
            yield focus
    finally:
        try:
            await asyncio.wait_for(scripting("unloadScript", "s", "still"), 2)
        except Exception:                                # noqa: BLE001 (KWin is gone: nothing to unload)
            pass
        bus.disconnect()


async def gnome_events() -> AsyncIterator[Focus | None]:
    bus = await _connect()
    queue: asyncio.Queue = asyncio.Queue()

    def on_message(msg) -> None:
        if msg.interface == IFACE and msg.member == "Changed":
            queue.put_nowait(_focus(*msg.body))

    try:
        bus.add_message_handler(on_message)
        await _match(bus, f"type='signal',sender='org.gnome.Shell',interface='{IFACE}'")
        try:
            queue.put_nowait(_focus(*await _call(bus, "org.gnome.Shell", PATH, IFACE, "Get")))
        except ConnectionError as e:
            raise ConnectionError("still's GNOME extension is not running: run `timetrack install-service`, "
                                  "then log out and back in") from e
        async for focus in _stream(bus, queue, "org.gnome.Shell"):
            yield focus
    finally:
        bus.disconnect()


class GnomeIdle:
    """Seconds since the last input, from Mutter."""

    def __init__(self) -> None:
        self.bus = None

    async def __call__(self) -> float:
        if self.bus is None or not self.bus.connected:
            self.bus = await _connect()
        ms, = await _call(self.bus, "org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core",
                          "org.gnome.Mutter.IdleMonitor", "GetIdletime")
        return ms / 1000


async def logind_events(emit: Callable[[str], Awaitable[None]]) -> None:
    """Calls emit() with lock, unlock, sleep and wake. Returns only by raising."""
    bus = await _connect(system=True)
    queue: asyncio.Queue = asyncio.Queue()
    try:
        session, = await _call(bus, "org.freedesktop.login1", "/org/freedesktop/login1",
                               "org.freedesktop.login1.Manager", "GetSession", "s", "auto")

        def on_message(msg) -> None:
            if msg.member == "PrepareForSleep":
                queue.put_nowait("sleep" if msg.body[0] else "wake")
            elif msg.member == "PropertiesChanged" and "LockedHint" in msg.body[1]:
                queue.put_nowait("lock" if msg.body[1]["LockedHint"].value else "unlock")

        bus.add_message_handler(on_message)
        await _match(bus, "type='signal',sender='org.freedesktop.login1',member='PrepareForSleep'")
        await _match(bus, "type='signal',sender='org.freedesktop.login1',member='PropertiesChanged',"
                          f"path='{session}'")
        locked, = await _call(bus, "org.freedesktop.login1", session, "org.freedesktop.DBus.Properties", "Get",
                              "ss", "org.freedesktop.login1.Session", "LockedHint")
        await emit("lock" if locked.value else "unlock")
        closed = asyncio.ensure_future(bus.wait_for_disconnect())
        while True:
            word = asyncio.ensure_future(queue.get())
            await asyncio.wait({word, closed}, return_when=asyncio.FIRST_COMPLETED)
            if not word.done():
                word.cancel()
                raise ConnectionError("logind connection lost")
            await emit(word.result())
    finally:
        bus.disconnect()


def install_gnome_extension(home: Path | None = None, run=subprocess.run) -> Path:
    """Copy the extension and switch it on. GNOME only finds it at the next login."""
    dest = (home or Path.home()) / ".local/share/gnome-shell/extensions" / GNOME_UUID
    shutil.copytree(EXTENSIONS / "gnome", dest, dirs_exist_ok=True)
    key = ["org.gnome.shell", "enabled-extensions"]
    out = run(["gsettings", "get", *key], capture_output=True, text=True, check=True).stdout.strip()
    enabled = ast.literal_eval(out.removeprefix("@as "))
    if GNOME_UUID not in enabled:
        run(["gsettings", "set", *key, repr([*enabled, GNOME_UUID])], check=True)
    return dest


def remove_gnome_extension(home: Path | None = None) -> None:
    dest = (home or Path.home()) / ".local/share/gnome-shell/extensions" / GNOME_UUID
    if dest.exists():
        shutil.rmtree(dest)
