"""Branch only: the scan of the last stored day with the new volume rule, for the preview page. Reads the
saved history only; the market check and everything else come from the saved results. Output is encrypted
with SCAN_PASSWORD like the real file; the log has totals only."""
import base64, collections, datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
pw = os.environ['SCAN_PASSWORD']; h = M.History(pw)
prev = M.saved('data/scan.enc.json', pw); uni = scan.universe(); dates = {}
last = h.days()[-1]
bars, tr = M.series(h, uni, (datetime.date.fromisoformat(last) - datetime.timedelta(days=M.DAYS)).isoformat(), dates)
last = tr[-1]; got = {}
for s, r in bars.items():
    if s in uni and len(r) >= M.MIN_TRADING_DAYS:
        m = scan.measure(r)
        if m: got[s] = m
scan.mark_flows(got, bars, dates, tr)
out = scan.build(uni, len(uni), got, len(got), last, 'Nasdaq Trader symbol lists, Massive daily market summary')
if prev.get('mkt'): out['mkt'] = prev['mkt']
out['close'], out['hl'] = M.closes(h, uni, last), M.highlow(h, uni, last)
out['info'] = M.info_rows(h, [x['sym'] for x in out['stocks'] + out['uvx']])
salt, iv = os.urandom(16), os.urandom(12); b = lambda x: base64.b64encode(x).decode()
ct = M.AESGCM(M.kdf(pw, salt)).encrypt(iv, json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode(), None)
scan.write_json('preview-out/scan.enc.json', {'v': 2, 'enc': 'AES-GCM', 'kdf': 'PBKDF2-SHA256', 'iter': M.ITER, 'at': out['at'], 'salt': b(salt), 'iv': b(iv), 'data': b(ct)})
S = [x for x in out['stocks'] if not x.get('u50') and not x.get('gx')]
old = lambda k: {x['sym'] for x in prev.get('stocks', []) if not x.get('u50') and not x.get('gx')}
print('TOTALS', last, 'saved', prev.get('asOf'), 'pass', out['count'], 'saved pass', prev.get('count'), 'same stocks', {x['sym'] for x in S} == old(0), 'golden', out['golden'], prev.get('golden'), 'below50', out['below50'], prev.get('below50'))
for nm, L in (('scan', [x['fl'] for x in S if 'fl' in x]), ('other rows', [x['fl'] for x in out['stocks'] if 'fl' in x and x not in S]), ('outside', [x['fl'] for x in out['uvx']])):
    c = lambda k: dict(sorted(collections.Counter(x[k] for x in L).items()))
    print('TOTALS', nm, len(L), 'kind', c('k'), 'heavy days', c('n'), 'since last heavy', c('l'), 'since start', c('g'), 'adj', c('a'), 'up/down since', sum(x['ch'] > 0 for x in L), sum(x['ch'] < 0 for x in L), 'x range', [round(v, 1) for v in sorted(x['x'] for x in L)][::max(1, len(L) // 8)])
print('TOTALS outside with company info', sum(x['sym'] in out['info'] for x in out['uvx']), 'days', {d: round(v, 2) for d, v in scan.market_medians(bars, dates, tr[-10:]).items()})
