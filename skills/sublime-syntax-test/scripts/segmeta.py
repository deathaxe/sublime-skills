#!/usr/bin/env python3
"""segmeta.py <testfile> <dump.json> --metas <scope,...> [--move] [--space-after-comment] [--write]

Insert meta scopes (e.g. meta.table.sql,meta.view.sql) into existing segment-style
statement assertions: every assertion line whose positive selector contains a
meta.statement scope is split where the given metas start or end, the metas are inserted
in scope-stack order, stale negatives for them are dropped and `- meta.<name>` negatives
are added to segments of the same fixture line lacking a meta another segment has.
Targeted and idempotent (a second run changes nothing), unlike `normtests.py --segments`,
which rewrites every group. Columns past the end of a line (the newline) take the metas of
the last token. Prints lines it cannot handle and lines carrying a meta without any
segment assertion; check the result with `metacover.py`.

A scope without syntax suffix names a family: `meta.string` covers meta.string.sql,
meta.string.regexp.sql, ...; the other segments get one `- meta.string`.

--move: takes the metas from the token assertions to the segments, for fixture lines whose
assertions name them (others stay untouched): segments are split as above or, on lines
without statement segments, created; token assertions lose the metas and the negatives the
segments imply, those left empty or implied by another one are dropped. `<-` lines keep them
(segment and token share the line). No scope asserted for a column gets lost.
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

argv = sys.argv[1:]
WRITE = '--write' in argv
MOVE = '--move' in argv
metas_arg = argv[argv.index('--metas') + 1]
args = [a for k, a in enumerate(argv) if not a.startswith('--') and argv[k - 1] != '--metas']
tf, dp = args
L = open(tf).read().split('\n')
MYSQL = '--mysql' in argv or '--space-after-comment' in argv or stlib.needs_space('\n'.join(L))
D = json.load(open(dp))
assert D['lines'] == L, 'dump does not match the test file (re-dump after editing it)'
OBJ = set(metas_arg.split(','))
TOK = re.match(r'^(\S+)\s+SYNTAX TEST', L[0]).group(1)
A = re.compile(r'^(\s*' + re.escape(TOK) + r'\s*)(\^+|<-)(\s*)(.*?)\s*$')


def short(s):
    """scope without its syntax suffix: meta.table.sql -> meta.table"""
    return s.rsplit('.', 1)[0]


def family(scope):
    """the given scope (or family) a scope belongs to, else None"""
    return next((o for o in OBJ if match_tok(scope, o)), None)


def neg_name(scope):
    """what a segment without the scope negates: the family or the scope without suffix"""
    f = family(scope)
    return short(scope) if f == scope else f


def stack_at(src, col):
    toks = D['tokens'].get(str(src), [])
    for a, b, sc in toks:
        if a <= col < b:
            return sc
    if toks and col >= len(L[src]) and toks[-1][1] == len(L[src]):
        # (a string or interpolation closed by the last token does not cover the newline)
        closed = any(re.search(r'\.end(\.|$)', x) for x in toks[-1][2])
        return [x for x in toks[-1][2] if x.startswith(('meta.', 'source.', 'text.'))
                and not (closed and MOVE and family(x))]
    return None


def objs_at(src, col):
    st = stack_at(src, col)
    return None if st is None else tuple(x for x in st if family(x))


def split_sel(sel):
    s = sel.strip()
    if s.startswith('- '):
        return [], [p.strip() for p in re.split(r'\s+-\s+', s[2:]) if p.strip()]
    parts = re.split(r'\s+-\s+', s)
    return parts[0].split(), [p.strip() for p in parts[1:] if p.strip()]


def match_tok(scope, tok):
    return scope == tok or scope.startswith(tok + '.')


def chain_positions(stack, chain):
    pos, k = [], 0
    for t in chain:
        while k < len(stack) and not match_tok(stack[k], t):
            k += 1
        if k == len(stack):
            return None
        pos.append(k)
        k += 1
    return pos


def neg_holds(src, cols, neg):
    for c in cols:
        st = stack_at(src, c)
        if st is None or chain_positions(st, neg.split()) is not None:
            return False
    return True


def prefix(col):
    base = TOK + ' ' if MYSQL and col >= len(TOK) + 1 else TOK
    assert col >= len(base), col
    return base + ' ' * (col - len(base))


def objish(t):
    return any(match_tok(o, t) or match_tok(t, o) for o in OBJ)


# metas of names and values: they belong to tokens
TOKEN_META = re.compile(r'meta\.(?:[\w-]+-name|alias|number|filepath|json-accessor|label|role)(?:\.|$)')


def split_line(it, src, line_objs):
    """segment item -> items per run of uniform metas, or None"""
    runs = []
    for c in it['cols']:
        o = objs_at(src, c)
        if o is None: return None
        if runs and runs[-1][1] == o and runs[-1][0][-1] == c - 1: runs[-1][0].append(c)
        else: runs.append([[c], o])
    res = []
    for cols, objs in runs:
        st = stack_at(src, cols[0])
        chain = [t for t in it['pos'] if not family(t) and not (objish(t) and t not in objs)]
        pos = chain_positions(st, chain)
        if pos is None: return None
        for k, x in enumerate(st):
            if not family(x): continue
            ins = sum(1 for p in pos if p < k)
            chain.insert(ins, x); pos.insert(ins, k)
        negs = [n for n in it['negs'] if not any(match_tok(o, n) for o in objs)]
        if it['pos']:
            for n in sorted({neg_name(o) for o in line_objs} - {neg_name(o) for o in objs}):
                if not any(match_tok(n, x) for x in negs) and neg_holds(src, cols, n):
                    negs = [x for x in negs if not match_tok(x, n)] + [n]
        res.append(dict(it, cols=cols, pos=chain, negs=negs))
    return res


def move(src, items, line_objs):
    """--move: items of a fixture line -> new items (segments first), or None"""
    def is_seg(it):
        if it['mark'] == '<-': return any(match_tok(t, 'meta.statement') for t in it['pos'])
        if not it['pos']: return any(match_tok(n, 'meta.statement') for n in it['negs'])
        if any(match_tok(t, 'meta.statement') for t in it['pos']): return True
        return all(t.startswith('meta.') for t in it['pos']) and \
            any(not TOKEN_META.match(t) and not family(t) for t in it['pos'])
    segs, toks = [], []
    for it in items:
        if it['mark'] == '<-':
            segs.append(it); continue
        if not is_seg(it):
            toks.append(it); continue
        # a line for both: the scopes of the token get a line of their own
        own = [t for t in it['pos'] if not t.startswith('meta.') or TOKEN_META.match(t)]
        own_negs = [n for n in it['negs'] if not n.startswith('meta.')] if own else []
        new = split_line(dict(it, pos=[t for t in it['pos'] if t not in own],
                              negs=[n for n in it['negs'] if n not in own_negs]), src, line_objs)
        if new is None: return None
        segs += new
        if own: toks.append(dict(it, pos=own, negs=own_negs))
    # columns without a segment: a line of tokens only, or a gap
    seen = {c for it in segs for c in it['cols']}
    for it in [x for x in toks if x['pos'] and all(family(t) for t in x['pos']) and not seen & set(x['cols'])]:
        new = split_line(it, src, line_objs)          # (just the metas: a segment already)
        if new is None: return None
        toks.remove(it); segs += new; seen |= set(it['cols'])
    code = [c for c, x in enumerate(L[src]) if not x.isspace()]
    lead = len(prefix(len(TOK) + 1)) if MYSQL else len(TOK)
    named = {c for it in toks for c in it['cols'] if any(family(t) for t in it['pos'] + it['negs'])}  # (up to the newline)
    runs = []
    for c in range(max(lead, code[0]), max(code[-1], max(named, default=0)) + 1):
        o = objs_at(src, c)
        if c in seen or o is None: continue
        o = (o, tuple(x for x in stack_at(src, c) if match_tok(x, 'meta.statement')))
        if runs and runs[-1][1] == o and runs[-1][0][-1] == c - 1: runs[-1][0].append(c)
        else: runs.append([[c], o])
    # (the statement is asserted by the `<-` line only: name it in the segments, too)
    stmt = any(match_tok(t, 'meta.statement') for it in segs for t in it['pos'])
    for cols, (objs, _) in runs:
        pos = [x for x in stack_at(src, cols[0]) if family(x) or stmt and match_tok(x, 'meta.statement')]
        negs = sorted({neg_name(o) for o in line_objs} - {neg_name(o) for o in objs})
        if stmt and not any(match_tok(x, 'meta.statement') for x in pos): negs = ['meta.statement']
        negs = [n for n in negs if neg_holds(src, cols, n)]
        if pos or negs:
            segs.append(dict(mark='^', cols=cols, pos=pos, negs=negs))
    have = {}
    for it in segs:
        if it['mark'] != '<-':
            for c in it['cols']: have.setdefault(c, []).append(it)
    left = []
    for it in toks:
        # a negative of the family told apart from the segment's own: `meta.string.sql - meta.string.like`
        for n in it['negs']:
            if all(family(x) for x in n.split()):
                for s in {id(s): s for c in it['cols'] for s in have.get(c, ())}.values():
                    if s['pos'] and neg_holds(src, s['cols'], n) and not any(match_tok(n, x) for x in s['negs']) \
                            and any(family(t) for t in s['pos']):
                        s['negs'] = s['negs'] + [n]
        pos = [t for t in it['pos'] if not family(t)]
        negs = [n for n in it['negs'] if not all(family(x) for x in n.split()) or not all(
            any(match_tok(n, x) for s in have.get(c, ()) for x in s['negs']) for c in it['cols'])]
        if any(not have.get(c) for c in it['cols']) and (pos, negs) != (it['pos'], it['negs']): return None
        if pos or negs: left.append(dict(it, pos=pos, negs=negs))
    # drop what another token assertion implies
    keep = []
    for k, it in enumerate(left):
        imp = lambda o: set(it['cols']) <= set(o['cols']) and not set(it['negs']) - set(o['negs']) \
            and chain_positions(o['pos'], it['pos']) is not None
        if not any(imp(o) and (k2 < k or (o['cols'], o['pos'], o['negs']) != (it['cols'], it['pos'], it['negs']))
                   for k2, o in enumerate(left) if k2 != k):
            keep.append(it)
    segs.sort(key=lambda it: (it['mark'] != '<-', it['cols'][0], -len(it['cols'])))
    return segs + keep


def line_of(it):
    sel = ' '.join(it['pos'] + ['- ' + n for n in it['negs']])
    if it['mark'] == '<-': return it['pre'] + '<- ' + sel
    return prefix(it['cols'][0]) + '^' * len(it['cols']) + ' ' + sel


out, i, stats, problems = [], 0, dict(groups=0, lines=0, split=0), []
while i < len(L):
    if not (A.match(L[i]) and i > 0 and not A.match(L[i - 1])):
        out.append(L[i]); i += 1; continue
    j = i
    while j < len(L) and A.match(L[j]):
        j += 1
    src = i - 1
    group = L[i:j]
    items = []
    for l in group:
        pre, mark, sp, sel = A.match(l).groups()
        cols = [pre.index(TOK[0])] if mark == '<-' else list(range(len(pre), len(pre) + len(mark)))
        pos, negs = split_sel(sel)
        items.append(dict(line=l, pre=pre, mark=mark, cols=cols, pos=pos, negs=negs,
                          meta=any(t.startswith('meta.statement') for t in pos)))
    group_objs = set()
    for it in items:
        if it['meta']:
            for c in it['cols']:
                group_objs.update(objs_at(src, c) or ())
    line_objs = {x for a, b, sc in D['tokens'].get(str(src), []) for x in sc if family(x)}
    if MOVE:
        if any(family(t) for it in items if it['mark'] != '<-' for t in it['pos'] + [x for n in it['negs'] for x in n.split()]) and line_objs:
            new = move(src, items, line_objs)
            if new is None:
                problems.append((src + 1, 'not moved', L[src][:90])); out.extend(group)
            else:
                stats['groups'] += 1; new = [line_of(it) for it in new]
                stats['lines'] += new != group; out.extend(new)
        else:
            out.extend(group)
        i = j; continue
    if line_objs - group_objs:
        problems.append((src + 1, 'no segment for ' + ' '.join(sorted(line_objs - group_objs)), L[src][:70]))
    if not group_objs:
        out.extend(group); i = j; continue
    stats['groups'] += 1
    for it in items:
        if not it['meta']:
            out.append(it['line']); continue
        runs = []
        for c in it['cols']:
            o = objs_at(src, c)
            if o is None:
                runs = None; break
            if runs and runs[-1][1] == o and runs[-1][0][-1] == c - 1:
                runs[-1][0].append(c)
            else:
                runs.append([[c], o])
        if runs is None:
            problems.append((src + 1, 'column without token', it['line'])); out.append(it['line']); continue
        new_lines = []
        for cols, objs in runs:
            st = stack_at(src, cols[0])
            chain = [t for t in it['pos'] if not (objish(t) and not any(match_tok(o, t) for o in objs))]
            missing = list(objs)
            for t in chain:
                for o in missing:
                    if match_tok(o, t):
                        missing.remove(o); break
            pos = chain_positions(st, chain)
            if pos is None:
                problems.append((src + 1, 'selector does not match', it['line'])); new_lines = [it['line']]; break
            for o in missing:
                k = [n for n, x in enumerate(st) if x == o][0]
                ins = sum(1 for p in pos if p < k)
                chain.insert(ins, o); pos.insert(ins, k)
            negs = [n for n in it['negs'] if not any(match_tok(o, n) for o in objs)]
            for n in dict.fromkeys(neg_name(o) for o in sorted(group_objs - set(objs))):
                if n not in negs and neg_holds(src, cols, n):
                    negs.append(n)
            sel = ' '.join(chain) + ''.join(' - ' + n for n in negs)
            if it['mark'] == '<-':
                new_lines.append(it['pre'] + '<- ' + sel)
            else:
                new_lines.append(prefix(cols[0]) + '^' * len(cols) + ' ' + sel)
        stats['split'] += len(new_lines) > 1
        stats['lines'] += new_lines != [it['line']]
        out.extend(new_lines)
    i = j

if WRITE:
    open(tf, 'w').write('\n'.join(out))
else:
    sys.stdout.write('\n'.join(out))
print(tf.split('/')[-1], stats, file=sys.stderr)
for p in problems:
    print('  ', *p, file=sys.stderr)
