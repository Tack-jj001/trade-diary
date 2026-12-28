"""Runs the real results step into a temporary folder. The log gets counts in the clear; figures of a few
well-known large companies are sealed for the person testing, to compare with their filings.
Second try, now that the secret is in place. Temporary, news branch only. Without the SEC_CONTACT secret it does nothing."""
import base64, gzip, json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
if not os.environ.get('SEC_CONTACT', '').strip():
    print('No SEC_CONTACT secret yet.')
    sys.exit(0)
import results
from news import CHECK, pack, put
from scan_massive import ITER, Stop, kdf, seal
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
HERE = os.path.dirname(os.path.abspath(__file__))
SHOW = ('AAPL MSFT NVDA GOOGL AMZN META TSLA AVGO COST WMT JPM BAC GS V KO PEP PG JNJ PFE LLY MRK XOM CVX CAT BA GE NKE MU ORCL '
        'CRM ADBE INTC AMD CMG NFLX DIS UBER PLTR COIN RIVN BRK.B GIS FDX CCL TSM BABA SPY').split()


def out(o):
    k, iv = os.urandom(32), os.urandom(12)
    pub = serialization.load_pem_public_key(open(os.path.join(HERE, 'pub.pem'), 'rb').read())
    w = pub.encrypt(k, padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    b = base64.b64encode(w + iv + AESGCM(k).encrypt(iv, gzip.compress(json.dumps(o).encode()), None)).decode()
    print('SEAL', len(b))
    for i in range(0, len(b), 4000):
        print('SEALED:' + b[i:i + 4000], flush=True)


os.environ['SCAN_PASSWORD'] = os.urandom(12).hex()  # a throwaway one; nothing here is kept
try:
    with tempfile.TemporaryDirectory() as d:
        salt = os.urandom(16)
        key = kdf(os.environ['SCAN_PASSWORD'], salt)
        json.dump({'salt': base64.b64encode(salt).decode(), 'iter': ITER, 'check': base64.b64encode(seal(key, CHECK)).decode()},
                  open(os.path.join(d, 'key.json'), 'w'))
        put(os.path.join(d, 'index.bin'), seal(key, pack({'v': 1, 'at': int(time.time()), 'days': [], 'rev': {}})))
        now = results.main(d) or {}
        out({s: now.get(s) for s in SHOW})
except Stop as e:  # said in the log, no failed run and so no mail
    print('STOP', e)
