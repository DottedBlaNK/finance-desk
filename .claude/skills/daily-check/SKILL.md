---
name: daily-check
description: >-
  Daily portfolio check. Updates the account, runs scripts/daily.py (prices, trends,
  limits, triggers, headlines and SEC filings, catching up on missed days), sends the
  world-news and theme scouts, decides whether any call should change, and writes the
  next trading day's plan. Use when the user says "daily check", "check my portfolio",
  "plan for tomorrow", "what should I do today", or "/daily-check".
---

# daily-check

The scripts gather data. You supply the judgment. Never place or draft an order without the
user's explicit yes. Not set up yet (`python3 scripts/setup.py status`)? Run `/setup` instead.

## 1. Update the account

- **Broker connector available:** read positions, cash, recent trades and open order drafts since
  the last check. Record each new fill in `trader/portfolio.json` (cash, shares, tax lots, options
  with a current `mark` price per share). Cash must match the broker within a few cents.
- **No connector:** ask what they bought or sold since the last check.
- Flag order drafts that are stale. A leftover sell draft for shares they no longer own could open a short.
- Sold at a loss? Add a wash-sale window to `trader/framework.json` (until 30 days after the sale).

## 2. Start the scouts, in the background

- `world-news`: every run.
- `theme-scout`: when `python3 scripts/setup.py scout` shows a theme for today.

Give each today's date and the holdings. Carry on with step 3 while they work.

## 3. Run the data pass

```bash
python3 scripts/daily.py          # --no-news for prices only
```

After missed days it checks every close and filing since the last run. Read **What changed** in
`reports/daily/<date>.md` first. `python3 scripts/scan.py --explain TICKER` shows every number
behind one stock. The 0-100 score describes a chart. It is a weak predictor: use it to skip
broken charts, never as the reason to buy.

## 4. Read what matters yourself

For every important filing, triggered call, move of 5%+ or bad headline on a holding, open the
primary source (`python3 scripts/fetch.py research/filings name=URL` saves it as text). Note the
numbers: revenue, margin, cash, dilution, guidance, dates. Paywalled? Say so.

## 5. Decide

Read both scouts' reports first. Then, for each holding and call: hold, add, trim, sell or watch.
Change one only when facts or limits changed, and say which.
- **Limits:** the RULE lines. Over a cap means trim, unless the user decides otherwise.
- **Thesis:** did a filing confirm it or break it?
- **A trigger that fired between checks** is a question, not an order: is the reason still true at
  today's price?
- **An order that has been in two plans and wasn't placed:** stop repeating it. Ask whether they
  disagree, forgot, or found it hard to place, and change the call to match.
- **New ideas:** must meet `quality_bar`, fit a bucket with room, and stay under the theme cap.
  Fill the index core before adding picks.

Update `trader/recommendations.json`: `ticker`, `stance`, `set`, `review_by`, `thesis` (current
reasoning only), `risks`, `catalysts` (`date`, `what`), and any of `buy_zone`, `buy_above`,
`review_below`, `take_profit_above`, `qty`. Put the history in the ticker's Notes.

## 6. Plan and finish

- Check each proposed order against `trader/config.json` and `trader/framework.json` (the optional
  trader-risk skill does this for you).
- Write the plan in the CLAUDE.md format. Mark each order "needs your yes".
- `python3 scripts/daily.py --no-news --quiet` refreshes the report and the notes.

## Reply

Short: account value, what changed, each call with the one fact behind it, what the scouts found
that matters, and any order waiting for a yes.
