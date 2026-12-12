# genfix.py <dump.json> <first fixture line index> <n lines> [--mysql]  -> assertion groups on stdout
import json, sys, re
d = json.load(open(sys.argv[1])); first = int(sys.argv[2]); n = int(sys.argv[3]); mysql = '--mysql' in sys.argv
SEGRE = re.compile(r'^(?:meta\.statement|meta\.clause|meta\.function(?:\.|$)|meta\.block(?:\.|$)|meta\.table(?:\.|$))')
SKIPRE = re.compile(r'^(?:source\.|meta\.group(?:\.|$)|meta\.function-call(?:\.|$))')
isseg = lambda t: bool(SEGRE.match(t))
lead = '-- ' if mysql else '--'
minc = 3 if mysql else 2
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
            if any(x.startswith(re.sub(r'\.(?:sql|psql|tsql|mysql|cql)$', '', t) + '.') for x in v): continue
            base = re.sub(r'\.(?:sql|psql|tsql|mysql|cql)$', '', t)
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
            col0 = (' '.join(v), ' '.join('- ' + x for x in neg)); a = minc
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
            col0 = (col0[0] + ' ' + ' '.join(own), col0[1]); xs = minc
            if xs >= ye: continue
        tokl.append((xs, ye, ' '.join(own)))
    # merge adjacent identical token scopes split by the dump at whitespace
    merged = [list(t) for t in tokl]
    if col0: out.append(('-- <- ' + col0[0] + ' ' + col0[1]).rstrip())
    out += segl
    out += [lead + ' ' * (xs - minc) + '^' * (ye - xs) + ' ' + s for xs, ye, s in merged]
print('\n'.join(out))
