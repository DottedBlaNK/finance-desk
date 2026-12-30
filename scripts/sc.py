"""Revenue, cash and runway from SEC filings.
python3 scripts/sc.py AAPL,MSFT research/screens/smallcap-fundamentals.json"""
import json, os, sys, time, urllib.request, gzip
if len(sys.argv) < 3:
    sys.exit(__doc__)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, 'trader/config.json')) as f:
    ua = json.load(f).get('sec_user_agent')
if not ua:
    sys.exit('Set sec_user_agent in trader/config.json first (the SEC asks who is calling).')
os.makedirs(os.path.dirname(os.path.abspath(sys.argv[2])), exist_ok=True)
def get(u, h=None):
    r = urllib.request.urlopen(urllib.request.Request(u, headers=h or {'User-Agent': ua, 'Accept-Encoding': 'gzip'}), timeout=60)
    b = r.read(); return json.loads(gzip.decompress(b) if r.headers.get('Content-Encoding') == 'gzip' else b)
tk = {v['ticker']: str(v['cik_str']).zfill(10) for v in get('https://www.sec.gov/files/company_tickers.json').values()}
def series(f, names, unit='USD', dur=None):
    for n in names:
        for ns in ('us-gaap', 'dei'):
            u = f['facts'].get(ns, {}).get(n, {}).get('units', {}).get(unit)
            if u: 
                rows = [x for x in u if x.get('form') in ('10-Q','10-K','10-K/A','10-Q/A','20-F','40-F')]
                if dur is not None:
                    from datetime import date
                    def d(x): 
                        if 'start' not in x: return None
                        a=date.fromisoformat(x['start']); b=date.fromisoformat(x['end']); return (b-a).days
                    rows = [x for x in rows if d(x) and abs(d(x)-dur) < 20]
                if rows: return sorted(rows, key=lambda x: (x['end'], x.get('filed','')))
    return []
def q_ttm(f, names):
    q = series(f, names, dur=91); y = series(f, names, dur=365); ytd9 = series(f, names, dur=273); ytd6 = series(f, names, dur=182)
    # last 4 quarters from quarterly rows when possible
    qs = {}
    for x in q: qs[x['end']] = x['val']
    ends = sorted(qs)
    if len(ends) >= 5:
        last = ends[-1]; 
        return qs[last], sum(qs[e] for e in ends[-4:]) if len(ends)>=4 else None, qs.get(ends[-5]), last
    if q: return q[-1]['val'], None, None, q[-1]['end']
    return None, None, None, None
def ytd_flow(f, names):
    best = None
    for dur in (365, 273, 182, 91):
        r = series(f, names, dur=dur)
        if r:
            x = r[-1]
            if best is None or x['end'] > best[1]: best = (x['val'] * 365/dur, x['end'], dur)
    return best
out = []
for t in sys.argv[1].split(','):
    c = tk.get(t)
    if not c: out.append({'t': t, 'err': 'no SEC CIK'}); continue
    try:
        f = get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json')
        rev = ['RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueNet']
        rq, rttm, ryago, rend = q_ttm(f, rev)
        cash = series(f, ['CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'CashAndCashEquivalentsAtCarryingValue'])
        sti = series(f, ['ShortTermInvestments', 'AvailableForSaleSecuritiesDebtSecuritiesCurrent', 'MarketableSecuritiesCurrent'])
        cv = cash[-1]['val'] if cash else None; cend = cash[-1]['end'] if cash else None
        if sti and cend and sti[-1]['end'] == cend: cv += sti[-1]['val']
        ocf = ytd_flow(f, ['NetCashProvidedByUsedInOperatingActivities'])
        capex = ytd_flow(f, ['PaymentsToAcquirePropertyPlantAndEquipment'])
        burn = -((ocf[0] if ocf else 0) - (capex[0] if capex else 0))
        sh = series(f, ['EntityCommonStockSharesOutstanding'], unit='shares')
        shv = None
        if sh:
            last = sh[-1]['end']; shv = sum(x['val'] for x in sh if x['end'] == last and x.get('filed') == sh[-1].get('filed'))
        out.append({'t': t, 'name': f.get('entityName'), 'rev_q': rq, 'rev_q_end': rend, 'rev_ttm': rttm, 'rev_yoy': (rq/ryago-1) if rq and ryago else None,
                    'cash': cv, 'cash_end': cend, 'burn_yr': burn, 'runway_yrs': (cv/burn if burn > 0 and cv else None), 'fcf_pos': burn <= 0, 'shares': shv})
    except Exception as e:
        out.append({'t': t, 'err': str(e)[:80]})
    time.sleep(0.25)
json.dump(out, open(sys.argv[2], 'w'), indent=1)
