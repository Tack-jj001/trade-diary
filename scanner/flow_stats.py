"""One-off, branch only: how many stocks a day a volume rule over several days marks. Dates and totals only."""
import bisect, collections, datetime, os, statistics as S, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool
COMBO = [(w, x) for w in (3, 5, 7, 10) for x in (1.3, 1.5, 1.75, 2.0)]
def one(day):
    lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    got, keep = {}, {}
    for s, rows in BARS.items():
        ds = DATES[s]; j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: continue
        r = rows[bisect.bisect_left(ds, lo):j]
        if len(r) < 221: continue
        m = scan.measure(r)
        if m: got[s] = m; keep[s] = (r[-scan.UV_NEED - 1:], [F.get(d, 1.0) for d in ds[max(0, j - scan.UV_NEED):j]])
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    strict = {x['sym'] for x in out['stocks'] if not x.get('u50') and not x.get('gx')}
    liq = [s for s, m in got.items() if m['px'] >= scan.MIN_PRICE and (m['v50'] or 0) >= scan.MIN_VOL50]
    res = {'day': day, 'strict': len(strict)}
    for w, x in COMBO:
        c = collections.Counter()
        for s in liq:
            r = scan.flow(*keep[s], w, x)
            if r:
                g = 'S' if s in strict else 'O'
                c[g] += 1; c[g + r['kind']] += 1; c[g + r['kind'] + ('+' if r['since'] > 0 else '-')] += 1
                if r['n'] == 1: c[g + '1'] += 1
                if r['kind'] == 'b': c[g + 'bn%d' % r['n']] += 1
        res[w, x] = c
    return res
if __name__ == '__main__':
    t0 = time.time(); h = M.History(os.environ['SCAN_PASSWORD'])
    if h.fresh: sys.exit('no history')
    UNI = scan.universe(); DATES = {}
    BARS, TR = M.series(h, UNI, '', DATES); BARS = {s: r for s, r in BARS.items() if s in UNI}
    MV = scan.market_medians(BARS, DATES, TR[60:]); F = {d: scan.market_factor(d, v) for d, v in MV.items()}
    print('days adjusted', [(d, round(F[d], 2)) for d in F if F[d] < 1 or F[d] > 1.25]); print('ready', int(time.time() - t0), 's')
    with Pool() as p: R = p.map(one, TR[-120:], chunksize=1)
    print('simulated', len(R), R[0]['day'], R[-1]['day'], int(time.time() - t0), 's; scan size median', S.median(r['strict'] for r in R))
    q = lambda v: (lambda n: f'med {S.median(n):g} avg {S.mean(n):.1f} p90 {n[len(n)*9//10]} max {n[-1]} zero {sum(x == 0 for x in n)}')(sorted(v))
    for k in COMBO:
        g = lambda n: [r[k][n] for r in R]
        print(k, '| SCAN', q(g('S')), f"share of rows {100*sum(g('S'))/sum(r['strict'] for r in R):.1f}% | jump", q(g('Sj')), '| build', q(g('Sb')))
        print('        | OUT ', q(g('O')), '| jump', q(g('Oj')), '| build', q(g('Ob')), '| up since', f"{100*(sum(g('Oj+'))+sum(g('Ob+')))/max(1,sum(g('O'))):.0f}%")
        for r in (R[-1], R[-2], R[-6]): print('        ', r['day'], dict(sorted(r[k].items())))
    print('last 25 days at (5,1.5):', [(r['day'][5:], r[5, 1.5]['S'], r[5, 1.5]['O']) for r in R[-25:]])
