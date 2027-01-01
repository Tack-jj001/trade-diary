"""The rule of EMA 9 over EMA 15, written apart from the app's own code and checked against it.

Buy at the open after EMA 9 closes above EMA 15 (at or under it the day before).
Sell at the open after a close at or under EMA 200, once a close has been above it since the signal day,
or at 20% under the buy price, at the open when the day opens under that. One position at a time."""
from dataclasses import dataclass


@dataclass
class Trade:
    sig: int
    buy: int = -1
    price: float = 0.0
    sell: int = -1
    out: float = 0.0
    why: str = ""


def ema(close, n):
    """{day index: value}, started from the simple average of the first n closes"""
    got = {}
    if len(close) < n:
        return got
    got[n - 1] = sum(close[:n]) / n
    for i in range(n, len(close)):
        got[i] = got[i - 1] * (n - 1) / (n + 1) + close[i] * 2 / (n + 1)
    return got


def signals(close):
    a, b = ema(close, 9), ema(close, 15)
    return [i for i in range(15, len(close)) if a[i] > b[i] and a[i - 1] <= b[i - 1]]


def trades(bars, stop=0.20, first=200):
    o, l, c = ([x[k] for x in bars] for k in "olc")
    slow, out, free = ema(c, 200), [], first
    for s in signals(c):
        if s < free:
            continue
        t = Trade(s)
        out.append(t)
        if s + 1 >= len(bars):
            break
        t.buy, t.price = s + 1, o[s + 1]
        line, armed, free = t.price * (1 - stop), c[s] > slow[s], len(bars)
        for d in range(s + 1, len(bars)):
            if d > s + 1 and armed and c[d - 1] <= slow[d - 1]:
                t.sell, t.out, t.why = d, o[d], "ema"
            elif l[d] <= line:
                t.sell, t.out, t.why = d, min(line, o[d]) if d > s + 1 else line, "stop"
            if t.sell >= 0:
                free = d
                break
            armed = armed or c[d] > slow[d]
    return out


def fresh(close):
    """[EMA 9, EMA 15, EMA 200] when the last close is the day of the signal, else None."""
    n = len(close)
    if n < 201 or any(x is None for x in close):
        return None
    a, b = ema(close, 9), ema(close, 15)
    if not (a[n - 1] > b[n - 1] and a[n - 2] <= b[n - 2]):
        return None
    return [round(v, 4) for v in (a[n - 1], b[n - 1], ema(close, 200)[n - 1])]
