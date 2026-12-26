#!/usr/bin/env python3
"""bench.py <package_dir> [<syntax>...] [--rev REV | --old DIR | --no-old] [--file FILE]...
                [--kb N] [--runs N] [--compat] [--with DIR]... [--no-auto-with] [--app DIR]
                [--timeout SECONDS] [--window]

Parse times of syntaxes as Sublime Text measures them (`profile_syntax_definition`, which the
build variant "Syntax Tests - Performance" runs): the working tree against REV (default HEAD),
against a copy of the package in DIR (same folder name), or alone (--no-old; implied without
git). <syntax>: names of syntax files of the package (`AnsiSQL`), default: those its test files
name. Input of a syntax: the code lines of its test files, or each --file; repeated to at least
--kb KB (default 500). Each version gets its own background Sublime Text, a portable copy of the
installed one (--app DIR, env ST_APP_DIR) below ~/.cache/st-syntax-tests/auto/, so your
settings, packages and running instance stay untouched; the versions take turns for --runs
rounds (default 10). Needs Sublime Text 4 on Linux (Windows: untested). It shows no window on
Linux, and needs no display: the instances draw on a GTK Broadway display of their own
(`broadwayd`, of GTK 3), which only a browser connecting to it would see; without broadwayd,
or with --window, they open on your display. It waits for the other scripts' runs and holds
them off while measuring; don't compile anything besides.

Columns: KB of input, fastest run in ms (old, new), change, and noise (how far the median lies
above the fastest): a change within the noise is none. --compat also lists the patterns which
need the slower fallback regex engine of Sublime Text (line numbers: of the file defining them,
the base for inherited ones).

Exit 0: measured; 2: a syntax fails to load, or Sublime Text failed or did not answer within
--timeout (default 120 s).
"""
import argparse, contextlib, ctypes, hashlib, json, math, os, re, secrets, shutil, signal, socket
import statistics, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib

LINUX = sys.platform.startswith('linux')
EXE = 'sublime_text.exe' if os.name == 'nt' else 'sublime_text'
PREFERENCES = {'hardware_acceleration': 'none', 'hot_exit': 'disabled',
               'ignored_packages': ['Vintage'], 'index_files': False,
               'remember_open_files': False, 'update_check': False}
# the plugin of the instances: does the jobs sent over the socket, exits when that closes
PLUGIN = '''\
import hashlib, json, os, signal, socket, sys, threading, traceback

import sublime
import sublime_api


def work(port, token):
    sock = socket.create_connection(('127.0.0.1', port))
    io = sock.makefile('rw', encoding='utf-8', newline='\\n')
    io.write(token + '\\n')
    io.flush()
    sources = {}
    try:
        for line in io:
            job = json.loads(line)
            try:
                res = None
                if job['op'] == 'version':
                    res = sublime.version()
                elif job['op'] == 'loaded':
                    listed = {s.path for s in sublime.list_syntaxes()}
                    res = {p: hashlib.sha1(sublime.load_binary_resource(p)).hexdigest()
                           for p in job['syntaxes'] if p in listed}
                elif job['op'] == 'profile':
                    res = []
                    for syntax, path in job['items']:
                        if path not in sources:
                            with open(path, encoding='utf-8', newline='') as f:
                                sources[path] = f.read()
                        res.append(sublime_api.profile_syntax_definition(sources[path], syntax))
                elif job['op'] == 'compat':
                    res = sublime_api.incompatible_syntax_patterns(job['syntax'])
                out = {'result': res}
            except Exception:
                out = {'error': traceback.format_exc()}
            io.write(json.dumps(out) + '\\n')
            io.flush()
    finally:
        sublime.set_timeout(lambda: sublime.run_command('exit'))


def plugin_loaded():
    if 'ST_BENCH' in os.environ:
        if sys.platform.startswith('linux'):
            # die with Sublime Text: a plugin host stuck in a profile would outlive it
            import ctypes
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        port, token = os.environ['ST_BENCH'].split(':')
        threading.Thread(target=work, args=(int(port), token), daemon=True).start()
'''


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def remove(p):  # (stlib.rm goes through WSL on Windows, Sublime Text runs natively there)
    if os.path.islink(p) or os.path.isfile(p):
        os.unlink(p)
    elif os.path.isdir(p):
        shutil.rmtree(p)


def read(p):
    with open(p, encoding='utf-8') as f:
        return f.read()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def tied():
    """Popen arguments of a process of its own session which is killed with this one, however
    that ends."""
    kw = {'start_new_session': True}
    if LINUX:
        prctl = ctypes.CDLL(None).prctl
        kw['preexec_fn'] = lambda: prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    return kw


# --- the portable instances ---------------------------------------------------------

@contextlib.contextmanager
def hidden_display():
    """The environment of instances which show no window: a Broadway display server of their
    own, its web page on a socket in a private folder, nothing else to reach a screen with."""
    with tempfile.TemporaryDirectory(prefix='st-bench-') as run:
        env = {k: v for k, v in os.environ.items()
               if k not in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY')}
        env.update(GDK_BACKEND='broadway', BROADWAY_DISPLAY=':5', XDG_RUNTIME_DIR=run)
        page = os.path.join(run, 'http.sock')
        server = subprocess.Popen(['broadwayd', '--unixsocket', page, env['BROADWAY_DISPLAY']],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  **tied())
        try:
            end = time.time() + 10
            while not os.path.exists(page):
                if server.poll() is not None or time.time() > end:
                    fail('broadwayd did not start (--window: run on your display)')
                time.sleep(0.05)
            yield env
        finally:
            server.kill()
            server.wait()

def find_app(app):
    found = [d for d in (app, os.environ.get('ST_APP_DIR')) if d]
    if not found:
        exe = shutil.which(EXE)
        found = [os.path.dirname(os.path.realpath(exe)) if exe else '', '/opt/sublime_text',
                 '/usr/lib/sublime-text',
                 os.path.join(os.environ.get('ProgramFiles', 'C:\\Program Files'), 'Sublime Text')]
    for d in found:
        if d and os.path.isfile(os.path.join(d, EXE)):
            return os.path.abspath(d)
    fail('Sublime Text not found: pass --app DIR or set ST_APP_DIR to its folder')


def portable_app(dst, app):
    """A copy of the installation `app` in `dst`, portable by its `Data` folder: the executable
    copied (Sublime Text looks for `Data` next to the real file), the rest linked."""
    def stamp(p):
        s = os.stat(p)
        return s.st_size, int(s.st_mtime)

    exe = os.path.join(dst, EXE)
    if not os.path.isfile(exe) or stamp(exe) != stamp(os.path.join(app, EXE)):
        os.makedirs(dst, exist_ok=True)
        for n in os.listdir(dst):
            if n != 'Data':  # the syntax cache stays
                remove(os.path.join(dst, n))
        # the executable last: its presence tells a complete copy
        for n in sorted(os.listdir(app), key=lambda n: n == EXE):
            src, d = os.path.join(app, n), os.path.join(dst, n)
            if n == 'Data':  # (a portable installation: not its settings and license)
                continue
            if n != EXE and os.name != 'nt':  # (links need privileges on Windows)
                os.symlink(src, d)
            elif os.path.isdir(src):
                shutil.copytree(src, d)
            else:
                shutil.copy2(src, d)
    return dst


def write_data(folder, packages):
    """Fresh packages of the instance in `folder`: copies of `packages` (frozen while measuring,
    without their tests), the plugin and the preferences."""
    hosts = [m[1] for m in (re.match(r'plugin_host-(\d+\.\d+)', n) for n in os.listdir(folder)) if m]
    if not hosts:
        fail('no plugin host in %s: Sublime Text 4 is needed' % folder)
    data = os.path.join(folder, 'Data')
    pk = os.path.join(data, 'Packages')
    remove(pk)
    remove(os.path.join(data, 'Local'))  # no session to restore
    for p in packages:
        shutil.copytree(p, os.path.join(pk, os.path.basename(p)),
                        ignore=shutil.ignore_patterns('.git', 'syntax_test_*'))
    write(os.path.join(pk, 'STBench', 'st_bench.py'), PLUGIN)
    write(os.path.join(pk, 'STBench', '.python-version'),
          max(hosts, key=lambda v: tuple(map(int, v.split('.')))))
    write(os.path.join(pk, 'User', 'Preferences.sublime-settings'), json.dumps(PREFERENCES))


class Instance:
    """A background Sublime Text running PLUGIN, which does what call() asks for."""
    def __init__(self, folder, timeout, env):
        self.folder, self.sock = folder, None
        with socket.create_server(('127.0.0.1', 0)) as server:
            token = secrets.token_hex(16)
            env = dict(env, ST_BENCH='%d:%s' % (server.getsockname()[1], token))
            self.proc = subprocess.Popen(
                [os.path.join(folder, EXE), '--background', '--multiinstance'], env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **tied())
            server.settimeout(0.2)
            end = time.time() + timeout
            while not self.sock:
                try:
                    self.sock = server.accept()[0]
                except socket.timeout:
                    if self.proc.poll() is not None or time.time() > end:
                        self.close()
                        raise RuntimeError('Sublime Text did not start its plugin (%s)%s' % (
                            folder, '; --window: run on your display' if 'GDK_BACKEND' in env
                            else ''))
        self.sock.settimeout(timeout)
        self.io = self.sock.makefile('rw', encoding='utf-8', newline='\n')
        if self.io.readline().strip() != token:
            self.close()
            raise RuntimeError('something else connected instead of the plugin')

    def call(self, op, **args):
        try:
            self.io.write(json.dumps(dict(args, op=op)) + '\n')
            self.io.flush()
            line = self.io.readline()
        except OSError:  # includes the timeout
            line = ''
        if not line:
            raise RuntimeError('no answer to "%s" from Sublime Text: it hangs (a pattern '
                               'backtracking?), crashed, or needs a longer --timeout' % op)
        res = json.loads(line)
        if 'error' in res:
            raise RuntimeError(res['error'])
        return res['result']

    def close(self):
        if self.sock:  # the plugin exits on the closed connection
            with contextlib.suppress(OSError):
                self.sock.shutdown(socket.SHUT_RDWR)
        try:
            self.proc.wait(10 if self.sock else 0)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(self.proc.pid)],
                               capture_output=True)
            else:  # the whole session: plugin host, too
                os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        if self.sock:
            self.sock.close()


def wait_idle(st, limit=60):
    """Until Sublime Text is done loading: its processes take no CPU time for a second."""
    if not LINUX:
        time.sleep(5)
        return
    end, quiet, last = time.time() + limit, 0, -1
    while quiet < 4 and time.time() < end:
        time.sleep(0.25)
        ticks = 0
        for n in filter(str.isdigit, os.listdir('/proc')):
            try:
                with open('/proc/%s/stat' % n) as f:
                    s = f.read().rsplit(')', 1)[1].split()
            except OSError:
                continue
            if int(s[2]) == st.proc.pid:  # process group
                ticks += int(s[11]) + int(s[12])
        quiet = quiet + 1 if ticks - last <= 1 else 0
        last = ticks


# --- what to measure ----------------------------------------------------------------

def tested_syntaxes(pkg):
    """{syntax resource path: code lines of its test files} of the package's syntaxes."""
    name = os.path.basename(pkg)
    res = {}
    for t in stlib.test_files(pkg):
        text = read(os.path.join(pkg, t))
        syn = stlib.header_syntax(text)
        if (not syn or not syn.startswith('Packages/%s/' % name) or 'tests' in syn.split('/')
                or stlib.missing_in(pkg, name, syn)):  # test-only and foreign syntaxes
            continue
        assertion = stlib.assertion_re(stlib.comment_token(text))
        code = '\n'.join(l for l in text.split('\n')[1:] if not assertion.match(l))
        res[syn] = res.get(syn, '') + code.rstrip('\n') + '\n'
    return res


def resource(pkg, syntax):
    name = os.path.basename(pkg)
    syn = syntax
    if not syn.startswith('Packages/'):
        if os.path.isabs(syn):
            syn = os.path.relpath(syn, pkg)
        if not syn.endswith('.sublime-syntax'):
            syn += '.sublime-syntax'
        syn = 'Packages/%s/%s' % (name, syn.replace(os.sep, '/'))
    if not syn.startswith('Packages/%s/' % name) or stlib.missing_in(pkg, name, syn):
        fail('no syntax %s in %s' % (syntax, pkg))
    return syn


def has(tree, syn):
    return os.path.isfile(os.path.join(tree, *syn.split('/')[2:]))


def check_loading(pkg, sides, withs, syntaxes):
    """Sublime Text times a syntax with a missing context as a fast one and hangs on a bad
    pattern: let the syntax test runner load them first."""
    jobs = []
    for label, tree in sides:
        dumper = stlib.Dumper('bench-check-' + label, pkg, withs + [tree])
        jobs += [(label, dumper.submit(s, '-- SYNTAX TEST "%s"\na\n' % s))
                 for s in syntaxes if has(tree, s)]
    errors = []
    for label, future in jobs:
        try:
            future.result()
        except RuntimeError as e:
            errors.append('%s: %s' % (label, e))
    if errors:
        fail('\n'.join(errors))


def loaded(st, pkg, syntaxes):
    """Exit unless the instance uses the syntax files written for it (not a shipped package)."""
    name = os.path.basename(pkg)
    found = st.call('loaded', syntaxes=syntaxes)
    for s in syntaxes:
        with open(os.path.join(st.folder, 'Data', 'Packages', name, *s.split('/')[2:]), 'rb') as f:
            if found.get(s) != hashlib.sha1(f.read()).hexdigest():
                raise RuntimeError('Sublime Text did not load %s from %s' % (s, st.folder))


# --- measuring ----------------------------------------------------------------------

def main():
    stlib.usage(__doc__)
    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    p.add_argument('package')
    p.add_argument('syntaxes', nargs='*')
    group = p.add_mutually_exclusive_group()
    group.add_argument('--rev')
    group.add_argument('--old')
    group.add_argument('--no-old', action='store_true')
    p.add_argument('--file', action='append', default=[])
    p.add_argument('--kb', type=int, default=500)
    p.add_argument('--runs', type=int, default=10)
    p.add_argument('--compat', action='store_true')
    p.add_argument('--with', dest='withs', action='append', default=[])
    p.add_argument('--no-auto-with', action='store_true')
    p.add_argument('--app')
    p.add_argument('--timeout', type=float, default=120)
    p.add_argument('--window', action='store_true')
    a = p.parse_intermixed_args()
    if sys.platform == 'darwin':
        fail('Sublime Text has no portable mode on macOS')
    hidden = LINUX and not a.window and shutil.which('broadwayd')
    if LINUX and not hidden and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        fail('no display to open a window on, and no broadwayd (GTK 3) to do without')
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))  # close the instances

    pkg = os.path.abspath(a.package)
    name = os.path.basename(pkg)
    app = find_app(a.app)
    withs = stlib.auto_withs(pkg, [os.path.abspath(w) for w in a.withs], sys.argv)

    tested = tested_syntaxes(pkg)
    syntaxes = [resource(pkg, s) for s in a.syntaxes] or sorted(tested)
    if not syntaxes:
        fail('no test files name a syntax of %s: name syntaxes and pass --file' % pkg)
    inputs = []  # (syntax, label, text)
    for s in syntaxes:
        if a.file:
            inputs += [(s, os.path.basename(f), read(f)) for f in a.file]
        elif s in tested:
            inputs.append((s, 'tests', tested[s]))
        else:
            fail('no test file of %s: pass --file' % s)

    old, against = None, ''
    if a.old:
        old, against = os.path.abspath(a.old), a.old
        if os.path.basename(old) != name or not os.path.isdir(old):
            fail('--old needs a folder named %s' % name)
    elif not a.no_old:
        rev = a.rev or 'HEAD'
        if stlib.git(pkg, 'rev-parse', '--verify', '-q', rev + '^{commit}', check=False):
            old = stlib.export_rev(pkg, rev, os.path.join(stlib.auto_runner('bench-src', pkg), name))
            against = rev
        elif a.rev:
            fail('no revision %s in %s' % (rev, pkg))
    if old and not any(has(old, s) for s in syntaxes):
        old = None
    if not old and not a.no_old:
        print('nothing to compare with: measuring the working tree only')

    sides = ([('old', old)] if old else []) + [('new', pkg)]
    check_loading(pkg, sides, withs, syntaxes)

    folders = {}
    for label, tree in sides:
        folders[label] = portable_app(os.path.join(stlib.auto_runner('bench-' + label, pkg), 'app'), app)
        write_data(folders[label], withs + [tree])

    # the same input files for both versions
    files, sizes = [], []
    for i, (s, _, text) in enumerate(inputs):
        size = len(text.encode('utf-8'))
        if not size:
            fail('empty input for %s' % s)
        times = max(1, math.ceil(a.kb * 1024 / size))
        files.append(os.path.join(folders['new'], 'Data', 'bench-input', '%d.txt' % i))
        write(files[-1], text * times)
        sizes.append(size * times // 1024)
    items = {label: [i for i, x in enumerate(inputs) if has(tree, x[0])] for label, tree in sides}

    instances, compat = {}, {}
    times = {label: {i: [] for i in items[label]} for label in items}

    def profile(label):
        res = instances[label].call('profile', items=[[inputs[i][0], files[i]] for i in items[label]])
        return zip(items[label], res)

    display = hidden_display() if hidden else contextlib.nullcontext(dict(os.environ))
    with stlib.all_slots(), display as env:
        try:
            for label, _ in sides:
                instances[label] = Instance(folders[label], a.timeout, env)
            for label, tree in sides:
                wait_idle(instances[label])
                loaded(instances[label], pkg, [s for s in syntaxes if has(tree, s)])
            version = instances['new'].call('version')
            for label, _ in sides:
                list(profile(label))  # the first run compiles the syntaxes: not measured
            for run in range(a.runs):
                for label, _ in (sides if run % 2 == 0 else sides[::-1]):
                    for i, t in profile(label):
                        times[label][i].append(t * 1000)
            if a.compat:
                for label, tree in sides:
                    compat[label] = {s: sorted(instances[label].call('compat', syntax=s))
                                     for s in syntaxes if has(tree, s)}
        except RuntimeError as e:
            fail(str(e))
        finally:
            for st in instances.values():
                st.close()

    short = lambda s: s.split('/', 2)[2][:-len('.sublime-syntax')]
    w1 = max([6] + [len(short(x[0])) for x in inputs])
    w2 = max([5] + [len(x[1]) for x in inputs])
    print('Sublime Text %s, fastest of %d runs in ms%s'
          % (version, a.runs, ', old: ' + against if old else ''))
    print('%-*s  %-*s %6s %s%9s %s%6s' % (w1, 'syntax', w2, 'input', 'KB', '      old' if old else '',
                                          'new', '  change ' if old else '', 'noise'))
    for i, (s, label, _) in enumerate(inputs):
        ts = [times[side].get(i) for side, _ in sides]
        noise = max(statistics.median(t) / min(t) - 1 for t in ts if t) * 100
        row = '%-*s  %-*s %6d ' % (w1, short(s), w2, label, sizes[i])
        if old:
            was, now = ts
            row += '%8s %9.1f ' % ('%.1f' % min(was) if was else '-', min(now))
            row += '%8s ' % ('%+.1f%%' % ((min(now) / min(was) - 1) * 100) if was else '-')
        else:
            row += '%9.1f ' % min(ts[0])
        print(row + '%5.1f%%' % noise)
    for s in syntaxes if a.compat else []:
        new = compat['new'][s]
        was = compat.get('old', {}).get(s)
        print('%s: %d incompatible patterns%s' % (short(s), len(new),
                                                  '' if was is None else ' (old: %d)' % len(was)))
        for (line, col), (dline, dcol), msg in new:
            print('  line %d: %s' % (line + dline + 1, msg))


if __name__ == '__main__':
    main()
