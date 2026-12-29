"""`timetrack send`, the dashboard's Send tab and the service's box worker."""

import asyncio
import io
import json

import pytest
from typer.testing import CliRunner

from fake_relay import FakeRelay
from timetrack import config as cfgmod
from timetrack.cli import app
from timetrack.dashboard import send as send_tab
from timetrack.relay import client as client_mod
from timetrack.relay import crypto, pairing, service

KEY = bytes(range(32))
MAILBOX = "ab" * 16


@pytest.fixture
def relay(tmp_path, monkeypatch):
    fake = FakeRelay(MAILBOX)
    monkeypatch.setattr(pairing, "RELAY_FILE", tmp_path / "relay.yaml")
    monkeypatch.setattr(cfgmod, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(client_mod, "RelayClient", lambda *a: fake)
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


def test_dashboard_send(relay):
    f = io.BytesIO(b"data")
    f.name = "x.pdf"
    assert send_tab.send([f], " note ", lambda *a: relay) == ["x.pdf (4 B)", "text"]
    assert [m.get("name") or m["text"] for m in sent(relay)] == ["x.pdf", "note"]
    with pytest.raises(ValueError, match="Choose"):
        send_tab.send([], " ", lambda *a: relay)


def _page():
    import streamlit as st

    from timetrack.dashboard import send
    send.render(st)


def test_dashboard_tab_sends_text_and_shows_errors(relay, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(send_tab.send, "__defaults__", (lambda *a: relay,))
    at = AppTest.from_function(_page).run()
    assert not at.exception
    at.text_area[0].input("hello phone")
    at.button[0].click().run()
    assert not at.exception
    assert [m["text"] for m in sent(relay)] == ["hello phone"]
    at.button[0].click().run()
    assert "Choose a file" in at.error[0].value


def test_box_notices_wake_only_the_box_worker(tmp_path):
    async def check():
        svc = service._Service(tmp_path / "t.db", cfgmod.config())
        svc.on_notice('{"t":"box","to":"phone"}')
        assert not svc.box_wake.is_set() and not svc.wake.is_set()
        svc.on_notice('{"t":"box","to":"laptop"}')
        assert svc.box_wake.is_set() and not svc.wake.is_set()
        svc.on_notice('{"t":"cmd","seq":1}')
        assert svc.wake.is_set() and svc.publish_wanted
    asyncio.run(check())
