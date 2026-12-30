"""What the app window shows, as plain dicts: one day (line + receipt) and the last seven days.

Times are epoch milliseconds. Totals follow the phone summary: laptop and phone time are added.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import pandas as pd

from .. import sites
from ..insights import data
from ..relay import snapshot

JOIN_S = 60                 # the same app again within this is one stretch on the line
AXIS_MIN_S = 8 * 3600
LIVE_S = 120                # the collector writes the open session every 30 s; older than this, it is not running


def _ms(ts: float) -> int:
    return round(ts * 1000)


def segments(df: pd.DataFrame) -> list[dict]:
    """The day as stretches that never overlap. Where devices overlap, the distracting one is shown."""
    rows = [(r.start_ts, r.end_ts, str(r.label), r.score < 0) for r in df.itertuples()]
    edges = sorted({t for r in rows for t in r[:2]})
    rows.sort()
    out: list[dict] = []
    active: list[tuple] = []
    i = 0
    for a, b in zip(edges, edges[1:]):
        while i < len(rows) and rows[i][0] <= a:
            active.append(rows[i])
            i += 1
        active = [r for r in active if r[1] > a]
        if not active:
            continue
        _, _, label, bad = max(active, key=lambda r: (r[3], r[0]))
        last = out[-1] if out else None
        if last and (last["label"], last["distracting"]) == (label, bad) and a - last["end"] <= JOIN_S:
            last["end"] = b
        else:
            out.append({"start": a, "end": b, "label": label, "distracting": bad})
    return [{**s, "start": _ms(s["start"]), "end": _ms(s["end"])} for s in out]


def receipt(df: pd.DataFrame, n: int = 6) -> list[dict]:
    """The top n apps and "other", in whole minutes that add up to the total's whole minutes."""
    if df.empty:
        return []
    g = pd.DataFrame({"s": df.groupby("label")["dur"].sum(),
                      "bad": df[df["score"] < 0].groupby("label")["dur"].sum()}).fillna(0.0)
    g = g.sort_values("s", ascending=False)
    rows = [(str(r.Index), float(r.s), bool(r.bad > r.s / 2)) for r in g.head(n).itertuples()]
    if len(g) > n:
        rows.append(("other", float(g["s"].iloc[n:].sum()), False))
    minutes = [int(s // 60) for _, s, _ in rows]
    spare = round(df["dur"].sum()) // 60 - sum(minutes)
    for i in sorted(range(len(rows)), key=lambda i: -(rows[i][1] % 60))[:spare]:
        minutes[i] += 1
    return [{"label": label, "minutes": m, "distracting": bad} for (label, _, bad), m in zip(rows, minutes)]


def current(conn: sqlite3.Connection, now: float, cfg: dict) -> str | None:
    r = conn.execute("SELECT * FROM sessions WHERE open = 1 AND device = 'laptop' ORDER BY start_ts DESC LIMIT 1").fetchone()
    if r is None or r["afk"] or now - r["end_ts"] > LIVE_S:
        return None
    return sites.label_for("laptop", r["app_id"], r["title"], r["site"], cfg)


def day_view(conn: sqlite3.Connection, day: date, now: float, cfg: dict) -> dict:
    start, end = data.day_bounds(day, cfg)
    df = data.load(conn, start, end, cfg=cfg)
    first = datetime.fromtimestamp(df["start_ts"].min() if len(df) else min(max(now, start.timestamp()), end.timestamp() - 1),
                                   data.local_tz()).replace(minute=0, second=0, microsecond=0).timestamp()
    last = min(now, end.timestamp()) if now < end.timestamp() else (df["end_ts"].max() if len(df) else first)
    return {
        "date": day.isoformat(),
        "total_s": round(float(df["dur"].sum())),
        "distracting_s": round(float(df.loc[df["score"] < 0, "dur"].sum())),
        "axis_start": _ms(first),
        "axis_end": _ms(max(last, first + AXIS_MIN_S)),
        "segments": segments(df),
        "receipt": receipt(df),
        "now": current(conn, now, cfg),
    }


def week_view(conn: sqlite3.Connection, last: date, cfg: dict) -> dict:
    daily = snapshot._daily(conn, last - timedelta(days=13), last, cfg)
    before, days = daily[:7], daily[7:]
    bad, bad_before = (sum(d["distracting_s"] for d in part) for part in (days, before))
    return {
        "days": [{k: d[k] for k in ("date", "total_s", "distracting_s")} for d in days],
        "total_s": sum(d["total_s"] for d in days),
        "distracting_s": bad,
        "change": (bad - bad_before) / bad_before if bad_before else None,
    }
