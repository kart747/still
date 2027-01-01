"""The laptop collector daemon (asyncio, event driven).

Inputs:
  * the desktop's focused window (app_id + title), auto-reconnecting; one backend per kind of
    desktop, see platforms.py
  * swayidle (ext-idle-notify): idle/resume, plus logind lock/unlock and sleep/wake. Where it does
    not work (X11, GNOME, Windows) the idle time is polled and logind or Windows asked for the lock
  * optional lock poll command (DMS: `dms ipc call lock isLocked`)
  * playerctl, consulted only when idle fires, so a playing video in the
    focused app counts as active
  * a 5 s tick that flushes the open session and detects suspend by comparing
    wall-clock time with a clock that stops during suspend
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import shutil
import signal
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from .. import actions, db, platforms
from .. import config as cfgmod
from ..categories import Categorizer
from ..locks import Running
from ..sites import extract_site, is_short_form, label_for, should_redact
from .dnd import FocusDnd
from .focus import Focus
from .nudges import Current, Nudger
from .tracker import Tracker

log = logging.getLogger("timetrack.collector")

TICK = 5.0
SUSPEND_GAP = 30.0
MEDIA_POLL = 15.0
LIMIT_CHECK = 300.0
IDLE_POLL = 2.0


def focus_events(kind: str) -> AsyncIterator[Focus | None]:
    """The backend for one of platforms.KINDS."""
    if kind == "niri":
        from .niri import events
    elif kind == "wlr":
        from .wlr import events
    elif kind == "kde":
        from .dbus import kde_events as events
    elif kind == "gnome":
        from .dbus import gnome_events as events
    elif kind == "x11":
        from .x11 import events
    else:
        from .win import events
    return events()


def idle_source(kind: str) -> Callable:
    """Returns the seconds since the last input (GNOME's has to be awaited)."""
    if kind == "gnome":
        from .dbus import GnomeIdle
        return GnomeIdle()
    if kind == "windows":
        from ..windows import idle_seconds
        return idle_seconds
    from .x11 import display
    return lambda: display().idle_seconds()


class DbSink:
    """Fills in site/category/score, then writes to SQLite."""

    def __init__(self, conn, categorizer: Categorizer, cfg: dict):
        self.conn, self.categorizer, self.cfg = conn, categorizer, cfg

    def insert(self, s: db.Session) -> int:
        if not s.afk:
            s.site = extract_site(s.app_id, s.title, self.cfg)
            s.category, s.score = self.categorizer.classify(s.device, s.app_id, s.title, s.site, self.cfg)
        log.debug("session %s %.0fs %s | %s", "afk" if s.afk else "", s.duration, s.app_id, s.title)
        return db.insert_session(self.conn, s)

    def update_end(self, row_id: int, end_ts: float, open_: bool) -> None:
        db.update_session_end(self.conn, row_id, end_ts, open_)


def player_matches(player: str, app_id: str) -> bool:
    """playerctl names look like 'firefox.instance_1_74', 'spotify', 'mpv'."""
    p = player.split(".")[0].lower()
    a = app_id.lower()
    return bool(p) and (p in a or a.rsplit(".", 1)[-1] in p)


def _meta_float(conn, key: str) -> float | None:
    try:
        return float(db.get_meta(conn, key) or "")
    except ValueError:
        return None


async def _run(*cmd: str, timeout: float = 5.0) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return ""
    return out.decode(errors="replace")


class Collector:
    def __init__(self, conn, cfg: dict | None = None):
        self.cfg = cfg or cfgmod.config()
        c = self.cfg["collector"]
        self.afk_timeout = float(c["afk_timeout"])
        self.media_active = bool(c.get("media_counts_as_active", True))
        self.lock_cmd = c.get("lock_poll_command") or ""
        self.lock_interval = float(c.get("lock_poll_interval", 10))
        self.conn = conn
        self.desktop: str | None = None
        self._input: asyncio.Task | None = None
        self.tracker = Tracker(DbSink(conn, Categorizer(), self.cfg),
                               min_session=float(c["min_session_seconds"]),
                               flush_interval=float(c["flush_interval"]))
        self._watching: asyncio.Task | None = None
        self._stop = asyncio.Event()
        n = self.cfg.get("nudges", {})
        dt = n.get("downtime", [23, 6])
        self.nudger = Nudger(self._notify, short_form_minutes=float(n.get("short_form_minutes", 5)),
                             break_after_minutes=float(n.get("break_after_minutes", 90)),
                             downtime=tuple(dt) if dt else None)
        self.recap_hour = n.get("recap_hour", 22)
        self.nudges_on = bool(n.get("enabled", True)) and actions.can_notify()
        focus_cfg = self.cfg.get("focus") or {}
        self.dnd = FocusDnd(conn, enabled=bool(focus_cfg.get("laptop_dnd", True)) and bool(shutil.which("noctalia")))
        self.nudger.dnd_held = lambda: self.dnd.held
        self._classified: dict = {}
        self._last_limit_check = 0.0

    # ---- nudges -----------------------------------------------------------
    def _notify(self, title: str, body: str, urgent: bool = False) -> None:
        log.info("nudge: %s — %s", title, body)
        argv = actions.notification(title, body, urgent)
        if argv[0] == "windows":
            asyncio.get_running_loop().run_in_executor(None, actions.run, argv)
        else:
            asyncio.get_running_loop().create_task(_run(*argv))

    def _current(self) -> Current | None:
        cur = self.tracker.cur
        if cur is None:
            return None
        k = cur.key
        if k not in self._classified:
            site = extract_site(k.app_id, k.title, self.cfg)
            _, score = self.tracker.sink.categorizer.classify("laptop", k.app_id, k.title, site, self.cfg)
            self._classified = {k: Current(label_for("laptop", k.app_id, k.title, site, self.cfg), score,
                                           k.afk, is_short_form(site, k.title))}
        return self._classified[k]

    def _nudge_tick(self, now: float) -> None:
        if not self.nudges_on:
            return
        self.nudger.set_chill(now, _meta_float(self.conn, "chill_until") or 0.0)
        hour = time.localtime(now).tm_hour
        if not self.nudger.chilling:
            self.nudger.set_focus(now, _meta_float(self.conn, "focus_until"), _meta_float(self.conn, "focus_started"))
            self.nudger.tick(now, self._current(), hour)
            self._maybe_recap(now, hour)
        if now - self._last_limit_check >= LIMIT_CHECK:
            self._last_limit_check = now
            from ..insights import data
            from ..insights.engine import limit_usage
            day = data.today(self.cfg)
            df = data.load(self.conn, *data.day_bounds(day, self.cfg), cfg=self.cfg)
            self.nudger.check_limits(day, limit_usage(df, self.cfg))

    # ---- focused window --------------------------------------------------
    def _seen(self, f: Focus | None) -> Focus | None:
        if f and should_redact(f.app_id, f.title, self.cfg):
            return Focus(f.app_id, "[redacted]")
        return f

    async def focus_loop(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                kind = platforms.detect(self.cfg["collector"].get("desktop", "auto"))
                if kind is None:
                    raise ConnectionError("no supported desktop found")
                await self._use_desktop(kind)
                async with contextlib.aclosing(focus_events(kind)) as events:
                    async for focus in events:
                        backoff = 1.0
                        self.tracker.set_focus(time.time(), self._seen(focus))
                raise ConnectionError("no more events")
            except Exception as e:                               # noqa: BLE001 (tracking must go on)
                log.warning("%s: %s; reconnecting in %.0fs", self.desktop or "desktop", e, backoff)
                self.tracker.set_focus(time.time(), None)
                try:
                    await asyncio.wait_for(self._stop.wait(), backoff)
                except TimeoutError:
                    pass
                backoff = min(backoff * 2, 30.0)

    async def _use_desktop(self, kind: str) -> None:
        """Start the idle and lock watchers that work on this desktop; they outlive a reconnect."""
        if kind == self.desktop:
            return
        log.info("desktop: %s", kind)
        await self._stop_input()
        self.desktop = self.tracker.source = kind
        self._cancel_watch()
        self.tracker.set_idle(time.time(), False)                # the old watcher can't say "resume" any more
        loops = ([self.swayidle_loop()] if kind in platforms.SWAYIDLE_KINDS else
                 [self.idle_poll_loop(kind), self.win_lock_loop() if kind == "windows" else self.logind_loop()])
        self._input = asyncio.gather(*loops)

    async def _stop_input(self) -> None:
        if self._input:
            self._input.cancel()
            await asyncio.gather(self._input, return_exceptions=True)
            self._input = None

    def _maybe_recap(self, now: float, hour: int) -> None:
        """Once a day at recap_hour: score, top distraction and short-form so far."""
        if self.recap_hour is None or hour != int(self.recap_hour):
            return
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if db.get_meta(self.conn, "recap_sent") == today:
            return
        db.set_meta(self.conn, "recap_sent", today)
        from ..insights import data, metrics
        from ..insights.engine import short_form
        from ..insights.metrics import fmt_dur
        df = data.load(self.conn, *data.day_bounds(data.today(self.cfg), self.cfg), cfg=self.cfg)
        if df.empty:
            return
        t = metrics.totals(df)
        dis = metrics.top(df[df["score"] < 0], "label", n=1)
        worst = f" Top distraction: {dis.iloc[0]['label']} {fmt_dur(dis.iloc[0]['dur'])}." if not dis.empty else ""
        sf = short_form(df)["dur"].sum()
        self._notify("Today so far", f"Score {t['score']:.0f}/100 · productive {fmt_dur(t['productive'])} · "
                     f"distracting {fmt_dur(t['distracting'])}.{worst} Shorts/Reels: {fmt_dur(sf)}.")

    # ---- idle / lock / sleep -------------------------------------------
    async def _media_playing(self) -> bool:
        if not self.media_active or not self.tracker.focus:
            return False
        if self.desktop == "windows":
            from ..windows import video_playing
            return video_playing()
        if not shutil.which("playerctl"):
            return False
        out = await _run("playerctl", "-a", "metadata", "--format", "{{playerName}}\t{{status}}")
        app = self.tracker.focus.app_id
        return any(status == "Playing" and player_matches(player, app)
                   for player, _, status in (ln.partition("\t") for ln in out.splitlines()))

    async def _watch_media(self) -> None:
        """Idle fired while media plays: stay active until playback stops."""
        while await self._media_playing():
            await asyncio.sleep(MEDIA_POLL)
        log.info("media stopped while idle -> afk")
        self.tracker.set_idle(time.time(), True)

    def _cancel_watch(self) -> None:
        if self._watching:
            self._watching.cancel()
            self._watching = None

    async def on_input(self, word: str) -> None:
        """idle, resume, lock, unlock, sleep or wake, from whichever watcher runs here."""
        now = time.time()
        if word == "idle":
            if await self._media_playing():
                log.info("idle, but focused app is playing media -> still active")
                self._cancel_watch()
                self._watching = asyncio.create_task(self._watch_media())
            else:
                self.tracker.set_idle(now - self.afk_timeout, True)
        elif word == "resume":
            self._cancel_watch()
            self.tracker.set_idle(now, False)
        elif word == "lock":
            self.tracker.set_locked(now, True)
        elif word == "unlock":
            self.tracker.set_locked(now, False)
        elif word == "sleep":
            self._cancel_watch()
            self.tracker.suspend(now)
            self.tracker.flush(now)
        elif word == "wake":
            self.tracker.wake(now)
        log.info("input: %s", word)

    async def swayidle_loop(self) -> None:
        if not shutil.which("swayidle"):
            log.error("swayidle not installed: AFK detection disabled (install the swayidle package)")
            return
        t = int(self.afk_timeout)
        cmd = ["swayidle", "-w", "timeout", str(t), "echo idle", "resume", "echo resume",
               "before-sleep", "echo sleep", "after-resume", "echo wake",
               "lock", "echo lock", "unlock", "echo unlock"]
        while not self._stop.is_set():
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                while line := await proc.stdout.readline():
                    await self.on_input(line.decode().strip())
            finally:
                if proc.returncode is None:
                    proc.terminate()
                    await proc.wait()
            log.warning("swayidle exited (%s); restarting in 5s", proc.returncode)
            await asyncio.sleep(5)

    async def idle_poll_loop(self, kind: str) -> None:
        source, idle, warned = idle_source(kind), False, False
        while True:
            try:
                seconds = source()
                if inspect.isawaitable(seconds):
                    seconds = await seconds
            except Exception as e:                               # noqa: BLE001
                if not warned:
                    log.error("idle time: %s; AFK detection is off until it answers", e)
                warned, seconds = True, 0.0
            else:
                warned = False
            if (seconds >= self.afk_timeout) != idle:
                idle = not idle
                await self.on_input("idle" if idle else "resume")
            await asyncio.sleep(IDLE_POLL)

    async def logind_loop(self) -> None:
        from .dbus import logind_events
        while True:
            try:
                await logind_events(self.on_input)
            except Exception as e:                               # noqa: BLE001
                log.warning("logind: %s; lock and sleep are not seen; trying again in 60s", e)
            await asyncio.sleep(60)

    async def win_lock_loop(self) -> None:
        from ..windows import is_locked
        while True:
            locked = is_locked()
            if locked is not None and locked != self.tracker.locked:
                await self.on_input("lock" if locked else "unlock")
            await asyncio.sleep(IDLE_POLL)

    async def lock_poll_loop(self) -> None:
        if not self.lock_cmd or not shutil.which(self.lock_cmd.split()[0]):
            return
        while not self._stop.is_set():
            out = (await _run(*self.lock_cmd.split())).strip().lower()
            if out in ("true", "false"):
                locked = out == "true"
                if locked != self.tracker.locked:
                    log.info("lock poll: locked=%s", locked)
                    self.tracker.set_locked(time.time(), locked)
            await asyncio.sleep(self.lock_interval)

    # ---- tick: flush + suspend detection --------------------------------
    async def tick_loop(self) -> None:
        last_wall, last_mono = time.time(), platforms.awake_clock()
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), TICK)
            except TimeoutError:
                pass
            wall, mono = time.time(), platforms.awake_clock()
            gap = (wall - last_wall) - (mono - last_mono)
            if gap > SUSPEND_GAP and not self.tracker.suspended and self.tracker.last_wake < last_wall:
                log.info("clock jumped %.0fs (suspend) -> not counting that time", gap)
                self.tracker.suspend(last_wall)
                self.tracker.wake(wall)
            if self.tracker.tick(wall):
                db.set_meta(self.conn, "heartbeat", str(wall))
            try:
                self._nudge_tick(wall)
            except Exception:                       # a nudge bug must never stop tracking
                log.exception("nudge tick failed")
            try:
                until = _meta_float(self.conn, "focus_until")
                self.dnd.sync(wall, until is not None and until > wall)
            except Exception:
                log.exception("Do Not Disturb sync failed")
            last_wall, last_mono = wall, mono

    # ---- main -----------------------------------------------------------
    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            if platforms.WINDOWS:                                # asyncio has no signal handlers there
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(self._stop.set))
            else:
                loop.add_signal_handler(sig, self._stop.set)
        tasks = [asyncio.create_task(c) for c in
                 (self.focus_loop(), self.lock_poll_loop(), self.tick_loop())]
        await self._stop.wait()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._stop_input()
        self.tracker.close(time.time())
        log.info("stopped")


def main(db_file=None) -> None:
    file = Path(db_file or cfgmod.db_path())
    running = Running(file.parent, f"{file.stem}-collector")
    if not running.claim():
        raise SystemExit("the collector is already running")
    conn = db.connect(file)
    n = db.close_dangling(conn)
    if n:
        log.info("closed %d dangling session(s) from a previous run", n)
    asyncio.run(Collector(conn).run())
