import os
import tempfile

# Tests always use the packaged defaults, never the user's ~/.config/timetrack.
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="timetrack-test-cfg-")
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="timetrack-test-data-")
os.environ.pop("TIMETRACK_DB", None)
os.environ["TZ"] = "Asia/Kolkata"


import pytest


@pytest.fixture(autouse=True)
def _no_desktop_notifications(monkeypatch):
    """Alerts must never pop up on the developer's desktop while tests run."""
    from timetrack.relay import service
    sent = []
    monkeypatch.setattr(service, "notify_send", lambda title, body: sent.append((title, body)))
    return sent


@pytest.fixture(autouse=True)
def _no_real_remote_commands(monkeypatch):
    """Remote-control commands (screen off, suspend, ...) must never really run in tests."""
    from timetrack.relay import remote
    monkeypatch.setattr(remote, "default_runner", lambda argv, stdin=None: (False, ""))


@pytest.fixture(autouse=True)
def _on_niri(monkeypatch):
    """The commands tested are niri's, whatever system and desktop the tests run on."""
    from timetrack import actions, platforms
    monkeypatch.setattr(platforms, "WINDOWS", False)
    monkeypatch.setattr(actions, "kind", lambda: "niri")


@pytest.fixture(autouse=True)
def _no_real_dnd(monkeypatch):
    """The desktop's Do Not Disturb must never be touched by tests."""
    from timetrack.collector import dnd
    monkeypatch.setattr(dnd, "default_runner", lambda argv: (False, ""))
