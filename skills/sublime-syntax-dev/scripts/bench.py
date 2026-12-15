#!/usr/bin/env python3
"""bench.py <runner_dir> <package_dir> --old <rev> [--new <rev>] [--repeat N] [--runs N]
            [--tests <glob>]

Parse-time benchmark of a package's syntaxes at two versions on the same input.

Input: every syntax test file of <package_dir> matching --tests (default
`*syntax_test_*`), assertion lines removed, its body repeated --repeat times
(default 40) under the original header. Versions: the package's
*.sublime-syntax files at git revision --old and at --new (default: the working
tree). <runner_dir>/Data/Packages/<package name> must be a real directory (not a
link): the script replaces its syntaxes and tests; the runner's other packages
(embedded syntaxes, `Default`) stay, keep their tests out (they are timed too).

Per test file, --runs times (default 7) alternating old and new: a warm-up run
(fills the cache), then a timed run (user + sys CPU of the runner process). The
best run per version is reported, raw and net of the runner's own cost (a run on
the header line alone), with the change of the net time. Differences below
about 3 % are noise.

  bench.py bench ~/Packages/SQL --old HEAD~1
"""
import fnmatch, glob, os, re, shutil, subprocess, sys, tempfile
# the runner helpers (WSL on Windows) live in the companion sublime-syntax-test skill
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..',
                                'sublime-syntax-test', 'scripts'))
import stlib
if not stlib.WINDOWS:
    import resource

argv = sys.argv[1:]
opts = {}
for k in ('--old', '--new', '--repeat', '--runs', '--tests'):
    if k in argv:
        i = argv.index(k)
        opts[k] = argv[i + 1]
        del argv[i:i + 2]
if len(argv) != 2 or '--old' not in opts:
    sys.exit(__doc__)
runner, pkg = os.path.abspath(argv[0]), os.path.abspath(argv[1])
repeat, runs = int(opts.get('--repeat', 40)), int(opts.get('--runs', 7))
dst = os.path.join(runner, 'Data', 'Packages', os.path.basename(pkg))
if os.path.islink(dst):
    sys.exit('%s is a link: the benchmark would replace the working tree; use a directory' % dst)


def git(*a):
    return subprocess.run(['git', '-C', pkg] + list(a), capture_output=True, check=True).stdout


def syntaxes(rev, out):
    """Write the package's syntax files at rev (None: working tree) into out."""
    os.makedirs(out)
    if rev is None:
        for f in glob.glob(os.path.join(pkg, '*.sublime-syntax')):
            shutil.copy(f, out)
        return
    found = False
    for name in git('ls-tree', '--full-name', '--name-only', rev, '.').decode().split('\n'):
        if name.endswith('.sublime-syntax'):
            open(os.path.join(out, os.path.basename(name)), 'wb').write(git('show', '%s:%s' % (rev, name)))
            found = True
    if not found:
        sys.exit('no syntax files at %s' % rev)


def bench_input(path):
    """Header line and assertion-free body of a syntax test file."""
    lines = open(path, encoding='utf-8').read().split('\n')
    m = re.match(r'^(\s*\S+)\s+SYNTAX TEST\b', lines[0])
    if not m:
        return None
    assertion = re.compile(r'^\s*%s\s*(\^|<-|@)' % re.escape(m.group(1).strip()))
    return lines[0], [l for l in lines[1:] if not assertion.match(l)]


def cpu_run():
    """User + sys CPU seconds of one runner run; exits on a syntax failing to load."""
    if stlib.WINDOWS:  # CPU time measured inside WSL: bash `times` prints the children's times last
        p = subprocess.run(['wsl.exe', '--cd', stlib.to_wsl(runner), '--exec', 'bash', '-c',
                            './syntax_tests; times >&2'], capture_output=True, text=True,
                           encoding='utf-8', errors='replace')
        out = p.stdout
        m = re.findall(r'(\d+)m([\d.]+)s (\d+)m([\d.]+)s', p.stderr)[-1]
        cpu = 60 * int(m[0]) + float(m[1]) + 60 * int(m[2]) + float(m[3])
    else:
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        out = subprocess.run(['./syntax_tests'], cwd=runner, capture_output=True, text=True).stdout
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu = after.ru_utime - before.ru_utime + after.ru_stime - before.ru_stime
    if 'error parsing lexer' in out or 'failed to load' in out:
        sys.exit('a syntax failed to load:\n' + out[:2000])
    return cpu


def best_times(versions, testfile, content):
    tests = os.path.join(dst, 'tests')
    shutil.rmtree(tests, ignore_errors=True)
    os.makedirs(tests)
    open(os.path.join(tests, testfile), 'w', encoding='utf-8').write(content)
    best = {}
    for _ in range(runs):
        for name, src in versions:
            for f in glob.glob(os.path.join(dst, '*.sublime-syntax')):
                os.remove(f)
            for f in glob.glob(os.path.join(src, '*.sublime-syntax')):
                shutil.copy(f, dst)
            cpu_run()  # warm-up: compile and cache the syntaxes
            best[name] = min(best.get(name, 1e9), cpu_run())
    return best


tmp = tempfile.mkdtemp(prefix='bench-')
try:
    versions = [('old', os.path.join(tmp, 'old')), ('new', os.path.join(tmp, 'new'))]
    syntaxes(opts['--old'], versions[0][1])
    syntaxes(opts.get('--new'), versions[1][1])
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(dst)
    pattern = opts.get('--tests', '*syntax_test_*')
    files = sorted(f for f in glob.glob(os.path.join(pkg, '**', 'syntax_test_*'), recursive=True)
                   if fnmatch.fnmatch(os.path.relpath(f, pkg), pattern))
    print('old %s, new %s, body x%d, best of %d runs (CPU seconds)'
          % (opts['--old'], opts.get('--new', 'working tree'), repeat, runs))
    print('%-36s %8s %10s %10s %8s' % ('test file', 'lines', 'old', 'new', 'net'))
    for f in files:
        parsed = bench_input(f)
        if not parsed:
            continue
        header, body = parsed
        name = os.path.basename(f)
        base = best_times(versions, name, header + '\n')
        full = best_times(versions, name, '\n'.join([header] + body * repeat) + '\n')
        net = {v: full[v] - base[v] for v in full}
        change = (net['new'] - net['old']) / net['old'] * 100 if net['old'] > 0 else 0.0
        print('%-36s %8d %5.2f/%-4.2f %5.2f/%-4.2f %+7.1f%%'
              % (name, len(body) * repeat, full['old'], net['old'], full['new'], net['new'], change),
              flush=True)
    print('(old, new: raw/net of the runner cost on the header line alone)')
finally:
    shutil.rmtree(tmp)
