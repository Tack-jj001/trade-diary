"""Quarterly results for the diary's "สรุปข่าว" tab, from the filings US companies make to the SEC.

Two requests a run at most: the SEC's ticker list and its nightly bulk file of every company's
figures (companyfacts.zip); a file that hasn't changed since the last run isn't fetched again.
The SEC asks automated readers to name a contact. It comes from the repository secret SEC_CONTACT,
goes only into the request header, and is never printed or saved. Without that secret, or without
SCAN_PASSWORD, this script does nothing.

Kept for every listed company: its last ROWS quarters with revenue, net profit, diluted profit per
share and gross profit. A fourth quarter is never filed on its own, so it is the full year less the
nine months before it. Companies that file no quarterly figures in US dollars (most foreign ones,
funds, and new listings until their first report) have none. No list of the user's stocks is used.

Files, encrypted like the news and beside it: fin.bin (everything) and fin2.bin (what changed since),
so that a usual day writes a small file. Logs print counts only.

Usage: python3 scanner/results.py data/news     (after news.py, which makes the key and the index)
"""
import base64, collections, datetime, json, multiprocessing, os, re, shutil, sys, tempfile, time
import urllib.error, urllib.request, zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from news import CHECK, SYM, pack, put, unpack
from scan_massive import ITER, Stop, kdf, seal, unseal

TICKERS = 'https://www.sec.gov/files/company_tickers.json'
BULK = 'https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip'
ROWS, STALE, REBASE = 6, 220, 0.2  # quarters kept; oldest last quarter in days; share of changes that rewrites fin.bin
REV = ('Revenues', 'RevenuesNetOfInterestExpense', 'RevenueFromContractWithCustomerExcludingAssessedTax',
       'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueNet')
NI = ('NetIncomeLoss', 'NetIncomeLossAvailableToCommonStockholdersBasic', 'ProfitLoss')
EPS = ('EarningsPerShareDiluted', 'EarningsPerShareBasicAndDiluted', 'EarningsPerShareBasic')
GP, SHS = ('GrossProfit',), ('WeightedAverageNumberOfDilutedSharesOutstanding', 'WeightedAverageNumberOfSharesOutstandingBasic')
day = datetime.date.fromisoformat


def facts(g, tag, unit):
    """{(start, end): value} for one figure, the newest filing winning, as restated after a split."""
    out, seen = {}, {}
    for r in ((g.get(tag) or {}).get('units') or {}).get(unit) or []:
        try:
            k, v, f = (day(r['start']), day(r['end'])), r['val'], r['filed']
        except (KeyError, ValueError, TypeError):
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool) and f >= seen.get(k, ''):
            out[k], seen[k] = v, f
    return out


def quarters(f):
    """{end: (value, filed on its own?)}: a quarter as filed, or a year-to-date figure less the one before it."""
    out = {}
    for (s, e), v in f.items():
        if 75 <= (e - s).days <= 125 and (e not in out or abs((e - s).days - 91) < out[e][2]):
            out[e] = (v, True, abs((e - s).days - 91))
    by = collections.defaultdict(list)
    for (s, e), v in f.items():
        if (e - s).days < 385:
            by[s].append((e, v))
    for l in by.values():
        l.sort()
        for (e0, v0), (e, v) in zip(l, l[1:]):
            if e not in out and 75 <= (e - e0).days <= 125:
                out[e] = (v - v0, False, 0)
    return {e: x[:2] for e, x in out.items()}


def near(d, e, days):
    """The entry of d whose date is closest to e, within some days; fiscal quarters shift by a few."""
    k = min(d, key=lambda x: abs((x - e).days), default=None)
    return k if k is not None and abs((k - e).days) <= days else None


def pick(g, tags, unit, last, ago):
    """The first tag that has the last quarter and the one a year before; else the first with the last quarter."""
    got = [(t, q) for t, q in ((t, quarters(facts(g, t, unit))) for t in tags) if last in q]
    return next((x for x in got if near(x[1], ago, 12)), got[0] if got else (None, {}))


def sig(v, n=5):
    if v is None or v == 0:
        return v
    v = float(f'{v:.{n}g}')
    return int(v) if v == int(v) else v


def company(j, today):
    """[[end, fiscal year, quarter, filed, revenue, net profit, per share, gross profit], …] newest first, or None."""
    g = (j.get('facts') or {}).get('us-gaap') or {}
    ends = set().union(*(quarters(facts(g, t, 'USD')) for t in NI))
    if not ends or not 0 <= (today - max(ends)).days <= STALE:
        return None
    last = max(ends)
    ago = last - datetime.timedelta(days=364)
    (_, ni), (_, rev), (_, gp) = (pick(g, t, 'USD', last, ago) for t in (NI, REV, GP))
    et, eps = pick(g, EPS, 'USD/shares', last, ago)
    # when the quarter was first filed, and what the company itself calls it
    own = [r for t in NI for r in ((g.get(t) or {}).get('units') or {}).get('USD') or [] if r.get('end') == last.isoformat()
           and re.match(r'10-[QK]', str(r.get('form'))) and r.get('filed') and isinstance(r.get('fy'), int)]
    if not own:
        return None
    r0 = min(own, key=lambda r: r['filed'])
    q0 = {'Q1': 1, 'Q2': 2, 'Q3': 3, 'Q4': 4, 'FY': 4}.get(r0.get('fp'))
    if not q0 or not 2000 < r0['fy'] < 2100:
        return None
    # profit per share of a derived quarter doesn't subtract exactly; take profit over shares when that says otherwise
    ey, sy, ny = (facts(g, t, u) for t, u in ((et or EPS[0], 'USD/shares'), (SHS[0], 'shares'), (NI[0], 'USD')))
    for e, (v, direct) in list(eps.items()):
        if direct:
            continue
        k = next((k for k in ey if k[1] == e and (k[1] - k[0]).days > 340), None)
        sh, n = sy.get(k), ni.get(near(ni, e, 4), (None,))[0]
        if not sh or n is None or k not in ny:
            continue
        est = n / sh
        if abs(est - v) > max(.03, abs(v) * .1):
            if abs(ny[k] / sh - ey[k]) <= max(.02, abs(ey[k]) * .03):
                eps[e] = (est, False)
            else:
                del eps[e]
    rows, base, sh0 = [], r0['fy'] * 4 + q0 - 1, None
    for i in range(ROWS):
        want = last - datetime.timedelta(days=round(i * 91.31))
        e = near(ni, want, 30)  # quarters of 12 to 17 weeks shift by up to 23 days
        if e is None or rows and rows[-1][0] == e.isoformat():
            continue
        val = lambda d: d[k][0] if (k := near(d, e, 4)) is not None else None
        n, p, r = val(ni), val(eps), val(rev)
        # a share count that jumps between quarters means a split that older filings don't reflect
        if n and p and abs(p) >= .05:
            sh = n / p
            sh0 = sh0 or sh
            if sh <= 0 or not .55 < sh / sh0 < 1.8:
                p = None if i else p
        y, q = divmod(base - i, 4)
        if r is not None and r < 0:
            r = None
        rows.append([e.isoformat(), y, q + 1, r0['filed'] if not i else e.isoformat(), sig(r), sig(n), None if p is None else round(p, 2), sig(val(gp))])
    if len(rows) < 1 or rows[0][0] != last.isoformat():
        return None
    return rows


def get(url, contact, path=None, since=None):
    """GET one SEC address. Returns (body or None when saved to path, Last-Modified); body False: not changed."""
    h = {'User-Agent': f'trade-diary personal use {contact}', 'Accept-Encoding': 'identity'}
    if since:
        h['If-Modified-Since'] = since
    for n in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
                lm = r.headers.get('Last-Modified') or ''
                if path is None:
                    return r.read(), lm
                if since and lm == since:
                    return False, lm
                with open(path, 'wb') as f:
                    shutil.copyfileobj(r, f, 1 << 20)
                size = int(r.headers.get('Content-Length') or 0)
                if size and os.path.getsize(path) != size:
                    raise TimeoutError
                return None, lm
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return False, since
            if e.code in (403, 404) or n == 2:
                raise Stop(f'The SEC answered HTTP {e.code}; the saved results stay as they are.')
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if n == 2:
                raise Stop('Could not reach the SEC; the saved results stay as they are.')
        time.sleep(30 * (n + 1))


Z = None


def opened(path):
    global Z
    Z = zipfile.ZipFile(path)


def one(a):
    cik, today = a
    try:
        with Z.open(f'CIK{cik:010d}.json') as f:
            return cik, company(json.load(f), today)
    except KeyError:
        return cik, None
    except Exception as e:  # one odd filing must not stop the rest
        return cik, type(e).__name__


def main(dst):
    contact, password = os.environ.get('SEC_CONTACT', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not contact:
        print('No SEC_CONTACT secret yet, so no results are read.')
        return
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', contact):
        raise Stop('SEC_CONTACT is not an email address.')
    try:
        kj = json.load(open(os.path.join(dst, 'key.json'), encoding='utf-8'))
        key = kdf(password, base64.b64decode(kj['salt']))
        assert kj['iter'] == ITER and unseal(key, base64.b64decode(kj['check'])) == CHECK
    except Exception:
        raise Stop('The news key is missing or was made with another password; run news.py first.')
    ip, bp, dp = (os.path.join(dst, f) for f in ('index.bin', 'fin.bin', 'fin2.bin'))
    ix = unpack(key, ip)
    if not ix:
        raise Stop('The news index is missing; run news.py first.')
    base, more = (unpack(key, bp) or {}).get('s') or {}, (unpack(key, dp) or {}).get('s') or {}
    today = datetime.datetime.now(datetime.timezone.utc).date()
    with tempfile.TemporaryDirectory() as tmp:
        zp = os.path.join(tmp, 'facts.zip')
        t0 = time.monotonic()
        body, lm = get(BULK, contact, zp, ix.get('finlm') if base else None)
        if body is False:
            print('The SEC file has not changed since the last run.')
            return
        t1 = time.monotonic()
        time.sleep(1)
        syms = collections.defaultdict(list)
        for r in json.loads(get(TICKERS, contact)[0]).values():
            s = str(r.get('ticker', '')).upper().replace('-', '.')
            if SYM.fullmatch(s):
                syms[int(r['cik_str'])].append(s)
        with multiprocessing.Pool(os.cpu_count(), opened, (zp,)) as p:
            res = dict(p.imap_unordered(one, [(c, today) for c in syms], 8))
        size = os.path.getsize(zp)
    bad = collections.Counter(v for v in res.values() if isinstance(v, str))
    now = {s: v for c, v in res.items() if isinstance(v, list) for s in syms[c]}
    print(f'Results: {size >> 20} MB read in {t1 - t0:.0f} s, worked out in {time.monotonic() - t1:.0f} s; {len(syms)} companies, '
          f'{sum(isinstance(v, list) for v in res.values())} with quarterly figures ({len(now)} tickers), odd files {dict(bad)}.')
    if len(now) < 1000 or base and len(now) < .7 * len({**base, **more}):
        raise Stop('Far fewer companies than expected; the saved results stay as they are.')
    n = [sum(r[0][i] is not None for r in now.values()) for i in (4, 5, 6, 7)]
    print(f'Last quarter has revenue for {n[0]}, net profit {n[1]}, per share {n[2]}, gross profit {n[3]}.')
    diff = {s: now.get(s) for s in {**base, **now} if now.get(s) != base.get(s)}
    stamp, rev = str(int(time.time())), ix.setdefault('rev', {})
    if not base or len(diff) > REBASE * len(base):
        put(bp, seal(key, pack({'v': 1, 's': now})))
        rev['fin'], diff = stamp, {}
    if diff != more or not os.path.exists(dp):
        put(dp, seal(key, pack({'v': 1, 's': diff})))
        rev['fin2'] = stamp
    ix['finlm'] = lm
    put(ip, seal(key, pack(ix)))
    print(f'{len(diff)} tickers changed since fin.bin was made; {os.path.getsize(bp) >> 10} + {os.path.getsize(dp) >> 10} KB saved.')
    return now


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else 'data/news')
    except Stop as e:
        print(e, file=sys.stderr)
        sys.exit(1)
