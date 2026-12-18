#!/usr/bin/env python3
"""mutate.py <package_dir> [<line regex>] [--diff [REV]] [--lines A-B[,C-D]] [--context REGEX]
                 [--files GLOB] [--sub TEXT] [--delete] [--with DIR]... [--jobs N] [--timeout S] [--verbose]
                 [--no-auto-with]

Mutation check without touching the working tree: each selected syntax line is mutated
in a copy of the package, the tests run, and a mutation no test notices is reported
UNCAUGHT (add a fixture, or the rule is redundant and goes). LOADERR mutations do not
count (tests are skipped).

Selection (syntax files matching --files, default *.sublime-syntax):
  --diff [REV]       lines added or changed since REV (default HEAD); the default when no
                     other selection is given: check exactly what you changed
  --lines 20-49      line ranges;  --context REGEX  all lines of contexts whose name matches
  <line regex>       lines matching it (combine with --sub TEXT: regex replacement)

Mutation per line (--delete: always delete the line):
  match/escape/variable value -> never-matching '(?!)'   scope/meta_scope/captures -> dummy
  meta_include_prototype: false -> true                    set: X -> pop: 1 (keep the pop)
  chain entry `- ctx` -> `- immediately-pop` (or deleted)  everything else -> deleted
Comments, section lines and context headers are skipped.

Runners: --jobs copies (default 4) in ~/.cache/st-syntax-tests/auto/mut-<package>-<k>,
each with a copy of the package plus --with links; sibling packages defining scopes the
package embeds (`scope:source.regexp`) are linked automatically (--no-auto-with: off). The unmutated
copy must be green first; a mutation run is stopped after --timeout seconds (default 10x the
clean run, at least 30) and retried once. Output: UNCAUGHT lines, load-error lines, a summary;
--verbose prints every mutation. Exit 1 if anything is uncaught.

Legacy form: mutate.py <runner_dir> <package_dir> <line regex> [--sub TEXT] [--files GLOB]
"""
import concurrent.futures as cf, fnmatch, os, re, shutil, sys, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

a = sys.argv[1:]
VALUED = ('--sub', '--files', '--lines', '--context', '--with', '--jobs', '--diff', '--timeout')
opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
# --diff takes an optional REV: only a following word naming a git revision
rev_arg = None
if '--diff' in a:
    nxt = opt('--diff')
    if nxt and not nxt.startswith('--') and not os.path.isdir(nxt) and re.match(r'^[\w./~^@{}-]+$', nxt):
        rev_arg = nxt
pos = [x for i, x in enumerate(a) if not x.startswith('--')
       and not (i and a[i - 1] in VALUED and (a[i - 1] != '--diff' or x == rev_arg))]
legacy = bool(pos) and os.path.exists(os.path.join(pos[0], 'syntax_tests'))
if legacy:
    runner0, pkg, rx = pos[0], os.path.abspath(pos[1]), pos[2]
else:
    pkg, rx = os.path.abspath(pos[0]), (pos[1] if len(pos) > 1 else None)
withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
# packages whose syntaxes the package embeds (a runner without them spins: seen with SQL)
if not legacy:
    withs = stlib.auto_withs(pkg, withs, a)
sub = opt('--sub')
files = sorted(f for f in os.listdir(pkg) if fnmatch.fnmatch(f, opt('--files', '*.sublime-syntax')))
rev = None
if '--diff' in a:
    rev = rev_arg or 'HEAD'
elif not legacy and not rx and '--lines' not in a and '--context' not in a:
    rev = 'HEAD'

HEADER = re.compile(r'^  [\w-]+:\s*$')
has_ipop = any('immediately-pop:' in open(os.path.join(pkg, f)).read() for f in files)


def context_of(lines, i):
    return next((lines[k].strip().rstrip(':') for k in range(i, -1, -1) if HEADER.match(lines[k])), '?')


def selected(f, lines):
    sel = set(range(1, len(lines) + 1))
    if rev:
        sel &= stlib.added_lines(pkg, rev, f)
    if '--lines' in a:
        rng = set()
        for part in opt('--lines').split(','):
            lo, _, hi = part.partition('-')
            rng.update(range(int(lo), int(hi or lo) + 1))
        sel &= rng
    if '--context' in a:
        C = re.compile(opt('--context'))
        sel &= {i + 1 for i in range(len(lines)) if C.search(context_of(lines, i))}
    if rx:
        R = re.compile(rx)
        sel &= {i + 1 for i, l in enumerate(lines) if R.search(l)}
    return sorted(sel)


def mutation(l, in_vars):
    """(mutated line or None to delete, kind) or None to skip."""
    s = l.strip()
    ind = l[:len(l) - len(l.lstrip())]
    if rx and sub is not None:
        return re.sub(rx, sub, l), 'sub'
    if not s or s.startswith('#') or HEADER.match(l) or not l.startswith(' ') and s.endswith(':'):
        return None
    if '--delete' in a or legacy:
        return (None, 'delete')
    m = re.match(r'^(- )?(match|escape):\s*(.*)$', s)
    if m:
        if m.group(3) in ('|', '|-', '>', '>-', ''):
            return None
        return ind + (m.group(1) or '') + m.group(2) + ": '(?!)'", 'never-match'
    m = re.match(r'^(- )?(scope|meta_scope|meta_content_scope|embed_scope):', s)
    if m:
        return ind + (m.group(1) or '') + m.group(2) + ': mutant.dummy', 'dummy-scope'
    if re.match(r'^\d+:\s*\S', s):
        return ind + s.split(':')[0] + ': mutant.dummy', 'dummy-capture'
    if re.match(r'^(- )?meta_include_prototype:\s*false', s):
        return l.replace('false', 'true'), 'prototype-on'
    m = re.match(r'^(- )?set:\s*(\S.*)$', s)
    if m:
        return ind + (m.group(1) or '') + 'pop: 1', 'set->pop'
    if re.match(r'^- [\w-]+$', s) and s != '- immediately-pop':
        return (ind + '- immediately-pop', 'chain->immediately-pop') if has_ipop else (None, 'delete')
    if in_vars and re.match(r'^[\w-]+:\s*\S', s) and l.startswith('  ') and not l.startswith('   '):
        name, _, val = s.partition(':')
        if val.strip() in ('|', '|-', '>', '>-'):
            return None
        return ind + name + ": '(?!)'", 'never-variable'
    return None, 'delete'


jobs = []
for f in files:
    orig = open(os.path.join(pkg, f)).read()
    lines = orig.split('\n')
    vstart = next((i for i, l in enumerate(lines) if l.startswith('variables:')), len(lines))
    for n in selected(f, lines):
        mu = mutation(lines[n - 1], n - 1 > vstart)
        if mu is None:
            continue
        new, kind = mu
        mutated = lines[:n - 1] + ([new] if new is not None else []) + lines[n:]
        jobs.append((f, n, context_of(lines, n - 1), lines[n - 1].strip(), kind, '\n'.join(mutated), orig))
if not jobs:
    sys.exit('no lines selected%s' % (' (no changes since %s; use --lines/--context/<regex>)' % rev if rev else ''))

njobs = 1 if legacy else max(1, min(int(opt('--jobs', 4)), len(jobs)))
runners = []
for k in range(njobs):
    if legacy:
        r = runner0
        dst = os.path.join(r, 'Data', 'Packages', os.path.basename(pkg))
        if os.path.islink(dst):
            sys.exit('%s is a link: mutations would change the working tree; use a copy' % dst)
        stlib.rm(dst)
        shutil.copytree(pkg, dst, ignore=shutil.ignore_patterns('.git'))
    else:
        r = stlib.make_runner('%s-%d' % (stlib.auto_runner('mut', pkg), k), link=withs, copy=[pkg])
    runners.append(r)
import time
t0 = time.time()
base = stlib.run(runners[0])
# a hung runner (seen: futex deadlock) must not stall the check: scale the timeout to the clean run
timeout = int(opt('--timeout', max(30, 10 * (time.time() - t0))))
if not base.ok:
    print('unmutated package is not green, mutations are meaningless:')
    print(stlib.summarize(base, 10))
    sys.exit(2)

free = list(runners)
lock = threading.Lock()


def check(job):
    f, n, ctx, text, kind, mutated, orig = job
    with lock:
        r = free.pop()
    path = os.path.join(r, 'Data', 'Packages', os.path.basename(pkg), f)
    try:
        open(path, 'w').write(mutated)
        res = stlib.run(r, timeout)
        if res.timed_out:  # retry once: hangs are sporadic
            res = stlib.run(r, timeout)
    finally:
        open(path, 'w').write(orig)
        with lock:
            free.append(r)
    flag = 'LOADERR' if res.load_errors else ('TIMEOUT' if res.timed_out else ('UNCAUGHT' if not res.failures else ''))
    return job, flag, res


results = []
with cf.ThreadPoolExecutor(njobs) as ex:
    for job, flag, res in ex.map(check, jobs):
        results.append((job, flag, res))
        f, n, ctx, text, kind = job[:5]
        if '--verbose' in a or flag == 'UNCAUGHT':
            tests = sorted({x.file for x in res.failures})
            print('%-8s %s:%d [%s] %s  (%s)%s' % (flag or 'caught', f, n, ctx, text[:60], kind,
                  '' if flag else '  fails=%d %s' % (len(res.failures), ' '.join(tests))), flush=True)
cnt = lambda fl: sum(1 for _, x, _ in results if x == fl)
le = ['%s:%d' % (j[0], j[1]) for j, x, _ in results if x in ('LOADERR', 'TIMEOUT')]
if le and '--verbose' not in a:
    print('load errors/timeouts (not counted): ' + ', '.join(le))
print('mutations %d: caught %d, uncaught %d, load errors %d' % (
    len(results), cnt(''), cnt('UNCAUGHT'), len(le)))
sys.exit(1 if cnt('UNCAUGHT') else 0)
