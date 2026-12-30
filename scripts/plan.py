#!/usr/bin/env python3
"""Daily trade-plan helper.

  python3 scripts/plan.py next     -> next NYSE trading day (YYYY-MM-DD) after today
  python3 scripts/plan.py path     -> plans/<next trading day>.md
  python3 scripts/plan.py --hook   -> Claude Code Stop hook: asks Claude to write the
                                      plan if it hasn't been written/updated today
"""
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def easter(y: int) -> dt.date:
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    n = h + k - 7 * m + 114
    return dt.date(y, n // 31, n % 31 + 1)


def holidays(y: int) -> set:
    """NYSE full-day closures by rule. One-off closures (a day of mourning, a storm) aren't known here."""
    def nth(month, weekday, n):
        first = dt.date(y, month, 1)
        return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    may31 = dt.date(y, 5, 31)
    out = {nth(1, 0, 3), nth(2, 0, 3), easter(y) - dt.timedelta(days=2), may31 - dt.timedelta(days=may31.weekday()),
           nth(9, 0, 1), nth(11, 3, 4)}
    for month, day in ((1, 1), (6, 19), (7, 4), (12, 25)):
        d = dt.date(y, month, day)
        if d.weekday() == 6:
            d += dt.timedelta(days=1)
        elif d.weekday() == 5:
            if month == 1:
                continue  # a Saturday New Year's Day isn't moved to the Friday before
            d -= dt.timedelta(days=1)
        out.add(d)
    return out


def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def next_trading_day(today: dt.date) -> dt.date:
    d = today + dt.timedelta(days=1)
    while not is_trading_day(d):
        d += dt.timedelta(days=1)
    return d


def plan_path(today: dt.date) -> str:
    return os.path.join(ROOT, "plans", f"{next_trading_day(today).isoformat()}.md")


def hook() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    if data.get("stop_hook_active"):
        return 0  # already nudged once this turn; don't loop
    if not os.path.exists(os.path.join(ROOT, "trader", "profile.json")):
        return 0  # not set up yet: nothing to plan
    today = dt.date.today()
    path = plan_path(today)
    fresh = os.path.exists(path) and dt.date.fromtimestamp(os.path.getmtime(path)) == today
    if fresh:
        return 0
    rel = os.path.relpath(path, ROOT)
    print(json.dumps({
        "decision": "block",
        "reason": (
            f"Daily plan missing: write or refresh {rel} for "
            f"{next_trading_day(today).strftime('%a %b %d, %Y')} using the format in "
            "CLAUDE.md (trades, limits, steps, what not to do). If there are no trades, "
            "write a short 'no trades' plan with what to watch. Then finish your reply."
        ),
    }))
    return 0


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "path"
    if arg == "--hook":
        sys.exit(hook())
    if arg == "next":
        print(next_trading_day(dt.date.today()).isoformat())
    else:
        print(os.path.relpath(plan_path(dt.date.today()), ROOT))
