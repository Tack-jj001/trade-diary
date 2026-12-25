"""One-off, branch only: why a day has no unusual-volume marks, and how a rule that follows the market's own
volume would behave. Prints dates and totals only, never symbols or prices."""
import bisect, datetime, os, sys, time, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool
N = int(os.environ.get('STAT_DAYS', '270'))

def early(day):
    d = datetime.date.fromisoformat(day)
    if d.month == 12 and d.day == 24: return True
    if d.month == 7 and d.day == 3: return True
    return d.month == 11 and d.weekday() == 4 and 23 <= d.day <= 29

def one(day):
    lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    got, rel, gone, novol = {}, {}, 0, 0
    for s, (ds, rows) in DATA.items():
        j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: gone += 1; continue
        i0 = bisect.bisect_left(ds, lo)
        r = rows[i0:j]
        if len(r) < 221: continue
        m = scan.measure(r)
        if not m: continue
        got[s] = m
        vol = [x[3] or 0 for x in r]
        if not vol[-1]: novol += 1
        a = scan.sma(vol, 50, len(vol) - 1)
        # v / own 50-day average, keyed by date, for the last 11 bars
        rel[s] = {ds[j - 1 - k]: vol[-1 - k] / a for k in range(11)} if a else {}
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    strict = {x['sym'] for x in out['stocks'] if not x.get('u50') and not x.get('gx')}
    rows = []
    for s, m in got.items():
        if m['px'] < scan.MIN_PRICE or (m['v50'] or 0) < scan.MIN_VOL50 or not rel[s]: continue
        rows.append((s in strict, m['px'] / m['prev'] if m['prev'] else 1, rel[s]))
    k = bisect.bisect_right(TR, day)
    win = TR[k - 11:k]
    med = {d: S.median(r[2][d] for r in rows if d in r[2]) for d in win}
    res = {'day': day, 'med': med, 'strict': len(strict), 'liquid': len(rows), 'gone': gone, 'novol': novol,
           'live': (sum(1 for x in out['stocks'] if 'uv' in x and not x.get('u50') and not x.get('gx')), len(out['uvx']))}
    def ok(p, pr, need): return p >= need and (pr > 2 / 3 or p * pr >= need)
    def run(barf, adjf):
        c = [0, 0]
        need = barf(med[day])
        ad = {d: adjf(d, med[d]) for d in win}
        for st, pr, r in rows:
            q = [v / ad.get(d, 1) for d, v in r.items() if d != day]
            if sum(q) / len(q) <= 1 and max(q) <= 1.5 and ok(r[day], pr, need): c[0 if st else 1] += 1
        return tuple(c)
    e = early(day)
    cur = lambda mv: 2 * max(1, mv)
    A = lambda mv: 2 * mv if e else cur(mv)
    raw = lambda d, v: 1
    half = lambda d, v: v if early(d) else 1
    adj = lambda d, v: v if early(d) else max(1, v)
    res['cur'] = run(cur, raw)
    res['A bar on early closes'] = run(A, raw)
    res['A + early closes in quiet'] = run(A, half)
    res['A + busy and early in quiet'] = run(A, adj)
    res['cur + busy and early in quiet'] = run(cur, adj)
    res['D bar always 2x market'] = run(lambda mv: 2 * mv, adj)
    for f in (.6, .7, .8): res[f'E 2x market when mv < {f}'] = run(lambda mv: 2 * mv if mv < f else cur(mv), adj)
    if e or day >= TR[-6]:
        need = cur(med[day]); n2 = 2 * med[day]; b = {}
        for st, pr, r in rows:
            q = [v for d, v in r.items() if d != day]
            q2 = [v / adj(d, med.get(d, 1)) for d, v in r.items() if d != day]
            c = b.setdefault(st, [0] * 8)
            Q = sum(q) / 10 <= 1 and max(q) <= 1.5; Q2 = sum(q2) / 10 <= 1 and max(q2) <= 1.5
            c[0] += 1; c[1] += Q; c[2] += Q2; c[3] += r[day] >= need; c[4] += r[day] >= n2; c[5] += Q and r[day] >= n2; c[6] += Q2 and r[day] >= need; c[7] += Q2 and r[day] >= n2
        res['why'] = b
        res['top'] = [round(x, 2) for x in sorted((r[2][day] for r in rows))[-1:-1200:-100]]
    return res

if __name__ == '__main__':
    t0 = time.time()
    h = M.History(os.environ['SCAN_PASSWORD'])
    if h.fresh: sys.exit('no history')
    UNI = scan.universe()
    splits = {}
    for s, ex, r in h.state.get('splits', []): splits.setdefault(s, []).append((ex, r))
    DATA, TR, F = {}, [], {}
    for day in h.days():
        rec = h.get(day)
        if not rec['rows']: continue
        TR.append(day); F[day] = (rec['fetched'], len(rec['rows']), sum((x[3] or 0) for x in rec['rows'].values()) / 1e9)
        for s, row in rec['rows'].items():
            if s not in UNI: continue
            k = 1.0
            for ex, r in splits.get(s, ()):
                if day < ex and rec['fetched'] < ex: k *= r
            hh, l, c, v = row[:4]; o = None
            if k != 1.0: hh, l, c, v = (hh * k if hh else hh), (l * k if l else l), c * k, (v / k if v else v)
            d = DATA.setdefault(s, ([], [])); d[0].append(day); d[1].append((c, hh, l, v, o))
    print('days stored', len(TR), TR[0], TR[-1], 'early closes stored', [d for d in TR if early(d)])
    print('day, fetched on, rows, total shares (billions)')
    for d in TR[-14:] + [x for x in TR if early(x)]: print(' ', d, F[d][0], F[d][1], round(F[d][2], 2))
    with Pool() as p: R = p.map(one, TR[max(230, len(TR) - N):], chunksize=1)
    print('simulated', len(R), 'days', R[0]['day'], 'to', R[-1]['day'], int(time.time() - t0), 's')
    print('quietest days', sorted((round(r['med'][r['day']], 2), r['day']) for r in R)[:25])
    print('busiest days', sorted(((round(r['med'][r['day']], 2), r['day']) for r in R), reverse=True)[:12])
    def dist(nm, v):
        n = sorted(v); print(f'{nm:42s} median {S.median(n)} avg {S.mean(n):.1f} p75 {n[len(n)*3//4]} p90 {n[len(n)*9//10]} max {n[-1]} none {sum(x == 0 for x in n)}/{len(n)}')
    ks = [k for k in R[0] if isinstance(R[0][k], tuple) and k != 'live']
    for part, Q in (('all', R), ('last 120', R[-120:]), ('without early closes', [r for r in R if not early(r['day'])])):
        for k in ks:
            dist(f'{part[:8]} | {k} | scan', [r[k][0] for r in Q]); dist(f'{part[:8]} | {k} | outside', [r[k][1] for r in Q])
    print('live equals cur on', sum(r['live'] == r['cur'] for r in R), 'of', len(R))
    print('last 40 days: day, market median, cur, C, D')
    for r in R[-40:]: print(' ', r['day'], round(r['med'][r['day']], 2), r['cur'], r['A + busy and early in quiet'], r['D bar always 2x market'])
    for r in R:
        if 'why' in r:
            print(r['day'], 'early' if early(r['day']) else '', 'mv', round(r['med'][r['day']], 2), 'strict', r['strict'], 'liquid', r['liquid'], 'not traded that day', r['gone'], 'no volume', r['novol'])
            print('   medians of the 10 days before', [round(v, 2) for d, v in sorted(r['med'].items())][:-1])
            print('   [stocks, quiet now, quiet adjusted, vol>=bar now, vol>=2x market, quiet now & 2x market, quiet adj & bar now, quiet adj & 2x market]')
            for st, c in r['why'].items(): print('   scan   ' if st else '   outside', c)
            print('   times average, every 100th from the top', r['top'], {k: r[k] for k in ks})
