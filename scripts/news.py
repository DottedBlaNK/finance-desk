#!/usr/bin/env python3
"""Headlines and SEC filings for the daily check. Standard library only, no API keys.

    python3 scripts/news.py AAPL MSFT            # print what is new
    python3 scripts/news.py AAPL --hours 240     # look back ten days

Headlines come from Yahoo Finance's public RSS, one feed per ticker, several at a time.
Filings come from SEC EDGAR: one request per company returns every form type, so late-filing
notices, share offerings and insider trades are seen as well as 8-Ks and quarterly reports.

The SEC asks automated tools to say who is calling. Put a contact in trader/config.json
("sec_user_agent": "Your Name you@example.com"). Without one, filings are skipped with a note.

One slow or broken feed never stops the others: it becomes a note in the report.
A headline feed only holds the newest stories, so a long gap can still miss old headlines.
Filings don't have that limit.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as XML
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "trader/state/news.json")
CIKS = os.path.join(ROOT, "trader/state/ciks.json")
YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={}&region=US&lang=en-US"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_COMPANY = "https://data.sec.gov/submissions/CIK{}.json"
SEC_GAP = 0.15        # seconds between SEC requests (their limit is 10 a second)
KEEP_DAYS = 60
UTC = dt.timezone.utc

ITEMS_8K = {
    "1.01": "material agreement", "1.02": "agreement ended", "1.03": "bankruptcy", "1.05": "cybersecurity incident",
    "2.01": "acquisition or sale", "2.02": "earnings results", "2.03": "new debt", "2.04": "debt acceleration",
    "2.05": "restructuring", "2.06": "impairment", "3.01": "delisting notice", "3.02": "unregistered share sale",
    "3.03": "shareholder rights change", "4.01": "auditor change", "4.02": "past financials no longer reliable",
    "5.01": "change in control", "5.02": "director or officer change", "5.03": "bylaws change",
    "5.07": "shareholder vote", "7.01": "company statement", "8.01": "other event",
}
BIG_ITEMS = {"1.03", "1.05", "2.02", "2.04", "2.06", "3.01", "4.01", "4.02", "5.01", "5.02"}
# form prefix -> (plain meaning, always worth reading)
FORMS = [
    ("NT 10-", "says a report will be late", True), ("8-K", "event report", False),
    ("10-Q", "quarterly report", True), ("10-K", "annual report", True),
    ("20-F", "annual report", True), ("6-K", "event report", False),
    ("424B", "share or debt offering", True), ("S-1", "plans to sell shares", True), ("S-3", "may sell shares later", True),
    ("SC 13D", "holder with 5%+ and plans", True), ("SCHEDULE 13D", "holder with 5%+ and plans", True),
    ("SC 13G", "passive holder with 5%+", False), ("SCHEDULE 13G", "passive holder with 5%+", False),
    ("144", "insider plans to sell", False), ("4", "insider trade", False),
]


def form_info(form):
    for prefix, text, big in FORMS:
        if form == prefix or (prefix not in ("4", "144") and form.startswith(prefix)) or form == prefix + "/A":
            return text, big
    return None


def get(url, ua="Mozilla/5.0", timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(obj, f)
    os.replace(path + ".tmp", path)


def key(item_id):
    return hashlib.sha1(item_id.encode()).hexdigest()[:16]


# ------------------------------------------------------------------ parsing
def parse_rss(raw, ticker):
    out = []
    for it in XML.fromstring(raw).iter("item"):
        text = lambda tag: (it.findtext(tag) or "").strip()
        try:
            when = parsedate_to_datetime(text("pubDate")).astimezone(UTC)
        except (TypeError, ValueError):
            when = None
        out.append(dict(id="rss:" + (text("guid") or text("link")), ticker=ticker, kind="headline", source="Yahoo Finance",
                        title=text("title"), summary=text("description"), link=text("link"), time=when,
                        items=[], tags=[], important=False))
    return out


def parse_sec(data, ticker, since):
    """EDGAR's company JSON -> one item per filing worth knowing about."""
    r = data.get("filings", {}).get("recent", {})
    cik, name, out = str(data.get("cik", "")).lstrip("0"), data.get("name") or ticker, []
    col = lambda k, i: (r.get(k) or [""] * (i + 1))[i]
    for i, form in enumerate(r.get("form", [])):
        info = form_info(form)
        stamp = col("acceptanceDateTime", i) or col("filingDate", i)
        try:
            when = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
        if not info or when < since:
            continue
        codes = re.findall(r"\d\.\d\d", col("items", i) or "")
        labels = [ITEMS_8K[c] for c in codes if c in ITEMS_8K]
        acc = col("accessionNumber", i)
        out.append(dict(id="sec:" + acc, ticker=ticker, kind="filing", source="SEC EDGAR", form=form,
                        title=f"{name} filed {form}: {', '.join(labels) or info[0]}", summary="",
                        link=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{col('primaryDocument', i)}",
                        time=when, items=codes, tags=["earnings"] if "2.02" in codes else [],
                        important=info[1] or bool(set(codes) & BIG_ITEMS)))
    return out


# ------------------------------------------------------------------ fetching
def headlines(tickers, notes, workers=6):
    def one(t):
        for attempt in (1, 2):
            try:
                return parse_rss(get(YAHOO.format(t.replace(".", "-"))), t)
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(attempt)
        notes.append(f"headlines for {t}: {type(err).__name__}")
        return []
    with cf.ThreadPoolExecutor(workers) as ex:
        return [x for lst in ex.map(one, tickers) for x in lst]


def filings(tickers, since, ua, notes, workers=4):
    if not tickers:
        return []
    if not ua or "@" not in ua or "example.com" in ua:
        notes.append("SEC filings skipped: set sec_user_agent in trader/config.json")
        return []
    lock, last = threading.Lock(), [0.0]

    def sec(url):
        with lock:  # space requests out, whatever the number of workers
            time.sleep(max(0.0, last[0] + SEC_GAP - time.time()))
            last[0] = time.time()
        return json.loads(get(url, ua, 25))

    ciks = load(CIKS, {})
    if any(t not in ciks for t in tickers):
        try:
            known = {v["ticker"].upper().replace("-", "."): str(v["cik_str"]).zfill(10) for v in sec(SEC_TICKERS).values()}
            ciks.update({t: known.get(t) for t in tickers})  # None = a fund or unknown, so it isn't looked up again
            save(CIKS, ciks)
        except Exception as e:  # noqa: BLE001
            notes.append(f"SEC ticker list: {type(e).__name__}")

    def one(t):
        if not ciks.get(t):
            return []
        try:
            return parse_sec(sec(SEC_COMPANY.format(ciks[t])), t, since)
        except Exception as e:  # noqa: BLE001
            notes.append(f"SEC filings for {t}: {type(e).__name__}")
            return []
    with cf.ThreadPoolExecutor(workers) as ex:
        return [x for lst in ex.map(one, tickers) for x in lst]


def collect(tickers, sec_tickers, since, ua=None):
    """Returns (items newest first, notes). 'new' = first seen in the last 24 hours."""
    notes, now = [], dt.datetime.now(UTC)
    state = load(STATE, {})
    seen = state.get("seen", {})
    cutoff = (now - dt.timedelta(hours=24)).isoformat()
    items, ids = [], set()
    for it in headlines(tickers, notes) + filings(sec_tickers, since, ua, notes):
        if (it["time"] and it["time"] < since) or (it["ticker"], it["id"]) in ids:
            continue
        ids.add((it["ticker"], it["id"]))
        first = seen.setdefault(key(it["id"]), now.isoformat())
        it["new"] = first >= cutoff
        items.append(it)
    oldest = (now - dt.timedelta(days=KEEP_DAYS)).isoformat()
    save(STATE, dict(seen={k: v for k, v in seen.items() if v >= oldest}, last_check=now.isoformat()))
    items.sort(key=lambda x: x["time"] or now, reverse=True)
    for it in items:
        it["time"] = it["time"].isoformat() if it["time"] else None
    return items, sorted(notes)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--hours", type=float, default=72)
    a = ap.parse_args()
    names = [t.upper() for t in a.tickers]
    cfg = load(os.path.join(ROOT, "trader/config.json"), {})
    found, problems = collect(names, names, dt.datetime.now(UTC) - dt.timedelta(hours=a.hours), cfg.get("sec_user_agent"))
    for x in found:
        print(f"{'!' if x['important'] else ' '} {(x['time'] or '')[:10]} {x['ticker']:6} {x['title']}\n    {x['link']}")
    for n in problems:
        print("note:", n)
    sys.exit(0)
