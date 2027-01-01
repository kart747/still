"""Everything that talks to Windows, through ctypes: no extra packages.

Only import this on Windows. `run()` is the counterpart of starting a Linux tool in `actions.py`.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import POINTER, byref, c_int, c_ulonglong, c_void_p, c_wchar_p, sizeof, wintypes
from pathlib import Path

from .collector.focus import Focus

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)

_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _declare(fn, restype, *argtypes) -> None:
    fn.restype, fn.argtypes = restype, argtypes


# handles are 64-bit: without these ctypes would cut them to an int
_declare(user32.GetForegroundWindow, wintypes.HWND)
_declare(user32.GetWindowTextLengthW, c_int, wintypes.HWND)
_declare(user32.GetWindowTextW, c_int, wintypes.HWND, wintypes.LPWSTR, c_int)
_declare(user32.GetWindowThreadProcessId, wintypes.DWORD, wintypes.HWND, POINTER(wintypes.DWORD))
_declare(user32.EnumChildWindows, wintypes.BOOL, wintypes.HWND, _ENUM, wintypes.LPARAM)
_declare(user32.GetClipboardData, wintypes.HANDLE, wintypes.UINT)
_declare(user32.SetClipboardData, wintypes.HANDLE, wintypes.UINT, wintypes.HANDLE)
_declare(user32.OpenClipboard, wintypes.BOOL, wintypes.HWND)
_declare(user32.SendMessageTimeoutW, ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
         wintypes.LPARAM, wintypes.UINT, wintypes.UINT, c_void_p)
_declare(user32.keybd_event, None, wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
_declare(user32.mouse_event, None, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t)
_declare(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_declare(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
_declare(kernel32.TerminateProcess, wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
_declare(kernel32.QueryFullProcessImageNameW, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
         POINTER(wintypes.DWORD))
_declare(kernel32.GetTickCount, wintypes.DWORD)
_declare(kernel32.GlobalAlloc, wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t)
_declare(kernel32.GlobalFree, wintypes.HANDLE, wintypes.HANDLE)
_declare(kernel32.GlobalLock, c_void_p, wintypes.HANDLE)
_declare(kernel32.GlobalUnlock, wintypes.BOOL, wintypes.HANDLE)
_declare(kernel32.QueryUnbiasedInterruptTime, wintypes.BOOL, POINTER(c_ulonglong))
_declare(wtsapi32.WTSQuerySessionInformationW, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, c_int,
         POINTER(c_void_p), POINTER(wintypes.DWORD))
_declare(wtsapi32.WTSFreeMemory, None, c_void_p)


# ------------------------------------------------------------------ what is going on

def _process_name(pid: int) -> str:
    """`C:\\...\\Code.exe` -> `code`."""
    handle = kernel32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
            return ""
        return path.value.rsplit("\\", 1)[-1].lower().removesuffix(".exe")
    finally:
        kernel32.CloseHandle(handle)


def _window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def _app_name(hwnd) -> str:
    pid = _window_pid(hwnd)
    name = _process_name(pid)
    if name != "applicationframehost":
        return name
    # Store apps live in a frame owned by another process; the app is the child window's process
    inside: list[int] = []

    def visit(child, _):
        other = _window_pid(child)
        if other != pid:
            inside.append(other)
        return not inside

    user32.EnumChildWindows(hwnd, _ENUM(visit), 0)
    return (_process_name(inside[0]) if inside else "") or name


def active() -> Focus | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    text = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, text, len(text))
    app = _app_name(hwnd)
    if app == "explorer" and text.value in ("", "Program Manager"):
        return None                                              # the empty desktop or the taskbar
    return Focus(app or "unknown", text.value)


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


def idle_seconds() -> float:
    info = _LastInput(sizeof(_LastInput))
    if not user32.GetLastInputInfo(byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return ((kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000      # both wrap after 49 days


class _SessionInfoEx(ctypes.Structure):
    """The start of WTSINFOEXW: level, then (8-aligned) WTSINFOEX_LEVEL1_W."""
    _fields_ = [("level", wintypes.DWORD), ("_align", wintypes.DWORD), ("session", wintypes.DWORD),
                ("state", c_int), ("flags", wintypes.LONG)]


def is_locked() -> bool | None:
    """None when Windows does not say."""
    data, size = c_void_p(), wintypes.DWORD()
    if not wtsapi32.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, byref(data), byref(size)):
        return None
    try:
        if not data or size.value < sizeof(_SessionInfoEx):
            return None
        info = ctypes.cast(data, POINTER(_SessionInfoEx)).contents
        return {0: True, 1: False}.get(info.flags) if info.level == 1 else None
    finally:
        wtsapi32.WTSFreeMemory(data)


def video_playing() -> bool:
    """Something asked Windows to keep the display on, as browsers and players do during a video."""
    flags = wintypes.ULONG()
    failed = powrprof.CallNtPowerInformation(16, None, 0, byref(flags), sizeof(flags))    # SystemExecutionState
    return not failed and bool(flags.value & 2)                  # ES_DISPLAY_REQUIRED


def unbiased_time() -> float:
    ticks = c_ulonglong()
    kernel32.QueryUnbiasedInterruptTime(byref(ticks))
    return ticks.value / 1e7


class _Power(ctypes.Structure):
    _fields_ = [("ac", wintypes.BYTE), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                ("saver", wintypes.BYTE), ("left", wintypes.DWORD), ("full", wintypes.DWORD)]


def battery() -> tuple[int | None, bool | None]:
    p = _Power()
    if not kernel32.GetSystemPowerStatus(byref(p)) or p.flag & 128 or p.percent > 100:    # 128 = no battery
        return None, None
    return p.percent, p.ac == 1


# ------------------------------------------------------------------ doing things

_KEYS = {"mute": 0xAD, "down": 0xAE, "up": 0xAF, "next": 0xB0, "previous": 0xB1, "play_pause": 0xB3}
# opened directly; anything else from the phone is only shown in its folder, never run
_SAFE = frozenset(".jpg .jpeg .png .gif .webp .heic .bmp .mp4 .mov .mkv .webm .mp3 .m4a .ogg .opus .wav .flac "
                  ".pdf .txt .md .csv .docx .xlsx .pptx .odt .ods .odp .zip".split())
_TOAST = """
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$n = [Windows.UI.Notifications.ToastNotificationManager]
$xml = $n::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
[void]$text.Item(0).AppendChild($xml.CreateTextNode($env:STILL_TITLE))
[void]$text.Item(1).AppendChild($xml.CreateTextNode($env:STILL_BODY))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
$n::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def powershell(script: str, **env: str) -> bool:
    """Values go in through the environment, so nothing in them is ever read as code."""
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       env={**os.environ, **env}, capture_output=True, timeout=20, check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0


def _open_clipboard() -> None:
    for _ in range(20):                                          # another program may hold it for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise OSError("the clipboard is busy")


def copy(text: str) -> None:
    raw = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
    memory = kernel32.GlobalAlloc(2, len(raw))                   # GMEM_MOVEABLE
    if not memory:
        raise MemoryError
    ctypes.memmove(kernel32.GlobalLock(memory), raw, len(raw))
    kernel32.GlobalUnlock(memory)
    try:
        _open_clipboard()
        try:
            user32.EmptyClipboard()
            if user32.SetClipboardData(13, memory):              # CF_UNICODETEXT
                memory = None                                    # Windows owns it now
            else:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            user32.CloseClipboard()
    finally:
        if memory:
            kernel32.GlobalFree(memory)


def paste() -> str:
    _open_clipboard()
    try:
        memory = user32.GetClipboardData(13)
        if not memory:
            return ""
        at = kernel32.GlobalLock(memory)
        try:
            return ctypes.cast(at, c_wchar_p).value.replace("\r\n", "\n") if at else ""
        finally:
            kernel32.GlobalUnlock(memory)
    finally:
        user32.CloseClipboard()


def open_target(target: str) -> None:
    if target.startswith(("http://", "https://")) or Path(target).suffix.lower() in _SAFE:
        os.startfile(target)
    else:
        subprocess.Popen(f'explorer /select,"{Path(target)}"')   # a Windows path cannot contain a quote


def _display_power(mode: int) -> None:
    # to every window (HWND_BROADCAST), WM_SYSCOMMAND SC_MONITORPOWER, skipping hung ones
    user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, mode, 2, 1000, None)


def run(args: list[str], stdin: str | None = None) -> tuple[bool, str]:
    """(worked, output) of one action from `actions.py`."""
    name, *rest = args
    try:
        if name in _KEYS:
            user32.keybd_event(_KEYS[name], 0, 0, 0)
            user32.keybd_event(_KEYS[name], 0, 2, 0)
        elif name == "lock":
            return bool(user32.LockWorkStation()), ""
        elif name == "sleep":
            return bool(powrprof.SetSuspendState(False, False, False)), ""
        elif name == "screen_off":
            _display_power(2)
        elif name == "screen_on":
            _display_power(-1)
            user32.mouse_event(1, 1, 0, 0, 0)                    # current Windows only wakes it for input
        elif name == "copy":
            copy(stdin or "")
        elif name == "paste":
            return True, paste()
        elif name == "notify":
            return powershell(_TOAST, STILL_TITLE=rest[0], STILL_BODY=rest[1]), ""
        elif name == "open":
            open_target(rest[0])
        else:
            return False, ""
    except (OSError, MemoryError, subprocess.SubprocessError):
        return False, ""
    return True, ""


def terminate(pid: int) -> bool:
    handle = kernel32.OpenProcess(1, False, pid)                 # PROCESS_TERMINATE
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 0))
    finally:
        kernel32.CloseHandle(handle)
