#!/usr/bin/env python3
"""Daily portfolio check. Standard library only, free data, no API keys.

    python3 scripts/daily.py              # full run: prices, news, checks, report
    python3 scripts/daily.py --no-news    # prices and checks only (fast)
    python3 scripts/daily.py --quiet      # write files, print only the summary

What it does
  1. Prices: two years of daily bars per ticker from Yahoo's chart API, for your
     holdings (trader/portfolio.json), your watchlist (trader/watchlist.json)
     and anything named in trader/recommendations.json.
  2. Setups: scripts/scan.py reads two years of bars per ticker and SPY. It
     gives a plain-English setup label (uptrend, pullback in uptrend, near
     highs, turning up, oversold, downtrend, sideways), a 0-100 entry score
     with its reasons, signals (breakouts and breakdowns with volume, 50/200-day
     reclaims and losses, golden and death crosses, gaps, oversold bounces, RSI
     divergence, squeezes, swing structure, accumulation, strength vs SPY), the
     weekly stage, and reference trigger / stop / resistance levels.
  3. Portfolio: values each position, weights by bucket and theme, and checks
     them against trader/framework.json (bucket ranges, per-stock caps, an
     optional conviction slot, the theme cap, cash floor, wash-sale windows).
  4. Recommendations: checks each call in trader/recommendations.json against
     today's price (buy zone hit, review/stop line broken, take-profit hit,
     catalyst in the next 7 days, call overdue for review) and flags calls the
     data now argues against (e.g. "add" while the trend broke down).
  5. News: headlines for every ticker and SEC filings for holdings and every stock
     with a call (scripts/news.py). Headlines are scored for relevance (does it name
     the company?) and tone (keyword based, a lead not a verdict).
  6. Catch-up: if days were missed, every close and filing since the last run is
     checked, so a trigger that fired in between still shows up.

Writes
  reports/daily/YYYY-MM-DD.md    the report (the website renders it)
  reports/daily/YYYY-MM-DD.json  everything, machine-readable
  reports/daily/latest.json      copy of today's json
  news/latest.json, news/YYYY-MM-DD.json   headlines for the website's News tab
  Home.md, notes/                the Obsidian vault (scripts/vault.py), rebuilt at the end

It never places or drafts orders. Education and tooling, not financial advice.
"""
import argparse
import html
import datetime as dt
import json
import os
import re
import shutil
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import news as feeds  # noqa: E402  (headlines and SEC filings)
import scan  # noqa: E402  (the setup engine: prices, labels, signals, scores, levels)
import vault  # noqa: E402  (the Obsidian notes)
from scan import pct  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ET = ZoneInfo("America/New_York")
P = lambda *a: os.path.join(ROOT, *a)


def load(path, default=None):
    try:
        with open(P(path)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(P(path)), exist_ok=True)
    tmp = P(path) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False, default=str)
    os.replace(tmp, P(path))


# ------------------------------------------------------------------ news
POS = r"\b(beats?|beat estimates|tops|record|raises?|raised|upgrades?d?|outperform|wins?|awarded|contract|order|partnership|approv\w+|surges?|soars?|jumps?|rall(y|ies)|breakout|profit(able)?|accelerat\w+|buy rating)\b"
NEG = r"\b(miss(es|ed)?|cuts?|lowers?|downgrades?d?|underperform|lawsuit|probe|investigation|offering|dilut\w+|delay(s|ed)?|slips?|plunges?|sinks?|tumbles?|falls?|drops?|retreats?|loss(es)?|warns?|recall|halt\w*|outage|resign\w*|exit|scandal|short seller|bankrupt\w*|default)\b"


def tone(text):
    p, n = len(re.findall(POS, text, re.I)), len(re.findall(NEG, text, re.I))
    return "+" if p > n else ("-" if n > p else "")


def name_keys(t, name):
    """Words that show a headline is really about this company."""
    keys = {t.upper()}
    base = re.sub(r"[,.]|\b(Inc|Corp|Corporation|Holdings?|Technologies|Technology|Co|Company|Ltd|plc|Group|Class [A-Z]|N\.?V|SE|Trust|ETF|iShares|Core)\b", " ", name or "", flags=re.I)
    words = [w for w in base.split() if len(w) > 2]
    if words:
        keys.add(words[0])
        if len(words) > 1:
            keys.add(" ".join(words[:2]))
    return keys


def news(holdings, watch, called, px, since):
    """Headlines for everything; filings for holdings and any stock with a call."""
    cfg = load("trader/config.json", {})
    sec = list(dict.fromkeys(holdings + called))
    raw, notes = feeds.collect(list(dict.fromkeys(holdings + watch)), sec, since, cfg.get("sec_user_agent"))
    insider = {}   # one line per company instead of dozens of Form 4s
    for it in raw:
        if it.get("form", "").split("/")[0] in ("4", "144"):
            insider.setdefault(it["ticker"], []).append(it)
    for t, lst in insider.items():
        lst[0]["title"] = f"{len(lst)} insider filing{'s' if len(lst) > 1 else ''} (Form 4 or 144), newest {(lst[0]['time'] or '')[:10]}"
        lst[0]["new"] = any(x["new"] for x in lst)
        drop = {id(x) for x in lst[1:]}
        raw = [x for x in raw if id(x) not in drop]
    items, seen = [], set()
    for it in raw:
        title, summary = html.unescape(it["title"]), html.unescape(it["summary"])
        t = it["ticker"]
        k = (t, it["link"] if it["kind"] == "filing" else re.sub(r"\W+", "", title.lower())[:80])
        if k in seen:
            continue
        seen.add(k)
        text = f"{title} {summary}"
        keys = name_keys(t, px.get(t, {}).get("name"))
        direct = it["kind"] == "filing" or any(re.search(r"\b" + re.escape(x) + r"\b", text, re.I) for x in keys)
        items.append(dict(ticker=t, kind=it["kind"], source=it["source"], title=title, summary=summary[:280], link=it["link"],
                          time=it["time"], tags=it["tags"], important=it["important"], items8k=it["items"], new=it["new"],
                          direct=direct, tone="" if it["kind"] == "filing" else tone(text), holding=t in holdings))
    return items, notes


# ------------------------------------------------------------------ portfolio
def portfolio_check(pf, fw, wl, px, today):
    cash = pf.get("cash", 0)
    rows = []
    for pos in pf.get("positions", []):
        t, sh = pos["ticker"], float(pos["shares"])
        cost = sum(l["cost"] for l in pos.get("lots", []))
        price = px.get(t, {}).get("price")
        mv = sh * price if price else None
        meta = wl.get(t, {})
        rows.append(dict(t=t, shares=sh, cost=round(cost, 2), avg=round(cost / sh, 4) if sh else None,
                         price=price, mv=round(mv, 2) if mv else None,
                         pnl=round(mv - cost, 2) if mv else None, pnl_pct=round(pct(mv, cost), 1) if mv else None,
                         bucket=meta.get("bucket", "small"), theme=meta.get("theme"),
                         lots=pos.get("lots", [])))
    opts, opt_flags = [], []
    for o in pf.get("options", []):   # "mark" = price per share from the broker; Yahoo's free feed has no option prices
        name = f"{o.get('underlying')} {o.get('expiry')} {o.get('strike')} {o.get('type')}"
        n = o.get("contracts", 0)
        if (o.get("expiry") or "9999") < today:
            opt_flags.append(("high", f"Option {name} has expired: record what happened to it (expired, assigned or closed)"))
        elif o.get("mark") is None:
            opt_flags.append(("info", f"Option {name} ({n:+g}) isn't in the account value: no price on file"))
        else:
            opts.append(dict(name=name, contracts=n, mv=round(n * 100 * o["mark"], 2)))
    nav = cash + sum(r["mv"] or 0 for r in rows) + sum(o["mv"] for o in opts)
    for r in rows:
        r["w"] = round((r["mv"] or 0) / nav * 100, 1) if nav else 0
    buckets = {k: 0.0 for k in fw["buckets"]}
    for r in rows:
        buckets[r["bucket"]] = buckets.get(r["bucket"], 0) + r["w"]
    buckets["cash"] = round(cash / nav * 100, 1) if nav else 0
    themes = {}
    for r in rows:
        if r["theme"] and r["bucket"] in fw.get("theme_buckets", ["small"]):
            themes[r["theme"]] = round(themes.get(r["theme"], 0) + r["w"], 1)

    flags = list(opt_flags)
    margin = float(fw.get("cap_margin_pts") or 0)  # caps tolerate this many points over (whole shares, drift)
    for k, b in fw["buckets"].items():
        w = round(buckets.get(k, 0), 1)
        lo, hi = b["target"]
        if b.get("min") is not None and w < b["min"]:
            flags.append(("high" if k != "core" or w < b["min"] else "info", f"{b['label']} {w}% is below its {b['min']}% floor (target {lo}-{hi}%)"))
        elif b.get("max") is not None and w > b["max"] + margin:
            flags.append(("high", f"{b['label']} {w}% is over its {b['max']}% limit (+{margin:g} pt margin)"))
        elif b.get("max") is not None and w > b["max"]:
            flags.append(("info", f"{b['label']} {w}% is over its {b['max']}% limit but inside the {margin:g}-point margin"))
        elif not lo <= w <= hi:
            flags.append(("info", f"{b['label']} {w}% is outside its {lo}-{hi}% target"))
    slot = fw.get("conviction_slot") or {}
    for r in rows:
        cap = slot["max"] if r["t"] == slot.get("ticker") else fw["per_stock_max"].get(r["bucket"], 10)
        r["cap"] = cap
        if r["w"] > cap + margin:
            excess = (r["w"] - cap) / 100 * nav
            n = int(-(-excess // r["price"])) if r["price"] else 0
            flags.append(("high", f"{r['t']} is {r['w']}% of the account, over its {cap}% cap plus the {margin:g}-point margin (about {n} shares / ${excess:,.0f} over the cap)"))
        elif r["w"] > cap:
            flags.append(("info", f"{r['t']} is {r['w']}% of the account, over its {cap}% cap but inside the {margin:g}-point margin (rule break above {cap + margin:g}%)"))
    for th, w in themes.items():
        if w > fw["theme_max"] + margin:
            flags.append(("high", f"Theme '{fw['themes'].get(th, th)}' is {w}% of the account, over the {fw['theme_max']}% theme cap plus the {margin:g}-point margin"))
        elif w > fw["theme_max"]:
            flags.append(("info", f"Theme '{fw['themes'].get(th, th)}' is {w}% of the account, over the {fw['theme_max']}% theme cap but inside the {margin:g}-point margin"))
    for ws in fw.get("wash_sale", []):
        if today <= ws["until"]:
            flags.append(("info", f"Wash-sale window until {ws['until']}: {', '.join(ws['tickers'])} ({ws.get('note', '')})"))
    return dict(nav=round(nav, 2), cash=round(cash, 2), positions=rows,
                buckets={k: round(v, 1) for k, v in buckets.items()}, themes=themes, options=opts, flags=flags)


# ------------------------------------------------------------------ recommendations
def missed(r, m, since):
    """Triggers that fired on a close after the last check but before today's price.
    Only closes after the call was set count, so an old price can't set off a new call."""
    start = max(since or "9999", r.get("set") or "")
    past = [(d, c) for d, c in (m.get("recent") or [])[:-1] if d > start]
    out = {}
    for k, hit, text in (("buy_above", lambda c, x: c >= x, "closed above the buy trigger"),
                         ("review_below", lambda c, x: c < x, "closed below the review line"),
                         ("take_profit_above", lambda c, x: c >= x, "closed above the take-profit")):
        if r.get(k):
            first = next((d for d, c in past if hit(c, r[k])), None)
            if first:
                gap = pct(m["price"], r[k])
                out[k] = ("action", f"{text} ${r[k]} on {first}, between checks. Now ${m['price']:,.2f} ({gap:+.1f}% from it)")
    return out


def rec_check(recs, px, news_items, today, since=None):
    out = []
    t0 = dt.date.fromisoformat(today)
    for r in recs:
        t = r["ticker"]
        m = px.get(t)
        alerts = []
        price = m["price"] if m else None
        if price:
            z = r.get("buy_zone")
            buyer = r.get("stance") in ("buy", "add")
            if z and z[0] <= price <= z[1]:
                alerts.append(("action" if buyer else "near", f"in {'buy' if buyer else 'watch'} zone ${z[0]}-${z[1]}"))
            elif z and price < z[0]:
                alerts.append(("watch", f"below the buy zone (${z[0]}-${z[1]}): wait for it to stabilise"))
            elif z and price <= z[1] * 1.03:
                alerts.append(("near", f"within 3% of buy zone top ${z[1]}"))
            if r.get("buy_above") and price >= r["buy_above"]:
                alerts.append(("action", f"broke out above ${r['buy_above']}: entry trigger"))
            if r.get("review_below") and price < r["review_below"]:
                alerts.append(("action", f"broke the review line ${r['review_below']}: thesis check / exit"))
            elif r.get("review_below") and price < r["review_below"] * 1.05:
                alerts.append(("near", f"within 5% of review line ${r['review_below']}"))
            if r.get("take_profit_above") and price >= r["take_profit_above"]:
                alerts.append(("action", f"hit take-profit ${r['take_profit_above']}: trim"))
            late = missed(r, m, since)
            if late:  # the dated line says more than "broke out above X", so it replaces it
                alerts = [x for x in alerts if not any(f"${r[k]}:" in x[1] for k in late)] + list(late.values())
            stance = r.get("stance", "")
            if stance in ("buy", "add") and m["setup"].startswith(("downtrend", "oversold downtrend")):
                alerts.append(("check", f"stance '{stance}' but trend is '{m['setup']}'"))
            if stance in ("hold", "add", "buy") and m["chg1d"] is not None and m["chg1d"] <= -8:
                alerts.append(("check", f"fell {m['chg1d']}% today: read the news"))
        else:
            alerts.append(("check", "no price today"))
        by_date = {}   # several notes about one date (the same meeting, updated) become one alert: the newest
        for c in r.get("catalysts", []):
            by_date.setdefault(c.get("date"), []).append(c)
        for same in by_date.values():
            c = dict(same[-1])
            if len(same) > 1:
                c["what"] = f"{c['what']} (+{len(same) - 1} more)"
            try:
                days = (dt.date.fromisoformat(c["date"]) - t0).days
            except Exception:  # noqa: BLE001
                continue
            if 0 <= days <= 7:
                alerts.append(("near", f"catalyst in {days}d ({c['date']}): {c['what']}"))
        if r.get("review_by") and r["review_by"] < today:
            alerts.append(("check", f"call overdue for review (was due {r['review_by']})"))
        mine = [n for n in news_items if n["ticker"] == t and n["direct"] and n["new"]]
        for n in [n for n in mine if n["important"]][:3]:
            alerts.append(("check", f"new filing: {n['title']}"))
        neg = [n for n in mine if n["tone"] == "-" and not n["important"]]
        if neg:
            more = f" (+{len(neg) - 1} more)" if len(neg) > 1 else ""
            alerts.append(("news", f"− {neg[0]['title'][:90]}{more}"))
        out.append(dict(r, price=price, setup=m["setup"] if m else None, score=m["score"] if m else None, alerts=alerts))
    return out


# ------------------------------------------------------------------ report
def fmt(x, d=2, pre="$"):
    return "n/a" if x is None else f"{pre}{x:,.{d}f}"


def spark(vals, width=14):
    bars = "▁▂▃▄▅▆▇█"
    if not vals:
        return ""
    v = vals[-width * 4::4] if len(vals) >= width * 4 else vals
    lo, hi = min(v), max(v)
    return "".join(bars[int((x - lo) / (hi - lo) * 7) if hi > lo else 3] for x in v)


def sig_text(s):
    return f"{scan.MARK[s['side']].replace('-', '−')} {s['text']}{scan.ago_text(s)}"


def changes_section(w, pc, recs, px, items, prev):
    """What is different since the last check: the part to read first."""
    w("## What changed\n")
    old = (prev or {}).get("prices", {})
    if not old:
        w("This is the first check, so there's nothing to compare with yet.\n")
    else:
        w(f"Since the last check on {prev['date']}:\n")
    lines = []
    for r in recs:
        lines += [f"- **{r['ticker']}** {a[1]}" for a in r["alerts"] if a[0] == "action"]
    for r in pc["positions"]:
        o, m = old.get(r["t"]), px.get(r["t"])
        if o and m:
            move = pct(m["price"], o["price"])
            if abs(move) >= 5 or o["setup"] != m["setup"]:
                lines.append(f"- **{r['t']}** (held) {move:+.1f}% to {fmt(m['price'])}"
                             + (f", trend went from '{o['setup']}' to '{m['setup']}'" if o["setup"] != m["setup"] else ""))
    lines += [f"- **{n['ticker']}** [{n['title']}]({n['link']})" for n in items if n["kind"] == "filing" and n["important"] and n["new"]][:15]
    for line in lines or ["- Nothing that needs a decision."]:
        w(line)
    w("")


def signals_section(w, pc, recs, px, mk):
    """Fresh events across everything scanned, and the full signal list for each holding."""
    w("## Signals\n")
    if mk:
        w(f"**Market:** {mk['text']}\n")
    w("+ bullish, − bearish, · neutral. Dates are the session it happened. Chart facts, not advice.\n")
    held = [r["t"] for r in sorted(pc["positions"], key=lambda r: -(r["mv"] or 0)) if r["t"] in px]
    if held:
        w("**Your holdings**\n")
        for t in held:
            m = px[t]
            sig = "; ".join(sig_text(s) for s in m["signals"]) or "no signals"
            w(f"- **{t}** {m['setup']} ({m['score']}), weekly {m['weekly'] or 'n/a'}: {sig}")
        w("")
    watched = {r["ticker"] for r in recs}
    lines, rest = [], []
    for t, m in sorted(px.items(), key=lambda kv: -kv[1]["score"]):
        new = [] if t in held else scan.fresh(m)
        if not new:
            continue
        if any(s["side"] != "bear" for s in new) or t in watched or m["score"] >= 50:
            lines.append(f"- **{t}** ({m['score']}): " + "; ".join(sig_text(s) for s in new))
        else:  # weak chart getting weaker: name it, skip the detail
            rest.append(t)
    if lines or rest:
        w("**Watchlist, last 3 sessions**\n")
        for line in lines:
            w(line)
        if rest:
            w(f"- Only bearish signals, all scoring under 50: {', '.join(rest)}")
        w("")


def levels_section(w, px, held):
    """Reference levels for the watchlist names with the best setups."""
    ms = sorted((m for t, m in px.items() if t not in held and m["score"] >= 65), key=lambda m: -m["score"])
    if not ms:
        return
    w("### Reference levels (score 65+)\n")
    w("Trigger = what would confirm. Stop = under the 10-day low, sized by ATR. "
      "Reward:risk = room to resistance divided by risk to the stop. From the chart, not orders.\n")
    w("| Ticker | Score | Trigger | Stop (risk) | Resistance | Reward:risk |")
    w("|---|---|---|---|---|---|")
    for m in ms:
        res = fmt(m["resistance"]) if m["resistance"] else "none overhead"
        w(f"| {m['t']} | {m['score']} | {fmt(m['trigger'])} {m['trigger_what']} | {fmt(m['stop'])} ({m['risk_pct']}%) | "
          f"{res} | {m['rr'] if m['rr'] is not None else 'n/a'} |")
    w("")


def report(today, now, pc, recs, px, errs, items, notes, wl, fw, mk=None, prev=None):
    L = []
    w = L.append
    w(f"# Daily check: {dt.date.fromisoformat(today).strftime('%a %b %-d, %Y')}\n")
    w(f"Run {now}. Prices from Yahoo (may be 15 min delayed). Headlines are leads, not facts. Not financial advice.\n")

    high = [f for f in pc["flags"] if f[0] == "high"]
    acts = [(r["ticker"], a) for r in recs for a in r["alerts"] if a[0] in ("action", "check")]
    w("## Summary\n")
    w(f"- **Account:** {fmt(pc['nav'])} · cash {fmt(pc['cash'])} ({pc['buckets'].get('cash', 0)}%)")
    w(f"- **Rule breaks:** {len(high) or 'none'}" + ("" if not high else " (see Framework)"))
    w(f"- **Recommendation alerts:** {len(acts) or 'none'}")
    w(f"- **New headlines on holdings:** {sum(1 for n in items if n['holding'] and n['new'] and n['direct'])}"
      f" · important filings: {sum(1 for n in items if n['kind'] == 'filing' and n['important'] and n['new'])}\n")

    changes_section(w, pc, recs, px, items, prev)

    w("## Holdings\n")
    w("| Ticker | Shares | Price | Day | Value | Weight / cap | P&L | Trend |")
    w("|---|---|---|---|---|---|---|---|")
    for r in sorted(pc["positions"], key=lambda r: -(r["mv"] or 0)):
        m = px.get(r["t"], {})
        w(f"| {r['t']} | {r['shares']:g} | {fmt(r['price'])} | {m.get('chg1d', 0):+.1f}% | {fmt(r['mv'], 0)} | "
          f"{r['w']}% / {r['cap']}% | {fmt(r['pnl'], 0)} ({r['pnl_pct']:+.0f}%) | {m.get('setup', 'n/a')} |")
    w("")

    w("## Framework\n")
    w("| Bucket | Now | Target |")
    w("|---|---|---|")
    for k, b in fw["buckets"].items():
        w(f"| {b['label']} | {pc['buckets'].get(k, 0)}% | {b['target'][0]}-{b['target'][1]}% |")
    for th, v in pc["themes"].items():
        w(f"| Theme: {fw['themes'].get(th, th)} | {v}% | max {fw['theme_max']}% |")
    w("")
    for lvl, msg in pc["flags"]:
        w(f"- {'**⚠** ' if lvl == 'high' else ''}{msg}")
    w("")

    signals_section(w, pc, recs, px, mk)

    w("## Recommendations vs today's data\n")
    if not recs:
        w("No recommendations on file (trader/recommendations.json).\n")
    else:
        w("| Ticker | Call | Price | Trend (score) | Alerts |")
        w("|---|---|---|---|---|")
        for r in recs:
            al = "; ".join(f"{'**' + a[1] + '**' if a[0] == 'action' else a[1]}" for a in r["alerts"]) or "none"
            w(f"| {r['ticker']} | {r.get('stance', '')} | {fmt(r['price'])} | {r['setup']} ({r['score']}) | {al} |")
        w("")
        for r in recs:
            if r.get("thesis"):
                w(f"- **{r['ticker']} ({r.get('stance')})**: {r['thesis']}" + (f" *Risk:* {r['risks']}" if r.get("risks") else ""))
        w("")

    w("## Watchlist setups (best first)\n")
    w("Score = trend quality for an entry (50 neutral; above 70 = trend intact and not stretched). Your themes first.\n")
    held = {r["t"] for r in pc["positions"]}
    levels_section(w, px, held)
    groups = {}
    for t, m in px.items():
        if t in held:
            continue
        groups.setdefault(wl.get(t, {}).get("group", "Other"), []).append(m)
    for g in sorted(groups, key=lambda g: vault.group_rank(g, fw)):
        w(f"### {g}\n")
        w("| Ticker | Price | Setup | Score | RSI | vs 50d | vs 200d | Off high | 3 mo | Trend |")
        w("|---|---|---|---|---|---|---|---|---|---|")
        sp = lambda x: "n/a" if x is None else f"{x:+.0f}%"
        for m in sorted(groups[g], key=lambda m: -m["score"]):
            w(f"| {m['t']} | {fmt(m['price'])} | {m['setup']} | {m['score']} | {m['rsi']} | {sp(m['d50'])} | "
              f"{sp(m['d200'])} | {m['offhi']:.0f}% | {sp(m['m3'])} | {spark(m['spark'])} |")
        w("")
    if errs:
        w(f"Could not fetch: {', '.join(f'{t} ({e})' for t, e in sorted(errs.items()))}\n")

    w("## Headlines\n")
    w("Holdings first. ⚑ = SEC filing with an important item; tone (+/−) is keyword-based. Read the story before acting.\n")
    by = {}
    for n in items:
        if n["direct"]:
            by.setdefault(n["ticker"], []).append(n)
    tick_order = sorted(by, key=lambda t: (t not in held, t))
    for t in tick_order:
        lst = by[t][: (8 if t in held else 3)]
        w(f"**{t}**{' (held)' if t in held else ''}\n")
        for n in lst:
            mark = "⚑ " if n["important"] else ""
            tn = {"+": " (+)", "-": " (−)"}.get(n["tone"], "")
            when = (n["time"] or "")[:10]
            w(f"- {mark}[{n['title']}]({n['link']}){tn} · {n['source']} {when}")
        w("")
    if notes:
        w("Notes: " + "; ".join(str(x) for x in notes if x) + "\n")
    return "\n".join(L)


# ------------------------------------------------------------------ main
def last_check(today):
    """Date of the last check before today, so a second run today still covers the gap."""
    try:
        days = sorted(f[:10] for f in os.listdir(P("reports/daily")) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", f))
    except FileNotFoundError:
        return None
    return next((d for d in reversed(days) if d < today), None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-news", action="store_true")
    ap.add_argument("--hours", type=int, help="news look-back (default: since the last check, 3 to 30 days)")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    now_et = dt.datetime.now(ET)
    today, now = now_et.date().isoformat(), now_et.strftime("%Y-%m-%d %H:%M ET")
    pf = load("trader/portfolio.json", {"cash": 0, "positions": []})
    fw = load("trader/framework.json")
    if not fw:
        print("Not set up yet. Run /setup in Claude, or: python3 scripts/setup.py apply examples/answers.example.json", file=sys.stderr)
        return 2
    last = last_check(today)
    prev = (load(f"reports/daily/{last}.json") if last else None) or {}
    gap = (now_et.date() - dt.date.fromisoformat(last)).days if last else 0
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=a.hours or min(max(72, (gap + 1) * 24), 720))
    if gap > 3 and not a.quiet:
        print(f"Last check was {last}: catching up on {gap} days.", file=sys.stderr)
    wl = load("trader/watchlist.json", {"tickers": {}})["tickers"]
    recs = load("trader/recommendations.json", {"recommendations": []})["recommendations"]

    holdings = [p["ticker"] for p in pf["positions"]]
    tickers = list(dict.fromkeys(holdings + list(wl) + [r["ticker"] for r in recs]))
    if not a.quiet:
        print(f"Fetching prices for {len(tickers)} tickers...", file=sys.stderr)
    px, errs, bench = scan.scan(tickers)
    mk = scan.market(px, bench)

    items, notes = ([], ["news skipped (--no-news)"])
    cached = load("news/latest.json")
    if a.no_news and cached and cached.get("date") == today:
        items, notes = cached["items"], [f"headlines reused from the {cached['run']} run"]
    if not a.no_news:
        if not a.quiet:
            print("Fetching headlines and SEC filings...", file=sys.stderr)
        items, notes = news(holdings, [t for t in tickers if t in px], [r["ticker"] for r in recs], px, since)

    pc = portfolio_check(pf, fw, wl, px, today)
    rc = rec_check(recs, px, items, today, last)
    md = report(today, now, pc, rc, px, errs, items, notes, wl, fw, mk, prev)
    px = {t: {k: v for k, v in m.items() if k != "recent"} for t, m in px.items()}  # only needed for the catch-up

    os.makedirs(P("reports/daily"), exist_ok=True)
    with open(P(f"reports/daily/{today}.md"), "w") as f:
        f.write(f"---\nrun: {now}\n---\n{md}\n")
    data = dict(run=now, date=today, market=mk, portfolio=pc, recommendations=rc, prices=px, errors=errs)
    dump(f"reports/daily/{today}.json", data)
    shutil.copyfile(P(f"reports/daily/{today}.json"), P("reports/daily/latest.json"))
    if not a.no_news:
        nd = dict(run=now, date=today, holdings=holdings, report=f"reports/daily/{today}.md",
                  prices={t: {k: m[k] for k in ("price", "chg1d", "setup", "score", "name")} for t, m in px.items()},
                  items=[n for n in items if n["direct"]], notes=notes)
        dump(f"news/{today}.json", nd)
        dump("news/latest.json", nd)

    # terminal summary
    print(f"\nDaily check {now}: account {fmt(pc['nav'])}, cash {pc['buckets'].get('cash')}%")
    for lvl, msg in pc["flags"]:
        if lvl == "high":
            print(f"  RULE  {msg}")
    for r in rc:
        for lvl, msg in r["alerts"]:
            if lvl in ("action", "check"):
                print(f"  {lvl.upper():7}{r['ticker']}: {msg}")
    for t in holdings:
        for s in scan.fresh(px.get(t, {"signals": []})):
            print(f"  SIGNAL {t}: {sig_text(s)}")
    if mk:
        print(f"  Market: {mk['text']}")
    best = sorted((m for t, m in px.items() if t not in holdings), key=lambda m: -m["score"])[:8]
    print("  Top setups: " + ", ".join(f"{m['t']} {m['score']} ({m['setup']})" for m in best))
    print(f"  Report: reports/daily/{today}.md" + ("" if a.no_news else f" · headlines: {len([n for n in items if n['direct']])}"))
    try:  # the Obsidian vault is rebuilt from the files just written; a failure there never fails the check
        print(f"  Vault: {vault.build(quiet=True)} notes updated (Home.md)")
    except Exception as e:  # noqa: BLE001
        print(f"  Vault not rebuilt: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
