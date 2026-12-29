# Idea: ask new users what counts as productive

**Status:** proposal, not built. Anyone can take it.

## Problem

The default scores in `defaults/categories.yaml` fit one kind of user: someone who codes and studies. Coding is
+2, YouTube is +1, Instagram is -2. For a designer, a teacher or someone who makes videos, the score is wrong
from the first day, and correcting it means editing a file.

## Proposal

On first use, ask what the person does, suggest a choice for each app with the reason, and let them change it.

```text
What do you mostly do?   (pick any)
[student] [coding] [design] [writing] [business] [video]

We suggest:                                        why
YouTube     [productive]  neutral   distracting    you make videos
Figma       [productive]  neutral   distracting    you design
Instagram    productive   neutral  [distracting]   usually a distraction

[ use these ]   [ skip for now ]
```

- The user's choice always wins over a suggestion or a default, and can be reset.
- Suggestions come from a list in the repository and are worked out on the laptop. Nothing is sent anywhere.
- Apps already recorded come first. A new install has none, so it shows common ones.
- Apps seen later that no rule knows start as neutral, in a "please sort" list.
- Skipping keeps today's defaults, and people who already use still keep their scores.
- YouTube Shorts and Reels stay separate from YouTube and Instagram.

## How it could fit

- **Suggestions:** a new `defaults/roles.yaml`, for example `design: {productive: [figma.com, ...]}`. Easy to extend
  without knowing Python.
- **Choices:** stored apart from `categories.yaml`, so updates to the default rules still reach the user.
- **Scoring:** `Categorizer.classify()` in `categories.py` looks at the choices first. The category stays; only the
  score changes. Productive, neutral and distracting are 2, 0 and -2.
- **Past days:** `recategorize()` in `categories.py` already rescores everything recorded. Run it after a change.
- **Screen:** a dashboard tab, shown first while nothing has been chosen.

## Pull requests, in order

1. Store choices and use them when scoring, with tests. No screen yet.
2. The dashboard list with three choices per app.
3. The "what do you do" question and `roles.yaml`.
4. The same list in the phone app. This needs a new command in the relay protocol (`protocol/README.md`).

## Done when

- A choice beats every rule, for laptop apps, sites and phone apps.
- Changing or resetting one updates past days.
- With no choices made, every score is exactly what it is today.

## Open questions

- Can one site have different answers on laptop and phone?
- What if two roles disagree, such as a student who also makes videos? Suggestion: the productive one wins.
