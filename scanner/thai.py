"""Thai text for the diary's "สรุปข่าว" tab, made by a free open model on the runner itself.

No translation service is called and nothing is sent anywhere: the model (iapp/ChindaMT-2B,
Apache-2.0) is downloaded once, cached, and run on the CPU. It reads the encrypted news that
news.py saved, newest first, and translates company news only (not commentary or law-firm
notices): the headline, the summary, and why it is good or bad for each stock. A line whose
numbers don't all survive the translation is dropped, so the diary shows the English instead.

Writes th-YYYY-MM-DD.bin per day ({article: [headline, summary, {symbol: reason}]}) and th.bin
(which days there are), encrypted like the news. The news files themselves are never changed, so
this can run beside the scan. Logs print counts only.

Usage: python3 scanner/thai.py data/news [minutes]    (needs SCAN_PASSWORD; prints "MORE" when some are left)
"""
import base64, collections, hashlib, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from news import CHECK, pack, put, unpack
from scan_massive import ITER, Stop, kdf, seal, unseal

MODEL, BATCH, MAXSYM = 'iapp/ChindaMT-2B', 8, 6
aid = lambda a: hashlib.sha1(a['u'].encode()).hexdigest()[:12]
NUM = re.compile(r'\d[\d,]*(?:\.\d+)?')
nums = lambda s: collections.Counter(n.replace(',', '').rstrip('.') for n in NUM.findall(s))


def good(en, th):
    """Thai text that kept every number of the English and is neither cut short nor rambling."""
    if not re.search('[\u0e01-\u0e2e]', th) or not .35 < len(th) / max(len(en), 1) < 2.6:
        return False
    a, b = nums(en), nums(th)
    miss = [n for n in a if n not in b and not (re.fullmatch(r'20\d\d', n) and str(int(n) + 543) in b)]
    return not miss


def tidy(s):
    s = re.sub(r'\s+', ' ', s).strip().strip('"“”')
    for a, b in (('พุ่งลง', 'ร่วงลง'), ('ํา', 'ำ'), (' ๆ', 'ๆ')):
        s = s.replace(a, b)
    return s


def translator():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    torch.set_num_threads(os.cpu_count())
    tk = AutoTokenizer.from_pretrained(MODEL, padding_side='left')
    mo = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16, use_safetensors=True).eval()

    def run(texts):
        ps = [tk.apply_chat_template([{'role': 'user', 'content': 'Translate English to Thai.\n\nEN: ' + t}], tokenize=False,
                                     add_generation_prompt=True, enable_thinking=False) for t in texts]
        x = tk(ps, return_tensors='pt', padding=True)
        with torch.inference_mode():
            g = mo.generate(**x, max_new_tokens=min(420, 60 + max(map(len, texts)) * 2 // 3), do_sample=False, repetition_penalty=1.05)
        return tk.batch_decode(g[:, x['input_ids'].shape[1]:], skip_special_tokens=True)
    return run


def parts(a):
    """The article's texts to translate, each with where it goes."""
    out = [(('h',), a['h'])]
    if a.get('x'):
        out.append((('x',), a['x']))
    for s, v in list(a['s'].items())[:MAXSYM]:
        if len(v) > 1 and v[1]:
            out.append(((s,), v[1]))
    return [(k, t.rstrip('…').strip()) for k, t in out]


def main(dst, minutes=25, run=None):
    end = time.monotonic() + minutes * 60
    try:
        kj = json.load(open(os.path.join(dst, 'key.json'), encoding='utf-8'))
        key = kdf(os.environ.get('SCAN_PASSWORD', ''), base64.b64decode(kj['salt']))
        assert kj['iter'] == ITER and unseal(key, base64.b64decode(kj['check'])) == CHECK
    except Exception:
        raise Stop('No news yet, or it was saved with another password.')
    p = lambda n: os.path.join(dst, n)
    ix = unpack(key, p('index.bin')) or {}
    old = (unpack(key, p('th.bin')) or {}).get('rev') or {}
    news = {d: [a for a in unpack(key, p(f'n-{d}.bin')) or [] if a['k'] not in ('op', 'lw')] for d in ix.get('days') or []}
    done = {d: {i: v for i, v in (unpack(key, p(f'th-{d}.bin')) or {}).items() if i in {aid(a) for a in news[d]}} for d in news}
    had = {d: len(done[d]) for d in done}
    todo = [(d, a) for d in sorted(news, reverse=True) for a in news[d] if aid(a) not in done[d]]
    print(f'Thai: {sum(map(len, news.values()))} company articles, {len(todo)} to translate.', flush=True)
    n = kept = tried = 0
    if todo:
        run = run or translator()
        t0 = time.monotonic()
        while todo and time.monotonic() < end:
            now, todo = todo[:BATCH], todo[BATCH:]
            jobs = [(d, a, k, t) for d, a in now for k, t in parts(a)]
            jobs.sort(key=lambda j: len(j[3]))
            res = {}
            for i in range(0, len(jobs), BATCH):
                b = jobs[i:i + BATCH]
                for (d, a, k, t), th in zip(b, run([j[3] for j in b])):
                    th, tried = tidy(th), tried + 1
                    if good(t, th):
                        res[aid(a), k[0]] = th
                        kept += 1
            for d, a in now:
                i = aid(a)
                done[d][i] = [res.get((i, 'h'), ''), res.get((i, 'x'), ''), {s: res[i, s] for s in a['s'] if (i, s) in res}]
                n += 1
        print(f'{n} articles in {time.monotonic() - t0:.0f} s; {kept} of {tried} lines kept.')
    stamp, rev = str(int(time.time())), {}
    for d in news:
        if len(done[d]) != had[d] or d not in old and done[d]:
            put(p(f'th-{d}.bin'), seal(key, pack(done[d])))
            rev[d] = stamp
        elif done[d]:
            rev[d] = old[d]
    for f in os.listdir(dst):
        m = re.fullmatch(r'th-(\d{4}-\d\d-\d\d)\.bin', f)
        if m and m[1] not in rev:
            os.remove(p(f))
    if rev != old:
        put(p('th.bin'), seal(key, pack({'v': 1, 'rev': rev})))
    print('MORE' if todo else 'ALL DONE', len(todo))


if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else 'data/news', float(sys.argv[2]) if len(sys.argv) > 2 else 25)
    except Stop as e:
        print(e, file=sys.stderr)
        sys.exit(1)
