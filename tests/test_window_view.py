"""The numbers behind the app window: the day's line, the receipt and the week."""

from datetime import date, datetime, timedelta

import pytest

from timetrack import config as cfgmod
from timetrack import db
from timetrack.insights import data
from timetrack.relay import snapshot
from timetrack.window import view

DAY = date(2026, 12, 16)
CFG = cfgmod.config()


def at(h, m=0, s=0, day=DAY):
    return (datetime(day.year, day.month, day.day, tzinfo=data.local_tz()) + timedelta(hours=h, minutes=m, seconds=s)).timestamp()


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def add(conn, start, end, app="code", score=2, device="laptop", **kw):
    db.insert_session(conn, db.Session(start, end, device, app, category=kw.pop("category", "X"), score=score, **kw))


def seg(v):
    return [(round((s["start"] / 1000 - at(0)) / 60), round((s["end"] / 1000 - at(0)) / 60), s["label"], s["distracting"])
            for s in v["segments"]]


def test_segments_join_the_same_app_and_keep_real_gaps(conn):
    add(conn, at(9), at(9, 10), title="a.py")
    add(conn, at(9, 10, 30), at(9, 20), title="b.py")
    add(conn, at(9, 40), at(9, 50))
    assert seg(view.day_view(conn, DAY, at(12), CFG)) == [(540, 560, "VS Code", False), (580, 590, "VS Code", False)]


def test_distracting_wins_an_overlap_and_the_total_counts_both(conn):
    add(conn, at(9), at(10))
    add(conn, at(9, 20), at(9, 30), app="com.instagram.android", score=-2, device="phone")
    v = view.day_view(conn, DAY, at(12), CFG)
    assert seg(v) == [(540, 560, "VS Code", False), (560, 570, "Instagram", True), (570, 600, "VS Code", False)]
    assert (v["total_s"], v["distracting_s"]) == (4200, 600)


def test_totals_match_the_phone_summary(conn):
    add(conn, at(9), at(10, 7, 13))
    add(conn, at(11), at(11, 9, 41), app="com.instagram.android", score=-2, device="phone")
    v, s = view.day_view(conn, DAY, at(12), CFG), snapshot._today(conn, DAY, CFG)
    assert (v["total_s"], v["distracting_s"]) == (s["total_s"], s["distracting_s"])


def test_after_midnight_still_belongs_to_the_day_until_its_start_hour(conn):
    add(conn, at(25), at(29))              # 01:00 to 05:00; the day ends at 04:00
    v = view.day_view(conn, DAY, at(40), CFG)
    assert v["total_s"] == 3 * 3600 and v["segments"][-1]["end"] == at(28) * 1000
    assert view.day_view(conn, DAY + timedelta(days=1), at(40), CFG)["total_s"] == 3600


def test_axis_starts_on_the_hour_and_is_at_least_eight_hours(conn):
    add(conn, at(9, 25), at(9, 50))
    v = view.day_view(conn, DAY, at(10), CFG)
    assert (v["axis_start"], v["axis_end"]) == (at(9) * 1000, at(17) * 1000)
    assert view.day_view(conn, DAY, at(20, 30), CFG)["axis_end"] == at(20, 30) * 1000


def test_receipt_minutes_add_up_to_the_total(conn):
    t = at(9)
    for i in range(9):
        add(conn, t, t + 100 + i * 37, app=f"app{i}", score=-1 if i == 8 else 0)
        t += 1000
    v = view.day_view(conn, DAY, at(20), CFG)
    assert len(v["receipt"]) == 7 and v["receipt"][-1]["label"] == "other"
    assert sum(r["minutes"] for r in v["receipt"]) == v["total_s"] // 60
    assert [r["distracting"] for r in v["receipt"]] == [True] + [False] * 6


def test_nothing_recorded(conn):
    v = view.day_view(conn, DAY, at(12), CFG)
    assert (v["total_s"], v["distracting_s"], v["segments"], v["receipt"], v["now"]) == (0, 0, [], [], None)
    w = view.week_view(conn, DAY, CFG)
    assert len(w["days"]) == 7 and w["total_s"] == 0 and w["change"] is None


def test_now_is_only_a_live_session(conn):
    add(conn, at(11), at(11, 59, 50), open=True)
    assert view.day_view(conn, DAY, at(12), CFG)["now"] == "VS Code"
    assert view.day_view(conn, DAY, at(12, 10), CFG)["now"] is None        # the collector died
    conn.execute("UPDATE sessions SET afk = 1")
    assert view.day_view(conn, DAY, at(12), CFG)["now"] is None


def test_week_sums_and_change(conn):
    old = DAY - timedelta(days=8)
    add(conn, at(9, day=old), at(11, day=old), score=-2)
    add(conn, at(9), at(10), score=-2)
    add(conn, at(10), at(12))
    w = view.week_view(conn, DAY, CFG)
    assert (w["total_s"], w["distracting_s"], w["change"]) == (3 * 3600, 3600, -0.5)
    assert w["days"][-1] == {"date": "2026-12-16", "total_s": 3 * 3600, "distracting_s": 3600}


def test_recent_deep_work_goals_and_slips(conn):
    add(conn, at(9), at(10))
    add(conn, at(21), at(21, 30), app="com.instagram.android", score=-2, device="phone", category="Social/Distraction")
    r = view.recent_view(conn, DAY, CFG)
    assert r["deep"][-1] == {"date": "2026-12-16", "seconds": 3600}
    goal = next(g for g in r["goals"] if g["name"].startswith("Social"))
    assert goal["met"] == [True] * 7
    assert r["heat"][DAY.weekday()][21] == 30 and r["worst"]["hour"] in (20, 21)


def test_recent_with_nothing_recorded(conn):
    r = view.recent_view(conn, DAY, CFG)
    assert (r["goals"], r["worst"], r["unsorted"], len(r["deep"])) == ([], None, [], 7)
