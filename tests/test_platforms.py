"""Which desktop is running, and which commands belong to it."""

import importlib
import os
import socket
import sys

import pytest

from timetrack import actions, platforms
from timetrack.collector import niri

linux = pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets")
REAL_KIND = actions.kind


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    for var in (*platforms.SESSION_VARS, "NIRI_SOCKET"):
        monkeypatch.setenv(var, "x")                 # so that whatever detect() sets is undone
        monkeypatch.delenv(var)
    monkeypatch.setattr(platforms, "adopt_session_env", lambda: None)
    return tmp_path


def listen(path):
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    s.listen()
    return s


@pytest.mark.parametrize("name,kind", [
    ("niri", "niri"), ("gnome-shell", "gnome"), (".gnome-shell-wr", "gnome"), ("kwin_wayland", "kde"),
    ("kwin_wayland_wr", "kde"), ("sway", "wlr"), ("Hyprland", "wlr"), ("labwc", "wlr")])
def test_kind_from_the_compositor_process(name, kind):
    assert platforms.compositor_kind(name) == kind


@linux
def test_nothing_running_is_none_and_display_alone_is_x11(runtime, monkeypatch):
    assert platforms.detect() is None
    monkeypatch.setenv("DISPLAY", ":0")
    assert platforms.detect() == "x11"


@linux
def test_a_stale_desktop_variable_and_dead_sockets_are_not_believed(runtime, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    listen(runtime / "wayland-0").close()            # the file stays, nobody answers
    listen(runtime / "niri.wayland-0.1.sock").close()
    with listen(runtime / "wayland-1"):
        assert platforms.detect() == "wlr"           # this test process is no known compositor
        assert os.environ["WAYLAND_DISPLAY"] == str(runtime / "wayland-1")


@linux
def test_a_live_niri_socket_wins(runtime):
    with listen(runtime / "niri.wayland-1.1.sock"):
        assert platforms.detect() == "niri"


def test_the_config_can_name_the_desktop():
    assert platforms.detect("x11") == "x11"
    with pytest.raises(ValueError, match="collector.desktop"):
        platforms.detect("windows95")


@pytest.mark.parametrize("kind", platforms.KINDS)
def test_every_desktop_has_every_command(kind, monkeypatch):
    monkeypatch.setattr(actions, "kind", lambda: kind)
    for name in actions.NAMES:
        argv = actions.command(name)
        assert argv and all(isinstance(a, str) for a in argv)
        assert (argv[0] == "windows") == (kind == "windows")


@pytest.mark.parametrize("var,tool", [("SWAYSOCK", "swaymsg"), ("HYPRLAND_INSTANCE_SIGNATURE", "hyprctl"), (None, "wlopm")])
def test_screen_command_of_each_wlroots_compositor(var, tool, monkeypatch):
    monkeypatch.setattr(actions, "kind", lambda: "wlr")
    monkeypatch.delenv("SWAYSOCK", raising=False)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    if var:
        monkeypatch.setenv(var, "x")
    assert actions.command("screen_off")[0] == tool


@linux
def test_niri_events_end_with_an_error_when_it_goes_away(runtime):
    import asyncio

    async def go():
        async def serve(reader, writer):
            await reader.readline()
            writer.write(b'{"Ok":"Handled"}\n{"WindowsChanged":{"windows":[{"id":1,"app_id":"kitty","title":"~",'
                         b'"is_focused":true}]}}\n')
            await writer.drain()
            writer.close()
        server = await asyncio.start_unix_server(serve, runtime / "niri.a.1.sock")
        seen = []
        with pytest.raises(ConnectionError):
            async for f in niri.events():
                seen.append(f)
        server.close()
        return seen
    assert asyncio.run(go()) == [niri.Focus("kitty", "~")]


def test_every_module_imports():
    """Nothing Linux-only at import time in what Windows uses, and the other way round."""
    for name in ("cli", "service", "desktop", "locks", "actions", "collector.daemon", "collector.win", "collector.dbus",
                 "relay.service", "relay.box", "window.server", "insights.data"):
        importlib.import_module(f"timetrack.{name}")
