"""Runs the real news step into a temporary folder and prints counts only. Temporary, news branch only."""
import collections, os, re, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import news
os.environ['SCAN_PASSWORD'] = os.urandom(12).hex()  # a throwaway one; nothing here is kept
with tempfile.TemporaryDirectory() as d:
    days = news.main(d)
    al = [a for r in days.values() for a in r]
    print('files', {f: os.path.getsize(os.path.join(d, f)) for f in sorted(os.listdir(d))})
    print('topic by publisher', {p: dict(collections.Counter(a['k'] for a in al if a['p'] == p)) for p in 'gzfo'})
    hide = {'lw', 'op'}
    real = [a for a in al if a['k'] not in hide]
    n = collections.Counter(s for a in al for s in a['s']); m = collections.Counter(s for a in real for s in a['s'])
    print('stocks with news', len(n), 'after leaving out commentary and law notices', len(m), 'most per stock', [c for _, c in m.most_common(5)])
    print('articles left after that', len(real), 'reasons kept', sum(len(v) > 1 and bool(v[1]) for a in al for v in a['s'].values()))
    eps = [a for a in al if re.search(r'consensus estimate of (a loss of )?\$', a['x'], re.I)]
    print('text gives profit against the analysts\' estimate', len(eps), 'of results articles', sum(a['k'] == 'er' for a in al))
    # words that show up in headlines no rule caught, as counts of common words only
    w = collections.Counter(x for a in al if a['k'] == 'ot' for x in set(re.findall(r'[a-z]{5,}', a['h'].lower())))
    print('common words in uncaught headlines', [k for k, c in w.most_common(40) if c >= 3])
