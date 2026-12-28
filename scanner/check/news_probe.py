"""One-off check of what the free Massive plan answers for news and company results.
Prints statuses, counts and field names only, never article text or figures."""
import collections, datetime, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from scan_massive import Api
api = Api(os.environ['MASSIVE_API_KEY'].strip())
now = datetime.datetime.now(datetime.timezone.utc)
ago = lambda d: (now - datetime.timedelta(days=d)).strftime('%Y-%m-%dT%H:%M:%SZ')
day = lambda d: (now - datetime.timedelta(days=d)).date().isoformat()

def ask(name, path, params=None, url=None):
    try:
        st, j = api.get(path, params, url)
    except Exception as e:
        print(f'## {name}: {type(e).__name__} {getattr(e, "code", "")}'); return None, []
    r = (j or {}).get('results') or []
    print(f'## {name}: HTTP {st}, {len(r)} rows, more pages: {bool((j or {}).get("next_url"))}')
    return j, r if isinstance(r, list) else [r]

j, rows = ask('news, all stocks, 3 days', '/v2/reference/news', {'published_utc.gte': ago(3), 'order': 'desc', 'sort': 'published_utc', 'limit': 1000})
_, wk = ask('news, all stocks, 8 days', '/v2/reference/news', {'published_utc.gte': ago(8), 'order': 'desc', 'sort': 'published_utc', 'limit': 1000})
for lab, rs in (('3d', rows), ('8d', wk)):
    if not rs: continue
    print(lab, 'newest', rs[0]['published_utc'], 'oldest', rs[-1]['published_utc'])
    print(' per day', dict(collections.Counter(r['published_utc'][:10] for r in rs)))
    print(' publishers', dict(collections.Counter((r.get('publisher') or {}).get('name') for r in rs)))
    print(' with insights', sum(bool(r.get('insights')) for r in rs), 'with description', sum(bool(r.get('description')) for r in rs))
    print(' tickers per article', dict(collections.Counter(min(len(r.get('tickers') or []), 9) for r in rs)))
    print(' sentiment', dict(collections.Counter(i.get('sentiment') for r in rs for i in r.get('insights') or [])))
    ln = sorted(len(r.get('description') or '') for r in rs); print(' description length median/max', ln[len(ln)//2], ln[-1])
    print(' distinct tickers', len({t for r in rs for t in r.get('tickers') or []}), 'bytes', len(json.dumps(rs)))
_, r = ask('financials vX by ticker', '/vX/reference/financials', {'ticker': 'AAPL', 'timeframe': 'quarterly', 'limit': 6})
if r:
    print(' keys', sorted(r[0])); f = r[0].get('financials') or {}
    print(' statements', {k: sorted(v)[:40] for k, v in f.items()})
    print(' periods', [(x.get('fiscal_period'), x.get('fiscal_year'), x.get('end_date'), x.get('filing_date')) for x in r])
_, r = ask('financials vX, all, filed in 30 days', '/vX/reference/financials', {'filing_date.gte': day(30), 'timeframe': 'quarterly', 'limit': 100, 'sort': 'filing_date', 'order': 'desc'})
if r: print(' first/last filed', r[0].get('filing_date'), r[-1].get('filing_date'), 'with tickers', sum(bool(x.get('tickers')) for x in r))
ask('income statements', '/stocks/financials/v1/income-statements', {'tickers': 'AAPL', 'limit': 4})
_, r = ask('8-K text, all, 7 days', '/stocks/filings/8-K/vX/text', {'filing_date.gte': day(7), 'limit': 100})
if r:
    print(' keys', sorted(r[0])); t = [x.get('items_text') or '' for x in r]
    print(' text length median', sorted(map(len, t))[len(t)//2], 'mention 2.02', sum('2.02' in x for x in t), 'filed', r[0].get('filing_date'), r[-1].get('filing_date'))
_, r = ask('8-K disclosures, 7 days', '/stocks/filings/8-K/vX/disclosures', {'filing_date.gte': day(7), 'limit': 100})
if r: print(' keys', sorted(r[0]))
_, r = ask('EDGAR index, 7 days', '/stocks/filings/vX/index', {'filing_date.gte': day(7), 'limit': 100})
if r: print(' keys', sorted(r[0]))
print('requests', api.calls)
