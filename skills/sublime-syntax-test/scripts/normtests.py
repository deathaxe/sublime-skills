#!/usr/bin/env python3
"""normtests.py <testfile> [dump.json] [--segments] [--space-after-comment] [--write]

Sort, group, dedupe and merge syntax test assertions (stdout unless --write).

Groups: meta.statement (incl. negatives), meta.clause, tokens; each sorted by start column
(<- first), longer ranges first on equal start. Identical ranges are merged:
positive + negative-only selectors, and meta.statement/meta.clause chains (ordered by the
real scope stack from the dump). Requires the dump for stack-ordered merges.
--segments writes statement assertions as uniform-meta segments (rewrites every group).
--space-after-comment (alias --mysql): assertions are written `<tok> ^`
(found by its assertions, the option forces it). The comment token comes from the test file header.
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)
args = [a for a in sys.argv[1:] if not a.startswith('--')]
WRITE = '--write' in sys.argv
SEGMENTS = '--segments' in sys.argv
tf = args[0]
MYSQL = '--mysql' in sys.argv or '--space-after-comment' in sys.argv or stlib.needs_space(open(tf).read())
dump = json.load(open(args[1])) if len(args) > 1 else None
L = open(tf).read().split('\n')
TOK = stlib.comment_token(L[0])
A = re.compile(r'^(\s*' + re.escape(TOK) + r'\s*)(\^+|<-)(\s*)(.*?)\s*$')

def split_sel(sel):
    """-> (positive chain list, [negative chains])"""
    parts = re.split(r'\s+-\s+|^-\s+', ' ' + sel.strip() if sel.strip().startswith('-') else sel.strip())
    if sel.strip().startswith('-'):
        return [], [p.strip() for p in parts if p.strip()]
    return parts[0].split(), [p.strip() for p in parts[1:] if p.strip()]

def cls(sel):
    pos, negs = split_sel(sel)
    first = pos[0] if pos else (negs[0].split()[0] if negs else '')
    if first.startswith('meta.statement'): return 0
    if first.startswith('meta.clause'): return 1
    return 2

def stack_at(src_idx, col):
    if not dump: return None
    for a, b, sc in dump['tokens'].get(str(src_idx), []):
        if a <= col < b: return sc
    return None

def stack_pos(stack, token):
    for k, s in enumerate(stack):
        if s == token or s.startswith(token + '.'): return k
    return None

def is_subseq(short, long):
    it = iter(long)
    return all(any(x == y for y in it) for x in short)

def chain_matches(stack, chain):
    """True if the selector chain matches the scope stack (ordered prefix matching)"""
    k = 0
    for t in chain:
        while k < len(stack) and not (stack[k] == t or stack[k].startswith(t + '.')): k += 1
        if k == len(stack): return False
        k += 1
    return True

def merge_positive(src_idx, rng, chains):
    """merge positive chains; the result must match the scope stack at every column"""
    longest = max(chains, key=len)
    if all(is_subseq(c, longest) for c in chains):
        cand = longest
        cols = [rng[1]] if rng[0] == 'L' else range(rng[0], rng[1])
        for col in cols:
            st = stack_at(src_idx, col)
            if st is None or not chain_matches(st, cand): return None
        return cand
    if any(len(set(c)) != len(c) for c in chains): return None
    toks = []
    for c in chains:
        for t in c:
            if t not in toks: toks.append(t)
    cols = [rng[1]] if rng[0] == 'L' else range(rng[0], rng[1])
    order = None
    for col in cols:
        st = stack_at(src_idx, col)
        if st is None: return None
        pos = [stack_pos(st, t) for t in toks]
        if None in pos or len(set(pos)) != len(pos): return None
        o = [t for _, t in sorted(zip(pos, toks))]
        if order is None: order = o
        elif o != order: return None
    # each original chain must keep its internal order
    for c in chains:
        idx = [order.index(t) for t in c]
        if idx != sorted(idx): return None
    return order


def short(scope):
    p = scope.split('.')
    if p[:2] in (['meta', 'statement'], ['meta', 'clause']): return '.'.join(p[:3])
    return '.'.join(p[:2])

def neg_holds(src, cols, neg):
    for col in cols:
        st = stack_at(src, col)
        if st is None or chain_matches(st, neg.split()): return False
    return True

def between_bounds(st):
    """first and last statement scope: metas strictly between them separate nested statements"""
    idx = [k for k, x in enumerate(st) if x.startswith('meta.statement.')]
    return (idx[0], idx[-1]) if idx else (0, 0)

def signature(st, extra):
    """meta.statement/meta.clause scopes, metas between them and explicitly requested metas"""
    if not any(x.startswith(('meta.statement.', 'meta.clause.')) for x in st): return ()
    lo, hi = between_bounds(st)
    sig, seen_extra = [], set()
    for k, x in enumerate(st):
        if not x.startswith('meta.'): continue
        if x.startswith(('meta.statement.', 'meta.clause.')) or lo < k < hi:
            sig.append(x)
        elif x in extra and x not in seen_extra:
            sig.append(x); seen_extra.add(x)
    return tuple(sig)

def neg_name(scope, sig):
    n = short(scope)
    if n.startswith('meta.statement.'):
        k = sum(1 for x in sig if short(x) == n)
        return ' '.join([n] * (k + 1))
    return n

def segment_group(src, items, prefix):
    """rebuild statement/clause assertions of a group as segments of uniform meta stacks"""
    meta_items = [it for it in items if cls(it['sel']) in (0, 1)]
    if not meta_items or not dump: return items
    # token scopes combined into statement lines become token assertions again
    split_tokens = []
    for it in meta_items:
        pos, negs = split_sel(it['sel'])
        if it['rng'][0] == 'L':  # column-0 lines combine statement metas with token scopes
            st0 = stack_at(src, it['rng'][1]) or []
            lo0, hi0 = between_bounds(st0)
            def keep(t, st0=st0, lo0=lo0, hi0=hi0):
                if t.startswith(('meta.statement', 'meta.clause')): return True
                k = stack_pos(st0, t)
                return t.startswith('meta.') and k is not None and lo0 < k < hi0
        else:
            keep = lambda t: t.startswith('meta.')
        toks = [t for t in pos if not keep(t)]
        if toks:
            split_tokens.append(dict(pre=it['pre'], mark=it['mark'], sel=' '.join(toks), rng=it['rng'], n=it['n']))
            it['sel'] = ' '.join(t for t in pos if keep(t)) + ''.join(' - ' + n for n in negs)
    items = items + split_tokens
    extra = set()
    for it in meta_items:
        if it['rng'][0] == 'L': continue  # column-0 lines don't request metas
        c = it['rng'][0]
        st = stack_at(src, c) or []
        lo, hi = between_bounds(st)
        for t in split_sel(it['sel'])[0]:
            if not t.startswith('meta.') or t.startswith(('meta.statement', 'meta.clause')): continue
            k = next((k for k, x in enumerate(st) if x == t or x.startswith(t + '.')), None)
            if k is not None and lo < k < hi: continue
            extra.add(t)
    cols = sorted({c for it in meta_items if it['rng'][0] != 'L' for c in range(it['rng'][0], it['rng'][1])})
    lt = [it for it in meta_items if it['rng'][0] == 'L']
    old_negs = []  # (columns, negative chain)
    for it in meta_items:
        c = [it['rng'][1]] if it['rng'][0] == 'L' else list(range(it['rng'][0], it['rng'][1]))
        for n in split_sel(it['sel'])[1]: old_negs.append((set(c), n))
    sigs = {}
    for c in cols + [it['rng'][1] for it in lt]:
        st = stack_at(src, c)
        if st is None: return items
        sigs[c] = signature(st, extra)
    runs = []
    for c in cols:
        if runs and runs[-1][1] == c and sigs[runs[-1][0]] == sigs[c]: runs[-1][1] = c + 1
        else: runs.append([c, c + 1])
    def negatives(sig, cols_, neighbours):
        negs = []
        outside = not any(x.startswith('meta.statement.') for x in sig)
        if outside: negs.append('meta.statement')
        for nb in neighbours:
            for x in nb:
                if x in sig: continue
                if outside and not x.startswith('meta.clause.'): continue
                negs.append(neg_name(x, sig))
        for cs, n in old_negs:
            if set(cols_) <= cs: negs.append(n)
        out = []
        for n in negs:
            if n not in out and neg_holds(src, cols_, n): out.append(n)
        # drop negatives implied by a more general one (e.g. meta.clause.with by meta.clause)
        out = [n for n in out if not any(o != n and ' ' not in o and ' ' not in n and n.startswith(o + '.') for o in out)]
        return out
    new = []
    for k, (a, b) in enumerate(runs):
        sig = sigs[a]
        nbs = [sigs[runs[k - 1][0]]] if k and runs[k - 1][1] == a else []
        if k + 1 < len(runs) and runs[k + 1][0] == b: nbs.append(sigs[runs[k + 1][0]])
        negs = negatives(sig, range(a, b), nbs)
        sel = ' '.join(sig) + ''.join(' - ' + n for n in negs)
        new.append(dict(pre=prefix(a), mark='^' * (b - a), sel=sel.strip(), rng=(a, b), n=-1))
    for it in lt:
        c = it['rng'][1]; sig = sigs[c]
        negs = negatives(sig, [c], [])
        sel = ' '.join(sig) + ''.join(' - ' + n for n in negs)
        new.append(dict(pre=it['pre'], mark='<-', sel=sel.strip(), rng=it['rng'], n=-1))
    return [it for it in items if cls(it['sel']) == 2] + new

out, i, stats = [], 0, dict(groups=0, dupes=0, merged=0, reordered=0)
while i < len(L):
    if not (A.match(L[i]) and i > 0 and not A.match(L[i - 1])):
        out.append(L[i]); i += 1; continue
    j = i
    while j < len(L) and A.match(L[j]): j += 1
    group = L[i:j]; src = i - 1
    # source line index in the dump (dump lines are the file lines)
    items = []
    for n, l in enumerate(group):
        m = A.match(l)
        pre, mark, sp, sel = m.groups()
        rng = ('L', pre.index(TOK)) if mark == '<-' else (len(pre), len(pre) + len(mark))
        items.append(dict(pre=pre, mark=mark, sel=sel, rng=rng, n=n))
    stats['groups'] += 1
    if SEGMENTS:
        def prefix(col):
            base = TOK + ' ' if MYSQL and col >= len(TOK) + 1 else TOK
            return base + ' ' * (col - len(base))
        items = segment_group(src, items, prefix)
    # dedupe
    seen, uniq = set(), []
    for it in items:
        key = (it['rng'], re.sub(r'\s+', ' ', it['sel']))
        if key in seen: stats['dupes'] += 1; continue
        seen.add(key); uniq.append(it)
    items = uniq
    # merge identical ranges
    merged = []
    by_rng = {}
    for it in items: by_rng.setdefault(it['rng'], []).append(it)
    for rng, its in by_rng.items():
        meta_pos = [it for it in its if cls(it['sel']) in (0, 1) and split_sel(it['sel'])[0]]
        neg_only = [it for it in its if not split_sel(it['sel'])[0]]
        tok_pos = [it for it in its if cls(it['sel']) == 2 and split_sel(it['sel'])[0]]
        rest = []
        # statement/clause positives: merge in stack order
        if len(meta_pos) > 1 and dump:
            order = merge_positive(src, rng, [split_sel(it['sel'])[0] for it in meta_pos])
            if order:
                negs = [n for it in meta_pos for n in split_sel(it['sel'])[1]]
                base = dict(meta_pos[0]); base['sel'] = ' '.join(order) + ''.join(' - ' + n for n in negs)
                stats['merged'] += len(meta_pos) - 1
                meta_pos = [base]
        # negative-only selectors join a positive of the same class, else each other
        for ng in neg_only:
            c = cls(ng['sel'])
            target = next((t for t in (meta_pos if c in (0, 1) else tok_pos) if cls(t['sel']) == c), None)
            if target is not None:
                target['sel'] += ' ' + ng['sel'].strip(); stats['merged'] += 1
            else:
                prev = next((r for r in rest if cls(r['sel']) == c and not split_sel(r['sel'])[0]), None)
                if prev is not None: prev['sel'] += ' ' + ng['sel'].strip(); stats['merged'] += 1
                else: rest.append(ng)
        merged.extend(meta_pos + tok_pos + rest)
    if SEGMENTS:
        # combine a column-0 statement line with the token line of the same column
        for st_it in [x for x in merged if x['rng'][0] == 'L' and cls(x['sel']) == 0]:
            tk = [x for x in merged if x['rng'] == st_it['rng'] and cls(x['sel']) == 2 and split_sel(x['sel'])[0]]
            if not tk: continue
            stck = stack_at(src, st_it['rng'][1])
            if stck is None: continue
            sp, sn = split_sel(st_it['sel'])
            tp = [t for x in tk for t in split_sel(x['sel'])[0] if t not in sp]
            tn = [n for x in tk for n in split_sel(x['sel'])[1]]
            pos = [stack_pos(stck, t) for t in tp]
            if None in pos or len(set(pos)) != len(pos): continue
            tp = [t for _, t in sorted(zip(pos, tp))]
            if not chain_matches(stck, sp + tp): continue
            st_it['sel'] = ' '.join(sp + tp) + ''.join(' - ' + n for n in sn + tn)
            for x in tk: merged.remove(x)
            stats['combined'] = stats.get('combined', 0) + 1
    def key(it):
        r = it['rng']
        start = r[1] - 0.5 if r[0] == 'L' else r[0]
        length = 1 if r[0] == 'L' else r[1] - r[0]
        return (cls(it['sel']), start, -length, it['n'])
    # boundaries: a negative clause assertion right after a clause covers the rest of the line
    srcline = L[src] if src >= 0 else ''
    last = len(srcline.rstrip())
    # stop before a trailing comment
    for col in range(len(srcline)):
        st = stack_at(src, col)
        if st and any(x.startswith('comment') for x in st):
            last = len(srcline[:col].rstrip()); break
    for it in merged:
        pos, negs = split_sel(it['sel'])
        r = it['rng']
        if pos or r[0] == 'L' or len(negs) != 1 or not negs[0].startswith('meta.clause.') or ' ' in negs[0]: continue
        if r[1] - r[0] != 1 or r[1] >= last or not dump: continue
        name = negs[0]
        ok = True
        for col in range(r[0], last):
            st = stack_at(src, col)
            if st is None or any(x == name or x.startswith(name + '.') for x in st): ok = False; break
        # stop before a later clause of the same kind on this line
        if ok:
            it['rng'] = (r[0], last); stats['extended'] = stats.get('extended', 0) + 1
            it['mark'] = '^' * (last - r[0])
    merged.sort(key=key)
    if [it['n'] for it in merged] != sorted(it['n'] for it in merged): stats['reordered'] += 1
    for it in merged:
        out.append(it['pre'] + it['mark'] + ' ' + it['sel'])  # mark updated when extended
    i = j
if WRITE: open(tf, 'w').write('\n'.join(out))
else: sys.stdout.write('\n'.join(out))
print(tf.split('/')[-1], stats, file=sys.stderr)
