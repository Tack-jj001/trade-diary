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


import thai
_, days, _, _ = news.fetch(news.Api(os.environ['MASSIVE_API_KEY'].strip()), datetime.datetime.now(datetime.timezone.utc))
al = [a for d in sorted(days, reverse=True) for a in days[d] if a['k'] not in ('lw', 'op')]
print(len(al), 'articles', sum(len(t) for a in al for _, t in thai.parts(a)) // len(al), 'letters each', flush=True)
random.seed(11)
J = sorted((t for a in random.sample(al, 32) for _, t in thai.parts(a)), key=len)
run, t0, got = thai.translator(), time.time(), []
for i in range(0, len(J), thai.BATCH):
    got += [thai.tidy(x) for x in run(J[i:i + thai.BATCH])]
    print(i, len(J), round(time.time() - t0), 's', flush=True)
out([[e, t, thai.good(e, t)] for e, t in zip(J, got)])
