#!/usr/bin/env python3
"""check.py <package_dir> [--rev REV] [--jobs N] [--full RUNNER] [--dump-lines N] [--no-mutate]

All checks before a commit in one call, in parallel (one busy process per core), each with a
time limit:

  full        every test of the full runner (default ~/.cache/st-syntax-tests/full, made with
              `mkrunner.py --all`; missing: the package alone is tested and that is said)
  dump diff   dumpdiff.py: scope changes of existing fixtures since REV (default HEAD); each
              must be intended, refactorings show none
  patterns    patdiff.py: are all patterns, with their variables, equivalent to those of REV
              (number of differences only; run it to list them)
  mutations   mutate.py --diff REV --callers --base REV: changed lines and those referring to
              changed contexts; `before`: uncaught at REV, too (--jobs: runners, default one
              per core)
  red check   redcheck.py: added code lines without an assertion failing at REV
  segments    segfix.py: new fixtures without complete segments of structure metas (--write adds them)
  assertions  assertlint.py --rev REV: new assertions which are code (`--^`) or can't fail
              (implied negatives), and negatives of scopes gone since REV
  stress      stress.py: scope changes on broken statements since REV (recovery, split words)
  audits      tree_sort --check, tree_audit, prepend_audit, bnf_audit, bailout_audit, varfmt
              and wordsort (lines changed since REV) of the sublime-syntax-dev skill next to this
              one, `git diff --check`, long comment lines (over 100 columns, URLs excepted)

Prints a section per check, its findings only. A section longer than --dump-lines (default 30)
is cut, its last line (the check's summary) is kept and the whole report is named. Exit 0 when
tests, mutations, segments, assertions and audits are clean, 1 on findings, 2 when a check did
not finish. Scope changes and green new assertions are listed for review and do not fail, nor
do those on broken statements.
Without a syntax file changed since REV only the tests, segments, assertions and audits run.
"""
import concurrent.futures as cf, glob, os, re, signal, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

a = sys.argv[1:]
opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
VALUED = ('--rev', '--jobs', '--full', '--dump-lines')
pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and not (i and a[i - 1] in VALUED)][0])
rev, limit = opt('--rev', 'HEAD'), int(opt('--dump-lines', 30))
HERE = os.path.dirname(os.path.abspath(__file__))
DEV = os.path.join(HERE, '..', '..', 'sublime-syntax-dev', 'scripts')


SYNTAXES = ('--', '*.sublime-syntax')


def script(path, *args, seconds=600):
    """(exit code or None on timeout, output); the whole process group ends with the limit."""
    p = subprocess.Popen([sys.executable, '-I', path] + list(args), cwd=pkg, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        return p.communicate(timeout=seconds)[0], p.returncode
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        return p.communicate()[0] + 'stopped after %ds' % seconds, None


def audit(name, *args):
    with stlib.slot():
        return script(os.path.join(DEV, name), *args)


def base_first(files):
    depth = {}
    ext = {f: re.search(r'^extends:\s*(?:.*/)?([^/\n]+)$', open(os.path.join(pkg, f)).read(), re.M) for f in files}
    def d(f):
        return 1 + d(ext[f][1].strip()) if ext.get(f) and ext[f][1].strip() in ext else 0
    return sorted(files, key=lambda f: (d(f), f))


def audits():
    out, bad = [], False
    syn = base_first([os.path.basename(f) for f in glob.glob(os.path.join(glob.escape(pkg), '*.sublime-syntax'))])
    if not syn:
        return 'no syntaxes', 0
    if os.path.isdir(DEV):
        kinds = ('dup', 'undefined', 'mismatch', 'undocumented', 'style', 'nolink')
        calls = [('tree_sort.py', '--check'), ('tree_audit.py',), ('prepend_audit.py',), ('bailout_audit.py',)]
        calls += [('bnf_audit.py', '--list', k) for k in kinds]
        names = (stlib.git(pkg, 'diff', '--relative', '--name-only', '--diff-filter=d', rev, *SYNTAXES)
                 + stlib.git(pkg, 'ls-files', '--others', '--exclude-standard', *SYNTAXES)).split('\n')
        changed = [n for n in names if n]
        with cf.ThreadPoolExecutor(len(calls) + 2) as ex:
            notation = [(t, ex.submit(audit, t + '.py', '--rev', rev, *changed)) for t in ('varfmt', 'wordsort') if changed]
            (order, rc), *res = ex.map(lambda c: audit(c[0], *syn, *c[1:]), calls)
        for t, fu in notation:
            out += [t + ': ' + l for l in fu.result()[0].split('\n') if l.strip()]
        if rc:
            out.append('tree_sort: ' + order.strip())
        tree, prepend, bailout, *bnf = [s.split('\n') for s, _ in res]
        out += ['tree_audit: ' + l for l in tree if l.strip() and not re.search(r': 0\b|=====', l)]
        out += ['prepend_audit: ' + l for l in prepend if l.strip()]
        for kind, lines in zip(kinds, bnf):
            out += ['bnf_audit %s: %s' % (kind, l) for l in lines[6:] if l.strip()]
        out += ['bailout_audit: ' + l for l in bailout if l.strip()]
    else:
        out.append('sublime-syntax-dev skill not found: audits skipped')
    out += ['git: ' + l for l in stlib.git(pkg, 'diff', '--check', rev, check=False).split('\n')
            if l.strip() and not re.search(r'syntax_test_.*leftover conflict marker', l)]  # a fixture
    for l in stlib.git(pkg, 'diff', '-U0', rev, '--', '*.sublime-syntax', check=False).split('\n'):
        if re.match(r'\+\s*#', l) and len(l) > 101 and '://' not in l:
            out.append('long comment: ' + l[1:90].strip())
    return '\n'.join(out) or 'clean', 1 if out else 0


full = os.path.expanduser(opt('--full', os.path.join(stlib.CACHE, 'full')))
note = ''
linked = os.path.join(full, 'Data', 'Packages', os.path.basename(os.path.abspath(pkg)))
if os.path.islink(linked) and os.path.realpath(linked) != os.path.realpath(pkg):
    # the full runner links another checkout (git worktree): this one needs its own
    full = stlib.auto_runner('full', pkg)
    out, rc = script(os.path.join(HERE, 'mkrunner.py'), full, '--all',
                     os.path.dirname(os.path.abspath(pkg)))
    if rc:
        sys.exit(out)
if not os.path.exists(os.path.join(full, 'syntax_tests')):
    note = 'no full runner (mkrunner.py --all): only the package itself was tested\n'
    full = stlib.make_runner(stlib.auto_runner('check', pkg), link=stlib.auto_withs(pkg, [], a) + [pkg])
tool = lambda n, *args: script(os.path.join(HERE, n), *args)
checks = [('full', lambda: tool('runtests.py', full)),
          ('dump diff', lambda: tool('dumpdiff.py', pkg, '--rev', rev)),
          ('patterns', lambda: tool('patdiff.py', pkg, '--rev', rev)),
          ('red check', lambda: tool('redcheck.py', pkg, '--rev', rev)),
          ('segments', lambda: tool('segfix.py', pkg, '--rev', rev)),
          ('assertions', lambda: tool('assertlint.py', pkg, '--rev', rev)),
          ('stress', lambda: tool('stress.py', pkg, '--rev', rev)),
          ('audits', audits)]
if '--no-mutate' not in a:
    checks.insert(2, ('mutations', lambda: tool('mutate.py', pkg, '--diff', rev, '--callers', '--base', rev, *(['--jobs', opt('--jobs')] if '--jobs' in a else []))))
if not (stlib.git(pkg, 'diff', '--name-only', rev, *SYNTAXES).strip()
        or stlib.git(pkg, 'ls-files', '--others', '--exclude-standard', *SYNTAXES).strip()):
    print('== no syntax changed since %s: dump diff, patterns, mutations, red check and stress skipped' % rev)
    checks = [c for c in checks if c[0] in ('full', 'segments', 'assertions', 'audits')]
worst = 0
report, cut = [], False
with cf.ThreadPoolExecutor(len(checks)) as ex:  # their runs share the slots of the machine
    futures = [(n, ex.submit(f)) for n, f in checks]
    for name, fu in futures:
        out, rc = fu.result()
        lines = [l for l in out.split('\n') if l.strip()]
        if name == 'dump diff':
            lines = [l for l in lines if not l.endswith(': no changes')] + ['no changes'] * (rc == 0)
        if name == 'mutations' and 'no lines selected' in out:
            rc = 0
        if name == 'patterns':  # expected with changes of behaviour; what is not readable is said
            lines, rc = [l for l in lines if l.startswith('ERROR')] * (rc == 2) + lines[-1:], rc and 1
        if name == 'full' and note:
            lines.insert(0, note.strip())
        lines = lines or ['nothing found' if not rc else 'exit %s without output' % rc]
        print('== ' + name)
        report += ['== ' + name] + lines
        shown = lines
        if len(lines) > limit + 1:  # else cutting saves nothing
            cut = True
            shown = lines[:limit] + ['... %d more lines' % (len(lines) - limit - 1), lines[-1]]
        print('\n'.join(l[:240] for l in shown))
        if rc is None or rc == 2 or rc < 0:
            worst = 2
        elif rc and name in ('full', 'mutations', 'segments', 'assertions', 'audits'):
            worst = max(worst, 1)
if cut:
    log = stlib.auto_runner('check', pkg) + '.log'
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, 'w') as f:
        f.write('\n'.join(report) + '\n')
    print('== full report: ' + log)
print('== ' + ('clean' if not worst else 'findings, see above' if worst == 1 else 'a check did not finish, see above'))
sys.exit(worst)
