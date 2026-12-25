"""Branch only: are the live results the ones shown in the preview? Totals only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_massive as M
pw = os.environ['SCAN_PASSWORD']; a, b = M.saved('live.enc.json', pw), M.saved('preview-out/scan.enc.json', pw)
for n, o in (('live', a), ('preview', b)):
    S = [x for x in o['stocks'] if not x.get('u50') and not x.get('gx')]; F = [x['fl'] for x in S if 'fl' in x]; U = [x['fl'] for x in o['uvx']]
    print('TOTALS', n, o['asOf'], 'pass', o['count'], 'scan', len(F), 'recent', sum(f['l'] < 3 for f in F), 'build', sum(f['k'] == 'b' for f in F), 'outside', len(U), o['uvxAll'], 'recent', sum(f['l'] < 3 for f in U), 'build', sum(f['k'] == 'b' for f in U), 'info', len(o['info']), 'market', bool(o.get('mkt')), 'rule', o['fl'])
f = lambda o, k: [{q: v for q, v in x.items()} for x in o[k]]
print('TOTALS same stocks rows', f(a, 'stocks') == f(b, 'stocks'), 'same outside rows', f(a, 'uvx') == f(b, 'uvx'), 'closes', a['close'] == b['close'])
