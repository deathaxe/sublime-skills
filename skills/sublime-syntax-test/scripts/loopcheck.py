#!/usr/bin/env python3
"""loopcheck.py <package_dir> [--per N] [--seed N] [--tests GLOB] [--max N] [--trace N]
             [--syntax SYNTAX -e CODE...]

Finds the places where Sublime Text would have to apply loop protection: it simulates the
context stack (scopes are not computed) over the code lines of the test files and over broken
variants of them (cut off behind a token, followed or replaced by a stray word or token) and
reports each zero-width match leading back to a stack seen at the same position already.
A syntax must never need it: what Sublime does then is often invisible (another rule takes
over), so neither tests nor the split words of stress.py show it.

Prints per context the number of events and the shortest code line with the position (⏐).
--per N    stray words or tokens tried per position (default 3)
--trace N  additionally the last N transitions before the event of each shortest example
-e CODE    check the given code only, each -e on its own, with --syntax (relative to the package)

The simulation uses Python's re for the patterns and knows nothing of embed and with_prototype:
confirm a doubtful hit with probe.py. Exit 0: no events, 1: events."""
import collections, fnmatch, functools, multiprocessing, os, random, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
import yaml

POSIX = {'alpha': 'a-zA-Z', 'alnum': 'a-zA-Z0-9', 'digit': '0-9', 'space': r'\s', 'word': r'\w',
         'upper': 'A-Z', 'lower': 'a-z', 'xdigit': '0-9a-fA-F'}
TOKEN = re.compile(r"'(?:[^'\n]|'')*'|\"[^\"\n]*\"|`[^`\n]*`|\w+|\s+|[^\w\s]")
STRAY = ('(', ')', ']', '[', '{', '}', ',', '.', '..', '::', ':', '=', '*', '+', '-', '/', '<', '>', '|', '&',
         '!', '?', '@', '#', '$', '^', '~', '%', '1', '1.5', "'x'", '"x"', '`x`', '[x]', 'x', 'x.y', 'x(',
         '@x', ':x', '$1', '0x1F', '=>', ':=', '->', '||')
for tag in ('value', 'merge'):
    yaml.CSafeLoader.add_constructor('tag:yaml.org,2002:' + tag, lambda loader, node: node.value)


def translate(rx):
    """a pattern of Sublime Text for Python's re"""
    rx = re.sub(r'\[:(\w+):\]', lambda m: POSIX[m[1]], rx)
    rx = rx.replace(r'\h', '[0-9a-fA-F]').replace(r'\p{Sc}', r'[$\u00a3\u00a5\u20ac]').replace(r'\p{L}', r'[^\W\d_]')
    flags = ''.join(re.findall(r'\(\?([imsx]+)\)', rx))
    if flags:
        rx = '(?%s)%s' % (''.join(sorted(set(flags))), re.sub(r'\(\?[imsx]+\)', '', rx))
    return rx


class Syntax:
    def __init__(self, pkg, path):
        chain, todo = [], [os.path.join(pkg, path)]
        while todo:
            data = yaml.load(open(todo.pop(0), encoding='utf-8').read(), Loader=yaml.CSafeLoader)
            chain.append(data)
            base = data.get('extends') or []
            for b in [base] if isinstance(base, str) else base:
                # Packages/<name>/...: the package itself or a sibling of it
                name, rest = b.split('/', 2)[1:]
                root = pkg if name == os.path.basename(pkg) else os.path.join(os.path.dirname(pkg), name)
                todo.append(os.path.join(root, rest))
        self.variables, self.contexts = {}, {}
        for data in reversed(chain):
            self.variables.update(data.get('variables') or {})
            for name, rules in (data.get('contexts') or {}).items():
                head = rules[0] if rules and isinstance(rules[0], dict) else {}
                if head.keys() & {'meta_prepend', 'meta_append'} and name in self.contexts:
                    old = self.contexts[name]
                    own = [r for r in rules if not r.keys() & {'meta_prepend', 'meta_append'}]
                    meta = lambda rs: [r for r in rs if not r.keys() & {'match', 'include'}]
                    body = lambda rs: [r for r in rs if r.keys() & {'match', 'include'}]
                    parts = [body(own), body(old)] if head.get('meta_prepend') else [body(old), body(own)]
                    rules = meta(old) + meta(own) + parts[0] + parts[1]
                self.contexts[name] = list(rules)
        self.cache, self.anon = {}, {}

    @functools.lru_cache(None)
    def expand(self, rx):
        return re.sub(r'\{\{(\w+)\}\}', lambda m: self.expand(str(self.variables[m[1]])), rx)

    def regex(self, rx, captures=()):
        rx = self.expand(rx)
        try:
            return re.compile(translate(rx))
        except re.error:
            if not re.search(r'\\[1-9]', rx):
                raise
            # back references to the captures of the match which pushed the context
            sub = lambda m: re.escape(captures[int(m[1]) - 1] or '') if int(m[1]) <= len(captures) else '(?!x)x'
            return re.compile(translate(re.sub(r'\\([1-9])', sub, rx)))

    def flat(self, name, seen=()):
        out = []
        for r in self.contexts[name]:
            if 'include' in r:
                inc = r['include']
                if inc in self.contexts and inc not in seen:
                    out += self.flat(inc, seen + (inc,))
            elif 'match' in r:
                out.append(r)
        return out

    @functools.cached_property
    def proto_names(self):
        """contexts the prototype consists of or leads to: they don't include it"""
        names, todo = set(), ['prototype'] if 'prototype' in self.contexts else []

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in ('include', 'push', 'set') and isinstance(v, str):
                        todo.extend([v] if v in self.contexts and v not in names else [])
                    elif k in ('push', 'set') or isinstance(v, (list, dict)):
                        walk(v)
            elif isinstance(o, list):
                for x in o:
                    todo.extend([x] if isinstance(x, str) and x in self.contexts and x not in names else [])
                    walk(x)

        while todo:
            n = todo.pop()
            names.add(n)
            walk(self.contexts[n])
        return names

    def rules(self, key):
        """[(regex, rule)] of a context with its prototype"""
        if key not in self.cache:
            name, *captures = key.split('\0')
            own = self.flat(name)
            proto = True
            for r in self.contexts[name]:
                proto = r.get('meta_include_prototype', proto)
            if proto and name not in self.proto_names and 'prototype' in self.contexts:
                own = self.flat('prototype') + own
            self.cache[key] = [(self.regex(r['match'], captures), r) for r in own]
        return self.cache[key]

    def target(self, value):
        """context names of a push or set, anonymous contexts registered"""
        if isinstance(value, str):
            return [value]
        if value and isinstance(value[0], dict):
            if id(value) not in self.anon:
                self.anon[id(value)] = 'anon %d' % len(self.anon)
                self.contexts[self.anon[id(value)]] = value
            return [self.anon[id(value)]]
        return [n for v in value for n in self.target(v)]

    @functools.lru_cache(None)
    def wants_captures(self, name):
        for r in self.flat(name):
            try:
                re.compile(translate(self.expand(r['match'])))
            except re.error:
                return True
        return False

    def entered(self, value, match):
        return [n + ''.join('\0' + (g or '') for g in match.groups()) if n in self.contexts and self.wants_captures(n)
                else n for n in self.target(value) if not n.startswith(('scope:', 'Packages/'))]

    def run(self, lines, trace=None):
        """yields (line index, column, stack) of every loop protection event"""
        lines = [line + '\n' for line in lines]
        stack, branches, reported = ['main'], [], set()
        li, pos, seen = 0, 0, set()
        found, at_line, steps = {}, -1, 0
        while li < len(lines):
            line = lines[li]
            if li != at_line:
                found, at_line, steps = {}, li, 0
            if pos >= len(line):
                li, pos, seen = li + 1, 0, set()
                continue
            steps += 1
            if steps > 4000:
                yield li, pos, tuple(stack)
                li, pos, seen = li + 1, 0, set()
                continue
            best = None
            for rx, rule in self.rules(stack[-1]):
                # the next match of a pattern on the line, unless searched from further left
                since, m = found.get(rx, (None, None))
                if since is None or since > pos or (m is not None and m.start() < pos):
                    m = rx.search(line, pos)
                    found[rx] = pos, m
                if m is not None and (best is None or m.start() < best[0].start()):
                    best = m, rule
                    if m.start() == pos:
                        break
            if best is None:
                li, pos, seen = li + 1, 0, set()
                continue
            m, rule = best
            if m.start() > pos:
                pos, seen = m.start(), set()
            end = m.end()
            before = tuple(stack)
            taken = lambda: tuple((n, len(a), l, p) for n, a, l, p, _, _ in branches)
            taken_before = taken()
            if trace is not None:
                trace.append('%d:%d-%d %s %r %s' % (li, m.start(), end, '/'.join(x.split('\0')[0] for x in stack[-4:]),
                                                    rule['match'][:40], {k: str(v)[:40] for k, v in rule.items()
                                                                         if k in ('push', 'set', 'pop', 'fail', 'branch_point')}))
            if 'fail' in rule:
                # rewind to the branch point and take its next alternative
                for i in range(len(branches) - 1, -1, -1):
                    name, alts, bli, bpos, saved, bseen = branches[i]
                    if name == rule['fail'] and li - bli <= 128:
                        del branches[i:]
                        stack = list(saved) + self.target(alts[0])
                        if alts[1:]:
                            branches.append((name, alts[1:], bli, bpos, saved, bseen))
                        li, pos, seen = bli, bpos, set(bseen)
                        break
                else:
                    pos, seen = pos + 1, set()
                continue
            if 'branch_point' in rule:
                pops = int(rule.get('pop', 0))
                if pops:
                    del stack[-pops:]
                # (a consumed match leaves the positions seen so far)
                history = frozenset(seen) if end == pos else frozenset()
                branches.append((rule['branch_point'], rule['branch'][1:], li, end, tuple(stack), history))
                stack += self.entered(rule['branch'][0], m)
            else:
                pops = rule.get('pop', 0)
                pops = 1 if pops is True else int(pops)
                if 'set' in rule:
                    pops += 1
                if pops:
                    del stack[-pops:]
                    branches = [b for b in branches if len(b[4]) < len(stack) + ('set' in rule or 'push' in rule)]
                for k in ('push', 'set'):
                    if k in rule:
                        stack += self.entered(rule[k], m)
                if not stack:
                    stack = ['main']
            if end == pos:
                seen.add((before, taken_before))
                if (tuple(stack), taken()) in seen:
                    if (li, pos) not in reported:
                        reported.add((li, pos))
                        yield li, pos, before
                    pos, seen = pos + 1, set()
            else:
                pos, seen = end, set()


def variants(code, words, per, rnd):
    """the code lines themselves and broken ones"""
    seen = set()
    for line in code:
        yield line
        t = TOKEN.findall(line.rstrip(';'))
        for i, x in enumerate(t):
            if x.isspace() or not i:
                continue
            head, tail = ''.join(t[:i]), ''.join(t[i + 1:])
            for w in rnd.sample(words, min(per, len(words))) + rnd.sample(STRAY, per):
                for v in (head + ' ' + w, head + ' ' + w + tail):
                    v = ' '.join(v.split())
                    if v not in seen and not any(v.count(q) % 2 for q in '\'"`'):
                        seen.add(v)
                        yield v


def closed(line):
    """a variant and the line closing what it leaves open"""
    still = []
    for c in re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", '', line):
        if c in '([{':
            still.append(')]}'['([{'.index(c)])
        elif still and c == still[-1]:
            still.pop()
    return [line, ' '.join(reversed(still)) + ' ;']


SYNTAX = None


def init(pkg, syntax):
    global SYNTAX
    SYNTAX = Syntax(pkg, syntax)


def check(groups):
    """each group of lines on its own -> [(line, column, context, group)]"""
    return [(group[li], col, stack[-1].split('\0')[0], group)
            for group in groups for li, col, stack in SYNTAX.run(group)]


def main():
    a = sys.argv[1:]
    VALUED = ('--per', '--seed', '--tests', '--max', '--trace', '--syntax', '-e')
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('-') and not (i and a[i - 1] in VALUED)][0])
    per, seed, depth = int(opt('--per', 3)), opt('--seed', '1'), int(opt('--trace', 0))
    name = os.path.basename(pkg)
    work = collections.defaultdict(list)
    codes = [a[i + 1] for i, x in enumerate(a) if x == '-e']
    if codes:
        work[opt('--syntax', None) or sys.exit('-e needs --syntax')] = [c.split('\n') for c in codes]
    else:
        for t in stlib.test_files(pkg):
            if not fnmatch.fnmatch(os.path.basename(t), opt('--tests', '*')):
                continue
            text = open(os.path.join(pkg, t), encoding='utf-8').read()
            syn = stlib.header_syntax(text)
            if not syn or not syn.startswith('Packages/%s/' % name) or not os.path.exists(os.path.join(pkg, syn.split('/', 2)[2])):
                continue
            tok = stlib.comment_token(text)
            assertion = stlib.assertion_re(tok)
            code = sorted({l.strip() for l in text.split('\n')[1:] if l.strip() and len(l) <= 250
                           and not assertion.match(l) and not l.lstrip().startswith(tok)})
            words = sorted({w for l in code for w in re.findall(r'\b[A-Za-z]{2,}\b', l)})
            if code:
                rnd = random.Random('%s %s' % (seed, os.path.basename(t)))
                work[syn.split('/', 2)[2]] += [closed(v) for v in variants(code, words, per, rnd)]
    if not work:
        sys.exit('nothing to check: no test files of syntaxes of the package')
    events, total = [], 0
    for syn, groups in sorted(work.items()):
        total += len(groups)
        chunks = [groups[i:i + 200] for i in range(0, len(groups), 200)]
        with multiprocessing.Pool(initializer=init, initargs=(pkg, syn)) as pool:
            events += [(syn,) + e for c in pool.imap(check, chunks) for e in c]
    kinds = collections.defaultdict(list)
    for syn, line, col, ctx, group in events:
        kinds[ctx].append((len(line), line, col, syn, group))
    for ctx, found in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        _, line, col, syn, group = min(found)
        print('%5d %-50s %s\n      %s' % (len(found), ctx, syn, line[:col] + '⏐' + line[col:col + 90]))
        if depth:
            init(pkg, syn)
            trace = []
            for _ in SYNTAX.run(group, trace):
                print(''.join('        %s\n' % t for t in trace[-depth:]), end='')
                break
    print('%d loop protection events in %d contexts, %d code lines and variants checked' % (len(events), len(kinds), total))
    sys.exit(bool(events))


if __name__ == '__main__':
    stlib.usage(__doc__)
    main()
