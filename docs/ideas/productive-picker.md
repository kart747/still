# Idea: pick what counts as productive

**Status:** proposal, not built.

## Problem

Still decides which apps and sites are productive or distracting from the rules in
`categories.yaml`. To disagree with it you edit that file. The dashboard's "fix categories"
tab only helps with uncategorized items, and the phone app has no way to change anything.

The same app can be work for one person and a distraction for another, so the user should choose.

## Proposal

A simple list of your apps and sites, most used first, with three choices on each row:

```text
Reddit        phone     productive   neutral  [distracting]
Terminal      laptop   [productive]  neutral   distracting
New app       phone     productive  [neutral]  distracting
```

- One tap changes it. No regexes and no file editing.
- It starts from today's defaults, so nobody has to set up everything first.
- Your choice always wins over the default rules, and can be reset to the default.
- New apps start as neutral and are easy to find, so they can be sorted quickly.
- A change applies to past data too, so totals and charts stay consistent.

## How it could fit

- Keep the category (Work/Code, Social/Distraction, ...) separate from this choice. The
  choice only overrides the score.
- Scores run from -2 to 2 today. The three choices could map to 2, 0 and -2.
- Store choices per app or site on the laptop, apart from `categories.yaml`, so updates to
  the default rules still reach the user.
- The laptop already sends each phone app's score in the snapshot, so the phone's totals and
  daily limit can follow the choice.
- Changing it from the phone would need a new command in the encrypted relay protocol.

## Suggested order

1. Laptop: store the choices and use them when scoring.
2. Dashboard: the picker.
3. Phone app: the same picker, synced through the relay.

## Open questions

- Are three choices enough, or should "very" productive and distracting stay available?
- Can one site have different answers on laptop and phone?
- How should YouTube work, where lectures and Shorts are scored differently today?
