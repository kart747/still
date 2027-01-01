"""Start the collector (and phone sync) at login, and stop them again.

systemd user services where there is a systemd; an XDG autostart entry on other Linux systems; the
Run key and a scheduled task on Windows.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config as cfgmod
from .locks import Running

WINDOWS = sys.platform == "win32"

UNIT_DIR = Path.home() / ".config/systemd/user"
UNIT = "timetrack.service"

UNIT_TEMPLATE = """\
[Unit]
Description=timetrack screen-time collector
PartOf=graphical-session.target
After=graphical-session.target
Requisite=graphical-session.target

[Service]
Type=simple
ExecStart={python} -m timetrack daemon
Restart=always
RestartSec=5
Nice=10
MemoryMax=300M

[Install]
WantedBy=graphical-session.target
"""

# Sway, i3 and others often never reach graphical-session.target. Then the collector starts with the
# user session and waits for a desktop.
PLAIN_UNIT_TEMPLATE = """\
[Unit]
Description=timetrack screen-time collector

[Service]
Type=simple
ExecStart={python} -m timetrack daemon
Restart=always
RestartSec=5
Nice=10
MemoryMax=300M

[Install]
WantedBy=default.target
"""


PHONE_UNIT = "timetrack-phone.service"
PHONE_TIMER = "timetrack-phone.timer"

PHONE_SERVICE_TEMPLATE = """\
[Unit]
Description=timetrack phone watcher: sync whenever the phone is reachable (USB or Wi-Fi)

[Service]
Type=simple
ExecStart={python} -m timetrack phone-watch
Restart=always
RestartSec=10
Nice=10

[Install]
WantedBy=default.target
"""


BT_UNIT = "timetrack-phone-bt.service"
BT_SERVICE_TEMPLATE = """\
[Unit]
Description=timetrack Bluetooth receiver for the phone app
After=bluetooth.service

[Service]
Type=simple
ExecStart={python} -m timetrack phone-bt
Restart=always
RestartSec=15
Nice=10

[Install]
WantedBy=default.target
"""

RELAY_UNIT = "timetrack-relay.service"
RELAY_SERVICE_TEMPLATE = """\
[Unit]
Description=timetrack phone sync through the encrypted relay
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
ExecStart={python} -m timetrack relay
Restart=on-failure
RestartSec=30
Nice=10

[Install]
WantedBy=default.target
"""

# The relay replaced these; their code stays for manual use (phone-sync, phone-watch, phone-bt).
OLD_PHONE_UNITS = (PHONE_UNIT, PHONE_TIMER, BT_UNIT)

REPORT_UNIT = "timetrack-report.service"
REPORT_TIMER = "timetrack-report.timer"

REPORT_SERVICE_TEMPLATE = """\
[Unit]
Description=timetrack weekly report

[Service]
Type=oneshot
ExecStart={python} -m timetrack report --notify
Nice=10
"""

REPORT_TIMER_TEMPLATE = """\
[Unit]
Description=Write the timetrack weekly report on Sunday evening

[Timer]
OnCalendar=Sun 21:00
Persistent=true

[Install]
WantedBy=timers.target
"""


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def has_systemd() -> bool:
    return not WINDOWS and bool(shutil.which("systemctl")) and Path("/run/systemd/system").exists()


def _unit() -> str:
    graphical = _systemctl("is-active", "graphical-session.target").stdout.strip() == "active"
    return (UNIT_TEMPLATE if graphical else PLAIN_UNIT_TEMPLATE).format(python=sys.executable)


def install(phone_timer: bool = False, report_timer: bool = True) -> str:
    if not has_systemd():
        return _install_plain(phone_timer, report_timer)
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    _systemctl("disable", UNIT)                      # it may be wanted by the other target from before
    (UNIT_DIR / UNIT).write_text(_unit())
    units = [UNIT]
    if report_timer:
        (UNIT_DIR / REPORT_UNIT).write_text(REPORT_SERVICE_TEMPLATE.format(python=sys.executable))
        (UNIT_DIR / REPORT_TIMER).write_text(REPORT_TIMER_TEMPLATE)
        units.append(REPORT_TIMER)
    if phone_timer:                                  # the name predates the relay; the flag is --phone
        old = [name for name in OLD_PHONE_UNITS if (UNIT_DIR / name).exists()]
        if old:
            _systemctl("disable", "--now", *old)
            for name in old:
                (UNIT_DIR / name).unlink()
        (UNIT_DIR / RELAY_UNIT).write_text(RELAY_SERVICE_TEMPLATE.format(python=sys.executable))
        units.append(RELAY_UNIT)
    _systemctl("daemon-reload")
    r = _systemctl("enable", "--now", *units)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return status()


def uninstall() -> None:
    if not has_systemd():
        _uninstall_plain()
        return
    _systemctl("disable", "--now", UNIT, RELAY_UNIT, *OLD_PHONE_UNITS, REPORT_TIMER)
    for name in (UNIT, RELAY_UNIT, *OLD_PHONE_UNITS, REPORT_UNIT, REPORT_TIMER):
        (UNIT_DIR / name).unlink(missing_ok=True)
    _systemctl("daemon-reload")


def status() -> str:
    if not has_systemd():
        if _running("daemon").pid():
            return "active"
        return "inactive" if _starts_at_login("daemon") else "not installed"
    return _systemctl("is-active", UNIT).stdout.strip() or "not installed"


# ------------------------------------------------------------------ without systemd

AUTOSTART_DIR = Path.home() / ".config/autostart"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REPORT_TASK = "timetrack weekly report"
COMMANDS = ("daemon", "relay")
LOGS = {"daemon": "collector.log", "relay": "relay.log"}


def _running(command: str) -> Running:
    if command == "relay":
        return Running(cfgmod.DATA_DIR, "relay")
    db = cfgmod.db_path()
    return Running(db.parent, f"{db.stem}-collector")


def _argv(command: str) -> list[str]:
    python = Path(sys.executable)
    quiet = python.with_name("pythonw.exe")              # no console window
    return [str(quiet if WINDOWS and quiet.exists() else python), "-m", "timetrack", command]


def _entry(command: str) -> Path:
    return AUTOSTART_DIR / f"timetrack-{command}.desktop"


def _starts_at_login(command: str) -> bool:
    if not WINDOWS:
        return _entry(command).exists()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, f"timetrack-{command}")
    except OSError:
        return False
    return True


def _start_at_login(command: str) -> None:
    if WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, f"timetrack-{command}", 0, winreg.REG_SZ, subprocess.list2cmdline(_argv(command)))
        return
    AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
    line = " ".join('"' + part.replace("\\", "\\\\").replace('"', '\\"') + '"' for part in _argv(command))
    _entry(command).write_text(f"[Desktop Entry]\nType=Application\nName=timetrack {command}\nExec={line}\n"
                               "Terminal=false\nNoDisplay=true\n", encoding="utf-8")


def _stop(command: str) -> None:
    """Only ever the process that holds the lock, never whatever reused an old pid."""
    pid = _running(command).pid()
    if not pid:
        return
    if WINDOWS:
        from . import windows
        windows.terminate(pid)
    else:
        os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not _running(command).pid():
            return
        time.sleep(0.1)


def _install_plain(phone: bool, report: bool) -> str:
    for command in COMMANDS[:2 if phone else 1]:
        _start_at_login(command)
        _stop(command)                                   # so an update takes effect now
        flags = {"creationflags": subprocess.DETACHED_PROCESS} if WINDOWS else {"start_new_session": True}
        cfgmod.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(cfgmod.DATA_DIR / LOGS[command], "a") as out:
            subprocess.Popen(_argv(command), stdin=subprocess.DEVNULL, stdout=out, stderr=out, **flags)
    if report and WINDOWS:
        subprocess.run(["schtasks", "/Create", "/F", "/TN", REPORT_TASK, "/SC", "WEEKLY", "/D", "SUN", "/ST", "21:00",
                        "/TR", subprocess.list2cmdline([*_argv("report"), "--notify"])],
                       capture_output=True, check=False)
    for _ in range(200):                                 # a cold start on Windows takes a while
        if _running("daemon").pid():
            break
        time.sleep(0.1)
    return status()


def _uninstall_plain() -> None:
    for command in COMMANDS:
        if WINDOWS and _starts_at_login(command):
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, f"timetrack-{command}")
        elif not WINDOWS:
            _entry(command).unlink(missing_ok=True)
        _stop(command)
    if WINDOWS:
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", REPORT_TASK], capture_output=True, check=False)
