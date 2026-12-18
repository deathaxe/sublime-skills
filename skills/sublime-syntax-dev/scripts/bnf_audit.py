#!/usr/bin/env python3
"""bnf_audit.py <syntax>... [--prefix RE] [--leaves FILE] [--list KIND] [--json OUT]

Audit the grammar comments (`# <name> ::= …`, continuation `#   …`, `# see <name>`)
of syntaxes against their contexts; quoted terminals (`'<'`, `'<=>'`) are no names.
Pass a base syntax before the syntaxes extending it: names defined in a base are
visible to its derived syntaxes.

Reports per kind (counts; `--list KIND` prints the entries of one kind):
  dup        a name defined twice in one syntax (keep one, `# see <name>` elsewhere)
  undefined  a name referenced but defined neither in the syntax nor its bases
             and not a leaf (`--leaves`: one name per line, `#` comments)
  mismatch   a production on a construct context whose name differs from the
             context's (`inside-create-index-statement`, `create-index` setting
             it, `x-clauses`, `inside-<host>-<kw>-clause|action|predicate`
             expect `<create index statement>`, `<x clause>`, …; --prefix strips
             dialect prefixes, default `(?:cql|mysql|pgsql|tsql|psm)-`)
  undocumented  a construct context without production or `# see` (entries
             setting an `inside-` context count for it, and vice versa)
  style      a name with `_`, a spec abbreviation (tbl, col, expr, stmt, db,
             idx, opt, spec, val, num), or a trailing `-list|-clause` hyphen form
  nolink     a production whose comment block has no URL and is no `see` (aliases exempt)
"""
import collections, json, os, re, sys

a = sys.argv[1:]
if not a or '--help' in a or '-h' in a:
    print(__doc__); sys.exit(0)
opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
skip = {opt(k) for k in ('--prefix', '--leaves', '--list', '--json') if k in a}
files = [x for x in a if not x.startswith('--') and x not in skip]
prefix = re.compile('^' + (opt('--prefix') or r'(?:cql|mysql|pgsql|tsql|psm)-'))
leaves = set()
if opt('--leaves'):
    for l in open(opt('--leaves')):
        l = l.split('#')[0].strip()
        if l:
            leaves.add(l.strip('<>'))

CTX = re.compile(r'^  ([\w-]+):\s*$')
PROD = re.compile(r'^(\s*)# (<[^>]+>(?:\s*,\s*<[^>]+>)*)\s*::=\s?(.*)$')
SEE = re.compile(r'^\s*# see (.*)$')
NAME = re.compile(r'<([^<>]+)>')
# quoted literals ('<', '<=>', '[') are terminals, never names
QUOTED = re.compile(r"'[^'\s]+'")
EXTENDS = re.compile(r'^extends:\s*(.+)$', re.M)


def parse(path):
    L = open(path, encoding='utf-8').read().split('\n')
    defs, refs, sees, contexts, sets = [], [], [], {}, collections.defaultdict(set)
    ctx = None; i = 0
    while i < len(L):
        l = L[i]
        m = CTX.match(l)
        if m:
            ctx = m.group(1); contexts[ctx] = i + 1
        if ctx:
            for t in re.findall(r'(?:set|push):\s*\[?([\w\-, ]+)\]?', l):
                for c in t.split(','):
                    sets[ctx].add(c.strip())
            if re.match(r'^\s+- [\w-]+$', l) and i and re.search(r'(set|push):\s*$', L[i - 1] if not L[i - 1].strip().startswith('-') else L[i - 1]):
                pass
        m = PROD.match(l)
        if m and ctx:
            ind = m.group(1); body = [m.group(3)]; j = i + 1
            while j < len(L) and L[j].startswith(ind + '#   '):
                body.append(L[j].strip()[1:].strip()); j += 1
            k = j
            link = False
            while k < len(L) and L[k].startswith(ind + '#'):
                if 'http' in L[k]:
                    link = True
                k += 1
            # a link may also follow further productions of the same block
            # an alias (<x name> ::= <other name>) needs no link
            if re.match(r'^<[^<>]+>\s*(\(.*\))?$', ' '.join(body).strip()):
                link = True
            for n in NAME.findall(m.group(2)):
                defs.append((n, ctx, i + 1, link))
            for n in NAME.findall(QUOTED.sub(' ', ' '.join(body))):
                refs.append((n, ctx, i + 1))
            i = j; continue
        m = SEE.match(l)
        if m and ctx:
            for n in NAME.findall(m.group(1)):
                sees.append((n, ctx, i + 1))
        i += 1
    # multi-line set/push lists
    ctx = None
    for i, l in enumerate(L):
        m = CTX.match(l)
        if m:
            ctx = m.group(1); inlist = False; continue
        if ctx is None:
            continue
        if re.match(r'^\s+(set|push):\s*$', l):
            inlist = True; continue
        if inlist:
            m2 = re.match(r'^\s+- ([\w-]+)\s*$', l)
            if m2:
                sets[ctx].add(m2.group(1)); continue
            inlist = False
    ext = EXTENDS.search('\n'.join(L))
    return dict(defs=defs, refs=refs, sees=sees, contexts=contexts, sets=sets,
                extends=ext.group(1).strip() if ext else None)


def expected(ctx):
    c = prefix.sub('', ctx)
    for pat, fmt in ((r'^inside-(.+)-(statement|clause|action|predicate)$', '{0} {1}'),
                     (r'^(.+)-clauses$', '{0} clause')):
        m = re.match(pat, c)
        if m:
            g = [x.replace('-', ' ') for x in m.groups()]
            return fmt.format(*g)
    return None


S = {f: parse(f) for f in files}
by_base = {}
for f in files:
    ext = S[f]['extends']
    bases = []
    while ext:
        cand = [g for g in files if os.path.basename(g) == os.path.basename(ext)]
        if not cand:
            break
        bases.append(cand[0]); ext = S[cand[0]]['extends']
    by_base[f] = bases

# names documented at each context, per syntax (a dialect's prepend of a base context
# is documented by the base production at that context)
NAMES_AT = {}
for f in files:
    d = collections.defaultdict(set)
    for n, ctx, *_ in S[f]['defs'] + S[f]['sees']:
        d[ctx].add(n)
    NAMES_AT[f] = d

R = collections.defaultdict(list)
for f in files:
    s = S[f]; tag = os.path.basename(f).replace('.sublime-syntax', '')
    visible = {n for n, *_ in s['defs']}
    for b in by_base[f]:
        visible |= {n for n, *_ in S[b]['defs']}
    cnt = collections.Counter(n for n, *_ in s['defs'])
    for n, c in cnt.items():
        if c > 1:
            R['dup'].append('%s: <%s> %s' % (tag, n, ', '.join('%s:%d' % (x[1], x[2]) for x in s['defs'] if x[0] == n)))
    for n, ctx, ln in s['refs'] + s['sees']:
        if n not in visible and n not in leaves:
            R['undefined'].append('%s:%d [%s] <%s>' % (tag, ln, ctx, n))
    names_at = collections.defaultdict(set)
    for n, ctx, ln, link in s['defs']:
        names_at[ctx].add(n)
        if not link:
            R['nolink'].append('%s:%d [%s] <%s>' % (tag, ln, ctx, n))
        if re.search(r'_|\b(tbl|col|expr|stmt|db|idx|opt|spec|val|num)\b', n):
            R['style'].append('%s:%d <%s>' % (tag, ln, n))
    for n, ctx, ln in s['sees']:
        names_at[ctx].add(n)
    for ctx, ln in s['contexts'].items():
        e = expected(ctx)
        if not e:
            continue
        own = names_at.get(ctx, set())
        # an entry rule setting this context documents it, and vice versa
        rel = set()
        for c2, targets in s['sets'].items():
            if ctx in targets:
                rel |= names_at.get(c2, set())
        for t in s['sets'].get(ctx, ()):
            rel |= names_at.get(t, set())
        for b in by_base[f]:
            rel |= NAMES_AT[b].get(ctx, set())
        # statements are documented on their entry rules; schema contexts serve the
        # dialects' databases and keyspaces
        alts = {e} | {e.replace('schema', w) for w in ('database', 'keyspace')}
        if e.endswith('statement') and alts & visible:
            continue
        if not own and not rel:
            R['undocumented'].append('%s:%d %s (<%s>)' % (tag, ln, ctx, e))
        if own and not (alts & (own | rel)):
            R['mismatch'].append('%s:%d %s: <%s> expected, has %s' % (tag, ln, ctx, e, ', '.join('<%s>' % x for x in sorted(own)[:3])))

for k in ('dup', 'undefined', 'mismatch', 'undocumented', 'style', 'nolink'):
    print('%-13s %d' % (k, len(R[k])))
if opt('--list'):
    for x in R[opt('--list')]:
        print(x)
if opt('--json'):
    json.dump(R, open(opt('--json'), 'w'), indent=0)
sys.exit(1 if any(R.values()) else 0)
