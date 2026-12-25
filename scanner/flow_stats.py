"""One-off, branch only: how many stocks a day each way of reading 'build-up of 3+ days within 10 days' marks,
over the last 120 days, against the same volumes in shuffled order, and what follows once volume fades. Totals only."""
import bisect, collections, datetime, os, random, statistics as S, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool
W, HV = 10, (1.5, 1.75, 2.0)
def ratios(rows, f):
    if len(rows) < 71 or len(f) < 70: return None
    rows, f = rows[-71:], f[-70:]; k, a = 1.0, []
    for i, (r, z) in enumerate(zip(rows[1:], f)):
        p = r[0] / rows[i][0] if rows[i][0] else 1
        if i >= 60 and p <= 2 / 3: k *= p
        a.append((r[3] or 0) / z * k)
    return a
def start(a, h):
    """first day at least h times the average after 10 quiet days; (n, days / average) or None"""
    for n in range(W, 0, -1):
        b = sum(a[-n - 50:-n]) / 50
        if b <= 0: continue
        pre = [v / b for v in a[-n - 10:-n]]
        r = [v / b for v in a[-n:]]
        if sum(pre) <= 10 and max(pre) <= 1.5 and r[0] >= h: return n, r
def rules(a):
    """name -> (kind, days since the last heavy day)"""
    out = {}
    for n in range(W, 0, -1):   # the 5-day preview's rule with a 10-day window
        b = sum(a[-n - 50:-n]) / 50
        if b <= 0: continue
        pre = [v / b for v in a[-n - 10:-n]]
        if sum(pre) > 10 or max(pre) > 1.5: continue
        r = [v / b for v in a[-n:]]; rest = (sum(r) - max(r)) / (n - 1) if n > 1 else 0
        k = 'b' if n >= 3 and r[0] >= 1.2 and rest >= 1.5 else 'j' if r[0] >= 2 else None
        if k: out['avg1.5'] = (k, next((i for i, v in enumerate(reversed(r)) if v >= 1.5), 99)); break
    z = start(a, 1.5)
    if z:
        n, r = z; at = [i for i, v in enumerate(r) if v >= 1.5]; ago = n - 1 - at[-1]; j = max(r) >= 2
        w = r[:at[-1] + 1]; mean = sum(w) / len(w); rest = (sum(w) - max(w)) / max(1, len(w) - 1)
        three = len(at) >= 3; span = min((at[i + 2] - at[i] for i in range(len(at) - 2)), default=99)
        for k, b in (('row', span == 2), ('in4', span <= 3), ('in5', span <= 4), ('in6', span <= 5), ('mean1.5', three and mean >= 1.5), ('rest1.25', three and rest >= 1.25), ('rest1.4', three and rest >= 1.4), ('rest1.5', three and rest >= 1.5), ('any', three)):
            if b or j: out[k] = ('b' if b else 'j', ago)
            if b and span > 2: out[k + ' gap'] = ('b', ago)
    return out
def one(day):
    rnd = random.Random(day); lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    got, keep, nxt = {}, {}, {}
    for s, rows in BARS.items():
        ds = DATES[s]; j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: continue
        r = rows[bisect.bisect_left(ds, lo):j]
        if len(r) < 221: continue
        m = scan.measure(r)
        if not m: continue
        got[s] = m; keep[s] = ratios(rows[max(0, j - 71):j], [F.get(d, 1.0) for d in ds[max(0, j - 70):j]])
        if len(rows) >= j + 5: nxt[s] = [(x[3] or 0) / F.get(d, 1.0) for x, d in zip(rows[j:j + 5], ds[j:j + 5])]
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    strict = {x['sym'] for x in out['stocks'] if not x.get('u50') and not x.get('gx')}
    c, sh, ft = collections.Counter(), collections.Counter(), collections.Counter()
    for s, m in got.items():
        a = keep[s]
        if not a or m['px'] < scan.MIN_PRICE or (m['v50'] or 0) < scan.MIN_VOL50: continue
        g = 'S' if s in strict else 'O'; b = sum(a[-60:-10]) / 50
        hit = s in nxt and b > 0 and max(nxt[s]) / b >= 1.5
        if s in nxt: ft['all', 0] += 1; ft['all', 1] += hit
        for k, (kind, ago) in rules(a).items():
            c[k, g] += 1; c[k, g, kind] += 1; c[k, 'ago', ago] += 1; c[k, g, 'r%d' % (ago <= 2)] += 1
            if s in nxt: ft[k, ago, 0] += 1; ft[k, ago, 1] += hit
        b2 = a[:]; rnd.shuffle(b2)
        for k, (kind, ago) in rules(b2).items(): sh[k, kind] += 1
    return day, len(strict), c, sh, ft
if __name__ == '__main__':
    t0 = time.time(); h = M.History(os.environ['SCAN_PASSWORD'])
    if h.fresh: sys.exit('no history')
    UNI = scan.universe(); DATES = {}
    BARS, TR = M.series(h, UNI, '', DATES); BARS = {s: r for s, r in BARS.items() if s in UNI}
    MV = scan.market_medians(BARS, DATES, TR[60:]); F = {d: scan.market_factor(d, v) for d, v in MV.items()}
    with Pool() as p: R = p.map(one, TR[-120:], chunksize=1)
    print('simulated', len(R), R[0][0], R[-1][0], int(time.time() - t0), 's')
    q = lambda v: (lambda n: f'med {S.median(n):g} p90 {n[len(n)*9//10]} max {n[-1]}')(sorted(v))
    SH, FT, AG = (sum((r[i] for r in R), collections.Counter()) for i in (3, 4, 2))
    print('any liquid stock: a day of 1.5x in the next 5 days', f"{100*FT['all',1]/FT['all',0]:.0f}%")
    for k in ['avg1.5'] + [x + g for x in ('row', 'in4', 'in5', 'in6', 'mean1.5', 'rest1.25', 'rest1.4', 'rest1.5', 'any') for g in ('', ' gap') if x + g != 'row gap']:
        g = lambda *n: [r[2][(k,) + n] for r in R]
        print(k, '| SCAN', q(g('S')), 'build', q(g('S', 'b')), 'recent', q(g('S', 'r1')), '| OUT', q(g('O')), 'build', q(g('O', 'b')), 'recent', q(g('O', 'r1')))
        for x in 'bj': print('   ', x, 'real', sum(g('S', x)) + sum(g('O', x)), 'shuffled', SH[k, x], 'ratio', round((sum(g('S', x)) + sum(g('O', x))) / max(1, SH[k, x]), 2))
        t = sum(AG[k, 'ago', i] for i in range(100))
        print('    last heavy day ago: share, 1.5x again in next 5 days', [(i, f"{100*AG[k,'ago',i]/t:.0f}%", f"{100*FT[k,i,1]/max(1,FT[k,i,0]):.0f}%") for i in range(10)]) if k in ('avg1.5', 'any') else 0
        for i in (-1, -2, -6): print('    ', R[i][0], 'S', R[i][2][k, 'S'], 'b', R[i][2][k, 'S', 'b'], 'O', R[i][2][k, 'O'], 'b', R[i][2][k, 'O', 'b'], 'recent', R[i][2][k, 'S', 'r1'], R[i][2][k, 'O', 'r1'])
