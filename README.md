# Finance desk

A daily stock-market routine you run with [Claude Code](https://claude.com/claude-code). It asks how
you want to invest, checks your account and the news against your own rules, and writes a short plan
for the next trading day.

It never places an order without your yes. It's education and tooling, not financial advice.

## Start

You need Python 3.10 or newer and Claude Code. No API keys and nothing to install.

```bash
git clone https://github.com/DottedBlaNK/finance-desk.git
cd finance-desk
claude
```

Then type `/setup`. The quiz asks about your goal, how soon you need the money, how much risk you
can live with, and which parts of the market interest you. Not sure about any of it? Say so, and it
explains the choices first.

After that, run `/daily-check` once a day, ideally after 4:00 pm New York time.

## Make it yours

| You want to | Do this |
|---|---|
| Learn about a theme | `python3 scripts/setup.py theme space --live` |
| See all 16 themes | `python3 scripts/setup.py themes` |
| Add your own theme | ask Claude, or `python3 scripts/setup.py add-theme theme.json` |
| Choose what the theme scout covers each day | `python3 scripts/setup.py scout --set mon=space fri=off` |
| Change your mix or limits | ask Claude, or edit `trader/framework.json` |
| Start over | `/setup` again (your old settings are backed up) |

## What the daily check does

1. **Prices and trends** for your holdings, watchlist and themes.
2. **Your rules:** portfolio mix, the most one stock or theme may be, wash-sale windows.
3. **Your triggers:** buy, sell and review prices. If you skipped a few days, it checks every close since.
4. **News:** headlines, and SEC filings including late notices, share offerings and insider trades.
5. **Two scouts:** one covers world events, the other studies one of your themes a day.
6. **A plan** in `plans/`, and notes you can open in [Obsidian](https://obsidian.md) (start at `Home.md`).

The 0-100 score in the reports describes a chart. In a rough test on about 60 stocks from 2023 to
2026, stocks scoring 80 or more beat the S&P 500 over the next 20 trading days only 48% of the time.
Use it to skip weak charts, not to pick winners.

## Your data stays with you

Your account, trades, plans, reports and notes are saved in folders that git ignores, so they aren't
uploaded when you push. Prices and headlines come from Yahoo Finance and filings from sec.gov. If you
give a contact for the SEC, it's stored in `trader/config.json` and sent only to sec.gov. What Claude
reads while it works goes to Anthropic, as in any Claude session.

## Optional extras

- A broker connector in Claude, such as Interactive Brokers, lets the check read your account.
- [trader-skill](https://github.com/Jakeschincariol/trader-skill) by Jake Schincariol (MIT) adds order
  checks, tax lots, rebalancing and more. It uses the same `trader/` files.

## What's in here

| Path | What |
|---|---|
| `.claude/skills/` | `/setup` (the quiz) and `/daily-check` |
| `.claude/agents/` | the world-news and theme scouts |
| `themes/catalog.json` | plain facts on each theme |
| `scripts/` | `setup.py`, `daily.py`, `scan.py` (charts), `news.py`, `vault.py` (notes), `plan.py`, `sc.py` and `fetch.py` (SEC data) |
| `examples/` | sample quiz answers |
| `tests/` | `python3 -m unittest discover tests` (no network needed) |
