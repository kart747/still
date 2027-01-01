# still

*The command, package and data folders are called `timetrack`.*

Local-only screen-time tracker and "where am I wasting time?" insights for
**Linux, Windows + Android** (built and used daily on Ubuntu with niri and a Galaxy S24 Ultra). No cloud, no
telemetry: data lives in `~/.local/share/timetrack/timetrack.db`. The only
network traffic is phone sync through the end-to-end encrypted relay (a Cloudflare
Worker you deploy yourself, which only ever holds ciphertext), the legacy ADB link
if you use it, and (optionally) Ollama on localhost. The laptop opens no listening port.

![The app: today as one number and one line (demo data)](docs/images/app-today.png)

![The app: the week as seven bars (demo data)](docs/images/app-week.png)

The full dashboard (`timetrack dashboard`), with every chart:

![Dashboard overview: screen time, top time sinks and categories (demo data)](docs/images/dashboard-overview.png)

![Insights tab: wins, warnings and suggestions (demo data)](docs/images/dashboard-insights.png)

**Desktops:** niri, Sway, Hyprland, labwc, river, Wayfire, KDE Plasma, GNOME, anything on X11 (i3, XFCE,
Cinnamon, MATE, ...) and Windows. Everything but niri is new: [what was tested, and what was
not](docs/adding-a-platform.md). More ideas to build are in
[CONTRIBUTING.md](CONTRIBUTING.md#things-you-can-build).

Licence: [AGPL-3.0](LICENSE); bundled fonts and animations are listed in
[`THIRD_PARTY.md`](THIRD_PARTY.md). Research and feature decisions: [`RESEARCH.md`](RESEARCH.md).

## Setup

```bash
git clone https://github.com/kart747/still.git && cd still
uv sync                                  # creates .venv with pinned deps
uv run timetrack config init             # copies config.yaml + categories.yaml to ~/.config/timetrack
uv run timetrack install-service         # laptop collector, starts when you log in
uv run timetrack install-service --phone # same + phone sync through the relay (pair first, see below)
uv run timetrack status                  # is it recording? what's the current session?
```

What your desktop needs (`playerctl` makes a playing video count as active):

| Desktop | Install | Also |
| --- | --- | --- |
| niri, Sway, Hyprland, labwc, river, Wayfire, KDE | `swayidle playerctl wl-clipboard` | |
| GNOME | `playerctl wl-clipboard` | log out and in once after `install-service`: it adds a small Shell extension |
| X11 | `playerctl xclip`, and libXss (usually there) | |
| Windows | [uv](https://docs.astral.sh/uv/) | the same commands in PowerShell |

The desktop is found by itself; `collector.desktop` in `config.yaml` overrides it. On GNOME any program in
your session can ask the extension for the focused window's title. Add `adb` only for the legacy phone link.
On Windows the files are in `%APPDATA%\timetrack` (config) and `%LOCALAPPDATA%\timetrack` (data, logs).

Uninstall: `uv run timetrack uninstall-service` (data is kept).

## Everyday commands

| command | what |
|---|---|
| `timetrack today` / `week` | time by app/site + categories, vs yesterday / previous week |
| `timetrack top --by app\|site\|category -d 30` | ranked time sinks with % change |
| `timetrack insights [-d 7] [--llm]` | insight cards, suggestions, deep work, goals, heatmap |
| `timetrack dashboard` | Streamlit dashboard on http://127.0.0.1:8501 (localhost only, Streamlit telemetry off) |
| `timetrack app` | Open still in its own window (chrome `--app`): today, your apps, the week (with goals, slip hours and unsorted apps under "details"), focus sessions, later and chat. It never opens the Streamlit dashboard. Local server on http://127.0.0.1:8502, localhost only |
| `timetrack install-app` | Add **still** to the app launcher with its icon (writes `~/.local/share/applications/timetrack.desktop`, replacing `install-launcher`'s) |
| `timetrack report [--llm]` | weekly markdown + PNGs in `~/.local/share/timetrack/reports/YYYY-Www/` |
| `timetrack uncategorized` / `recategorize` | find unclassified time; re-apply rules to history |
| `timetrack pair [--new]` | pair the phone app with this laptop through the relay (QR code) |
| `timetrack refresh` | fetch the phone's waiting uploads and publish a fresh summary now |
| `timetrack send FILE…` / `send some text` | send files (≤ 100 MB each), text or a link to the phone |
| `timetrack relay retry` | re-ingest uploads that were quarantined |
| `timetrack phone-sync` / `phone-import FILE` | legacy: pull phone usage over ADB / import aw-android JSON or a saved dump |
| `timetrack export out.csv\|out.json -d 30` | raw sessions |
| `timetrack focus [50]` / `--stop` / `--status` | focus session: notification when a distracting app gets focus, summary at the end |
| `timetrack bar [--format text]` | one-line status (waybar-style JSON) for your panel |
| `timetrack demo` then `timetrack --demo app` or `timetrack --demo dashboard` | 30 days of fake data in a separate DB, to see every screen |

## How the laptop collector works

- On niri: reads `niri msg --json event-stream` over `$NIRI_SOCKET` (auto-reconnects,
  finds the new socket after a niri restart). A session = focused window
  `app_id` + title; a title change (switching tab/file) starts a new session.
  Sub-second flicker ("Mozilla Firefox" while a page loads) is merged away.
- **AFK**: swayidle (ext-idle-notify) fires after 3 min of no input and the
  session is closed 3 min *back*, when you actually left. If the focused app is
  playing media (`playerctl`), you stay active until playback stops.
- **Lock**: DMS lock state (`dms ipc call lock isLocked`, polled every 10 s) and
  logind lock/unlock. **Suspend**: logind sleep/wake plus a wall-clock vs
  monotonic check, so suspended time is never counted.
- Flushes the open session every 30 s; after a crash the dangling session keeps
  its last flushed end time.

## Live nudges (laptop)

The collector sends desktop notifications (via DMS's notification server):

- **Short-form check** after 5 min of continuous Shorts/Reels.
- **Daily limit passed** when a `max` goal in `config.yaml` is crossed (checked every 5 min;
  includes phone time after a sync).
- **Take a break** after 90 min at the screen without a 5-min pause.
- **Downtime** (23:00–06:00): distracting apps get a nudge at most every 30 min.
- **Today so far** recap at 22:00; **focus session** alerts during `timetrack focus`.
- `install-service` also enables a **Sunday 21:00 weekly report** with a notification.

All of it is under `nudges:` in `config.yaml` (set a value to 0/null/[] to disable).

Short-form video (YouTube Shorts, Instagram Reels, TikTok) is tracked as its own
measure across both devices: a dashboard tile and chart, an insight card, and the goal
"Short-form video < 10 min/day". On the phone (checked on the S24, Android 17), Instagram
Reels and the feed are the same activity and YouTube Shorts look identical to normal videos,
so phone short-form can't be separated automatically. If your Instagram time is mostly Reels,
add `com.instagram.android` to `phone.short_form_packages` in `config.yaml`.

## Firefox: exact sites + YouTube Shorts

Window titles only contain the page title. The helper extension in
`extras/firefox-titler/` does three things, all inside the browser:

1. Prefixes the window title with `[host/section]` (e.g. `[youtube.com/shorts]`):
   host and first path segment only, nothing in private windows. timetrack detects
   the prefix automatically.
2. Opens `youtube.com/shorts/ID` as a normal `/watch?v=ID` video, so there is no
   swipe-to-next feed.
3. Shows a short breathing pause before instagram.com, x.com, reddit.com, facebook.com
   and tiktok.com, with "I don't want to open it" as the main button and today's attempt
   count (the one sec idea; in their study, being able to dismiss the attempt was the most
   effective part). Continuing unlocks the site for 15 min. Edit `PAUSE_HOSTS` at the top
   of `background.js` to change the list.

Release Firefox only installs signed extensions permanently. Options:

1. **Temporary (quick test):** `about:debugging#/runtime/this-firefox` →
   *Load Temporary Add-on* → pick `extras/firefox-titler/manifest.json`.
   Lost when Firefox restarts.
2. **Permanent, private:** sign it as *unlisted* on addons.mozilla.org
   (`npx web-ext sign --channel=unlisted --api-key … --api-secret …` in that
   folder). It is not published anywhere, but the code is uploaded to Mozilla
   for automated signing. Then install the resulting `.xpi`.
3. **Firefox Developer Edition / Nightly:** set
   `xpinstall.signatures.required = false` and install the folder zipped as `.xpi`.

Without it, the `site_rules` in `config.yaml` guess sites from titles (works for
YouTube, GitHub, Reddit, Instagram, …; Shorts only when the title says `#shorts`).

## Phone (S24 Ultra)

### Phone sync (relay)

The timetrack phone app records usage and uploads it, end-to-end encrypted, to a small
relay (a Cloudflare Worker on the free plan) that you deploy once: see
[`relay/README.md`](relay/README.md). The relay never has the key; it holds ciphertext for
at most 30 days. The laptop picks uploads up within seconds over a WebSocket, acks them,
and publishes an encrypted summary (labels only, never window titles) that the phone app
shows. Wire format: [`protocol/README.md`](protocol/README.md).

> Pair and install the phone app **before** `install-service --phone`: that command removes the
> older ADB/Bluetooth units, so without the app there is no phone sync. Build and install it with
> [`app/README.md`](app/README.md).

1. Deploy the relay ([`relay/README.md`](relay/README.md)) and note its URL and enroll key.
2. `uv run timetrack pair --relay-url https://… --enroll-key …` shows a QR code (also saved
   to `~/.local/share/timetrack/pair.png`, mode 0600). Scan it in the phone app. It holds
   your data key: don't share it. The pairing lives in `~/.config/timetrack/relay.yaml` (0600).
3. `uv run timetrack install-service --phone` runs `timetrack relay` as the
   `timetrack-relay` user service (and removes the old ADB/Bluetooth units).

`timetrack refresh` syncs once by hand. `timetrack pair --new` replaces the mailbox and key
(re-scan on the phone). An upload that cannot be decrypted or parsed is set aside in
`~/.local/share/timetrack/relay-quarantine/` instead of blocking the rest;
`timetrack relay retry` tries those again.

**Alerts** (desktop notification at most once a day, plus `timetrack status` and a `⚠` in
`timetrack bar`): no phone data for 24 h (`relay.stale_after_hours`), relay unreachable for
6 h (`relay.unreachable_after_hours`), quarantined uploads. Logs:
`journalctl --user -u timetrack-relay -f`.

### Sending things between phone and laptop

- **Phone:** the **CHAT** tab. Type and send, or tap **+** for photos and files. From any other app,
  Share → **Send to laptop**.
- **Laptop:** the **Chat** tab in the app or the dashboard, or `timetrack send photo.jpg` / `timetrack send some text`.
- **Where it lands:** files in `Downloads/still` on both (`relay.download_dir` in `config.yaml` changes the
  laptop's). Text to the laptop is copied there, and a link opens; text to the phone is a notification
  with *Copy*, and is in the chat.

Everything is end-to-end encrypted, waits on the relay for up to 7 days if the other device is off,
and is deleted from it once received. Text that waited more than 2 minutes goes to the laptop's *Later*
list instead of the clipboard. To the phone it takes seconds with the app open, and about 15 minutes
or more with it closed. Limits: 100 MB per file, 500 MB waiting.

A relay deployed before this existed has to be updated once: `cd relay && npm ci && npx wrangler deploy`.

### Manual / legacy: ADB and Bluetooth

The older links still work by hand but are no longer installed as services:
`timetrack phone-sync` reads `dumpsys usagestats` over ADB (enable *Wireless debugging* in
Developer options, `adb pair IP:PAIR_PORT CODE`, then `adb connect IP:PORT`; turn
**Auto Blocker** off if pairing fails), `timetrack phone-watch` syncs whenever ADB can reach
the phone, and `timetrack phone-bt` / `phone-pair` receive uploads over Bluetooth. ADB sync
sees per-app sessions, unlocks and screen on/off, roughly the last ~10 days.

### Remote access (optional)

SSH into the laptop and the dashboard from the phone, from anywhere, via Tailscale: see
[`docs/tailscale.md`](docs/tailscale.md). It is personal setup, not part of timetrack, and
never used for sync. It supersedes `timetrack phone-view` (the command still exists).

### ActivityWatch for Android

In aw-android: open the web UI → *Raw Data* → export all buckets as JSON, copy
the file to the laptop (`adb pull` or any file share), then
`timetrack phone-import aw-buckets-export.json`. Sessions that overlap ones
already imported from dumpsys are skipped, so using both doesn't double count.

## Categories & goals

`~/.config/timetrack/categories.yaml`: ordered categories, each with a score
(−2 very distracting … +2 very productive) and regex rules on `app`, `title`,
`site`, `package`, `label`, `device` (all fields in a rule must match; first
matching category wins). After editing: `timetrack recategorize`.
The dashboard's **Fix categories** tab appends rules for you (comments kept).

Goals live in `config.yaml` → `goals` (`kind: max|min`, `minutes` or `count`,
`match` on any column or `metric: deep_work|pickups`). Day boundary is 4 am
(`day_start_hour`), so 1 am scrolling counts toward the previous evening.

## Local LLM summary (optional)

`timetrack insights --llm` / `timetrack report --llm` / the dashboard toggle ask
Ollama at `http://127.0.0.1:11434` (model in `config.yaml` → `ollama.model`,
default `qwen3:4b-instruct-2507-q4_K_M`). Non-local Ollama URLs are refused.

## Troubleshooting

| symptom | check |
|---|---|
| nothing recorded | `systemctl --user status timetrack`; `journalctl --user -u timetrack -f` |
| "no supported desktop found" | nothing is running that still can read (COSMIC, or a console); set `collector.desktop` in `config.yaml` if it is wrong |
| AFK never triggers | `swayidle` installed? Something holding an idle inhibitor (`systemd-inhibit --list`, DMS *inhibit* toggle)? |
| video time counted as AFK | `playerctl -a status` must show the player; set `collector.media_counts_as_active` |
| lock not detected | `dms ipc call lock isLocked` should print `true` while locked |
| "No phone data" alert | phone app open and paired? `journalctl --user -u timetrack-relay -n 50`; `timetrack refresh` |
| "Relay unreachable" alert | network up? relay URL in `~/.config/timetrack/relay.yaml` still deployed? |
| quarantined uploads | wrong key after re-pairing, or an app/laptop version mismatch: update, then `timetrack relay retry` |
| phone-sync "no phone found" | wireless debugging re-enabled → new port: `adb connect IP:PORT` |
| phone numbers differ from Digital Wellbeing | expected within a few %; Digital Wellbeing counts differently (screen-visible vs resumed) |
| wrong category | `timetrack uncategorized`, edit rules, `timetrack recategorize` |

## Development

Want to help? Start with [`CONTRIBUTING.md`](CONTRIBUTING.md).

```bash
uv run pytest -q                 # parsers (recorded niri fixture, dumpsys, aw-android), categories, tracker, insights, report
uv run timetrack daemon -v       # collector in the foreground with debug logging
TIMETRACK_DB=/tmp/x.db uv run timetrack …   # any command against another DB
```

Layout: `collector/` (niri, tracker state machine, daemon) · `phone/` (dumpsys,
aw-android, adb, sync) · `categories.py` · `sites.py` · `db.py` · `insights/`
(data, metrics, engine, llm) · `cli.py` · `dashboard/app.py` · `window/` (the app window: view, server, page) · `report.py` · `demo.py`.
