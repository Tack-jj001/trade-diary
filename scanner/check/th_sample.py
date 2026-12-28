"""Temporary: a sealed sample of the live Thai text beside its English, to read before saying how good it is."""
import base64, gzip, json, os, random, sys
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from thai import aid, opened, parts, plain, unpack


def out(o):
    k, iv = os.urandom(32), os.urandom(12)
    pub = serialization.load_pem_public_key(open(os.path.join(HERE, 'pub.pem'), 'rb').read())
    w = pub.encrypt(k, padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    b = base64.b64encode(w + iv + AESGCM(k).encrypt(iv, gzip.compress(json.dumps(o).encode()), None)).decode()
    print('SEAL', len(b))
    for i in range(0, len(b), 4000):
        print('SEALED:' + b[i:i + 4000], flush=True)


D = sys.argv[1]
key, days = opened(D)
rd = lambda n: unpack(key, os.path.join(D, n))
full, heads, tot, fixed, ln = [], [], {}, [], [0, 0, 0, 0]
for d in days:
    t = rd(f'th-{d}.bin') or {}
    for a in rd(f'n-{d}.bin') or []:
        if a['k'] == 'lw':
            continue
        v = t.get(aid(a))
        g = 'commentary' if a['k'] == 'op' else 'company'
        w = 'none' if v is None else 'full' if len(v) > 2 else 'headline'
        c = tot.setdefault(d, {}).setdefault(g, {})
        c[w] = c.get(w, 0) + 1
        if v:
            ln[2] += 1
            ln[3] += bool(v[0])
            fixed += [[a['h'], v[0], g]] if plain(a['h']) != a['h'] else []
        if v and len(v) > 2:
            for k, e in parts(a, 'text'):
                th = v[1] if k == 'x' else v[2].get(k, '')
                ln[0] += 1
                ln[1] += bool(th)
                fixed += [[e, th, k]] if plain(e) != e else []
            full.append([d, a, v])
        elif v:
            heads.append([a['h'], v[0], g])
print('Counts', json.dumps(tot), 'text lines, in Thai, headlines, in Thai', ln, 'reworded', len(fixed))
random.seed(int(sys.argv[2]))
out({'fixed': random.sample(fixed, min(45, len(fixed))), 'full': random.sample(full, min(int(sys.argv[3]), len(full))), 'heads': random.sample(heads, min(80, len(heads)))})
