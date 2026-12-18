#!/usr/bin/env python3
"""probe.py <package_dir|runner_dir> <syntax> (<file> | -e CODE ...) [--with DIR]... [--comment TOK] [--ws] [--json OUT]

Print the scopes of code compactly, to explore behaviour (edge cases, look-alikes)
before writing intent assertions. <syntax> is the path used in test headers
(`Packages/Toy/Toy.sublime-syntax`) or a bare file name inside the package. CODE lines
(-e, repeatable) or a file (without test header; assertion lines are skipped). Output per
line: `L<n>| code`, then one row per token `col-col 'text' scopes` (base scope dropped,
whitespace tokens only with --ws). A package_dir gets its own runner
(~/.cache/st-syntax-tests/auto/probe-<package>). Never derive intent assertions from it.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

a = sys.argv[1:]
withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
codes = [a[i + 1] for i, x in enumerate(a) if x == '-e']
pos = [x for i, x in enumerate(a) if not x.startswith('-') and a[i - 1] not in ('--with', '-e', '--json', '--comment')]
target, syn = os.path.abspath(pos[0]), pos[1]
withs = stlib.auto_withs(target, withs, a)  # embedded packages (--no-auto-with: off)
if not syn.startswith('Packages/'):
    syn = 'Packages/%s/%s' % (os.path.basename(target), syn)
if os.path.exists(os.path.join(target, 'syntax_tests')):
    runner = target
else:
    runner = stlib.make_runner(stlib.auto_runner('probe', target), link=withs + [target])
body = '\n'.join(codes) if codes else open(pos[2]).read()
# the dump's assertion lines are parsed as code too: use the comment token of the syntax's tests
tok = a[a.index('--comment') + 1] if '--comment' in a else None
if not tok and not os.path.exists(os.path.join(target, 'syntax_tests')):
    for t in stlib.test_files(target):
        head = open(os.path.join(target, t)).readline()
        if stlib.header_syntax(head) == syn:
            tok = stlib.comment_token(head); break
if not tok:
    sys.exit('comment token unknown: pass --comment TOKEN')
text = '%s SYNTAX TEST "%s"\n%s\n' % (tok, syn, body)
d = stlib.dump(runner, syn, text)
if '--json' in a:
    json.dump(d, open(a[a.index('--json') + 1], 'w'))
L = d['lines']
for k in sorted(d['tokens'], key=int):
    line = L[int(k)]
    print('L%d| %s' % (int(k), line))
    for s, e, sc in d['tokens'][k]:
        if not line[s:e].strip() and '--ws' not in a:
            continue
        print('   %3d-%-3d %-14r %s' % (s, e, line[s:e][:14], stlib.short_scopes(' '.join(sc)) or '(base scope only)'))
