"""The command for each thing still does to the desktop, per kind of desktop.

Every action is a fixed argv, so nothing from the phone ever reaches a shell. On Windows the argv
starts with "windows" and goes to `windows.run` instead of starting a program.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import cache

from . import platforms

SINK = "@DEFAULT_AUDIO_SINK@"
NAMES = ("screen_off", "screen_on", "lock", "sleep", "play_pause", "next", "previous", "up", "down", "mute",
         "copy", "paste")
_MUTTER = ["busctl", "--user", "set-property", "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
           "org.gnome.Mutter.DisplayConfig", "PowerSaveMode", "i"]
_LINUX = {
    "lock": ["loginctl", "lock-session"],
    "sleep": ["systemctl", "suspend"],
    "play_pause": ["playerctl", "play-pause"],
    "next": ["playerctl", "next"],
    "previous": ["playerctl", "previous"],
    "up": ["wpctl", "set-volume", SINK, "5%+"],
    "down": ["wpctl", "set-volume", SINK, "5%-"],
    "mute": ["wpctl", "set-mute", SINK, "toggle"],
    "copy": ["wl-copy"],
    "paste": ["wl-paste", "--no-newline"],
}
_SCREEN = {                                              # (off, on)
    "niri": (["niri", "msg", "action", "power-off-monitors"], ["niri", "msg", "action", "power-on-monitors"]),
    "gnome": ([*_MUTTER, "3"], [*_MUTTER, "0"]),
    "kde": (["kscreen-doctor", "--dpms", "off"], ["kscreen-doctor", "--dpms", "on"]),
    "x11": (["xset", "dpms", "force", "off"], ["xset", "dpms", "force", "on"]),
    "sway": (["swaymsg", "output * power off"], ["swaymsg", "output * power on"]),
    "hyprland": (["hyprctl", "dispatch", "dpms", "off"], ["hyprctl", "dispatch", "dpms", "on"]),
    "wlr": (["wlopm", "--off", "*"], ["wlopm", "--on", "*"]),
}


@cache
def _kind() -> str:
    from . import config as cfgmod
    found = platforms.detect(cfgmod.config()["collector"].get("desktop", "auto"))
    if found is None:
        raise LookupError("no desktop yet")              # not cached: the next call looks again
    return found


def kind() -> str:
    try:
        return _kind()
    except (LookupError, ValueError):
        return "niri"


def command(name: str) -> list[str]:
    on = kind()
    if on == "windows":
        return ["windows", name]
    if name in ("screen_off", "screen_on"):
        if on == "wlr":
            on = ("sway" if os.environ.get("SWAYSOCK") else
                  "hyprland" if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else "wlr")
        return _SCREEN[on][name == "screen_on"]
    if name == "lock" and on == "niri":
        return ["noctalia", "msg", "session", "lock"]
    if on == "x11" and name in ("copy", "paste"):
        return ["xclip", "-selection", "clipboard", *(["-o"] if name == "paste" else [])]
    return _LINUX[name]


def notification(title: str, body: str, urgent: bool = False) -> list[str]:
    if platforms.WINDOWS:
        return ["windows", "notify", title, body]
    return ["notify-send", "-a", "timetrack", *(["-u", "critical"] if urgent else []), title, body]


def can_notify() -> bool:
    return platforms.WINDOWS or bool(shutil.which("notify-send"))


def opening(target: str) -> list[str]:
    return ["windows", "open", target] if platforms.WINDOWS else ["xdg-open", target]


def run(argv: list[str], stdin: str | None = None, timeout: float = 10) -> tuple[bool, str]:
    """(worked, stdout). Raises OSError or SubprocessError when the tool cannot be run."""
    if argv[0] == "windows":
        from . import windows
        return windows.run(argv[1:], stdin)
    # the clipboard tools stay behind to serve it and keep their output open, so waiting for that
    # output to end would wait until something else is copied
    serves = argv[0] == "wl-copy" or (argv[0] == "xclip" and "-o" not in argv)
    out = subprocess.DEVNULL if serves else subprocess.PIPE
    r = subprocess.run(argv, input=stdin, text=True, stdout=out, stderr=out, timeout=timeout, check=False)
    return r.returncode == 0, r.stdout or ""
