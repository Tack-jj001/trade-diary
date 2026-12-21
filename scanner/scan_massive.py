"""Daily Trend Template scan of US stocks with Massive's free daily market summary.

Massive's free plan allows 5 requests a minute, so the script keeps a year of
daily bars in a history folder (kept between runs by the workflow's cache) and
fetches only the days it is missing: about 260 requests the first time, one or
two a day after that.

Massive's terms allow personal use only and forbid making its data available
to anyone else. The repository is public, so everything derived from Massive
is encrypted with SCAN_PASSWORD before it is written: the results file and
the history files. The trade diary asks for the same password to read it.
Logs print counts only, never prices.

Usage: python3 scanner/scan_massive.py data/scan.enc.json
Needs MASSIVE_API_KEY and SCAN_PASSWORD in the environment, and the
'cryptography' package.
"""
import base64, datetime, gzip, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan  # universe(), measure(), build(), write_json()

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

BASE = os.environ.get('MASSIVE_BASE', 'https://api.massive.com').rstrip('/')
PER_MIN = float(os.environ.get('MASSIVE_PER_MIN', '5'))
HIST = os.environ.get('SCAN_HIST', '.scan-history')
DAYS = int(os.environ.get('SCAN_DAYS', '380'))            # calendar days of history to keep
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
    for day in have - set(want):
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
    oldest = (today - datetime.timedelta(days=DAYS + 10)).isoformat()
    st['splits'] = [s for s in st['splits'] if s[1] >= oldest]


def series(hist, uni):
    """Build per-symbol bars [(c, h, l, v, o)], oldest first, with stored splits applied."""
    splits = {}
    for sym, ex, ratio in hist.state.get('splits', []):
        splits.setdefault(sym, []).append((ex, ratio))
    bars, trading = {}, []
    for day in hist.days():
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


INDEX_URL = os.environ.get('SCAN_INDEX_URL', 'https://api.stlouisfed.org/fred/series/observations')
# The S&P 500 index never closed above this before 2017 (its 2015 peak was about 2,131), so the
# highest close in FRED's ten years is its all-time closing high once it is above this.
SPX_BEFORE, SPX_PRIOR_MAX = '2017-01-03', 2500.0


def fred_key():
    return os.environ.get('FRED_API_KEY', '').strip()


def index_market(last):
    """The S&P 500 index itself (SPX), from FRED's free daily series (the St. Louis Fed;
    closing values only, about ten years; needs a free FRED API key): its close against the 50- and 200-day lines on
    the scan's last trading day, and how far it sits below its all-time closing high.
    Massive's free plans do not carry SPX. None when FRED does not answer, so the SPY
    check is used instead."""
    key = fred_key()
    if not key:
        print('FRED_API_KEY is not set, so the S&P 500 index is skipped and SPY is used.')
        return None
    url = INDEX_URL + '?' + urllib.parse.urlencode({'series_id': 'SP500', 'api_key': key, 'file_type': 'json'})
    j = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'trade-diary-scan/1', 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            print(f'Could not read the S&P 500 index from FRED (try {attempt + 1}: HTTP {e.code}).')
            if e.code in (400, 401, 403):
                break  # a wrong or missing key; trying again will not help
        except Exception as e:
            print(f'Could not read the S&P 500 index from FRED (try {attempt + 1}: {type(e).__name__}).')
        time.sleep(5 * (attempt + 1))
    if not isinstance(j, dict) or not isinstance(j.get('observations'), list):
        return None
    days = {}
    for o in j['observations']:
        d, v = (o.get('date'), o.get('value')) if isinstance(o, dict) else (None, None)
        if not isinstance(d, str) or len(d) != 10 or not isinstance(v, str):
            continue
        try:
            datetime.date.fromisoformat(d)
            c = float(v)
        except ValueError:
            continue  # FRED writes '.' for market holidays
        if c > 0:
            days[d] = c
    seq = [d for d in sorted(days) if d <= last]
    if len(seq) < 1000 or seq[0] > SPX_BEFORE:
        print(f'The S&P 500 index history from FRED was too short this run ({len(seq)} days).')
        return None
    cl = [days[d] for d in seq]
    s50, s200, s200m = scan.sma(cl, 50), scan.sma(cl, 200), scan.sma(cl, 200, len(cl) - 20)
    hd = max(reversed(seq), key=lambda d: days[d])
    hi = days[hd]
    if hi <= SPX_PRIOR_MAX:
        print('Could not confirm the S&P 500 index all-time closing high this run.')
        return None
    print(f'S&P 500 index: close {cl[-1]:.2f} on {seq[-1]}, all-time closing high {hi:.2f} on {hd}, '
          f'{(cl[-1] / hi - 1) * 100:.2f}% from it, history from {seq[0]}.')
    return {'sym': 'SPX', 'day': seq[-1], 'c': round(cl[-1], 2), 's50': round(s50, 2), 's200': round(s200, 2),
            's200up': s200 > s200m, 'hv': 3, 'hc': True, 'ath': round(hi, 2), 'athDay': hd,
            'off': round((cl[-1] / hi - 1) * 100, 2)}


def closes(hist, uni, last):
    """Last close of every listed stock, so the diary can check the user's own plans
    (entry, stop, target) on the device. Encrypted with the rest."""
    rows = hist.get(last)['rows']
    return {s: round(r[2], 4) for s, r in rows.items() if s in uni and isinstance(r[2], (int, float)) and r[2] > 0}


def saved(dst, password):
    """The results already in dst, decrypted, or {}. Lets the backup runs skip without a
    new commit when an earlier run that day already saved the scan, and keeps SPY's
    all-time high from earlier runs."""
    try:
        f = json.load(open(dst, encoding='utf-8'))
        k = kdf(password, base64.b64decode(f['salt']))
        d = json.loads(AESGCM(k).decrypt(base64.b64decode(f['iv']), base64.b64decode(f['data']), None))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def main(dst):
    t0 = time.time()
    key, password = os.environ.get('MASSIVE_API_KEY', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not key:
        raise Stop('MASSIVE_API_KEY is not set. Add it under Settings > Secrets and variables > Actions.')
    if len(password) < 8:
        raise Stop('SCAN_PASSWORD is missing or shorter than 8 characters. Add it under Settings > Secrets and variables > Actions.')
    uni = scan.universe()
    api, hist = Api(key), History(password)
    today = datetime.date.fromisoformat(os.environ['SCAN_TODAY']) if os.environ.get('SCAN_TODAY') else datetime.datetime.now(NY).date()
    new = fetch_days(api, hist, uni, today, t0)
    fetch_splits(api, hist, today)
    hist.save_state()
    bars, trading = series(hist, uni)
    print(f'History: {len(trading)} trading days stored, {new} days fetched this run, {api.calls} requests.')
    if len(trading) < MIN_TRADING_DAYS:
        raise Stop(f'Only {len(trading)} trading days stored so far; {MIN_TRADING_DAYS} are needed. Run the workflow again to continue.')
    last = trading[-1]
    prev = saved(dst, password)
    pm = prev.get('mkt') if isinstance(prev.get('mkt'), dict) else {}
    # results saved before the S&P 500 index check from FRED (hv 3, or ixv 3 when FRED did
    # not answer and SPY was used) are scanned once more
    # not answer and SPY was used) are scanned once more, and so are SPY results saved before
    # a FRED key was added
    stale = bool(pm) and pm.get('hv') != 3 and (pm.get('ixv') != 3 or (not pm.get('ixk') and fred_key()))
    if new == 0 and prev.get('asOf') == last and not stale and not os.environ.get('SCAN_FORCE'):
        print(f'The results for the last trading day are already saved; nothing new to scan.')
        return
    got = {}
    for sym, rows in bars.items():
        if sym not in uni or len(rows) < MIN_TRADING_DAYS:
            continue
        m = scan.measure(rows)
        if m:
            got[sym] = m
    current = sum(1 for s in bars if s in uni)
    out = scan.build(uni, len(uni), got, len(got), last, 'Nasdaq Trader symbol lists, Massive daily market summary')
    mkt = index_market(last)
    if not mkt:
        mkt = market(api, today, last, pm if pm.get('sym') == 'SPY' else None)
        if mkt:
            mkt['ixv'], mkt['ixk'] = 3, bool(fred_key())
    if mkt:
        out['mkt'] = mkt
    out['close'] = closes(hist, uni, last)
    salt = os.urandom(16)
    k = kdf(password, salt)
    iv = os.urandom(12)
    ct = AESGCM(k).encrypt(iv, json.dumps(out, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), None)
    b64 = lambda b: base64.b64encode(b).decode()
    scan.write_json(dst, {'v': 2, 'enc': 'AES-GCM', 'kdf': 'PBKDF2-SHA256', 'iter': ITER, 'at': out['at'],
                          'salt': b64(salt), 'iv': b64(iv), 'data': b64(ct)})
    print(f"Scan for the last trading day: {len(got)} stocks measured out of {current} listed in history, "
          f"{out['liquid']} liquid, {out['count']} pass, {out.get('below50', 0)} more just under the 50-day line, "
          f"{len(out['close'])} closes kept, market check {'done' if mkt else 'missing'}, in {int(time.time() - t0)}s")


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else 'data/scan.enc.json')
    except Stop as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
