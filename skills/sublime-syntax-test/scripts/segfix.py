#!/usr/bin/env python3
"""segfix.py <package_dir> [--rev REV | --all] [--tests GLOB] [--write] [--show N] [--with DIR]...

Structure segments of fixtures: finds the code lines added since REV (default HEAD) whose
structure metas are not asserted by complete segments, in all changed test files; --all: every
code line of all test files which assert scopes. Complete is one assertion per run of columns
with the same metas, naming all of them and no token scope (`<-` lines may name both).
Structure is every `meta.*` scope (statements, clauses, groups, function calls, strings,
interpolations, embedded code, tags, brackets, sets, mappings, ...) but those of single tokens
(names, aliases, numbers, ...).

Without --write it lists these lines with the reason, exit 1 if there are any. A line which was
incomplete for the same reason at REV already (old fixtures, old syntaxes) is only counted.
--write gives them one segment per run of columns with the same metas, negatives for those of
the neighbours, and takes structure metas out of the token assertions; other lines, old
fixtures and hand-made negatives stay. --show N prints up to N of the new groups.

The metas come from a dump of the current syntax: write the intent assertions first (red), use
this to complete them, review the result, then run the tests. Skipped and counted are lines
whose assertions use `|`, `&` or brackets or contradict the dump, test files with an end
comment token and, by --all, lines without assertions directly above another code line: lines
in between may change what the fixture tests (a call ending at them).
"""
import collections, fnmatch, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mkfix, stlib

TOKEN = re.compile(r'^meta\.(?:[\w-]+-name|alias|number|filepath|json-accessor|generic|label)(?:\.|$)')
FAMILY = re.compile(r'^meta\.(?:string|interpolation|embedded|tag)(?=\.|$)')  # one negative for all kinds


def structure(scope):
    return re.match(r'meta(\.|$)', scope) is not None and not TOKEN.match(scope)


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


def structural(negative):
    return all(structure(n) for n in negative.split())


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
        m = self.line.match(l)  # `<-` asserts the column of the comment token
        if m[1] == '<-':
            x = len(l) - len(l.lstrip())
            return x, x + 1, m[2]
        x = l.index('^')  # (`--^` instead of `-- ^`: the first column is lost)
        return max(x, self.first), max(x + len(m[1]), self.first + 1), m[2]


def runs_of(src, cols, old=()):
    """[start, end, metas, negatives] of the columns with the same structure metas"""
    st = lambda c: tuple(s for s in cols.get(c, ()) if structure(s))
    indent = len(src) - len(src.lstrip())
    said = any(x < indent and any(map(structural, split(sel)[1])) for x, _, sel in old)
    out = []
    for c in range(0 if st(0) or said else indent, len(src.rstrip())):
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


def scattered(runs, old, A):
    """assertions of structure metas other than a segment naming all of its metas, and nothing else"""
    spans = {(max(x, A.first), y): metas for x, y, metas, _ in runs}
    end, out = max((y for _, y, _, _ in runs), default=0), set()
    for x, y, sel in old:
        if 0 < x < A.first:  # an indented `<-`
            continue
        pos, neg = split(sel)
        said = [p for p in pos if structure(p)]
        if x and (said or any(map(structural, neg))) and not all(map(structural, pos + neg)):
            out.add('mixed with tokens')
        elif said and x < end:  # (the newline is not part of the dump)
            metas = spans.get((x, min(y, end)), ()) if x else runs[0][2] if runs[0][0] == 0 else ()
            if len(said) != len(metas) or not all(under(m, p) for m, p in zip(metas, said)):
                out.add('not a segment')
    return sorted(out)


def contradicted(old, cols):
    """assertions the dump disagrees with: it has an assertion line below every code line"""
    return any(not has(cols[c], p) and not p.startswith('source.') for x, y, sel in old if not re.search(r'[|&,()]', sel)
               for p in split(sel)[0] for c in range(x, y) if c in cols)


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
    toks, extra, col0, end, kept, late = [], [], None, len(src.rstrip()), [], {}
    for x, y, sel in old:
        if 0 < x < A.first:  # an indented `<-`
            kept.append(' ' * x + A.token + ' <- ' + sel)
            continue
        if re.search(r'[|&,()]', sel):
            return None
        pos, neg = split(sel)
        sel = join([p for p in pos if structure(p)], [n for n in neg if structural(n)])
        if y > end and sel:  # the newline, not part of the dump
            late.setdefault((max(x, end), y), []).append(sel)
        for n in filter(structural, neg):
            for r in runs:
                if not (r[0] < y and x < r[1]) or has(r[2], n) or implied(n, r[3]):
                    continue
                if any(has(cols.get(c, ()), n) for c in range(r[0], r[1])):  # `- meta` beside names
                    extra.append((max(x, r[0]), min(y, r[1]), '- ' + n))
                else:
                    r[3] = [o for o in r[3] if not under(o, n)] + [n]
        sel = join([p for p in pos if not structure(p)], [n for n in neg if not structural(n)])
        if (x, y) == (0, 1):
            col0 = sel
        elif sel:
            toks.append((x, y, sel))
    same = collections.defaultdict(list)
    for x, y, sel in toks:
        same[x, y].append(sel)
    toks = [(x, y, ordered(mkfix.merge_sel(sels), cols.get(x, ()))) for (x, y), sels in same.items()]
    for (x, y), sels in sorted(late.items()):
        pos, neg = split(ordered(mkfix.merge_sel(sels), cols.get(end - 1, ())))
        pos, neg = list(dict.fromkeys(pos)), [n for n in neg if not implied(n, [o for o in neg if o != n])]
        last = runs[-1]
        if x == last[1] and tuple(pos) == last[2] and not any(has(last[2], n) for n in neg):
            last[1], last[3] = y, last[3] + [n for n in neg if not implied(n, last[3])]
        else:
            extra.append((x, y, join(pos, neg)))
    segs = [(x, y, join(metas, neg)) for x, y, metas, neg in runs]
    first_sel, all_toks = segs[0][2], toks
    if runs[0][0] == 0:
        end = next((y for x, y, _ in spans if x == 0), 1)
        if not col0 and end > A.first:  # the token at the line start is asserted from column 0
            col0 = next((s for x, y, s in all_toks if x <= A.first and y >= min(end, len(src[:end].rstrip()))), '')
        (p, n), (q, m) = split(first_sel), split(col0 or '')
        col0 = ordered(join(p + q, n + m), cols.get(0, ()))
    return mkfix.assertions(src, col0, segs + extra, toks, A.token, A.space) + kept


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


def complete(text, tokens, new, statements, before='', everything=False):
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
        if comment or not spans or not (everything or new & set(range(i + 1, j + 1))) or (src, tuple(old)) in known:
            out += L[i:j]
            i = j
            continue
        cols = {c: s for x, y, s in spans for c in range(x, min(y, len(src)))}
        last = cols.get(len(src.rstrip()) - 1, ())
        within = has(last, 'string') or has(last, 'comment.block')
        parsed = [A.parse(l) for l in old]
        runs = runs_of(src, cols, parsed)
        if all(has(s, 'comment') for x, y, s in spans if src[x:y].strip()) and (
                'mixed with tokens' not in scattered(runs, parsed, A)):
            out += L[i:j]  # nothing but a comment
            i = j
            continue
        gone = missing(runs, parsed, A)
        wrong = ['not asserted: ' + ' '.join(gone)] * bool(gone) + scattered(runs, parsed, A)
        if not old and within and not any('.end.' in s for s in last):
            stat['lines within strings'] += 1  # assertions would become part of them
        elif everything and not old and j < len(L) and L[j].strip() and not L[j].startswith(A.token):
            stat['without assertions above code'] += 1  # assertion lines in between may change it
        elif contradicted(parsed, cols):
            stat['contradicting the dump'] += 1
        elif wrong:
            got = rebuild(src, spans, parsed, A, runs, statements)
            if got is None:
                stat['skipped'] += 1
            else:
                found.append((i + 1, src, wrong, got))
                old = got
        out += [src] + old
        i = j
    return '\n'.join(out), found, stat


def statements_of(tokens):
    return any(has(s, 'meta.statement') for row in tokens.values() for _, _, s in row)


def known_before(pkg, rev, work, withs):
    """{test file: Counter of (code line, reasons) incomplete at REV already}"""
    name = os.path.basename(pkg)
    old = stlib.export_rev(pkg, rev, os.path.join(stlib.auto_runner('segfix-src', pkg), name))
    dumper, jobs = stlib.Dumper('segfix-old', pkg, withs + [old]), []
    for t, text in work:
        syn = stlib.header_syntax(text)
        if text and not stlib.missing_in(old, name, syn):
            jobs.append((t, text, dumper.submit(syn, text, stlib.needs_space(text), ext=os.path.splitext(t)[1])))
    out = {}
    for t, text, future in jobs:
        try:
            tokens = future.result()['tokens']
        except RuntimeError as e:
            print('%s: not compared with %s, all lines count as new: %s' % (t, rev, e))
            continue
        found = complete(text, tokens, set(), statements_of(tokens), everything=True)[1]
        out[t] = collections.Counter((src, tuple(wrong)) for _, src, wrong, _ in found)
    return out


def main():
    stlib.usage(__doc__)
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
    valued = ('--rev', '--tests', '--show', '--with')
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and not (i and a[i - 1] in valued)][0])
    rev, glob, show = opt('--rev', 'HEAD'), opt('--tests', '*'), int(opt('--show', 0))
    everything, dumper, work = '--all' in a, None, []
    for t in stlib.test_files(pkg):
        if not fnmatch.fnmatch(os.path.basename(t), glob):
            continue
        new = () if everything else stlib.added_lines(pkg, rev, t)
        if not new and not everything:
            continue
        text = open(os.path.join(pkg, t), encoding='utf-8').read()
        if everything and not any(map(Assertions(text).line.match, text.split('\n')[1:])):
            continue  # tests of symbols or indentation
        if re.search(r'SYNTAX TEST[^"]*"[^"]*"\s*\S', text.split('\n', 1)[0]):
            print('%s: skipped, end comment tokens are not supported' % t)
            continue
        dumper = dumper or stlib.Dumper('segfix', pkg, stlib.auto_withs(pkg, withs, a) + [pkg])
        work.append((t, new, text, dumper.submit(
            stlib.header_syntax(text), text, stlib.needs_space(text), ext=os.path.splitext(t)[1])))
    total = failed = 0
    results = []
    for t, new, text, future in work:
        try:
            tokens = future.result()['tokens']
        except RuntimeError as e:
            print('%s: FAILED, not checked: %s' % (t, e))
            failed += 1
            continue
        before = '' if everything else stlib.git(pkg, 'show', '%s:./%s' % (rev, t), check=False)
        results.append((t, before) + complete(text, tokens, new, statements_of(tokens), before, everything))
    earlier = {}
    if '--write' not in a and not everything and any(found for _, _, _, found, _ in results):
        earlier = known_before(pkg, rev, [(t, before) for t, before, _, found, _ in results if found],
                               stlib.auto_withs(pkg, withs, a))
    for t, before, result, found, stat in results:
        old, new = earlier.get(t, collections.Counter()), []
        for n, src, gone, got in found:
            if old[src, tuple(gone)] > 0:
                old[src, tuple(gone)] -= 1
                stat['incomplete at %s, too' % rev] += 1
            else:
                new.append((n, src, gone, got))
        total += len(new)
        for n, src, gone, got in new if '--write' not in a else ():
            print('%s:%d: %s | %s' % (t, n, src.strip()[:60], '; '.join(gone)))
        for n, src, gone, got in new[:show]:
            print('\n'.join([src] + got) + '\n')
        if found and '--write' in a:
            open(os.path.join(pkg, t), 'w', encoding='utf-8', newline='\n').write(result)
        if found or stat:
            print('%s: %s' % (t, ', '.join(['%d lines %s' % (len(new), 'completed' if '--write' in a else 'incomplete')]
                                           + ['%d %s' % (v, k) for k, v in stat.items()])))
    if not total and not failed:
        print('structure of all new fixtures asserted')
    sys.exit(2 if failed else 1 if total and '--write' not in a else 0)


if __name__ == '__main__':
    main()
