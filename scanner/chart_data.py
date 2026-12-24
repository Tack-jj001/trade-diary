"""Daily candles for the diary's in-app chart, made from the scan's stored history.

The scan keeps up to two years of daily bars for every listed US stock (see
scan_massive.History). This module writes them out for the diary, encrypted with
SCAN_PASSWORD like the scan results, because Massive's terms allow personal use
only and the repository is public. Files in data/chart/:

  key.json             {"v":1,"salt":b64,"iter":N,"check":b64}  salt for the key, and a
                       sealed check value that tells whether SCAN_PASSWORD changed
  index.bin            {"v":1,"built":day,"last":day,"b":B,"months":[...],"days":[...],
                        "splits":[[sym,exDate,ratio],...],"rev":{month:tag}}
  m-YYYY-MM-NN.bin     one finished month for the symbols in bucket NN (symbols are split
                       into B buckets so a phone downloads only the part it needs):
                       {"built":day,"days":[...],"s":{sym:[[o,h,l,c,v] or 0 per day]}}
  d-YYYY-MM-DD-NN.bin  one trading day of the month still running, bucket NN:
                       {"built":day,"s":{sym:[o,h,l,c,v]}}

Every .bin file is iv (12 bytes) + AES-GCM(gzip(json)). Files are written once and never
change, so the phone can keep them. The one exception is a month file written before the
history reached back to its first days (the first month of the first year): when the
older days arrive it is written again, and "rev" gives it a new tag, which
the diary adds to the file's address so a phone fetches the new copy; prices are split-adjusted as of "built", and the
diary applies the splits listed in index.bin that happened after that day.

A day is written only once its open prices are stored (older history kept only high,
low, close and volume); backfill_opens() fetches those days again, a few each run.
"""
import base64, datetime, gzip, json, os, time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

B = 32
ITER = 310_000
DIR = os.environ.get('CHART_DIR', 'data/chart')
CHECK = b'trade-diary-chart-v1'


def bucket(sym):
    """Same as the diary's chartBucket(): h = h*31 + char code, kept to 32 bits."""
    h = 0
    for ch in sym:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h % B


def rp(x):
    if not isinstance(x, (int, float)) or x <= 0:
        return None
    return round(x, 2) if x >= 1 else round(x, 4)


def has_open(rows):
    return any(len(v) >= 5 and isinstance(v[4], (int, float)) for v in rows.values())


class Box:
    """The key and file writing for data/chart."""

    def __init__(self, password, kdf):
        os.makedirs(DIR, exist_ok=True)
        kp = os.path.join(DIR, 'key.json')
        self.key = None
        try:
            k = json.load(open(kp, encoding='utf-8'))
            key = kdf(password, base64.b64decode(k['salt']))
            blob = base64.b64decode(k['check'])
            if AESGCM(key).decrypt(blob[:12], blob[12:], None) == CHECK:
                self.key = key
        except Exception:
            pass
        if self.key is None:
            # first run, or SCAN_PASSWORD changed: start the chart files again
            for f in os.listdir(DIR):
                os.remove(os.path.join(DIR, f))
            salt = os.urandom(16)
            self.key = kdf(password, salt)
            with open(kp, 'w', encoding='utf-8') as f:
                json.dump({'v': 1, 'salt': base64.b64encode(salt).decode(), 'iter': ITER,
                           'check': base64.b64encode(self.seal_raw(CHECK)).decode()}, f)
            self.fresh = True
        else:
            self.fresh = False

    def seal_raw(self, data):
        iv = os.urandom(12)
        return iv + AESGCM(self.key).encrypt(iv, data, None)

    def put(self, name, obj):
        data = gzip.compress(json.dumps(obj, separators=(',', ':')).encode('utf-8'), mtime=0)
        path = os.path.join(DIR, name)
        with open(path + '.tmp', 'wb') as f:
            f.write(self.seal_raw(data))
        os.replace(path + '.tmp', path)

    def get(self, name):
        blob = open(os.path.join(DIR, name), 'rb').read()
        return json.loads(gzip.decompress(AESGCM(self.key).decrypt(blob[:12], blob[12:], None)))

    def names(self):
        return set(os.listdir(DIR))


def backfill_opens(api, hist, deadline):
    """Fetch again, newest first, the stored days that have no open prices, until the
    deadline. One request a day. Returns how many days were filled."""
    done = 0
    for day in reversed(hist.days()):
        if time.time() > deadline:
            break
        rec = hist.get(day)
        rows = rec['rows']
        if not rows or has_open(rows):
            continue
        status, j = api.get(f'/v2/aggs/grouped/locale/us/market/stocks/{day}', {'adjusted': 'true'})
        if status != 200 or not j:
            print(f'Could not read the open prices for one stored day (HTTP {status}); trying again next run.')
            break
        # keep the day as first fetched: the adjusted prices of today may differ after a split,
        # so only the open is taken, scaled by the close of each answer
        for r in j.get('results') or []:
            t = r.get('T')
            if t in rows and isinstance(r.get('c'), (int, float)) and r['c'] > 0:
                old = rows[t]
                o = r.get('o')
                if isinstance(o, (int, float)) and isinstance(old[2], (int, float)):
                    rows[t] = list(old[:4]) + [o * old[2] / r['c']]
        hist.put(day, rec['fetched'], rows)
        done += 1
    return done


def bar(row, k):
    h, l, c, v = row[:4]
    o = row[4] if len(row) > 4 else None
    if not isinstance(c, (int, float)) or c <= 0:
        return None
    if not isinstance(h, (int, float)) or h < c:
        h = c
    if not isinstance(l, (int, float)) or l <= 0 or l > c:
        l = c
    if not isinstance(o, (int, float)) or o <= 0:
        o = c
    h, l = max(h, o), min(l, o)
    v = v if isinstance(v, (int, float)) and v > 0 else 0
    return [rp(o * k), rp(h * k), rp(l * k), rp(c * k), int(round(v / k))]


def write(hist, uni, password, kdf, today):
    """Write the chart files that are missing. Returns a one-line summary."""
    box = Box(password, kdf)
    built = today.isoformat()
    splits = {}
    for sym, ex, ratio in hist.state.get('splits', []):
        splits.setdefault(sym, []).append((ex, ratio))

    def adj(sym, day, fetched):
        k = 1.0
        for ex, ratio in splits.get(sym, ()):
            if day < ex and fetched < ex:
                k *= ratio
        return k

    days = [d for d in hist.days()]
    recs = {}

    def rec(day):
        if day not in recs:
            recs[day] = hist.get(day)
        return recs[day]

    trading = [d for d in days if rec(d)['rows']]
    if not trading:
        return 'Chart: no stored days yet.'
    last = trading[-1]
    cur = last[:7]
    have = box.names()
    by_month = {}
    for d in trading:
        by_month.setdefault(d[:7], []).append(d)
    made_m = made_d = redone = 0
    waiting = 0
    old = None
    if 'index.bin' in have and not box.fresh:
        try:
            old = box.get('index.bin')
        except Exception:
            old = None
    rev = dict(old.get('rev') or {}) if old and isinstance(old.get('rev'), dict) else {}
    for mon, mdays in sorted(by_month.items()):
        if mon >= cur:
            continue
        redo = False
        if all(f'm-{mon}-{b:02d}.bin' in have for b in range(B)):
            # written before the history held the whole month? (only the first month of
            # the first year): write it again once the older days are stored
            try:
                fd = set(box.get(f'm-{mon}-00.bin').get('days') or [])
            except Exception:
                continue
            if set(mdays) <= fd or not fd <= set(mdays):
                continue
            redo = True
        if not all(has_open(rec(d)['rows']) for d in mdays):
            waiting += 1
            continue
        out = [dict() for _ in range(B)]
        for i, d in enumerate(mdays):
            r = rec(d)
            for sym, row in r['rows'].items():
                if sym not in uni:
                    continue
                b = bar(row, adj(sym, d, r['fetched']))
                if not b:
                    continue
                s = out[bucket(sym)].setdefault(sym, [0] * len(mdays))
                s[i] = b
        for b in range(B):
            box.put(f'm-{mon}-{b:02d}.bin', {'built': built, 'days': mdays, 's': out[b]})
        made_m += 1
        if redo:
            rev[mon] = str(int(time.time()))  # differs from any earlier copy, even the same day
            redone += 1
    have = box.names()
    months = sorted(m for m in by_month if m < cur and all(f'm-{m}-{b:02d}.bin' in have for b in range(B)))
    # months already written stay even after the history window drops their days
    months = sorted(set(months) | {n[2:9] for n in have if n.startswith('m-') and n.endswith('-00.bin')})
    cdays = []
    for d in by_month.get(cur, []):
        if all(f'd-{d}-{b:02d}.bin' in have for b in range(B)):
            cdays.append(d)
            continue
        r = rec(d)
        if not has_open(r['rows']):
            waiting += 1
            continue
        out = [dict() for _ in range(B)]
        for sym, row in r['rows'].items():
            if sym not in uni:
                continue
            b = bar(row, adj(sym, d, r['fetched']))
            if b:
                out[bucket(sym)][sym] = b
        for b in range(B):
            box.put(f'd-{d}-{b:02d}.bin', {'built': built, 's': out[b]})
        cdays.append(d)
        made_d += 1
    # day files of finished months are no longer read
    for n in box.names():
        if n.startswith('d-') and n[2:9] in months:
            os.remove(os.path.join(DIR, n))
    # splits are kept here for as long as the month files that may need them
    prev = (old.get('splits') or []) if old else []
    seen = {(s[0], s[1]) for s in prev}
    allsp = list(prev) + [[s, ex, r] for s, ex, r in hist.state.get('splits', []) if (s, ex) not in seen]
    first = months[0] + '-01' if months else (cdays[0] if cdays else last)
    allsp = sorted((s for s in allsp if s[1] > first), key=lambda s: (s[1], s[0]))
    upto = cdays[-1] if cdays else (by_month[months[-1]][-1] if months and months[-1] in by_month else None)
    idx = {'v': 1, 'built': built, 'last': upto, 'b': B,
           'months': months, 'days': cdays, 'splits': allsp}
    rev = {m: d for m, d in rev.items() if m in months}
    if rev:
        idx['rev'] = rev
    if not old or {k: v for k, v in old.items() if k != 'built'} != {k: v for k, v in idx.items() if k != 'built'}:
        box.put('index.bin', idx)
    return (f'Chart: {len(months)} months and {len(cdays)} days of this month ready, {made_m} months and '
            f'{made_d} days written this run, {redone} of them rewritten with older days, {waiting} waiting for open prices.')
