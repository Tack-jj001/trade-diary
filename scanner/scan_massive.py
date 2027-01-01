"""Daily Trend Template scan of US stocks with Massive's free daily market summary.

Massive's free plan allows 5 requests a minute, so the script keeps a year of
daily bars in a history folder (kept between runs by the workflow's cache) and
fetches only the days it is missing: about 260 requests the first time, one or
two a day after that. The scan itself reads only that year. For the diary's chart
the history also keeps a second, older year (SCAN_CHART_DAYS), fetched after the
scan is saved with the time left in the run, so EMA 200 on the chart has enough
data; the free plan reaches back about two years.

Massive's terms allow personal use only and forbid making its data available
to anyone else. The repository is public, so everything derived from Massive
is encrypted with SCAN_PASSWORD before it is written: the results file and
the history files. The trade diary asks for the same password to read it.
Logs print counts only, never prices.

Usage: python3 scanner/scan_massive.py data/scan.enc.json
       python3 scanner/scan_massive.py --info data/scan.enc.json   (company market cap and industry, after the scan is saved)
Needs MASSIVE_API_KEY and SCAN_PASSWORD in the environment, and the
'cryptography' package.
"""
import base64, datetime, gzip, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan  # universe(), measure(), build(), write_json()
import chart_data  # daily candles for the diary's chart
import flow_data  # one combined file for the diary's market flow picture
import double_bottom  # the W pattern on daily bars
import ema_cross  # EMA 9 over EMA 15 on the last day

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

BASE = os.environ.get('MASSIVE_BASE', 'https://api.massive.com').rstrip('/')
PER_MIN = float(os.environ.get('MASSIVE_PER_MIN', '5'))
HIST = os.environ.get('SCAN_HIST', '.scan-history')
DAYS = int(os.environ.get('SCAN_DAYS', '380'))            # calendar days of history the scan reads
CHART_DAYS = max(DAYS, int(os.environ.get('SCAN_CHART_DAYS', '730')))  # calendar days kept for the chart
BUDGET = float(os.environ.get('SCAN_BUDGET_MIN', '100')) * 60  # stop fetching after this many seconds
ITER = 310_000
WAIT_429 = float(os.environ.get('MASSIVE_429_WAIT', '65'))  # the free plan's limit is per minute
NY = zoneinfo.ZoneInfo('America/New_York')
MIN_TRADING_DAYS = 221


class Stop(Exception):
    pass


def kdf(password, salt):
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password.encode('utf-8'))


def seal(key, data):
    iv = os.urandom(12)
    return iv + AESGCM(key).encrypt(iv, data, None)


def unseal(key, blob):
    return AESGCM(key).decrypt(blob[:12], blob[12:], None)


class Api:
    def __init__(self, key):
        self.key, self.next = key, 0.0
        self.gap = 60.0 / PER_MIN + (0.5 if PER_MIN <= 10 else 0)
        self.calls = 0

    def get(self, path, params=None, url=None):
        """GET a Massive endpoint. Returns (status, json or None)."""
        if url is None:
            url = BASE + path + ('?' + urllib.parse.urlencode(params) if params else '')
        for attempt in range(6):
            wait = self.next - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.next = time.monotonic() + self.gap
            self.calls += 1
            req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + self.key, 'Accept': 'application/json',
                                                       'User-Agent': 'trade-diary-scan/1'})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise Stop('Massive refused the API key (401). Check the MASSIVE_API_KEY secret.')
                if e.code in (403, 404):
                    return e.code, None
                if e.code == 429:
                    self.next = time.monotonic() + WAIT_429
                    continue
                if attempt == 5:
                    raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == 5:
                    raise
            self.next = max(self.next, time.monotonic() + 2 ** attempt * 5)
        raise Stop('Massive kept refusing requests (rate limit).')


class History:
    """One encrypted file per weekday: {"fetched": "YYYY-MM-DD", "rows": {sym: [h, l, c, v]}}."""

    def __init__(self, password):
        os.makedirs(HIST, exist_ok=True)
        salt_file, sp = os.path.join(HIST, 'salt'), os.path.join(HIST, 'state.bin')
        self.state = {'splitsChecked': '', 'splits': []}
        self.fresh = True
        if os.path.exists(salt_file) and os.path.exists(sp):
            with open(salt_file, 'rb') as f:
                self.key = kdf(password, f.read())
            try:
                self.state = json.loads(unseal(self.key, open(sp, 'rb').read()))
                self.fresh = False
            except Exception:
                print('The saved history was locked with another SCAN_PASSWORD; starting it again.')
        if self.fresh:
            for f in os.listdir(HIST):
                os.remove(os.path.join(HIST, f))
            salt = os.urandom(16)
            with open(salt_file, 'wb') as f:
                f.write(salt)
            self.key = kdf(password, salt)
            self.save_state()

    def days(self):
        return sorted(f[:10] for f in os.listdir(HIST) if f.endswith('.bin') and f[:4].isdigit())

    def put(self, day, fetched, rows):
        path = os.path.join(HIST, day + '.bin')
        with open(path + '.tmp', 'wb') as f:
            f.write(seal(self.key, gzip.compress(json.dumps({'fetched': fetched, 'rows': rows}, separators=(',', ':')).encode())))
        os.replace(path + '.tmp', path)

    def get(self, day):
        return json.loads(gzip.decompress(unseal(self.key, open(os.path.join(HIST, day + '.bin'), 'rb').read())))

    def drop(self, day):
        os.remove(os.path.join(HIST, day + '.bin'))

    def save_state(self):
        path = os.path.join(HIST, 'state.bin')
        with open(path + '.tmp', 'wb') as f:
            f.write(seal(self.key, json.dumps(self.state).encode()))
        os.replace(path + '.tmp', path)


def weekdays(start, end):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d.isoformat()
        d += datetime.timedelta(days=1)


def fetch_days(api, hist, uni, today, t0):
    """Fetch missing weekdays, newest first, so a partial run still has the latest data."""
    start = today - datetime.timedelta(days=DAYS)
    want = list(weekdays(start, today))
    have = set(hist.days())
    keep_from = (today - datetime.timedelta(days=CHART_DAYS)).isoformat()
    for day in have:
        if day < keep_from or day > today.isoformat():
            hist.drop(day)
    missing = [d for d in reversed(want) if d not in have]
    got = 0
    for day in missing:
        if time.time() - t0 > BUDGET:
            print(f'Time budget used up; {len(missing) - got} days left for the next run.')
            break
        status, j = api.get(f'/v2/aggs/grouped/locale/us/market/stocks/{day}', {'adjusted': 'true'})
        if status == 403 and day >= (today - datetime.timedelta(days=3)).isoformat():
            continue  # not published yet on the free plan (after 8:15 PM New York time)
        if status == 403:
            raise Stop(f'Massive refused the daily summary for an older day (403). The free plan may not cover it.')
        rows = {}
        if status == 200 and j:
            for r in j.get('results') or []:
                t = r.get('T')
                if t in uni and isinstance(r.get('c'), (int, float)):
                    rows[t] = day_row(r)
        hist.put(day, today.isoformat(), rows)  # an empty day is a market holiday
        got += 1
    add_open(api, hist, uni, today)
    return got


def day_row(r):
    o = r.get('o')
    return [r.get('h'), r.get('l'), r['c'], r.get('v') or 0, o if isinstance(o, (int, float)) else None]


def add_open(api, hist, uni, today):
    """Days stored before the open was kept have 4 values per row. The Hammer check
    only needs the open of the latest trading day, so fetch that one day again (1 request)."""
    for day in reversed(hist.days()):
        rec = hist.get(day)
        rows = rec['rows']
        if not rows:
            continue  # holiday
        if any(len(v) >= 5 for v in rows.values()):
            return
        status, j = api.get(f'/v2/aggs/grouped/locale/us/market/stocks/{day}', {'adjusted': 'true'})
        if status != 200 or not j:
            print(f'Could not read the open prices for {day} (HTTP {status}); the Hammer check waits for the next run.')
            return
        for r in j.get('results') or []:
            t = r.get('T')
            if t in rows and isinstance(r.get('c'), (int, float)):
                rows[t] = day_row(r)
        hist.put(day, rec['fetched'], rows)
        print(f'Added open prices for {day}.')
        return


def fetch_splits(api, hist, today):
    """Record splits since the last check, so older stored days can be adjusted."""
    st = hist.state
    since = st.get('splitsChecked') or ''
    if hist.fresh or not since:
        st['splitsChecked'] = today.isoformat()
        st['splits'] = []
        return
    params = {'execution_date.gt': since, 'execution_date.lte': today.isoformat(), 'limit': 5000}
    status, j = api.get('/stocks/v1/splits', params)
    pages = 0
    while status == 200 and j:
        for s in j.get('results') or []:
            f, t = s.get('split_from'), s.get('split_to')
            if s.get('ticker') and s.get('execution_date') and f and t:
                st['splits'].append([s['ticker'], s['execution_date'], float(f) / float(t)])
        nxt = j.get('next_url')
        pages += 1
        if not nxt or pages > 20:
            break
        status, j = api.get(None, url=nxt)
    if status != 200:
        print(f'Could not read splits this run (HTTP {status}); will try again next run.')
        return
    st['splitsChecked'] = today.isoformat()
    oldest = (today - datetime.timedelta(days=CHART_DAYS + 10)).isoformat()
    st['splits'] = [s for s in st['splits'] if s[1] >= oldest]


def series(hist, uni, since='', dates=None):
    """Build per-symbol bars [(c, h, l, v, o)], oldest first, with stored splits applied.
    Only days from `since` on, so the older year kept for the chart does not change the scan.
    dates, when given, is filled with each symbol's list of days, matching its bars."""
    splits = {}
    for sym, ex, ratio in hist.state.get('splits', []):
        splits.setdefault(sym, []).append((ex, ratio))
    bars, trading = {}, []
    for day in hist.days():
        if day < since:
            continue
        rec = hist.get(day)
        rows, fetched = rec['rows'], rec['fetched']
        if not rows:
            continue
        trading.append(day)
        for sym, row in rows.items():
            h, l, c, v = row[:4]
            o = row[4] if len(row) > 4 else None
            k = 1.0
            for ex, ratio in splits.get(sym, ()):
                if day < ex and fetched < ex:
                    k *= ratio
            if k != 1.0:
                h, l, c, v, o = (h * k if h else h), (l * k if l else l), c * k, (v / k if v else v), (o * k if o else o)
            bars.setdefault(sym, []).append((c, h, l, v, o))
            if dates is not None:
                dates.setdefault(sym, []).append(day)
    return bars, trading


# SPY's highest price before 2025 stayed under this (its 2024 peak was about $609). The free
# Massive plan reaches back about two years, so once the highest bar it returns is above this
# and the data starts no later than SPY_BEFORE, that bar is SPY's all-time high.
SPY_BEFORE, SPY_PRIOR_MAX = '2025-01-02', 650.0


def spy_bars(api, frm, today):
    status, j = api.get(f'/v2/aggs/ticker/SPY/range/1/day/{frm}/{today.isoformat()}',
                        {'adjusted': 'true', 'sort': 'asc', 'limit': 50000})
    if status != 200 or not j:
        return status, {}
    days = {}
    for r in j.get('results') or []:
        t, c, h = r.get('t'), r.get('c'), r.get('h')
        if isinstance(t, (int, float)) and isinstance(c, (int, float)) and c > 0:
            hi = h if isinstance(h, (int, float)) and h >= c else c
            days[datetime.datetime.fromtimestamp(t / 1000, NY).date().isoformat()] = (c, hi)
    return status, days


def market(api, today, last, prev=None):
    """S&P 500 through the SPY fund: its close against the 50- and 200-day lines on the
    scan's last trading day, and how far it sits below its all-time high. One request
    for as much history as Massive gives (about two years on the free plan); None when
    Massive does not answer. prev is the market block saved by an earlier run, so a
    high found then is kept even after it drops out of the two-year window."""
    status, days = spy_bars(api, (today - datetime.timedelta(days=729)).isoformat(), today)
    if not days:
        status, days = spy_bars(api, (today - datetime.timedelta(days=420)).isoformat(), today)
    if not days:
        print(f'Could not read the S&P 500 fund this run (HTTP {status}).')
        return None
    seq = [d for d in sorted(days) if d <= last]
    cl = [days[d][0] for d in seq]
    if len(cl) < 221:
        print('Not enough S&P 500 fund history this run.')
        return None
    s50, s200, s200m = scan.sma(cl, 50), scan.sma(cl, 200), scan.sma(cl, 200, len(cl) - 20)
    day = seq[-1]
    out = {'sym': 'SPY', 'day': day, 'c': round(cl[-1], 2), 's50': round(s50, 2), 's200': round(s200, 2),
           's200up': s200 > s200m, 'hv': 1}
    hd = max(reversed(seq), key=lambda d: days[d][1])
    hi = days[hd][1]
    old = prev if isinstance(prev, dict) else {}
    known = isinstance(old.get('ath'), (int, float)) and old['ath'] > SPY_PRIOR_MAX \
        and isinstance(old.get('athDay'), str) and old['athDay'] <= last
    if known and old['ath'] > hi:
        hi, hd = float(old['ath']), old['athDay']
    # a high confirmed by an earlier run stays confirmed: the runs are daily, so every bar
    # since then is inside this run's window
    if known or (seq[0] <= SPY_BEFORE and hi > SPY_PRIOR_MAX):
        out.update({'ath': round(hi, 2), 'athDay': hd, 'off': round((cl[-1] / hi - 1) * 100, 2)})
    else:
        print('Could not confirm the S&P 500 fund\'s all-time high this run.')
    return out


INDEX_TICKER = os.environ.get('SCAN_INDEX_TICKER', 'I:COMP')
# The Nasdaq Composite never traded above this before 2025 (its 2024 peak was about 20,205 on
# Dec 16, 2024). Once the data starts no later than IX_BEFORE and its highest bar is above this,
# that bar is the index's all-time high.
IX_BEFORE, IX_PRIOR_MAX = '2025-01-02', 20500.0


def index_bars(api, frm, today):
    status, j = api.get(f'/v2/aggs/ticker/{INDEX_TICKER}/range/1/day/{frm}/{today.isoformat()}',
                        {'sort': 'asc', 'limit': 50000})
    if status != 200 or not j:
        return status, {}
    days = {}
    for r in j.get('results') or []:
        t, c, h = r.get('t'), r.get('c'), r.get('h')
        if isinstance(t, (int, float)) and isinstance(c, (int, float)) and c > 0:
            hi = h if isinstance(h, (int, float)) and h >= c else c
            days[datetime.datetime.fromtimestamp(t / 1000, NY).date().isoformat()] = (c, hi)
    return status, days


def index_market(api, today, last, prev=None):
    """The Nasdaq Composite index itself (IXIC; I:COMP at Massive, in its free Indices plan,
    same key): its close against the 50- and 200-day lines on the scan's last trading day,
    and how far it sits below its all-time high (intraday). None when Massive does not
    answer, so the SPY check is used instead. prev is the market block saved by an earlier
    run, so a high found then is kept even after it drops out of the history window."""
    status, days = index_bars(api, (today - datetime.timedelta(days=729)).isoformat(), today)
    if not days:
        status, days = index_bars(api, (today - datetime.timedelta(days=400)).isoformat(), today)
    if not days:
        print(f'Could not read the Nasdaq Composite ({INDEX_TICKER}) this run (HTTP {status}).')
        return None
    seq = [d for d in sorted(days) if d <= last]
    cl = [days[d][0] for d in seq]
    if len(cl) < 221:
        print(f'Not enough Nasdaq Composite history this run ({len(cl)} days).')
        return None
    s50, s200, s200m = scan.sma(cl, 50), scan.sma(cl, 200), scan.sma(cl, 200, len(cl) - 20)
    out = {'sym': 'IXIC', 'day': seq[-1], 'c': round(cl[-1], 2), 's50': round(s50, 2), 's200': round(s200, 2),
           's200up': s200 > s200m, 'hv': 4}
    hd = max(reversed(seq), key=lambda d: days[d][1])
    hi = days[hd][1]
    print(f'Nasdaq Composite: {len(seq)} days from {seq[0]} to {seq[-1]}, close {cl[-1]:.2f}, '
          f'highest {hi:.2f} on {hd}, {(cl[-1] / hi - 1) * 100:.2f}% from it.')
    old = prev if isinstance(prev, dict) else {}
    known = isinstance(old.get('ath'), (int, float)) and old['ath'] > IX_PRIOR_MAX \
        and isinstance(old.get('athDay'), str) and old['athDay'] <= last
    if known and old['ath'] > hi:
        hi, hd = float(old['ath']), old['athDay']
    if known or (seq[0] <= IX_BEFORE and hi > IX_PRIOR_MAX):
        out.update({'ath': round(hi, 2), 'athDay': hd, 'off': round((cl[-1] / hi - 1) * 100, 2)})
    else:
        print('Could not confirm the Nasdaq Composite all-time high this run: the history does not reach back far enough.')
    return out


def closes(hist, uni, last):
    """Last close of every listed stock, so the diary can check the user's own plans
    (entry, stop, target) on the device. Encrypted with the rest."""
    rows = hist.get(last)['rows']
    return {s: round(r[2], 4) for s, r in rows.items() if s in uni and isinstance(r[2], (int, float)) and r[2] > 0}


def highlow(hist, uni, last):
    """The day's high and low of every listed stock, so the diary can tell when a
    watched stock touched its buy price during the day, not only at the close."""
    rows = hist.get(last)['rows']
    ok = lambda v: isinstance(v, (int, float)) and v > 0
    return {s: [round(r[0], 4), round(r[1], 4)] for s, r in rows.items()
            if s in uni and ok(r[0]) and ok(r[1]) and ok(r[2]) and r[1] <= r[2] <= r[0]}


def saved(dst, password):
    """The results already in dst, decrypted, or {}. Lets the backup runs skip without a
    new commit when an earlier run that day already saved the scan, and keeps the
    all-time high from earlier runs."""
    try:
        f = json.load(open(dst, encoding='utf-8'))
        k = kdf(password, base64.b64decode(f['salt']))
        d = json.loads(AESGCM(k).decrypt(base64.b64decode(f['iv']), base64.b64decode(f['data']), None))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def fetch_chart_days(api, hist, uni, today, deadline):
    """Fetch, newest first, the older weekdays kept only for the chart (older than the
    scan's year, up to CHART_DAYS back), until the deadline. A day Massive refuses with
    403 is past what the plan covers: older days are not asked for again."""
    st = hist.state
    start = (today - datetime.timedelta(days=CHART_DAYS)).isoformat()
    floor = st.get('chartFloor') or ''
    end = today - datetime.timedelta(days=DAYS + 1)
    have = set(hist.days())
    missing = [d for d in reversed(list(weekdays(today - datetime.timedelta(days=CHART_DAYS), end)))
               if d not in have and d >= start and d >= floor]
    got = left = 0
    for i, day in enumerate(missing):
        left = len(missing) - i
        if time.time() > deadline:
            print(f'Chart: time budget used up; {left} older days left for the next run.')
            break
        try:
            status, j = api.get(f'/v2/aggs/grouped/locale/us/market/stocks/{day}', {'adjusted': 'true'})
        except Exception as e:
            print(f'Chart: older days stopped this run ({type(e).__name__}); trying again next run.')
            break
        if status == 403:
            nxt = (datetime.date.fromisoformat(day) + datetime.timedelta(days=1)).isoformat()
            st['chartFloor'] = nxt
            print(f'Chart: Massive does not cover days before {nxt}; the chart starts there.')
            left = 0
            break
        if status != 200 or not j:
            print(f'Chart: could not read an older day (HTTP {status}); trying again next run.')
            break
        rows = {}
        for r in j.get('results') or []:
            t = r.get('T')
            if t in uni and isinstance(r.get('c'), (int, float)):
                rows[t] = day_row(r)
        hist.put(day, today.isoformat(), rows)  # an empty day is a market holiday
        got += 1
        left -= 1
    hist.save_state()
    return got, left


def chart_step(api, hist, uni, password, today, t0):
    """Write the in-app chart files (data/chart). A failure here never stops the scan:
    the results are already saved when this runs."""
    try:
        got, left = fetch_chart_days(api, hist, uni, today, t0 + BUDGET)
        if got or left:
            print(f'Chart: fetched {got} older days for the chart, {left} still to fetch.')
        n = chart_data.backfill_opens(api, hist, t0 + BUDGET)
        if n:
            print(f'Chart: added open prices to {n} stored days.')
        print(chart_data.write(hist, uni, password, kdf, today))
    except Exception as e:
        print(f'Chart files were not updated this run: {type(e).__name__}', file=sys.stderr)
    try:
        print(flow_data.write(hist, uni, password, kdf, today))
    except Exception as e:
        print(f'The market flow file was not updated this run: {type(e).__name__}', file=sys.stderr)


INFO_DAYS = int(os.environ.get('SCAN_INFO_DAYS', '45'))     # refresh a company's shares and industry after this many days
INFO_RETRY = int(os.environ.get('SCAN_INFO_RETRY', '14'))   # ask again this often for a ticker Massive had nothing for
INFO_FLOW = int(os.environ.get('SCAN_INFO_FLOW', '100'))    # at most this many stocks of the flow picture asked per run, after the results' own
INFO_BUDGET = float(os.environ.get('SCAN_INFO_MIN', '45')) * 60


def info_rows(hist, syms):
    """Cached company facts for these symbols: {sym: [weighted shares, market cap, SIC code]}.
    Market cap here is Massive's figure on the day it was read; the diary multiplies the
    shares by the latest close instead when shares are known."""
    cache = hist.state.get('info') or {}
    out = {}
    for s in syms:
        r = cache.get(s)
        if isinstance(r, list) and len(r) >= 4 and (r[0] or r[1] or r[2]):
            out[s] = [r[0], r[1], r[2]]
    return out


def ticker_info(j):
    """[weighted shares, market cap, SIC code] from a Ticker Overview answer."""
    r = (j or {}).get('results') or {}
    num = lambda v: v if isinstance(v, (int, float)) and v > 0 else 0
    wso = num(r.get('weighted_shares_outstanding')) or num(r.get('share_class_shares_outstanding'))
    try:
        sic = int(str(r.get('sic_code') or '0').strip() or 0)
    except ValueError:
        sic = 0
    return [int(wso), int(num(r.get('market_cap'))), sic if 0 < sic < 10000 else 0]


def info_main(dst):
    """Second step of the run, after the scan's results are saved and pushed: read
    Massive's Ticker Overview for the stocks in the results that have no company facts yet
    (or old ones), keep them in the encrypted history state, and add them to the results
    file. Runs until its time budget is used; later runs carry on where it stopped."""
    t0 = time.time()
    key, password = os.environ.get('MASSIVE_API_KEY', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not key or len(password) < 8:
        raise Stop('MASSIVE_API_KEY or SCAN_PASSWORD is missing.')
    job0 = float(os.environ.get('SCAN_JOB_T0') or t0)
    deadline = min(t0 + INFO_BUDGET, job0 + float(os.environ.get('SCAN_JOB_MIN', '110')) * 60)
    prev = saved(dst, password)
    stocks = prev.get('stocks') if isinstance(prev.get('stocks'), list) else []
    if not stocks:
        print('Company info: no saved results to add to.')
        return
    api, hist = Api(key), History(password)
    today = datetime.date.fromisoformat(os.environ['SCAN_TODAY']) if os.environ.get('SCAN_TODAY') else datetime.datetime.now(NY).date()
    cache = hist.state.setdefault('info', {})
    syms = [x['sym'] for x in stocks if isinstance(x, dict) and isinstance(x.get('sym'), str)]
    first = [s for s, x in zip(syms, stocks) if not x.get('u50') and not x.get('gx')]
    # then the unusual-volume stocks outside the scan, then the rest
    extra = [x['sym'] for x in prev.get('uvx') or [] if isinstance(x, dict) and isinstance(x.get('sym'), str)]
    order = list(dict.fromkeys(first + extra + syms))
    syms = order

    def due(s):
        r = cache.get(s)
        if not (isinstance(r, list) and len(r) >= 4):
            return True
        age = (today - datetime.date.fromisoformat(r[3])).days
        return age >= (INFO_DAYS if (r[0] or r[1] or r[2]) else INFO_RETRY)

    todo = [s for s in order if due(s)]
    # last, a share of the most traded stocks in the market flow picture, for their industry
    try:
        more = [s for s in flow_data.symbols(password, kdf) if s not in set(order) and due(s)]
        todo += more[:INFO_FLOW]
    except Exception as e:
        print(f'Flow: its stocks could not be read ({type(e).__name__}).', file=sys.stderr)
    got = 0
    for i, s in enumerate(todo):
        if time.time() + api.gap > deadline:
            break
        try:
            status, j = api.get('/v3/reference/tickers/' + urllib.parse.quote(s, safe=''))
        except Stop:
            raise
        except Exception as e:
            print(f'Company info: stopped this run ({type(e).__name__}); carrying on next run.')
            break
        if status == 200 and j:
            cache[s] = ticker_info(j) + [today.isoformat()]
        elif status in (403, 404):
            cache[s] = [0, 0, 0, today.isoformat()]
        else:
            print(f'Company info: Massive answered HTTP {status}; carrying on next run.')
            break
        got += 1
        if got % 25 == 0:
            hist.save_state()
    # keep the cache to symbols seen in the last results plus recent ones, so it stays small
    if len(cache) > 6000:
        for s in sorted(cache, key=lambda s: cache[s][3])[:len(cache) - 6000]:
            del cache[s]
    hist.save_state()
    try:
        print(flow_data.add_info(password, kdf, cache))
    except Exception as e:
        print(f'Flow: industries were not added this run ({type(e).__name__}).', file=sys.stderr)
    info = info_rows(hist, syms)
    have_both = sum(1 for s in syms if s in info and (info[s][0] or info[s][1]) and info[s][2])
    left = len([s for s in order if due(s)])
    print(f'Company info: read {got} tickers this run in {int(time.time() - t0)}s; '
          f'{len(info)} of {len(syms)} stocks in the results have company info, {have_both} with both market cap and industry; {left} still to read.')
    if prev.get('info') == info:
        print('Company info: no change to the results file.')
        return
    prev['info'] = info
    salt = os.urandom(16)
    k = kdf(password, salt)
    iv = os.urandom(12)
    ct = AESGCM(k).encrypt(iv, json.dumps(prev, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), None)
    b64 = lambda b: base64.b64encode(b).decode()
    scan.write_json(dst, {'v': 2, 'enc': 'AES-GCM', 'kdf': 'PBKDF2-SHA256', 'iter': ITER, 'at': prev.get('at'),
                          'salt': b64(salt), 'iv': b64(iv), 'data': b64(ct)})


LIST_TRIES, LIST_WAIT = 4, float(os.environ.get('SCAN_LIST_WAIT', '45'))


def listed(hist):
    """Today's symbol list, or None when it keeps coming back incomplete. Nasdaq Trader now and then
    answers with an empty or partial list; a scan with it would replace good results with next to
    nothing and store the day's prices without most stocks. Compared with the last stored day."""
    for i in range(LIST_TRIES):
        if i:
            time.sleep(LIST_WAIT)
        uni = scan.universe()
        if uni and (not any(hist.get(d)['rows'] for d in hist.days()[-10:]) or flow_data.covered(hist, uni) >= 0.8):
            return uni
        print(f'The symbol list looks incomplete ({len(uni)} symbols), try {i + 1} of {LIST_TRIES}.')
    print('Nothing was scanned; the saved results are kept for the next run.')
    return None


def main(dst):
    t0 = time.time()
    key, password = os.environ.get('MASSIVE_API_KEY', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not key:
        raise Stop('MASSIVE_API_KEY is not set. Add it under Settings > Secrets and variables > Actions.')
    if len(password) < 8:
        raise Stop('SCAN_PASSWORD is missing or shorter than 8 characters. Add it under Settings > Secrets and variables > Actions.')
    api, hist = Api(key), History(password)
    uni = listed(hist)
    if not uni:
        return
    today = datetime.date.fromisoformat(os.environ['SCAN_TODAY']) if os.environ.get('SCAN_TODAY') else datetime.datetime.now(NY).date()
    new = fetch_days(api, hist, uni, today, t0)
    fetch_splits(api, hist, today)
    hist.save_state()
    dates = {}
    bars, trading = series(hist, uni, (today - datetime.timedelta(days=DAYS)).isoformat(), dates)
    print(f'History: {len(trading)} trading days stored, {new} days fetched this run, {api.calls} requests.')
    if len(trading) < MIN_TRADING_DAYS:
        raise Stop(f'Only {len(trading)} trading days stored so far; {MIN_TRADING_DAYS} are needed. Run the workflow again to continue.')
    last = trading[-1]
    prev = saved(dst, password)
    pm = prev.get('mkt') if isinstance(prev.get('mkt'), dict) else {}
    # results saved before the Nasdaq Composite check (hv 4, or ixv 4 when Massive did not
    # answer for the index and SPY was used) are scanned once more
    stale = bool(pm) and pm.get('hv') != 4 and pm.get('ixv') != 4
    # results saved before the Golden Cross count are scanned once more
    stale = stale or (bool(prev) and 'golden' not in prev)
    # results saved before the day's high and low were kept are scanned once more
    stale = stale or (bool(prev) and 'hl' not in prev)
    # results saved before unusual volume was measured over several days are scanned once more
    stale = stale or (bool(prev) and 'fl' not in prev)
    # results saved before the Double Bottom check are scanned once more
    stale = stale or (bool(prev) and 'wdb' not in prev)
    # so are results saved before the EMA 9 over EMA 15 check
    stale = stale or (bool(prev) and 'wec' not in prev)
    if new == 0 and prev.get('asOf') == last and not stale and not os.environ.get('SCAN_FORCE'):
        print(f'The results for the last trading day are already saved; nothing new to scan.')
        chart_step(api, hist, uni, password, today, t0)
        return
    # EMA 200 needs all the days kept for the chart; with the scan's own year it would differ from the chart's line
    full, _ = series(hist, uni)
    got = {}
    for sym, rows in bars.items():
        if sym not in uni or len(rows) < MIN_TRADING_DAYS:
            continue
        m = scan.measure(rows)
        if m:
            got[sym] = m
            if m['px'] >= scan.MIN_PRICE and (m['v50'] or 0) >= scan.MIN_VOL50 and dates[sym][-1] == last:
                m['db'] = double_bottom.find(dates[sym], rows)
                m['ec'] = ema_cross.fresh([r[0] for r in full.get(sym, ())])
    scan.mark_flows(got, bars, dates, trading)
    current = sum(1 for s in bars if s in uni)
    out = scan.build(uni, len(uni), got, len(got), last, 'Nasdaq Trader symbol lists, Massive daily market summary')
    mkt = index_market(api, today, last, pm if pm.get('sym') == 'IXIC' else None)
    if not mkt:
        mkt = market(api, today, last, pm if pm.get('sym') == 'SPY' else None)
        if mkt:
            mkt['ixv'] = 4
    if mkt:
        out['mkt'] = mkt
    out['close'] = closes(hist, uni, last)
    out['hl'] = highlow(hist, uni, last)
    out['info'] = info_rows(hist, [x['sym'] for x in out['stocks'] + out['uvx']])
    salt = os.urandom(16)
    k = kdf(password, salt)
    iv = os.urandom(12)
    ct = AESGCM(k).encrypt(iv, json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), None)
    b64 = lambda b: base64.b64encode(b).decode()
    scan.write_json(dst, {'v': 2, 'enc': 'AES-GCM', 'kdf': 'PBKDF2-SHA256', 'iter': ITER, 'at': out['at'],
                          'salt': b64(salt), 'iv': b64(iv), 'data': b64(ct)})
    print(f"Scan for the last trading day: {len(got)} stocks measured out of {current} listed in history, "
          f"{out['liquid']} liquid, {out['count']} pass, {out.get('below50', 0)} more just under the 50-day line, "
          f"{len(out['close'])} closes and {len(out['hl'])} day ranges kept, market check {'done' if mkt else 'missing'}, {out.get('golden', 0)} with a Golden Cross "
          f"in the last {scan.GC_DAYS} days, {sum(1 for x in out['stocks'] if 'fl' in x and not x.get('u50') and not x.get('gx'))} with volume coming in "
          f"over the last {scan.UV_WIN} days after a quiet spell and {out['uvxAll']} more outside the scan, "
          f"Double Bottom: {out['wdb'][0]} broke out and {out['wdb'][1]} forming "
          f"({sum(1 for x in out['stocks'] if 'db' in x and not x.get('u50') and not x.get('gx'))} of them pass the scan), "
          f"EMA 9 over EMA 15 today: {out['wec'][0]} above EMA 200 and {out['wec'][1]} under it, "
          f"{len(out['stocks'])} stocks in the file, in {int(time.time() - t0)}s")
    chart_step(api, hist, uni, password, today, t0)


if __name__ == '__main__':
    try:
        args = [a for a in sys.argv[1:] if a != '--info']
        dst = args[0] if args else 'data/scan.enc.json'
        if '--info' in sys.argv[1:]:
            info_main(dst)
        else:
            main(dst)
    except Stop as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
