# Two-way send: implementation plan

**Goal:** send files and text between phone and laptop through the encrypted relay.
**Spec:** `docs/superpowers/specs/2026-12-29-two-way-send-design.md`
**Constraints:** plaintext piece 1,000,000 bytes; file ≤ 100 MiB; mailbox ≤ 500 MiB waiting; 7-day expiry.

- [x] **1. Relay** (`relay/src/mailbox.ts`): `PUT/GET /box/{laptop|phone}/{id}/{part}`,
  `GET /box/{to}`, `DELETE /box/{to}/{id}`. Tests: listed only after part 0, repeat PUT is 200,
  507 when full, whole transfers expire, directions are separate.
- [x] **2. Laptop** (`relay/client.py`, `relay/box.py`): send, receive, resume, safe names.
- [x] **3. Laptop service, `timetrack send`, dashboard tab.**
- [x] **4. Phone engine** (`RelayApi.kt`, `Box.kt`): same format, tested on the JVM and against the laptop's code.
- [x] **5. Phone Android side:** share target for any file, outbox worker, saving to Downloads, notifications.
- [x] **6. Phone UI:** text waits for a sleeping laptop; files being sent are listed.
- [x] **7. Docs:** protocol, README, relay update step.

**Review focus:** hostile file names; empty files; the same transfer seen twice; a file cut off
midway; a relay that was not redeployed.
