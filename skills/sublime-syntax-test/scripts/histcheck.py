#!/usr/bin/env python3
"""histcheck.py <package_dir> <REV>..<REV> [--with DIR]...

Runs the tests of the package as of every commit of a range, each with its own test files, a
line per commit. For series of commits split from one working tree (one per fix or feature):
the last commit equals the verified tree, those before were never tested. Commits not touching
the package are left out; embedded packages (and --with) are those of the working tree. The
repository and working tree are only read. Exit 0 when all commits pass.
"""
import concurrent.futures as cf, os, queue, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

a = sys.argv[1:]
withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
pkg, span = [x for i, x in enumerate(a) if not x.startswith('--') and not (i and a[i - 1] == '--with')][:2]
pkg = os.path.abspath(pkg)
if '..' not in span:
    sys.exit('a range of commits is needed: REV..REV')
withs = stlib.auto_withs(pkg, withs, a)
commits = stlib.git(pkg, 'log', '--reverse', '--format=%H %h %s', span, '--', '.').strip().split('\n')
WORKERS = min(3, stlib.JOBS)  # each splits its tests over the slots of the machine
free = queue.LifoQueue()
for k in range(WORKERS):
    free.put((stlib.auto_runner('hist-%d' % k, pkg), stlib.auto_runner('hist-src-%d' % k, pkg)))


def check(commit):
    sha, title = commit.split(' ', 1)
    runner, src = free.get()
    try:
        tree = stlib.export_rev(pkg, sha, os.path.join(src, os.path.basename(pkg)))
        return title, stlib.run_tests(stlib.make_runner(runner, link=withs + [tree]))
    finally:
        free.put((runner, src))


bad = 0
with cf.ThreadPoolExecutor(WORKERS) as ex:
    for title, res in ex.map(check, filter(None, commits)):
        bad += not res.ok
        status, *rest = stlib.summarize(res, 3).split('\n')
        print('%s %s%s' % ('ok  ' if res.ok else 'FAIL', title, '' if res.ok else '  ' + status), flush=True)
        print(''.join('     %s\n' % l[:200] for l in rest), end='', flush=True)
print('%d commits, %d failing' % (len([c for c in commits if c]), bad))
sys.exit(1 if bad else 0)
