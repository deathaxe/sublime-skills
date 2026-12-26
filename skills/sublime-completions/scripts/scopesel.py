"""scopesel.py: scope selectors as the documentation defines them (import only).

Precedence, tightest first: `( )`, `-` (not), `&`, `|`, `,`. `a b` matches a with b
somewhere below it in the stack, `a > b` with b directly below. Sublime Text's
`score_selector` and completions answer like this; its `syntax_tests` binary does not for
some combined selectors, so never test selectors by assertions.
"""
import re

_TOKEN = re.compile(r'[()&|,>-]|[\w+#$.][\w+#$.-]*|\S')


def parse(text):
    """-> tree of ('path', [(atom, is_child)]), ('or'|'and', [nodes]), ('not', node).
    Raises ValueError for text which is no selector."""
    tokens = _TOKEN.findall(text)
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take():
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def is_atom(t):
        return t is not None and bool(re.match(r'[\w+#$.]', t))

    def union():
        items = [conj()]
        while peek() in ('|', ','):
            take()
            items.append(conj())
        return items[0] if len(items) == 1 else ('or', items)

    def conj():
        items = [diff()]
        while peek() == '&':
            take()
            items.append(diff())
        return items[0] if len(items) == 1 else ('and', items)

    def diff():
        items = []
        if peek() != '-':
            items.append(primary())
        while peek() == '-':
            take()
            items.append(('not', primary()))
        return items[0] if len(items) == 1 else ('and', items)

    def primary():
        if peek() == '(':
            take()
            inner = union()
            if peek() != ')':
                raise ValueError('missing ) in %r' % text)
            take()
            return inner
        atoms = []
        child = False
        while is_atom(peek()) or peek() == '>':
            if peek() == '>':
                take()
                child = True
            else:
                atoms.append((take(), child))
                child = False
        if not atoms or child:
            raise ValueError('scope name expected at %r in %r' % (peek(), text))
        return ('path', atoms)

    if not tokens:
        return ('path', [])
    tree = union()
    if pos < len(tokens):
        raise ValueError('unexpected %r in %r' % (peek(), text))
    return tree


def covers(atom, scope):
    return scope == atom or scope.startswith(atom + '.')


def match(node, stack):
    """Does the tree match the scope stack (list, outermost first)?"""
    kind = node[0]
    if kind == 'or':
        return any(match(n, stack) for n in node[1])
    if kind == 'and':
        return all(match(n, stack) for n in node[1])
    if kind == 'not':
        return not match(node[1], stack)
    path = node[1]

    def walk(i, start, child):
        if i == len(path):
            return True
        end = min(start + 1, len(stack)) if child else len(stack)
        return any(covers(path[i][0], stack[k])
                   and walk(i + 1, k + 1, i + 1 < len(path) and path[i + 1][1])
                   for k in range(start, end))

    return walk(0, 0, False)


def atoms(node):
    """All scope names of a tree."""
    kind = node[0]
    if kind == 'path':
        for atom, _ in node[1]:
            yield atom
    elif kind == 'not':
        yield from atoms(node[1])
    else:
        for n in node[1]:
            yield from atoms(n)
