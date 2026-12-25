#!/usr/bin/env python3
"""assertfix.py <runner output> <runner Data/Packages> <real Packages dir> --to <regex> [--dry-run]
assertfix.py <package dir | test file>... --rename OLD=NEW [--rename ...] [--drop SCOPE]... [--dry-run]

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

--rename: renames known beforehand, no test run needed. OLD is replaced in all assertions,
wherever it begins a scope (meta.alias.table=meta.table-name: meta.alias.table.sql, too), in
negatives as well, which no failing test reports (`- meta.alias.table` would hold forever).
Several scopes may become one, repeated negatives are dropped. Listed as SKIP and left alone is
what needs a decision: a negative naming a parent of OLD only (`- meta.alias`; --drop meta.alias
removes these, but those which are all an assertion says), one which would contradict a positive
of its assertion, and selectors with `|`, `&` or brackets. A renamed positive tells less than
before if NEW is in use already (an alias from a name): run
mutate.py --diff REV --callers --base REV then. Check leftovers with assertlint.py --rev REV.
"""
import collections, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)
argv = sys.argv[1:]


def rename(argv):
    dry = '--dry-run' in argv
    pairs = [argv[k + 1].split('=') for k, a in enumerate(argv) if a == '--rename']
    if not all(len(p) == 2 and all(p) for p in pairs):
        sys.exit('--rename OLD=NEW')
    drop = {argv[k + 1] for k, a in enumerate(argv) if a == '--drop'}
    files = []
    for x in (a for k, a in enumerate(argv) if not a.startswith('--') and not (k and argv[k - 1] in ('--rename', '--drop'))):
        files += [os.path.join(x, t) for t in stlib.test_files(x)] if os.path.isdir(x) else [x]
    under = lambda s, top: s == top or s.startswith(top + '.')
    new = lambda s: next((b + s[len(a):] for a, b in pairs if under(s, a)), s)
    parents = {'.'.join(a.split('.')[:k]) for a, _ in pairs for k in range(2, a.count('.') + 1)}
    inv, skipped, changed = collections.Counter(), [], 0
    for f in files:
        with open(f, encoding='utf-8', newline='') as fh:
            L = fh.read().split('\n')
        A = re.compile(r'^(\s*' + re.escape(stlib.comment_token(L[0])) + r'\s*(?:\^+|<-)\s*)(\S.*?)(\s*(?:\*/)?\s*)$')
        touched = False
        for n, l in enumerate(L[1:], 1):
            m = A.match(l)
            if not m or not any(under(s, a) or s in parents for s in re.findall(r'[\w.+-]+', m[2]) for a, _ in pairs):
                continue
            if re.search(r'[|&,()]', m[2]):
                skipped.append((f, n + 1, l.strip())); continue
            pos, *neg = [x.strip() for x in (' ' + m[2]).split(' - ')]
            kept = [x for x in neg if x not in drop]
            if pos or kept:
                inv.update(('- ' + x, 'dropped') for x in neg if x in drop)
                neg = kept
            if any(s in parents for x in neg for s in x.split()):
                skipped.append((f, n + 1, 'parent of a renamed scope: ' + l.strip()))
            p2 = [new(s) for s in pos.split()]
            n2 = list(dict.fromkeys(' '.join(map(new, x.split())) for x in neg))
            if any(under(s, x) for x in n2 for s in p2):
                skipped.append((f, n + 1, 'contradiction: ' + l.strip())); continue
            for s in pos.split() + ['- ' + s for x in neg for s in x.split()]:
                t = new(s.replace('- ', ''))
                if t != s.replace('- ', ''):
                    inv[s, t] += 1
            sel = ' '.join(p2) + ''.join(' - ' + x for x in n2)
            if sel.strip() != m[2]:
                L[n] = m[1] + sel.strip() + m[3]
                touched, changed = True, changed + 1
        if touched and not dry:
            with open(f, 'w', encoding='utf-8', newline='') as fh:
                fh.write('\n'.join(L))
    for (a, b), v in sorted(inv.items()):
        print('%5d %s -> %s' % (v, a, b))
    for x in skipped:
        print('SKIP %s:%d %s' % x)
    print('assertions %d, skipped %d%s' % (changed, len(skipped), ' (dry run)' if dry else ''))


if '--rename' in argv:
    rename(argv)
    sys.exit(0)
if len(argv) < 5 or '--to' not in argv:
    sys.exit('see --help')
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
