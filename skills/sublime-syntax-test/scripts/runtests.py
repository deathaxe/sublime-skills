#!/usr/bin/env python3
"""runtests.py <runner_dir> [--max N] [--timeout S] [--jobs N] [--raw]

Run ./syntax_tests, the tests split over a process per core (--jobs), and print a compact report instead of the raw output: one status line
(exit code, test files run, failing assertions, load errors), then one line per failing
assertion: `file:line:col [L<assertion line>] <assertion> => <actual scopes>` (base scope
dropped), at most --max (default 30) lines plus a per-line count of the rest. A load error
means skipped tests: never read a run with load errors as green. Exit code: 0 green, 1 not.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

a = sys.argv[1:]
opt = lambda k, d: a[a.index(k) + 1] if k in a else d
runner = [x for i, x in enumerate(a) if not x.startswith('--') and a[i - 1] not in ('--max', '--timeout', '--jobs')][0]
if not os.path.isdir(os.path.join(runner, 'Data', 'Packages')):
    sys.exit('%s is no runner: make one of the package with mkrunner.py' % runner)
res = stlib.run_tests(runner, int(opt('--timeout', stlib.TIMEOUT)), int(opt('--jobs', stlib.JOBS)))
print(res.out if '--raw' in a else stlib.summarize(res, int(opt('--max', 30))))
sys.exit(0 if res.ok else 1)
