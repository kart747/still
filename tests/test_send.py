"""`timetrack send`, the dashboard's Chat tab and the service's box worker."""

import asyncio
import io
import json

import pytest
from typer.testing import CliRunner

from fake_relay import FakeRelay
from timetrack import config as cfgmod
from timetrack import db
from timetrack.cli import app
from timetrack.dashboard import chat as chat_tab
from timetrack.relay import client as client_mod
from timetrack.relay import box, crypto, pairing, service

KEY = bytes(range(32))
MAILBOX = "ab" * 16


@pytest.fixture
def relay(tmp_path, monkeypatch):
    fake = FakeRelay(MAILBOX)
    monkeypatch.setattr(pairing, "RELAY_FILE", tmp_path / "relay.yaml")
    monkeypatch.setattr(cfgmod, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(client_mod, "RelayClient", lambda *a: fake)
    monkeypatch.setenv("TIMETRACK_DB", str(tmp_path / "cli.db"))
    pairing.save(pairing.RelayConfig("https://relay.example", MAILBOX, "T" * 43, KEY, "enroll"))
    monkeypatch.chdir(tmp_path)
    return fake


def sent(relay):
    out = []
    for t in relay.list_box("phone"):
        a = crypto.aad(MAILBOX, "box", f"phone/{t}/0")
        out.append(json.loads(crypto.open_gz(KEY, a, relay.box["phone", t, 0])))
    return out


def cli(*args):
    return CliRunner().invoke(app, ["send", *args])


def test_send_files(relay, tmp_path):
    (tmp_path / "a b.txt").write_bytes(b"hi")
    (tmp_path / "c.bin").write_bytes(b"")
    r = cli("a b.txt", "c.bin")
    assert r.exit_code == 0, r.output
    assert [(m["kind"], m["name"], m["size"]) for m in sent(relay)] == [("file", "a b.txt", 2), ("file", "c.bin", 0)]


def test_send_text_and_links(relay):
    assert cli("buy", "milk").exit_code == 0
    assert cli("https://example.com/a.png").exit_code == 0
    assert [m["text"] for m in sent(relay)] == ["buy milk", "https://example.com/a.png"]


def test_a_mistyped_file_is_not_sent_as_text(relay, tmp_path):
    (tmp_path / "real.txt").write_text("x")
    for args in (["fotp.jpg"], ["real.txt", "missing"]):
        r = cli(*args)
        assert r.exit_code == 1 and "no such file" in r.output
    assert sent(relay) == []
    assert cli("--text", "real.txt").exit_code == 0
    assert [m["text"] for m in sent(relay)] == ["real.txt"]


def test_send_when_not_paired(relay):
    pairing.RELAY_FILE.unlink()
    r = cli("hello")
    assert r.exit_code == 1 and "not paired" in r.output


def test_dashboard_chat_sends_and_ticks(relay, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    f = io.BytesIO(b"data")
    f.name = "x.pdf"
    chat_tab.send(conn, [f], " note ", lambda *a: relay)
    assert [m.get("name") or m["text"] for m in sent(relay)] == ["x.pdf", "note"]
    chat_tab.check_received(conn, lambda *a: relay)
    assert [(r["body"], r["mine"], r["received"]) for r in db.chat(conn)] == [("x.pdf", 1, 0), ("note", 1, 0)]
    relay.delete_box("phone", relay.list_box("phone")[0])            # the phone has taken the first one
    chat_tab.check_received(conn, lambda *a: relay)
    assert [r["received"] for r in db.chat(conn)] == [1, 0]


def test_a_failed_send_is_not_in_the_chat(relay, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    with pytest.raises(box.BoxError):
        chat_tab.send(conn, [], "x" * 10_001, lambda *a: relay)
    pairing.RELAY_FILE.unlink()
    with pytest.raises(ValueError, match="not paired"):
        chat_tab.send(conn, [], "hi", lambda *a: relay)
    assert db.chat(conn) == []


def test_received_things_are_in_the_chat_once(relay, tmp_path):
    conn = db.connect(tmp_path / "t.db")
    rc = pairing.load()
    box.send_stream(relay, rc, io.BytesIO(b"abc"), "p.jpg", to="laptop")
    box.send_text(relay, rc, "hello", to="laptop")
    box.receive(conn, relay, rc, {"relay": {"download_dir": str(tmp_path / "dl")}}, lambda *a: (True, ""))
    rows = db.chat(conn)
    assert [(r["kind"], r["body"], r["mine"], r["size"]) for r in rows] == [("file", "p.jpg", 0, 3), ("text", "hello", 0, None)]
    assert rows[0]["path"] == str(tmp_path / "dl" / "p.jpg")


def test_chat_keeps_the_newest_500(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    for i in range(503):
        db.add_chat(conn, f"t{i}", "text", str(i), i, mine=False)
    assert [r["body"] for r in db.chat(conn, 1000)][::499] == ["3", "502"]


def _page(db_path):
    import streamlit as st

    from timetrack import db
    from timetrack.dashboard import chat
    from timetrack.relay import client
    chat.render(st, lambda: db.connect(db_path), lambda *a: client.RelayClient(*a))


def test_chat_page_shows_text_literally_and_removes(relay, tmp_path):
    from streamlit.testing.v1 import AppTest
    path = tmp_path / "t.db"
    conn = db.connect(path)
    db.add_chat(conn, "a", "text", "**hi** <b>x</b>", 1.0, mine=True)
    db.add_chat(conn, "b", "text", "from phone", 2.0, mine=False)
    at = AppTest.from_function(_page, args=(str(path),)).run()
    assert not at.exception
    assert [t.value for t in at.text] == ["**hi** <b>x</b>"] and [c.value for c in at.code] == ["from phone"]
    assert any("you · received" in c.value for c in at.caption)      # the relay does not hold "a"
    at.button(key=f"chat_remove_{db.chat(conn)[0]['id']}").click().run()
    assert [r["body"] for r in db.chat(conn)] == ["from phone"]


def test_box_notices_wake_only_the_box_worker(tmp_path):
    async def check():
        svc = service._Service(tmp_path / "t.db", cfgmod.config())
        svc.on_notice('{"t":"box","to":"phone"}')
        assert not svc.box_wake.is_set() and not svc.wake.is_set()
        svc.on_notice('{"t":"box","to":"laptop"}')
        assert svc.box_wake.is_set() and not svc.wake.is_set()
        svc.on_notice('{"t":"up","seq":1}')
        assert svc.wake.is_set() and svc.publish_wanted
    asyncio.run(check())
