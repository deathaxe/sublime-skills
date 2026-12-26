#!/usr/bin/env python3
"""probe.py <package_dir|runner_dir> <syntax> (<file> | -e CODE ...) [--with DIR]... [--comment TOK] [--ws] [--json OUT]
         [--only RE] [--diff REV|DIR]

Print the scopes of code compactly, to explore behaviour (edge cases, look-alikes)
before writing intent assertions. <syntax> is the path used in test headers
(`Packages/Toy/Toy.sublime-syntax`) or a bare file name inside the package. CODE lines
(-e, repeatable) or a file (without test header; assertion lines are skipped). Output per
line: `L<n>| code`, then one row per token `col-col 'text' scopes` (base scope dropped,
whitespace tokens only with --ws; --only: tokens whose whole text matches, case-insensitive,
and their lines). A package_dir gets its own runner
(~/.cache/st-syntax-tests/auto/probe-<package>).
The dump's assertion lines are code to the syntax, too: they are written like those of its
tests (`-- ^`, `/* ^ */`). Without such tests --comment tells how: `--`, `'-- '` (a blank
must follow the token) or `'/* */'`.
--diff prints only the lines whose scopes differ from the package as of a git revision or in
another folder of the same name (`-` there, `+` in <package_dir>), e.g. a copy without a rule
that may be redundant; exit 1 on differences. Never derive intent assertions from it.
"""
import difflib, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

a = sys.argv[1:]
withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
codes = [a[i + 1] for i, x in enumerate(a) if x == '-e']
pos = [x for i, x in enumerate(a) if not x.startswith('-') and a[i - 1] not in ('--with', '-e', '--json', '--comment', '--diff', '--only')]
target, syn = os.path.abspath(pos[0]), pos[1]
other = a[a.index('--diff') + 1] if '--diff' in a else None
withs = stlib.auto_withs(target, withs, a)  # embedded packages (--no-auto-with: off)
if os.path.isabs(syn) and os.path.exists(syn):
    syn = os.path.relpath(os.path.realpath(syn), os.path.realpath(target))
if not syn.startswith('Packages/'):
    syn = 'Packages/%s/%s' % (os.path.basename(target), syn)
if os.path.exists(os.path.join(target, 'syntax_tests')):
    runner = target
else:
    runner = stlib.make_runner(stlib.auto_runner('probe', target), bare=withs + [target])
body = '\n'.join(codes) if codes else open(pos[2]).read()
# the dump's assertion lines are parsed as code too: write them like the tests of the syntax do
given = a[a.index('--comment') + 1] if '--comment' in a else None
tok, end, space = None, '', False
if given:
    tok, *closing = given.split()
    end, space = ''.join(' ' + c for c in closing), given.endswith(' ')
elif not os.path.exists(os.path.join(target, 'syntax_tests')):
    texts = [open(os.path.join(target, t), encoding='utf-8', errors='replace').read()
             for t in stlib.test_files(target)]
    # no test of its own (a hidden base): the token all tests of the package agree on
    like = [t for t in texts if stlib.header_syntax(t) == syn][:1] or texts
    toks = {stlib.comment_token(t) for t in like}
    if len(toks) == 1:
        tok, end, space = toks.pop(), stlib.comment_end(like[0]), all(map(stlib.needs_space, like))
if not tok:
    sys.exit('comment token unknown: pass --comment TOKEN')
text = '%s SYNTAX TEST "%s"%s\n%s\n' % (tok, syn, end, body)


only = re.compile('(?i:%s)' % a[a.index('--only') + 1]) if '--only' in a else None


def rows(d):
    """[(code line header, token rows)] of a dump."""
    out = []
    for k in sorted(d['tokens'], key=int):
        line = d['lines'][int(k)]
        out.append(('L%d| %s' % (int(k), line), [
            '   %3d-%-3d %-14r %s' % (s, e, line[s:e] if e - s <= 30 else line[s:s + 26] + ' ...', stlib.short_scopes(' '.join(sc)) or '(base scope only)')
            for s, e, sc in d['tokens'][k] if (line[s:e].strip() or '--ws' in a)
            and (not only or only.fullmatch(line[s:e].strip()))]))
    return out


try:
    d = stlib.dump(runner, syn, text, space)
    if other:
        if os.path.isdir(other):
            src = os.path.abspath(other)
        else:
            src = stlib.export_rev(target, other, os.path.join(stlib.auto_runner('probe-src', target),
                                                               os.path.basename(target)))
        if os.path.basename(src) != os.path.basename(target):
            sys.exit('--diff: the other folder must be named %s, too' % os.path.basename(target))
        old = stlib.dump(stlib.make_runner(stlib.auto_runner('probe-old', target), bare=withs + [src]),
                         syn, text, space)
except RuntimeError as e:
    sys.exit(str(e))
if '--json' in a:
    json.dump(d, open(a[a.index('--json') + 1], 'w'))
if not other:
    for head, toks in rows(d):
        if toks or not only:
            print('\n'.join([head] + toks))
    sys.exit()
differ = 0
for (head, new), (_, was) in zip(rows(d), rows(old)):
    if new != was:
        differ += 1
        print(head)
        print('\n'.join(l for l in difflib.ndiff(was, new) if l[0] in '+-'))
print('%d lines differ from %s' % (differ, other) if differ else 'no differences to %s' % other)
sys.exit(1 if differ else 0)
