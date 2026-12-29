"""Writes box_sample.json: a file and a text for the phone, sealed by the laptop's own code.

The phone's tests open it. Run with `uv run python protocol/gen_box_sample.py`; ids and nonces are
random, so the output differs each time.
"""

import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests"))

from fake_relay import FakeRelay  # noqa: E402

from timetrack.relay import box, pairing  # noqa: E402
from timetrack.relay.crypto import b64u  # noqa: E402

key = bytes(range(32))
relay = FakeRelay("cd" * 16)
rc = pairing.RelayConfig("https://relay.example", relay.mailbox_id, "T" * 43, key, "enroll")
box.send_stream(relay, rc, io.BytesIO(b"from the laptop\n"), "नोट्स.txt")
box.send_text(relay, rc, "https://example.com/ਪੰਜਾਬੀ")
parts = [{"id": i, "part": p, "blob_b64u": b64u(blob)} for (_, i, p), blob in relay.box.items()]
(HERE / "box_sample.json").write_text(
    json.dumps({"key_b64u": b64u(key), "mailbox_id": relay.mailbox_id, "parts": parts}, indent=1) + "\n")
