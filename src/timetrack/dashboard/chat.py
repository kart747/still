"""The dashboard's "Chat" tab: what went between phone and laptop, and a box to send more."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from timetrack import actions, db
from timetrack.insights import data
from timetrack.relay import box, pairing, remote
from timetrack.relay.client import RelayClient, RelayError

REFRESH_S = 4


def _client(client_factory):
    rc = pairing.load()
    if rc is None:
        raise ValueError("The phone is not paired yet: run `timetrack pair`.")
    return rc, client_factory(rc.relay_url, rc.mailbox_id, rc.token)


def send(conn: sqlite3.Connection, files, text: str, client_factory=RelayClient) -> None:
    """Send everything. BoxError, RelayError or ValueError says why not."""
    rc, client = _client(client_factory)
    try:
        for f in files:
            box.send_stream(client, rc, f, f.name, conn=conn)
        if text.strip():
            box.send_text(client, rc, text.strip(), conn=conn)
    finally:
        client.close()


def check_received(conn: sqlite3.Connection, client_factory=RelayClient) -> None:
    """Update the ticks; the chat shows the old ones when the relay can't be reached."""
    if not db.chat_waiting(conn):
        return
    try:
        _, client = _client(client_factory)
    except ValueError:
        return
    try:
        box.check_received(conn, client)
    except RelayError:
        pass
    finally:
        client.close()


def when(row: sqlite3.Row) -> str:
    at = datetime.fromtimestamp(row["at"], data.local_tz())
    today = datetime.now(data.local_tz()).date()
    return at.strftime("%H:%M" if at.date() == today else "%a %d %b %H:%M")


def _history(st, connect, client_factory) -> None:
    conn = connect()                        # a refresh runs in another thread, and sqlite forbids sharing
    check_received(conn, client_factory)
    rows = db.chat(conn)
    with st.container(height=460, autoscroll=True):       # opens at, and stays with, the newest
        if not rows:
            st.caption("Nothing yet. Write below, or on the phone: Share → Send to laptop.")
        for r in rows:
            left, right = st.columns([2, 3]) if r["mine"] else st.columns([3, 2])
            with (right if r["mine"] else left).container(border=True):
                who = ("you · " + ("received" if r["received"] else "waiting for the phone")) if r["mine"] else "phone"
                st.caption(f"{who} · {when(r)}")
                # st.text and st.code never read the message as markdown or HTML
                if r["kind"] == "file":
                    st.text(f"{r['body']}  {box.human_size(r['size'] or 0)}")
                elif r["mine"]:
                    st.text(r["body"])
                else:
                    st.code(r["body"], language=None, wrap_lines=True)     # has a copy button
                buttons = st.columns(2)
                if r["path"] and Path(r["path"]).exists():
                    if buttons[0].button("Open", key=f"chat_open_{r['id']}"):
                        remote.default_runner(actions.opening(r["path"]))
                elif r["kind"] == "text" and remote._LINK.fullmatch(r["body"].strip()):
                    buttons[0].link_button("Open link", r["body"].strip())
                if buttons[1].button("Remove", key=f"chat_remove_{r['id']}"):
                    db.chat_remove(conn, r["id"])
                    st.rerun()


def render(st, connect: Callable[[], sqlite3.Connection], client_factory=RelayClient) -> None:
    history = st.container()                 # above the box, but drawn after a send so that it shows it
    said = st.chat_input("Message or files for the phone (up to 100 MB each)", accept_file="multiple",
                         max_chars=remote.TEXT_MAX, key="chat_box")
    if said:
        try:
            with st.spinner("Sending…"):
                send(connect(), said.files, said.text or "", client_factory)
        except (box.BoxError, RelayError, ValueError) as e:
            st.error(str(e))
    with history:
        st.fragment(_history, run_every=REFRESH_S)(st, connect, client_factory)
