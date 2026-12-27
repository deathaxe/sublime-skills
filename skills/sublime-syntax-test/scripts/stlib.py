"""stlib.py: shared helpers of the syntax test scripts (import only).

Runners: a runner is a folder holding the `syntax_tests` binary and `Data/Packages`.
`make_runner` creates one from the runner archive (env `ST_SYNTAX_TESTS_TAR`, default
~/.cache/st-syntax-tests/st.tar.xz; downloaded from URL if missing) and fills it with
packages: linked (read-only use) or copied (mutations). Scripts create their own runners
below AUTO (~/.cache/st-syntax-tests/auto/<purpose>-<package>), so callers need none.

Windows: `syntax_tests` is a Linux binary, so it runs inside WSL (`wsl.exe`, any Linux
distribution with tar and xz). Runners stay on the Windows file system; extracting the
archive, linking and removing packages and running the tests go through WSL, so the
links are Linux symlinks the runner can follow. Files the scripts write (copies, dumps,
mutants) use plain Windows paths.

Parallel runs: the binary runs its tests on one core. Every run of it (and every audit of
check.py) holds a slot(): there is one per core, shared by all scripts and sessions of the
machine (env ST_SYNTAX_TESTS_JOBS: another number). So scripts start all work they have at
once, without overloading the machine or leaving cores idle. run_tests() splits the tests of
a runner over several processes, a Dumper makes several scope dumps at once, in processes.
"""
import collections, concurrent.futures, contextlib, functools, json, math, multiprocessing, os, random
import re, shutil, signal, subprocess, sys, tarfile, threading, time, urllib.request

CACHE = os.path.expanduser(os.environ.get('ST_SYNTAX_TESTS_CACHE', '~/.cache/st-syntax-tests'))
TAR = os.path.expanduser(os.environ.get('ST_SYNTAX_TESTS_TAR', os.path.join(CACHE, 'st.tar.xz')))
AUTO = os.path.join(CACHE, 'auto')
URL = 'https://download.sublimetext.com/latest/dev/linux/x64/syntax_tests'
# Windows (also MSYS/Cygwin Pythons, which report POSIX but cannot run the Linux binary);
# ST_SYNTAX_TESTS_WSL=1|0 forces the choice
WINDOWS = (os.environ.get('ST_SYNTAX_TESTS_WSL') == '1' if 'ST_SYNTAX_TESTS_WSL' in os.environ
           else os.name == 'nt' or sys.platform in ('cygwin', 'msys'))
JOBS = int(os.environ.get('ST_SYNTAX_TESTS_JOBS') or 0) or (
    len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count() or 1)
_wslpaths = {}

if hasattr(os, 'nice') and os.nice(0) < 5:  # leave the desktop responsive (inherited by all runs)
    os.nice(5 - os.nice(0))


def wsl(*cmd, check=True, timeout=None):
    """Run a command inside WSL (Windows only)."""
    if not shutil.which('wsl.exe'):
        raise SystemExit('syntax_tests is a Linux binary: on Windows it needs WSL (`wsl --install`, '
                         'then a distribution with tar and xz)')
    p = subprocess.run(['wsl.exe', '--exec'] + list(cmd), capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=timeout)
    if check and p.returncode:
        raise SystemExit('wsl %s: %s' % (' '.join(cmd), (p.stderr or p.stdout).strip()))
    return p


def to_wsl(p):
    """The WSL path of a Windows path (which need not exist yet: its parent is translated)."""
    p = os.path.abspath(p)
    if p not in _wslpaths:
        head, tail = os.path.split(p)
        if not os.path.exists(p) and tail:
            _wslpaths[p] = to_wsl(head).rstrip('/') + '/' + tail
        else:
            _wslpaths[p] = wsl('wslpath', '-a', p).stdout.strip()
    return _wslpaths[p]


def runner_cmd(runner):
    """(argv, cwd) that run the tests of a runner, through WSL on Windows."""
    if WINDOWS:
        return ['wsl.exe', '--cd', to_wsl(runner), '--exec', './syntax_tests'], None
    return ['./syntax_tests'], runner

def usage(doc, minargs=1):
    """Print the script's docstring for --help / -h or too few arguments."""
    if '--help' in sys.argv or '-h' in sys.argv or len(sys.argv) <= minargs:
        print(doc.strip())
        sys.exit(0)


Failure = collections.namedtuple('Failure', 'file line col aline assertion actual message')


class Result:
    def __init__(self, rc, out, timed_out=False):
        self.rc, self.out, self.timed_out = rc, out, timed_out
        self.missing = 0  # test files a shard should have run, but did not
        self.seconds = {}  # {'<package>/<test file>': duration}, by run_tests()

    @functools.cached_property
    def files(self):
        return re.findall(r'^Running: (\S+)', self.out, re.M)

    @functools.cached_property
    def load_errors(self):
        return sorted(set(
            re.findall(r'^(?:error parsing lexer|Error loading syntax file)[^\n]*', self.out, re.M)
            + re.findall(r'^error: failed to load[^\n]*', self.out, re.M)))

    @functools.cached_property
    def failures(self):  # on demand: takes long for scope dumps
        return parse_failures(self.out)

    @property
    def ok(self):
        return self.rc == 0 and not self.timed_out and not self.load_errors and not self.missing


def parse_failures(out):
    res = []
    for block in re.split(r'\n(?=\S+syntax_test_\S+:\d+:\d+\n)', out):
        m = re.match(r'(\S*?(syntax_test_[^:\s]+)):(\d+):(\d+)\n(error: [^\n]*)', block)
        if not m:
            continue
        # line numbers are right-aligned: ` 9 | code` above `10 | assertion`
        rows = re.findall(r'^\s*(\d+) \| (.*)$', block, re.M)
        aline, assertion = (int(rows[1][0]), rows[1][1]) if len(rows) > 1 else (None, '')
        actual = [s.strip() for s in re.findall(r'^\s+\|\s*\^+ (.*)$', block.split('actual:', 1)[-1], re.M)]
        res.append(Failure(m.group(2), int(m.group(3)), int(m.group(4)), aline, assertion.strip(),
                           actual, m.group(5)))
    return res


def ensure_tar():
    if not os.path.exists(TAR):
        os.makedirs(os.path.dirname(TAR), exist_ok=True)
        urllib.request.urlretrieve(URL, TAR)
    return TAR


def embedded_packages(pkg):
    """Sibling package folders (next to `pkg`) defining the scopes that the syntaxes of
    `pkg` embed or include (`scope:source.regexp`), transitively; Default is the runner's.
    A runner without them spins or fails on load, so link them (`--with`)."""
    pkg = os.path.abspath(pkg)
    root = os.path.dirname(pkg)
    ref = re.compile(r'\bscope:([\w.+-]+)')
    top = re.compile(r'^scope:\s*([\w.+-]+)', re.M)

    def syntaxes(d):
        for dp, dn, fn in os.walk(d):
            dn[:] = [x for x in dn if not x.startswith('.')]
            for f in fn:
                if f.endswith('.sublime-syntax'):
                    yield os.path.join(dp, f)

    owner = {}
    for d in sorted(os.listdir(root)):
        full = os.path.join(root, d)
        if d.startswith('.') or d == 'Default' or not os.path.isdir(full):
            continue
        for f in syntaxes(full):
            try:
                m = top.search(open(f, encoding='utf-8').read())
            except (OSError, UnicodeDecodeError):
                continue
            if m:
                owner.setdefault(m.group(1), full)
    out, todo, seen = [], [pkg], {pkg}
    while todo:
        d = todo.pop()
        for f in syntaxes(d):
            for sc in ref.findall(open(f, encoding='utf-8').read()):
                o = owner.get(sc)
                if o and o not in seen:
                    seen.add(o); out.append(o); todo.append(o)
    return out


def auto_withs(pkg, withs, argv):
    """`withs` plus the embedded packages of `pkg` (unless --no-auto-with in argv)."""
    if '--no-auto-with' in argv:
        return list(withs)
    have = {os.path.basename(os.path.abspath(w)) for w in withs}
    return list(withs) + [d for d in embedded_packages(pkg) if os.path.basename(d) not in have]


def make_runner(path, link=(), copy=(), bare=(), fresh_packages=True):
    """Create a runner at `path` (extract the archive once) and install packages:
    `link` folders are symlinked, `copy` folders copied without .git, `bare` ones without
    their syntax tests too: a runner always runs every test it holds, scope dumps need none
    of them. Other packages (except Default) are removed when `fresh_packages`."""
    if not os.path.exists(os.path.join(path, 'syntax_tests')):
        os.makedirs(path, exist_ok=True)
        if WINDOWS:  # tar in WSL keeps the binary executable for the Linux side
            wsl('tar', '-xJf', to_wsl(ensure_tar()), '-C', to_wsl(path), '--strip-components=1')
        else:
            with tarfile.open(ensure_tar()) as t:
                for mbr in t.getmembers():
                    parts = mbr.name.split('/', 1)
                    if len(parts) < 2 or not parts[1]:
                        continue
                    mbr.name = parts[1]
                    t.extract(mbr, path)
    pk = os.path.join(path, 'Data', 'Packages')
    os.makedirs(pk, exist_ok=True)
    want = {os.path.basename(os.path.abspath(p)) for p in [*link, *copy, *bare]}
    if fresh_packages:
        for n in os.listdir(pk):
            if n not in ('Default',) and n not in want:
                rm(os.path.join(pk, n))
    for p in link:
        d = os.path.join(pk, os.path.basename(os.path.abspath(p)))
        rm(d)
        if WINDOWS:  # a Linux symlink, created by WSL: the runner follows it, Windows need not
            wsl('ln', '-sfn', to_wsl(p), to_wsl(d))
        else:
            os.symlink(os.path.abspath(p), d)
    for p in [*copy, *bare]:
        d = os.path.join(pk, os.path.basename(os.path.abspath(p)))
        rm(d)
        skip = ('.git',) if p in copy else ('.git', 'syntax_test_*')
        shutil.copytree(p, d, ignore=shutil.ignore_patterns(*skip), symlinks=True)
    return path


def rm(p):
    if WINDOWS and os.path.lexists(p):
        # links made by WSL are reparse points Windows tools may not remove
        wsl('rm', '-rf', to_wsl(p))
    elif os.path.islink(p) or os.path.isfile(p):
        os.unlink(p)
    elif os.path.isdir(p):
        shutil.rmtree(p)


_locks = {}
_locks_guard = threading.Lock()


def lock_runner(runner):
    """Hold an exclusive lock on a runner until the process exits: two runs of one script on
    one package (parallel agents or sessions) would otherwise rebuild the runner under each
    other and report bogus results; the second run waits for the first."""
    with _locks_guard:
        if runner not in _locks:
            _locks[runner] = _take_lock(runner)


def _try_lock(f):
    """Lock an open file without waiting: False when somebody else holds it."""
    try:
        import fcntl
    except ImportError:  # Windows
        import msvcrt
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _take_lock(runner):
    os.makedirs(os.path.dirname(runner), exist_ok=True)
    f = open(runner + '.lock', 'a+')
    told = False
    while not _try_lock(f):
        if not told:
            print('waiting for %s (in use by another run)' % os.path.basename(runner),
                  file=sys.stderr, flush=True)
            told = True
        time.sleep(0.2)
    return f


_held = threading.local()
SPARE = 500  # MB: twice the need of a usual run, the full runner's take a bit more


def _available():
    try:
        with open('/proc/meminfo') as f:
            return int(re.search(r'MemAvailable:\s+(\d+)', f.read())[1]) // 1024
    except (OSError, TypeError):  # not Linux
        return JOBS * SPARE


@contextlib.contextmanager
def slot():
    """Hold one of the JOBS slots of the machine while keeping a core busy, waiting for a free
    one. A slot is a locked file: it is free again when its process ends, however it does. With
    little memory left only the first ones are given. Reentrant within a thread."""
    if getattr(_held, 'slot', False):
        yield
        return
    folder = os.path.join(CACHE, 'slots')
    os.makedirs(folder, exist_ok=True)
    got = None
    while not got:
        for k in range(max(1, min(JOBS, _available() // SPARE))):
            f = open(os.path.join(folder, str(k)), 'a+')
            if _try_lock(f):
                got = f
                break
            f.close()
        else:
            time.sleep(random.uniform(0.02, 0.06))
    _held.slot = True
    try:
        yield
    finally:
        _held.slot = False
        got.close()


@contextlib.contextmanager
def all_slots():
    """Hold every slot of the machine: for measurements, which other runs would distort."""
    folder = os.path.join(CACHE, 'slots')
    os.makedirs(folder, exist_ok=True)
    held = []
    try:
        for k in range(JOBS):  # in this order, so two callers can't deadlock
            f = open(os.path.join(folder, str(k)), 'a+')
            while not _try_lock(f):
                time.sleep(random.uniform(0.02, 0.06))
            held.append(f)
        yield
    finally:
        for f in held:
            f.close()


def auto_runner(purpose, pkg):
    # one runner per package path: parallel sessions on equally named packages must not share;
    # runs on the same package path take turns (lock held until exit)
    import hashlib
    p = os.path.abspath(pkg)
    runner = os.path.join(AUTO, '%s-%s-%s' % (purpose, re.sub(r'\W+', '_', os.path.basename(p)),
                                              hashlib.sha1(p.encode()).hexdigest()[:8]))
    lock_runner(runner)
    return runner


TIMEOUT = int(os.environ.get('ST_SYNTAX_TESTS_TIMEOUT', 120))  # seconds per attempt


def run(runner, timeout=None, retries=1, first=None):
    """Run the tests of a runner in one process. The binary hangs sporadically (futex wait, or
    one thread spinning) or crashes: a run is stopped after `timeout` seconds and repeated
    `retries` times. `first`: shorter limit of all attempts but the last, for runs known to be
    quick. The result of a run that never finished has `timed_out` set: its output is
    incomplete."""
    cmd, cwd = runner_cmd(runner)
    limit = timeout or TIMEOUT
    for left in range(retries, -1, -1):
        timeout = min(first or limit, limit) if left else limit
        try:
            with slot():
                p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                                   errors='replace', timeout=timeout)
            if not _crashed(p.returncode) or not left:
                return Result(p.returncode, p.stdout + p.stderr)
            what = 'crashed'
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b'').decode(errors='replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
            what = 'stopped after %ds' % round(timeout)
        print('syntax_tests %s in %s%s' % (what, os.path.basename(runner), ', trying again' if left else ''),
              file=sys.stderr, flush=True)
    return Result(-1, out, timed_out=True)


def _crashed(rc):
    return rc < 0 or rc in (134, 139)  # by a signal, also as told by a shell or WSL


def _stream(runner, timeout, stop=lambda line: None, quiet=None):
    """Run the tests once, reading the output line by line: (exit code or None at a time
    limit, output, {test: seconds}, verdict). The run ends as soon as `stop(line)` returns a
    verdict. `quiet`: seconds without output (it tells each test it starts) meaning a hang;
    before the first test, where most hangs happen, 3 are enough: loading takes 0.3."""
    cmd, cwd = runner_cmd(runner)
    live = not WINDOWS and shutil.which('stdbuf')  # else the output arrives in one piece at the end
    if live:
        cmd = ['stdbuf', '-oL'] + cmd
    else:
        quiet = None
    lines, starts, verdict = [], [], None
    with slot():
        t0 = time.time()
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding='utf-8', errors='replace')
        late, over, seen = threading.Event(), threading.Event(), [time.monotonic()]

        def watch(end=time.monotonic() + (timeout or TIMEOUT)):
            while not over.wait(0.5):
                now = time.monotonic()
                if now > end or quiet and now > seen[0] + (quiet if starts else min(quiet, 3)):
                    late.set(); p.kill()
                    return

        threading.Thread(target=watch, daemon=True).start()
        try:
            for l in p.stdout:
                lines.append(l); seen[0] = time.monotonic()
                if l.startswith('Running: '):
                    starts.append((time.time(), _test_name(l[9:].rstrip('\n'))))
                verdict = stop(l)
                if verdict:
                    p.kill()
                    break
            p.wait()
        finally:
            over.set(); p.stdout.close()
    ends = [t for t, _ in starts[1:]] + [time.time()]
    seconds = {name: end - t if live else (ends[-1] - t0) / len(starts) for (t, name), end in zip(starts, ends)}
    return None if late.is_set() else p.returncode, ''.join(lines), seconds, verdict


def quiet_limit(seconds):
    """Seconds without output telling a hung run, by the durations of its test files. Only a
    reason to try again: the last attempt gets all the time."""
    return max([5] + [10 * s for s in seconds])


def first_failure(runner, timeout=None, retries=1, where=None, quiet=20):
    """'fail' as soon as one assertion fails (the rest of the run is skipped), 'load' on a
    load error, 'ok' when all tests pass, 'crash' or 'timeout' when no attempt finished.
    `where`: a list getting the failing test file (`<package>/<path>`); `quiet`: quiet_limit()."""
    for left in range(retries, -1, -1):
        at = None

        def stop(l):
            nonlocal at
            if re.match(r'(error parsing lexer|Error loading syntax file|error: failed to load)', l):
                return 'load'
            if at and l.startswith('error: '):
                return 'fail'
            at = re.match(r'(.*syntax_test_.*):\d+:\d+$', l)

        rc, _, _, verdict = _stream(runner, timeout, stop, quiet if left else None)
        if verdict == 'fail' and where is not None:
            where.append(_test_name(at[1]))
        if verdict:
            return verdict
        if rc == 0:
            return 'ok'
        # an exit code without a recognized failure is neither a passed nor a failed test
        verdict = 'timeout' if rc is None else 'crash'
        print('syntax_tests: %s in %s%s' % (verdict, os.path.basename(runner), ', trying again' if left else ''),
              file=sys.stderr, flush=True)
    return verdict


def _test_name(path):
    return path.replace('\\', '/').split('/Data/Packages/')[-1]


# --- shards ------------------------------------------------------------------------

DURATIONS = os.path.join(CACHE, 'durations.json')  # seconds of each test file in earlier runs


def _durations(add=None):
    try:
        with open(DURATIONS) as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    if add:
        known.update((t, round((known.get(t, s) + s) / 2, 3)) for t, s in add.items())
        tmp = '%s.%d' % (DURATIONS, os.getpid())
        with open(tmp, 'w') as f:
            json.dump(known, f, indent=0, sort_keys=True)
        os.replace(tmp, DURATIONS)
    return known


def shard_tests(tests, jobs, known):
    """Distribute tests ({'<package>/<path>': file}) over at most `jobs` processes, as lists.
    Tests of a package share compiled syntaxes: they stay together unless they exceed a fair
    share. `known`: their durations in earlier runs."""
    cost = {t: known.get(t) or 0.05 + os.path.getsize(p) / 5e6 for t, p in tests.items()}
    total = sum(cost.values())
    jobs = max(1, min(jobs, len(tests), math.ceil(total / 0.5)))  # (a process takes 0.1 s to start)
    groups = {}
    for t in tests:
        groups.setdefault(t.split('/')[0], []).append(t)
    units = []
    for g in groups.values():
        units += [g] if sum(cost[t] for t in g) <= total / jobs else [[t] for t in g]
    load = [[0, []] for _ in range(jobs)]
    for u in sorted(units, key=lambda u: -sum(cost[t] for t in u)):  # longest first
        least = min(load, key=lambda x: x[0])
        least[0] += sum(cost[t] for t in u)
        least[1] += u
    return [ts for _, ts in load]


def mirror(src, dst, tests, keep):
    """Recreate a package folder at `dst` with links to its files, without the test files
    (`tests`: all of them, as paths) not in `keep`."""
    inner = {d for t in tests for d in _parents(t, src)}
    todo = [(src, dst)]
    while todo:
        a, b = todo.pop()
        os.makedirs(b)
        for e in os.scandir(a):
            if e.path in inner:
                todo.append((e.path, os.path.join(b, e.name)))
            elif e.name != '.git' and (e.path not in tests or e.path in keep):
                os.symlink(e.path, os.path.join(b, e.name))


def _parents(path, top):
    while len(path) > len(top):
        path = os.path.dirname(path)
        yield path


def run_tests(runner, timeout=None, jobs=None):
    """Run the tests of a runner like run(), but split over up to `jobs` (default JOBS)
    processes, each in a runner of its own with all packages, but only its share of the test
    files. The results are merged; `missing` counts test files which were not run. On Windows
    it is always one process: the runners would need copies of all packages."""
    runner = os.path.abspath(runner)
    pk = os.path.join(runner, 'Data', 'Packages')
    pkgs = {n: os.path.realpath(os.path.join(pk, n)) for n in os.listdir(pk) if os.path.isdir(os.path.join(pk, n))}
    tests = {'%s/%s' % (n, t.replace(os.sep, '/')): os.path.join(p, t)
             for n, p in sorted(pkgs.items()) for t in test_files(p)}
    known = _durations()
    parts = shard_tests(tests, 1 if WINDOWS else jobs or JOBS, known)
    base = auto_runner('shard', runner) if len(parts) > 1 else None

    def one(k):
        r = runner
        if base:
            r = make_runner('%s-%d' % (base, k), fresh_packages=False)
            own = os.path.join(r, 'Data', 'Packages')
            for n in set(os.listdir(own)) | set(pkgs):
                rm(os.path.join(own, n))
            for n, p in pkgs.items():
                mirror(p, os.path.join(own, n), {f for t, f in tests.items() if t.startswith(n + '/')},
                       {tests[t] for t in parts[k]})
        for left in (1, 0):
            rc, out, seconds, _ = _stream(r, timeout, quiet=quiet_limit(known.get(t, 2) for t in parts[k]) if left else None)
            if rc is not None and not _crashed(rc):
                break
            print('syntax_tests %s in %s%s' % ('stopped' if rc is None else 'crashed', os.path.basename(r),
                                               ', trying again' if left else ''), file=sys.stderr, flush=True)
        return rc, out, seconds

    with concurrent.futures.ThreadPoolExecutor(len(parts)) as ex:
        done = list(ex.map(one, range(len(parts))))
    codes = [rc for rc, _, _ in done]
    hung = None in codes
    res = Result(-1 if hung else next((rc for rc in codes if rc), 0), '\n'.join(o for _, o, _ in done), timed_out=hung)
    res.seconds = {t: s for _, _, seconds in done for t, s in seconds.items()}
    res.missing = len(set(tests) - set(res.seconds))
    if res.ok:
        _durations(res.seconds)
    return res


def total_summary(summaries, limit=20):
    """The kinds of change of the diff_summary() of several files as report lines, to be printed
    first; nothing for a single one."""
    chars, files = collections.Counter(), collections.Counter()
    for s in summaries:
        for n, add, rem, _ in s:
            chars[add, rem] += n
            files[add, rem] += 1
    if sum(map(bool, summaries)) < 2:
        return []
    out = ['all files: %d kinds of change' % len(chars)]
    out += ['  %5d %s %s | in %d files' % ((n,) + kind + (files[kind],)) for kind, n in chars.most_common(limit)]
    return out + ['  ... %d more kinds' % (len(chars) - limit)] * (len(chars) > limit)


def short_scopes(stack, base=True):
    """Drop the base scope (source.x / text.x) of an actual stack."""
    s = stack.split()
    return ' '.join(s[1:] if base and s and re.match(r'(source|text)\.', s[0]) else s)


def summarize(res, limit=30):
    """Compact report: status line, load errors, one line per failing assertion."""
    out = []
    status = 'TIMEOUT' if res.timed_out else ('ok' if res.ok else 'FAILED')
    out.append('%s: exit %s, %d test files, %d failing assertions%s' % (
        status, res.rc, len(res.files), len(res.failures),
        ', %d load errors' % len(res.load_errors) if res.load_errors else ''))
    if res.missing:
        out.append('  %d test files did not run' % res.missing)
    for e in res.load_errors:
        out.append('  LOAD ' + e[:200])
    for f in res.failures[:limit]:
        got = ' | '.join(short_scopes(a) for a in f.actual) or '-'
        out.append('  %s:%d:%d  [L%s] %s  => %s' % (f.file, f.line, f.col, f.aline, f.assertion[:90], got[:160]))
    if len(res.failures) > limit:
        rest = collections.Counter('%s:%d' % (f.file, f.line) for f in res.failures[limit:])
        out.append('  ... %d more on %s' % (len(res.failures) - limit,
                                              ', '.join('%s(%d)' % kv for kv in rest.most_common(12))))
    return '\n'.join(out)


# --- git ---------------------------------------------------------------------

def git(pkg, *args, check=True):
    p = subprocess.run(['git', '-C', pkg] + list(args), capture_output=True, text=True)
    if check and p.returncode:
        raise SystemExit('git %s: %s' % (' '.join(args), p.stderr.strip()))
    return p.stdout


def git_prefix(pkg):
    """Path of the package folder inside its repository ('' at the root)."""
    return git(pkg, 'rev-parse', '--show-prefix').strip()


def export_rev(pkg, rev, dst):
    """Write the package folder as of `rev` to `dst` (a plain folder)."""
    rm(dst)
    os.makedirs(dst)
    pre = git_prefix(pkg)
    names = git(pkg, 'ls-tree', '-r', '--full-name', '--name-only', rev, '--', '.').split('\n')
    for n in filter(None, names):
        rel = n[len(pre):] if n.startswith(pre) else n
        p = subprocess.run(['git', '-C', pkg, 'show', '%s:%s' % (rev, n)], capture_output=True)
        if p.returncode:
            raise SystemExit('git show %s:%s: %s' % (rev, n, p.stderr.decode().strip()))
        data = p.stdout
        os.makedirs(os.path.dirname(os.path.join(dst, rel)) or dst, exist_ok=True)
        open(os.path.join(dst, rel), 'wb').write(data)
    return dst


def added_lines(pkg, rev, path):
    """1-based line numbers of `path` (relative to pkg) added or changed since `rev`."""
    d = git(pkg, 'diff', '-U0', rev, '--', path)
    res = set()
    for a, b in re.findall(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', d, re.M):
        res.update(range(int(a), int(a) + (int(b) if b != '' else 1)))
    if not d and not git(pkg, 'ls-files', '--', path).strip():  # untracked: all lines are new
        res = set(range(1, len(open(os.path.join(pkg, path)).read().split('\n')) + 1))
    return res


def context_bodies(text):
    """{context: [(line numbers, stripped line)]} of a syntax file, without comments and headers;
    a block scalar (a pattern over several lines) is one entry, whatever its line breaks"""
    res, name, inside, block = {}, None, False, None
    for i, l in enumerate(text.split('\n'), 1):
        if re.match(r'\w', l):
            inside, name = l.startswith('contexts:'), None
        m = re.match(r'  ([\w-]+):', l) if inside else None
        if m:
            name, block = m[1], None
            res[name] = []
        elif name and l.strip():
            depth = len(l) - len(l.lstrip())
            if block is not None and depth > block:
                lines, t = res[name].pop()
                res[name].append((lines + (i,), t + re.sub(r'\s+', '', l)))
            elif not l.lstrip().startswith('#'):
                block = depth if re.search(r':\s+[|>][+-]?\s*(?:#.*)?$', l) else None
                res[name].append(((i,), l.strip()))
    return res


def _variables(text):
    """({name: value}, {name: [line numbers]}) of the variables of a syntax text"""
    import yaml
    try:
        values = (yaml.load(text, Loader=getattr(yaml, 'CBaseLoader', yaml.BaseLoader)) or {}).get('variables') or {}
    except yaml.YAMLError:
        return {}, {}
    lines, name, inside = {}, None, False
    for i, l in enumerate(text.split('\n'), 1):
        if re.match(r'\w', l):
            inside, name = l.startswith('variables:'), None
        m = re.match(r'  ([\w-]+):', l) if inside else None
        name = m[1] if m else name if l.startswith('    ') else None
        if name:
            lines.setdefault(name, []).append(i)
    return {k: v for k, v in values.items() if isinstance(v, str)}, lines


def changed_variables(old, new, limit=20):
    """(lines, words) of the variables both syntax texts have, by meaning (needs the
    sublime-syntax-dev skill next to this one): the line numbers of those which differ in their
    notation at most or only in the words of a list; the words added to lists, up to `limit`
    each: [(line number, start, end)]"""
    dev = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'sublime-syntax-dev', 'scripts')
    if not os.path.isdir(dev):
        return set(), []
    if dev not in sys.path:
        sys.path.append(dev)
    import rxlib

    def words(v):
        """(flags of the group, {normalized: word}) of a list of alternatives"""
        g = rxlib.whole_group(rxlib.without_comments(v))
        if not g or not re.match(r'\(\?[ix]*:$', g[0]):
            raise rxlib.PatternError('no list')
        return 'i' in g[0], {repr(rxlib.tree(g[0] + w + ')')): w.strip() for w in rxlib.alternatives(g[1])}

    def find(name, w):
        for i in lines[name]:
            m = re.search(r'(?<=[|: (])' + re.escape(w) + r'(?=\s*(?:\||\)|$))', text[i - 1])
            if m:
                return i, m.start(), m.end()
        raise rxlib.PatternError('a word over several lines')

    (was, _), (now, lines), text = _variables(old), _variables(new), new.split('\n')
    done, added = set(), []
    for name in now.keys() & was.keys():
        try:
            if not rxlib.same(was[name], now[name]):
                (f, a), (g, b) = words(was[name]), words(now[name])
                found = [find(name, w) for k, w in b.items() if k not in a]
                if f != g or len(found) > limit:
                    continue
                added += found
        except rxlib.PatternError:
            continue
        done.update(lines[name])
    return done, sorted(added)


def changed_syntax_lines(pkg, rev, path):
    """added_lines() of a syntax file by content: contexts are compared by name, so sorting,
    moving or renaming one (the old one is gone, most lines are the same) changes nothing in
    it; the order of the rules within a context counts. Variables are compared by meaning; the
    words added to a list are not in the result, but in that of changed_variables()."""
    import difflib
    added = added_lines(pkg, rev, path)
    old = subprocess.run(['git', '-C', pkg, 'show', '%s:%s%s' % (rev, git_prefix(pkg), path)],
                         capture_output=True, text=True, encoding='utf-8')
    if old.returncode or not added:
        return added
    text = open(os.path.join(pkg, path), encoding='utf-8').read()
    was, now = context_bodies(old.stdout), context_bodies(text)
    gone = {n: [t for _, t in b] for n, b in was.items() if n not in now}
    res = added - {i for b in now.values() for n, _ in b for i in n} - changed_variables(old.stdout, text)[0]
    for name, body in now.items():
        lines = [t for _, t in body]
        if name in was:
            ref = [t for _, t in was[name]]
        else:
            ratio = lambda b: difflib.SequenceMatcher(None, b, lines, autojunk=False).ratio()
            best = max(gone, key=lambda n: ratio(gone[n]), default=None)
            ref = gone[best] if best and ratio(gone[best]) >= 0.6 else []
        if ref != lines:
            for tag, _, _, a, b in difflib.SequenceMatcher(None, ref, lines, autojunk=False).get_opcodes():
                if tag != 'equal':
                    res.update(i for n, _ in body[a:b] for i in n)
    return res


def test_files(pkg):
    res = []
    for root, dirs, files in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != '.git']
        res += [os.path.relpath(os.path.join(root, f), pkg) for f in files if f.startswith('syntax_test_')]
    return sorted(res)


def new_test_syntaxes(pkg, old):
    """Syntaxes below a `tests` folder of `pkg` (relative paths) missing in the tree `old`."""
    res = []
    for root, dirs, files in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != '.git']
        rel = os.path.relpath(root, pkg)
        if 'tests' in rel.split(os.sep):
            res += [os.path.join(rel, f) for f in files if f.endswith('.sublime-syntax')
                    and not os.path.exists(os.path.join(old, rel, f))]
    return sorted(res)


def missing_in(tree, name, syntax):
    """True when `syntax` (a test header path) names a file of package `name` not in `tree`."""
    pre = 'Packages/%s/' % name
    return syntax.startswith(pre) and not os.path.exists(os.path.join(tree, syntax[len(pre):]))


def affected_syntaxes(pkg, name):
    """Paths (relative to `pkg`) of the syntaxes that see a change of its syntax file `name`:
    itself and every syntax extending, including or embedding it (by path or scope),
    transitively. Syntaxes of different folders may have the same file name."""
    texts = {}
    for root, dirs, files in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != '.git']
        texts.update({os.path.relpath(os.path.join(root, f), pkg).replace(os.sep, '/'):
                      open(os.path.join(root, f), encoding='utf-8').read()
                      for f in files if f.endswith('.sublime-syntax')})
    scope = {f: (re.search(r'^scope:\s*([\w.+-]+)', t, re.M) or [None, None])[1] for f, t in texts.items()}
    seen, todo = {name}, [name]
    while todo:
        n = todo.pop().rsplit('/', 1)[-1]  # (references are matched by file name)
        for f, t in texts.items():
            # (`extends` takes the bare name of a file in the same folder, too)
            if f not in seen and ('/' + n in t or re.search(
                    r'^(?:extends:|\s+-)\s*["\']?' + re.escape(n), t, re.M) or scope.get(n) and re.search(
                    r'\bscope:' + re.escape(scope[n]) + r'(?![\w.+-])', t)):
                seen.add(f); todo.append(f)
    return seen


def comment_token(text):
    m = re.match(r'^(\S+)\s+SYNTAX TEST', text)
    return m.group(1) if m else '--'


def comment_end(text):
    """What closes the comments of a test file, with its blank (` */`, ` -->`), or ''."""
    m = re.match(r'\S+\s+SYNTAX TEST(?: [\w-]+)* "[^"]+"[ \t]*(\S+)', text)
    return ' ' + m[1] if m else ''


def header_syntax(text):
    m = re.search(r'SYNTAX TEST(?: [\w-]+)* "([^"]+)"', text.split('\n', 1)[0])
    return m.group(1) if m else None


def needs_space(text):
    """True when the assertions are written `<tok> ^` (MySQL `-- `: `--^` would be code)."""
    L = text.split('\n')
    tok = comment_token(L[0])
    tight = re.compile(r'^\s*' + re.escape(tok) + r'(?:\^|<-)')
    A = assertion_re(tok)
    n_all = sum(1 for l in L[1:] if A.match(l))
    n_tight = sum(1 for l in L[1:] if tight.match(l))
    return n_all > 0 and n_tight * 20 < n_all  # stray `--^` lines are typos, not style


def assertion_re(tok):
    return re.compile(r'^\s*' + re.escape(tok) + r'\s*(?:\^|<-|@)')


# --- scope dumps ------------------------------------------------------------------

DIGITS = tuple('0123456789')


def dump(runner, syntax, text, space=False, timeout=None, ext='.txt', newline=False):
    """Scopes of every token of every code line of a test file text.
    Returns {'lines': [...], 'tokens': {line index: [[start, end, [scopes]], ...]}}.
    newline: with the column of the line break (the other scripts compare lines without)."""
    L = text.split('\n')
    tok, end = comment_token(L[0]), comment_end(L[0])  # an open comment would take the code
    ASSERT = assertion_re(tok)
    pre = tok + (' ' if space else '')
    d = os.path.join(runner, 'Data/Packages/Tok')
    if os.path.exists(d):
        # dumps share this folder: parallel dumps in one runner clobber each other
        raise SystemExit('%s exists: another dump is running in this runner (or crashed: remove it)' % d)
    os.makedirs(d)
    out = ['%s SYNTAX TEST "%s"%s' % (tok, syntax, end)]
    idx = []
    for i, l in enumerate(L[1:], 1):
        if ASSERT.match(l):
            continue
        out.append(l); idx.append(i)
        if l.strip():
            out.append(tok + ' <- xxx.bogus' + end)
            width = len(l) + newline
            if width > len(pre):
                out.append(pre + '^' * (width - len(pre)) + ' xxx.bogus' + end)
            # carets can't reach left of `pre`: `<-` asserts the column of its comment token
            out += [' ' * n + tok + ' <- xxx.bogus' + end for n in range(1, min(len(pre), width))]
    try:
        open(os.path.join(d, 'syntax_test_tok' + ext), 'w').write('\n'.join(out) + '\n')
        # a clean dump takes seconds (2 MB: 6 s): do not wait long for a hung one, but give
        # the last attempt all the time
        result = run(runner, timeout, retries=2, first=3 + 10 * len(text) / 1e6)
    finally:
        shutil.rmtree(d)
    r = result.out
    # never compare or print the scopes of an unfinished run
    if result.timed_out:
        raise RuntimeError('no scope dump of %s: syntax_tests timed out in %s' % (syntax, runner))
    src_of = {}
    n = 0
    for k, l in enumerate(out[1:], 2):
        if not ASSERT.match(l):
            src_of[k] = idx[n]; n += 1
    res, row, known = {}, None, {}
    for l in r.split('\n'):
        if row is not None and l.startswith(' '):  # `  |   ^^^ source.x scope ...`
            l = l[l.index('|') + 1:]
            t = l.lstrip(' ')
            carets, _, scopes = t.partition(' ')
            at = len(l) - len(t) - 1
            if scopes not in known:
                known[scopes] = scopes.split()[1:]
            row[at] = (at, at + len(carets), known[scopes])
        elif l == 'actual:':
            row = line
        else:
            row = None
            h = re.search(r'syntax_test_tok[^/\\]*:(\d+):\d+$', l) if l.endswith(DIGITS) else None
            if h:
                k = int(h[1])
                line = res.setdefault(src_of[k if k in src_of else max(x for x in src_of if x < k)], {})
    if not res and any(l.strip() for l in L[1:]):
        raise RuntimeError('no scope dump of %s: %s' % (
            syntax, '; '.join(result.load_errors) or 'syntax_tests printed no scopes (exit %s)' % result.rc))
    return {'lines': L, 'tokens': {str(k): sorted(v.values()) for k, v in res.items()}}


class Dumper:
    """Scope dumps with the syntaxes of the package folders `bare`, several at once: submit()
    takes the arguments of dump() after the runner and returns a future. They run in processes,
    as threads would wait for each other while reading the output; so scripts using it need a
    `__main__` guard."""
    def __init__(self, purpose, pkg, bare):
        self.runner, self.bare = auto_runner(purpose, pkg), tuple(bare)

    def submit(self, *args, **kw):
        return _dump_processes().submit(_dump_in_process, self.runner, self.bare, args, kw)


@functools.cache
def _dump_processes():
    """The processes of all Dumpers, each with a number to tell its runners from the others'."""
    # not `fork`: the caller may have threads
    method = 'forkserver' if 'forkserver' in multiprocessing.get_all_start_methods() else 'spawn'
    context = multiprocessing.get_context(method)
    return concurrent.futures.ProcessPoolExecutor(min(JOBS, 61), context, _start_process,  # 61: Windows
                                                  (context.Value('i', 0),))


def _start_process(numbers):
    global _number
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C: end without a traceback
    # a killed script can't stop its processes, they would wait for work forever
    parent = multiprocessing.parent_process()
    threading.Thread(target=lambda: (parent.join(), os._exit(1)), daemon=True).start()
    with numbers.get_lock():
        _number = numbers.value
        numbers.value += 1


@functools.cache
def _process_runner(runner, bare):
    return make_runner('%s-%d' % (runner, _number), bare=bare)


def _dump_in_process(runner, bare, args, kw):
    return dump(_process_runner(runner, bare), *args, **kw)


def diff_summary(a, b):
    """Changed characters per kind of change: [(count, added, removed, (line, text))]."""
    L = a['lines']
    kinds, ex = collections.Counter(), {}
    for k in sorted(set(a['tokens']) | set(b['tokens']), key=int):
        ca = {c: tuple(sc) for x, y, sc in a['tokens'].get(k, []) for c in range(x, y)}
        cb = {c: tuple(sc) for x, y, sc in b['tokens'].get(k, []) for c in range(x, y)}
        for c in sorted(set(ca) | set(cb)):
            sa, sb = ca.get(c, ()), cb.get(c, ())
            if sa == sb:
                continue
            key = ('+' + ' '.join(x for x in sb if x not in sa), '-' + ' '.join(x for x in sa if x not in sb))
            if key == ('+', '-'):
                key = ('restacked (duplicate or order)', ' '.join(sa) + ' -> ' + ' '.join(sb))
            kinds[key] += 1
            ex.setdefault(key, (int(k) + 1, L[int(k)].strip()[:70]))
    return [(v, key[0], key[1], ex[key]) for key, v in kinds.most_common()]


def load_json(p):
    return json.load(open(p))
