#!/usr/bin/env python3
"""assertfix.py <runner output> <runner Data/Packages> <real Packages dir> --to <regex> [--dry-run]
assertfix.py <package dir | test file>... [--rename OLD=NEW]... [--remove SCOPE]... [--drop SCOPE]...
             [--unmatched] [--tests GLOB] [--with DIR]... [--dry-run]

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
what needs a decision: a negative naming a parent of OLD only (`- meta.alias`), one which would
contradict a positive of its assertion, and selectors with `|`, `&` or brackets (negatives
naming a parent are counted in a NOTE, their lines are rewritten all the same). --drop SCOPE
decides the first two: the negative `- SCOPE` goes where it names a parent of OLD (but not if
it is all an assertion says) or contradicts a positive. A renamed positive tells less than
before if NEW is in use already (an alias from a name): run
mutate.py --diff REV --callers --base REV then.

--remove: a scope which is gone (a meta scope dropped): it leaves the positives, negatives
naming it go (they would hold forever), and so do assertions left saying nothing (listed).
--unmatched: the scope stays in some places only (a shorter extent, a meta kept for one kind
of construct): after the syntax change, remove it only from the positives which a dump of the
test files does not show; negatives stay. A rename keeping the scope in some places only:
--rename OLD=NEW --remove NEW --unmatched --drop PARENT (package folders only).

Segments of structure metas which a rename or removal made identical are merged, negatives
which either made redundant are dropped. Check leftovers with assertlint.py --rev REV (parents
of a removed scope may be dead now).
"""
import collections, fnmatch, itertools, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import segfix, stlib

under, structure = segfix.under, segfix.structure


def applies(positives, stack):
    """do they match a scope stack: each the beginning of a scope, in this order"""
    rest = iter(stack)
    return all(any(under(s, p) for s in rest) for p in positives)


def fitted(positives, gone, stacks):
    """without as few scopes of `gone` as needed to match all stacks, the innermost first,
    None if that is not enough"""
    cand = [i for i, p in enumerate(positives) if any(under(p, g) for g in gone)]
    for n in range(len(cand) + 1):
        for drop in itertools.combinations(cand[::-1], n):
            kept = [p for i, p in enumerate(positives) if i not in drop]
            if all(applies(kept, s) for s in stacks):
                return kept


def reduced(negatives, among=None):
    """without those another one implies; `among`: only these may go"""
    single = [n for n in negatives if ' ' not in n]
    return [n for n in negatives if ' ' in n or (among is not None and n not in among)
            or not any(o != n and under(n, o) for o in single)]


class Line:
    """an assertion line"""
    def __init__(self, match, raw):
        self.pre, self.mark, self.gap, self.sel, self.tail = match.groups()
        self.pos, self.neg = segfix.split(self.sel)
        self.raw, self.changed = raw, False

    def columns(self):
        x = len(self.pre) - len(self.pre.lstrip()) if self.mark == '<-' else len(self.pre)
        return range(x, x + (1 if self.mark == '<-' else len(self.mark)))

    def takes(self, other):
        """merge the following segment, if it says the same about the next columns"""
        scopes = self.pos + [s for n in self.neg + other.neg for s in n.split()]
        if not ((self.changed or other.changed) and self.mark[0] == other.mark[0] == '^'
                and len(self.pre) + len(self.mark) == len(other.pre) and self.pos == other.pos
                and (self.pos or sorted(self.neg) == sorted(other.neg)) and all(map(structure, scopes))):
            return False
        self.mark += other.mark
        both = self.neg + [n for n in other.neg if n not in self.neg]
        self.neg = reduced(both, set(both) - (set(self.neg) & set(other.neg)))
        self.changed = True
        return True

    def __str__(self):
        return self.pre + self.mark + self.gap + segfix.join(self.pos, self.neg) + self.tail if self.changed else self.raw


def edit(argv):
    valued = ('--rename', '--drop', '--remove', '--tests', '--with')
    values = lambda k: [argv[i + 1] for i, a in enumerate(argv) if a == k]
    dry, unmatched = '--dry-run' in argv, '--unmatched' in argv
    pairs = [p.split('=') for p in values('--rename')]
    if not all(len(p) == 2 and all(p) for p in pairs):
        sys.exit('--rename OLD=NEW')
    drop, gone = set(values('--drop')), values('--remove')
    if unmatched and not gone:
        sys.exit('--unmatched needs --remove SCOPE')
    glob = (values('--tests') or ['*'])[0]
    files = []  # (package folder or None, test file)
    for x in (a for i, a in enumerate(argv) if not a.startswith('--') and not (i and argv[i - 1] in valued)):
        if os.path.isdir(x):
            files += [(os.path.abspath(x), os.path.join(x, t)) for t in stlib.test_files(x)
                      if fnmatch.fnmatch(os.path.basename(t), glob)]
        elif unmatched:
            sys.exit('--unmatched takes package folders')
        else:
            files.append((None, x))
    new = lambda s: next((b + s[len(a):] for a, b in pairs if under(s, a)), s)
    parents = {'.'.join(a.split('.')[:k]) for a, _ in pairs for k in range(2, a.count('.') + 1)}
    removed = lambda s: any(under(s, g) for g in gone)
    hit = lambda s: s in parents or any(under(s, a) for a, _ in pairs) or removed(s) or removed(new(s))

    texts, dumps, dumpers = {}, {}, {}
    for pkg, f in files:
        with open(f, encoding='utf-8', newline='') as fh:
            text = fh.read()
        if not any(map(hit, re.findall(r'[\w.+-]+', text))):
            continue
        texts[f] = text
        if unmatched:
            if pkg not in dumpers:
                withs = stlib.auto_withs(pkg, values('--with'), argv)
                dumpers[pkg] = stlib.Dumper('assertfix', pkg, withs + [pkg])
            dumps[f] = dumpers[pkg].submit(stlib.header_syntax(text), text, stlib.needs_space(text),
                                           ext=os.path.splitext(f)[1], newline=True)

    inv, stat, skipped, deleted, above = collections.Counter(), collections.Counter(), [], [], {}
    for f, text in texts.items():
        try:
            tokens = dumps[f].result()['tokens'] if unmatched else {}
        except RuntimeError as e:
            sys.exit('%s: FAILED, nothing written: %s' % (f, e))
        L = text.split('\n')
        A = re.compile(r'^(\s*' + re.escape(stlib.comment_token(L[0])) + r'\s*)(\^+|<-)(\s*)(\S.*?)(\s*(?:\*/)?\s*)$')
        out, code = L[:1], 0
        for n, raw in enumerate(L[1:], 1):
            m = A.match(raw)
            if not m:
                out.append(raw)
                code = n
                continue
            l = Line(m, raw)
            if not any(map(hit, re.findall(r'[\w.+-]+', l.sel))):
                out.append(l)
                continue
            if re.search(r'[|&,()]', l.sel):
                skipped.append((f, n + 1, raw.strip()))
                out.append(l)
                continue
            for y in {y for x in l.neg if x not in drop for y in x.split() if y in parents}:
                above.setdefault(y, []).append((f, n + 1))
            for y in l.pos + ['- ' + y for x in l.neg for y in x.split()]:
                t = new(y.replace('- ', ''))
                if t != y.replace('- ', ''):
                    inv[y, t] += 1
            p2 = [new(x) for x in l.pos]
            n2 = list(dict.fromkeys(' '.join(map(new, x.split())) for x in l.neg))
            if unmatched:
                cols = {c: sc for x, y, sc in tokens.get(str(code), []) for c in range(x, y)}
                stacks = [cols[c] for c in l.columns() if c in cols]
                fit = fitted(p2, gone, stacks)
                if not stacks:
                    stat['assertions on lines without a dump, not checked'] += 1
                elif fit is None:
                    stat['assertions the syntax does not satisfy otherwise'] += 1
                else:
                    inv.update((x, '(removed)') for x in (collections.Counter(p2) - collections.Counter(fit)).elements())
                    p2 = fit
            elif gone:
                inv.update((x, '(removed)') for x in p2 if removed(x))
                inv.update(('- ' + x, '(removed)') for x in n2 if any(map(removed, x.split())))
                p2 = [x for x in p2 if not removed(x)]
                n2 = [x for x in n2 if not any(map(removed, x.split()))]
            # dropped where they are in the way: above a renamed scope, or above a positive now
            contrary = [x for x in n2 if any(under(y, x) for y in p2)]
            spare = [x for x in n2 if x in drop and (x in parents or x in contrary)]
            if p2 or len(spare) < len(n2):
                inv.update(('- ' + x, '(dropped)') for x in spare)
                n2 = [x for x in n2 if x not in spare]
            if any(x in n2 for x in contrary):
                skipped.append((f, n + 1, 'contradiction: ' + raw.strip()))
                out.append(l)
                continue
            n2 = reduced(n2, set(n2) - set(l.neg))  # implied since the rename
            if not p2 and not n2:
                deleted.append((f, n + 1, raw.strip()))
                continue
            l.changed = segfix.join(p2, n2) != l.sel
            l.pos, l.neg = p2, n2
            stat['assertions changed'] += l.changed
            out.append(l)
        merged = out[:1]
        for l in out[1:]:
            if isinstance(l, Line) and isinstance(merged[-1], Line) and merged[-1].takes(l):
                stat['segments merged'] += 1
            else:
                merged.append(l)
        result = '\n'.join(map(str, merged))
        if result != text:
            stat['files'] += 1
            if not dry:
                with open(f, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(result)
    for (a, b), v in sorted(inv.items()):
        print('%5d %s -> %s' % (v, a, b))
    for y, at in sorted(above.items()):
        print('NOTE - %s stays in %d assertions and does not cover the new name, e.g. %s:%d (--drop %s removes it)'
              % ((y, len(at)) + at[0] + (y,)))
    for x in deleted:
        print('DELETED %s:%d %s' % x)
    for x in skipped:
        print('SKIP %s:%d %s' % x)
    print(', '.join(['assertions changed %d' % stat.pop('assertions changed', 0)]
                    + ['%s %d' % i for i in stat.items()] + ['deleted %d' % len(deleted), 'skipped %d' % len(skipped)])
          + (' (dry run)' if dry else ''))


def main():
    stlib.usage(__doc__, 2)
    argv = sys.argv[1:]
    if '--rename' in argv or '--remove' in argv:
        edit(argv)
        return
    if len(argv) < 5 or '--to' not in argv:
        sys.exit('see --help')
    to = re.compile(argv[argv.index('--to') + 1])
    dry = '--dry-run' in argv
    out, rp, real = [a for k, a in enumerate(argv) if not a.startswith('--') and argv[k - 1] != '--to'][:3]
    blocks = re.findall(r'^(\S+?):(\d+):(\d+)\nerror: scope does not match\n *\d+ \| (.*)\n *(\d+) \| .*\n.*\nactual:\n((?:\s+\|.*\n)+)',
                        open(out, encoding='utf-8').read(), re.M)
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
        with open(f, encoding='utf-8', newline='') as fh:
            L = fh.read().split('\n')
        for n, vs in e.items():
            cr = '\r' if L[n - 1].endswith('\r') else ''
            m = A.match(L[n - 1].rstrip('\r'))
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
            L[n - 1] = m.group(1) + ' '.join(toks) + (' - ' + neg if neg else '') + (m.group(3) or '') + cr
        if not dry:
            with open(f, 'w', encoding='utf-8', newline='') as fh:
                fh.write('\n'.join(L))
    if dry:
        for k, v in sorted(inv.items()):
            print('%5d %-20s %s' % (v, k[0], k[1]))
    for s in skipped:
        print('SKIP', *s)
    print('failures %d, files %d, skipped %d%s' % (len(blocks), len(edits), len(skipped), ' (dry run)' if dry else ''))


if __name__ == '__main__':
    main()
