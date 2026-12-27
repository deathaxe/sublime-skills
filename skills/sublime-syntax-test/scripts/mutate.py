#!/usr/bin/env python3
r"""mutate.py <package_dir> [<line regex>] [--diff [REV]] [--lines A-B[,C-D]] [--context REGEX]
                 [--files GLOB] [--sub TEXT] [--delete] [--with DIR]... [--jobs N] [--timeout S] [--verbose]
                 [--no-auto-with] [--all-tests] [--all-moved] [--callers [N]] [--base REV] [--resume LOG]

Mutation check without touching the working tree: each selected syntax line is mutated
in a copy of the package, the tests run, and a mutation no test notices is reported
UNCAUGHT (add a fixture, or the rule is redundant and goes). LOADERR mutations do not
count (tests are skipped).

Selection (syntax files matching --files, default *.sublime-syntax):
  --diff [REV]       lines added or changed since REV (default HEAD); the default when no
                     other selection is given: check exactly what you changed. Contexts are
                     compared by name: lines only sorted, moved or in a renamed one are not
                     changed (--all-moved: mutate them, too); variables by meaning: another
                     notation is no change, and of a list each added word is mutated on its own
                     (more than 20: its lines)
  --callers [N]      with --diff: also the lines referring to the contexts changed since REV, as
                     their tests may rely on what changed (a scope telling two contexts
                     apart). Contexts with more than N (default 40) of them are left out and named
  --lines 20-49      line ranges;  --context REGEX  all lines of contexts whose name matches
  <line regex>       lines matching it (combine with --sub TEXT: regex replacement)

Mutation per line (--delete: always delete the line):
  match/escape/variable value -> never-matching '(?!x)x'   scope/meta_scope/captures -> dummy
  meta_include_prototype: false -> true                    set: X -> pop: 1 (keep the pop)
  chain entry `- ctx` -> `- immediately-pop` (or deleted)  everything else -> deleted
  a key with a block below it goes with the block: `set:` -> `pop: 1`, `push:` -> deleted,
  `- match:` with --delete goes with its rule
  (`captures:`, `branch:`: their entries only); the only rule of a context -> a never-matching one
  line of a pattern over several lines -> its brackets around never-matching ones, or deleted
Comments, section lines, context headers and the head of the file are skipped.

Runners: --jobs copies (default: one per core) in
~/.cache/st-syntax-tests/auto/mut-<package>-<k>, each with a copy of the package plus --with
links; sibling packages defining scopes the package embeds (`scope:source.regexp`) are
linked automatically (--no-auto-with: off). The unmutated copy must be green first; a
mutation run is stopped after --timeout seconds (default 10x the clean run, at least 15) and
retried once; an uncaught mutation is confirmed by a second run. Each mutation runs only the
tests of syntaxes that see the mutated file (itself and those extending, including or
embedding it; --all-tests: every test) and stops at the first failing assertion; first the
test file that caught the closest line, then those changed since REV, then all others.
--resume LOG keeps the results of finished mutations and skips them in the next run (for
long checks; discarded as soon as a syntax or test changes). --base REV checks the uncaught
ones again with the syntaxes and tests of REV: those uncaught there, too, are listed as
`before`, no fault of the change. Output: UNCAUGHT lines, a summary (progress on stderr when
more than 500 are selected); one-shot keyword pops (`pop: 1` before a closing else-pop) are
listed apart: only a repeated keyword catches them. So are defensive bailouts (`else-pop`,
`(?=\S)` + `fail`) of contexts entered only by a lookahead at a token they consume
(guaranteed() of bailout_audit.py, sublime-syntax-dev): no code reaches them, they serve
syntaxes injecting rules. Bailouts of any other context are UNCAUGHT: add a fixture with the
incomplete construct. --verbose prints every mutation. Exit 1 if anything is uncaught
(`before` does not count). The package needs no git repository unless --diff or --base is
used.
Legacy form: mutate.py <runner_dir> <package_dir> <line regex> [--sub TEXT] [--files GLOB]
"""
import collections, concurrent.futures as cf, fnmatch, hashlib, json, os, re, shutil, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)

a = sys.argv[1:]
VALUED = ('--sub', '--files', '--lines', '--context', '--with', '--jobs', '--diff', '--timeout', '--resume', '--base')
opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
# --diff takes an optional REV: only a following word naming a git revision
rev_arg = None
if '--diff' in a:
    nxt = opt('--diff')
    if nxt and not nxt.startswith('--') and not os.path.isdir(nxt) and re.match(r'^[\w./~^@{}-]+$', nxt):
        rev_arg = nxt
# --callers takes an optional number
callers = '--callers' in a and (int(opt('--callers')) if (opt('--callers') or '').isdigit() else 40)
pos = [x for i, x in enumerate(a) if not x.startswith('--')
       and not (i and a[i - 1] in VALUED and (a[i - 1] != '--diff' or x == rev_arg))
       and not (i and a[i - 1] == '--callers' and x.isdigit())]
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

in_git = bool(stlib.git(pkg, 'rev-parse', '--verify', '-q', 'HEAD', check=False).strip())
if (rev or '--base' in a) and not in_git:
    sys.exit('%s: --diff and --base need a git repository with a commit' % pkg)
if callers and not rev:
    sys.exit('--callers needs --diff')

HEADER = re.compile(r'^  [\w-]+:\s*$')
has_ipop = any('immediately-pop:' in open(os.path.join(pkg, f)).read() for f in files)


def context_of(lines, i):
    if next((l for l in reversed(lines[:i]) if re.match(r'\w', l)), '').startswith('variables:'):
        return 'variables'
    return next((lines[k].strip().rstrip(':') for k in range(i, -1, -1) if HEADER.match(lines[k])), '?')


def selected(f, lines):
    sel = set(range(1, len(lines) + 1))
    if rev:
        sel &= (stlib.added_lines if '--all-moved' in a else stlib.changed_syntax_lines)(pkg, rev, f)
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


# Sublime's engine matches a bare `(?!)` at the end of each line
NEVER = '(?!x)x'

def hollow(l, first):
    """a line of a pattern over several lines with nothing but its unbalanced brackets, so the
    pattern stays valid; None: delete it"""
    s, opened, closed = l.strip(), [], 0
    flags = re.match(r'(?:\(\?[imsx]+\))?', s)[0]
    for m in re.finditer(r'\\.|\[\^?\]?(?:\\.|\[:\w+:\]|[^\]\\])*\]|\((?:\?(?:[imsx-]*:|<?[=!]|>))?|\)', s[len(flags):]):
        if m[0][0] == '(':
            opened.append(m[0])
        elif m[0] == ')':
            closed, opened = closed + (not opened), opened[:-1]
    if not (opened or closed or flags or first):
        return None
    parts = [NEVER + ' )'] * closed + opened + [NEVER] * (not closed or bool(opened))
    return l[:len(l) - len(l.lstrip())] + flags + '| ' * s.startswith('|') + ' '.join(parts)


def block_lines(lines):
    """{line number: is it the first one} of the patterns over several lines"""
    out, depth, first = {}, None, False
    for i, l in enumerate(lines, 1):
        ind = len(l) - len(l.lstrip())
        if depth is not None and (ind > depth or not l.strip()):
            if l.strip() and not l.lstrip().startswith('#'):
                out[i], first = first, False
        else:
            m = re.match(r'\s*(?:- )?[\w-]+:\s*[|>][+-]?\s*(?:#.*)?$', l)
            depth, first = (ind, True) if m else (None, False)
    return out


def below(lines, n):
    """number of lines of the block below the key in line n: deeper ones, or the entries of a
    list at the same depth"""
    l = lines[n - 1]
    ind, k = len(re.match(r'\s*(?:- )?', l)[0]), n
    while k < len(lines):
        x = lines[k]
        d = len(x) - len(x.lstrip())
        if x.strip() and not (d > ind or d == ind and x.lstrip().startswith('- ')):
            break
        k += 1
    while k > n and (not lines[k - 1].strip() or lines[k - 1].lstrip().startswith('#')):
        k -= 1
    return k - n


def rule_rest(lines, n):
    """number of lines of the rule starting with `- match:` in line n behind it"""
    ind, k = len(lines[n - 1]) - len(lines[n - 1].lstrip()), n
    while k < len(lines) and lines[k].strip() and len(lines[k]) - len(lines[k].lstrip()) > ind and (
            not lines[k].lstrip().startswith('#')):
        k += 1
    return k - n


def only_rule(lines, n, rest=0):
    """is line n, with the `rest` lines behind it, the only one of its context?"""
    k = next((k for k in range(n - 2, -1, -1) if lines[k].strip() and not lines[k].lstrip().startswith('#')), -1)
    if k < 0 or not HEADER.match(lines[k]):
        return False
    k = next((k for k in range(n + rest, len(lines)) if lines[k].strip() and not lines[k].lstrip().startswith('#')), None)
    return k is None or not lines[k].startswith('    ')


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
        return ind + (m.group(1) or '') + m.group(2) + ": '%s'" % NEVER, 'never-match'
    m = re.match(r'^(- )?(scope|meta_scope|meta_content_scope|embed_scope):', s)
    if m:
        return ind + (m.group(1) or '') + m.group(2) + ': mutant.dummy', 'dummy-scope'
    if re.match(r'^\d+:\s*\S', s):
        return ind + s.split(':')[0] + ': mutant.dummy', 'dummy-capture'
    if re.match(r'^(- )?meta_include_prototype:\s*false', s):
        return l.replace('false', 'true'), 'prototype-on'
    if re.match(r'^(- )?(captures|escape_captures|branch):\s*(#.*)?$', s):
        return None  # without its block the syntax does not load: each entry is mutated
    m = re.match(r'^(- )?set:', s)
    if m:
        return ind + (m.group(1) or '') + 'pop: 1', 'set->pop'
    if re.match(r'^- [\w-]+$', s) and s != '- immediately-pop':
        return (ind + '- immediately-pop', 'chain->immediately-pop') if has_ipop else (None, 'delete')
    if in_vars and re.match(r'^[\w-]+:\s*\S', s) and l.startswith('  ') and not l.startswith('   '):
        name, _, val = s.partition(':')
        if val.strip() in ('|', '|-', '>', '>-'):
            return None
        return ind + name + ": '%s'" % NEVER, 'never-variable'
    return None, 'delete'


def caller_lines():
    """{file: line numbers} referring to the contexts whose rules changed since `rev`, and those"""
    new = {f: open(os.path.join(pkg, f), encoding='utf-8').read() for f in files}
    touched = set()
    for f in files:
        was = stlib.context_bodies(stlib.git(pkg, 'show', '%s:./%s' % (rev, f), check=False))
        now = stlib.context_bodies(new[f])
        rules = lambda b: [t for _, t in b]
        touched |= {c for c in now if c in was and rules(was[c]) != rules(now[c])}
    # an entry of a list, `push: a`, `set: [a, b]`, `- include: a`
    ref = re.compile(r'^\s*(?:- )?(?:(?:push|set|include|branch|embed):\s*)?\[?\s*([\w-]+(?:\s*,\s*[\w-]+)*)\s*\]?\s*(?:#.*)?$')
    hits = collections.defaultdict(list)
    for f in files:
        for n, l in enumerate(new[f].split('\n'), 1):
            m = ref.match(l) if l.startswith('    ') else None
            for c in set(re.split(r'\s*,\s*', m[1])) & touched if m else ():
                hits[c].append((f, n))
    res = collections.defaultdict(set)
    for c in sorted(hits):
        if len(hits[c]) > callers:
            print('callers: %d lines refer to %s, not checked (--callers %d)' % (len(hits[c]), c, len(hits[c])))
            continue
        for f, n in hits[c]:
            res[f].add(n)
    return res


called = caller_lines() if callers else {}
jobs = []
for f in files:
    orig = open(os.path.join(pkg, f)).read()
    lines = orig.split('\n')
    vstart = next((i for i, l in enumerate(lines) if l.startswith('variables:')), len(lines))
    block = block_lines(lines) if not (legacy or '--delete' in a or rx and sub is not None) else {}
    if rev and not legacy and not {'--all-moved', '--delete', '--lines', '--context'} & set(a) and not rx:
        old = stlib.git(pkg, 'show', '%s:./%s' % (rev, f), check=False)
        for n, x, y in stlib.changed_variables(old, orig)[1]:
            l = lines[n - 1]
            jobs.append((f, n, 'variables', l[x:y], 'without the word', l[:x] + NEVER + l[y:], orig, 0))
    for n in sorted(set(selected(f, lines)) | called.get(f, set())):
        if context_of(lines, n - 1) == '?':  # name, scope, extensions: no test depends on them alone
            continue
        rest = 0
        if n in block:
            mu = hollow(lines[n - 1], block[n]), 'without the line'
        else:
            mu = mutation(lines[n - 1], n - 1 > vstart)
            if mu and mu[0] is None and re.match(r'\s*- match:', lines[n - 1]):
                rest = rule_rest(lines, n)
            if mu and mu[0] is None and n - 1 < vstart and only_rule(lines, n, rest):
                mu = "    - match: '%s'" % NEVER, mu[1]  # an empty context does not load
        if mu is None or (mu[0] or '').replace("'", '') == lines[n - 1].replace("'", ''):  # no-op
            continue
        new, kind = mu
        # `push:` with a list below it: the list would become text of the line above
        drop = rest or below(lines, n) if rest or kind != 'sub' and n not in block and re.match(
            r'\s*(- )?(push|set|branch|(escape_)?captures):\s*(#.*)?$', lines[n - 1]) else 0
        jobs.append((f, n, context_of(lines, n - 1), lines[n - 1].strip(), kind, new, orig, drop))
if not jobs:
    sys.exit('no lines selected%s' % (' (no changes since %s; use --lines/--context/<regex>)' % rev if rev else ''))

njobs = 1 if legacy else max(1, min(int(opt('--jobs', stlib.JOBS)), len(jobs)))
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
base = stlib.run_tests(runners[0])
if not base.ok:
    print('unmutated package is not green, mutations are meaningless:')
    print(stlib.summarize(base, 10))
    sys.exit(2)

# only the tests of syntaxes that see the mutated file can notice the mutation
tests = {t: stlib.header_syntax(open(os.path.join(pkg, t), encoding='utf-8').read()) for t in stlib.test_files(pkg)}
installed = {r: set(tests) for r in runners}


def needed_tests(f):
    if '--all-tests' in a or legacy:
        return set(tests)
    seen = stlib.affected_syntaxes(pkg, f)
    # a test without readable header always runs; no test at all: keep them all
    # (`Packages/<package>/<path>` -> <path>)
    return {t for t, syn in tests.items() if not syn or syn.split('/', 2)[-1] in seen} or set(tests)


needed = {f: needed_tests(f) for f in {j[0] for j in jobs}}


seconds = {t: base.seconds.get('%s/%s' % (os.path.basename(pkg), t.replace(os.sep, '/')), 0) for t in tests}
changed = {t for t in tests if in_git and stlib.added_lines(pkg, rev or 'HEAD', t)}
caught_by = {f: {} for f in needed}  # {line: test file}


def timeout(want):
    """a hung runner must not stall the check: scale the limit to the clean run"""
    return int(opt('--timeout', max(15, 10 * sum(seconds[t] for t in want))))


def verdict_of(r, f, n):
    """first_failure() of the mutated file `f`, the test files most likely to fail first."""
    left, steps = set(needed[f]), []
    with lock:
        near = min(caught_by[f], key=lambda k: abs(k - n), default=None)
        near = {caught_by[f][near]} if near else set()
    for want in (left,) if legacy else (near, changed, left):
        want = want & left
        if want:
            steps.append(want); left -= want
    # passing all once is not enough: very rarely a run passes by mistake
    for want in steps + [needed[f]]:
        if not legacy:
            install_tests(r, want)
        where = []
        verdict = stlib.first_failure(r, timeout(want), where=where, quiet=stlib.quiet_limit(seconds[t] for t in want))
        if verdict != 'ok':
            if where:
                with lock:
                    caught_by[f][n] = os.path.join(*where[0].split('/')[1:])
            break
    return verdict


def mutate(new, n, orig, drop=0):
    """The mutated file (built per run: thousands of copies would not fit into memory)."""
    lines = orig.split('\n')
    return '\n'.join(lines[:n - 1] + ([new] if new is not None else []) + lines[n + drop:])


def install_tests(r, want):
    dst = os.path.join(r, 'Data', 'Packages', os.path.basename(pkg))
    for t in installed[r] - want:
        os.unlink(os.path.join(dst, t))
    for t in want - installed[r]:
        shutil.copy(os.path.join(pkg, t), os.path.join(dst, t))
    installed[r] = set(want)


def one_shot(job):
    """`pop: 1` of a keyword rule in a context ending with else-pop: without it the context
    only waits for the next token, so mostly a repeated keyword tells the difference."""
    f, n, ctx, text, kind, new, orig, _ = job
    if text != 'pop: 1' or kind != 'delete':
        return False
    L = orig.split('\n')
    end = next((k for k in range(n, len(L)) if L[k].strip() and not L[k].startswith('    ')), len(L))
    body = [l.strip() for l in L[n:end] if l.strip() and not l.strip().startswith('#')]
    return bool(body) and body[-1] == '- include: else-pop'


def defensive(job):
    """The final bailout of a context whose entries guarantee a token it consumes."""
    f, n, ctx, text, kind, new, orig, _ = job
    L = orig.split('\n')
    # the rule the line belongs to: `fail:`, `pop:` follow their match
    head = next((L[k].strip() for k in range(n - 1, -1, -1) if L[k].strip().startswith('- ')), '')
    if head != r'- match: (?=\S)' and not re.match(r'- include: (?:else-pop|[\w-]+-else-fail)$', head):
        return False
    dev = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'sublime-syntax-dev', 'scripts')
    if not os.path.isdir(dev):
        return False
    if dev not in sys.path:
        sys.path.append(dev)
    with lock:
        try:
            import bailout_audit
        except ImportError:  # no PyYAML
            return False
        # dialects enter base contexts, too: every syntax having the context must agree
        having = [bailout_audit.model(os.path.join(pkg, x)) for x in sorted(stlib.affected_syntaxes(pkg, f))
                  if '/' not in x and os.path.exists(os.path.join(pkg, x))]
        having = [(c, v) for c, v in having if ctx in c and bailout_audit.entries(c, ctx)]
        return bool(having) and all(bailout_audit.guaranteed(c, v, ctx) for c, v in having)


# --resume: results of finished mutations, valid while syntaxes and tests stay the same
log, known = opt('--resume'), {}
if log:
    h = hashlib.sha1()
    for d in [pkg] + [os.path.abspath(w) for w in withs]:
        for root, dirs, fn in os.walk(d):
            dirs[:] = sorted(x for x in dirs if x != '.git')
            for x in sorted(fn):
                if x.endswith('.sublime-syntax') or x.startswith('syntax_test_'):
                    h.update(x.encode() + open(os.path.join(root, x), 'rb').read())
    state = h.hexdigest()
    if os.path.exists(log):
        for l in open(log):
            try:
                e = json.loads(l)
            except ValueError:  # cut off when the last run was killed
                continue
            if e['state'] == state:
                known[e['key']] = e['flag']
    logfile = open(log, 'a')

free = list(runners)
lock = threading.Lock()
started, done = time.time(), [0, 0]
FLAGS = {'fail': '', 'ok': 'UNCAUGHT', 'load': 'LOADERR', 'timeout': 'TIMEOUT', 'crash': 'TIMEOUT'}


def check(job):
    f, n, ctx, text, kind, new, orig, drop = job
    mutated = mutate(new, n, orig, drop)
    key = hashlib.sha1((f + '\0' + mutated).encode()).hexdigest() if log else None
    if key in known:
        with lock:
            done[0] += 1
        return job, known[key]
    with lock:
        r = free.pop()
    path = os.path.join(r, 'Data', 'Packages', os.path.basename(pkg), f)
    try:
        open(path, 'w').write(mutated)
        flag = FLAGS[verdict_of(r, f, n)]
    finally:
        open(path, 'w').write(orig)
        with lock:
            free.append(r)
    if flag == 'UNCAUGHT':
        flag = 'ONESHOT' if one_shot(job) else 'DEFENSIVE' if defensive(job) else flag
    with lock:
        done[0] += 1; done[1] += 1
        if log and flag != 'TIMEOUT':
            logfile.write(json.dumps({'state': state, 'key': key, 'flag': flag}) + '\n'); logfile.flush()
        if len(jobs) > 500 and done[1] % 250 == 0:
            rate = done[1] / (time.time() - started)
            print('%d of %d, %.1f/s, about %d min left' % (
                done[0], len(jobs), rate, (len(jobs) - done[0]) / rate / 60), file=sys.stderr, flush=True)
    return job, flag


results = []
with cf.ThreadPoolExecutor(njobs) as ex:
    # those with the most tests first: no long run is left over at the end
    order = sorted(jobs, key=lambda j: -sum(seconds[t] for t in needed[j[0]]))
    futures = {id(j): ex.submit(check, j) for j in order}
    for job, flag in (futures[id(j)].result() for j in jobs):
        results.append((job, flag))
        f, n, ctx, text, kind = job[:5]
        if '--verbose' in a or flag == 'UNCAUGHT' and '--base' not in a:
            print('%-8s %s:%d [%s] %s  (%s)' % (flag or 'caught', f, n, ctx, text[:60], kind), flush=True)


def where_in(text, ctx, line, nth):
    """the number of the nth line `line` of context `ctx`"""
    L = text.split('\n')
    hits = [i + 1 for i, l in enumerate(L) if l.strip() == line and context_of(L, i) == ctx]
    return hits[nth] if nth < len(hits) else None


def uncaught_at(base_rev):
    """indexes of the uncaught results which are uncaught with the syntaxes and tests of a revision"""
    old = stlib.export_rev(pkg, base_rev, os.path.join(stlib.auto_runner('mut-src', pkg), os.path.basename(pkg)))
    want = collections.defaultdict(dict)  # {file: {line at REV: index}}
    for i, (job, flag) in enumerate(results):
        f, n, ctx, text = job[:4]
        if flag != 'UNCAUGHT' or not os.path.exists(os.path.join(old, f)):
            continue
        L = job[6].split('\n')
        nth = sum(1 for k in range(n - 1) if L[k].strip() == text and context_of(L, k) == ctx)
        k = where_in(open(os.path.join(old, f), encoding='utf-8').read(), ctx, text, nth)
        if k:
            want[f][k] = i
    res = set()
    for f, lines in want.items():
        args = [sys.executable, '-I', os.path.abspath(__file__), old, '--files', f, '--lines', ','.join(map(str, lines))]
        for w in withs:
            args += ['--with', w]
        p = subprocess.run(args + [x for x in ('--delete', '--all-tests') if x in a], capture_output=True, text=True)
        if p.returncode not in (0, 1) or 'mutations ' not in p.stdout:
            print('--base %s: %s not compared: %s' % (base_rev, f, (p.stdout + p.stderr).strip()[-300:]))
            continue
        for k in re.findall(r'^UNCAUGHT %s:(\d+) ' % re.escape(f), p.stdout, re.M):
            res.add(lines[int(k)])
    return res


if '--base' in a:
    before = uncaught_at(opt('--base'))
    results = [(j, 'BEFORE' if i in before else x) for i, (j, x) in enumerate(results)]
    if '--verbose' not in a:
        for (f, n, ctx, text, kind, *_), flag in sorted(results, key=lambda x: x[1] == 'BEFORE'):
            if flag in ('UNCAUGHT', 'BEFORE'):
                print('%s %s:%d [%s] %s  (%s)' % ('UNCAUGHT' if flag == 'UNCAUGHT' else 'before  ', f, n, ctx, text[:60], kind))
cnt = lambda *fl: sum(1 for _, x in results if x in fl)
for flag, note in (('ONESHOT', 'one-shot keyword pops, uncaught (acceptable)'), ('DEFENSIVE', 'defensive bailouts, uncaught (acceptable: the entry guarantees the token)'),
                   ('LOADERR', 'load errors (not counted)'),
                   ('TIMEOUT', 'timeouts or crashes (not counted; an endless loop?)')):
    hits = ['%s:%d' % (j[0], j[1]) for j, x in results if x == flag]
    if hits and '--verbose' not in a:
        print('%s: %s' % (note, ', '.join(hits)))
print('mutations %d: caught %d, uncaught %d%s, one-shot %d, defensive %d, load errors %d, timeouts %d' % (
    len(results), cnt(''), cnt('UNCAUGHT'), ' (and %d uncaught at %s)' % (cnt('BEFORE'), opt('--base')) if cnt('BEFORE') else '', cnt('ONESHOT'), cnt('DEFENSIVE'), cnt('LOADERR'), cnt('TIMEOUT')))
sys.exit(1 if cnt('UNCAUGHT') else 0)
