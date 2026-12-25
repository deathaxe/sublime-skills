#!/usr/bin/env python3
"""metacover.py <testfile> <dump.json> --metas <scope,...> [--space-after-comment] [--fill [--write]]

Coverage of meta scopes in segment assertions:
- lists fixture columns that carry one of the metas but no positive assertion naming it
  (comment tokens and unassertable columns are skipped: column 1, and 2 with
  `--space-after-comment`, i.e. a comment token needing a trailing space; found by the
  assertions, the option forces it);
- lists stacked duplicates of a meta (`meta.x meta.x`, or two of the given metas nested
  where none should be): positive assertions pass on them, pin the fix with a negative
  `- meta.x meta.x`;
- `--fill` closes the gaps: extends an adjacent statement segment whose selector holds on
  the gap, else adds a segment (a `<-` line for column 0) reusing the selector of the
  nearest statement segment of the fixture line; prints what it did and what it could not
  resolve (stdout gets the file unless `--write`). Review the result.
"""
import collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

argv = sys.argv[1:]
FILL, WRITE = '--fill' in argv, '--write' in argv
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
FIRST = len(TOK) + (1 if MYSQL else 0)


def short(s):
    return s.rsplit('.', 1)[0]


def stack_at(src, col):
    for a, b, sc in D['tokens'].get(str(src), []):
        if a <= col < b:
            return sc
    return None


def split_sel(sel):
    s = sel.strip()
    if s.startswith('- '):
        return [], [p.strip() for p in re.split(r'\s+-\s+', s[2:]) if p.strip()]
    parts = re.split(r'\s+-\s+', s)
    return parts[0].split(), [p.strip() for p in parts[1:] if p.strip()]


def matches(stack, chain):
    k = 0
    for t in chain:
        while k < len(stack) and not (stack[k] == t or stack[k].startswith(t + '.')):
            k += 1
        if k == len(stack):
            return False
        k += 1
    return True


def holds(src, cols, sel):
    pos, negs = split_sel(sel)
    for c in cols:
        st = stack_at(src, c)
        if st is None or not matches(st, pos) or any(matches(st, n.split()) for n in negs):
            return False
    return True


def prefix(col):
    base = TOK + ' ' if MYSQL else TOK
    return base + ' ' * (col - len(base))


def asserted(t):
    return next((o for o in OBJ if o == t or short(o) == t), None)


out, i, report, stacked, log = [], 0, [], collections.Counter(), []
stack_ex = {}
while i < len(L):
    if not (A.match(L[i]) and i > 0 and not A.match(L[i - 1])):
        out.append(L[i]); i += 1; continue
    j = i
    while j < len(L) and A.match(L[j]):
        j += 1
    src = i - 1
    items = []
    for l in L[i:j]:
        pre, mark, sp, sel = A.match(l).groups()
        cols = [pre.index(TOK[0])] if mark == '<-' else list(range(len(pre), len(pre) + len(mark)))
        pos, negs = split_sel(sel)
        items.append(dict(pre=pre, mark=mark, sel=sel, cols=cols, pos=pos, line=l,
                          meta=any(t.startswith('meta.statement') for t in pos)))
    covered = set()
    for it in items:
        for t in it['pos']:
            o = asserted(t)
            if o:
                covered.update((o, c) for c in it['cols'])
    gaps = set()
    for a, b, sc in D['tokens'].get(str(src), []):
        if any(x.startswith('comment') for x in sc):
            continue
        objs = [x for x in sc if x in OBJ]
        if len(objs) > len(set(objs)):
            key = ' '.join(objs); stacked[key] += b - a; stack_ex.setdefault(key, src + 1)
        for o in set(objs):
            for c in range(a, b):
                if (o, c) not in covered and not (0 < c < FIRST):
                    gaps.add(c)
    if gaps:
        report.append((src + 1, sorted(gaps), L[src][:60]))
    if not (FILL and gaps):
        out.extend(L[i:j]); i = j; continue
    runs = []
    for c in sorted(gaps):
        if runs and runs[-1][-1] == c - 1 and c != FIRST:
            runs[-1].append(c)
        else:
            runs.append([c])
    segs = [it for it in items if it['meta'] and it['mark'] != '<-']

    def place(new):
        """before the first segment line starting right of it, else after the last one"""
        seglike = [k for k, it in enumerate(items) if it['mark'] != '<-' and it['pos']
                   and all(t.startswith('meta.') for t in it['pos'])]
        after = [k for k in seglike if items[k]['cols'][0] > new['cols'][0]]
        k = after[0] if after else (seglike[-1] + 1 if seglike else len(items))
        items.insert(k, new)

    for run in runs:
        if run == [0]:
            cand = [it for it in segs if holds(src, [0], it['sel'])]
            if not cand:
                log.append('%d: column 0 unresolved' % (src + 1)); continue
            items.insert(0, dict(pre=TOK + ' ', mark='<-', sel=cand[0]['sel'], cols=[0], pos=cand[0]['pos'], meta=True))
            log.append('%d: add <- %s' % (src + 1, cand[0]['sel']))
            continue
        adj = [it for it in segs if (it['cols'][0] == run[-1] + 1 or it['cols'][-1] == run[0] - 1)
               and holds(src, run, it['sel'])]
        if adj:
            adj[0]['cols'] = sorted(set(adj[0]['cols']) | set(run)); adj[0]['line'] = None
            log.append('%d: extend %d-%d' % (src + 1, run[0], run[-1]))
            continue
        cand = sorted((it for it in segs if holds(src, run, it['sel'])),
                      key=lambda it: min(abs(it['cols'][0] - run[-1]), abs(it['cols'][-1] - run[0])))
        if not cand:
            log.append('%d: %d-%d unresolved' % (src + 1, run[0], run[-1])); continue
        new = dict(pre=prefix(run[0]), mark='^', sel=cand[0]['sel'], cols=run, pos=cand[0]['pos'], meta=True)
        place(new); segs.append(new)
        log.append('%d: add %d-%d %s' % (src + 1, run[0], run[-1], cand[0]['sel']))

    def render(it):
        if it.get('line'):
            return it['line']
        if it['mark'] == '<-':
            return it['pre'] + '<- ' + it['sel']
        return prefix(it['cols'][0]) + '^' * len(it['cols']) + ' ' + it['sel']
    out.extend(render(it) for it in items)
    i = j

# fixture lines without any assertion group
seen = {r[0] - 1 for r in report}
for k in range(1, len(L)):
    if A.match(L[k]) or (k + 1 < len(L) and A.match(L[k + 1])) or k in seen:
        continue
    toks = D['tokens'].get(str(k), [])
    if all(any(x.startswith('comment') for x in sc) or not L[k][a:b].strip() for a, b, sc in toks):
        continue  # comment-only line (an assertion would go inside a block comment)
    cols = sorted({c for a, b, sc in D['tokens'].get(str(k), [])
                   if not any(x.startswith('comment') for x in sc) and any(x in OBJ for x in sc)
                   for c in range(a, b) if not (0 < c < FIRST)})
    if cols:
        report.append((k + 1, cols, L[k][:60]))
report.sort()
rep = sys.stderr if FILL and not WRITE else sys.stdout
for r in report:
    print('%d %s %r' % r, file=rep)
for k, v in stacked.most_common():
    print('stacked: %s (%d chars, e.g. line %d)' % (k, v, stack_ex[k]), file=rep)
for l in log:
    print('  ' + l, file=rep)
print(tf.split('/')[-1], 'lines with gaps:', len(report), file=sys.stderr)
if FILL:
    if WRITE:
        open(tf, 'w').write('\n'.join(out))
    else:
        sys.stdout.write('\n'.join(out))
