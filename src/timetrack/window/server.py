"""The app window's server: the page and its numbers, on this machine only.

Any website open in a browser can send requests to 127.0.0.1, so every request must name this server as its
Host (stops DNS rebinding) and every change must come from this page's own Origin.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import config as cfgmod
from .. import db, desktop
from ..dashboard import chat, later
from ..insights import data
from ..relay import box, remote
from ..relay.client import RelayError
from . import view

log = logging.getLogger(__name__)

JSON_MAX = 256 * 1024
WEEK_TTL_S = 60             # two weeks of sessions take about a second to read
STATIC = Path(__file__).parent / "static"
SHARED = Path(__file__).parent.parent / "dashboard" / "static"
FILES = {
    "/": (STATIC / "index.html", "text/html; charset=utf-8"),
    "/app.css": (STATIC / "app.css", "text/css; charset=utf-8"),
    "/app.js": (STATIC / "app.js", "text/javascript; charset=utf-8"),
    "/regular.ttf": (SHARED / "JetBrainsMono-Regular.ttf", "font/ttf"),
    "/medium.ttf": (SHARED / "JetBrainsMono-Medium.ttf", "font/ttf"),
    "/still.png": (SHARED / "still.png", "image/png"),
}


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Upload:
    """The request body as a file. One cut off half way raises, so it is never sent as if it were whole."""

    def __init__(self, stream, size: int, name: str):
        self.stream, self.left, self.name = stream, size, name

    def read(self, n: int = -1) -> bytes:
        want = self.left if n < 0 else min(n, self.left)
        if not want:
            return b""
        piece = self.stream.read(want)
        self.left -= len(piece)
        if len(piece) < want:
            raise box.BoxError("the upload was cut off")
        return piece


def start_dashboard(demo: bool) -> str:
    """The Streamlit dashboard ("details"), started if it is not up; returns its url."""
    port = desktop.dashboard_port(demo)
    if not desktop.is_up(port):
        desktop.spawn("dashboard", port, demo)
        if not desktop.wait_up(port):
            raise Refused(500, "the dashboard did not start")
    return f"http://127.0.0.1:{port}"


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    # ---- plumbing
    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Cross-Origin-Resource-Policy", "same-origin"),
                     ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")):
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, status: int = 200) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def _run(self, handle: Callable) -> None:
        url = urlsplit(self.path)
        try:
            if self.headers.get("Host") not in self.server.hosts:
                raise Refused(403, "wrong host")
            handle(url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
        except Refused as e:
            self._json({"error": str(e)}, e.status)
        except (box.BoxError, RelayError, ValueError) as e:
            self._json({"error": str(e)}, 400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            log.exception("%s %s failed", self.command, url.path)
            self._json({"error": "something went wrong; the terminal has the details"}, 500)

    def _length(self, limit: int) -> int:
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Refused(411, "no length given") from None
        if n < 0:
            raise Refused(400, "bad length")
        if n > limit:
            raise Refused(413, "over the 100 MB limit" if limit == box.MAX_FILE else "too long")
        return n

    def _body(self) -> dict:
        value = json.loads(self.rfile.read(self._length(JSON_MAX)) or b"{}")
        if not isinstance(value, dict):
            raise Refused(400, "expected an object")
        return value

    def _id(self) -> int:
        value = self._body().get("id")
        if type(value) is not int:
            raise Refused(400, "expected an id")
        return value

    # ---- reading
    def do_GET(self) -> None:
        self._run(self._get)

    def _get(self, path: str, query: dict) -> None:
        if path in FILES:
            file, kind = FILES[path]
            return self._send(200, file.read_bytes(), kind)
        conn = self.server.connect()
        try:
            if path == "/api/day":
                day = date.fromisoformat(query["date"]) if "date" in query else data.today()
                self._json({**view.day_view(conn, day, time.time(), cfgmod.config()), "demo": self.server.demo})
            elif path == "/api/week":
                self._json(self.server.week(conn))
            elif path == "/api/later":
                self._json([{"id": i.id, "text": i.text, "added": i.added, "link": i.link} for i in later.items(conn)])
            elif path == "/api/chat":
                if "check" in query and not self.server.demo:
                    chat.check_received(conn, self.server.client_factory)
                self._json({"demo": self.server.demo, "items": [self._item(r) for r in db.chat(conn)]})
            else:
                raise Refused(404, "not found")
        finally:
            conn.close()

    @staticmethod
    def _item(r: sqlite3.Row) -> dict:
        is_file = r["kind"] == "file"
        text = r["body"].strip()
        return {"id": r["id"], "mine": bool(r["mine"]), "received": bool(r["received"]), "when": chat.when(r),
                "kind": r["kind"], "body": r["body"], "size": box.human_size(r["size"] or 0) if is_file else None,
                "can_open": bool(is_file and r["path"] and Path(r["path"]).exists()),
                "link": text if not is_file and remote._LINK.fullmatch(text) else None}

    # ---- changing
    def do_POST(self) -> None:
        self.close_connection = True            # a refused request's body is left unread
        self._run(self._post)

    def _post(self, path: str, query: dict) -> None:
        if self.headers.get("Origin") != f"http://{self.headers['Host']}":
            raise Refused(403, "wrong origin")
        if path == "/api/details":
            return self._json({"url": self.server.details(self.server.demo)})
        conn = self.server.connect()
        try:
            if path == "/api/later/done":
                db.later_done(conn, self._id(), time.time())
            elif path == "/api/chat/remove":
                db.chat_remove(conn, self._id())
            elif path == "/api/chat/open":
                row = conn.execute("SELECT path FROM chat WHERE id = ? AND kind = 'file'", (self._id(),)).fetchone()
                if row is None or not row["path"] or not Path(row["path"]).exists():
                    raise Refused(404, "that file is gone")
                remote.default_runner(["xdg-open", row["path"]])
            elif path in ("/api/chat/text", "/api/chat/file"):
                if self.server.demo:
                    raise Refused(403, "sending is off in the demo")
                if path == "/api/chat/text":
                    text = self._body().get("text")
                    if not isinstance(text, str) or not text.strip():
                        raise Refused(400, "nothing to send")
                    chat.send(conn, [], text, self.server.client_factory)
                else:
                    name = Path(query.get("name", "")).name
                    if not name:
                        raise Refused(400, "the file has no name")
                    chat.send(conn, [Upload(self.rfile, self._length(box.MAX_FILE), name)], "", self.server.client_factory)
            else:
                raise Refused(404, "not found")
            self._json({"ok": True})
        finally:
            conn.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, demo: bool, client_factory, details: Callable[[bool], str]):
        super().__init__(("127.0.0.1", port), Handler)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.demo, self.client_factory, self.details = demo, client_factory, details
        self._week: tuple[float, date, dict] | None = None
        self._week_lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        return db.connect(cfgmod.db_path(self.demo))

    def week(self, conn: sqlite3.Connection) -> dict:
        today = data.today()
        with self._week_lock:
            if self._week is None or self._week[1] != today or time.monotonic() - self._week[0] > WEEK_TTL_S:
                self._week = (time.monotonic(), today, view.week_view(conn, today, cfgmod.config()))
            return self._week[2]


def make_server(port: int, demo: bool = False, client_factory=chat.RelayClient,
                details: Callable[[bool], str] = start_dashboard) -> Server:
    return Server(port, demo, client_factory, details)
