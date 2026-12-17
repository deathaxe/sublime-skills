#!/usr/bin/env python3
"""assertfix.py <runner output> <runner Data/Packages> <real Packages dir> --to <regex> [--dry-run]

Mechanical scope renames: after a syntax change renames a token scope across
many rules, rewrite each failing `scope does not match` assertion to the new
scope. Per failure the runner prints the actual scope stack; the new scope is
the one actual scope matching --to (e.g. 'keyword\\.other\\.verb\\.'), and the
replaced part is the one positive non-meta scope of the assertion missing from
the actual stack, so --to may match the old scope too (negatives and meta scopes
are kept). Failures with no or several candidates are listed as SKIP for manual
review. Works with any comment token (`--`, `//`, `#`,
`/* ... */`). --dry-run prints the (word, old, new) inventory instead: review
it before writing. Afterwards the rewritten assertions must fail against the
previous syntax (red check) and a scope dump diff must show only the rename.
"""
import collections, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 3)
argv = sys.argv[1:]
to = re.compile(argv[argv.index('--to') + 1])
dry = '--dry-run' in argv
out, rp, real = [a for k, a in enumerate(argv) if not a.startswith('--') and argv[k - 1] != '--to'][:3]
blocks = re.findall(r'^(\S+?):(\d+):(\d+)\nerror: scope does not match\n *\d+ \| (.*)\n *(\d+) \| .*\n.*\nactual:\n((?:\s+\|.*\n)+)',
                    open(out).read(), re.M)
A = re.compile(r'^(\s*\S+?\s*(?:<-|\^+)\s*)(.*?)(\s*\*/)?$')
edits = collections.defaultdict(dict); skipped = []; inv = collections.Counter(); actuals = {}
for path, _, col, src, aline, actual in blocks:
    new = sorted({s for s in actual.split() if to.search(s)})
    f = path.replace(rp, real, 1); n = int(aline)
    if len(new) != 1:
        skipped.append((f, n, 'candidates: %s' % new)); continue
    edits[f].setdefault(n, set()).add(new[0])
    actuals.setdefault((f, n), set()).update(actual.split())
    c = int(col) - 1
    w = next((m.group(0) for m in re.finditer(r'\w+', src) if m.start() <= c < m.end()), src[c:c + 1])
    inv[(w.upper(), new[0])] += 1
for f, e in edits.items():
    L = open(f).read().split('\n')
    for n, vs in e.items():
        m = A.match(L[n - 1])
        if len(vs) != 1 or not m:
            skipped.append((f, n, L[n - 1].strip())); continue
        pos, _, neg = m.group(2).partition(' - ')
        toks = pos.split()
        # the replaced scope: the one positive non-meta scope missing from the actual stack
        # (it may match --to itself, e.g. keyword.other.ddl.psql -> keyword.other.ddl.sql)
        idx = [i for i, t in enumerate(toks) if not t.startswith('meta.')
               and not any(a == t or a.startswith(t + '.') for a in actuals[(f, n)])]
        if len(idx) != 1:
            skipped.append((f, n, L[n - 1].strip())); continue
        if dry:
            inv[('  ' + toks[idx[0]], '-> ' + next(iter(vs)))] += 1; continue
        toks[idx[0]] = vs.pop()
        L[n - 1] = m.group(1) + ' '.join(toks) + (' - ' + neg if neg else '') + (m.group(3) or '')
    if not dry:
        open(f, 'w').write('\n'.join(L))
if dry:
    for k, v in sorted(inv.items()):
        print('%5d %-20s %s' % (v, k[0], k[1]))
for s in skipped:
    print('SKIP', *s)
print('failures %d, files %d, skipped %d%s' % (len(blocks), len(edits), len(skipped), ' (dry run)' if dry else ''))
