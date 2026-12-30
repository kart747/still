# The eye: a new laptop app for still

Status: draft, waiting for approval.

## Why

The laptop dashboard shows too much: 10 tabs, 7 equal numbers on the first screen, dim labels. The phone app is
liked because it is minimal. The laptop should be just as minimal, but strange enough to be worth opening.

## Goals

- One glance answers "how is today going?".
- 4 tabs: TODAY, WEEK, LATER, CHAT. Black, JetBrains Mono, white and grey, one red for distracting time.
- `timetrack app` (and the `still` launcher) opens it.

**Non-goals:** changing the phone app, the collector, the relay or what is recorded; redrawing every old chart.

**It has failed if** the eye is only decoration, the first screen fills up with numbers again, or any existing
feature becomes unreachable.

## Approaches

- **Custom local page (picked):** full control of drawing and motion; the server and four screens are new code.
- **Trim Streamlit:** quickest, but it cannot do a live, interactive eye well and still feels like a dashboard.
- **Phone app on Linux:** its data layer is Android-only and would need rewriting.

Looks considered for the page: plain centre column, eclipse, hour terrain, sliced number, and the eye (picked).

## Screens

**TODAY.** A large dot-matrix eye, today's total under it, one red line with the distracting time.

| What you see | What it means |
|---|---|
| red veins | distracting time against `phone.daily_distracting_limit_min`: none at 0, full at 1.5x the limit |
| open lids | the laptop is recording an active session |
| nearly shut lids | away, locked, or not recording; the line at the bottom says "resting" |
| pupil | follows the cursor; no data meaning |

If the limit is null, the veins use 60 minutes as the scale. The eye blinks now and then. Clicking it (or Enter)
swaps it for the app list: name, time, thin bar, top 5 then "+ more"; Esc goes back. The bottom row has the current
app on the left and "details" on the right. The numbers are always text too, so colour is never the only signal.

**WEEK.** Seven small eyes, one per day, with the same vein rule; click one for that day's apps. Below: distracting,
total and unlocks against the 7 days before, then one insight.

**LATER.** The waiting items, each with Open (http and https links only) and Done.

**CHAT.** What the current tab does: history, ticks, text, files up to 100 MB, Open, Copy, Remove. Off in the demo.

**Details.** Opens the existing Streamlit dashboard, started only when asked for. Timeline, trends, heatmap, focus,
goals and category fixes stay there unchanged, and `timetrack dashboard` still works.

**Empty and error states.** No data: a shut eye and "nothing recorded yet". Server gone: "not connected", and the
page retries.

## How it works

- `src/timetrack/eye/`: a small server on the Python standard library plus plain HTML, CSS and canvas. No new
  dependency, no build step, nothing loaded from the internet.
- Read: `/api/today`, `/api/week`, `/api/later`, `/api/chat`. Totals reuse the code that builds the phone's
  summary, so laptop and phone agree. Today refreshes every 30 s, chat every 4 s, only while the window is visible.
- Write: later done, chat send, chat remove, open a received file (by chat id, never by a path from the page),
  start details. These call the functions the current tabs call.
- Port 8502; the old dashboard keeps 8501. `timetrack app --port` sets the new app's port.

**Safety.** Listens on 127.0.0.1 only. Rejects requests whose Host is not its own, and writes whose Origin is not its
own, so another website cannot read the data or send files. Titles and messages are inserted as text, never HTML.

**Accessibility.** Text contrast at least 4.5:1, everything reachable by keyboard, no blinking or movement when the
system asks for reduced motion.

## Tests

API numbers against a seeded database; empty database; limit set to null; vein scale at 0, the limit and beyond;
Host and Origin rejection; link and file opening rules; demo cannot send. Then check all four screens in a real
window with demo data.

## Left to the builder

Exact dot size, blink timing, easing and small-eye layout.
