"""Open still like a desktop app (a chrome --app window) and install its launcher."""

from __future__ import annotations

import os
import shutil
import struct
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import config as cfgmod

WINDOWS = sys.platform == "win32"
NAME = "still"
WM_CLASS = "timetrack"
ICON = Path(__file__).parent / "dashboard" / "static" / "still.png"
APPS_DIR = Path.home() / ".local/share/applications"
ICONS_DIR = Path.home() / ".local/share/icons"
PROFILE = Path.home() / ".local/share/timetrack/app-profile"     # its own chrome process, so --class sticks
if WINDOWS:
    APPS_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"
    ICONS_DIR = cfgmod.DATA_DIR
    PROFILE = cfgmod.DATA_DIR / "app-profile"
BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "brave",
            "microsoft-edge", "microsoft-edge-stable", "vivaldi", "vivaldi-stable")
WINDOWS_BROWSERS = ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe",
                    "BraveSoftware/Brave-Browser/Application/brave.exe")


def desktop_entry(python: str, icon: Path) -> str:
    return (f"[Desktop Entry]\nType=Application\nName={NAME}\nGenericName=Screen time\n"
            "Comment=Where your time goes: laptop + phone\n"
            f"Exec={python} -m timetrack app\nIcon={icon}\nTerminal=false\n"
            f"StartupWMClass={WM_CLASS}\nCategories=Utility;\n")


def install(apps_dir: Path = APPS_DIR, icons_dir: Path = ICONS_DIR, python: str | None = None) -> Path:
    """Write the launcher (same file name as `install-launcher`, so it replaces that one) and the icon."""
    if WINDOWS:
        return _install_shortcut(apps_dir, icons_dir, python)
    icon = icons_dir / "hicolor/256x256/apps/timetrack.png"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ICON, icon)
    apps_dir.mkdir(parents=True, exist_ok=True)
    entry = apps_dir / "timetrack.desktop"
    entry.write_text(desktop_entry(python or sys.executable, icon))
    return entry


def ico(png: bytes) -> bytes:
    """A Windows icon file holding one 256x256 PNG."""
    return struct.pack("<3H4B2H2I", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 22) + png


def _install_shortcut(folder: Path, icons: Path, python: str | None) -> Path:
    from . import windows
    icons.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    icon, link = icons / "still.ico", folder / f"{NAME}.lnk"
    icon.write_bytes(ico(ICON.read_bytes()))
    exe = Path(python or sys.executable)
    quiet = exe.with_name("pythonw.exe")
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:STILL_LINK); "
              "$s.TargetPath = $env:STILL_EXE; $s.Arguments = '-m timetrack app'; "
              "$s.IconLocation = $env:STILL_ICON; $s.Save()")
    windows.powershell(script, STILL_LINK=str(link), STILL_EXE=str(quiet if quiet.exists() else exe),
                       STILL_ICON=str(icon))
    if not link.exists():
        raise RuntimeError(f"could not write {link}")
    return link


def find_chrome() -> str | None:
    if WINDOWS:
        roots = [os.environ[v] for v in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData") if os.environ.get(v)]
        return next((str(p) for b in WINDOWS_BROWSERS for r in roots if (p := Path(r) / b).exists()), None)
    return next((p for p in map(shutil.which, BROWSERS) if p), None)


def chrome_command(chrome: str, url: str, profile: Path = PROFILE) -> list[str]:
    return [chrome, f"--app={url}", f"--class={WM_CLASS}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check"]


def is_up(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_up(port: int, timeout: float = 30) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if is_up(port):
            return True
        time.sleep(0.3)
    return False


def app_port(demo: bool) -> int:
    """The demo has its own ports, so its window never shows real data, or the other way round."""
    return 8512 if demo else 8502


def spawn(command: str, port: int, demo: bool) -> None:
    """Run `timetrack <command>` in the background; it outlives the window."""
    cmd = [sys.executable, "-m", "timetrack", *(["--demo"] if demo else []), command, "--port", str(port)]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
    subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)


def open_app(port: int | None = None, demo: bool = False) -> str:
    """Start the app's server if it is not up, then open the window. Returns the url; raises RuntimeError."""
    port = port or app_port(demo)
    chrome = find_chrome()
    if not chrome:
        raise RuntimeError("no chrome, chromium, edge or brave found")
    if not is_up(port):
        spawn("window", port, demo)
        if not wait_up(port):
            raise RuntimeError(f"still did not start on port {port}")
    url = f"http://127.0.0.1:{port}"
    PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(chrome_command(chrome, url), start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return url
