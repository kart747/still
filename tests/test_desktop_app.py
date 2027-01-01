"""`timetrack app` (a chrome --app window) and `timetrack install-app` (launcher + icon)."""

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from timetrack import desktop
from timetrack.cli import app

linux = pytest.mark.skipif(sys.platform == "win32", reason="XDG launcher")


@linux
def test_desktop_entry_is_named_still_and_runs_the_app_command():
    text = desktop.desktop_entry("/opt/py/bin/python", Path("/home/u/.local/share/icons/timetrack.png"))
    lines = text.splitlines()
    assert lines[0] == "[Desktop Entry]"
    for want in ("Type=Application", "Name=still", "Exec=/opt/py/bin/python -m timetrack app",
                 "Icon=/home/u/.local/share/icons/timetrack.png", "Terminal=false", "StartupWMClass=timetrack"):
        assert want in lines
    assert text.endswith("\n")


@linux
def test_install_writes_the_launcher_and_copies_the_icon(tmp_path):
    apps, icons = tmp_path / "applications", tmp_path / "icons"
    entry = desktop.install(apps, icons, python="/opt/py/bin/python")
    assert entry == apps / "timetrack.desktop"       # same name as install-launcher: replaces it, no second entry
    icon = icons / "hicolor/256x256/apps/timetrack.png"
    assert icon.read_bytes() == desktop.ICON.read_bytes()
    assert icon.read_bytes().startswith(b"\x89PNG")
    text = entry.read_text(encoding="utf-8")
    assert f"Icon={icon}" in text and "Name=still" in text


@linux
def test_install_twice_overwrites(tmp_path):
    desktop.install(tmp_path / "a", tmp_path / "i", python="/one/python")
    entry = desktop.install(tmp_path / "a", tmp_path / "i", python="/two/python")
    assert "/two/python" in entry.read_text(encoding="utf-8") and "/one/python" not in entry.read_text(encoding="utf-8")


def test_chrome_command_is_an_app_window_with_its_own_class_and_profile(tmp_path):
    cmd = desktop.chrome_command("/usr/bin/google-chrome", "http://127.0.0.1:8501", tmp_path / "profile")
    assert cmd[0] == "/usr/bin/google-chrome"
    assert "--app=http://127.0.0.1:8501" in cmd
    assert "--class=timetrack" in cmd
    assert f"--user-data-dir={tmp_path / 'profile'}" in cmd


@linux
def test_find_chrome_prefers_google_chrome(monkeypatch):
    found = {"google-chrome": "/usr/bin/google-chrome", "chromium": "/usr/bin/chromium"}
    monkeypatch.setattr(desktop.shutil, "which", lambda name: found.get(name))
    assert desktop.find_chrome() == "/usr/bin/google-chrome"
    monkeypatch.setattr(desktop.shutil, "which", lambda name: None)
    assert desktop.find_chrome() is None


@pytest.fixture
def popen(monkeypatch):
    calls = []

    class P:
        def __init__(self, argv, **kw):
            calls.append((argv, kw))

    monkeypatch.setattr(subprocess, "Popen", P)
    monkeypatch.setattr(desktop, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(desktop, "PROFILE", Path("/tmp/profile-x"))
    return calls


def test_app_with_a_running_server_just_opens_the_window(popen, monkeypatch):
    monkeypatch.setattr(desktop, "is_up", lambda port: True)
    out = CliRunner().invoke(app, ["app", "--port", "8123"])
    assert out.exit_code == 0, out.output
    assert [c[0][0] for c in popen] == ["/usr/bin/google-chrome"]
    assert "--app=http://127.0.0.1:8123" in popen[0][0]


def test_app_starts_its_server_first_when_it_is_down(popen, monkeypatch):
    state = {"up": False}
    monkeypatch.setattr(desktop, "is_up", lambda port: state["up"])

    def wait(port, timeout=30):
        state["up"] = True
        return True

    monkeypatch.setattr(desktop, "wait_up", wait)
    out = CliRunner().invoke(app, ["--demo", "app"])
    assert out.exit_code == 0, out.output
    server, chrome = popen
    assert server[0][1:] == ["-m", "timetrack", "--demo", "window", "--port", "8512"]
    assert server[1]["start_new_session"] is True          # outlives the app window
    assert chrome[0][0] == "/usr/bin/google-chrome"


def test_app_without_chrome_says_so(monkeypatch):
    monkeypatch.setattr(desktop, "find_chrome", lambda: None)
    monkeypatch.setattr(desktop, "is_up", lambda port: True)
    out = CliRunner().invoke(app, ["app"])
    assert out.exit_code == 1 and "chrome" in out.output.lower()


@linux
def test_install_app_command_writes_into_the_given_dirs(tmp_path):
    out = CliRunner().invoke(app, ["install-app", "--apps-dir", str(tmp_path / "a"), "--icons-dir", str(tmp_path / "i")])
    assert out.exit_code == 0, out.output
    assert (tmp_path / "a/timetrack.desktop").exists()
    assert (tmp_path / "i/hicolor/256x256/apps/timetrack.png").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
def test_windows_shortcut(tmp_path):
    link = desktop.install(tmp_path / "menu", tmp_path / "icons")
    assert link.name == "still.lnk" and link.exists() and (tmp_path / "icons/still.ico").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_layer_answers():
    from timetrack import windows
    assert windows.idle_seconds() >= 0 and windows.unbiased_time() > 0
    assert windows.active() is None or windows.active().app_id
    windows.is_locked(), windows.video_playing(), windows.battery()
    assert windows.run(["copy"], "h\u00e9llo \u2713\nline") == (True, "")
    assert windows.run(["paste"]) == (True, "h\u00e9llo \u2713\nline")
    assert windows.run(["no such thing"]) == (False, "")
