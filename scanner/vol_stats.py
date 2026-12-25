"""One-off: how many scan results would carry an unusual-volume mark on past days.
Reads the encrypted history only; prints counts per day, never symbols or prices."""
import bisect, datetime, os, sys, time, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool

N = int(os.environ.get('STAT_DAYS', '120'))

def feats(v, c):
    p = v[-51:-1]
    a = sum(p) / 50
    if a <= 0: return None
    d = [x * y for x, y in zip(v[-51:], c[-51:])]
    da = sum(d[:-1]) / 50
    return (v[-1] / a, max(v[-11:-1]) / a, sum(v[-11:-1]) / 10 / a, max(v[-21:-1]) / a, sum(v[-21:-1]) / 20 / a,
            d[-1] / da if da else 0, c[-1] / c[-2] - 1, sum(1 for x in p if x <= 0))

def one(day):
    got, F = {}, {}
    lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    for s, (ds, rows) in DATA.items():
        j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: continue
        i = bisect.bisect_left(ds, lo)
        r = rows[i:j]
        if len(r) < M.MIN_TRADING_DAYS: continue
        m = scan.measure(r)
        if not m: continue
        got[s] = m
        F[s] = feats([x[3] or 0 for x in r[-60:]], [x[0] for x in r[-60:]])
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    st = out['stocks']
    strict = [F[x['sym']] for x in st if not x.get('u50') and not x.get('gx')]
    allr = [F[x['sym']] for x in st]
    liq = [F[s] for s, m in got.items() if m['px'] >= scan.MIN_PRICE and (m['v50'] or 0) >= scan.MIN_VOL50]
    bo = sum(1 for x in st if not x.get('u50') and not x.get('gx') and x['fromHi'] <= 3 and x.get('rv', 0) >= 1.5)
    f = lambda L: [x for x in L if x]
    return day, f(strict), f(allr), f(liq), bo

Q = {'any': lambda f: True,
     'mean10<=1': lambda f: f[2] <= 1,
     'max10<=1.5': lambda f: f[1] <= 1.5,
     'max10<=1.5,mean10<=1': lambda f: f[1] <= 1.5 and f[2] <= 1,
     'max10<=1.5,mean10<=.9': lambda f: f[1] <= 1.5 and f[2] <= .9,
     'max10<=1.25,mean10<=1': lambda f: f[1] <= 1.25 and f[2] <= 1,
     'max20<=2,mean20<=1': lambda f: f[3] <= 2 and f[4] <= 1,
     'max10<=1.5,mean10<=.8': lambda f: f[1] <= 1.5 and f[2] <= .8}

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
    print('results/day median: strict', S.median(len(r[1]) for r in R), 'all kept', S.median(len(r[2]) for r in R), 'liquid market', S.median(len(r[3]) for r in R),
          'existing 1.5x near-high filter', S.median(r[4] for r in R))
    for q, fn in Q.items():
        for T in (2, 2.5, 3, 4, 5):
            line = f'{q:24s} T={T:<3}'
            for g, nm in ((1, 'strict'), (2, 'kept'), (3, 'liquid')):
                n = sorted(sum(1 for f in r[g] if f[0] >= T and fn(f)) for r in R)
                line += f' | {nm} med {S.median(n):g} avg {S.mean(n):.1f} p10 {n[len(n)//10]} p90 {n[len(n)*9//10]} max {n[-1]} zero {sum(x == 0 for x in n)}'
            print(line)
    print('per day (max10<=1.5,mean10<=1): day, market median rv, strict/kept/liquid at 2, 2.5, 3; kept up/down at 2')
    fn = Q['max10<=1.5,mean10<=1']
    for r in R:
        c = lambda g, T: sum(1 for f in r[g] if f[0] >= T and fn(f))
        k = [f for f in r[2] if f[0] >= 2 and fn(f)]
        print(r[0], f'{S.median(f[0] for f in r[3]):.2f}', [f'{c(1,T)}/{c(2,T)}/{c(3,T)}' for T in (2, 2.5, 3)], sum(f[6] > 0 for f in k), sum(f[6] < 0 for f in k))
    big = [f for r in R for f in r[3] if f[0] >= 2 and fn(f)]
    print('liquid events at 2x', len(big), 'dollar volume under 1.5x', sum(f[5] < 1.5 for f in big), 'with zero-volume days in 50', sum(f[7] > 0 for f in big),
          'move within 1%', sum(abs(f[6]) < .01 for f in big))
