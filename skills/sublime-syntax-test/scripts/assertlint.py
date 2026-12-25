#!/usr/bin/env python3
"""assertlint.py <package_dir> [--rev REV] [--only KIND] [--tests GLOB] [--max N] [--write]
              [--with DIR]...

Assertions which can't fail or are no assertions, in all test files of a package, without
running the tests:

  comment token   `--^` in a file writing `-- ^` (MySQL): the syntax takes the line for code,
                  which changes what the lines below test
  dead negative   `- meta.x` naming a scope none of the package's syntaxes (or those they
                  embed) has: true whatever the syntax does, so it is no guard against the scope
                  coming back either. A typo (name the scope to be kept away), or left over by
                  a rename (assertfix.py --rename): remove it
  contradiction   a negative covering a positive of the same assertion never holds
  redundant       a negative implied by another one of the same assertion

With --rev only what the changes since then caused: dead negatives anywhere which were alive at
REV, the other kinds on added or changed lines. --write removes dead and redundant negatives,
and assertions saying nothing else, and gives comment tokens their blank. --only: one kind
(`dead`, `redundant`, ...). --max: lines per kind and file (default 5).
Exit 1 if there is anything.
"""
import collections, fnmatch, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib

SCOPE = re.compile(r'^(\s*)(?:- )?(?:scope|meta_scope|meta_content_scope|embed_scope|\d+):\s*(.*?)(?:\s+#.*)?$')


def scopes_of(text):
    """all scope names a syntax file assigns"""
    res, block = set(), None
    for l in text.split('\n'):
        ind = len(l) - len(l.lstrip())
        if block is not None and l.strip() and ind > block:  # a value over several lines
            res.update(l.split())
            continue
        m, block = SCOPE.match(l), None
        if m and re.fullmatch(r'[|>][+-]?', m[2]):
            block = ind
        elif m:
            res.update(m[2].strip('\'"').split())
    return res


def syntaxes(folder):
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != '.git']
        for f in files:
            if f.endswith('.sublime-syntax'):
                yield open(os.path.join(root, f), encoding='utf-8').read()


def defined(folders):
    """every scope and its prefixes: what a selector may name"""
    res = set()
    for folder in folders:
        for text in syntaxes(folder):
            for s in scopes_of(text):
                parts = s.split('.')
                res.update('.'.join(parts[:k]) for k in range(1, len(parts) + 1))
    return res


def split(sel):
    """([positive scopes], [negatives])"""
    pos, *neg = [x.strip() for x in (' ' + sel).split(' - ')]
    return pos.split(), neg


covers = lambda a, b: a == b or b.startswith(a + '.')


def lint(text, known, was=None):
    """[(kind, line number, what)]; `was`: the scopes known before"""
    L, out = text.split('\n'), []
    tok = stlib.comment_token(L[0])
    line = re.compile(r'^\s*' + re.escape(tok) + r'(\s*)(?:\^+|<-)\s*(.*?)\s*$')
    space = stlib.needs_space(text)
    for n, l in enumerate(L[1:], 2):
        m = line.match(l)
        if not m:
            continue
        if space and not m[1]:
            out.append(('comment token', n, l.strip()))
        if re.search(r'[|&,()]', m[2]):
            continue
        pos, neg = split(m[2])
        for s in neg:
            for a in s.split():
                if a not in known and (was is None or a in was):
                    out.append(('dead negative', n, '- ' + a))
        for i, s in enumerate(neg):
            if ' ' in s:
                continue
            if any(covers(s, p) for p in pos):
                out.append(('contradiction', n, '%s - %s' % (' '.join(pos), s)))
            elif any(covers(o, s) and (o != s or k < i) for k, o in enumerate(neg) if k != i and ' ' not in o):
                out.append(('redundant', n, '- ' + s))
    return out


def cleaned(text, found):
    """the text without the dead and redundant negatives of `found`, and the lines it lost"""
    L, tok, lost = text.split('\n'), stlib.comment_token(text.split('\n', 1)[0]), []
    for n in {n for _, n, _ in found}:
        l = L[n - 1]
        head, sel, tail = re.match(r'^(\s*' + re.escape(tok) + r'\s*(?:\^+|<-)\s*)(.*?)(\s*)$', l).groups()
        kinds = [(k, w) for k, m, w in found if m == n]
        gone = [w[2:] for k, w in kinds if k == 'dead negative']
        spare = [w[2:] for k, w in kinds if k == 'redundant']
        pos, neg = split(sel)
        keep = []
        for x in neg:
            if any(a in gone for a in x.split()):
                continue
            if x in spare:
                spare.remove(x)
                continue
            keep.append(x)
        if not pos and not keep:
            L[n - 1] = None
            lost.append((n, l.strip()))
            continue
        if (pos, keep) != (split(sel)[0], neg):
            L[n - 1] = head + ' - '.join([' '.join(pos)] + keep).strip() + tail
        if any(k == 'comment token' for k, _ in kinds):  # the blank takes the place of a caret
            L[n - 1] = L[n - 1].replace(tok + '^', tok + ' ', 1)
    return '\n'.join(l for l in L if l is not None), lost


def main():
    stlib.usage(__doc__)
    a = sys.argv[1:]
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--')
                           and not (i and a[i - 1] in ('--rev', '--only', '--tests', '--max', '--with'))][0])
    embedded = stlib.auto_withs(pkg, withs, a)
    known, was = defined([pkg] + embedded), None
    if opt('--rev'):
        old = stlib.export_rev(pkg, opt('--rev'), os.path.join(stlib.auto_runner('lint-src', pkg), os.path.basename(pkg)))
        was = defined([old] + embedded)
    total, limit, write = 0, int(opt('--max', 5)), '--write' in a
    for t in stlib.test_files(pkg):
        if not fnmatch.fnmatch(os.path.basename(t), opt('--tests', '*')):
            continue
        kinds, path = collections.defaultdict(list), os.path.join(pkg, t)
        text = open(path, encoding='utf-8').read()
        new = stlib.added_lines(pkg, opt('--rev'), t) if was is not None else None
        for kind, n, what in lint(text, known, was):
            if kind.startswith(opt('--only', '')) and (new is None or kind == 'dead negative' or n in new):
                kinds[kind].append((n, what))
        if write and kinds:
            result, lost = cleaned(text, [(k, n, w) for k, hits in kinds.items() for n, w in hits])
            with open(path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(result)
            print('%s: %d findings, %d assertions removed' % (t, sum(map(len, kinds.values())), len(lost)))
            for n, l in lost:
                print('  %d: %s' % (n, re.sub(r'\s+', ' ', l)[:110]))
            kinds = {k: v for k, v in kinds.items() if k == 'contradiction'}
        for kind, hits in kinds.items():
            total += len(hits)
            for n, what in hits[:limit]:
                print('%s:%d: %s: %s' % (t, n, kind, what[:110]))
            if len(hits) > limit:
                print('%s: ... %d more of %s' % (t, len(hits) - limit, kind))
    print('%d findings' % total if total else 'clean')
    sys.exit(1 if total else 0)


if __name__ == '__main__':
    main()
