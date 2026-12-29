# Double Bottom (W) on daily bars, for the diary's stock-picking tab.
# A pivot is the highest high (or lowest low) of DB_PV bars on each side, so it is known DB_PV bars later; in a run of the
# same kind only the most extreme one stays. The two lows lie within DB_TOL x ATR(14) of each other, the peak between them
# at least DB_DEP x ATR above the higher low, and the first close above that peak comes within DB_WIN bars after the second low.
DB_PV, DB_TOL, DB_DEP, DB_WIN, DB_KEEP = 5, .5, 1.5, 30, 5


def atr14(h, l, c, n=14):
    out = [None] * len(c)
    if len(c) <= n:
        return out
    tr = [0] + [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, len(c))]
    s = sum(tr[1:n + 1]) / n
    out[n] = s
    for i in range(n + 1, len(c)):
        s = (s * (n - 1) + tr[i]) / n
        out[i] = s
    return out


def double_bottom(days, o, h, l, c):
    """The W standing at the last close, or None: s 'b' closed above the neckline within the last DB_KEEP days and still
    above it (d days ago), 'f' not above it yet; n the neckline; a, m, c the first low, the peak, the second low."""
    n, k = len(c), DB_PV
    if n < 60:
        return None
    atr, P = atr14(h, l, c), []
    for i in range(k, n - k):
        hi = all(h[i - j] < h[i] and h[i + j] <= h[i] for j in range(1, k + 1))
        lo = all(l[i - j] > l[i] and l[i + j] >= l[i] for j in range(1, k + 1))
        a = ([(i, h[i], 1)] if hi else []) + ([(i, l[i], -1)] if lo else [])
        P += a[::-1] if len(a) == 2 and c[i] > o[i] else a
    z, pi, broke, form = [], 0, None, None
    for t in range(n):
        while pi < len(P) and P[pi][0] + k <= t:
            p = P[pi]
            pi += 1
            if z and z[-1][2] == p[2]:
                if (p[1] - z[-1][1]) * p[2] > 0:
                    z[-1] = p
            else:
                z.append(p)
        if t < n - DB_KEEP:
            continue
        w = None
        for e in (len(z) - 1, len(z) - 2):
            if e < 2 or z[e][2] != -1 or atr[t] is None:
                continue
            A, B, C = z[e - 2], z[e - 1], z[e]
            if e == len(z) - 2 and not z[e + 1][1] < B[1]:
                continue
            if t - C[0] > DB_WIN or abs(A[1] - C[1]) > DB_TOL * atr[t] or B[1] - max(A[1], C[1]) < DB_DEP * atr[t]:
                continue
            w = (A, B, C)
            break
        if w and c[t] > w[1][1] >= c[t - 1]:
            broke = (t, w)
        if t == n - 1 and w:
            A, B, C = w
            if max(c[B[0] + 1:]) <= B[1] and min(c[C[0]:]) >= min(A[1], C[1]):
                form = w
    out = None
    if broke and c[-1] > broke[1][1][1]:
        out = {'s': 'b', 'd': n - 1 - broke[0]}
        w = broke[1]
    elif form:
        out = {'s': 'f', 'd': 0}
        w = form
    if not out:
        return None
    A, B, C = w
    return {**out, 'n': round(B[1], 2), 'a': [days[A[0]], round(A[1], 2)], 'm': [days[B[0]], round(B[1], 2)], 'c': [days[C[0]], round(C[1], 2)]}


def find(days, rows):
    """The same for a stock's stored bars, (close, high, low, volume, open) oldest first."""
    fin = lambda v, c: v if isinstance(v, (int, float)) and v > 0 else c
    c = [r[0] for r in rows]
    return double_bottom(days, [fin(r[4] if len(r) > 4 else None, r[0]) for r in rows],
                         [max(fin(r[1], r[0]), r[0]) for r in rows], [min(fin(r[2], r[0]), r[0]) for r in rows], c)
