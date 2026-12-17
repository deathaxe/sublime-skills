#!/usr/bin/env python3
"""covcheck.py <runner_dir> <package_dir> <test path> <variant> [<snapshot dir> ...]

<test path> is relative to <package_dir> (a bare file name means tests/syntax/<name>).
Coverage check per fixture line: puts <variant> in place of <package_dir>/<test path>,
swaps in each snapshot's .sublime-syntax files (only names existing in <package_dir>), runs the
syntax_tests runner and prints, per snapshot, the fixture lines with failing assertions (JSON).
Compare the output of an original and a refactored test file: the sets must be identical.
Everything is restored afterwards (kill only a hung syntax_tests child, never this script)."""
import json, os, re, shutil, subprocess, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib  # runs the Linux runner through WSL on Windows
stlib.usage(__doc__, 4)
RUNNER, REPO, name, variant = sys.argv[1:5]
if '/' not in name:
    name = 'tests/syntax/' + name
REPO = os.path.join(REPO, '')
snaps = sys.argv[5:]
SYN = [f for f in os.listdir(REPO) if f.endswith('.sublime-syntax')]
backup = {f: open(REPO + f).read() for f in SYN}
tpath = REPO + name
torig = open(tpath).read()
result = {}
try:
    vt = open(variant).read(); open(tpath, 'w').write(vt)
    A = stlib.assertion_re(stlib.comment_token(vt))
    L = vt.split('\n')
    def fixture_key(n):  # 1-based assertion line -> (fixture text, occurrence)
        k = n - 1
        while k > 0 and A.match(L[k]): k -= 1
        occ = sum(1 for x in L[:k] if x == L[k])
        return '%s @%d' % (L[k], occ)
    for snap in snaps:
        for f in SYN:
            src = os.path.join(snap, f)
            if os.path.exists(src): shutil.copy(src, REPO + f)
        try:
            cmd, cwd = stlib.runner_cmd(RUNNER)
            out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=400).stdout
        except subprocess.TimeoutExpired:
            out = 'TIMEOUT'
        if out == 'TIMEOUT':
            result[os.path.basename(snap.rstrip('/'))] = ['TIMEOUT']
            for f in SYN: open(REPO + f, 'w').write(backup[f])
            continue
        fails = set()
        for m in re.finditer(re.escape(name) + r':(\d+):\d+\nerror', out):
            fails.add(fixture_key(int(m.group(1))))
        result[os.path.basename(snap.rstrip('/'))] = sorted(fails)
        for f in SYN: open(REPO + f, 'w').write(backup[f])
finally:
    open(tpath, 'w').write(torig)
    for f in SYN: open(REPO + f, 'w').write(backup[f])
print(json.dumps(result))
