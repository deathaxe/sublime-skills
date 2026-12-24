#!/usr/bin/env python3
"""varfmt.py [--write] [--rev REV] [--width N] [--max N] <syntax> ...

Notation of the patterns in `variables:`. Lists of alternatives (words, tokens, patterns; also
inside a lookahead or with a shared prefix or suffix) are block scalars with one extended group
around the whole pattern, everything else stays inline:

  drop_behaviors: |-
    (?xi: cascade | restrict | regexp_(?: instr | replace ) )
  brace_start: \\{

- lines are filled up to --width (default 79) columns, continued with `| `, two more blanks per
  nested group; comments inside start a new line; a layout broken by hand is kept if it fits
- blanks around the alternatives of all groups; optional parts stay compact (`char(?:acter)?`)
- the `i` flag on the outermost group, not on nested ones, where that does not change a match
- inline up to --max (default 100) columns, longer patterns are blocks, too

Reported as well, since they change the patterns using the variable or do not do what they say:

  leak    alternatives without a group (`a|b`: `x{{v}}y` is `xa|by`) or flags without one
          (`(?x) a`: the rest of the using pattern is extended, too), where a pattern of the
          syntax or one extending it is affected: group it by hand and review these patterns
  never   a bare `(?!)`: Sublime's engine matches it at the end of each line; `(?!x)x` never does
  empty   an alternative without pattern, mostly a `|` too much behind a comment: matches everywhere

Without --write: findings, exit 1 on any. --rev: only variables added or changed since REV.
--write rewrites variables not following the notation and leaves the others alone; the new
pattern is compared with the old one before (rxlib.tree). Never touched: fragments (`(?:\\(`),
variables used within character classes, comments behind parts of a pattern, and variables with
nested ones which contain a `#` or blank to be matched, also if only a syntax extending this one
defines them so (`(?x)` applies to nested variables). Verify with patdiff.py
(sublime-syntax-test), which compares all patterns using them.
"""
import os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rxlib
from rxlib import GROUP, QUANT, alternatives, close, groups, pieces, tree, whole_group, without_comments
import yaml

LOADER = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)
WIDTH, MAX = 79, 100
ENTRY = re.compile(r'^  ([\w-]+):[ \t]*(.*)\n((?:    .*\n|(?:[ \t]*\n)+(?=    ))*)', re.M)  # blank lines within a block
FREE = re.compile(r'\(\?[imsx]+(?:-[imsx]+)?\)')


# --- classification ----------------------------------------------------------------

def bars(p):
    """has alternatives, at any depth"""
    return len(alternatives(p)) > 1 or any(len(alternatives(c)) > 1 for _, c in groups(p))


def core(p):
    """p without outer groups and leading flags"""
    p = re.sub(r'^\(\?[imsx]+\)', '', p.strip()).strip()
    g = whole_group(p)
    return core(g[1]) if g else p


def is_list(p):
    p = core(p)
    if len(alternatives(p)) > 1 or bars(p) and re.fullmatch(r'(?:[\w|?)\s]|\(\?:)+', p):
        return True
    L = list(pieces(p))  # one group of words with something common before or behind
    lists = [n for n, (t, k) in enumerate(L) if k == '(' and re.match(r'\(\?i?:', t) and len(alternatives(core(t))) > 1]
    return (len(lists) == 1 and not QUANT.match(''.join(t for t, _ in L[lists[0] + 1:]))
            and any(re.fullmatch(r'(?:\(\?i:)?\s*[A-Za-z_]{2,}.*', a, re.S) for a in alternatives(core(L[lists[0]][0]))))


# --- layout ------------------------------------------------------------------------

def squeeze(p):
    """an extended pattern with single blanks"""
    out = ''
    for t, k in pieces(p):
        if k == '(':
            m = GROUP.match(t)
            t = m[0] + squeeze(' ' + t[m.end():-1] + ' ' if t[m.end():m.end() + 1].isspace() else t[m.end():-1]) + ')'
        out += (' ' if out[-1:] != ' ' else '') if k.isspace() else t
    return out


def pad(p):
    """blanks around the alternatives of all groups of an extended pattern"""
    out, spaced_group = '', False
    for t, k in pieces(p):
        if k == '(':
            m = GROUP.match(t)
            inner = t[m.end():-1]
            new = pad(inner)
            if len(alternatives(inner)) > 1:
                t = m[0] + ' ' + ' | '.join(a.strip() for a in alternatives(new)) + ' )'
            elif new != inner and re.match(r'\(\?<?[=!]', m[0]):
                t = m[0] + ' ' + new.strip() + ' )'
            else:
                t = m[0] + new + ')'
            if t[m.end():m.end() + 1] == ' ' and re.search(r'(?:\\s[*+?]?|\}\})$', out):
                out += ' '
            spaced_group = t[m.end():m.end() + 1] == ' '
        elif k == '{{' and spaced_group and not out[-1:].isspace():
            out += ' '
        if k not in ('(', '{{', '*', '+', '?'):  # a quantifier belongs to the group
            spaced_group = False
        out += t
    return out


def escaped(p):
    """blanks and `#` to be matched, escaped for an extended pattern"""
    out = ''
    for t, k in pieces(p):
        if k == '(' and 'x' not in GROUP.match(t)[0]:
            m = GROUP.match(t)
            t = m[0] + escaped(t[m.end():-1]) + ')'
        out += '\\' + t if k.isspace() or k == '#' else t
    return out


def spaced(p):
    """a compact pattern as an extended one: blanks between groups, variables and `\\s`"""
    return ' | '.join(_sequence(a) for a in alternatives(p))


def _sequence(p):
    if p == '(?!x)x':
        return p
    parts, L = [], list(pieces(p))
    i = 0
    while i < len(L):  # elements with their quantifiers
        t, k = L[i]
        i += 1
        rest = ''.join(x for x, _ in L[i:])
        q = QUANT.match(rest)
        if q:
            n = len(q[0])
            while n:
                n -= len(L[i][0])
                i += 1
        parts.append((t, k, q[0] if q else ''))
    out, last, opening = '', None, False
    for n, (t, k, q) in enumerate(parts):
        if k == '(' and 'x' in GROUP.match(t)[0]:
            m = GROUP.match(t)
            t, kind = m[0].replace('x', '') + ' ' + squeeze(t[m.end():-1]).strip() + ' )', 'wide'
        elif k == '(':
            m = GROUP.match(t)
            c = t[m.end():-1]
            beside = [x for x in parts[max(n - 1, 0):n] if re.match(r'\w', x[0])] or (
                not re.match(r'\(\?<?[=!]', m[0]) and [x for x in parts[n + 1:n + 2] if re.match(r'\w', x[0])])
            wide = len(alternatives(c)) > 1 or '{{' in c and (sum(1 for _ in pieces(c)) > 1 or m[0][:3] in ('(?=', '(?!'))
            single = sum(1 for _ in pieces(c)) == 1
            t = m[0] + (spaced(c) if single else ' ' + spaced(c) + ' ') + ')' if wide else escaped(t)
            kind = 'compact' if not wide or beside else 'wide'
        elif k == '\\' and t in (r'\b', r'\B'):
            kind = 'bound'
        elif t == r'\s':
            kind = 'blank'
        elif k.isspace() or k == '#':
            t, kind = '\\' + t, 'token'
        else:
            kind = 'wide' if k == '{{' else 'token'
        if last is None or last == 'bound' and opening:
            sep = ''
        elif kind == 'bound':
            sep = ' ' if last == 'blank' else ''
        else:
            sep = ' ' if last == 'bound' or {'blank', 'wide'} & {last, kind} or last == kind == 'compact' else ''
        if kind == 'bound':
            opening = last in (None, 'blank')
        out, last = out + sep + t + q, kind
    return out


def split_blanks(p):
    out = ['']
    for t, k in pieces(p):
        if k.isspace():
            out.append('')
        else:
            out[-1] += t
    return [x for x in out if x]


class Lines:
    """Fills lines. A piece which does not fit moves to a line of its own; if it is too long for
    that, it is broken between its parts, then within its groups. `lead`: `| ` in front of it,
    `tail`: what must follow without a break, `more`: indentation of its further lines."""
    def __init__(self, head):
        self.done, self.cur, self.open = [], head, True  # open: right behind a bracket

    def fits(self, t):
        return 4 + len(t) <= WIDTH

    def line(self, indent=0):
        if self.cur.strip():
            self.done.append(self.cur)
        self.cur, self.open = ' ' * indent, False

    def add(self, t, opens=False):
        self.cur += (' ' if self.cur.strip() else '') + t
        self.open = opens

    def put(self, t, indent, lead='', tail='', more=None):
        if self.fits(self.cur + ' ' + lead + t + tail):
            return self.add(lead + t + tail)
        if not self.open and self.fits(' ' * indent + lead + t + tail):
            self.line(indent)
            return self.add(lead + t + tail)
        parts = split_blanks(t)
        if len(parts) > 1:
            for n, x in enumerate(parts):
                self.put(x, indent if not n or more is None else more, '' if n else lead,
                         tail if n == len(parts) - 1 else '')
            return
        i = 0
        for x, k in pieces(t):  # the first group which can be broken
            if k == '(':
                m = GROUP.match(x)
                body = x[m.end():-1]
                if body[:1].isspace():
                    break
            i += len(x)
        else:
            if not self.open:
                self.line(indent)
            return self.add(lead + t + tail)  # too long, reported
        opener, rest = lead + t[:i + m.end()], t[i + len(x):]
        alts = [a.strip() for a in alternatives(body)]
        if not self.open and not self.fits(self.cur + ' ' + opener + ' ' + split_blanks(alts[0])[0]):
            self.line(indent)
        self.add(opener, True)
        inner = len(self.cur) - len(self.cur.lstrip()) + 2
        for n, x in enumerate(alts):
            self.put(x, inner, '| ' if n else '', ' )' + rest + tail if n == len(alts) - 1 else '',
                     inner + 2 if len(alts) > 1 else inner)


def fill(items, head):
    """lines of a block; items: ('#', comment) or ('a', alternative)"""
    f, first, broken = Lines(head), True, False
    last = max((n for n, x in enumerate(items) if x[0] == 'a'), default=-1)
    for n, (kind, t) in enumerate(items):
        if kind == '#':
            f.line()
            f.add(t)
            f.line(2 if first else 0)
            continue
        lead, tail = '' if first else '| ', ' )' if n == last else ''
        if broken or not f.open and not f.fits(f.cur + ' ' + lead + t + tail):
            f.line()
        count = len(f.done)
        f.put(t, 2, lead, tail)
        first, broken = False, len(f.done) > count
    if last < 0:
        f.add(')')
    return f.done + [f.cur]


def parse_block(v):
    """(head, items) of an extended pattern in one group"""
    head, body = whole_group(v)
    items, buf, more = [], '', None  # more: the `|` to the next alternative stood before a comment

    def flush():
        nonlocal buf, more
        t = [a.strip() for a in alternatives(squeeze(buf))]
        behind = more is not None
        if behind and (len(t) > 1 and not t[0]) == more:
            raise rxlib.PatternError('a comment within an alternative')
        t = t[1:] if behind and not more else t
        more = len(t) > 1 and not t[-1]
        items.extend(('a', pad(a)) for a in (t[:-1] if more else t))
        buf = ''
    for l in body.split('\n'):
        if l.lstrip().startswith('#'):
            if buf.strip():
                flush()
            buf = ''
            items.append(('#', l.strip()))
        else:
            buf += l + '\n'
    if buf.strip():
        flush()
    if more:
        items.append(('a', ''))
    return head, items


def lift(p):
    """p without the groups which set the `i` flag, as far as they are not needed otherwise"""
    L = []
    for a in alternatives(p):
        L.append('')
        P = list(pieces(a))
        for n, (t, k) in enumerate(P):
            if k == '(':
                m = GROUP.match(t)
                body = lift(t[m.end():-1])
                t = m[0] + body + ')'
                if re.fullmatch(r'\(\?x?ix?:', m[0]):
                    t = '(?:' + body + ')'
                    if not QUANT.match(''.join(x for x, _ in P[n + 1:])):
                        if len(alternatives(body)) == 1:
                            t = body.strip()
                        elif a.strip() == P[n][0] and '#' not in body:
                            t = ' ' + body.strip() + ' '
            L[-1] += t
    return '|'.join(L)


def extended(v, neutral):
    """v as an extended pattern in one group"""
    v = v.strip()
    m = re.match(r'\(\?([ix]+)\)', v)
    if m and 'x' in m[1]:
        v = '(?%s: %s )' % (''.join(sorted(m[1], reverse=True)), v[m.end():].strip())
    elif m:
        v = '(?%s:%s)' % (m[1], v[m.end():])
    g = whole_group(v)
    if not (g and re.fullmatch(r'\(\?x?i?x?:', g[0]) and 'x' in g[0]):
        i, c = False, v
        while g and g[0] in ('(?:', '(?i:'):
            i, c = i or g[0] == '(?i:', g[1]
            g = whole_group(c)
        v = '(?x%s: %s )' % ('i' if i else '', spaced(c))
    if v.startswith('(?x:') and re.search(r'\(\?x?ix?:', v):  # the flag on the outermost group
        new = '(?xi:' + lift(v[4:-1]) + ')'
        if tree(new) == tree(v) and all(neutral(x) for x in rxlib.VAR.findall(v)):
            v = new
    return v


def compact(v):
    """an extended pattern without alternatives as an inline one"""
    v = re.sub(r'^\(\?x\)', '', v.strip())
    g = whole_group(v)
    i = False
    if g and 'x' in g[0]:
        i, v = 'i' in g[0], g[1]
    out = ''
    for t, k in pieces(v):
        if k == '(':
            m = GROUP.match(t)
            t = m[0].replace('x', '') + compact(t[m.end():-1]) + ')'
        out += '' if k.isspace() else t
    return '(?i:%s)' % out if i else out


def read(text):
    try:
        return yaml.load(text, Loader=LOADER)
    except yaml.YAMLError:
        return None


def scalar(v):
    """v as a YAML scalar on one line"""
    if read('a: ' + v) == {'a': v}:
        return v
    return "'%s'" % v.replace("'", "''")


# --- checks ------------------------------------------------------------------------

def leaks(v):
    if FREE.match(v.strip()):
        return 'flags without a group apply to the rest of patterns using it'
    if len(alternatives(v)) > 1:
        return 'alternatives without a group split patterns using it'


def empty(v):
    """an alternative without pattern, as in `(?x: # comment` + `| a | b )`; at the end it is deliberate"""
    p = core(v)
    if any(not a.strip() for a in alternatives(p)[:-1]) and len(p.strip()) > 1:
        return 'an empty alternative matches everywhere'


def never(v):
    if any(o in ('(?!', '(?<!') and not c.strip() for o, c in groups(v)):
        return 'a bare (?!) matches at the end of lines: (?!x)x'


def padded(p):
    for o, c in groups(p):
        if len(alternatives(c)) > 1 and (not c[:1].isspace() or not c[-1:].isspace()
                                         or any(not (a[:1].isspace() and a[-1:].isspace()) for a in alternatives(c))):
            return False
    return True


def whole_head(l):
    return re.fullmatch(r'\(\?xi?:\s*', l) is not None


def underfilled(lines):
    """a line broken although the next alternative fits, both on one line each"""
    if whole_head(lines[0]) and not lines[1].lstrip().startswith('#'):
        return True
    for n, (x, y) in enumerate(zip(lines, lines[1:])):
        if not y.startswith('| ') or x.startswith(('#', ' ')) or not (x.startswith('| ') or n == 0):
            continue
        after = lines[n + 2] if n + 2 < len(lines) else None
        alts = alternatives(y[2:]) if y.count('(') == y.count(')') else None
        if alts is None and n + 2 == len(lines):
            alts = alternatives(re.sub(r' \)$', '', y[2:]))
        if alts is None or len(alts) == 1 and after is not None and after.startswith(' '):
            continue
        t = x + ' | ' + alts[0].strip() + (' )' if len(alts) == 1 and after is None else '')
        if 4 + len(t) <= WIDTH:
            return True


def notation(name, raw, lines, v, neutral):
    """what is wrong with the notation of a variable, None if nothing"""
    if not lines:
        if len('  %s: %s' % (name, raw)) > MAX:
            return 'over %d columns: block notation' % MAX
        return 'list of alternatives: block notation' if is_list(v) else None
    if raw != '|-':
        return '%s instead of `|-`' % ('block scalar `%s`' % raw if raw else 'plain scalar over several lines')
    by_hand = any(v[:i].rpartition('\n')[2].strip() for i, _ in rxlib.comments(v))
    commented, v = v, without_comments(v)
    if v == commented and not is_list(v) and not bars(v) and len('  %s: %s' % (name, scalar(compact(v)))) <= MAX:
        return 'no list of alternatives: inline'
    g = whole_group(v)
    if not (g and g[0] in ('(?x:', '(?xi:')):
        return 'not in one extended group'
    if any(4 + len(l) > WIDTH and '://' not in l for l in lines):
        return 'over %d columns' % WIDTH
    if any(l != l.rstrip() for l in lines):
        return 'blanks at line ends'
    if by_hand:  # comments behind parts of the pattern: the layout belongs to them
        return
    if not padded(v):
        return 'alternatives of a group without blanks around'
    if extended(v, neutral)[:5] != v[:5]:
        return '(?i:…) in nested groups: set the flag on the outermost one'
    if is_list(v) and underfilled(lines):
        return 'lines not filled'


def family_variables(path):
    """variables of a syntax and those it extends"""
    import bailout_audit
    d = document(path)
    out = {}
    for e in d['extends']:
        base = bailout_audit.resolve(d['path'], e)
        if base:
            out.update(family_variables(base))
    out.update(d['variables'])
    return out


class Users:
    """the patterns of a syntax, its bases and all syntaxes extending it, with their variables"""
    def __init__(self, path):
        import bailout_audit
        self.all, self.classes = [], set()
        for s in bailout_audit.extending(path):
            known, docs, todo = family_variables(s), [], [s]
            while todo:
                d = document(todo.pop())
                docs.append(d)
                todo += [b for b in (bailout_audit.resolve(d['path'], e) for e in d['extends']) if b]
            self.all.append((known, {p for d in docs for p in d['patterns']} | set(known.values())))
        for known, patterns in self.all:
            for p in patterns:
                try:
                    inside = {v for t, k in _deep(p) if k == '[' for v in rxlib.VAR.findall(t)}
                except rxlib.PatternError:
                    inside = set(rxlib.VAR.findall(p)) if '[' in p else set()
                while inside - self.classes:
                    self.classes |= inside
                    inside = {w for v in inside for w in rxlib.VAR.findall(known.get(v, ''))}

    def breaks(self, name, v, new):
        """a nested variable which `new` changes: a `#` or blank to be matched in it (or in the
        override of a syntax extending this one) is a comment or nothing in an extended group"""
        for known, _ in self.all:
            if known.get(name) != v:
                continue
            try:
                if tree(rxlib.expand(v, known)) == tree(rxlib.expand(new, known)):
                    continue
            except rxlib.PatternError:
                pass
            for x in dict.fromkeys(rxlib.VAR.findall(v)):
                p = rxlib.expand(known.get(x, ''), known)
                if re.search(r'[#\s]', p):
                    return '{{%s}}: %s' % (x, ' '.join(known[x].split())[:60])
            return 'a nested variable'

    def affected(self, name, v):
        """a pattern which changes when v, the value of a variable, gets a group"""
        seen = set()
        for known, patterns in self.all:
            if known.get(name) != v:
                continue
            users, size = {name}, 0
            while len(users) != size:
                size = len(users)
                users |= {k for k, x in known.items() if users & set(rxlib.VAR.findall(x))}
            grouped = {**known, name: '(?:%s)' % v}
            for p in patterns - set(known.values()):
                if p in seen or not users & set(rxlib.VAR.findall(p)):
                    continue
                seen.add(p)
                try:
                    if tree(rxlib.expand(p, known)) != tree(rxlib.expand(p, grouped)):
                        return p
                except rxlib.PatternError:
                    return p


def _deep(p):
    for t, k in pieces(p):
        yield t, k
        if k == '(':
            yield from _deep(t[GROUP.match(t).end():-1])


_documents = {}


def document(path):
    """{path, extends, variables, patterns} of a syntax file"""
    path = os.path.abspath(path)
    if path not in _documents:
        d = read(open(path, encoding='utf-8', errors='replace').read()) or {}
        ext, out, todo = d.get('extends') or [], [], [d.get('contexts')]
        while todo:
            x = todo.pop()
            if isinstance(x, dict):
                out += [v for k, v in x.items() if k in ('match', 'escape') and isinstance(v, str)]
                todo += x.values()
            elif isinstance(x, list):
                todo += x
        _documents[path] = {'path': path, 'extends': [ext] if isinstance(ext, str) else ext, 'patterns': out,
                            'variables': {k: v for k, v in (d.get('variables') or {}).items() if isinstance(v, str)}}
    return _documents[path]


def section(text):
    """(start, end) of the entries below `variables:`"""
    m = re.search(r'^variables:.*\n', text, re.M)
    if not m:
        return 0, 0
    e = re.compile(r'^\w', re.M).search(text, m.end())
    return m.end(), e.start() if e else len(text)


def old_entries(path, rev):
    folder, name = os.path.split(os.path.abspath(path))
    p = subprocess.run(['git', '-C', folder, 'show', '%s:./%s' % (rev, name)], capture_output=True, text=True, encoding='utf-8')
    i, j = section(p.stdout)
    return {m[1]: (m[2], m[3]) for m in ENTRY.finditer(p.stdout[i:j])}


def process(path, write, rev):
    """prints the findings of a file, returns their number"""
    text = open(path, encoding='utf-8').read()
    i, j = section(text)
    try:
        values = (yaml.load(text, Loader=LOADER) or {}).get('variables') or {}
    except yaml.YAMLError as e:
        print('%s: error: %s' % (os.path.relpath(path), ' '.join(str(e).split())))
        return 1
    known = family_variables(path) if values else {}
    old = old_entries(path, rev) if rev else {}
    found, changed, users, want = [], 0, None, dict(values)

    def neutral(x):
        """the content of a variable does not depend on case flags around it"""
        if x not in known:
            return False
        p = rxlib.expand(known[x], known)
        return tree('(?i:%s)' % p) == tree('(?:%s)' % p)

    def entry(m):
        nonlocal changed, users
        name, raw, block = m[1], m[2].strip(), m[3]
        v = values.get(name)
        if not isinstance(v, str) or old.get(name) == (m[2], m[3]):
            return m[0]
        remark = re.search(r'(?:^|\s)#.*$', raw) if raw[:1] in '|>' or not block else None
        while remark and raw[:1] not in '|>' and read('a: ' + raw[:remark.start()]) != {'a': v}:
            remark = re.compile(r'\s#.*$').search(raw, remark.start() + 1)
        raw, remark = (raw[:remark.start()].strip(), remark[0]) if remark else (raw, '')
        try:
            tree(v)
        except rxlib.PatternError:  # a fragment, e.g. an opening bracket
            return m[0]
        lines = [l[4:] for l in block.rstrip('\n').split('\n')] if block else []
        note = lambda kind, t: found.append((name, kind, t))
        try:
            plain = without_comments(v)
            if never(plain):
                note('never', never(plain))
            if empty(plain):
                note('empty', empty(plain))
            style = leaks(plain) or notation(name, raw, lines, v, neutral)
            if not style:
                return m[0]
            users = users or Users(path)
            if name in users.classes:
                return m[0]
            if leaks(plain):
                p = users.affected(name, v)
                if p:
                    note('leak', '%s, e.g. %s' % (style, ' '.join(p.split())[:80]))
                    return m[0]
                style = 'not in one extended group'
            if not write:
                note('notation', style)
                return m[0]
            if any(v[:i].rpartition('\n')[2].strip() for i, _ in rxlib.comments(v)):
                note('by hand', 'comments behind parts of the pattern, left as it is: ' + style)
                return m[0]
            if v == plain and not is_list(v) and not bars(v) and len('  %s: %s' % (name, scalar(compact(v)))) <= MAX:
                new, out = compact(v), '  %s: %s%s\n' % (name, scalar(compact(v)), remark and '  ' + remark.strip())
            else:
                if v != plain and not (whole_group(v) or ('',))[0].startswith('(?x'):
                    note('by hand', 'comments in a part of the pattern, left as it is: ' + style)
                    return m[0]
                x = extended(v, neutral)
                out = fill(parse_block(x)[1], parse_block(x)[0])
                new = '\n'.join(out)
                if any(4 + len(l) > WIDTH and '://' not in l for l in out):
                    note('width', 'break by hand: a part or comment is longer than %d columns' % WIDTH)
                out = '  %s: |-%s\n' % (name, remark and ' ' + remark.strip()) + ''.join('    %s\n' % l for l in out)
            got = (read('variables:\n' + out) or {'variables': {}})['variables'].get(name)
            if got != new or tree(new) != tree(v):
                if v == plain:
                    note('skipped', 'the new notation would not be equivalent')
                else:
                    note('by hand', 'comments within alternatives, left as it is: ' + style)
                return m[0]
            nested = users.breaks(name, v, new)
            if nested:
                note('nested', 'left as it is, escape the `#` or blanks in %s' % nested)
                return m[0]
            changed += out != m[0]
            want[name] = new
            return out
        except rxlib.PatternError as e:
            if v != without_comments(v):
                note('by hand', 'comments within alternatives, left as it is')
            else:
                note('error', str(e))
            return m[0]
    new = text[:i] + ENTRY.sub(entry, text[i:j]) + text[j:]
    if new != text and (read(new) or {}).get('variables') != want:
        print('%s: error: nothing written, the file would not contain the new variables' % os.path.relpath(path))
        return 1
    for name, kind, t in found:
        print('%s: %s: %s: %s' % (os.path.relpath(path), name, kind, t))
    if write and new != text:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(new)
    if write:
        print('%s: %d variables rewritten' % (os.path.relpath(path), changed))
    return len(found)


def main():
    global WIDTH, MAX
    a = sys.argv[1:]
    if not a or '-h' in a or '--help' in a:
        print(__doc__.strip())
        sys.exit(0)
    opt = {}
    for k in ('--rev', '--width', '--max'):
        if k in a:
            opt[k] = a.pop(a.index(k) + 1)
            a.remove(k)
    WIDTH, MAX = int(opt.get('--width', WIDTH)), int(opt.get('--max', MAX))
    write = '--write' in a
    sys.exit(1 if sum(process(f, write, opt.get('--rev')) for f in a if f != '--write') else 0)


if __name__ == '__main__':
    main()
