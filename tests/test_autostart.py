"""Locks between processes, and starting at login where there is no systemd."""

import subprocess
import sys

import pytest

from timetrack import config as cfgmod
from timetrack import desktop, locks, service


def test_running_is_seen_only_while_the_process_lives(tmp_path):
    code = ("import sys; from pathlib import Path; from timetrack.locks import Running\n"
            "print(Running(Path(sys.argv[1]), 'x').claim(), flush=True); sys.stdin.read()")
    mine = locks.Running(tmp_path, "x")
    assert mine.pid() is None
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "True"
    assert mine.pid() and mine.claim() is False
    p.communicate("")
    assert mine.pid() is None and mine.claim() is True


@pytest.mark.skipif(sys.platform == "win32", reason="XDG autostart")
def test_install_without_systemd(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(service, "has_systemd", lambda: False)
    monkeypatch.setattr(service, "AUTOSTART_DIR", tmp_path / "autostart")
    monkeypatch.setattr(service.subprocess, "Popen", lambda argv, **kw: started.append(argv))
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    monkeypatch.setattr(cfgmod, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(cfgmod, "DATA_DIR", tmp_path)
    assert service.install(phone_timer=True) == "inactive"           # nothing really started here
    text = (tmp_path / "autostart/timetrack-daemon.desktop").read_text(encoding="utf-8")
    assert f'Exec="{sys.executable}" "-m" "timetrack" "daemon"' in text
    assert [a[-1] for a in started] == ["daemon", "relay"]
    service.uninstall()
    assert not list((tmp_path / "autostart").iterdir()) and service.status() == "not installed"


def test_unit_waits_for_the_session_only_where_there_is_one(monkeypatch):
    for state, target in (("active", "graphical-session.target"), ("inactive", "default.target")):
        monkeypatch.setattr(service, "_systemctl", lambda *a, s=state: subprocess.CompletedProcess(a, 0, s + "\n", ""))
        assert f"WantedBy={target}" in service._unit()


def test_ico_wraps_the_png():
    png = desktop.ICON.read_bytes()
    icon = desktop.ico(png)
    assert icon[:6] == b"\0\0\1\0\1\0" and icon[22:] == png
