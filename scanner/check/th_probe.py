"""Tries free open translation models on a small sample of the real news. Temporary, news branch only.
The log gets timings in the clear; the sample text is sealed for the person testing."""
import base64, gzip, json, os, random, sys, time, datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import news
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
HERE = os.path.dirname(os.path.abspath(__file__))


def out(o):
    k, iv = os.urandom(32), os.urandom(12)
    pub = serialization.load_pem_public_key(open(os.path.join(HERE, 'pub.pem'), 'rb').read())
    w = pub.encrypt(k, padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    b = base64.b64encode(w + iv + AESGCM(k).encrypt(iv, gzip.compress(json.dumps(o, ensure_ascii=False).encode()), None)).decode()
    print('SEAL', len(b))
    for i in range(0, len(b), 4000):
        print('SEALED:' + b[i:i + 4000], flush=True)


_, days, _, _ = news.fetch(news.Api(os.environ['MASSIVE_API_KEY'].strip()), datetime.datetime.now(datetime.timezone.utc))
al = [a for d in sorted(days, reverse=True) for a in days[d] if a['k'] not in ('lw', 'op')]
out({'all': [[a['k'], a['p'], a['h'], [v[0] for v in a['s'].values()][:3], a['x'][:160]] for a in al]})
random.seed(7)
S = random.sample([a for a in al if any(len(v) > 1 and v[1] for v in a['s'].values())], 20)
T = []
for a in S:
    s = next(k for k, v in a['s'].items() if len(v) > 1 and v[1])
    T.append((a['h'], a['s'][s][1]))
flat = [t for p in T for t in p]
res = {'src': T}
print('sample', len(T), 'chars', sum(map(len, flat)), flush=True)
try:
    import ctranslate2, sentencepiece
    from huggingface_hub import snapshot_download
    d = snapshot_download('quickmt/quickmt-en-th', ignore_patterns=['eole-model/*', '*.ipynb*'])
    fs = [os.path.join(r, f) for r, _, x in os.walk(d) for f in x]
    print([os.path.relpath(f, d) for f in fs][:20])
    sp = sentencepiece.SentencePieceProcessor(next(f for f in fs if 'src' in os.path.basename(f) and f.endswith('.model')))
    tp = sentencepiece.SentencePieceProcessor(next(f for f in fs if 'tgt' in os.path.basename(f) and f.endswith('.model')))
    tr = ctranslate2.Translator(d, device='cpu', compute_type='int8', intra_threads=4)
    t0 = time.time()
    r = tr.translate_batch([sp.encode(x, out_type=str) + ['</s>'] for x in flat], beam_size=5, max_batch_size=16)
    res['quickmt'] = [tp.decode(x.hypotheses[0]) for x in r]
    print('quickmt seconds', round(time.time() - t0, 1), flush=True)
except Exception as e:
    print('quickmt failed', repr(e)[:300], flush=True)
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
torch.set_num_threads(os.cpu_count())
for m in ('iapp/ChindaMT-0.8B', 'iapp/ChindaMT-2B'):
    try:
        tk = AutoTokenizer.from_pretrained(m, padding_side='left')
        mo = AutoModelForCausalLM.from_pretrained(m, dtype=torch.bfloat16).eval()
        t0, got, n = time.time(), [], 0
        # one request per article: headline and reason together
        for i in range(0, len(T), 5):
            ps = [tk.apply_chat_template([{'role': 'user', 'content': 'Translate English to Thai.\n\nEN: ' + h + '\n' + w}], tokenize=False, add_generation_prompt=True, enable_thinking=False) for h, w in T[i:i + 5]]
            x = tk(ps, return_tensors='pt', padding=True)
            with torch.inference_mode():
                g = mo.generate(**x, max_new_tokens=400, do_sample=False, repetition_penalty=1.05)
            g = g[:, x['input_ids'].shape[1]:]
            n += int((g != tk.pad_token_id).sum())
            got += tk.batch_decode(g, skip_special_tokens=True)
            print(m, i, round(time.time() - t0), 's', flush=True)
        res[m] = got
        print(m, 'seconds', round(time.time() - t0), 'tokens', n, flush=True)
        del mo
    except Exception as e:
        print(m, 'failed', repr(e)[:400], flush=True)
out(res)
