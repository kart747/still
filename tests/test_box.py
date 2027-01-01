"""Files and text between the devices through the relay's box."""

import hashlib
import io
import json
import time

import pytest

from fake_relay import FakeRelay
from timetrack import config as cfgmod
from timetrack import db
from timetrack.relay import box, crypto, pairing
from timetrack.relay.client import RelayError

KEY = bytes(range(32))
MAILBOX = "ab" * 16
RC = pairing.RelayConfig("https://relay.example", MAILBOX, "T" * 43, KEY, "enroll")


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod, "DATA_DIR", tmp_path / "data")

    class W:
        relay = FakeRelay(MAILBOX)
        conn = db.connect(tmp_path / "t.db")
        folder = tmp_path / "dl"
        ran: list = []

        def run(self, argv, stdin=None):
            self.ran.append((argv, stdin))
            return True, ""

        def receive(self, **kw):
            return box.receive(self.conn, self.relay, RC, {"relay": {"download_dir": str(self.folder)}}, self.run, **kw)

        def send(self, data: bytes, name="photo.jpg", **kw):
            return box.send_stream(self.relay, RC, io.BytesIO(data), name, to="laptop", sleep=lambda s: None, **kw)

        def files(self):
            return sorted(p.name for p in self.folder.iterdir())

    w = W()
    w.ran = []
    return w


def put_manifest(relay, m, transfer="c" * 32):
    a = crypto.aad(MAILBOX, "box", f"laptop/{transfer}/0")
    relay.put_box("laptop", transfer, 0, crypto.seal_gz(KEY, a, json.dumps(m).encode()))


@pytest.mark.parametrize("size", [0, 1, box.PIECE, box.PIECE * 2 + 5])
def test_file_round_trip(world, size):
    data = (bytes(range(256)) * (size // 256 + 1))[:size]
    assert world.send(data) == size
    assert all(len(b) <= 1_048_576 for b in world.relay.box.values())
    [got] = world.receive()
    assert got.path.read_bytes() == data
    assert world.files() == ["photo.jpg"]
    assert world.relay.box == {}
    assert "photo.jpg" in world.ran[-1][0][-1]


def test_existing_files_are_never_replaced(world):
    for text in (b"one", b"two", b"three"):
        world.send(text)
    world.receive()
    assert world.files() == ["photo (2).jpg", "photo (3).jpg", "photo.jpg"]
    assert (world.folder / "photo.jpg").read_bytes() == b"one"


@pytest.mark.parametrize(("name", "safe"), [
    ("../../.bashrc", "bashrc"), ("/etc/passwd", "passwd"), ("C:\\x\\evil.exe", "evil.exe"), ("..", "file"),
    ("", "file"), (None, "file"), ("a\nb\x00\u202egpj.txt", "abgpj.txt"), ("NUL.txt", "_NUL.txt"),
    ("what?.png", "what_.png"), ("तस्वीर 1.jpg", None), ("é" * 300 + ".jpg", "é" * 98 + ".jpg"),
])
def test_safe_name(name, safe):
    got = box.safe_name(name)
    assert "/" not in got and len(got.encode()) <= box.NAME_MAX
    if safe is not None:
        assert got == safe


def test_interrupted_download_goes_on_where_it_stopped(world):
    data = bytes(box.PIECE * 3 + 7)
    world.send(data)
    world.relay.fail_box_after = 2
    with pytest.raises(RelayError):
        world.receive()
    assert len(world.relay.box) == 5
    world.relay.fail_box_after = None
    [got] = world.receive()
    assert got.path.read_bytes() == data
    assert world.relay.box_gets == [1, 2, 3, 4]          # no part twice
    assert world.files() == ["photo.jpg"]


def test_a_transfer_is_delivered_once_when_the_delete_is_lost(world, monkeypatch):
    world.send(b"x")
    real = world.relay.delete_box
    monkeypatch.setattr(world.relay, "delete_box", lambda *a: (_ for _ in ()).throw(RelayError("gone")))
    with pytest.raises(RelayError):
        world.receive()
    monkeypatch.setattr(world.relay, "delete_box", real)
    assert world.receive() == []
    assert world.files() == ["photo.jpg"]
    assert world.relay.box == {}


def test_damaged_or_malformed_transfers_are_dropped_and_do_not_block(world):
    world.send(b"a" * 10)
    first = world.relay.list_box("laptop")[0]
    world.relay.box["laptop", first, 1] = b"\x01" + bytes(60)
    now = int(time.time() * 1000)
    put_manifest(world.relay, {"v": 1, "kind": "file", "name": "x", "size": 10**12, "parts": 10**6,
                               "sha256": "", "sent_ms": now}, "d" * 32)
    put_manifest(world.relay, {"v": 1, "kind": "file", "name": "x", "size": 0, "parts": 0,
                               "sha256": hashlib.sha256(b"no").hexdigest(), "sent_ms": now}, "e" * 32)
    put_manifest(world.relay, ["not", "a", "manifest"], "f" * 32)
    world.send(b"fine", "ok.txt")
    assert [r.name for r in world.receive()] == ["ok.txt"]
    assert world.files() == ["ok.txt"]
    assert world.relay.box == {}


def test_fresh_text_is_copied_and_links_open(world):
    box.send_text(world.relay, RC, "https://example.com", to="laptop")
    world.receive()
    assert [a[0] for a, _ in world.ran] == ["wl-copy", "notify-send", "xdg-open"]
    assert world.ran[0][1] == "https://example.com"


def test_text_that_waited_goes_to_later(world):
    box.send_text(world.relay, RC, "https://example.com", to="laptop")
    world.receive(now_ms=int(time.time() * 1000) + 3_600_000)
    assert [a[0] for a, _ in world.ran] == ["notify-send"]
    assert [r["text"] for r in db.later_waiting(world.conn)] == ["https://example.com"]


def test_send_limits(world, tmp_path, monkeypatch):
    monkeypatch.setattr(box, "MAX_FILE", 5)
    with pytest.raises(box.BoxError, match="100 MB"):
        world.send(b"123456")
    with pytest.raises(box.BoxError, match="zip"):
        box.send_file(world.relay, RC, tmp_path)
    for text in ("  ", "x" * 10_001):
        with pytest.raises(box.BoxError):
            box.send_text(world.relay, RC, text)
    assert world.relay.box == {}


@pytest.mark.parametrize(("status", "error"), [(404, box.BoxError), (507, box.BoxError), (401, RelayError)])
def test_send_errors_that_waiting_cannot_fix(world, monkeypatch, status, error):
    def refuse(*a):
        raise RelayError("no", status)
    monkeypatch.setattr(world.relay, "put_box", refuse)
    with pytest.raises(error):
        world.send(b"x")


def test_a_busy_relay_is_retried_and_a_dead_one_leaves_nothing(world, monkeypatch):
    real, calls = world.relay.put_box, []

    def busy(*a):
        calls.append(a)
        if len(calls) == 1:
            raise RelayError("busy", 429)
        real(*a)
    monkeypatch.setattr(world.relay, "put_box", busy)
    world.send(b"x")
    assert len(world.relay.list_box("laptop")) == 1
    monkeypatch.setattr(world.relay, "put_box", real)
    before = dict(world.relay.box)
    world.relay.fail_box_after = 1
    with pytest.raises(RelayError):
        world.send(bytes(box.PIECE + 1))
    assert world.relay.box == before


def test_download_dir_follows_the_desktop_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(cfgmod, "CONFIG_DIR", tmp_path / "timetrack")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert box.download_dir({}) == tmp_path / "Downloads" / "still"
    (tmp_path / "user-dirs.dirs").write_text('# x\nXDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n', encoding="utf-8")
    assert box.download_dir({}) == tmp_path / "Téléchargements" / "still"
    assert box.download_dir({"relay": {"download_dir": "~/in"}}) == tmp_path / "in"
