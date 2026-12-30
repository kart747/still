# A minimal laptop app for still

Status: approved 2026-12-30.

## Why

The laptop dashboard shows too much: 10 tabs, 7 equal numbers on the first screen, dim labels. The phone app is
liked because it is black and minimal. The laptop should be the same, with even less on its first screen.

## Goals

- One glance answers "how is today going?".
- 5 tabs: TODAY, WEEK, FOCUS, LATER, CHAT. Black, JetBrains Mono, white and grey, one red for distracting time.
- `timetrack app` (and the `still` launcher) opens it.

**Non-goals:** changing the phone app, the collector, the relay or what is recorded; redrawing every old chart.

**It has failed if** the first screen fills up with numbers again, or any existing
feature becomes unreachable.

## Approaches

- **Custom local page (picked):** full control of drawing and motion; the server and four screens are new code.
- **Trim Streamlit:** quickest, but it limits layout and motion and still feels like a dashboard.
- **Phone app on Linux:** its data layer is Android-only and would need rewriting.

Looks considered: phone-style column, eye, eclipse, terrain, sliced number, colour receipt, landscape, poster, retro
desktop, device, metro map. The eye and the colourful ones were turned down; the line plus a black receipt was picked.

## Screens

**TODAY.** Three things: today's total, very large; the day as one thin line; the distracting time in red.

- The line runs from the first activity of the day (rounded down to the hour) to now, at least 8 hours wide. White is
  screen time, red is distracting time, the faint base line is time away. Segments sit at their real times.
- Laptop and phone at the same moment share the line; red wins the overlap. The total still counts both, as the
  phone app does.
- Pointing at a segment (or moving with the arrow keys) shows its app, start and length.
- Bottom row: current app on the left (or "resting"), "apps" on the right.

**APPS.** "apps", or a click on the number, swaps in the black receipt: date, top 6 apps and "other", total,
distracting, "no refunds on time". Distracting apps are red. Esc goes back. It prints in line by line, once per opening.

**WEEK.** The week's total, very large; one red line with the distracting time and its change against the 7 days
before; then seven thin bars, one per day, distracting time in red at the foot. Pointing at a bar shows that day's
numbers; clicking it opens that day's receipt. No change is shown when the week before has no data. "details" is at
the bottom right.

**LATER.** A box to add a link or note, and the waiting items, each with Open (http and https links only) and Done.

**CHAT.** What the current tab does: history, ticks, text, files up to 100 MB, Open, Copy, Remove. Off in the demo.

**FOCUS.** Pick 25, 50 or 90 minutes to start a session; then a large countdown, a line that fills up, time on task,
time distracted and slips, and "stop". Below the choices: deep work for the last 7 days as thin bars.

**Details.** A screen inside the app, from Week: each goal as seven squares, a weekday by hour grid of distracting
time, and up to five unsorted apps with a category picker (off in the demo, which would change the real rules). It
replaces the first version's link, which opened the Streamlit dashboard as a web page. Trends, insights and the
session table remain in `timetrack dashboard`.

**Empty and error states.** No data: "0m", an empty line and "nothing recorded yet". Server gone: "not connected", and the
page retries.

## How it works

- `src/timetrack/window/`: a small server on the Python standard library plus plain HTML, CSS and JavaScript. No new
  dependency, no build step, nothing loaded from the internet.
- Read: `/api/today`, `/api/week`, `/api/later`, `/api/chat`. Totals reuse the code that builds the phone's
  summary, so laptop and phone agree. Today refreshes every 30 s, chat every 4 s, only while the window is visible.
- Write: later add and done, chat send, chat remove, open a received file (by chat id, never by a path from the page),
  start and stop focus, sort an app. These call the functions the current tabs call.
- Port 8502; the old dashboard keeps 8501. The demo uses 8512, so it never shares a window with real data. `timetrack app --port` sets the new app's port.

**Safety.** Listens on 127.0.0.1 only. Rejects requests whose Host is not its own, and writes whose Origin is not its
own, so another website cannot read the data or send files. Titles and messages are inserted as text, never HTML.

**Accessibility.** Text contrast at least 4.5:1, everything reachable by keyboard, no line-by-line printing when the
system asks for reduced motion. "distracting" is always written out, so red is never the only signal.

## Tests

API numbers against a seeded database; empty database; line segments across midnight and the day-start hour, and where
laptop and phone overlap; receipt rows adding up to the total;
Host and Origin rejection; link and file opening rules; demo cannot send. Then check all four screens in a real
window with demo data.

## Left to the builder

Exact spacing, line thickness, print speed and hover label placement.
