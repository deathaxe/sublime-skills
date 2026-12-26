#!/usr/bin/env python3
"""genfix.py <dump.json> <first fixture line index> <n lines> [--comment TOK] [--space-after-comment]

Assertion groups (uniform-meta segments, then tokens) for fixture lines of a fulldump.py
dump, on stdout. --comment: another comment token than that of the test file;
--space-after-comment (alias --mysql): assertions are written `<tok> ^` (found by its
assertions, the option forces it). Generated assertions lock in current behaviour: review
every scope before inserting them.
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 3)
argv = sys.argv[1:]
pos = [x for k, x in enumerate(argv) if not x.startswith('--') and (k == 0 or argv[k - 1] != '--comment')]
d = json.load(open(pos[0])); first = int(pos[1]); n = int(pos[2])
TOK = argv[argv.index('--comment') + 1] if '--comment' in argv else stlib.comment_token(d['lines'][0])
mysql = '--mysql' in argv or '--space-after-comment' in argv or stlib.needs_space('\n'.join(d['lines']))
# structure metas (statements, clauses, functions, blocks, groups, calls, tables, strings,
# interpolations, embedded code, tags, brackets, sequences, mappings, sets) go into segment
# assertions, not into token assertions
FAMILY = re.compile(r'^meta\.(?:string|interpolation|embedded|tag)(?=\.|$)')
SEGRE = re.compile(r'^(?:meta\.statement|meta\.clause|meta\.function(?:\.|$)|meta\.function-call(?:\.|$)|meta\.block(?:\.|$)|meta\.(?:group|parens|brackets|braces|sequence|mapping|set)(?:\.|$)|meta\.table(?:\.|$)|meta\.(?:string|interpolation|embedded|tag)(?:\.|$))')
SKIPRE = re.compile(r'^(?:source\.)')
isseg = lambda t: bool(SEGRE.match(t))
lead = TOK + ' ' if mysql else TOK
minc = len(lead)
out = []
for k in range(first, first + n):
    src = d['lines'][k]; out.append(src)
    toks = d['tokens'][str(k)]
    cols = {}
    for x, y, s in toks:
        for c in range(x, y): cols[c] = s
    code = [i for i in range(len(src)) if src[i].strip()]
    runs = []
    start = 0 if any(isseg(t) for t in cols.get(0, ())) else code[0]
    for c in range(start, code[-1] + 1):
        v = tuple(t for t in cols.get(c, ()) if isseg(t))
        if runs and runs[-1][2] == v: runs[-1][1] = c + 1
        else: runs.append([c, c + 1, v])
    has_fn = any(any(re.match(r'meta\.function(\.|$)', t) for t in r[2]) for r in runs)
    has_tbl = any(any(re.match(r'meta\.table(\.|$)', t) for t in r[2]) for r in runs)
    isblk = lambda t: t == 'meta.block' or t.startswith('meta.block.')
    has_blk = any(any(isblk(t) for t in r[2]) for r in runs)
    segl = []; col0 = None
    for ri, (a, b, v) in enumerate(runs):
        sel = ' '.join(v)
        neg = []
        nb = set()
        for rj in (ri - 1, ri + 1):
            if 0 <= rj < len(runs): nb.update(runs[rj][2])
        extra = []
        for t in sorted(nb, key=lambda t: (not t.startswith('meta.statement'), t)):
            if t in v: continue
            # negative selectors match by prefix: skip metas extended by this segment
            base = re.sub(r'\.[\w-]+$', '', t)  # drop the syntax suffix
            if FAMILY.match(t):  # one negative for all kinds
                base = FAMILY.match(t)[0]
                if any(x == base or x.startswith(base + '.') for x in v): continue
            if any(x.startswith(base + '.') for x in v): continue
            if base.startswith('meta.statement') and not any(x.startswith('meta.statement') for x in v): continue
            if base.startswith('meta.statement') and base.count('.') < 2: continue
            if base not in extra: extra.append(base)
        if not any(t.startswith('meta.statement') for t in v): neg.append('meta.statement')
        else:
            if has_fn and not any(re.match(r'meta\.function(\.|$)', t) for t in v): neg.append('meta.function')
            if has_tbl and not any(re.match(r'meta\.table(\.|$)', t) for t in v): neg.append('meta.table')
            if has_blk and not any(isblk(t) for t in v): neg.append('meta.block')
        for x in extra:
            if x.startswith('meta.table') and 'meta.table' in neg: continue
            if x not in neg: neg.append(x)
        sel = (sel + ' ' if sel else '') + ' '.join('- ' + x for x in neg)
        sel = sel.strip()
        if a == 0:
            col0 = (' '.join(v), ' '.join('- ' + x for x in neg))
        a = max(a, minc)  # carets can't reach further left
        if a >= b: continue
        segl.append(lead + ' ' * (a - minc) + '^' * (b - a) + ' ' + sel)
    tokl = []
    for x, y, s in toks:
        t = src[x:y]
        if not t.strip(): continue
        own = [z for z in s if not isseg(z) and not SKIPRE.match(z)]
        if not own: continue
        xs = x + len(t) - len(t.lstrip()); ye = x + len(t.rstrip())
        if xs == 0:
            col0 = (' '.join(z for z in cols.get(0, s) if isseg(z) or z in own), col0[1])
        xs = max(xs, minc)
        if xs >= ye: continue
        tokl.append((xs, ye, ' '.join(own)))
    # merge adjacent identical token scopes split by the dump at whitespace
    merged = [list(t) for t in tokl]
    if col0: out.append((TOK + ' <- ' + col0[0] + ' ' + col0[1]).rstrip())
    out += segl
    out += [lead + ' ' * (xs - minc) + '^' * (ye - xs) + ' ' + s for xs, ye, s in merged]
print('\n'.join(out))
