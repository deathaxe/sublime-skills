#!/usr/bin/env python3
"""scopediff.py <old.json> <new.json> [--summary]: lines whose non-whitespace characters changed scopes
(fulldump output). --summary: count changed characters per kind of change (scopes added, removed
or reordered, e.g. a duplicate meta scope dropped) with an example line each, to review a
behaviour change at a glance."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)
a, b = (json.load(open(p)) for p in sys.argv[1:3])
L = a['lines']
assert L == b['lines'], 'dumps of different files'
if '--summary' in sys.argv:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stlib
    rows = stlib.diff_summary(a, b)
    for v, add, rem, ex in rows:
        print(v, add, rem, '| L%d %s' % ex)
    sys.exit(1 if rows else 0)
n = 0
for k in sorted(set(a['tokens']) | set(b['tokens']), key=int):
    def chars(d):
        r = {}
        for x, y, sc in d['tokens'].get(k, []):
            for c in range(x, y):
                if c < len(L[int(k)]) and not L[int(k)][c].isspace():
                    r[c] = tuple(sc)
        return r
    ca, cb = chars(a), chars(b)
    for c in sorted(set(ca) | set(cb)):
        if ca.get(c) != cb.get(c):
            sa, sb = set(ca.get(c, ())), set(cb.get(c, ()))
            print('L%d col %d %r  -%s  +%s' % (int(k) + 1, c, L[int(k)][c:c + 12], sorted(sa - sb), sorted(sb - sa)))
            n += 1
            break
print('lines differing:', n)
sys.exit(1 if n else 0)
