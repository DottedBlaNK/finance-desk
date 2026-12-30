#!/usr/bin/env python3
"""Setup scanner. Standard library only, free Yahoo data, no API keys.

    python3 scripts/scan.py                      # holdings + watchlist + recommendations
    python3 scripts/scan.py AAPL,MSFT,GLD         # just these tickers
    python3 scripts/scan.py AAPL,MSFT out.json    # same, and save everything as JSON
    python3 scripts/scan.py --explain AAPL       # every number behind one ticker
    python3 scripts/scan.py --fresh              # only tickers with a signal in the last few sessions
    python3 scripts/scan.py --signal breakout    # only tickers whose signals match a word
    python3 scripts/scan.py --min-score 70 --top 10
    python3 scripts/scan.py --vault              # also write the results into the Obsidian vault

What it reads per ticker (two years of daily bars, compared with SPY)
  Trend       20/50/200-day averages and their slopes, 50/200 cross, weekly stage
              (30-week average: advancing, topping, declining, basing).
  Location    distance from the 50/200-day and the 52-week high/low, RSI(14),
              how many ATRs the price is from its 50-day (stretched / washed out).
  Structure   swing highs and lows (higher lows, lower highs, coiling),
              nearest support and resistance.
  Volume      5-day vs 50-day volume, up-day vs down-day volume over 50 days
              (accumulation / distribution), heavy-volume days, dollar liquidity.
  Strength    3- and 6-month return minus SPY's, and whether the ratio to SPY
              is at a 6-month high or low.
  Events      55-day breakout or breakdown (with volume), new 52-week high/low,
              reclaiming or losing the 50/200-day, golden / death cross, gaps
              that held, bounce from oversold, RSI divergence, volatility squeeze.

What it gives back
  setup       one plain-English trend label (the same words the daily check
              has always used: pullback in uptrend, near highs, turning up,
              downtrend, ...).
  signals     the events and patterns above, each marked bull, bear or neutral,
              with how many sessions ago it happened.
  score       0-100 "is this a reasonable entry" (50 neutral, 70+ = trend
              intact and not stretched), with the reason for every point.
  levels      reference trigger, stop, support, next resistance, risk % and
              reward:risk (room to resistance divided by risk to the stop).
              Reference levels from the chart, not orders.

scripts/daily.py imports this file, so the daily check and this scanner always
agree. scripts/vault.py turns the results into Obsidian notes (one per ticker, with
the score, setup and signals as properties) inside this folder, which is the vault. It never places or drafts orders. Education and tooling, not financial advice.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import statistics as st
import sys
import time
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ET = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0"}
BENCH = "SPY"
MIN_BARS = 30
ILLIQUID_USD = 1_000_000  # average dollars traded per day below this = hard to trade


# ------------------------------------------------------------------ data
def fetch_chart(t, rng="2y", tries=3):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{t}?range={rng}&interval=1d"
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.load(r)["chart"]["result"][0]
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(1.5 * (i + 1))
    raise err


def bars_from_chart(r, now=None):
    """Yahoo chart result -> clean daily bars. Marks the last bar 'partial' while the
    session is still open, so volume signals never read half a day as a quiet day."""
    meta = r.get("meta", {})
    q = r["indicators"]["quote"][0]
    mp, mt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    mday = dt.datetime.fromtimestamp(mt, ET).strftime("%Y-%m-%d") if mt else None
    by_day = {}
    for ts, o, h, lo, c, v in zip(r.get("timestamp") or [], q["open"], q["high"], q["low"], q["close"], q["volume"]):
        day = dt.datetime.fromtimestamp(ts, ET).strftime("%Y-%m-%d")
        if c is None:
            # Yahoo sometimes leaves the newest bar's close empty for hours after the bell.
            # Fill it from the quote instead of dropping the day (which made the quote
            # overwrite the previous session and turned a 2-day move into "today").
            if not (mp and day == mday):
                continue
            c = mp
        by_day[day] = (ts, o or c, max(h or c, c), min(lo or c, c), c, v or 0)  # last row for a day wins
    if mp and mday and by_day and mday > max(by_day):  # quote is newer than every bar
        by_day[mday] = (mt, mp, max(meta.get("regularMarketDayHigh") or mp, mp),
                        min(meta.get("regularMarketDayLow") or mp, mp), mp, meta.get("regularMarketVolume") or 0)
    days = sorted(by_day)
    rows = [by_day[d] for d in days]
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    now = time.time() if now is None else now
    partial = bool(rows and reg.get("start") and reg.get("end")
                   and rows[-1][0] >= reg["start"] and now < reg["end"])
    b = dict(d=days, ts=[x[0] for x in rows], o=[x[1] for x in rows], h=[x[2] for x in rows],
             l=[x[3] for x in rows], c=[x[4] for x in rows], v=[x[5] for x in rows],
             partial=partial, name=meta.get("longName") or meta.get("shortName"),
             price=meta.get("regularMarketPrice"), time=meta.get("regularMarketTime"))
    if b["price"] and rows:  # keep the last bar consistent with the quoted price
        b["c"][-1] = b["price"]
        b["h"][-1], b["l"][-1] = max(b["h"][-1], b["price"]), min(b["l"][-1], b["price"])
    return b


# ------------------------------------------------------------------ indicators
def sma(c, n, end=None):
    s = c[:end] if end else c
    s = s[-n:]
    return sum(s) / len(s) if s else None


def sma_series(c, n):
    """Rolling n-bar average, None until n bars exist."""
    out, run = [None] * len(c), 0.0
    for i, x in enumerate(c):
        run += x
        if i >= n:
            run -= c[i - n]
        if i >= n - 1:
            out[i] = run / n
    return out


def ema(c, n):
    k, e = 2 / (n + 1), c[0]
    for x in c[1:]:
        e = x * k + e * (1 - k)
    return e


def rsi_series(c, n=14):
    """Wilder RSI for every bar (None for the first n)."""
    out = [None] * len(c)
    if len(c) <= n:
        return out
    ag = sum(max(c[i] - c[i - 1], 0) for i in range(1, n + 1)) / n
    al = sum(max(c[i - 1] - c[i], 0) for i in range(1, n + 1)) / n
    out[n] = 100 - 100 / (1 + ag / al) if al else 100.0
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + max(c[i] - c[i - 1], 0)) / n
        al = (al * (n - 1) + max(c[i - 1] - c[i], 0)) / n
        out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def rsi(c, n=14):
    return rsi_series(c, n)[-1] if len(c) > n else None


def pct(a, b):
    return (a / b - 1) * 100 if a and b else None


def pivots(h, lo, k=5, look=130):
    """Swing highs and lows: a bar that is the extreme of the k bars on each side.
    The last k bars can't be confirmed yet, so they are never pivots."""
    n, highs, lows = len(h), [], []
    for i in range(max(k, n - look), n - k):
        if h[i] == max(h[i - k:i + k + 1]) and (not highs or i - highs[-1][0] > k):
            highs.append((i, h[i]))
        if lo[i] == min(lo[i - k:i + k + 1]) and (not lows or i - lows[-1][0] > k):
            lows.append((i, lo[i]))
    return highs, lows


def weekly_closes(days, c):
    out, last = [], None
    for d, x in zip(days, c):
        wk = dt.date.fromisoformat(d).isocalendar()[:2]
        if wk == last:
            out[-1] = x
        else:
            out.append(x)
            last = wk
    return out


def weekly_stage(days, c, p, pos52):
    """Stage of the 30-week average (Weinstein-style, approximate)."""
    w = weekly_closes(days, c)
    if len(w) < 36:
        return None
    now, then = sum(w[-30:]) / 30, sum(w[-35:-5]) / 30
    slope = pct(now, then)
    if slope > 1 and p > now:
        return "advancing"
    if slope < -1 and p < now:
        return "declining"
    return "basing" if pos52 < 50 else "topping"


def crossed(a, b, window, up=True):
    """Bars since series a last crossed series b (0 = latest bar), inside the window."""
    n = len(a)
    for i in range(n - 1, max(n - 1 - window, 0), -1):
        if None in (a[i], a[i - 1], b[i], b[i - 1]):
            break
        if up and a[i - 1] < b[i - 1] and a[i] >= b[i]:
            return n - 1 - i
        if not up and a[i - 1] > b[i - 1] and a[i] <= b[i]:
            return n - 1 - i
    return None


# ------------------------------------------------------------------ analysis
def analyze(t, b, bench=None):
    """Bars (see bars_from_chart) -> every metric, the setup label, signals, score and levels.
    bench: {date: close} for the benchmark, or None."""
    d, o, h, lo, c, v = b["d"], b["o"], b["h"], b["l"], b["c"], b["v"]
    n = len(c)
    if n < MIN_BARS:
        raise ValueError("not enough history")
    partial = bool(b.get("partial"))
    p = b.get("price") or c[-1]
    full = n - 1 if partial else n          # bars with final volume
    long_ok = n >= 150                      # enough history to trust a 200-day average

    s10, s20, s50, s200 = sma(c, 10), sma(c, 20), sma(c, 50), sma(c, 200)
    s50s, s200s = sma_series(c, 50), sma_series(c, 200)
    s50_prev = sma(c, 50, end=-10)
    s200_prev = sma(c, 200, end=-20) if n >= 220 else None
    e21 = ema(c[-120:], 21)
    rs_ = rsi_series(c)
    r = rs_[-1]
    hi, low = max(h[-252:]), min(lo[-252:])
    pos52 = (p - low) / (hi - low) * 100 if hi > low else 50.0
    rets = [c[i] / c[i - 1] - 1 for i in range(max(1, n - 20), n)]
    trs = [max(h[i] - lo[i], abs(h[i] - c[i - 1]), abs(lo[i] - c[i - 1])) for i in range(n - 14, n)]
    atr = sum(trs) / 14
    v50 = sum(v[full - 50:full]) / 50 if full >= 50 else (sum(v[:full]) / full if full else 0)
    v5 = sum(v[full - 5:full]) / 5 if full >= 5 else 0
    upv = sum(v[i] for i in range(max(1, full - 50), full) if c[i] > c[i - 1])
    dnv = sum(v[i] for i in range(max(1, full - 50), full) if c[i] < c[i - 1])
    dollar = sum(c[i] * v[i] for i in range(max(0, full - 20), full)) / max(1, min(20, full))
    d50, d200 = pct(p, s50), (pct(p, s200) if long_ok else None)
    golden = (s50 > s200) if long_ok else None
    up50 = (s50 > s50_prev) if s50_prev else None
    up200 = (s200 > s200_prev) if s200_prev else None
    c50 = crossed(c, s50s, 10)

    m = dict(
        t=t, name=b.get("name") or t,
        price=round(p, 4), prev=round(c[-2], 4), chg1d=round(pct(p, c[-2]), 2),
        asof=dt.datetime.fromtimestamp(b.get("time") or b["ts"][-1], ET).strftime("%Y-%m-%d %H:%M ET"),
        partial=partial, bars=n,
        sma20=round(s20, 4), sma50=round(s50, 4), sma200=round(s200, 4) if long_ok else None,
        ema21=round(e21, 4),
        d50=round(d50, 1), d200=round(d200, 1) if long_ok else None,
        s50_rising=up50, s200_rising=up200, golden=golden,
        rsi=round(r), hi52=round(hi, 2), lo52=round(low, 2),
        offhi=round(pct(p, hi), 1), offlo=round(pct(p, low), 1), pos52=round(pos52),
        w1=round(pct(p, c[-6]), 1) if n > 6 else None,
        m1=round(pct(p, c[-22]), 1) if n > 22 else None,
        m3=round(pct(p, c[-64]), 1) if n > 64 else None,
        m6=round(pct(p, c[-127]), 1) if n > 127 else None,
        y1=round(pct(p, c[-253] if n > 253 else c[0]), 1),
        vol20=round(st.pstdev(rets) * 252 ** 0.5 * 100),
        atr=round(atr, 4), atr_pct=round(atr / p * 100, 1),
        volx=round(v5 / v50, 2) if v50 else None,
        updown_vol=round(upv / dnv, 2) if dnv else None,
        dollar_vol=round(dollar),
        ext_atr=round((p - s50) / atr, 1) if atr else None,
        crossed_up_50=c50 is not None,
        weekly=weekly_stage(d, c, p, pos52),
        spark=[round(x, 2) for x in c[-60:]],
        recent=[[x, round(y, 4)] for x, y in zip(d[-60:], c[-60:])],  # dated closes, so a gap between checks can be replayed
    )

    # relative strength against the benchmark, matched by date
    m["rs3"] = m["rs6"] = m["rs_line"] = None
    if bench and t != BENCH:
        pairs = [(c[i], bench[d[i]]) for i in range(n) if bench.get(d[i])]
        if len(pairs) > 64:
            ex = lambda k: pct(pairs[-1][0], pairs[-k][0]) - pct(pairs[-1][1], pairs[-k][1])
            m["rs3"] = round(ex(64), 1)
            m["rs6"] = round(ex(127), 1) if len(pairs) > 127 else None
            ratio = [a / bb for a, bb in pairs[-126:]]
            if ratio[-1] >= max(ratio) * 0.97:
                m["rs_line"] = "high"
            elif ratio[-1] <= min(ratio) * 1.03:
                m["rs_line"] = "low"

    highs, lows = pivots(h, lo)
    m["setup"] = label(m)
    m["signals"] = signals(m, b, rs_, s50s, s200s, s10, highs, lows, v50, full)
    m["score"], m["why"] = score(m)
    m.update(levels(m, h, lo, highs, lows))
    return m


def label(m):
    """One plain-English trend label, in the words the daily check has always used.
    One rule is tighter than before: 'uptrend testing 200-day' needs the price within 10%
    of the 200-day. Further below it is a downtrend, whatever the averages still say."""
    p50, g, up, r = m["d50"], m["golden"], m["s50_rising"], m["rsi"]
    d200 = m["d200"] if m["d200"] is not None else p50
    if r <= 30 and d200 < -20:
        return "oversold downtrend (falling knife)"
    if r <= 30:
        return "oversold"
    if g and up and d200 > 0 and -8 <= p50 <= 1.5:
        return "pullback in uptrend"
    if g and up and d200 > 0 and m["offhi"] >= -5:
        return "near highs"
    if g and up and d200 > 0:
        return "uptrend"
    if g and -10 < d200 <= 0:
        return "uptrend testing 200-day"
    if m["crossed_up_50"] and up and p50 > 0:
        return "turning up"
    if p50 < 0 and (d200 <= -10 or (d200 < 0 and not up)):
        return "downtrend"
    if g is False and p50 > 0:
        return "bouncing in downtrend"
    return "sideways"


def signals(m, b, rs_, s50s, s200s, s10, highs, lows, v50, full):
    """Events and patterns. Each: key, text, side (bull / bear / neutral) and ago
    (sessions since it happened, with its date; None for a standing condition)."""
    o, h, lo, c, v = b["o"], b["h"], b["l"], b["c"], b["v"]
    n, p, atr = len(c), m["price"], m["atr"]
    out = []
    add = lambda key, text, side, ago=None: out.append(dict(
        key=key, text=text, side=side, ago=ago, date=None if ago is None else b["d"][n - 1 - ago]))
    usd = lambda x: f"${x:,.2f}"
    volr = lambda i: v[i] / (sum(v[i - 50:i]) / 50) if 50 <= i < full and sum(v[i - 50:i]) else None

    # 55-day breakout / breakdown in the last 3 sessions that still holds. The level broken
    # must be at least 10 sessions old: leaving a base, not one more high in a steady run.
    if n >= 60:
        for i in range(n - 3, n):
            win = c[i - 55:i]
            top, bot = max(win), min(win)
            if c[i] > top and p >= top and win.index(top) <= 45:
                x = volr(i)
                vt = ("volume not final" if x is None else f"{x:.1f}x volume")
                add("breakout", f"broke out above its 55-day high {usd(top)} ({vt})",
                    "bull" if x is None or x >= 1.4 else "neutral", n - 1 - i)
                break
            if c[i] < bot and p <= bot and win.index(bot) <= 45:
                x = volr(i)
                add("breakdown", f"broke down below its 55-day low {usd(bot)}"
                    + (f" ({x:.1f}x volume)" if x else ""), "bear", n - 1 - i)
                break

    # new 52-week extremes in the last 5 sessions
    hi, low = max(h[-252:]), min(lo[-252:])
    if n >= 120 and hi > low:
        if max(h[-5:]) >= hi:
            add("high52", f"new 52-week high {usd(hi)}", "bull", 4 - max(range(5), key=lambda i: h[-5:][i]))
        if min(lo[-5:]) <= low:
            add("low52", f"new 52-week low {usd(low)}", "bear", 4 - min(range(5), key=lambda i: lo[-5:][i]))

    # moving-average crosses
    for key, ser, win, name in (("50", s50s, 5, "50-day"), ("200", s200s, 10, "200-day")):
        if ser[-1] is None:
            continue
        a = crossed(c, ser, win, up=True)
        z = crossed(c, ser, win, up=False)
        if a is not None and p >= ser[-1]:
            add("reclaim" + key, f"reclaimed its {name} average {usd(ser[-1])}", "bull", a)
        elif z is not None and p < ser[-1]:
            add("lost" + key, f"lost its {name} average {usd(ser[-1])}", "bear", z)
    if s200s[-1] is not None:
        a = crossed(s50s, s200s, 15, up=True)
        z = crossed(s50s, s200s, 15, up=False)
        if a is not None:
            add("golden_cross", "golden cross (50-day rose above the 200-day)", "bull", a)
        elif z is not None:
            add("death_cross", "death cross (50-day fell below the 200-day)", "bear", z)

    # gaps in the last 3 sessions that have not been filled
    for i in range(n - 3, n):
        size = (o[i] / c[i - 1] - 1) * 100
        need = max(2.0, 0.75 * m["atr_pct"])
        if lo[i] > h[i - 1] and size >= need and p > h[i - 1]:
            add("gap_up", f"gapped up {size:.1f}% and held above {usd(h[i - 1])}", "bull", n - 1 - i)
        elif h[i] < lo[i - 1] and -size >= need and p < lo[i - 1]:
            add("gap_down", f"gapped down {abs(size):.1f}% and stayed below {usd(lo[i - 1])}", "bear", n - 1 - i)

    # heavy-volume day (last session with final volume)
    i = full - 1
    x = volr(i)
    if x and x >= 2:
        move = (c[i] / c[i - 1] - 1) * 100
        if abs(move) >= max(3.0, m["atr_pct"]):
            add("heavy_up" if move > 0 else "heavy_down",
                f"{'rose' if move > 0 else 'fell'} {abs(move):.1f}% on {x:.1f}x volume",
                "bull" if move > 0 else "bear", n - 1 - i)

    # oversold bounce and RSI divergence
    recent = [(x, n - 1 - i) for i, x in enumerate(rs_) if x is not None and i >= n - 10]
    if recent and min(recent)[0] <= 30 and rs_[-1] >= 35 and p > s10:
        low_rsi, ago = min(recent)
        add("oversold_bounce", f"bouncing from oversold (RSI {low_rsi:.0f} to {rs_[-1]:.0f})", "bull", ago)
    if len(lows) >= 2 and lows[-1][0] >= n - 20 and None not in (rs_[lows[-1][0]], rs_[lows[-2][0]]):
        (i1, l1), (i2, l2) = lows[-2], lows[-1]
        if l2 < l1 and rs_[i2] > rs_[i1] + 3 and p > l2:
            add("bull_div", f"bullish RSI divergence (lower low {usd(l2)}, higher RSI)", "bull", n - 1 - i2)
    if len(highs) >= 2 and highs[-1][0] >= n - 20 and None not in (rs_[highs[-1][0]], rs_[highs[-2][0]]):
        (i1, h1), (i2, h2) = highs[-2], highs[-1]
        if h2 > h1 and rs_[i2] < rs_[i1] - 3 and p < h2:
            add("bear_div", f"bearish RSI divergence (higher high {usd(h2)}, lower RSI)", "bear", n - 1 - i2)

    # standing conditions
    up_trend = bool(m["golden"] and m["s50_rising"] and (m["d200"] or 0) > 0)
    if up_trend and abs(pct(p, m["ema21"])) <= 2 and max(c[-15:]) >= m["ema21"] * 1.04:
        light = m["volx"] is not None and m["volx"] < 0.85
        add("pullback21", "shallow pullback to the 21-day" + (" on light volume" if light else ""), "bull")
    if m["ext_atr"] is not None and (m["ext_atr"] >= 4 or m["rsi"] >= 75) and m["d50"] > 0:
        add("stretched", f"stretched: {m['ext_atr']:.1f} ATRs above the 50-day, RSI {m['rsi']} (wait for a pullback)", "bear")
    elif m["ext_atr"] is not None and m["ext_atr"] <= -4:
        add("washed_out", f"washed out: {abs(m['ext_atr']):.1f} ATRs below the 50-day", "neutral")
    if m["golden"] is False and not m["s50_rising"] and (m["d200"] or 0) < 0 and -3 <= m["d50"] <= 2:
        add("into_resistance", f"rallying into its falling 50-day {usd(m['sma50'])} (resistance)", "bear")

    hl = len(lows) >= 3 and lows[-3][1] < lows[-2][1] < lows[-1][1] < p    # still above the last low
    lh = len(highs) >= 3 and highs[-3][1] > highs[-2][1] > highs[-1][1] > p  # still below the last high
    if hl and lh:
        add("coiling", "coiling: higher lows under lower highs", "neutral")
    elif hl:
        add("higher_lows", "three higher swing lows", "bull")
    elif lh:
        add("lower_highs", "three lower swing highs", "bear")

    if n >= 150:  # volatility squeeze: 20-day band width in the lowest 15% of six months
        def width(e):
            w = c[e - 20:e]
            return st.pstdev(w) / (sum(w) / 20)
        ws = [width(e) for e in range(n - 125, n + 1)]
        if sum(1 for x in ws if x < ws[-1]) / len(ws) <= 0.15:
            near = up_trend and m["offhi"] >= -10
            add("squeeze", "tight base near highs (volatility squeeze)" if near
                else "volatility squeeze (a big move is building, direction open)", "bull" if near else "neutral")

    ud = m["updown_vol"]
    if ud is not None and ud >= 1.3:
        add("accumulation", f"accumulation: {ud:.1f}x more volume on up days (50 days)", "bull")
    elif ud is not None and ud <= 0.77:
        add("distribution", f"distribution: {1 / ud:.1f}x more volume on down days (50 days)", "bear")

    if m["rs_line"] == "high" and (m["rs3"] or 0) > 0:
        add("rs_leader", f"leading the market: {m['rs3']:+.0f} pts vs SPY over 3 months, ratio at a 6-month high", "bull")
    elif m["rs_line"] == "low" and (m["rs3"] or 0) < 0:
        add("rs_laggard", f"lagging the market: {m['rs3']:+.0f} pts vs SPY over 3 months, ratio at a 6-month low", "bear")

    if m["dollar_vol"] < ILLIQUID_USD:
        add("illiquid", f"thinly traded (about ${m['dollar_vol'] / 1000:,.0f}k a day): use limit orders", "neutral")
    return out


BULL_EVENTS = {"breakout", "reclaim200", "golden_cross", "high52", "gap_up"}
BEAR_EVENTS = {"breakdown", "lost200", "death_cross", "low52", "gap_down"}


def score(m):
    """0-100 'is this a reasonable entry'. 50 is neutral. Returns the score and the reason
    for every point, so a number can always be traced back to the chart."""
    why, s = [], 50
    def pt(x, text):
        nonlocal s
        if x:
            s += x
            why.append(f"{x:+d} {text}")
    g, up, r, p50 = m["golden"], m["s50_rising"], m["rsi"], m["d50"]
    d200 = m["d200"] if m["d200"] is not None else p50
    keys = {x["key"] for x in m["signals"]}
    # long trend
    pt(10 if g else (-7 if g is False else 0), "50-day above the 200-day" if g else "50-day below the 200-day")
    pt(6 if up else -6, "50-day rising" if up else "50-day falling")
    if m["s200_rising"] is not None:
        pt(3 if m["s200_rising"] else -3, "200-day rising" if m["s200_rising"] else "200-day falling")
    pt({"advancing": 3, "declining": -3}.get(m["weekly"], 0), f"weekly trend {m['weekly']}")
    pt(-10 if d200 < -30 else (-5 if d200 < 0 else 0), f"{d200:+.0f}% vs the 200-day")
    # where the price sits
    pt(8 if -8 <= p50 <= 2 else 0, "near the 50-day (a dip, not a spike)")
    if "stretched" in keys:
        pt(-6, "stretched above the 50-day")
    elif p50 > 15:
        pt(-4, f"{p50:+.0f}% above the 50-day")
    if 38 <= r <= 58:
        pt(6, f"RSI {r} is calm")
    elif r >= 72:
        pt(-6, f"RSI {r} is hot")
    elif r < 38:
        pt(3 if g else -3, f"RSI {r} is low" + (" in an uptrend" if g else " with no uptrend behind it"))
    # momentum and strength against the market
    pt(5 if (m["m3"] or 0) > 0 else -5, f"3-month return {m['m3'] if m['m3'] is not None else 0:+.0f}%")
    if m["rs3"] is not None:
        pt(5 if m["rs3"] > 5 else (-5 if m["rs3"] < -10 else 0), f"{m['rs3']:+.0f} pts vs SPY over 3 months")
    # structure and volume
    pt(4 if "higher_lows" in keys else (-4 if "lower_highs" in keys else 0),
       "higher swing lows" if "higher_lows" in keys else "lower swing highs")
    pt(3 if "accumulation" in keys else (-3 if "distribution" in keys else 0),
       "more volume on up days" if "accumulation" in keys else "more volume on down days")
    # fresh events (count once each way)
    if keys & BULL_EVENTS or m["setup"] == "turning up":
        pt(5, "fresh bullish event: " + ", ".join(sorted(keys & BULL_EVENTS) or ["turning up"]))
    if keys & BEAR_EVENTS:
        pt(-8, "fresh bearish event: " + ", ".join(sorted(keys & BEAR_EVENTS)))
    pt(-5 if "illiquid" in keys else 0, "thinly traded")
    return max(0, min(100, s)), why


def levels(m, h, lo, highs, lows):
    """Reference levels from the chart: what would confirm, where the idea is wrong, what's overhead."""
    p, atr = m["price"], m["atr"]
    prior_high = max(h[-21:-1])
    below = [x for _, x in lows if x < p]
    above = [x for _, x in highs if x > p * 1.01]
    support = max(below) if below else min(lo[-20:])
    resistance = min(above) if above else (m["hi52"] if m["hi52"] > p * 1.01 else None)
    if m["d50"] < 0 and (m["golden"] is False or not m["s50_rising"]):
        trigger, what = m["sma50"], "close back above the 50-day"
    elif p > prior_high:
        trigger, what = prior_high, "already above its 20-day high (hold above it)"
    elif resistance and resistance < prior_high:
        trigger, what = resistance, "break above the last swing high"
    else:
        trigger, what = prior_high, "break above the 20-day high"
    stop = min(lo[-10:]) - 0.25 * atr
    if p - stop < atr:
        stop = p - 1.5 * atr
    elif p - stop > 3.5 * atr:
        stop = p - 3 * atr
    stop = max(stop, 0.01)
    risk = p - stop
    return dict(trigger=round(trigger, 2), trigger_what=what, stop=round(stop, 2),
                risk_pct=round(risk / p * 100, 1), support=round(support, 2),
                resistance=round(resistance, 2) if resistance else None,
                rr=round((resistance - p) / risk, 1) if resistance and risk > 0 else None)


# ------------------------------------------------------------------ universe
def scan(tickers, workers=5, bench=BENCH):
    """Fetch and analyze every ticker. Returns (metrics by ticker, errors by ticker,
    the benchmark's own metrics or None)."""
    tickers = list(dict.fromkeys(tickers))
    bars, out, errs = {}, {}, {}
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(fetch_chart, t): t for t in dict.fromkeys(tickers + [bench])}
        for f in cf.as_completed(futs):
            t = futs[f]
            try:
                bars[t] = bars_from_chart(f.result())
            except Exception as e:  # noqa: BLE001
                errs[t] = str(e)[:80]
    bm = dict(zip(bars[bench]["d"], bars[bench]["c"])) if bench in bars else None
    for t in tickers:
        if t in bars:
            try:
                out[t] = analyze(t, bars[t], bm)
            except Exception as e:  # noqa: BLE001
                errs[t] = str(e)[:80]
    bench_m = out.get(bench)
    if bench_m is None and bench in bars:
        try:
            bench_m = analyze(bench, bars[bench])
        except Exception:  # noqa: BLE001
            pass
    if bench not in tickers:
        errs.pop(bench, None)
    return out, errs, bench_m


def market(px, b=None):
    """Market backdrop: the benchmark's trend (b = its metrics) plus breadth across what
    was scanned. Breadth needs 20+ names to mean anything, so small scans leave it out."""
    ms = list(px.values())
    regime = a50 = a200 = None
    parts = []
    if b:
        if (b["d200"] or 0) > 0 and b["s50_rising"]:
            regime = "risk-on"
        elif (b["d200"] or 0) < 0 and not b["s50_rising"]:
            regime = "risk-off"
        else:
            regime = "mixed"
        d200 = "" if b["d200"] is None else f"{b['d200']:+.0f}% vs its 200-day, "
        parts.append(f"{b['t']} {b['setup']} ({d200}weekly {b['weekly']}): {regime}.")
    if len(ms) >= 20:
        a50 = round(sum(1 for m in ms if m["d50"] > 0) / len(ms) * 100)
        with200 = [m for m in ms if m["d200"] is not None]
        a200 = round(sum(1 for m in with200 if m["d200"] > 0) / len(with200) * 100) if with200 else None
        parts.append(f"Breadth: {a50}% of {len(ms)} scanned names above their 50-day"
                     + (f", {a200}% above their 200-day." if a200 is not None else "."))
    if not parts:
        return None
    return dict(regime=regime, above50=a50, above200=a200, n=len(ms), text=" ".join(parts))


def fresh(m, days=3):
    """Signals that happened in the last few sessions."""
    return [s for s in m["signals"] if s["ago"] is not None and s["ago"] <= days]


def default_tickers():
    def load(path, default):
        try:
            with open(os.path.join(ROOT, path)) as f:
                return json.load(f)
        except FileNotFoundError:
            return default
    pf = load("trader/portfolio.json", {"positions": []})
    wl = load("trader/watchlist.json", {"tickers": {}})["tickers"]
    recs = load("trader/recommendations.json", {"recommendations": []})["recommendations"]
    held = [p["ticker"] for p in pf.get("positions", [])]
    return list(dict.fromkeys(held + list(wl) + [r["ticker"] for r in recs])), set(held)


# ------------------------------------------------------------------ output
MARK = {"bull": "+", "bear": "-", "neutral": "·"}


def ago_text(s):
    """' (Fri Nov 13)' for a dated signal, '' for a standing condition."""
    return "" if not s.get("date") else dt.date.fromisoformat(s["date"]).strftime(" (%a %b %-d)")


def explain(m):
    f = lambda x, suf="": "n/a" if x is None else f"{x}{suf}"
    L = [f"{m['t']}  {m['name']}",
         f"  ${m['price']:,.2f} ({m['chg1d']:+.2f}% on the day) as of {m['asof']}" + ("  [session still open]" if m["partial"] else ""),
         f"  Setup: {m['setup']}   Score: {m['score']}   Weekly: {f(m['weekly'])}",
         "",
         f"  Trend     vs 50-day {m['d50']:+.1f}% ({'rising' if m['s50_rising'] else 'falling'})   "
         f"vs 200-day {f(m['d200'], '%')}   50 above 200: {f(m['golden'])}",
         f"  Range     52-week ${m['lo52']:,.2f} to ${m['hi52']:,.2f}   {m['offhi']:+.1f}% off the high   {m['pos52']}% of the way up",
         f"  Returns   1w {f(m['w1'], '%')}   1m {f(m['m1'], '%')}   3m {f(m['m3'], '%')}   6m {f(m['m6'], '%')}   12m {f(m['y1'], '%')}",
         f"  vs SPY    3m {f(m['rs3'], ' pts')}   6m {f(m['rs6'], ' pts')}   ratio at 6-month: {f(m['rs_line'])}",
         f"  Heat      RSI {m['rsi']}   ATR {m['atr_pct']}% a day   {f(m['ext_atr'])} ATRs from the 50-day   20-day volatility {m['vol20']}%",
         f"  Volume    5-day vs 50-day {f(m['volx'], 'x')}   up/down volume {f(m['updown_vol'], 'x')}   about ${m['dollar_vol'] / 1e6:,.1f}M traded a day",
         "", "  Signals"]
    L += [f"    {MARK[s['side']]} {s['text']}{ago_text(s)}" for s in m["signals"]] or ["    none"]
    L += ["", "  Score, point by point (starts at 50)"] + [f"    {w}" for w in m["why"]]
    L += ["", "  Reference levels (from the chart, not orders)",
          f"    Trigger     ${m['trigger']:,.2f}  {m['trigger_what']}",
          f"    Stop        ${m['stop']:,.2f}  ({m['risk_pct']}% below the price: under the 10-day low, sized by ATR)",
          f"    Support     ${m['support']:,.2f}",
          f"    Resistance  {'none overhead in 52 weeks' if not m['resistance'] else '$' + format(m['resistance'], ',.2f')}"
          + (f"   room to it vs risk to the stop: {m['rr']}" if m["rr"] is not None else "")]
    return "\n".join(L)


def table(ms, held=()):
    L = [f"{'Ticker':<7}{'Price':>10} {'Day':>7}  {'Score':>5}  {'Setup':<34} {'RSI':>3} {'v50d':>6} {'v200d':>6} {'vsSPY':>6}  Signals"]
    for m in ms:
        sig = "; ".join(f"{MARK[s['side']]}{s['key']}" for s in m["signals"])
        z = lambda x: "n/a" if x is None else f"{x:+.0f}%"
        L.append(f"{m['t'] + ('*' if m['t'] in held else ''):<7}{m['price']:>10,.2f} {m['chg1d']:>+6.1f}%  {m['score']:>5}  "
                 f"{m['setup']:<34} {m['rsi']:>3} {z(m['d50']):>6} {z(m['d200']):>6} {z(m['rs3']):>6}  {sig}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="?", help="comma-separated tickers (default: holdings + watchlist + recommendations)")
    ap.add_argument("out", nargs="?", help="write the full result to this JSON file")
    ap.add_argument("--explain", metavar="TICKER", help="show every number, signal and score point for one ticker")
    ap.add_argument("--signal", metavar="WORD", help="only tickers with a signal whose key or text contains WORD")
    ap.add_argument("--fresh", action="store_true", help="only tickers with a signal in the last 3 sessions")
    ap.add_argument("--min-score", type=int, default=0)
    ap.add_argument("--top", type=int, default=0, help="show only the best N")
    ap.add_argument("--vault", action="store_true",
                    help="write the results into the Obsidian vault (notes/tickers, Home.md; see scripts/vault.py)")
    a = ap.parse_args(argv)

    held = set()
    if a.explain:
        tickers = [a.explain.upper()]
    elif a.tickers:
        tickers = [t.strip().upper() for t in a.tickers.split(",") if t.strip()]
    else:
        tickers, held = default_tickers()
    px, errs, bench_m = scan(tickers)
    if a.vault and px:
        import vault  # noqa: PLC0415  (scripts/vault.py)
        vault.build(px=px, market=market(px, bench_m))

    if a.explain:
        for t in tickers:
            print(explain(px[t]) if t in px else f"{t}: {errs.get(t, 'no data')}")
        return 0 if px else 1

    ms = sorted(px.values(), key=lambda m: -m["score"])
    if a.signal:
        w = a.signal.lower()
        ms = [m for m in ms if any(w in s["key"] or w in s["text"].lower() for s in m["signals"])]
    if a.fresh:
        ms = [m for m in ms if fresh(m)]
    ms = [m for m in ms if m["score"] >= a.min_score]
    if a.top:
        ms = ms[:a.top]

    mk = market(px, bench_m)
    if mk:
        print(mk["text"] + "\n")
    print(table(ms, held) if ms else "No tickers match.")
    if held:
        print("\n* = you hold it")
    new = [(m, s) for m in ms for s in fresh(m)]
    if new:
        print("\nSignals in the last 3 sessions")
        for m, s in new:
            print(f"  {MARK[s['side']]} {m['t']}: {s['text']}{ago_text(s)}")
    if errs:
        print("\nCould not fetch: " + ", ".join(f"{t} ({e})" for t, e in sorted(errs.items())))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(dict(run=dt.datetime.now(ET).strftime("%Y-%m-%d %H:%M ET"), market=mk,
                           tickers=px, errors=errs), f, indent=1)
        print(f"\nSaved {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
