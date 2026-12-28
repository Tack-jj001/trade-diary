"""Thai text for the diary's "สรุปข่าว" tab, made by a free open model on the runner itself.

No translation service is called and nothing is sent anywhere: the model (iapp/ChindaMT-2B,
Apache-2.0) is downloaded once, cached, and run on the CPU. It reads the encrypted news that
news.py saved and works in passes: first every company headline, then the company articles'
summaries and why they are good or bad for each stock, then the headlines of commentary articles.
Law-firm notices stay in English. A line whose numbers don't all survive the translation is
dropped, so the diary shows the English instead.

Several runners can share the work: each takes its own days. Writes th-YYYY-MM-DD.bin per day,
{article: [headline]} while only the headline is done and {article: [headline, summary,
{symbol: reason}]} when all is, and th.bin (which days there are), encrypted like the news. The
news files themselves are never changed, so this can run beside the scan. Logs print counts only.

Usage (needs SCAN_PASSWORD):
  thai.py data/news 22 [n of]   one pass, up to 22 minutes, on runner n's days; lists the files it
                                changed in $CHANGED and prints "MORE" when some work is left
  thai.py data/news todo [n of] prints "MORE" or "ALL DONE" without loading the model
  thai.py data/news index       rebuilds th.bin from the day files
"""
import base64, collections, datetime, hashlib, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from news import CHECK, pack, put, unpack
from scan_massive import ITER, Stop, kdf, seal, unseal

MODEL, BATCH, MAXSYM = 'iapp/ChindaMT-2B', 8, 6
aid = lambda a: hashlib.sha1(a['u'].encode()).hexdigest()[:12]
NUM = re.compile(r'\d[\d,]*(?:\.\d+)?')
nums = lambda s: collections.Counter(n.replace(',', '').rstrip('.') for n in NUM.findall(s))


# The model's known slips, found by reading its output beside the English. Bump RULES when these change:
# saved text is then checked again and only what no longer passes is translated anew.
RULES = 3
M = r'\$?\d[\d,.]*\d%?|\$?\d%?'
SPAN = re.compile(rf'\b(to|of|at|in|for|is|was|are|or|about|around|approximately|roughly|guidance|outlook|range) ({M})( [mb]illion)? to ({M})( [mb]illion)?')
DOWN = re.compile(r'fall|fell|declin|down|lower|cut|reduc|drop|decreas|slip|slid|tumbl|plung|sink|sank|shrink|narrow|weak|sell|contract|los[est]|shed|slump|compress|erod|soft|less|below|slow|cool|eas(e|ed|ing)|dip|under|pressur|crash|correction|declin|minim|shorten|sav(e|ing)|headwind|trim|bear|worst|low|dilut|discount|off|taper|fad|dwindl|diminish|retreat|pull|wane|wind|abat|mitigat|limit|deplet|offset|smaller|few', re.I)
UP = re.compile(r'ris|rose|up|grow|grew|increas|gain|higher|more|expan|rais|boost|surg|jump|climb|add|soar|strong|improv|accelerat|doubl|tripl|record|beat|top|exceed|advanc|rall|build|built|lift|enhanc|extend|escalat|driv|fuel|develop|evol|high|further|rebound|recover|multipl|scal|strength|momentum|bull|another|great|over|larg|better|widen|ramp|bolster|extra|bigger|compound|new|return|outperform', re.I)
TICK = re.compile(r'\(([A-Z]{2,5})\)|\b([A-Z]{2,5}) (?:vs\.?|or) ([A-Z]{2,5})\b')
NAMES = (('Micron', 'ไมโครโฟน|ไมโครน(?!์)'), ('Anthropic', 'แอนทริค|แอนโทรปิก|แอนโธรปิก'), ('Broadcom', 'บรอดคอมมอนด์|บรอดคอมม์'))


def plain(s):
    """The English, reworded where the model is known to go wrong."""
    def span(m):
        a, b = (float(re.sub(r'[^\d.]', '', x).rstrip('.')) for x in (m[2], m[4]))
        if a >= b or m[2][0] == '$' != m[4][0] or m[2].endswith('%') and not m[4].endswith('%'):
            return m[0]
        return f'{m[1]} between {m[2]}{m[3] or m[5] or ""} and {m[4]}{m[5] or ""}'
    s = SPAN.sub(span, s)
    s = re.sub(r'\b([Aa]) backlog', r'\1n order backlog', s)
    s = re.sub(r'(?<![Oo]rder )\b([Bb])acklog', r'order \1acklog', s).replace('order Backlog', 'Order Backlog')
    s = re.sub(r'\btreasury shares?\b', 'own shares', s, flags=re.I)
    s = re.sub(r'\b(expect(?:s|ed|ing)?|project(?:s|ed|ing)?|forecast(?:s|ing)?|calls? for) (\$[\d.]*\d per share)', r'\1 earnings of \2', s)
    return re.sub(r'\bUpgraded to\b', 'Rating Raised to', s)


def good(en, th):
    """Thai text that kept every number and the direction of the English, neither cut short nor rambling."""
    if not re.search('[\u0e01-\u0e2e]', th) or not .35 < len(th) / max(len(en), 1) < 2.6:
        return False
    a, b = nums(en), nums(th)
    if [n for n in a if n not in b and not (re.fullmatch(r'20\d\d', n) and str(int(n) + 543) in b)]:
        return False
    if len(en) < 200 and any(x and x not in th for m in TICK.findall(en) for x in m):  # a headline must keep its tickers
        return False
    for t, e in (('ล่าช้า', r'delay|late|slow|lag|behind|postpon|overdue|setback|bottleneck'), ('ขาดทุน', r'los(e|s|t|ing)|negative|deficit|unprofit|red\b|burn|short of'),
                 ('ไฮโดรเจน', r'hydrogen|electroly'), ('ลดลง|ร่วง|ดิ่ง', DOWN), ('เพิ่มขึ้น|พุ่ง|เติบโต', UP)):
        if re.search(t, th) and not re.search(e, en, 0 if hasattr(e, 'search') else re.I):
            return False
    return True


def tidy(s, en=''):
    s = re.sub(r'^(EN|TH): *', '', re.sub(r'\s+', ' ', s).strip()).strip('"“”')
    for a, b in (('พุ่งลง', 'ร่วงลง'), ('ํา', 'ำ'), (' ๆ', 'ๆ')):
        s = s.replace(a, b)
    if re.search('backlog', en, re.I):
        s = s.replace('ค้างชำระ', 'ค้างส่ง')
    for n, bad in NAMES:
        if n in en:
            s = re.sub(rf'(?<=[\u0e00-\u0e7f]){n}|{n}(?=[\u0e01-\u0e4f])', lambda m: m[0] if m.start() == 0 or m.string[m.start() - 1] == ' ' else ' ' + m[0], re.sub(bad, n, s))
            s = re.sub(rf'{n}(?=[\u0e01-\u0e4f])', n + ' ', s).replace(f'{n} ({n})', n)
    return s


def translator():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.set_num_threads(os.cpu_count())
    tk = AutoTokenizer.from_pretrained(MODEL, padding_side='left')
    # half-size numbers are fast only on processors that support them, and hopelessly slow on the rest
    quick = any(f in open('/proc/cpuinfo').read() for f in ('avx512_bf16', 'amx_bf16'))
    mo = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16 if quick else torch.float32, use_safetensors=True).eval()

    def run(texts):
        ps = [tk.apply_chat_template([{'role': 'user', 'content': 'Translate English to Thai.\n\nEN: ' + t}], tokenize=False,
                                     add_generation_prompt=True, enable_thinking=False) for t in texts]
        x = tk(ps, return_tensors='pt', padding=True)
        with torch.inference_mode():
            g = mo.generate(**x, max_new_tokens=min(420, 60 + max(map(len, texts)) * 2 // 3), do_sample=False, repetition_penalty=1.05)
        return tk.batch_decode(g[:, x['input_ids'].shape[1]:], skip_special_tokens=True)
    return run


def parts(a, what):
    """The article's texts to translate in this pass, each with where it goes."""
    if what != 'text':
        out = [('h', a['h'])]
    else:
        out = [('x', a['x'])] if a.get('x') else []
        out += [(s, v[1]) for s, v in list(a['s'].items())[:MAXSYM] if len(v) > 1 and v[1]]
    return [(k, t.rstrip('…').strip()) for k, t in out]


def opened(dst):
    try:
        kj = json.load(open(os.path.join(dst, 'key.json'), encoding='utf-8'))
        key = kdf(os.environ.get('SCAN_PASSWORD', ''), base64.b64decode(kj['salt']))
        assert kj['iter'] == ITER and unseal(key, base64.b64decode(kj['check'])) == CHECK
    except Exception:
        raise Stop('No news yet, or it was saved with another password.')
    return key, (unpack(key, os.path.join(dst, 'index.bin')) or {}).get('days') or []


def index(dst):
    """th.bin from the day files, so runners that saved different days never undo each other."""
    key, days = opened(dst)
    rev = {}
    for f in sorted(os.listdir(dst)):
        m = re.fullmatch(r'th-(\d{4}-\d\d-\d\d)\.bin', f)
        if m and m[1] in days:
            rev[m[1]] = str(int(hashlib.sha1(open(os.path.join(dst, f), 'rb').read()).hexdigest()[:12], 16))
        elif m:
            os.remove(os.path.join(dst, f))
    if rev != (unpack(key, os.path.join(dst, 'th.bin')) or {}).get('rev'):
        put(os.path.join(dst, 'th.bin'), seal(key, pack({'v': 1, 'rev': rev})))


def main(dst, minutes, n=0, of=1, run=None):
    end = time.monotonic() + (minutes or 0) * 60
    key, days = opened(dst)
    p = lambda f: os.path.join(dst, f)
    days = sorted((d for d in days if datetime.date.fromisoformat(d).toordinal() % of == n), reverse=True)
    news = {d: [a for a in unpack(key, p(f'n-{d}.bin')) or [] if a['k'] != 'lw'] for d in days}
    done = {d: {i: v for i, v in (unpack(key, p(f'th-{d}.bin')) or {}).items() if i in {aid(a) for a in news[d]}} for d in days}
    ver = {d: (unpack(key, p(f'th-{d}.bin')) or {}).get('_v') for d in days}
    had, side = json.dumps(done), lambda a: a['k'] == 'op'
    def again(t, th):  # saved text by today's rules: tidied, or None when it has to be made anew
        new = tidy(th, t)
        return new if not th or plain(t) == t and good(t, new) else None
    for d in days:
        for a in news[d] if ver[d] != RULES else []:
            i = aid(a)
            v = done[d].get(i)
            if not v:
                continue
            h = again(a['h'], v[0])
            tx = {k: again(t, (v[1] if k == 'x' else v[2].get(k)) or '') for k, t in parts(a, 'text')} if len(v) > 2 else {}
            if h is None:
                del done[d][i]
            elif len(v) < 3 or None in tx.values():
                done[d][i] = [h]
            else:
                done[d][i] = [h, tx.pop('x', ''), {k: t for k, t in tx.items() if t}]
    left = {'company headlines': [(d, a) for d in days for a in news[d] if not side(a) and aid(a) not in done[d]],
            'text': [(d, a) for d in days for a in news[d] if not side(a) and len(done[d].get(aid(a), '')) < 3],
            'commentary headlines': [(d, a) for d in days for a in news[d] if side(a) and aid(a) not in done[d]]}
    if minutes is None:
        return print('MORE' if any(left.values()) else 'ALL DONE')
    print('Thai: to do', {k: len(v) for k, v in left.items()}, 'of', sum(map(len, news.values())), 'articles.', flush=True)
    what = next((k for k in left if left[k]), None)
    todo, count, kept, tried = left.pop(what, []), 0, 0, 0
    if todo:
        run = run or translator()
        t0, step = time.monotonic(), BATCH if what == 'text' else BATCH * 4
        while todo and time.monotonic() < end:
            now, todo = todo[:step], todo[step:]
            jobs = sorted(((aid(a), k, t) for d, a in now for k, t in parts(a, what)), key=lambda j: len(j[2]))
            res = {}
            for i in range(0, len(jobs), BATCH):
                b = jobs[i:i + BATCH]
                for (a, k, t), th in zip(b, run([plain(j[2]) for j in b])):
                    th, tried = tidy(th, t), tried + 1
                    if good(t, th):
                        res[a, k] = th
                        kept += 1
            for d, a in now:
                i, count = aid(a), count + 1
                if what == 'text':
                    done[d][i] = [done[d][i][0], res.get((i, 'x'), ''), {s: res[i, s] for s in a['s'] if (i, s) in res}]
                else:
                    done[d][i] = [res.get((i, 'h'), '')]
        print(f'{count} {what} in {time.monotonic() - t0:.0f} s; {kept} of {tried} lines kept.')
    had, changed = json.loads(had), []
    for d in days:
        if done[d] and (done[d] != had[d] or ver[d] != RULES):
            put(p(f'th-{d}.bin'), seal(key, pack({'_v': RULES, **done[d]})))
            changed.append(f'th-{d}.bin')
    if os.environ.get('CHANGED'):
        open(os.environ['CHANGED'], 'w').write('\n'.join(changed) + '\n' if changed else '')
    index(dst)
    print('MORE' if count and (todo or any(left.values())) else 'ALL DONE')


if __name__ == '__main__':
    try:
        a = sys.argv[1:]
        if a[1] == 'index':
            index(a[0])
        else:
            main(a[0], None if a[1] == 'todo' else float(a[1]), *map(int, a[2:4]))
    except Stop as e:
        print(e, file=sys.stderr)
        sys.exit(1)
