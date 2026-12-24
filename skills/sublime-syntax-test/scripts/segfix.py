#!/usr/bin/env python3
"""segfix.py <package_dir> [--rev REV] [--tests GLOB] [--write] [--show N] [--with DIR]...

Structure segments of new fixtures: finds the code lines added since REV (default HEAD) whose
structure metas are not asserted completely, in all changed test files. Structure is every
`meta.*` scope (statements, clauses, groups, function calls, strings, interpolations, embedded
code, tags, ...) but those of single tokens (names, aliases, numbers, paths, `set`, `mapping`, ...).

Without --write it lists these lines with the metas missing, exit 1 if there are any.
--write gives them one segment per run of columns with the same metas, negatives for those of
the neighbours, and takes structure metas out of the token assertions; other lines, old
fixtures and hand-made negatives stay. --show N prints up to N of the new groups.

The metas come from a dump of the current syntax: write the intent assertions first (red), use
this to complete them, review the result, then run the tests. Lines whose assertions use
`|`, `&` or brackets, and test files with an end comment token are skipped and counted.
"""
import collections, fnmatch, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mkfix, stlib

TOKEN = re.compile(r'^meta\.(?:[\w-]+-name|alias|number|filepath|json-accessor|set|generic|mapping|label)(?:\.|$)')
FAMILY = re.compile(r'^meta\.(?:string|interpolation|embedded|tag)(?=\.|$)')  # one negative for all kinds


def structure(scope):
    return scope.startswith('meta.') and not TOKEN.match(scope)


def base(scope):
    """the negative for a meta: without the suffix of the syntax"""
    m = FAMILY.match(scope)
    return m[0] if m else re.sub(r'\.[\w-]+$', '', scope)


def under(scope, prefix):
    return scope == prefix or scope.startswith(prefix + '.')


def has(stack, prefix):
    return any(under(s, prefix) for s in stack)


def implied(negative, negatives):
    return any(under(negative, n) for n in negatives)


def split(selector):
    """([positives], [negatives])"""
    pos, *neg = [x.strip() for x in (' ' + selector).split(' - ')]
    return pos.split(), neg


def join(pos, neg):
    return (' '.join(pos) + ''.join(' - ' + n for n in neg)).strip()


class Assertions:
    """(range, selector) of the assertion lines of a test file"""
    def __init__(self, text):
        self.token, self.space = stlib.comment_token(text), stlib.needs_space(text)
        self.line = re.compile(r'^\s*' + re.escape(self.token) + r'\s*(\^+|<-)\s*(.*?)\s*$')
        self.first = len(self.token) + self.space  # the first column carets can reach

    def parse(self, l):
        m = self.line.match(l)
        x = 0 if m[1] == '<-' else l.index('^')
        return x, x + (1 if m[1] == '<-' else len(m[1])), m[2]


def runs_of(src, cols):
    """[start, end, metas, negatives] of the columns with the same structure metas"""
    st = lambda c: tuple(s for s in cols.get(c, ()) if structure(s))
    out = []
    for c in range(0 if st(0) else len(src) - len(src.lstrip()), len(src.rstrip())):
        if out and out[-1][2] == st(c):
            out[-1][1] = c + 1
        else:
            out.append([c, c + 1, st(c), []])
    return out


def missing(runs, old, A):
    """structure metas of the runs no assertion mentions"""
    out = []
    for x, y, metas, _ in runs:
        for c in range(x, y):
            if 0 < c < A.first:
                continue
            said = [p for a, b, sel in old if a <= c < b for p in split(sel)[0]]
            for s in metas:
                if not any(under(s, p) and p != 'meta' for p in said) and s not in out:
                    out.append(s)
    return out


def add_negatives(runs, statements):
    for k, (_, _, metas, neg) in enumerate(runs):
        beside = [runs[q][2] for q in (k - 1, k + 1) if 0 <= q < len(runs)]
        cand = [base(t) for r in beside for t in r]
        if statements and not has(metas, 'meta.statement'):
            cand.insert(0, 'meta.statement')
        for n in sorted(set(cand), key=lambda n: (n.count('.'), not n.startswith('meta.statement'), cand.index(n))):
            if not has(metas, n) and not implied(n, neg):
                neg.append(n)
        for r in beside:  # stacked metas: `- meta.group meta.group` beside a nested group
            for t, u in zip(r, r[1:]):
                if t == u and metas.count(t) == 1:
                    b = base(t)
                    b = t if sum(under(z, b) for z in metas) > 1 else b
                    if b + ' ' + b not in neg:
                        neg.append(b + ' ' + b)


def ordered(selector, stack):
    """positives in the order of the scope stack"""
    rest, neg = split(selector)
    out = []
    for z in stack:
        t = next((t for t in rest if under(z, t)), None)
        if t:
            rest.remove(t)
            out.append(t)
    return join(out + rest, neg)


def rebuild(src, spans, old, A, runs, statements):
    """the assertion lines of a code line with complete segments, None if not possible"""
    cols = {c: s for x, y, s in spans for c in range(x, min(y, len(src)))}
    add_negatives(runs, statements)
    toks, col0 = [], None
    for x, y, sel in old:
        if re.search(r'[|&,()]', sel) or x >= len(src.rstrip()):
            return None
        pos, neg = split(sel)
        for n in neg:
            if n.startswith('meta') and not TOKEN.match(n):
                for r in runs:
                    if r[0] < y and x < r[1] and not has(r[2], n) and not implied(n, r[3]):
                        r[3].append(n)
        sel = join([p for p in pos if not structure(p)], [n for n in neg if not n.startswith('meta') or TOKEN.match(n)])
        if (x, y) == (0, 1):
            col0 = sel
        elif sel:
            toks.append((x, y, sel))
    same = collections.defaultdict(list)
    for x, y, sel in toks:
        same[x, y].append(sel)
    toks = [(x, y, ordered(mkfix.merge_sel(sels), cols.get(x, ()))) for (x, y), sels in same.items()]
    segs = [(x, y, join(metas, neg)) for x, y, metas, neg in runs]
    first_sel, all_toks = segs[0][2], list(toks)
    for k, (x, y, sel) in enumerate(segs):  # tokens as long as a segment share its line
        mine = [t for t in toks if t[:2] == (max(x, A.first), y)]
        if mine:
            toks = [t for t in toks if t not in mine]
            segs[k] = x, y, ordered(mkfix.merge_sel([sel] + [t[2] for t in mine]), cols.get(x, ()))
    if runs[0][0] == 0:
        end = next((y for x, y, _ in spans if x == 0), 1)
        if not col0 and end > A.first:  # the token at the line start is asserted from column 0
            col0 = next((s for x, y, s in all_toks if x <= A.first and y >= min(end, len(src[:end].rstrip()))), '')
        (p, n), (q, m) = split(first_sel), split(col0 or '')
        col0 = ordered(join(p + q, n + m), cols.get(0, ()))
    return mkfix.assertions(src, col0, segs, toks, A.token, A.space)


def fixtures(text, A):
    """{(code line, its assertion lines)}"""
    out, code, group = set(), None, []
    for l in text.split('\n') + ['']:
        if A.line.match(l):
            group.append(l)
        else:
            out.add((code, tuple(group)))
            code, group = l, []
    return out


def complete(text, tokens, new, statements, before=''):
    """(new text, [(line number, code, metas missing, new assertions)], Counter)"""
    A, L = Assertions(text), text.split('\n')
    known = fixtures(before, A)  # moved ones, or taken for new by the diff
    out, found, stat, i = L[:1], [], collections.Counter(), 1
    while i < len(L):
        j = i + 1
        while j < len(L) and A.line.match(L[j]):
            j += 1
        src, old = L[i], L[i + 1:j]
        spans = tokens.get(str(i))
        comment = src.startswith(A.token) or not src.strip()
        if comment or not spans or not (new & set(range(i + 1, j + 1))) or (src, tuple(old)) in known:
            out += L[i:j]
            i = j
            continue
        cols = {c: s for x, y, s in spans for c in range(x, min(y, len(src)))}
        last = cols.get(len(src.rstrip()) - 1, ())
        within = has(last, 'string') or has(last, 'comment.block')
        parsed, runs = [A.parse(l) for l in old], runs_of(src, cols)
        if not old and within and not any('.end.' in s for s in last):
            stat['lines within strings'] += 1  # assertions would become part of them
        elif missing(runs, parsed, A):
            gone, got = missing(runs, parsed, A), rebuild(src, spans, parsed, A, runs, statements)
            if got is None:
                stat['skipped'] += 1
            else:
                found.append((i + 1, src, gone, got))
                old = got
        out += [src] + old
        i = j
    return '\n'.join(out), found, stat


def main():
    stlib.usage(__doc__)
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
    valued = ('--rev', '--tests', '--show', '--with')
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and not (i and a[i - 1] in valued)][0])
    rev, glob, show = opt('--rev', 'HEAD'), opt('--tests', '*'), int(opt('--show', 0))
    dumper, work = None, []
    for t in stlib.test_files(pkg):
        new = stlib.added_lines(pkg, rev, t) if fnmatch.fnmatch(os.path.basename(t), glob) else ()
        if not new:
            continue
        text = open(os.path.join(pkg, t), encoding='utf-8').read()
        if re.search(r'SYNTAX TEST[^"]*"[^"]*"\s*\S', text.split('\n', 1)[0]):
            print('%s: skipped, end comment tokens are not supported' % t)
            continue
        dumper = dumper or stlib.Dumper('segfix', pkg, stlib.auto_withs(pkg, withs, a) + [pkg])
        work.append((t, new, text, dumper.submit(
            stlib.header_syntax(text), text, stlib.needs_space(text), ext=os.path.splitext(t)[1])))
    total = failed = 0
    for t, new, text, future in work:
        try:
            tokens = future.result()['tokens']
        except RuntimeError as e:
            print('%s: FAILED, not checked: %s' % (t, e))
            failed += 1
            continue
        statements = any(has(s, 'meta.statement') for row in tokens.values() for _, _, s in row)
        before = stlib.git(pkg, 'show', '%s:./%s' % (rev, t), check=False)
        result, found, stat = complete(text, tokens, new, statements, before)
        total += len(found)
        for n, src, gone, got in found if '--write' not in a else ():
            print('%s:%d: %s | not asserted: %s' % (t, n, src.strip()[:60], ' '.join(gone)))
        for n, src, gone, got in found[:show]:
            print('\n'.join([src] + got) + '\n')
        if found and '--write' in a:
            open(os.path.join(pkg, t), 'w', encoding='utf-8', newline='\n').write(result)
        if found or stat:
            print('%s: %s' % (t, ', '.join(['%d lines %s' % (len(found), 'completed' if '--write' in a else 'incomplete')]
                                           + ['%d %s' % (v, k) for k, v in stat.items()])))
    if not total and not failed:
        print('structure of all new fixtures asserted')
    sys.exit(2 if failed else 1 if total and '--write' not in a else 0)


if __name__ == '__main__':
    main()
