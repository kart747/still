"""The desktop backends' parsing, and how the collector uses them. Real desktops: docs/adding-a-platform.md."""

import asyncio
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from timetrack import config as cfgmod
from timetrack import db, platforms
from timetrack.collector import daemon, dbus, wlr, x11
from timetrack.collector.focus import Focus

linux = pytest.mark.skipif(sys.platform == "win32", reason="Linux only")


def uints(*n):
    return struct.pack(f"={len(n)}I", *n)


def array(raw: bytes):
    return uints(len(raw)) + raw


@pytest.fixture
def state():
    sent = []
    s = wlr.WlrState(sent.append)
    s.sent = sent
    s.start()
    s.handle(wlr.REGISTRY_ID, 0, uints(7) + wlr.string("wl_seat") + uints(5))
    s.handle(wlr.REGISTRY_ID, 0, uints(9) + wlr.string(wlr.MANAGER) + uints(3))
    return s


def window(s, obj, app, title, active):
    if obj not in s.pending:
        s.handle(wlr.MANAGER_ID, 0, uints(obj))
    s.handle(obj, wlr.APP_ID, wlr.string(app))
    s.handle(obj, wlr.TITLE, wlr.string(title))
    s.handle(obj, wlr.STATE, array(uints(0, 2) if active else uints(0)))
    return s.handle(obj, wlr.DONE, b"")


def test_wayland_strings_are_padded_to_four_bytes():
    for text in ("", "abc", "abcd", "naïve — ✓"):
        assert len(wlr.string(text)) % 4 == 0 and wlr.read_string(wlr.string(text)) == text


def test_wlr_binds_the_manager_once(state):
    bind = state.sent[2]
    assert struct.unpack("=II", bind[:8]) == (wlr.REGISTRY_ID, len(bind) << 16)
    assert bind[8:12] == uints(9) and bind[-8:] == uints(1, wlr.MANAGER_ID)
    state.handle(wlr.SYNC_ID, 0, uints(0))           # no complaint: it is there


def test_wlr_follows_focus_and_titles(state):
    assert state.focus is None
    assert window(state, 0xFF000000, "foot", "~", True) is True
    assert state.focus == Focus("foot", "~")
    window(state, 0xFF000001, "firefox", "Docs", True)          # the newcomer is announced first
    assert state.focus == Focus("firefox", "Docs")
    window(state, 0xFF000000, "foot", "~", False)
    assert state.focus == Focus("firefox", "Docs")
    assert state.handle(0xFF000001, wlr.TITLE, wlr.string("Mail")) is False
    assert state.focus.title == "Docs"               # not before `done`
    state.handle(0xFF000001, wlr.DONE, b"")
    assert state.focus.title == "Mail"
    state.handle(0xFF000001, wlr.CLOSED, b"")
    assert state.focus is None
    assert state.sent[-1] == wlr.message(0xFF000001, wlr.DESTROY)


def test_wlr_says_when_the_compositor_cannot_do_it():
    s = wlr.WlrState(lambda raw: None)
    s.start()
    with pytest.raises(ConnectionError, match="foreign-toplevel"):
        s.handle(wlr.SYNC_ID, 0, uints(0))


def test_x11_class():
    assert x11.parse_class(b"Navigator\0firefox\0") == "firefox"
    assert x11.parse_class(b"") == ""
    assert x11.parse_title(b"first \x1b%G\xe2\x80\x94\x1b%@ x\0") == "first — x"


def test_gnome_extension_is_installed_and_enabled_once(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(stdout="@as []\n" if len(calls) == 1 else f"['a@b', '{dbus.GNOME_UUID}']\n")

    dest = dbus.install_gnome_extension(tmp_path, run)
    assert json.loads((dest / "metadata.json").read_text(encoding="utf-8"))["uuid"] == dest.name
    assert (dest / "extension.js").exists() and dbus.KWIN_SCRIPT.exists()
    assert calls[1] == ["gsettings", "set", "org.gnome.shell", "enabled-extensions", f"['{dbus.GNOME_UUID}']"]
    dbus.install_gnome_extension(tmp_path, run)
    assert len(calls) == 3                           # already on: only read
    dbus.remove_gnome_extension(tmp_path)
    assert not dest.exists()


@pytest.fixture
def collector(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "t.db")
    cfg = {**cfgmod.config(), "nudges": {"enabled": False}}
    monkeypatch.setattr(daemon, "IDLE_POLL", 0.01)

    async def nothing(self):
        await asyncio.sleep(60)

    monkeypatch.setattr(daemon.Collector, "logind_loop", nothing)
    monkeypatch.setattr(daemon.Collector, "swayidle_loop", nothing)
    monkeypatch.setattr(daemon.Collector, "_media_playing", lambda self: asyncio.sleep(0, False))
    return daemon.Collector(conn, cfg)


def drive(collector, seconds=0.3):
    async def go():
        task = asyncio.create_task(collector.focus_loop())
        await asyncio.sleep(seconds)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await collector._stop_input()
    asyncio.run(go())


def test_collector_polls_idle_and_hides_private_windows(collector, monkeypatch):
    idle = [0.0]
    closed = []

    async def events():
        try:
            yield Focus("firefox", "My secret — Mozilla Firefox Private Browsing")
            await asyncio.sleep(0.05)
            idle[0] = 500.0
            await asyncio.sleep(0.1)
            seen.append(collector.tracker.idle)
            idle[0] = 0.0
            await asyncio.sleep(0.1)
            seen.append(collector.tracker.idle)
            yield Focus("foot", "~")
            await asyncio.sleep(60)
        finally:
            closed.append(True)

    seen = []
    monkeypatch.setattr(platforms, "detect", lambda c: "x11")
    monkeypatch.setattr(daemon, "focus_events", lambda kind: events())
    monkeypatch.setattr(daemon, "idle_source", lambda kind: lambda: idle[0])
    titles = []
    real = collector.tracker.set_focus
    monkeypatch.setattr(collector.tracker, "set_focus", lambda t, f: (titles.append(f), real(t, f)))
    drive(collector, 0.4)
    assert seen == [True, False]
    assert titles[:2] == [Focus("firefox", "[redacted]"), Focus("foot", "~")]
    assert closed and collector.tracker.source == "x11"


def test_collector_forgets_idle_when_the_desktop_changes(collector, monkeypatch):
    collector.desktop, collector.tracker.idle = "wlr", True
    asyncio.run(_switch(collector))
    assert collector.tracker.idle is False and collector.desktop == "kde"


async def _switch(collector):
    await collector._use_desktop("kde")
    await collector._stop_input()


def test_collector_survives_a_broken_backend(collector, monkeypatch):
    async def events():
        raise RuntimeError("boom")
        yield

    monkeypatch.setattr(platforms, "detect", lambda c: "niri")
    monkeypatch.setattr(daemon, "focus_events", lambda kind: events())
    drive(collector, 0.1)
    assert collector.tracker.focus is None


def test_every_kind_has_a_backend():
    if sys.platform == "win32":
        pytest.skip("imports Linux backends")
    for kind in platforms.KINDS:
        assert hasattr(daemon.focus_events(kind), "__anext__")


def test_scripts_use_the_names_the_collector_listens_for():
    for path in (dbus.KWIN_SCRIPT, dbus.EXTENSIONS / "gnome" / "extension.js"):
        text = Path(path).read_text(encoding="utf-8")
        assert dbus.IFACE in text and dbus.PATH in text
