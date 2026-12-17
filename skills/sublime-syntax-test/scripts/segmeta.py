#!/usr/bin/env python3
"""segmeta.py <testfile> <dump.json> --metas <scope,...> [--space-after-comment] [--write]

Insert meta scopes (e.g. meta.table.sql,meta.view.sql) into existing segment-style
statement assertions: every assertion line whose positive selector contains a
meta.statement scope is split where the given metas start or end, the metas are inserted
in scope-stack order, stale negatives for them are dropped and `- meta.<name>` negatives
are added to segments of the same fixture line lacking a meta another segment has.
Targeted and idempotent (a second run changes nothing), unlike `normtests.py --segments`,
which rewrites every group. Columns past the end of a line (the newline) take the metas of
the last token. Prints lines it cannot handle and lines carrying a meta without any
segment assertion; check the result with `metacover.py`.
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

argv = sys.argv[1:]
WRITE = '--write' in argv
MYSQL = '--mysql' in argv or '--space-after-comment' in argv
metas_arg = argv[argv.index('--metas') + 1]
args = [a for k, a in enumerate(argv) if not a.startswith('--') and argv[k - 1] != '--metas']
tf, dp = args
L = open(tf).read().split('\n')
D = json.load(open(dp))
assert D['lines'] == L, 'dump does not match the test file (re-dump after editing it)'
OBJ = set(metas_arg.split(','))
TOK = re.match(r'^(\S+)\s+SYNTAX TEST', L[0]).group(1)
A = re.compile(r'^(\s*' + re.escape(TOK) + r'\s*)(\^+|<-)(\s*)(.*?)\s*$')


def short(s):
    """scope without its syntax suffix: meta.table.sql -> meta.table"""
    return s.rsplit('.', 1)[0]


def stack_at(src, col):
    toks = D['tokens'].get(str(src), [])
    for a, b, sc in toks:
        if a <= col < b:
            return sc
    if toks and col >= len(L[src]) and toks[-1][1] == len(L[src]):
        return [x for x in toks[-1][2] if x.startswith(('meta.', 'source.', 'text.'))]
    return None


def objs_at(src, col):
    st = stack_at(src, col)
    return None if st is None else tuple(x for x in st if x in OBJ)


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
    line_objs = {x for a, b, sc in D['tokens'].get(str(src), []) for x in sc if x in OBJ}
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
            for o in sorted(group_objs - set(objs)):
                n = short(o)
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
