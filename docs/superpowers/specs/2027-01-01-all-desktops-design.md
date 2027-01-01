# Still on other Linux desktops and Windows

**Why:** the laptop side only records on niri. It should record on the common Linux desktops and on
Windows, with niri working exactly as before.

## Approaches

1. One backend per compositor (Hyprland sockets, Sway IPC, i3 IPC, ...): most code, most upkeep.
2. **Picked:** one backend per *way of asking*. Most wlroots-style compositors speak
   `wlr-foreign-toplevel`, every X11 desktop has `_NET_ACTIVE_WINDOW`; only KDE, GNOME and Windows
   need something of their own.
3. Depend on ActivityWatch's watchers: a second service and database to install.

## Design

| Kind | Focused window | Idle, lock, sleep |
| --- | --- | --- |
| `niri` | event stream (unchanged) | swayidle |
| `wlr` (Sway, Hyprland, river, labwc, Wayfire) | `wlr-foreign-toplevel` | swayidle |
| `kde` (Wayland) | a KWin script that calls us over D-Bus | swayidle |
| `gnome` (Wayland) | a small Shell extension we install | Mutter idle monitor + logind |
| `x11` (i3, XFCE, Cinnamon, MATE, ...) | `_NET_ACTIVE_WINDOW` | XScreenSaver + logind |
| `windows` | `GetForegroundWindow` | `GetLastInputInfo`, session lock flag |

- `platforms.py` decides the kind from the process that owns the Wayland socket.
  `XDG_CURRENT_DESKTOP` is not trusted: it goes stale in the systemd user environment.
- Each backend is an async generator of `Focus | None`. The collector reconnects and detects again
  when one ends.
- `actions.py` holds the argv for notifications, opening things and the phone remote, per kind.
- Start at login: systemd where there is one, XDG autostart elsewhere, the `Run` key on Windows.

**Not in this:** COSMIC (its own protocol), Do Not Disturb outside noctalia, the volume level and the
playing title on Windows (the buttons work).

**Checks:** unit tests for the parsing, plus each backend against the real compositor in a container,
and the Windows part under Wine. Real Windows still needs a run on a real machine or CI.
