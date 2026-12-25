"""One-off: how many scan results would carry an unusual-volume mark on past days.
Reads the encrypted history only; prints counts per day, never symbols or prices."""
import bisect, datetime, os, sys, time, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool

N = int(os.environ.get('STAT_DAYS', '120'))

def one(day):
    lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    got = {}
    for s, (ds, rows) in DATA.items():
        j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: continue
        r = rows[bisect.bisect_left(ds, lo):j]
        if len(r) < M.MIN_TRADING_DAYS: continue
        m = scan.measure(r)
        if m: got[s] = m
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    st = [x for x in out['stocks'] if 'uv' in x]
    strict = [x for x in st if not x.get('u50') and not x.get('gx')]
    need = out['uv']['x']
    liq = sum(1 for m in got.values() if m['px'] >= scan.MIN_PRICE and (m['v50'] or 0) >= scan.MIN_VOL50 and scan.surge(m, need))
    bo = sum(1 for x in strict if x['fromHi'] <= 3)
    return day, len(strict), len(st), liq, need, sum(x['chg'] > 0 for x in strict), sum(x['chg'] < 0 for x in strict), bo

if __name__ == '__main__':
    t0 = time.time()
    h = M.History(os.environ['SCAN_PASSWORD'])
    if h.fresh: sys.exit('no history')
    UNI = scan.universe()
    splits = {}
    for s, ex, r in h.state.get('splits', []): splits.setdefault(s, []).append((ex, r))
    DATA, trading = {}, []
    for day in h.days():
        rec = h.get(day)
        if not rec['rows']: continue
        trading.append(day)
        for s, row in rec['rows'].items():
            if s not in UNI: continue
            k = 1.0
            for ex, r in splits.get(s, ()):
                if day < ex and rec['fetched'] < ex: k *= r
            hh, l, c, v = row[:4]
            o = row[4] if len(row) > 4 else None
            if k != 1.0: hh, l, c, v, o = (hh * k if hh else hh), (l * k if l else l), c * k, (v / k if v else v), (o * k if o else o)
            d = DATA.setdefault(s, ([], []))
            d[0].append(day); d[1].append((c, hh, l, v, o))
    print('days stored', len(trading), trading[0], trading[-1], 'splits recorded', len(h.state.get('splits', [])))
    with Pool() as p: R = p.map(one, trading[-N:], chunksize=1)
    print('simulated', len(R), 'days', R[0][0], 'to', R[-1][0], int(time.time() - t0), 's')
    for i, nm in ((1, 'strict'), (2, 'all kept'), (3, 'liquid market')):
        n = sorted(r[i] for r in R)
        print(nm, 'median', S.median(n), 'avg', round(S.mean(n), 1), 'p10', n[len(n)//10], 'p25', n[len(n)//4], 'p75', n[len(n)*3//4], 'p90', n[len(n)*9//10], 'max', n[-1], 'days with none', sum(x == 0 for x in n))
    print('strict up', sum(r[5] for r in R), 'down', sum(r[6] for r in R), 'also in the old near-high filter', sum(r[7] for r in R), 'of', sum(r[1] for r in R))
    print('days with a raised bar over 2.2:', [r[:5] for r in R if r[4] > 2.2])
    print('last 10:', [r[:5] for r in R[-10:]])
