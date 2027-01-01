"""Files and text sent between the phone and the laptop, through the relay's `box`.

A transfer is parts 1..n (sealed pieces of the file) and part 0, the sealed manifest, written last.
Names and sizes come from the other device but are still treated as untrusted.
Protocol: protocol/README.md.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .. import config as cfgmod
from .. import db
from . import pairing, remote
from .client import RelayError
from .crypto import CryptoError, aad, open_blob, open_gz, seal, seal_gz

log = logging.getLogger(__name__)

PIECE = 1_000_000                       # plaintext bytes per part; sealed it stays under the relay's 1 MiB
MAX_FILE = 100 * 1024 * 1024
FRESH_MS = 120_000                      # text older than this goes to Later, not to the clipboard
NAME_MAX = 200                          # bytes; file systems allow 255, and " (2)" may be added
DONE_KEEP = 200
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)   # Windows device names
OUTDATED = "the relay needs updating: run `npx wrangler deploy` in relay/"


class BoxError(Exception):
    """Something that sending again will not fix; the message is for the user."""


@dataclass
class Received:
    kind: str                           # "file" | "text"
    name: str
    path: Path | None = None


def _aad(rc: pairing.RelayConfig, to: str, transfer: str, part: int) -> bytes:
    return aad(rc.mailbox_id, "box", f"{to}/{transfer}/{part}")


def human_size(n: int) -> str:
    if n < 1000:
        return f"{n} B"
    return f"{n / 1000:.0f} KB" if n < 1_000_000 else f"{n / 1_000_000:.1f} MB"


# ------------------------------------------------------------------ sending

def _put(client, to: str, transfer: str, part: int, blob: bytes, sleep: Callable[[float], None]) -> None:
    """Store one part; a busy relay or a short network drop is retried."""
    for wait in (2, 10, 60, None):
        try:
            client.put_box(to, transfer, part, blob)
            return
        except RelayError as e:
            if e.status == 404:
                raise BoxError(OUTDATED) from None
            if e.status == 507:
                raise BoxError("too much is already waiting for the other device") from None
            if wait is None or e.status not in (None, 429, 500, 502, 503, 504):
                raise
            sleep(wait)


def send_stream(client, rc: pairing.RelayConfig, f: BinaryIO, name: str, *, to: str = "phone",
                progress: Callable[[int], None] | None = None,
                sleep: Callable[[float], None] = time.sleep, conn: sqlite3.Connection | None = None) -> int:
    """Send an open file; returns its size. A failed send leaves nothing behind on the relay.

    With `conn` it is added to the chat history.
    """
    transfer, digest, size, part = secrets.token_hex(16), hashlib.sha256(), 0, 0
    try:
        while piece := f.read(PIECE):
            size += len(piece)
            if size > MAX_FILE:
                raise BoxError(f"{name} is over the 100 MB limit")
            part += 1
            digest.update(piece)
            _put(client, to, transfer, part, seal(rc.key, _aad(rc, to, transfer, part), piece), sleep)
            if progress:
                progress(size)
        _put_manifest(client, rc, to, transfer, {"kind": "file", "name": name, "size": size, "parts": part,
                                                 "sha256": digest.hexdigest()}, sleep)
    except BaseException:
        if part:
            try:
                client.delete_box(to, transfer)
            except RelayError:
                pass                    # it expires on the relay after 7 days
        raise
    if conn is not None:
        db.add_chat(conn, transfer, "file", name, time.time(), mine=True, size=size)
    return size


def send_file(client, rc: pairing.RelayConfig, path: Path, **kw) -> int:
    if not path.is_file():
        raise BoxError(f"{path} is not a file" + (" (zip a folder to send it)" if path.is_dir() else ""))
    if path.stat().st_size > MAX_FILE:
        raise BoxError(f"{path.name} is over the 100 MB limit")
    with open(path, "rb") as f:
        return send_stream(client, rc, f, path.name, **kw)


def send_text(client, rc: pairing.RelayConfig, text: str, *, to: str = "phone",
              sleep: Callable[[float], None] = time.sleep, conn: sqlite3.Connection | None = None) -> None:
    if not text.strip():
        raise BoxError("nothing to send")
    if len(text) > remote.TEXT_MAX:
        raise BoxError(f"text is over {remote.TEXT_MAX:,} characters: send it as a file")
    transfer = secrets.token_hex(16)
    _put_manifest(client, rc, to, transfer, {"kind": "text", "text": text}, sleep)
    if conn is not None:
        db.add_chat(conn, transfer, "text", text, time.time(), mine=True)


def check_received(conn: sqlite3.Connection, client) -> None:
    """Mark what the phone has taken: the relay no longer holds it."""
    waiting = db.chat_waiting(conn)
    if waiting:
        held = set(client.list_box("phone"))
        db.chat_received(conn, [t for t in waiting if t not in held])


def _put_manifest(client, rc: pairing.RelayConfig, to: str, transfer: str, m: dict, sleep) -> None:
    body = json.dumps({"v": 1, "sent_ms": int(time.time() * 1000)} | m).encode()
    _put(client, to, transfer, 0, seal_gz(rc.key, _aad(rc, to, transfer, 0), body), sleep)


# ------------------------------------------------------------------ receiving

def download_dir(cfg: dict) -> Path:
    """`relay.download_dir`, else `still` in the desktop's own Downloads folder."""
    own = (cfg.get("relay") or {}).get("download_dir")
    if own:
        return Path(own).expanduser()
    base = Path.home() / "Downloads"
    try:
        text = (cfgmod.CONFIG_DIR.parent / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    m = re.search(r'^XDG_DOWNLOAD_DIR="(.+)"', text, re.MULTILINE)
    if m:
        named = Path(m[1].replace("$HOME", str(Path.home())))
        if named.is_absolute():
            base = named
    return base / "still"


def safe_name(name: object) -> str:
    """A plain file name: no folders, control or Windows-forbidden characters, never hidden."""
    text = name if isinstance(name, str) else ""
    text = re.split(r"[/\\]", text)[-1]
    text = "".join("_" if c in '<>:"|?*' else c for c in text if c.isprintable())
    text = text.strip(" .")
    if _RESERVED.fullmatch(text):
        text = "_" + text
    stem, dot, ext = text.rpartition(".")
    if not dot or len(ext.encode()) > 20:
        stem, ext = text, ""
    room = NAME_MAX - len(ext.encode()) - 1
    stem = stem.encode()[:room].decode(errors="ignore").rstrip(" .")
    return (stem + ("." + ext if ext else "")) or "file"


def _place(tmp: Path, folder: Path, name: str) -> Path:
    """Move a finished download to a free name; never replaces an existing file."""
    stem, suffix = os.path.splitext(name)
    n = 1
    while True:
        dest = folder / (name if n == 1 else f"{stem} ({n}){suffix}")
        try:
            os.close(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            n += 1
            continue
        try:
            os.replace(tmp, dest)
        except OSError:
            dest.unlink(missing_ok=True)
            raise
        return dest


class _Unreadable(Exception):
    """The transfer can never be received: wrong key, damaged or malformed."""


def _manifest(rc: pairing.RelayConfig, transfer: str, blob: bytes | None) -> dict:
    try:
        m = json.loads(open_gz(rc.key, _aad(rc, "laptop", transfer, 0), blob or b""))
    except (CryptoError, ValueError):
        raise _Unreadable("manifest") from None
    if not isinstance(m, dict) or type(m.get("sent_ms")) is not int:
        raise _Unreadable("manifest")
    if m.get("kind") == "text":
        text = m.get("text")
        if isinstance(text, str) and text.strip() and len(text) <= remote.TEXT_MAX:
            return m
    elif m.get("kind") == "file":
        size, parts = m.get("size"), m.get("parts")
        if (type(size) is int and type(parts) is int and 0 <= size <= MAX_FILE
                and parts == -(-size // PIECE) and isinstance(m.get("sha256"), str)):
            return m
    raise _Unreadable("manifest")


def _download(client, rc: pairing.RelayConfig, transfer: str, m: dict, tmp: Path) -> None:
    """Fetch the parts into tmp, going on from what an interrupted download left there."""
    fd = os.open(tmp, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "r+b") as f:
        have = min(os.fstat(fd).st_size // PIECE, m["parts"])
        f.truncate(have * PIECE)
        f.seek(have * PIECE)
        for part in range(have + 1, m["parts"] + 1):
            blob = client.get_box("laptop", transfer, part)
            if blob is None:
                raise _Unreadable(f"part {part} is missing")
            try:
                f.write(open_blob(rc.key, _aad(rc, "laptop", transfer, part), blob))
            except CryptoError:
                raise _Unreadable(f"part {part}") from None
        f.flush()
        f.seek(0)
        if os.fstat(fd).st_size != m["size"] or hashlib.file_digest(f, "sha256").hexdigest() != m["sha256"]:
            raise _Unreadable("checksum")


def _receive_text(conn: sqlite3.Connection, m: dict, now_ms: int, run) -> None:
    if now_ms - m["sent_ms"] <= FRESH_MS:
        for argv, stdin in remote._steps({"cmd": "send", "args": {"text": m["text"]}}):
            run(argv, stdin)
        return
    # it waited: replacing the clipboard or opening a link now would come out of the blue
    db.add_later(conn, m["text"], now_ms / 1000)
    run(remote._notify("From phone (saved in Later)", m["text"].strip()[:120]), None)


def _done(conn: sqlite3.Connection) -> list[str]:
    return (db.get_meta(conn, "box_done") or "").split()


def receive(conn: sqlite3.Connection, client, rc: pairing.RelayConfig, cfg: dict,
            run: remote.Runner | None = None, now_ms: int | None = None) -> list[Received]:
    """Receive everything waiting for the laptop. A RelayError stops the round; the next one goes on."""
    run = run or remote.default_runner
    got: list[Received] = []
    with pairing.progress_lock("box.lock"):
        waiting = client.list_box("laptop")
        folder = download_dir(cfg)
        for old in folder.glob(".still-*.part"):
            if old.name[7:-5] not in waiting:
                old.unlink(missing_ok=True)         # its transfer is gone from the relay
        for transfer in waiting:
            if transfer in _done(conn):             # received before, but the delete did not get through
                client.delete_box("laptop", transfer)
                continue
            tmp = folder / f".still-{transfer}.part"
            try:
                m = _manifest(rc, transfer, client.get_box("laptop", transfer, 0))
                if m["kind"] == "file":
                    folder.mkdir(parents=True, exist_ok=True)
                    if shutil.disk_usage(folder).free < m["size"] + 50_000_000:
                        log.warning("no room for a %s file from the phone; it stays on the relay",
                                    human_size(m["size"]))
                        continue
                    _download(client, rc, transfer, m, tmp)
                    path = _place(tmp, folder, safe_name(m.get("name")))
                    item = Received("file", path.name, path)
                else:
                    item = Received("text", "")
            except _Unreadable as e:
                log.warning("a transfer from the phone could not be read (%s); dropped", e)
                tmp.unlink(missing_ok=True)
                run(remote._notify("Could not receive from phone", "It arrived damaged. Send it again."), None)
                item = None
            except OSError as e:
                log.warning("could not save a file from the phone (%s); trying again later", type(e).__name__)
                continue
            # recorded before anything visible happens, so a crash never delivers it twice
            db.set_meta(conn, "box_done", " ".join([*_done(conn), transfer][-DONE_KEEP:]))
            if item:
                db.add_chat(conn, transfer, item.kind, m["text"] if item.kind == "text" else item.name, time.time(),
                            mine=False, path=str(item.path) if item.path else None, size=m.get("size"))
            if item and item.kind == "text":
                _receive_text(conn, m, now_ms if now_ms is not None else int(time.time() * 1000), run)
            elif item:
                run(remote._notify("From phone", f"{item.name} ({human_size(m['size'])}) is in {folder}"), None)
            if item:
                got.append(item)
            client.delete_box("laptop", transfer)
    return got
