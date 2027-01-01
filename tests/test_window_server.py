"""The app window's server: who may call it, what it changes, and what it refuses."""

import http.client
import json
import threading
import time

import pytest

from fake_relay import FakeRelay
from timetrack import config as cfgmod
from timetrack import actions, db
from timetrack.relay import box, pairing, remote
from timetrack.window.server import FILES, make_server

MAILBOX = "ab" * 16


class Web:
    def __init__(self, server, relay, conn):
        self.port, self.relay, self.conn = server.server_address[1], relay, conn
        self.server = server

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body, headers)
            r = c.getresponse()
            raw = r.read()
            return r.status, json.loads(raw) if r.headers["Content-Type"] == "application/json" else raw
        finally:
            c.close()

    def get(self, path, **headers):
        return self.ask("GET", path, **headers)

    def post(self, path, value=None, raw=None, **headers):
        body = raw if raw is not None else json.dumps(value or {}).encode()
        return self.ask("POST", path, body, **{"Origin": f"http://127.0.0.1:{self.port}", **headers})


def serve(tmp_path, monkeypatch, demo=False):
    relay = FakeRelay(MAILBOX)
    monkeypatch.setattr(pairing, "RELAY_FILE", tmp_path / "relay.yaml")
    monkeypatch.setenv("TIMETRACK_DB", str(tmp_path / "w.db"))
    monkeypatch.setattr(cfgmod, "db_path", lambda demo=False: tmp_path / "w.db")
    pairing.save(pairing.RelayConfig("https://relay.example", MAILBOX, "T" * 43, bytes(range(32)), "enroll"))
    server = make_server(0, demo, lambda *a: relay)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return Web(server, relay, db.connect(tmp_path / "w.db"))


@pytest.fixture
def web(tmp_path, monkeypatch):
    w = serve(tmp_path, monkeypatch)
    yield w
    w.server.shutdown()
    w.server.server_close()


def test_serves_the_page_and_nothing_else_from_disk(web):
    for path, (file, _) in FILES.items():
        assert web.get(path) == (200, file.read_bytes())
    for path in ("/server.py", "/../server.py", "/static/app.js", "/api/nope"):
        assert web.get(path)[0] == 404


def test_a_day_and_the_week(web):
    now = time.time()
    db.insert_session(web.conn, db.Session(now - 60, now, "laptop", "code", score=2, open=True))
    status, day = web.get("/api/day")
    assert status == 200 and day["now"] == "VS Code" and not day["demo"] and day["total_s"] in (59, 60)
    assert web.get("/api/day?date=2020-01-01")[1]["total_s"] == 0
    assert web.get("/api/day?date=x")[0] == 400
    assert len(web.get("/api/week")[1]["days"]) == 7


def test_a_rebound_host_name_is_refused(web):
    assert web.get("/api/day", Host=f"evil.example:{web.port}")[0] == 403
    assert web.get("/api/day", Host=f"localhost:{web.port}")[0] == 200


def test_changes_only_from_this_page(web):
    item = db.add_later(web.conn, "read this", 1.0)
    for origin in ("http://evil.example", "null", f"https://127.0.0.1:{web.port}"):
        assert web.post("/api/later/done", {"id": item}, Origin=origin)[0] == 403
    assert web.ask("POST", "/api/later/done", b"{}")[0] == 403           # no Origin at all
    assert db.later_count(web.conn) == 1
    assert web.post("/api/later/done", {"id": item})[0] == 200
    assert db.later_count(web.conn) == 0


def test_only_plain_web_links_are_links(web):
    for text in ("https://example.com/a", "javascript:alert(1)", "see https://example.com"):
        db.add_later(web.conn, text, 1.0)
    assert {i["text"]: i["link"] for i in web.get("/api/later")[1]} == {
        "https://example.com/a": "https://example.com/a", "javascript:alert(1)": None, "see https://example.com": None}


def test_chat_sends_ticks_and_removes(web):
    assert web.post("/api/chat/text", {"text": " hi "}) == (200, {"ok": True})
    assert web.post("/api/chat/file?name=a%20b.txt", raw=b"data")[0] == 200
    items = web.get("/api/chat?check=1")[1]["items"]
    assert [(i["kind"], i["body"], i["received"]) for i in items] == [("text", "hi", False), ("file", "a b.txt", False)]
    web.relay.delete_box("phone", web.relay.list_box("phone")[0])
    assert [i["received"] for i in web.get("/api/chat?check=1")[1]["items"]] == [True, False]
    web.post("/api/chat/remove", {"id": items[0]["id"]})
    assert [i["body"] for i in web.get("/api/chat")[1]["items"]] == ["a b.txt"]


def test_what_cannot_be_sent(web):
    assert web.post("/api/chat/text", {"text": "  "})[0] == 400
    assert web.post("/api/chat/text", {"text": "x" * 10_001})[0] == 400
    assert web.post("/api/chat/text", raw=b"[1]")[0] == 400
    assert web.post("/api/chat/text", raw=b"{")[0] == 400
    assert web.post("/api/chat/file", raw=b"x")[0] == 400
    assert web.post("/api/chat/file?name=big", raw=b"", **{"Content-Length": str(box.MAX_FILE + 1)})[0] == 413
    pairing.RELAY_FILE.unlink()
    status, answer = web.post("/api/chat/text", {"text": "hi"})
    assert status == 400 and "not paired" in answer["error"]
    assert db.chat(web.conn) == []


def test_an_upload_cut_off_half_way_is_not_sent(web):
    c = http.client.HTTPConnection("127.0.0.1", web.port, timeout=10)
    c.putrequest("POST", "/api/chat/file?name=a.bin")
    c.putheader("Origin", f"http://127.0.0.1:{web.port}")
    c.putheader("Content-Length", "1000")
    c.endheaders(b"only this")
    c.sock.shutdown(1)
    assert c.getresponse().status == 400
    c.close()
    assert web.relay.list_box("phone") == [] and db.chat(web.conn) == []


def test_opens_only_received_files_by_id(web, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(remote, "default_runner", lambda argv, stdin=None: ran.append(argv) or (True, ""))
    f = tmp_path / "p.jpg"
    f.write_bytes(b"x")
    db.add_chat(web.conn, "a", "file", "p.jpg", 1.0, mine=False, path=str(f), size=1)
    db.add_chat(web.conn, "b", "file", "gone.jpg", 2.0, mine=False, path=str(tmp_path / "gone"), size=1)
    a, b = db.chat(web.conn)
    assert [i["can_open"] for i in web.get("/api/chat")[1]["items"]] == [True, False]
    assert web.post("/api/chat/open", {"id": a["id"], "path": "/etc/passwd"})[0] == 200
    assert web.post("/api/chat/open", {"id": b["id"]})[0] == 404
    assert web.post("/api/chat/open", {"id": "1"})[0] == 400
    assert ran == [actions.opening(str(f))]


def test_the_demo_cannot_send(tmp_path, monkeypatch):
    web = serve(tmp_path, monkeypatch, demo=True)
    try:
        assert web.post("/api/chat/text", {"text": "hi"})[0] == 403
        assert web.post("/api/chat/file?name=a", raw=b"x")[0] == 403
        assert web.get("/api/chat")[1] == {"demo": True, "items": []}
        assert web.post("/api/sort", {})[0] == 403
        assert web.get("/api/details")[1]["can_sort"] is False
        assert web.relay.list_box("phone") == []
    finally:
        web.server.shutdown()
        web.server.server_close()


def test_a_focus_session_starts_and_stops(web):
    assert web.get("/api/focus")[1]["session"] is None
    for bad in (4, 181, "25", True, None):
        assert web.post("/api/focus/start", {"minutes": bad})[0] == 400
    assert web.post("/api/focus/start", {"minutes": 25})[0] == 200
    s = web.get("/api/focus")[1]["session"]
    assert s["active"] and s["until"] - s["started"] == 25 * 60_000
    assert db.get_meta(web.conn, "focus_source") == "laptop"
    assert web.post("/api/focus/stop")[0] == 200
    f = web.get("/api/focus")[1]
    assert not f["session"]["active"] and len(f["deep"]) == 7


def test_sorting_an_app_applies_to_the_past_and_only_to_listed_ones(web, tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod, "CONFIG_DIR", tmp_path / "cfg")
    cfgmod.reload()
    try:
        now = time.time()
        db.insert_session(web.conn, db.Session(now - 600, now, "laptop", "odd.app(1)", category="Uncategorized", score=0))
        u = web.get("/api/details")[1]["unsorted"]
        assert [(i["field"], i["key"]) for i in u] == [("app", "odd.app(1)")]
        ask = {"field": "app", "key": "odd.app(1)", "device": "laptop", "category": "Learning"}
        assert web.post("/api/sort", {**ask, "category": "Nope"})[0] == 400
        assert web.post("/api/sort", {**ask, "key": ".*"})[0] == 404
        assert web.post("/api/sort", ask)[0] == 200
        assert web.conn.execute("SELECT category FROM sessions").fetchone()[0] == "Learning"
        assert web.get("/api/details")[1]["unsorted"] == []          # not the kept answer
        assert web.post("/api/sort", ask)[0] == 404
    finally:
        monkeypatch.undo()
        cfgmod.reload()


def test_saves_for_later(web):
    assert web.post("/api/later/add", {"text": " read https://example.com \n"})[0] == 200
    for bad in ("  ", None, 5, "x" * 10_001):
        assert web.post("/api/later/add", {"text": bad})[0] == 400
    assert web.post("/api/later/add", {"text": "x"}, Origin="http://evil.example")[0] == 403
    assert [i["text"] for i in web.get("/api/later")[1]] == ["read https://example.com"]
