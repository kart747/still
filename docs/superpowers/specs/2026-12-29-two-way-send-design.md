# Two-way send: phone ↔ laptop

**Why:** messaging yourself on WhatsApp just to move something between your own devices is
irritating. `still` already links the two, so it should carry files and text both ways.

## Goals

- Phone → laptop: Share → "Send to laptop" takes photos and files as well as text. Files land in
  `Downloads/still` with a notification. Text is copied there and links open.
- Laptop → phone: `timetrack send <file or text>` and a dashboard "Send" tab. Files land in the
  phone's `Downloads/still`; text arrives as a notification with a Copy button.
- Works on any network and waits up to 7 days for a device that is off or asleep.
- End-to-end encrypted, and removed from the relay once received.

## Limits

100 MB per file, 500 MB waiting per mailbox, text up to 10,000 characters.

**Non-goals:** instant delivery to a closed phone app (Android would need a permanent notification;
closed, it takes about 15 minutes or more), folders, and Windows (the next project; the sending code
keeps clear of Linux-only tools so it carries over).

## Approaches considered

1. **Existing apps.** LocalSend: local network only, both devices on. KDE Connect: users report
   laptop → phone failing on Windows and outside KDE. Taildrop: Tailscale on both devices.
2. **Direct LAN transfer inside still.** Fast, but opens a port and fails across networks.
3. **Through the encrypted relay (picked).** Any network, waits, no new app or account. Costs: the
   relay must be redeployed once, and files are cut into pieces under its 1 MB blob limit.

## How it works

The relay gets a `box` per direction. A transfer has a random id; its pieces are parts 1..n, and
part 0, the encrypted manifest (name, size, part count, SHA-256, or the text itself), is written
last. A transfer is listed only once part 0 exists, so a half-sent file is never seen.

## Calls made while designing

- Received names are untrusted: no folders, control characters or leading dots, and an existing
  file is never overwritten (`photo (2).jpg`).
- Interrupted transfers continue where they stopped; a finished file is checked against its hash.
- Text that waited over 2 minutes goes to "Later" instead of replacing the clipboard or opening a
  link out of the blue.
- The laptop receives files outside the command loop, so a big file never delays "lock".
- With a relay that has not been redeployed, text falls back to the old command; files say
  that the relay needs updating.
