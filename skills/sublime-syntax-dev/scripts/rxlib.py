"""rxlib.py: patterns of syntax definitions as text and as trees (library, no script)

Text helpers respect escapes, character classes and groups. tree() normalizes a pattern: two
patterns with equal trees match alike, whatever their blanks, comments, redundant groups and
places of flags are. Used by varfmt.py and patdiff.py (sublime-syntax-test).
"""
import re

GROUP = re.compile(r'\((?:\?(?:<\w+>|<?[=!]|>|[a-z-]*:))?')
QUANT = re.compile(r'(?:[*+?]|\{\d+(?:,\d*)?\}|\{,\d+\})[?+]?')
VAR = re.compile(r'\{\{([\w-]+)\}\}')
FLAGS = re.compile(r'\(\?([imsx]*)(?:-([imsx]+))?([:)])')
ESCAPE = re.compile(r'\\(?:x\{[0-9A-Fa-f]+\}|x[0-9A-Fa-f]{1,2}|k<\w+>|[pP]\{\^?\w+\}|.)', re.S)


class PatternError(ValueError):
    pass


def close(p, i):
    """index behind the group or character class beginning at i"""
    try:
        if p[i] == '[':
            j = i + 1
            if p[j] == '^':
                j += 1
            if p[j] == ']':
                j += 1
            while p[j] != ']':
                if p[j] == '\\':
                    j += 2
                elif p.startswith('[:', j):
                    j = p.index(':]', j) + 2
                elif p[j] == '[':
                    j = close(p, j)
                else:
                    j += 1
            return j + 1
        j = i + 1
        while p[j] != ')':
            j = j + 2 if p[j] == '\\' else close(p, j) if p[j] in '([' else j + 1
        return j + 1
    except (IndexError, ValueError):
        raise PatternError('unclosed %s: %s' % (p[i], p[i:i + 40]))


def pieces(p):
    """(text, kind) of p: escapes, classes, groups and variables in one piece (kinds `\\`, `[`,
    `(`, `{{`), any other character on its own (kind: the character)"""
    i = 0
    while i < len(p):
        if p[i] == '\\':
            j, k = i + 2, '\\'
        elif p[i] in '([':
            j, k = close(p, i), p[i]
        else:
            m = VAR.match(p, i)
            j, k = (m.end(), '{{') if m else (i + 1, p[i])
        yield p[i:j], k
        i = j


def alternatives(p):
    """texts between the `|` of p outside of groups"""
    out = ['']
    for t, k in pieces(p):
        if k == '|':
            out.append('')
        else:
            out[-1] += t
    return out


def groups(p):
    """all groups of p, nested ones too, as (opener, content)"""
    for t, k in pieces(p):
        if k == '(':
            m = GROUP.match(t)
            yield m[0], t[m.end():-1]
            yield from groups(t[m.end():-1])


def whole_group(p):
    """(opener, content) if one group without quantifier spans p, else None"""
    if p[:1] == '(' and close(p, 0) == len(p):
        m = GROUP.match(p)
        return m[0], p[m.end():-1]


def comments(p):
    """(start, end) of the comments of p, `# …` in extended parts or `(?#…)`; brackets in them do
    not count"""
    out, i, x = [], 0, [False]
    while i < len(p):
        c = p[i]
        if c == '\\':
            i += 2
        elif c == '[':
            i = close(p, i)
        elif c == '#' and x[-1] or p.startswith('(?#', i):
            j = p.find('\n', i) if c == '#' else p.find(')', i) + 1
            j = len(p) if j < 1 else j
            out.append((i, j))
            i = j
        elif c == '(':
            f = FLAGS.match(p, i)
            now = x[-1] and 'x' not in (f[2] or '') or 'x' in f[1] if f else x[-1]
            if f and f[3] == ')':
                x[-1] = now
            else:
                x.append(now)
            i = f.end() if f else i + 1
        else:
            if c == ')' and len(x) > 1:
                x.pop()
            i += 1
    return out


def without_comments(p):
    """p without its comments"""
    for i, j in reversed(comments(p)):
        p = p[:i] + p[j:]
    return p


def expand(p, variables, depth=0):
    """p with all known variables replaced"""
    if depth > 50:
        raise PatternError('recursive variable in ' + p[:40])
    return VAR.sub(lambda m: expand(variables[m[1]], variables, depth + 1) if m[1] in variables else m[0], p)


def tree(p):
    """normalized syntax tree; variables which are not expanded are atoms"""
    n, i = _alternation(p, 0, frozenset())
    if i != len(p):
        raise PatternError('unbalanced `)`: ' + p[:i + 1][-40:])
    return n


def _cased(t):
    return any(c.isalpha() for c in t)


def _alternation(p, i, fl):
    out = []
    while True:
        n, i, fl = _sequence(p, i, fl)
        out += n[1] if n[0] == 'alt' else [n]
        if i >= len(p) or p[i] != '|':
            return (out[0] if len(out) == 1 else ('alt', out)), i
        i += 1


def _sequence(p, i, fl):
    out = []
    while i < len(p) and p[i] not in '|)':
        c = p[i]
        if 'x' in fl and c in ' \t\n\r':
            i += 1
            continue
        if 'x' in fl and c == '#':
            i = (p.find('\n', i) + 1) or len(p)
            continue
        if p.startswith('(?#', i):
            i = (p.find(')', i) + 1) or len(p)
            continue
        var = VAR.match(p, i)
        inline = None
        if var:
            node, i = ('var', var[1]), var.end()
        elif c == '(':
            f = FLAGS.match(p, i)
            if f:
                inner = (fl | set(f[1])) - set(f[2] or '')
                if f[3] == ')':  # up to the end of the surrounding group
                    fl, i = frozenset(inner), f.end()
                    continue
                node, j = _alternation(p, f.end(), frozenset(inner))
                inline = node[1] if node[0] == 'seq' else None
            else:
                m = GROUP.match(p, i)
                node, j = _alternation(p, m.end(), fl)
                node = (m[0], node)
            if p[j:j + 1] != ')':
                raise PatternError('unclosed group: ' + p[i:i + 40])
            i = j + 1
        elif c == '[':
            j = close(p, i)
            t = p[i:j]
            node = ('class', t, 'i' in fl and _cased(re.sub(r'\[:\^?\w+:\]|\\.', '', t)))
            i = j
        elif c == '\\':
            m = ESCAPE.match(p, i)
            if not m:
                raise PatternError('pattern ends with a backslash')
            node, i = (('escape', m[0]) if m[0][1].isalnum() else ('char', m[0][1], False)), m.end()
        elif c in '^$.':
            node, i = ('meta', c), i + 1
        else:
            ci = 'i' in fl and _cased(c)
            node, i = ('char', c.lower() if ci else c, ci), i + 1
        q = QUANT.match(p, i)
        if not q and inline is not None:
            out += inline
            continue
        while q:
            node, i = ('repeat', q[0], node), q.end()
            q = QUANT.match(p, i)
        out.append(node)
    return (out[0] if len(out) == 1 else ('seq', out)), i, fl


def ungrouped(p):
    """p, as value of a variable, changes the patterns using it: `a|b`, `(?x) a`"""
    p = without_comments(p).strip()
    return bool(re.match(r'\(\?[imsx]+\)', p)) or len(alternatives(p)) > 1


def same(u, v):
    """two values of a variable differ in their notation at most"""
    try:
        return u == v or ungrouped(u) == ungrouped(v) and tree(u) == tree(v)
    except PatternError:
        return False
