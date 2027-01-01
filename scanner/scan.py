#!/usr/bin/env python3
"""Daily US stock scan for the trade diary's stock-picking tab.

Checks every US-listed common stock against Mark Minervini's Trend Template
and writes the stocks that pass to a JSON file the diary reads.

Data (free, no key): symbol lists from Nasdaq Trader, daily prices from
Yahoo Finance's chart endpoint. Neither is an official, guaranteed feed:
Yahoo can slow down, block, or change it at any time, so every run records
how many stocks it could read.

Python 3.8+, standard library only.
Usage: python scanner/scan.py data/scan.json
"""
import bisect, json, os, re, statistics, sys, time, random, threading, datetime, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

LIST_URLS = [
    os.environ.get('SCAN_NASDAQ_URL', 'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt'),
    os.environ.get('SCAN_OTHER_URL', 'https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt'),
]
CHART_URL = os.environ.get('SCAN_CHART_URL', 'https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1y&interval=1d')
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
WORKERS = int(os.environ.get('SCAN_WORKERS', '4'))
RATE = float(os.environ.get('SCAN_RATE', '6'))          # requests per second, all workers together
MAX_SYMBOLS = int(os.environ.get('SCAN_MAX', '0'))      # 0 means no limit (for testing)
MIN_PRICE, MIN_VOL50, MIN_RS, MAX_OUT, MAX_UVX = 5.0, 200_000, 70, 2000, 600
# 'pivot' is the highest high of the 30 trading days before the last bar: a buy point when price breaks above it.
SKIP_NAME = re.compile(r'\b(warrants?|units?|rights?|preferred|notes?|debentures?|subordinated|depositary shares? representing)\b', re.I)


def get(url, tries=5):
    """Fetch a URL with retries and backoff. Returns bytes, or None for a 404."""
    for i in range(tries):
        THROTTLE.wait()
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            THROTTLE.fast()
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429:
                THROTTLE.slow()
            if i == tries - 1:
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(min(60, 2 ** i + random.random()))
    return None


class Throttle:
    """Spaces requests out; backs off for everyone after a 429, then speeds up again."""
    def __init__(self, rate):
        self.base = self.gap = 1.0 / rate
        self.lock, self.next = threading.Lock(), 0.0
    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + self.gap
        if t > now:
            time.sleep(t - now)
    def fast(self):
        """After a request goes through, creep back toward the normal rate."""
        with self.lock:
            self.gap = max(self.base, self.gap * 0.97)
    def slow(self):
        with self.lock:
            self.gap = min(self.gap * 1.5, 2.0)
            self.next = max(self.next, time.monotonic() + 5)


THROTTLE = Throttle(RATE)


def universe():
    """US common stocks from Nasdaq Trader's two symbol files."""
    out = {}
    for url in LIST_URLS:
        text = get(url).decode('utf-8', 'replace')
        lines = [l for l in text.splitlines() if l.strip()]
        head = lines[0].split('|')
        for line in lines[1:]:
            if line.startswith('File Creation Time'):
                continue
            row = dict(zip(head, line.split('|')))
            sym = (row.get('Symbol') or row.get('ACT Symbol') or '').strip()
            name = (row.get('Security Name') or '').strip()
            if not sym or row.get('Test Issue') == 'Y' or row.get('ETF') == 'Y':
                continue
            if row.get('Financial Status', 'N') not in ('N', ''):
                continue
            if not re.fullmatch(r'[A-Z]{1,5}(\.[A-Z])?', sym) or SKIP_NAME.search(name):
                continue
            ex = 'NASDAQ' if 'Market Category' in row else {'A': 'NYSE American', 'N': 'NYSE', 'P': 'NYSE Arca', 'Z': 'Cboe', 'V': 'IEX'}.get(row.get('Exchange', ''), '')
            out[sym] = {'name': name.split(' - ')[0][:60], 'ex': ex}
    return out


def sma(v, n, end=None):
    end = len(v) if end is None else end
    if end < n:
        return None
    return sum(v[end - n:end]) / n


def bars(sym):
    raw = get(CHART_URL.format(sym=sym.replace('.', '-')))
    if not raw:
        return None
    res = (json.loads(raw).get('chart') or {}).get('result') or []
    if not res:
        return None
    q = ((res[0].get('indicators') or {}).get('quote') or [{}])[0]
    rows = [(c, h, l, v) for c, h, l, v in zip(q.get('close') or [], q.get('high') or [], q.get('low') or [], q.get('volume') or []) if c is not None]
    ts = res[0].get('timestamp') or []
    last = datetime.datetime.fromtimestamp(ts[-1], datetime.timezone.utc).strftime('%Y-%m-%d') if ts else ''
    return rows, last


# Unusual volume after a quiet spell. Volume 'comes in' on a day at or over UV_HEAVY times the stock's own
# average, when the UV_DAYS days before it were quiet: none over UV_CALM times and together no more than the
# average. The average is taken over the UV_BASE days before that day, so the volume that comes in never lifts
# the bar it is measured against. That first day must lie within the last UV_WIN trading days. Then either
#   'b' (build) UV_MIN or more days since then were heavy. Lighter days may lie between them, but the days from
#               the first heavy one to the last must still average UV_BUILD times without the busiest day, or
#   'j' (jump)  one of the days traded at least UV_X times the average.
# Without that average, three heavy days with gaps come up as often as in the same volumes shuffled.
# Every volume is first divided by market_factor() of its day.
UV_X, UV_HEAVY, UV_CALM, UV_DAYS, UV_BASE = 2.0, 1.5, 1.5, 10, 50
UV_WIN, UV_BUILD, UV_MIN = 10, 1.5, 3
UV_NEED = UV_WIN + UV_DAYS + UV_BASE   # bars a stock needs for flow()
# After this many days without a heavy one, another within a week is no likelier than for any stock.
UV_NEW = 3
GC_DAYS = 10   # a Golden Cross counts when it started within this many trading days


def gc_days(c, limit=30):
    """Trading days since the 10, 20 and 50-day averages all moved above the 200-day average.
    1 means today is the first day all three are above it. None when they are not all above it
    today, or when there is not enough history to see the day before. limit means limit or more."""
    n = len(c)

    def above(end):
        s200 = sma(c, 200, end)
        if s200 is None:
            return None
        return all(sma(c, k, end) > s200 for k in (10, 20, 50))

    if not above(n):
        return None
    d = 1
    while d < limit:
        a = above(n - d)
        if a is None:
            return None
        if not a:
            return d
        d += 1
    return limit


def measure(rows):
    c = [r[0] for r in rows]
    if len(c) < 221:
        return None
    hi = [r[1] if r[1] is not None else r[0] for r in rows][-252:]
    lo = [r[2] if r[2] is not None else r[0] for r in rows][-252:]
    vol = [r[3] or 0 for r in rows]
    px = c[-1]
    perf = lambda n: c[-1] / c[max(0, len(c) - 1 - n)] - 1
    m = {
        'px': px, 'prev': c[-2], 's20': sma(c, 20), 's50': sma(c, 50), 's100': sma(c, 100), 's150': sma(c, 150), 's200': sma(c, 200),
        's200m': sma(c, 200, len(c) - 21), 'hi': max(hi), 'lo': min(lo), 'v50': sma(vol, 50),
        'pivot': max(hi[-31:-1]) if len(hi) > 31 else max(hi[:-1]),
        'p12': perf(252), 'score': 0.4 * perf(63) + 0.2 * perf(126) + 0.2 * perf(189) + 0.2 * perf(252),
        'rsi': rsi(c), 'rv': (vol[-1] / sma(vol, 50, len(vol) - 1)) if (sma(vol, 50, len(vol) - 1) or 0) > 0 else None,
        'ham': hammer(rows[-1]),
        'gc': gc_days(c),
    }
    return m


def early_close(day):
    """NYSE closes at 1 PM on July 3 and December 24 (when they are trading days) and the day after Thanksgiving."""
    d = datetime.date.fromisoformat(day)
    return (d.month, d.day) in ((7, 3), (12, 24)) or (d.month == 11 and d.weekday() == 4 and 23 <= d.day <= 29)


def market_factor(day, mv):
    """What a day's volumes are divided by. mv is the median, over liquid stocks, of volume against the
    stock's own average. Busy days (options expiry, index changes) and short days follow the market;
    an ordinary slow day is left alone, so it does not turn normal volume into an alert."""
    if mv <= 0:
        return 1.0
    return mv if early_close(day) or mv < 0.5 else max(1.0, mv)


def market_medians(bars, dates, days):
    """{day: median of volume / own average of the 50 days before} over the stocks liquid on that day."""
    want, got = set(days), {d: [] for d in days}
    lo = min(days) if days else ''
    for s, rows in bars.items():
        ds = dates[s]
        i = max(bisect.bisect_left(ds, lo), 50)
        if i >= len(ds):
            continue
        t = sum((r[3] or 0) for r in rows[i - 50:i])
        while i < len(ds):
            v = rows[i][3] or 0
            if ds[i] in want and t > 0 and rows[i][0] >= MIN_PRICE and t / 50 >= MIN_VOL50:
                got[ds[i]].append(v / (t / 50))
            t += v - (rows[i - 50][3] or 0)
            i += 1
    return {d: statistics.median(v) if v else 1.0 for d, v in got.items()}


def flow(rows, f):
    """Volume that came in over the last UV_WIN days after a quiet spell, or None. rows are bars, oldest first,
    f the market factor of each of the last UV_NEED bars. Returns kind, at (the heavy days that make the mark,
    as places from the end: -1 is the last bar), end (the latest heavy day), x (times the average: that day for 'j', from the first heavy
    day to the last for 'b'), pre (the quiet days, times the average), since (price change from the close
    before the first of those days) and extra (volume above normal, in normal days; for sorting)."""
    if len(rows) < UV_NEED + 1 or len(f) < UV_NEED:
        return None
    rows = rows[-UV_NEED - 1:]
    f = f[-UV_NEED:]
    a = [(r[3] or 0) / k for r, k in zip(rows[1:], f)]
    for n in range(UV_WIN, 0, -1):
        base = sum(a[-n - UV_BASE:-n]) / UV_BASE
        if base <= 0 or a[-n] / base < UV_HEAVY:
            continue
        pre = [v / base for v in a[-n - UV_DAYS:-n]]
        q = sum(pre) / UV_DAYS
        if q > 1 or max(pre) > UV_CALM:
            continue
        # a split the data missed cuts the price and lifts the share count by the same factor
        k, r = 1.0, []
        for i in range(-n, 0):
            p = rows[i][0] / rows[i - 1][0] if rows[i - 1][0] else 1
            if p <= 2 / 3:
                k *= p
            r.append(a[i] / base * k)
        heavy = [i for i, v in enumerate(r) if v >= UV_HEAVY]
        if not heavy:
            continue
        span = r[heavy[0]:heavy[-1] + 1]
        if len(heavy) >= UV_MIN and (sum(span) - max(span)) / (len(span) - 1) >= UV_BUILD:
            kind, x, at = 'b', sum(span) / len(span), [i - n for i in heavy]
        elif max(r) >= UV_X:
            kind, x, at = 'j', max(r), [r.index(max(r)) - n]
        else:
            continue
        was = rows[at[0] - 1][0]
        return {'kind': kind, 'at': at, 'end': heavy[-1] - n, 'x': x, 'pre': q,
                'since': rows[-1][0] / was - 1 if was else 0, 'extra': sum(r[i] - 1 for i in heavy)}
    return None


def mark_flows(got, bars, dates, trading):
    """Set m['flow'] on every measured stock whose volume came in after a quiet spell. Days are counted on
    the market's calendar: 'day' is the jump, or the first day of a build-up, 'ago' the trading days since it
    and 'last' those since the latest heavy day (0 is the last day). 'adj' says how a day that decides the mark was adjusted: 1 short day, 2 busy market, 3 very slow market."""
    last = trading[-1]
    mv = market_medians(bars, dates, trading[-UV_NEED - 5:])
    fac = {d: market_factor(d, v) for d, v in mv.items()}
    for s, m in got.items():
        ds = dates[s][-UV_NEED:]
        if ds[-1] != last or ds[0] < trading[-UV_NEED - 5]:
            continue   # did not trade on the last day, or skips days often
        w = flow(bars[s], [fac[d] for d in ds])
        if not w:
            continue
        near = [ds[i] for i in w['at']]
        since = lambda day: sum(1 for d in trading[-UV_WIN - 5:] if d > day)
        w['day'], w['ago'], w['last'] = near[0], since(near[0]), since(ds[w['end']])
        w['adj'] = next((k for k, t in ((1, lambda d: early_close(d)), (2, lambda d: fac[d] > 1.25), (3, lambda d: fac[d] < 1))
                         if any(t(d) for d in near)), 0)
        m['flow'] = w


def flow_out(w):
    return {'d': w['day'], 'g': w['ago'], 'l': w['last'], 'a': w['adj'], 'k': w['kind'], 'n': len(w['at']), 'x': round(w['x'], 2),
            'q': round(w['pre'], 2), 'ch': round(w['since'] * 100, 2), 'e': round(w['extra'], 1)}


def rsi(c, n=14):
    """RSI(14) with Wilder smoothing over the whole stored series."""
    if len(c) <= n:
        return None
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = c[i] - c[i - 1]
        gain += max(d, 0)
        loss += max(-d, 0)
    gain, loss = gain / n, loss / n
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]
        gain = (gain * (n - 1) + max(d, 0)) / n
        loss = (loss * (n - 1) + max(-d, 0)) / n
    if loss == 0:
        return 100.0
    return 100 - 100 / (1 + gain / loss)


def hammer(bar):
    """Hammer candle on the last bar: long lower shadow, small body near the top.
    Bars are (c, h, l, v) or (c, h, l, v, o); without the open it is unknown (None)."""
    if len(bar) < 5 or bar[4] is None or bar[1] is None or bar[2] is None:
        return None
    c, h, l, o = bar[0], bar[1], bar[2], bar[4]
    rng = h - l
    if rng <= 0:
        return False
    body = abs(c - o)
    lower = min(o, c) - l
    upper = h - max(o, c)
    return lower >= 0.6 * rng and lower >= 2 * body and upper <= 0.15 * rng


def failed(m):
    """Numbers of the Trend Template rules (1 to 7) this stock fails. Rule 8 (RS) is ranked afterwards."""
    ok = {
        1: m['px'] > m['s150'] and m['px'] > m['s200'],
        2: m['s150'] > m['s200'],
        3: m['s200'] > m['s200m'],
        4: m['s50'] > m['s150'] and m['s50'] > m['s200'],
        5: m['px'] > m['s50'],
        6: m['px'] >= 1.30 * m['lo'],
        7: m['px'] >= 0.60 * m['hi'],   # loosened from 25% to 40% below the high, user's choice
    }
    return [k for k in ok if not ok[k]]


def template(m, skip5=False):
    """Rules 1 to 7 of the Trend Template. Rule 8 (RS) is ranked afterwards.
    skip5 drops rule 5 (price above the 50-day average), for the pullback mode."""
    return all(skip5 and k == 5 for k in failed(m))


def main(dst):
    t0 = time.time()
    uni = universe()
    syms = sorted(uni)
    if MAX_SYMBOLS:
        syms = syms[:MAX_SYMBOLS]
    got, failed, dates = {}, 0, {}
    lock = threading.Lock()

    def one(sym):
        nonlocal failed
        try:
            b = bars(sym)
        except Exception:
            b = None
        with lock:
            if not b:
                failed += 1
                return
            m = measure(b[0])
            if m:
                got[sym] = m
            dates[b[1]] = dates.get(b[1], 0) + 1

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, syms))

    read = len(syms) - failed
    if read < max(50, len(syms) * 0.5):
        print(f'Only {read} of {len(syms)} stocks could be read. Keeping the previous results.', file=sys.stderr)
        sys.exit(1)

    asof = max(dates, key=dates.get) if dates else ''
    out = build(uni, len(syms), got, read, asof, 'Nasdaq Trader symbol lists, Yahoo Finance daily prices')
    write_json(dst, out)
    print(f"Read {read}/{len(syms)} stocks, {out['liquid']} liquid, {out['count']} pass, in {int(time.time() - t0)}s")


def build(uni, universe_count, got, read, asof, source):
    """Rank RS among liquid stocks and keep those that pass all 8 rules."""
    liquid = {s: m for s, m in got.items() if m['px'] >= MIN_PRICE and (m['v50'] or 0) >= MIN_VOL50}
    order = sorted(liquid, key=lambda s: liquid[s]['score'])
    n = len(order)
    for i, s in enumerate(order):
        liquid[s]['rs'] = max(1, min(99, int(round(1 + 98 * i / max(1, n - 1)))))

    # Liquid stocks with unusual volume that do not pass all 8 rules: shown apart from the scan's own
    # results, with the rules each one fails.
    passed, outside = [], []
    for s, m in liquid.items():
        strict = m['rs'] >= MIN_RS and template(m)
        if not strict and m.get('flow'):
            outside.append({
                'sym': s, 'name': uni[s]['name'], 'ex': uni[s]['ex'], 'rs': m['rs'],
                'px': round(m['px'], 2), 'chg': round((m['px'] / m['prev'] - 1) * 100, 2),
                'fromHi': round((1 - m['px'] / m['hi']) * 100, 1), 'p12': round(m['p12'] * 100, 1),
                'rv': round(m['rv'] or 0, 2), 'fl': flow_out(m['flow']),
                'fail': failed(m) + ([8] if m['rs'] < MIN_RS else []),
            })
        # Stocks that fail only rule 5 (price dipped under the 50-day average) are kept for the pullback mode, marked u50.
        loose = not strict and m['rs'] >= MIN_RS and template(m, skip5=True)
        # A recent Golden Cross (10, 20 and 50-day averages moved above the 200-day one) is kept even
        # when the stock does not pass the Trend Template; marked gx and shown only with that filter.
        gold = m.get('gc') is not None and 1 <= m['gc'] <= GC_DAYS
        # So is a Double Bottom (W) that is forming or broke out lately; shown only with its own filter.
        # And a stock whose EMA 9 closed above EMA 15 on the last day (ema_cross.py).
        gx = not strict and not loose and (gold or bool(m.get('db')) or bool(m.get('ec')))
        if strict or loose or gx:
            passed.append({
                'sym': s, 'name': uni[s]['name'], 'ex': uni[s]['ex'], 'rs': m['rs'],
                'px': round(m['px'], 2), 'chg': round((m['px'] / m['prev'] - 1) * 100, 2),
                'fromHi': round((1 - m['px'] / m['hi']) * 100, 1), 'aboveLo': round((m['px'] / m['lo'] - 1) * 100, 1),
                'p12': round(m['p12'] * 100, 1), 's20': round(m['s20'], 2), 's50': round(m['s50'], 2), 's100': round(m['s100'], 2), 's150': round(m['s150'], 2), 's200': round(m['s200'], 2),
                'v50': int(m['v50']),
                'pivot': round(m['pivot'], 2), 'ext': round((m['px'] / m['pivot'] - 1) * 100, 1),
            })
            if m.get('rsi') is not None:
                passed[-1]['rsi'] = round(m['rsi'], 1)
            if m.get('rv') is not None:
                passed[-1]['rv'] = round(m['rv'], 2)
            if m.get('flow'):
                passed[-1]['fl'] = flow_out(m['flow'])
            if m.get('ham') is not None:
                passed[-1]['ham'] = 1 if m['ham'] else 0
            if loose:
                passed[-1]['u50'] = True
            if gold:
                passed[-1]['gc'] = m['gc']
            if gx:
                passed[-1]['gx'] = True
            if m.get('db'):
                passed[-1]['db'] = m['db']
            if m.get('ec'):
                passed[-1]['ec'] = m['ec']
    passed.sort(key=lambda x: (-x['rs'], x['fromHi'], x['sym']))
    # volume that came in over the last UV_NEW days first, then the most volume above normal
    outside.sort(key=lambda x: (x['fl']['l'] >= UV_NEW, -x['fl']['e'], x['sym']))
    return {
        'v': 1, 'at': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
        'asOf': asof,
        'universe': universe_count, 'read': read, 'liquid': n, 'count': sum(1 for x in passed if not x.get('u50') and not x.get('gx')), 'below50': sum(1 for x in passed if x.get('u50')),
        'golden': sum(1 for x in passed if x.get('gc')), 'gcDays': GC_DAYS,
        'wdb': [sum(1 for x in passed if (x.get('db') or {}).get('s') == k) for k in 'bf'],
        # EMA 9 over EMA 15 on the last day: price above EMA 200, and still at or under it
        'wec': [sum(1 for x in passed if x.get('ec') and (x['px'] > x['ec'][2]) == up) for up in (True, False)],
        'fl': {'x': UV_X, 'calm': UV_CALM, 'days': UV_DAYS, 'win': UV_WIN, 'build': UV_BUILD, 'heavy': UV_HEAVY, 'min': UV_MIN, 'new': UV_NEW},
        'rules': {'minPrice': MIN_PRICE, 'minVol50': MIN_VOL50, 'minRS': MIN_RS},
        'source': source,
        'stocks': passed[:MAX_OUT],
        'uvx': outside[:MAX_UVX], 'uvxAll': len(outside),
    }


def write_json(dst, obj):
    os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
    tmp = dst + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, dst)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'data/scan.json')
