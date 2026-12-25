"""One-off: how many scan results would carry an unusual-volume mark on past days.
Reads the encrypted history only; prints counts per day, never symbols or prices."""
import bisect, datetime, os, sys, time, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan, scan_massive as M
from multiprocessing import Pool

N = int(os.environ.get('STAT_DAYS', '120'))

def fails(m):
    f = []
    if not (m['px'] > m['s150'] and m['px'] > m['s200']): f.append(1)
    if not m['s150'] > m['s200']: f.append(2)
    if not m['s200'] > m['s200m']: f.append(3)
    if not (m['s50'] > m['s150'] and m['s50'] > m['s200']): f.append(4)
    if not m['px'] > m['s50']: f.append(5)
    if not m['px'] >= 1.30 * m['lo']: f.append(6)
    if not m['px'] >= 0.60 * m['hi']: f.append(7)
    if m['rs'] < scan.MIN_RS: f.append(8)
    return f

def one(day):
    lo = (datetime.date.fromisoformat(day) - datetime.timedelta(days=M.DAYS)).isoformat()
    got, raw = {}, {}
    for s, (ds, rows) in DATA.items():
        j = bisect.bisect_right(ds, day)
        if not j or ds[j - 1] != day: continue
        r = rows[bisect.bisect_left(ds, lo):j]
        if len(r) < M.MIN_TRADING_DAYS: continue
        m = scan.measure(r)
        if m: got[s] = m; raw[s] = r
    out = scan.build(UNI, len(UNI), got, len(got), day, '')
    need = out['uv']['x']
    strict = {x['sym'] for x in out['stocks'] if not x.get('u50') and not x.get('gx')}
    kept = {x['sym'] for x in out['stocks']}
    ex = []; low = thin = 0
    for s, m in got.items():
        if not scan.surge(m, need) or s in strict: continue
        v50 = m['v50'] or 0
        if m['px'] < scan.MIN_PRICE: low += 1; continue
        if v50 < scan.MIN_VOL50: thin += 1; continue
        r = raw[s]
        c = [b[0] for b in r[-22:-1]]
        ab = sorted(abs(c[i] / c[i - 1] - 1) for i in range(1, len(c)))
        b = r[-1]
        c, h, l = b[0], b[1] or b[0], b[2] or b[0]
        nm = UNI[s]['name'].lower()
        ex.append(dict(chg=(m['px'] / m['prev'] - 1) * 100, usd=v50 * m['px'] / 1e6, px=m['px'], med=ab[len(ab) // 2] * 100, rng=(h - l) / c * 100, rv=m['rv'], f=fails(m), kept=s in kept,
                       spac='acquisition' in nm, fund=(' fund' in nm or 'municipal' in nm or 'income trust' in nm)))
    return day, len(strict), need, low, thin, ex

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
    from collections import Counter
    A = [e for r in R for e in r[5]]
    def dist(nm, f):
        n = sorted(sum(1 for e in r[5] if f(e)) for r in R)
        k = [e for e in A if f(e)]
        print(f'{nm:34s} median {S.median(n)} avg {S.mean(n):.1f} p75 {n[len(n)*3//4]} p90 {n[len(n)*9//10]} max {n[-1]} none {sum(x == 0 for x in n)} | up {sum(e["chg"]>0 for e in k)} down {sum(e["chg"]<0 for e in k)}')
    qs = lambda v: [round(sorted(v)[int(len(v) * q)], 2) for q in (.05, .1, .25, .5, .75, .9, .95)]
    dist('all extras', lambda e: True)
    calm = lambda e: e['med'] < .25
    for t in (3, 5, 10, 20): dist(f'avg $ volume >= {t}M', lambda e: e['usd'] >= t)
    for t in (.1, .15, .2, .25, .3, .4): dist(f'median move 20d < {t}%', lambda e: e['med'] < t)
    dist('jump >=15% with range <4%', lambda e: abs(e['chg']) >= 15 and e['rng'] < 4)
    dist('jump >=10% with range <3%', lambda e: abs(e['chg']) >= 10 and e['rng'] < 3)
    dist('|chg| < 1%', lambda e: abs(e['chg']) < 1)
    dist('|chg| >= 10%', lambda e: abs(e['chg']) >= 10)
    dist('|chg| >= 20%', lambda e: abs(e['chg']) >= 20)
    dist('spac names', lambda e: e['spac']); dist('fund names', lambda e: e['fund'])
    dist('spac or fund, move >= .25', lambda e: (e['spac'] or e['fund']) and not calm(e))
    dist('calm, not spac/fund', lambda e: calm(e) and not e['spac'] and not e['fund'])
    dist('already kept (u50/gx)', lambda e: e['kept'])
    pin = lambda e: calm(e) or (e['chg'] >= 10 and e['rng'] < 3)
    for t in (0, 3, 5, 10): dist(f'not pinned, $ >= {t}M', lambda e: not pin(e) and e['usd'] >= t)
    print('excluded a day: under $5 median', S.median(r[3] for r in R), 'thin median', S.median(r[4] for r in R))
    for k in ('usd', 'px', 'chg', 'med', 'rng', 'rv'): print(k, 'p5 10 25 50 75 90 95', qs([e[k] for e in A]))
    print('rules failed', sorted(Counter(i for e in A for i in e['f']).items()), 'of', len(A))
    print('number of rules failed', sorted(Counter(len(e['f']) for e in A).items()))
    print('max per day', max(len(r[5]) for r in R), 'per day last 10', [len(r[5]) for r in R[-10:]], 'last need', R[-1][2])
