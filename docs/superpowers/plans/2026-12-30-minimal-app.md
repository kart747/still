# Minimal laptop app Implementation Plan

**Goal:** a black, minimal app window (Today, Apps, Week, Later, Chat) opened by `timetrack app`.

**Architecture:** `window/view.py` turns the database into small JSON-ready dicts; `window/server.py` serves them and
the page on 127.0.0.1; `window/static/` is the page. The Streamlit dashboard stays and is started on demand.

**Tech Stack:** Python standard library server, pandas (already used), plain HTML, CSS and JavaScript.

**Spec:** `docs/superpowers/specs/2026-12-30-minimal-app-design.md`. Executed in one session, task by task.

## Global Constraints

- No new dependency, no build step, nothing loaded from the internet. Listens on 127.0.0.1 only.
- Ports: app 8502, dashboard 8501; with `--demo` 8512 and 8511, so demo and real data never share a window.
- Text contrast at least 4.5:1; distracting time is `#ff6a5e` and always also written as text.

## Review Focus

- Laptop and phone used at once: the line shows distracting, the total counts both (task 1).
- The collector died with a session still open: "resting", not the old app (task 1).
- Rounded receipt rows still add up to the total (task 1).
- An upload cut off half way is not sent as a complete file (task 2).
- Another website calling the server, by Origin or by a rebound Host name (task 2).

### Task 1: numbers (`window/view.py`, `tests/test_window_view.py`)

- [x] `segments(df) -> [{"start", "end", "label", "distracting"}]` in epoch ms: distracting wins an overlap; the same
      app within 60 s is one segment.
- [x] `receipt(df, n=6) -> [{"label", "minutes", "distracting"}]`: top n and "other"; minutes sum to the total's.
- [x] `day_view(conn, day, now, cfg)`: total, distracting, axis (whole hour of the first activity, at least 8 h),
      segments, receipt, current app. Totals equal the phone summary's.
- [x] `week_view(conn, last, cfg)`: 7 days, totals, change in distracting time or None without a week before.

### Task 2: server (`window/server.py`, `tests/test_window_server.py`)

- [x] `make_server(port, demo, **hooks) -> ThreadingHTTPServer`; GET `/api/day?date=`, `/api/week`, `/api/later`,
      `/api/chat[?check=1]` and a fixed list of static files.
- [x] POST `/api/later/done`, `/api/chat/text`, `/api/chat/file?name=`, `/api/chat/remove`, `/api/chat/open`,
      `/api/details`; 403 on a wrong Host or Origin, 413 over 100 MB, sending refused in the demo.

### Task 3: page (`window/static/`)

- [x] The four tabs, the receipt, keyboard use, reduced motion, "not connected". Checked in a browser with demo data.

### Task 4: launch and docs

- [x] `timetrack window` runs the server; `timetrack app` starts it and opens the window; README updated.
