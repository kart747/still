# Adding a desktop: other Linux desktops, or Windows

Today the laptop side runs on Linux with niri. This page is for anyone who wants to add another one.
Nothing below is built yet. One desktop per pull request is fine, and so is a part of one.

What matters on Linux is the **desktop**, not the distribution: still on niri should be the same on Ubuntu,
Fedora or Arch.

## What a desktop has to provide

| Needed | Today | Where |
| --- | --- | --- |
| Focused window: app and title | niri's event stream | `collector/niri.py`, `niri_loop()` in `collector/daemon.py` |
| Idle and back | `swayidle` | `swayidle_loop()` in `collector/daemon.py` |
| Lock, unlock, sleep, wake | `swayidle`, plus an optional lock command | same, `lock_poll_loop()` |
| Start at login | systemd user service | `service.py` |

That is enough for tracking, and makes a good first pull request. These can come later, one by one:

| Extra | Today |
| --- | --- |
| A playing video counts as active | `playerctl` |
| Notifications | `notify-send` |
| Phone remote: screen on/off, lock, sleep, volume, clipboard | `FIXED`, `VOLUME` and `status()` in `relay/remote.py` |
| App launcher entry | `desktop.py` |

Already independent of the desktop: the database, scoring, insights, dashboard, reports and encryption.

## How it fits together

`Tracker` (`collector/tracker.py`) does the counting and knows nothing about niri. Your code calls:

```python
tracker.set_focus(time.time(), Focus(app_id, title))   # or None when nothing is focused
tracker.set_idle(t, True)                              # t = when the user was last active
tracker.set_locked(t, True)
tracker.suspend(t); tracker.wake(t)
```

Steps:

1. Add `collector/<desktop>.py` that turns the desktop's events into `Focus` objects. Keep the parsing apart
   from the connection, like `NiriState`, so it can be tested without that desktop.
2. Add a loop next to `niri_loop()` that connects, reconnects when the desktop restarts, and hides private
   windows with `should_redact()` the way `_focus()` does.
3. Pick the right loop in `Collector.run()`. niri must keep working as it does now.
4. Record real events into `tests/fixtures/` and replay them, as `tests/test_niri.py` does.
   **Replace your own window titles with made-up ones first.**
5. Add rules for app names that differ to `defaults/categories.yaml`.

## Starting points per desktop

These are pointers, not tested code. Check them against the current documentation.

| Desktop | Focused window | Idle | Difficulty |
| --- | --- | --- | --- |
| Hyprland | event socket `.socket2.sock`, `activewindow` events | `swayidle` | easiest |
| Sway | `swaymsg -t subscribe -m '["window"]'` | `swayidle` | easiest |
| i3 | the same messages as Sway, through `i3-msg` | X11, see below | medium |
| Other X11 desktops | `_NET_ACTIVE_WINDOW` on the root window | XScreenSaver idle time; `swayidle` is Wayland only | medium |
| KDE Plasma (Wayland) | a KWin script that reports over D-Bus | try `swayidle` first | hard |
| GNOME (Wayland) | needs a GNOME Shell extension | Mutter's idle monitor over D-Bus | hard |

KDE and GNOME are hard because Wayland apps can't ask for another app's window there.

## Windows

| Needed | Windows API to look at |
| --- | --- |
| Focused window | `GetForegroundWindow`, `GetWindowText`, and the process name as the app |
| Idle | `GetLastInputInfo` |
| Lock and unlock | `WTSRegisterSessionNotification` |
| Start at login | Task Scheduler, or the Startup folder |

These parts of the current code would stop it on Windows, so they come first:

- `relay/pairing.py` imports `fcntl`, which Windows doesn't have.
- `Collector.run()` uses `loop.add_signal_handler()`, which asyncio doesn't support on Windows.
- `insights/data.py` finds the time zone through `/etc/localtime`. Without it, it falls back to UTC, so days would
  start at the wrong hour. Python on Windows also needs the `tzdata` package.
- `niri_loop()` uses a Unix socket, and `niri.py` calls `os.getuid()`.

There may be more: none of this has been run on Windows.

Suggested pull requests, in order:

1. The dashboard opens on Windows with `timetrack demo` data.
2. Focused window, idle and lock are recorded.
3. It starts at login.
4. Notifications, then the phone remote.

## Before opening the pull request

- `uv run pytest -q` passes on Linux too.
- You used it for real on that desktop. Say which version, and what you did not test.
- Try: switching windows, going idle, locking, sleeping and waking, and restarting the desktop.
