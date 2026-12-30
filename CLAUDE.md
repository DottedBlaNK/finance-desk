# Finance desk: rules for Claude

## First: is it set up?

Run `python3 scripts/setup.py status`. If it says "Not set up yet", offer the setup quiz
(`/setup`) before anything else. Never invent a portfolio, themes or limits for the user.

Everything about this user comes from files, never from this one:

| File | What it holds |
|---|---|
| `trader/profile.json` | goal, time horizon, experience, themes, the theme scout's week |
| `trader/framework.json` | portfolio mix, caps, theme limit, quality bar, wash-sale windows |
| `trader/config.json` | order limits, broker, what is allowed |
| `trader/watchlist.json` | tickers to scan, with their bucket and theme |
| `trader/portfolio.json` | cash, holdings with tax lots, options |
| `trader/recommendations.json` | your current calls with triggers |

If `profile.json` says `"explain": true`, the user is new: explain each finance term the
first time you use it, in one plain sentence.

## Orders

Never place or draft an order without the user's explicit yes for that order.
Say what you don't know. This is education and tooling, not financial advice.

## Daily trade plan

Once the desk is set up, every session ends with a plan for the **next NYSE trading day**:

- Path: `plans/YYYY-MM-DD.md`, named by the trade date. `python3 scripts/plan.py path` prints it.
- If the user plans trades for today, write `plans/<today>.md` as well. Never delete old plans.
- A Stop hook (`scripts/plan.py --hook`) reminds you if it wasn't written today.

```markdown
---
trade_date: 2026-01-06
written: 2026-01-05
---
# Trade plan: Tue Jan 6, 2026

**In short:** one or two sentences.

## Orders
| Step | Draft | Action | Qty | Ticker | Limit | Last close |
|---|---|---|---|---|---|---|

## How to run it
1. Time, condition, and what to do if it doesn't fill.

## Not today
- Holds, wash-sale windows, things waiting on cash or earnings.
```

No trades? Still write it: "No trades", plus what to watch.

## Notes (this folder is an Obsidian vault)

- Start at `Home.md`. One note per ticker is in `notes/tickers/`. Read it before discussing a ticker.
- `scripts/vault.py` rebuilds the notes from the data, so don't edit above the "Notes" heading.
- Write under `## Notes` as a dated bullet: what changed and why, with the number and its source.
  Do this whenever a call changes. Longer research goes in `notes/journal/YYYY-MM-DD topic.md`.
- In `recommendations.json`, keep `thesis` to the current reasoning (under 600 characters).
  Move older reasoning to the ticker's Notes instead of adding to it.

## Sharing this project

`trader/`, `plans/`, `reports/`, `news/`, `notes/`, `research/` and `themes/custom.json` are
personal and git-ignored. Never commit them, and never put the user's holdings, name or
email into a tracked file.
