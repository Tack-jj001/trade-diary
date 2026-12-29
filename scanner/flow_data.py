"""One combined file for the diary's market flow picture (the กระแสตลาด button).

The picture shows the TOP stocks with the most money traded over the last month together.
Reading them from the chart files would take about 800 small downloads, so this writes what
the picture needs into one file, encrypted with the same key as the other chart files
(data/chart/key.json, see chart_data.Box):

  data/chart/flow.bin   {"v":1,"last":day,"built":day,"days":[...],
                         "s":[{"y":symbol,"n":name,"i":SIC code or 0,
                               "o":[],"h":[],"l":[],"c":[],"v":[],"z":[...]}]}

The five lists line up with the end of "days"; a day without a trade is 0. A stock with a long
history gets its last WIN days and "z": the EMA 12, 26, 20 and 50, the average gain and loss of
RSI 14 and the close as they stood just before those days, so the phone carries on from there and gets the same
numbers as the diary's chart. A newer stock gets all its days and no "z".
"""
import os

import chart_data

TOP = int(os.environ.get('FLOW_TOP', '300'))
WIN, SPAN, NEED, RANK = 70, 130, 21, 20   # days sent, most days sent, days in a row needed, days ranked over
NAME = 'flow.bin'


def ema(c, n):
    """The last value of an EMA that starts from the simple average of the first n closes."""
    e = sum(c[:n]) / n
    k = 2 / (n + 1)
    for x in c[n:]:
        e = k * x + (1 - k) * e
    return e


def wilder(c, n=14):
    """Average gain and loss of RSI with Wilder's smoothing after the last close."""
    d = [b - a for a, b in zip(c, c[1:])]
    g = sum(max(x, 0) for x in d[:n]) / n
    l = sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]:
        g = (g * (n - 1) + max(x, 0)) / n
        l = (l * (n - 1) + max(-x, 0)) / n
    return g, l


def pick(tail, uni):
    """The TOP symbols by money traded over the last RANK days that traded on each of the last NEED
    days. `tail` holds the rows of those days, oldest first."""
    money, seen = {}, {}
    for i, rows in enumerate(tail):
        for sym, r in rows.items():
            if sym not in uni or not isinstance(r[2], (int, float)) or r[2] <= 0:
                continue
            seen[sym] = seen.get(sym, 0) + 1
            if i >= len(tail) - RANK and isinstance(r[3], (int, float)) and r[3] > 0:
                money[sym] = money.get(sym, 0) + r[2] * r[3]
    ok = [s for s in money if seen.get(s) == len(tail)]
    return sorted(ok, key=lambda s: (-money[s], s))[:TOP]


def collect(hist, uni, info):
    """(trading days, stocks). Days are read one at a time, only the chosen stocks are kept."""
    stored, tail = hist.days(), []
    for d in reversed(stored):
        rows = hist.get(d)['rows']
        if rows:
            tail.insert(0, rows)
            if len(tail) == NEED:
                break
    if len(tail) < NEED:
        return [], []
    syms = pick(tail, uni)
    del tail
    want, days = set(syms), []
    splits = {}
    for sym, ex, ratio in hist.state.get('splits', []):
        if sym in want:
            splits.setdefault(sym, []).append((ex, ratio))
    bars = {s: {} for s in syms}
    for d in stored:
        r = hist.get(d)
        if not r['rows']:
            continue
        days.append(d)
        for s in syms:
            row = r['rows'].get(s)
            if not row:
                continue
            k = 1.0
            for ex, ratio in splits.get(s, ()):
                if d < ex and r['fetched'] < ex:
                    k *= ratio
            b = chart_data.bar(row, k)
            if b and all(b[:4]):
                bars[s][d] = b
    out = []
    for s in syms:
        have = [d for d in days if d in bars[s]]
        if len(have) < 35 or any(d not in bars[s] for d in days[-NEED:]):
            continue
        old = [bars[s][d][3] for d in have if d < days[-WIN]] if len(days) > WIN else []
        x = {'y': s, 'n': (uni[s].get('name') or '')[:60], 'i': 0}
        if len(old) >= 50:
            use = days[-WIN:]
            g, l = wilder(old)
            x['z'] = [float(f'{v:.8g}') for v in (ema(old, 12), ema(old, 26), ema(old, 20), ema(old, 50), g, l, old[-1])]
        else:
            use = days[-SPAN:]
            use = use[next(i for i, d in enumerate(use) if d in bars[s]):]
        for i, k in enumerate('ohlcv'):
            x[k] = [bars[s][d][i] if d in bars[s] else 0 for d in use]
        x['i'] = sic(info, s)
        out.append(x)
    return days, out


def covered(hist, uni):
    """How many of the stocks stored for the latest trading day are in today's symbol list, 0 to 1.
    Stored days hold listed stocks only, so a low share means the list came back incomplete."""
    for d in reversed(hist.days()):
        rows = hist.get(d)['rows']
        if rows:
            return sum(1 for s in rows if s in uni) / len(rows)
    return 0


def sic(info, s):
    r = (info or {}).get(s)
    return r[2] if isinstance(r, list) and len(r) > 2 and isinstance(r[2], int) else 0


def read(box):
    try:
        j = box.get(NAME)
        return j if isinstance(j, dict) and j.get('v') == 1 and isinstance(j.get('s'), list) else None
    except Exception:
        return None


def write(hist, uni, password, kdf, today):
    """Write flow.bin when it differs from the one saved. Returns a one-line summary."""
    share = covered(hist, uni)
    if share < 0.8:
        return f'Flow: the symbol list looks incomplete ({len(uni)} symbols, {share:.0%} of the stored stocks); the saved file is kept.'
    days, s = collect(hist, uni, hist.state.get('info'))
    if len(days) < 35:
        return 'Flow: not enough stored days yet.'
    box = chart_data.Box(password, kdf)
    if not s:
        return 'Flow: no stocks to show.'
    new = {'v': 1, 'last': days[-1], 'days': days[-SPAN:], 's': s}
    old = read(box)
    known = sum(1 for x in s if x['i'])
    note = f'{len(s)} stocks, {known} with an industry, {sum(1 for x in s if "z" not in x)} with a short history'
    if old and {k: v for k, v in old.items() if k != 'built'} == new:
        return f'Flow: no change ({note}).'
    box.put(NAME, {**new, 'built': today.isoformat()})
    return f'Flow: written, {note}.'


def symbols(password, kdf):
    """The symbols in the saved file, most traded first, so their industries can be read."""
    j = read(chart_data.Box(password, kdf))
    return [x['y'] for x in j['s']] if j else []


def add_info(password, kdf, info):
    """Put the industries read since then into the saved file. Returns a one-line summary."""
    box = chart_data.Box(password, kdf)
    j = read(box)
    if not j:
        return 'Flow: no saved file to add industries to.'
    n = 0
    for x in j['s']:
        i = sic(info, x['y'])
        if i and i != x['i']:
            x['i'] = i
            n += 1
    if n:
        box.put(NAME, j)
    return f'Flow: {n} industries added, {sum(1 for x in j["s"] if x["i"])} of {len(j["s"])} known.'
