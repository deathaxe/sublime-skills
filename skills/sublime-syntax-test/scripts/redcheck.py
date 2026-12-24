#!/usr/bin/env python3
"""redcheck.py <package_dir> [--rev REV] [--with DIR]... [--verbose] [--max N]

Red check in one call: runs the package's *current* test files (and the syntaxes added
since below `tests/` folders, i.e. test hosts) against its syntaxes as of
REV (default HEAD) in an own runner (~/.cache/st-syntax-tests/auto/red-<package>), then
reports per test file the assertion lines added or changed since REV and which of them
pass at REV. A new assertion passing before the change tests nothing new: it must be a
deliberate pin (negative, look-alike guard) or go. Also lists added code lines without
any failing assertion; --verbose lists the passing assertion lines (positive assertions of
unchanged generic tokens pass legitimately). --with links further packages the syntaxes need (embedded syntaxes).
Exit 0 when every added code line has a failing assertion.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

a = sys.argv[1:]
opt = lambda k, d: a[a.index(k) + 1] if k in a else d
withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and a[i - 1] not in ('--rev', '--with', '--max')][0])
withs = stlib.auto_withs(pkg, withs, a)  # embedded packages (--no-auto-with: off)
rev, limit = opt('--rev', 'HEAD'), int(opt('--max', 25))
runner = stlib.auto_runner('red', pkg)
old = stlib.export_rev(pkg, rev, os.path.join(stlib.auto_runner('red-src', pkg), os.path.basename(pkg)))
tests = stlib.test_files(pkg)
for t in stlib.test_files(old):
    os.unlink(os.path.join(old, t))
for h in stlib.new_test_syntaxes(pkg, old):  # test hosts added since REV run over the old syntaxes
    os.makedirs(os.path.dirname(os.path.join(old, h)), exist_ok=True)
    open(os.path.join(old, h), 'w').write(open(os.path.join(pkg, h)).read())
for t in tests:  # current tests over the old syntaxes
    os.makedirs(os.path.dirname(os.path.join(old, t)) or old, exist_ok=True)
    open(os.path.join(old, t), 'w').write(open(os.path.join(pkg, t)).read())
stlib.make_runner(runner, link=withs + [old])
res = stlib.run_tests(runner)
if res.timed_out:
    print('TIMEOUT: no red check'); sys.exit(2)
if res.load_errors:
    print('LOAD ERRORS at %s (not a red check):' % rev); print('\n'.join(res.load_errors)); sys.exit(2)
failing_a = {}
failing_c = {}
for f in res.failures:
    failing_a.setdefault(f.file, set()).add(f.aline)
    failing_c.setdefault(f.file, set()).add(f.line)
bad = 0
for t in tests:
    text = open(os.path.join(pkg, t)).read().split('\n')
    tok = stlib.comment_token(text[0])
    A = stlib.assertion_re(tok)
    new = stlib.added_lines(pkg, rev, t)
    name = os.path.basename(t)
    new_a = sorted(n for n in new if n <= len(text) and A.match(text[n - 1]))
    new_c = sorted(n for n in new if n <= len(text) and text[n - 1].strip() and not A.match(text[n - 1])
                   and not text[n - 1].lstrip().startswith(tok))
    if not new_a and not new_c:
        continue
    green_a = [n for n in new_a if n not in failing_a.get(name, set())]
    green_c = [n for n in new_c if n not in failing_c.get(name, set())]
    bad += len(green_c)
    print('%s: %d new assertion lines, %d red, %d pass at %s; %d new code lines, %d without a red assertion'
          % (name, len(new_a), len(new_a) - len(green_a), len(green_a), rev, len(new_c), len(green_c)))
    for n in green_c[:limit]:
        print('  code L%d without red assertion: %s' % (n, text[n - 1].strip()[:90]))
    if green_a and '--verbose' in a:
        print('  passing at %s (pins? else useless): %s' % (rev, ', '.join(
            'L%d %s' % (n, text[n - 1].strip()[len(tok):].strip()[:40]) for n in green_a[:limit])))
        if len(green_a) > limit:
            print('  ... %d more' % (len(green_a) - limit))
sys.exit(1 if bad else 0)
