"""The dashboard's "Send" tab: files and text to the phone, through the encrypted relay."""

from __future__ import annotations

from timetrack.relay import box, pairing
from timetrack.relay.client import RelayClient, RelayError


def send(files, text: str, client_factory=RelayClient) -> list[str]:
    """Send everything; returns what was sent. BoxError, RelayError or ValueError says why not."""
    rc = pairing.load()
    if rc is None:
        raise ValueError("The phone is not paired yet: run `timetrack pair`.")
    if not files and not text.strip():
        raise ValueError("Choose a file or write something first.")
    client = client_factory(rc.relay_url, rc.mailbox_id, rc.token)
    sent = []
    try:
        for f in files:
            size = box.send_stream(client, rc, f, f.name)
            sent.append(f"{f.name} ({box.human_size(size)})")
        if text.strip():
            box.send_text(client, rc, text.strip())
            sent.append("text")
    finally:
        client.close()
    return sent


def render(st) -> None:
    st.caption("Lands in the phone's Downloads/still; text arrives as a notification. "
               "Seconds with the phone app open, about 15 minutes or more with it closed.")
    with st.form("send_to_phone", clear_on_submit=True, border=False):
        files = st.file_uploader("Files (up to 100 MB each)", accept_multiple_files=True)
        text = st.text_area("Text or a link", max_chars=10_000)
        go = st.form_submit_button("Send to phone")
    if go:
        try:
            with st.spinner("Sending…"):
                sent = send(files or [], text or "")
        except (box.BoxError, RelayError, ValueError) as e:
            st.error(str(e))
        else:
            st.success("Sent " + ", ".join(sent))
