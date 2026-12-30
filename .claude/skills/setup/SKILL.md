---
name: setup
description: >-
  First-run quiz that builds the user's own portfolio plan: goal, time horizon,
  risk, themes, limits, broker and the theme scout's schedule. Teaches people who
  are new to investing about each theme before they choose. Use when the desk isn't
  set up yet, or when the user says "set up", "start over", "retake the quiz",
  "change my themes", "change my risk", "teach me about themes", "what could I
  invest in", or "change my scout".
---

# setup

Ask, explain, confirm, then write the settings. Never choose for the user in silence.

Run `python3 scripts/setup.py status` first. Already set up and they want one change?
Change that one thing (last section) and skip the quiz.

## How to ask

- Use the question tool, a few questions at a time, with plain words. No jargon without
  a one-line explanation.
- Every question may be answered "not sure". Then explain the choices in two or three
  sentences and suggest one, with the reason.
- Don't ask for account numbers, passwords or API keys. The quiz never needs them.

## 1. About you

1. **Goal:** grow money over the long run, save for something specific, income, or learning.
2. **When might you need the money?** `under_3y`, `3_to_10y`, `over_10y`.
3. **Experience:** `new`, `some`, `experienced`.
4. **Emergency savings:** do you have a few months of expenses set aside? (`emergency_fund`)
5. **If your account fell 30% in a month,** would you sell, wait, or buy more?

If they need the money within 3 years or have no emergency savings, say plainly that cash
or savings usually comes before stocks. It's their decision; say it once.

## 2. The mix

Run `python3 scripts/setup.py styles` and explain the four ready-made mixes. Suggest one
from their answers: would sell at -30% → `careful`; would wait → `balanced` or `growth`;
would buy more, with 10+ years and some experience → `growth` or `aggressive`.
Explain the trade in one line: more in picks means bigger drops, not guaranteed bigger gains.

They can change any number (`custom_mix`: `core`, `large`, `small`, `cash` as [low, high],
and `stock`, `small_stock`, `theme` as single caps).

Then the core fund: `us500` (S&P 500), `us-total` (whole US market), `world`, or a ticker they
already use (`core_ticker`).

## 3. Themes

A theme is a part of the market they want to follow more closely. **None is a good answer**:
an index fund already owns a piece of every theme.

Ask: "Do you already know which parts of the market interest you?"

**They know:** match their words to `python3 scripts/setup.py themes`. Not on the list?
Build a custom theme with them (below).

**They don't know, or want to learn:** teach first, then ask.
1. Ask what they know from work, study or hobbies. Suggest three or four themes that fit,
   plus one calm one (`consumer`, `healthcare` or `dividends`) for contrast.
2. For each, run `python3 scripts/setup.py theme <id> --live` and tell them, in your own words:
   what it is, what moves it, what can go wrong, how bumpy it has been, and the fund that
   holds the whole group. Two or three sentences each. Offer more on any they like.
3. Point out overlap: AI chips and software often fall together, so both isn't spreading out.
4. Suggest starting with one to three.

Always say: the example tickers are well-known names to study, not picks. A theme fund is the
simpler way to own a theme. Past swings don't predict future ones.

**Custom theme:** same fields as `themes/catalog.json` (`id`, `name`, `what`, `moves`, `risks`,
`etfs`, `examples`, `scout_questions`). Research it, check that every ticker still trades with
`python3 scripts/scan.py TICKER`, and show it to the user before saving.

## 4. The theme scout

It researches one theme a day so none goes stale. Ask which they want:
- **rotate** (suggested): one of their themes each weekday, in turn.
- **their own week:** for example Monday space, Friday off.
- **off.**

## 5. Account and tools

- Rough account size and cash. A round number is fine; it sets the largest order.
- What they own now: ticker, shares, total paid, date bought. Skip if nothing. If a broker
  connector is available, offer to read it instead of typing.
- Broker, and paper (practice) or real money. Suggest paper to anyone new.
- Fractional shares? Options? Suggest options off for anyone new.
- Anything they never want to own (`blocked`).
- SEC contact, optional: the SEC asks automated tools for a name and email. It's stored only in
  `trader/config.json` on this computer and sent only to sec.gov. Without it, filings are skipped.
- When they'd like to run the check. After 4:00 pm New York time gives final closing prices.

## 6. Confirm and write

Show the answers as a short summary with the mix, the caps, themes and scout week. Ask if it's
right. Then write them to `answers.json` (fields: `examples/answers.example.json`) and run:

```bash
python3 scripts/setup.py apply answers.json
```

Read out every NOTE line it prints. Delete `answers.json` afterwards; the settings are in `trader/`.
Finish by offering the first `/daily-check`.

## Changing one thing later

- Scout: `python3 scripts/setup.py scout --set mon=space fri=off`
- Add a theme: `add-theme file.json`, then add its tickers to `trader/watchlist.json`, its name to
  `themes` in `trader/framework.json` and its id to `themes` in `trader/profile.json`.
- One limit: edit `trader/framework.json` (and the matching cap in `trader/config.json`).
- Everything: retake the quiz and run `apply --force`. Old settings are backed up, and the account
  and calls are kept unless new holdings are given.
