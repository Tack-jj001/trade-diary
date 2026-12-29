"""Free float and short interest for the diary's Short Squeeze button.

Both come from Massive with the same key as the scan (its docs list them in every stocks plan):
short interest is published twice a month, free float has only its current value. The whole
market is read in a few requests, so no list of the user's own stocks is sent or stored.
Massive's terms allow personal use only and the repository is public, so the result is one
file encrypted with the key of the other chart files (data/chart/key.json, see chart_data.Box):

  data/chart/short.bin   {"v":1,"at":day read,"d":[settlement days, newest first],
                          "s":{symbol:[free float or 0, shares sold short or null,
                                       days to cover or 0, index into "d" or -1]}}

A half that could not be read keeps what the saved file had; with nothing to keep it stays
empty and the diary says "not checked". Logs print counts only.

Usage: python3 scanner/short_data.py        (needs MASSIVE_API_KEY and SCAN_PASSWORD)
"""
import base64, datetime, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chart_data
from scan_massive import Api, Stop, kdf, unseal

NAME = 'short.bin'
SYM = re.compile(r'[A-Z]{1,5}(\.[A-Z])?')
LOOK = 50      # days back: covers at least the last two settlement days once published
SI_PAGES, FL_PAGES = 3, 10


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def pages(api, path, params, most):
    """All rows of a list endpoint, following next_url. Returns (rows, last HTTP status, whole)."""
    rows, n = [], 0
    status, j = api.get(path, params)
    while status == 200 and isinstance(j, dict):
        rows += [r for r in j.get('results') or [] if isinstance(r, dict)]
        n += 1
        url = j.get('next_url')
        if not url:
            return rows, status, True
        if n >= most:
            break
        status, j = api.get(None, url=url)
    return rows, status, False


def shorts(rows):
    """{symbol: (settlement day, shares sold short, days to cover)}, the newest day of each."""
    out = {}
    for r in rows:
        s, d, si, dtc = r.get('ticker'), r.get('settlement_date'), r.get('short_interest'), r.get('days_to_cover')
        if not isinstance(s, str) or not SYM.fullmatch(s) or not num(si) or si < 0:
            continue
        if not isinstance(d, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d', d):
            continue
        if s not in out or d > out[s][0]:
            out[s] = (d, int(si), round(dtc, 1) if num(dtc) and dtc > 0 else 0)
    return out


def floats(rows):
    """{symbol: (day it counts from, free float)}."""
    out = {}
    for r in rows:
        s, f, d = r.get('ticker'), r.get('free_float'), r.get('effective_date')
        if isinstance(s, str) and SYM.fullmatch(s) and num(f) and f > 0:
            out[s] = (d if isinstance(d, str) else '', int(f))
    return out


def since(splits, sym, day, today):
    """How many of today's shares one share of `day` has become (chart splits hold the price factor)."""
    k = 1.0
    if day:
        for ex, ratio in splits.get(sym, ()):
            if day < ex <= today and ratio > 0:
                k /= ratio
    return k


def build(si, fl, splits, today):
    days = sorted({v[0] for v in si.values()}, reverse=True)
    at = {d: i for i, d in enumerate(days)}
    out = {}
    for s in sorted(set(si) | set(fl)):
        f = round(fl[s][1] * since(splits, s, fl[s][0], today)) if s in fl else 0
        if s in si:
            d, n, dtc = si[s]
            out[s] = [f, round(n * since(splits, s, d, today)), dtc, at[d]]
        else:
            out[s] = [f, None, 0, -1]
    return {'v': 1, 'at': today, 'd': days, 's': out}


def keep(new, old, si_ok, fl_ok):
    """Fill the half that could not be read from the saved file."""
    if not isinstance(old, dict) or old.get('v') != 1 or (si_ok and fl_ok):
        return new
    os_, od = old.get('s') or {}, old.get('d') or []
    if not si_ok:
        new['d'] = od
    for s in set(os_) | set(new['s']):
        a, b = new['s'].get(s), os_.get(s) or [0, None, 0, -1]
        a = a or [0, None, 0, -1]
        r = [a[0] if fl_ok else b[0]] + (a[1:] if si_ok else b[1:])
        if r[0] or r[1] is not None:
            new['s'][s] = r
        else:
            new['s'].pop(s, None)
    return new


def key_ok(password):
    """True when this password opens the chart files. chart_data.Box starts them all again
    when it doesn't, and that is the scan's decision, not this step's."""
    try:
        k = json.load(open(os.path.join(chart_data.DIR, 'key.json'), encoding='utf-8'))
        return unseal(kdf(password, base64.b64decode(k['salt'])), base64.b64decode(k['check'])) == chart_data.CHECK
    except Exception:
        return False


def main():
    api_key, password = os.environ.get('MASSIVE_API_KEY', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not api_key or len(password) < 8:
        raise Stop('MASSIVE_API_KEY or SCAN_PASSWORD is missing.')
    if not key_ok(password):
        raise Stop('Short data: the chart files are not there yet, or have another password; nothing written.')
    box, today = chart_data.Box(password, kdf), datetime.datetime.now(datetime.timezone.utc).date()
    try:
        old = box.get(NAME)
    except Exception:
        old = None
    api = Api(api_key)
    first = (today - datetime.timedelta(days=LOOK)).isoformat()
    got = {}
    for k, path, params, most in (
            ('si', '/stocks/v1/short-interest', {'settlement_date.gte': first, 'limit': 50000, 'sort': 'settlement_date.desc'}, SI_PAGES),
            ('fl', '/stocks/vX/float', {'limit': 5000, 'sort': 'ticker.asc'}, FL_PAGES)):
        try:
            rows, status, whole = pages(api, path, params, most)
        except Stop:
            raise
        except Exception as e:
            rows, status, whole = [], type(e).__name__, False
        got[k] = (shorts if k == 'si' else floats)(rows)
        print(f'{"Short interest" if k == "si" else "Free float"}: {len(rows)} rows, {len(got[k])} symbols, '
              f'last answer {status}{"" if whole else ", not all pages"}.')
        # float comes in order of symbol, so a cut list misses the end of the alphabet: it is not used
        if k == 'fl' and not whole:
            got[k] = {}
    si, fl = got['si'], got['fl']
    if not si and not fl:
        raise Stop('Short data: nothing could be read this run; the saved file stays as it is.')
    splits = {}
    try:
        for s, ex, ratio in box.get('index.bin').get('splits') or []:
            splits.setdefault(s, []).append((ex, ratio))
    except Exception:
        pass
    new = keep(build(si, fl, splits, today.isoformat()), old, bool(si), bool(fl))
    both = sum(1 for v in new['s'].values() if v[0] and v[1] is not None)
    note = f'{len(new["s"])} symbols, {both} with both, newest settlement day {new["d"][0] if new["d"] else "none"}'
    if isinstance(old, dict) and {k: v for k, v in old.items() if k != 'at'} == {k: v for k, v in new.items() if k != 'at'}:
        print(f'Short data: no change ({note}).')
        return
    box.put(NAME, new)
    print(f'Short data: written, {note}, {os.path.getsize(os.path.join(chart_data.DIR, NAME)) // 1024} KB.')


if __name__ == '__main__':
    try:
        main()
    except Stop as e:
        print(e, file=sys.stderr)
        sys.exit(1)
