"""Which desktop this is, and the environment needed to talk to it.

The kind comes from the process that owns the Wayland socket, not from XDG_CURRENT_DESKTOP: that
variable stays in the systemd user environment after switching to another desktop.
"""

from __future__ import annotations

import glob
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"
SESSION_VARS = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "SWAYSOCK", "HYPRLAND_INSTANCE_SIGNATURE")
KINDS = ("niri", "wlr", "kde", "gnome", "x11", "windows")
# these have swayidle's protocol (ext-idle-notify); the others are asked how long they have been idle
SWAYIDLE_KINDS = ("niri", "wlr", "kde")


def runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def _owner(path: str) -> str | None:
    """Name of the process listening on a Unix socket; None if nothing answers there."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            s.connect(path)
            pid, _, _ = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    except OSError:
        return None
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def wayland_socket() -> tuple[str, str] | None:
    """(path, compositor process name) of the running Wayland session."""
    run = runtime_dir()
    own = os.environ.get("WAYLAND_DISPLAY")
    found = [p for p in glob.glob(os.path.join(run, "wayland-*")) if not p.endswith(".lock")]
    found.sort(key=os.path.getmtime, reverse=True)
    for path in ([os.path.join(run, own)] if own else []) + found:      # an absolute `own` wins the join
        name = _owner(path)
        if name is not None:
            return path, name
    return None


def compositor_kind(name: str) -> str:
    """NixOS wraps programs as `.gnome-shell-wrapped`, and comm is cut at 15 characters."""
    name = name.lstrip(".").lower()
    if name.startswith("niri"):
        return "niri"
    if name.startswith("gnome-shell"):
        return "gnome"
    if name.startswith("kwin_wayland"):
        return "kde"
    return "wlr"


def adopt_session_env() -> None:
    """Fill in display variables a service started before the desktop does not have."""
    missing = [v for v in SESSION_VARS if not os.environ.get(v)]
    if missing and shutil.which("systemctl"):
        try:
            out = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True,
                                 timeout=5, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        for line in out.splitlines():
            key, _, value = line.partition("=")
            if key in missing and value and not value.startswith("$'"):
                os.environ[key] = value


def detect(configured: str = "auto") -> str | None:
    """One of KINDS, or None when no supported desktop is running (yet)."""
    if configured and configured != "auto":
        if configured not in KINDS:
            raise ValueError(f"collector.desktop must be auto or one of {', '.join(KINDS)}, not {configured!r}")
        return configured
    if WINDOWS:
        return "windows"
    from .collector.niri import socket_path
    niri = socket_path()
    if niri and _owner(niri) is not None:
        return "niri"
    adopt_session_env()
    wayland = wayland_socket()
    if wayland:
        os.environ["WAYLAND_DISPLAY"] = wayland[0]          # swayidle and wl-copy need it
        return compositor_kind(wayland[1])
    return "x11" if os.environ.get("DISPLAY") else None


def awake_clock() -> float:
    """Seconds that stop while the computer sleeps, so a jump against time.time() means it slept."""
    if WINDOWS:                                              # monotonic() goes on during sleep there
        from . import windows
        return windows.unbiased_time()
    return time.monotonic()
