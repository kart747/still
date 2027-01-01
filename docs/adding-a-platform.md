# Desktops: what works, what was tested, and adding another

What matters on Linux is the **desktop**, not the distribution. `platforms.py` finds out which one runs by
looking at the process that owns the Wayland socket, and `collector/daemon.py` starts the matching backend.

| Kind | Desktops | Focused window | Idle, lock, sleep |
| --- | --- | --- | --- |
| `niri` | niri | its event stream | `swayidle` |
| `wlr` | Sway, Hyprland, labwc, river, Wayfire | `wlr-foreign-toplevel` (`collector/wlr.py`) | `swayidle` |
| `kde` | Plasma on Wayland | a KWin script, loaded while the collector runs (`extensions/kwin`) | `swayidle` |
| `gnome` | GNOME 45+ on Wayland | a Shell extension (`extensions/gnome`) | Mutter and logind |
| `x11` | i3, openbox, XFCE, Cinnamon, MATE, ... | `_NET_ACTIVE_WINDOW` (`collector/x11.py`) | XScreenSaver and logind |
| `windows` | Windows 10 and 11 | `GetForegroundWindow` (`windows.py`) | `GetLastInputInfo` and the session's lock flag |

## Tested

| | How | Not tried |
| --- | --- | --- |
| niri | real use | |
| Sway 1.11, labwc 0.9, KWin 6.6, GNOME Shell 50 | the real compositor, headless: switching, renaming and closing windows, going idle | a real login, lock, sleep |
| i3 4.25, openbox 3.6 | the same under Xvfb, and coming back from idle | the same |
| Windows | Wine 10: windows, idle, clipboard, install, uninstall, the tests | **real Windows**: lock, sleep, notifications, the launcher, Store apps |
| Hyprland, river, Wayfire | not run: they have the same protocol as Sway | everything |
| The phone's screen, lock and volume buttons outside niri | not run | everything |

If you use one of these, please report how it goes: desktop and version, and whether switching windows, going
idle, locking, sleeping and waking show up right in `timetrack today`.

## Not there yet

- **COSMIC**: it has its own protocol for the active window.
- **Windows**: the phone does not see the volume level or the playing title (the buttons are sent), and the
  collector is not restarted if it crashes.
- **Do Not Disturb during a focus session** works only with the noctalia shell.
- **Without systemd** there is no weekly report timer.

## Adding a desktop

1. Write `collector/<kind>.py` with an async generator `events()` that yields a `Focus(app_id, title)`, or
   `None` when nothing is focused, and raises `ConnectionError` when the desktop goes away. Keep the parsing
   apart from the connection so that it can be tested without that desktop.
2. Name it in `platforms.py` (`KINDS`, `compositor_kind`) and in `focus_events()` and `idle_source()` in
   `collector/daemon.py`. Private windows are hidden there for every backend.
3. Add its commands to `actions.py`.
4. Add app names that differ to `defaults/categories.yaml` and `defaults/config.yaml`.
5. Run `uv run pytest -q`, and use it for real. In the pull request say which version, and what you did not
   test. **Replace your own window titles with made-up ones** in anything you record.
