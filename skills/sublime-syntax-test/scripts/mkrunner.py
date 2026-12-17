#!/usr/bin/env python3
"""mkrunner.py <runner_dir> <package_dir>... | mkrunner.py <runner_dir> --all <Packages dir>

Create or refresh a syntax_tests runner for runtests.py and fulldump.py: extracts the
runner archive once (see stlib.py), links the given packages into Data/Packages and
removes every other package except the runner's Default. Fast runner: the package and
the packages its syntaxes embed or extend; full runner: --all links every package folder
of a Packages checkout (folders holding .sublime-syntax files or syntax tests), since
embedders assert the syntax's scopes. Usual folders: ~/.cache/st-syntax-tests/fast and
~/.cache/st-syntax-tests/full. Links follow the working tree: refresh only to change
the set of packages.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 2)

a = sys.argv[1:]
runner = os.path.abspath(os.path.expanduser(a[0]))
if '--all' in a:
    root = os.path.abspath(a[a.index('--all') + 1])
    pkgs = []
    for n in sorted(os.listdir(root)):
        p = os.path.join(root, n)
        if n.startswith('.') or not os.path.isdir(p):
            continue
        if any(f.endswith('.sublime-syntax') or f.startswith('syntax_test_')
               for _, _, fs in os.walk(p) for f in fs):
            pkgs.append(p)
else:
    pkgs = [os.path.abspath(p) for p in a[1:]]
missing = [p for p in pkgs if not os.path.isdir(p)]
if missing or not pkgs:
    sys.exit('no such package folder: %s' % ', '.join(missing or ['(none given)']))
stlib.make_runner(runner, link=pkgs)
print('%s: %d package(s) linked' % (runner, len(pkgs)))
