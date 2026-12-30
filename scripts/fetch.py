"""Save web pages or SEC filings as plain text.  python3 scripts/fetch.py research/filings aapl_10q=https://..."""
import json, os, sys, re, time, html, urllib.request
if len(sys.argv) < 3:
    sys.exit(__doc__)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, 'trader/config.json')) as f:
    ua = json.load(f).get('sec_user_agent') or 'Mozilla/5.0'
os.makedirs(sys.argv[1], exist_ok=True)
out = sys.argv[1]
for pair in sys.argv[2:]:
    name, url = pair.split('=', 1)
    req = urllib.request.Request(url, headers={'User-Agent': ua})
    raw = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'replace')
    t = re.sub(r'(?is)<(script|style).*?</\1>', ' ', raw)
    t = re.sub(r'(?s)<[^>]+>', ' ', t); t = html.unescape(t)
    t = re.sub(r'[ \t\xa0]+', ' ', t); t = re.sub(r'\n\s*\n+', '\n', t)
    open(f'{out}/{name}.txt', 'w').write(t)
    print(name, len(t)); time.sleep(0.3)
