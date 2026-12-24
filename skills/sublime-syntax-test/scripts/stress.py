#!/usr/bin/env python3
"""stress.py <package_dir> [--rev REV] [--seed N] [--max N] [--tests GLOB] [--end REGEX] [--verbose]

Robustness check on broken code, which fixtures rarely cover: takes the code lines of the
test files ending with --end (default `;`), breaks each twice (a token dropped, swapped or
preceded by a stray one, the rest cut off), and compares the scopes with the syntaxes as of
REV (default HEAD) to those of the working tree. Prints per test file

  - the lines with other scopes, grouped by kind of change like dumpdiff.py (first line of
    each run of changed lines; --verbose: all of them). Each must recover at least as well as
    before: earlier, or with fewer wrong scopes
  - words split into differently scoped parts by the working tree only (`s` + `elect`): loop
    protection. A context entered without consuming anything was left the same way, Sublime
    skips a character. Fix the entry (its lookahead must not match where the chain gives
    up), or let the chain consume a token

--max broken lines per test file (default 3000); --seed gives another selection.
Exit 0: no differences, 1: differences, 2: a dump failed.
"""
import collections, concurrent.futures as cf, fnmatch, os, queue, random, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

TOKEN = re.compile(r"'(?:[^'\n]|'')*'|\"[^\"\n]*\"|`[^`\n]*`|\w+|\s+|[^\w\s]")
STRAY = ('-', '/', '+', ',', '(', ')', '=', '.', ':', '1')
QUOTES = '\'"`'


def broken_lines(text, end, limit, rnd):
    """broken variants of the code lines of a test file which stand for themselves"""
    L = text.split('\n')
    tok = stlib.comment_token(L[0])
    A = stlib.assertion_re(tok)
    code = [l for l in L[1:] if l[:1].strip() and not A.match(l) and not l.startswith(tok) and end.search(l)
            and len(l) <= 300 and not re.search(r'/\*|\*/|\$\$', l) and tok not in l]
    words = sorted({w for l in code for w in re.findall(r'\b[A-Za-z]{3,}\b', l)})
    code = sorted(set(code))
    rnd.shuffle(code)
    res = []
    for l in code:
        tail = end.search(l)[0]
        t = TOKEN.findall(l[:len(l) - len(tail)])
        at = [i for i, x in enumerate(t) if not x.isspace()]
        if len(at) < 3:
            continue
        for how in rnd.sample(('drop', 'cut', 'stray', 'swap'), 2):
            u, i, j = list(t), rnd.choice(at[1:]), rnd.choice(at[1:])
            if how == 'drop':
                u[i] = ''
            elif how == 'cut':
                u = u[:i]
            elif how == 'stray':
                u[i] = rnd.choice(STRAY + (rnd.choice(words),) * 4) + ' ' + u[i]
            else:
                u[i], u[j] = u[j], u[i]
            s = ''.join(u).strip() + ' ' + tail.strip()
            # open strings and comments would swallow the following lines
            if any(s.count(q) % 2 for q in QUOTES) or tok in s or '/*' in s or '$$' in s or A.match(s):
                continue
            res.append(s)
    # a bracket left open would change all following lines: close it on the next one
    out = []
    for s in res[:limit]:
        still = []
        for c in re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", '', s):
            if c in '([{':
                still.append(')]}'['([{'.index(c)])
            elif still and c == still[-1]:
                still.pop()
        out += [s] + [' '.join(reversed(still))] * bool(still)
    return out


def split_words(dump):
    """{(line, word)} of the words whose characters have different scopes"""
    res = set()
    for k, toks in dump['tokens'].items():
        line, scopes = dump['lines'][int(k)], {}
        for a, b, sc in toks:
            scopes.update((i, tuple(sc)) for i in range(a, b))
        for m in re.finditer(r'(?<![\w$@#\\%])[A-Za-z]\w+', line):
            sc = [scopes.get(i, ()) for i in range(*m.span())]
            # (wildcards, escapes and placeholders split the words of strings)
            if len(set(sc)) > 1 and not any('string.' in x for s in sc for x in s):
                res.add((int(k), m[0]))
    return res


def main():
    a = sys.argv[1:]
    VALUED = ('--rev', '--seed', '--max', '--tests', '--end', '--with')
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and not (i and a[i - 1] in VALUED)][0])
    rev, limit, end = opt('--rev', 'HEAD'), int(opt('--max', 3000)), re.compile(opt('--end', r';\s*$'))
    withs = stlib.auto_withs(pkg, [a[i + 1] for i, x in enumerate(a) if x == '--with'], a)
    name = os.path.basename(pkg)
    old = stlib.export_rev(pkg, rev, os.path.join(stlib.auto_runner('stress-src', pkg), name))
    runners = {}
    for side, src in (('old', old), ('new', pkg)):
        runners[side] = queue.Queue()
        for k in range(2):
            runners[side].put(stlib.make_runner('%s-%d' % (stlib.auto_runner('stress-' + side, pkg), k), bare=withs + [src]))

    def dump(side, *args, **kw):
        r = runners[side].get()
        try:
            return stlib.dump(r, *args, **kw)
        finally:
            runners[side].put(r)

    pool, work = cf.ThreadPoolExecutor(4), []
    for t in stlib.test_files(pkg):
        if not fnmatch.fnmatch(os.path.basename(t), opt('--tests', '*')):
            continue
        text = open(os.path.join(pkg, t), encoding='utf-8').read()
        syn = stlib.header_syntax(text)
        if not syn or stlib.missing_in(old, name, syn) or stlib.missing_in(pkg, name, syn):
            continue
        # by name: a file's selection must not depend on the others
        lines = broken_lines(text, end, limit, random.Random('%s %s' % (opt('--seed', '1'), os.path.basename(t))))
        if lines:
            body = '%s SYNTAX TEST "%s"\n%s\n' % (stlib.comment_token(text), syn, '\n'.join(lines))
            work.append((t, sum(bool(re.search(r'\w', l)) for l in lines), [pool.submit(dump, s, syn, body, stlib.needs_space(text), ext=os.path.splitext(t)[1])
                                         for s in ('old', 'new')]))
    if not work:
        sys.exit('no usable code lines: see --end')
    worst = total = 0
    for t, n, futures in work:
        total += n
        try:
            was, now = [f.result() for f in futures]
        except RuntimeError as e:
            print('%s: FAILED, not compared: %s' % (os.path.basename(t), e)); worst = 2
            continue
        diff = sorted(int(k) for k in set(was['tokens']) | set(now['tokens']) if was['tokens'].get(k) != now['tokens'].get(k))
        first = [i for i in diff if i - 1 not in diff]
        split = sorted(split_words(now) - split_words(was))
        if not diff:
            continue
        worst = max(worst, 1)
        print('%s: %d of %d broken lines have other scopes, in %d places; words split by the new syntax only: %d' % (
            os.path.basename(t), len(diff), n, len(first), len(split)))
        for i, w in split[:20]:
            print('  SPLIT %-14s %s' % (w, now['lines'][i][:140]))
        if '--verbose' in a:
            print('\n'.join('  ' + now['lines'][i][:160] for i in first))
        else:
            for cnt, add, rem, (ln, ex) in stlib.diff_summary(was, now)[:8]:
                print('  %5d %s %s | %s' % (cnt, add, rem, ex))
    print('%d broken lines of %d test files%s' % (total, len(work), ': no differences' if not worst else ''))
    sys.exit(worst)


if __name__ == '__main__':
    main()
