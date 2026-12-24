#!/usr/bin/env python3
"""wordsort.py [--write] [--rev REV] [--list] <syntax> ...

Alphabetical order of word lists: the alternatives of each group of words in variables and
`match` patterns (`(?i:cascade|restrict)`), nested groups first. Without --write: findings, exit 1
on any. --rev: only lines changed since REV. --list: word lists which can not be sorted fully.

- key: the first text an alternative matches, ignoring case (`char(?:acter)?` is `character`)
- comments within a list separate parts, each is sorted on its own
- variables, symbols and lookaheads (`{{reserved}} | nulls`, `:=|\\bin\\b`) keep their places
- an alternative matching the beginning of another one stays behind it if the order decides:
  `national\\s+char` and `national\\s+char\\s+varying`; `int` and `integer` if a pattern using the
  list does not continue with a word boundary, blank or bracket
- left alone: groups with captures in their alternatives, or repeated by a quantifier, and
  variables without a group around their alternatives (varfmt.py: leak)

A group followed by nothing in a lookahead is free in its order. Verify with dumpdiff.py
(sublime-syntax-test); patdiff.py reports each sorted pattern as changed.
"""
import os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rxlib
import varfmt
from rxlib import GROUP, QUANT, VAR, alternatives, pieces

LIMIT = 4000
OTHER = [('|', '|')]  # further alternatives of the surrounding group
CAPTURE = re.compile(r'(?<!\\)\((?!\?)')
RULE = re.compile(r"^( *(?:- )?(?:match|escape): )(?!\|)(\S.*)$", re.M)
BLOCK = re.compile(r'^( *)(- )?match: \|-\n((?:\1    .*\n)+)', re.M)


# --- order -------------------------------------------------------------------------

def extended(opener, x):
    """does a blank mean nothing within a group? x: around it"""
    m = re.match(r'\(\?([a-z]*)(?:-([a-z]*))?[:)]', opener)
    return bool(m and 'x' in m[1] or x and not (m and 'x' in (m[2] or '')))


def trim(alt, x):
    """(blanks, alternative, blanks); they mean nothing in an extended pattern only"""
    return re.fullmatch(r'(\s*)((?:\\.|[^\\])*?)(\s*)', alt, re.S).groups() if x else ('', alt, '')


def head(alt, x):
    """sort key of an alternative, None if it does not begin with a word"""
    k = _text(trim(alt, x)[1], x).lower()
    return k if re.match(r'\w', k) else None


def _text(p, x):
    out = ''
    for t, k in pieces(p):
        if k == '(':
            m = GROUP.match(t)
            if not re.match(r'\(\?<?[=!]', m[0]):
                out += _text(alternatives(t[m.end():-1])[0], extended(m[0], x))
        elif k == '{{':
            out += '\0'  # sorts as itself: a variable at the beginning is no word
        elif k == '[':
            out += t[1] if re.fullmatch(r'\[\w+\]', t) else '\0'
        elif k == '\\':
            out += {'s': ' ', 'b': '', 'B': ''}.get(t[1], '\0' if t[1].isalnum() else t[1])
        elif k not in '?*+' and not (x and k.isspace()):
            out += t
    return out


def words(p, known, x):
    """texts matched by p in lower case, None if they are not countable; ` ` for blanks"""
    out = {''}
    L = list(pieces(p))
    i = 0
    while i < len(L):
        t, k = L[i]
        i += 1
        q = QUANT.match(''.join(x for x, _ in L[i:]))
        n = len(q[0]) if q else 0
        while n > 0:
            n -= len(L[i][0])
            i += 1
        q = q[0] if q else ''
        if k == '(':
            m = GROUP.match(t)
            if re.match(r'\(\?<?[=!]', m[0]):
                continue
            new = union(t[m.end():-1], known, extended(m[0], x))
        elif k == '{{':
            new = union(known[t[2:-2]], known, x) if t[2:-2] in known else None
        elif k == '[':
            new = set(t[1:-1].lower()) if re.fullmatch(r'\[\w+\]', t) else None
        elif k == '\\':
            new = {'s': {' '}, 'b': {''}, 'B': {''}}.get(t[1], None if t[1].isalnum() else {t[1]})
            if t == r'\s':
                q = q.replace('+', '').replace('*', '?')
        elif x and k.isspace():
            continue
        else:
            new = None if k in '.^$' else {t.lower()}
        if new is None or q not in ('', '?'):
            return None
        out = {a + b for a in out for b in (new | {''} if q else new)}
        if len(out) > LIMIT:
            return None
    return out


def begin(alt):
    """{first character} of an alternative, empty if it is no literal one"""
    return {alt[0].lower()} if re.match(r'\w(?![?*{])', alt) else set()


def union(p, known, x):
    out = set()
    for a in alternatives(p):
        w = words(a, known, x)
        if w is None:
            return None
        out |= w
    return out


def order(alts, known, bounded, x):
    """(new order of the indices of alts, complete) or None if there is nothing to sort"""
    keys = [head(a, x) for a in alts]
    if sum(k is not None for k in keys) < 2 or any(CAPTURE.search(a) for a in alts):
        return None
    todo = sorted((n for n, k in enumerate(keys) if k is not None), key=lambda n: keys[n])
    it = iter(todo)
    new = [n if keys[n] is None else next(it) for n in range(len(alts))]
    if new == list(range(len(alts))) or bounded == 'free':
        return new, True
    before = {n: set() for n in new}  # alternatives which have to stay in front of n
    place = {n: i for i, n in enumerate(new)}

    def keep(a, b):
        a, b = min(a, b), max(a, b)
        if place[a] > place[b]:
            before[b].add(a)
    W = [words(trim(a, x)[1], known, x) for a in alts]
    first = [begin(trim(a, x)[1]) if w is None else {t[:1] for t in w} if '' not in w else set()
             for a, w in zip(alts, W)]
    owners = {}
    for n, w in enumerate(W):
        for x in w or ():
            owners.setdefault(x, []).append(n)
    for n, w in enumerate(W):
        if w is None:  # not countable: the same first letter is enough
            for m in range(len(alts)):
                if m != n and (not first[m] or not first[n] or first[m] & first[n]):
                    keep(m, n)
            continue
        for t in w:
            for i in range(len(t)):
                if t[:i] in owners and not (bounded and re.match(r'\w', t[i])):
                    for m in owners[t[:i]]:
                        if m != n:
                            keep(m, n)
    done, left, complete = [], list(new), True
    while left:
        n = next(n for n in left if not before[n].intersection(left))
        complete = complete and n == left[0]
        left.remove(n)
        done.append(n)
    return done, complete


def follow(L, known):
    """what comes behind a list: 'free' (the end of a lookahead), True (never a word character),
    False, or 'end' (of the pattern). L: pieces, closing brackets as (opener, ')')"""
    n = 0
    while n < len(L):
        t, k = L[n]
        n += 1
        if k == ')':
            if re.match(r'\(\?<?[=!]', t):
                return 'free'
        elif k == '|':  # the other alternatives are no continuation
            while n < len(L) and L[n][1] != ')':
                n += 1
        elif k == '\\':
            if t == r'\s' and n < len(L) and L[n][1] in '*?':
                n += 1
                continue
            return t in (r'\b', r'\s') or not t[1].isalnum()
        elif k == '(':
            m = GROUP.match(t)
            inner = [follow(list(pieces(a)), known) for a in alternatives(t[m.end():-1])]
            if m[0] == '(?!':
                if re.fullmatch(r'\(\?!\s*\\w\s*\)', t):
                    return True
            elif 'end' in inner or n < len(L) and L[n][1] in '*?':
                return False
            else:
                return all(inner)
        elif k == '{{':
            return t[2:-2] in known and follow([('(?:%s)' % known[t[2:-2]], '(')] + L[n:], known) is True
        elif not k.isspace():
            return not re.match(r'[\w*+?\[.]', k)
    return 'end'


def sort(p, known, uses, rest=(), x=False):
    """p with sorted lists. rest: the pieces behind p, closing brackets as (opener, ')'); uses:
    what follows the whole pattern (see follow); x: extended, blanks mean nothing"""
    x = extended(p, x) if re.match(r'\(\?[a-z]+\)', p) else x
    alts, new = alternatives(p), []
    for a in alts:
        L, out = list(pieces(a)), ''
        for n, (t, k) in enumerate(L):
            behind = L[n + 1:]
            if k == '(' and not (behind and behind[0][1] in '*+{'):
                m = GROUP.match(t)
                tail = [(m[0], ')')] + (behind[1:] if behind and behind[0][1] == '?' else behind)
                t = m[0] + sort(t[m.end():-1], known, uses, tail + OTHER * (len(alts) > 1) + list(rest), extended(m[0], x)) + ')'
            out += t
        new.append(out)
    if len(new) < 2:
        return p if new == alts else new[0]
    f = follow(list(rest), known)
    o = order(new, known, uses if f == 'end' else f, x)
    if not o:
        return '|'.join(new)
    if not o[1]:
        partly.append(' '.join(p.split()))
    slots = [trim(a, x) for a in new]
    return '|'.join(slots[i][0] + slots[n][1] + slots[i][2] for i, n in enumerate(o[0]))


partly = []  # lists which could not be sorted fully


class Continuations:
    """what follows the variables of a syntax in all patterns using them, hosts included"""
    def __init__(self, path):
        self.known = {k: rxlib.without_comments(v) if '#' in v else v
                      for k, v in varfmt.family_variables(path).items()}
        self.index, self.cache = {}, {}
        for known, patterns in varfmt.Users(path).all:
            names = {}
            for k, v in known.items():
                names.setdefault(v, []).append(k)
            for p in patterns:
                q = rxlib.without_comments(p) if '#' in p else p
                for x in set(VAR.findall(q)):
                    self.index.setdefault(x, set()).update((q, w) for w in names.get(p, [None]))

    def of(self, name, seen=()):
        """'free', True or False, see follow()"""
        if name not in self.cache or seen:
            found = set()
            for p, owner in self.index.get(name, ()):
                for rest in self.behind(p, name):
                    f = follow(rest, self.known)
                    if f == 'end':
                        f = owner is not None and owner not in seen and self.of(owner, (*seen, name))
                    found.add(f)
            f = False if False in found or not found else True if True in found else 'free'
            if seen:
                return f
            self.cache[name] = f
        return self.cache[name]

    def behind(self, p, name, rest=()):
        alts = alternatives(p)
        for a in alts:
            if '{{%s}}' % name not in a:
                continue
            L = list(pieces(a))
            for n, (t, k) in enumerate(L):
                tail = L[n + 1:] + OTHER * (len(alts) > 1) + list(rest)
                if t == '{{%s}}' % name:
                    yield tail
                elif k == '(':
                    m = GROUP.match(t)
                    yield from self.behind(t[m.end():-1], name, [(m[0], ')')] + tail)


def same(old, new):
    """do two patterns differ in the order of alternatives at most?"""
    def canon(n):
        if isinstance(n, (tuple, list)):
            n = [canon(x) for x in n]
            return [n[0], sorted(n[1], key=repr)] if n and n[0] == 'alt' else n
        return n
    return canon(rxlib.tree(old)) == canon(rxlib.tree(new))


# --- files -------------------------------------------------------------------------

def changed_lines(path, rev):
    folder, name = os.path.split(os.path.abspath(path))
    p = subprocess.run(['git', '-C', folder, 'diff', '-U0', rev, '--', name], capture_output=True, text=True, encoding='utf-8')
    out = set()
    for m in re.finditer(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', p.stdout, re.M):
        out |= set(range(int(m[1]), int(m[1]) + int(m[2] or 1)))
    return out


def process(path, write, rev, listing):
    text = open(path, encoding='utf-8').read()
    uses = Continuations(path)
    known = uses.known
    lines = changed_lines(path, rev) if rev else None
    values = varfmt.document(path)['variables']
    found = []
    i, j = varfmt.section(text)

    def skip(m, base=0):
        if lines is None:
            return False
        a = text.count('\n', 0, base + m.start()) + 1
        return not lines & set(range(a, a + m[0].rstrip('\n').count('\n') + 1))

    def report(m, base, name, old, new):
        found.append('%s:%d: %s: %s' % (os.path.relpath(path), text.count('\n', 0, base + m.start()) + 1, name,
                                        ' '.join(old.split())[:70]))

    def variable(m):
        name, raw = m[1], m[2].strip()
        v = values.get(name)
        if v is None or skip(m, i) or '|' not in v or rxlib.ungrouped(v):
            return m[0]
        try:
            behind = uses.of(name)
            if raw == '|-':
                g = rxlib.whole_group(rxlib.without_comments(v))
                if not g or 'x' not in g[0] or any(v[:a].rpartition('\n')[2].strip() for a, _ in rxlib.comments(v)):
                    return m[0]
                opener, items = varfmt.parse_block(v)
                out, part = [], []
                for x in items + [('#', None)]:
                    if x[0] == 'a':
                        part.append(x[1])
                        continue
                    if part:
                        s = sort(' | '.join(part), known, behind, [(opener, ')')], True)
                        out += [('a', a.strip()) for a in alternatives(s)]
                    part = []
                    if x[1] is not None:
                        out.append(x)
                lines = varfmt.fill(out, opener)
                if out == items or not same(v, '\n'.join(lines)):
                    return m[0]
                report(m, i, name, v, None)
                return '  %s: |-\n' % name + ''.join('    %s\n' % l for l in lines)
            new = sort(v, known, behind)
            if new == v or m[3] or not same(v, new):
                return m[0]
            report(m, i, name, v, new)
            return '  %s: %s\n' % (name, varfmt.scalar(new))
        except rxlib.PatternError:
            return m[0]

    def rule(m, base):
        raw = m[2]
        if '|' not in raw or skip(m, base):
            return m[0]
        v = varfmt.read('a: ' + raw)
        v = v and v.get('a')
        try:
            new = sort(v, known, False)
        except (rxlib.PatternError, TypeError):
            return m[0]
        if new == v or not same(v, new):
            return m[0]
        report(m, base, 'match', v, new)
        out = "'%s'" % new.replace("'", "''") if raw[0] == "'" else varfmt.scalar(new)
        return m[1] + out

    def block(m, base):
        v = '\n'.join(l.strip() for l in m[3].split('\n')).strip()
        if '|' not in v or skip(m, base) or '#' in v:
            return m[0]
        try:
            new = sort(v, known, False)
        except rxlib.PatternError:
            return m[0]
        if new != v:
            report(m, base, 'match (sort by hand)', v, new)
        return m[0]

    def rules(base, end):  # contexts stand before or behind the variables
        part = text[base:end]
        BLOCK.sub(lambda m: block(m, base), part)
        return RULE.sub(lambda m: rule(m, base), part)
    new = rules(0, i) + varfmt.ENTRY.sub(variable, text[i:j]) + rules(j, len(text))
    for f in found:
        print(f)
    if listing:
        for p in dict.fromkeys(partly):
            print('%s: not sorted fully: %s' % (os.path.relpath(path), p[:150]))
    partly.clear()
    if write and new != text:
        if varfmt.read(new) is None:
            print('%s: error: nothing written, the result is no YAML' % path)
            return 1
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(new)
    if write:
        print('%s: %d lists sorted' % (os.path.relpath(path), len(found)))
    return len(found)


def main():
    a = sys.argv[1:]
    if not a or '-h' in a or '--help' in a:
        print(__doc__.strip())
        sys.exit(0)
    rev = a.pop(a.index('--rev') + 1) if '--rev' in a else None
    files = [x for x in a if not x.startswith('--')]
    sys.exit(1 if sum(process(f, '--write' in a, rev, '--list' in a) for f in files) else 0)


if __name__ == '__main__':
    main()
