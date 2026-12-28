"""US stock news for the diary's "สรุปข่าว" tab, from Massive's free news endpoint.

One request returns up to 1,000 articles for the whole market, so the last DAYS days take
a few requests, and no list of the user's own stocks is ever sent or stored here: the diary
picks its stocks on the phone. Massive's terms allow personal use only and the repository is
public, so every file is encrypted with SCAN_PASSWORD, like the scan and the chart.

Writes data/news/key.json (salt and a check value), index.bin and one n-YYYY-MM-DD.bin per
day (UTC). A day's file is rewritten only when its articles changed. Logs print counts only.

Usage: python3 scanner/news.py data/news        (needs MASSIVE_API_KEY and SCAN_PASSWORD)
"""
import base64, collections, datetime, gzip, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scan_massive import ITER, Api, Stop, kdf, seal, unseal

DAYS, PAGES, CHECK = 7, 8, b'trade-diary-news-v1'
SYM = re.compile(r'[A-Z]{1,5}(\.[A-Z])?')
PUB = (('globenewswire', 'g'), ('zacks', 'z'), ('motley fool', 'f'))
# What an article is about, read from its headline; the first rule that fits wins.
TOPICS = [(k, re.compile(p, re.I)) for k, p in (
    # law firms looking for shareholders to join a case: paid notices, not company news
    ('lw', r'class action|lead plaintiff|law (firm|offices?)|\bLLP\b|(shareholder|investor|stockholder)s? (alert|notice|reminder|deadline)|'
           r'(investors|shareholders) (who|with|of|in) .*(loss|deadline|contact|rights|opportunity)|securities (fraud|litigation|investigation)|on behalf of (investors|shareholders)'),
    ('op', r'^\d+ .*\b(stocks?|etfs?|reasons?|things?)\b|\bbetter (buy|stock)\b|\bprediction\b|should you|\bis (it|now|this|.{2,40}) .*\b(buy|time)\b.*\?|'
           r'where will .* be in|if you.d invested|\bvs\.? |stocks? to (buy|watch|own|hold)|millionaire|no-brainer|warren buffett|cathie wood|here.s why|could (make|turn)'),
    ('of', r'(public|registered|direct|secondary|equity|share|stock|notes?|debt) offering|private placement|at-the-market|convertible (senior )?notes|prices? (upsized )?(offering|\$)|\bIPO\b'),
    ('dv', r'dividend|buyback|repurchase|stock split|reverse split|distribution'),
    ('er', r'\bQ[1-4]\b|\bquarter(ly)?\b|\bearnings\b|financial results|\bfiscal (year )?20\d\d|\b(raises|lowers|cuts|reaffirms|updates) .*(guidance|outlook|forecast)|\brevenues?\b|preliminary results'),
    ('fd', r'\bFDA\b|\bphase (1|2|3|i|ii|iii)\b|clinical|\btrial\b|\bEMA\b|orphan drug|breakthrough therapy'),
    ('lg', r'lawsuit|\bsue[sd]?\b|antitrust|\bprobe\b|investigat|settle(s|ment)|\brecall|subpoena|delist|deficiency|restat(e|ement)|bankruptcy|chapter 11'),
    ('ma', r'acqui(re|res|red|ring|sition)|merger|\bmerge|to buy\b|takeover|buyout|divest|definitive agreement|partner(s|ship)|collaborat|contract|awarded|joint venture|supply agreement|selects|signs'),
    ('mg', r'\b(CEO|CFO|COO|CTO|chief \w+ officer|chair(man|woman|person)?|president|board of directors)\b|appoint|names .* as|steps? down|resign|retire'),
    ('an', r'upgrade|downgrade|price target|\banalysts?\b|zacks rank|\brating\b|outperform|underperform'),
)]


def topic(title, pub):
    for k, rx in TOPICS:
        if rx.search(title) and not (k == 'lw' and pub == 'f'):
            return k
    return 'op' if pub in 'zf' else 'ot'  # Zacks and Motley Fool: mostly commentary


def cut(s, n):
    s = re.sub(r'\s+', ' ', s if isinstance(s, str) else '').strip()
    if len(s) <= n:
        return s
    s = s[:n - 1]
    return s[:max(s.rfind(' '), n // 2)].rstrip(' ,;:') + '…'


def article(r):
    """One compact row, or None when something needed is missing."""
    title, url, at = cut(r.get('title'), 220), r.get('article_url'), r.get('published_utc')
    if not title or not isinstance(url, str) or not re.match(r'https://[^\s"<>]+$', url) or len(url) > 500:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(at).replace('Z', '+00:00'))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    name = str((r.get('publisher') or {}).get('name') or '')
    pub = next((c for w, c in PUB if w in name.lower()), 'o')
    syms = [s for s in dict.fromkeys(r.get('tickers') or []) if isinstance(s, str) and SYM.fullmatch(s)]
    if not syms:
        return None
    ins = {i.get('ticker'): i for i in r.get('insights') or [] if isinstance(i, dict)}
    s, k = {}, topic(title, pub)
    side = k in ('op', 'lw')  # commentary and law notices: the headline and a short text are enough
    for x in syms[:12]:
        i = ins.get(x) or {}
        tone = {'positive': 1, 'negative': -1}.get(i.get('sentiment'), 0)
        s[x] = [tone, cut(i.get('sentiment_reasoning'), 320)] if len(syms) <= 8 and not side else [tone]
    return {'t': int(t.timestamp()), 'p': pub, 'k': k, 'h': title, 'u': url,
            'x': cut(r.get('description'), 260 if side else 700), 's': s, 'n': len(syms)}


def fetch(api, now):
    since = (now - datetime.timedelta(days=DAYS)).replace(hour=0, minute=0, second=0, microsecond=0)
    status, j = api.get('/v2/reference/news', {'published_utc.gte': since.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                               'order': 'desc', 'sort': 'published_utc', 'limit': 1000})
    raw, pages, whole = [], 0, False
    while status == 200 and j:
        raw += j.get('results') or []
        pages += 1
        nxt = j.get('next_url')
        whole = not nxt
        if not nxt or pages >= PAGES:
            break
        status, j = api.get(None, url=nxt)
    if not raw:
        raise Stop(f'Massive gave no news this run (HTTP {status}); the saved news stays as it is.')
    days, seen = collections.defaultdict(list), set()
    for r in raw:
        a = article(r)
        if not a:
            continue
        k = re.sub(r'\W+', '', a['h'].lower())
        if k in seen or a['u'] in seen:
            continue
        seen.update((k, a['u']))
        days[datetime.datetime.fromtimestamp(a['t'], datetime.timezone.utc).date().isoformat()].append(a)
    for d in days:
        days[d].sort(key=lambda a: (-a['t'], a['u']))
    return since.date().isoformat(), dict(days), len(raw), whole


def pack(o):
    return gzip.compress(json.dumps(o, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), mtime=0)


def unpack(key, path):
    try:
        with open(path, 'rb') as f:
            return json.loads(gzip.decompress(unseal(key, f.read())))
    except Exception:
        return None


def put(path, data):
    with open(path + '.tmp', 'wb') as f:
        f.write(data)
    os.replace(path + '.tmp', path)


def main(dst):
    api_key, password = os.environ.get('MASSIVE_API_KEY', '').strip(), os.environ.get('SCAN_PASSWORD', '')
    if not api_key or len(password) < 8:
        raise Stop('MASSIVE_API_KEY or SCAN_PASSWORD is missing.')
    now = datetime.datetime.now(datetime.timezone.utc)
    api = Api(api_key)
    first, days, raw, whole = fetch(api, now)
    os.makedirs(dst, exist_ok=True)
    kp, key = os.path.join(dst, 'key.json'), None
    try:
        kj = json.load(open(kp, encoding='utf-8'))
        k = kdf(password, base64.b64decode(kj['salt']))
        if kj.get('iter') == ITER and unseal(k, base64.b64decode(kj['check'])) == CHECK:
            key = k
    except Exception:
        pass
    if key is None:  # first run, or the password changed: start again
        for f in os.listdir(dst):
            if f.endswith('.bin'):
                os.remove(os.path.join(dst, f))
        salt = os.urandom(16)
        key = kdf(password, salt)
        b64 = lambda b: base64.b64encode(b).decode()
        put(kp, json.dumps({'v': 1, 'iter': ITER, 'salt': b64(salt), 'check': b64(seal(key, CHECK))}).encode())
    old = unpack(key, os.path.join(dst, 'index.bin')) or {}
    rev = old.get('rev') if isinstance(old.get('rev'), dict) else {}
    stamp, wrote = str(int(now.timestamp())), 0
    for d, rows in days.items():
        path = os.path.join(dst, f'n-{d}.bin')
        # when the pages ran out, the oldest day is only part of what an earlier run saved
        if not whole and d == min(days) and os.path.exists(path):
            continue
        if unpack(key, path) != rows:
            put(path, seal(key, pack(rows)))
            rev[d] = stamp
            wrote += 1
    for f in os.listdir(dst):
        m = re.fullmatch(r'n-(\d{4}-\d\d-\d\d)\.bin', f)
        if m and m[1] < first:
            os.remove(os.path.join(dst, f))
    have = sorted(m[1] for m in (re.fullmatch(r'n-(\d{4}-\d\d-\d\d)\.bin', f) for f in os.listdir(dst)) if m)
    rev = {**{k: rev[k] for k in ('fin', 'fin2') if k in rev}, **{d: rev.get(d, stamp) for d in have}}  # fin: results.py
    if wrote or have != old.get('days'):
        put(os.path.join(dst, 'index.bin'), seal(key, pack({**old, 'v': 1, 'at': int(now.timestamp()), 'days': have, 'rev': rev})))
    al = [a for r in days.values() for a in r]
    print(f'News: {raw} articles read in {api.calls} requests, {len(al)} kept over {len(days)} days'
          f'{"" if whole else " (older ones left out)"}, {wrote} day files written, '
          f'{sum(os.path.getsize(os.path.join(dst, f)) for f in os.listdir(dst)) // 1024} KB in all.')
    print('Topics:', dict(collections.Counter(a['k'] for a in al)))
    return days


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else 'data/news')
    except Stop as e:
        print(e, file=sys.stderr)
        sys.exit(1)
