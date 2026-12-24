#!/usr/bin/env python3
"""bailout_audit.py [--list oneshot|branch|maybe|unreachable] <syntax> ...

Contexts which can get stuck or are dead, resolved through `extends`, `meta_prepend` /
`meta_append` and includes (pass the base syntax and its dialects):

  oneshot      every match ends the context (pop, set, fail), but no final rule catches other
               tokens: `x-separator` with nothing but `:` + `pop: 1` stays on the stack until a
               separator shows up anywhere. Add `else-pop` (`maybe-<x>`), or a rule scoping
               anything else invalid (`expect-<x>`)
  maybe        context named `maybe-…` without a final bailout, looping or not: the name says
               it ends with `else-pop`
  branch       context of a `branch` without a final `(?=\\S)` + `fail: <branch point>` (or a
               pop, where every alternative would end alike), the last one without `else-pop`;
               or a last one that fails (nothing is left to try)
  unreachable  contexts no syntax of the family reaches from `main` or `prototype`, and no
               other syntax including the family mentions: dead code

Exempt by design: strings, comments and names (`meta_include_prototype: false` or a string or
comment scope), looping contexts (any rule which neither ends nor is a comment), bodies ended
only by shared bailouts (`pop-before-*`, `pop-at-*`, `pop-on-*`), complementary lookaheads
(`(?=\\s*(?!\\()\\S)`). Other looping contexts lacking their bailout are not found: they may
be hosts.
Exit 1 on findings. mutate.py (sublime-syntax-test) imports guaranteed() from here.
"""
import collections, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tree_sort
import yaml

LOADER = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)
CATCH = {r'(?=\S)', '', '(?=.)', '.', r'\S', r'(?=[\s\S])'}
OPTIONAL = re.compile(r'^(?:[^()|]|\((?:[^()])*\))*\|\(\?=\\S\)$')  # \bto\b|(?=\S): a token or anything else
COMPLEMENT = re.compile(r'^\(\?=.*\(\?!.*\\S\)$', re.S)  # (?=\s*(?!\()\S): all but the matches
SHARED = re.compile(r'pop-(?:before|at|on)-')
_models, _checkouts = {}, {}


def resolve(path, extends):
    """file of an `extends` value, in the package or a sibling one, or None"""
    if extends.startswith('Packages/'):
        d = os.path.dirname(os.path.abspath(path))
        while d != os.path.dirname(d):  # syntaxes may lie in subfolders of their package
            d = os.path.dirname(d)
            cand = os.path.join(d, extends[9:])
            if os.path.exists(cand):
                return cand
    return tree_sort.resolve(path, extends)  # nested files, bare names of neighbours


def checkout(path):
    """{file: (text, files it extends)} of all syntaxes of the package and its siblings"""
    pkg = os.path.dirname(os.path.abspath(path))
    above, sep, rest = (pkg + os.sep).rpartition(os.sep + 'Packages' + os.sep)
    top = above + os.sep + 'Packages' if sep and rest else os.path.dirname(pkg)  # (it may lie in a subfolder)
    if top not in _checkouts:
        res = _checkouts[top] = {}
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            if root == top:
                continue
            for f in files:
                if f.endswith('.sublime-syntax'):
                    p = os.path.join(root, f)
                    t = open(p, encoding='utf-8', errors='replace').read()
                    head = re.match(r'(?:.*\n)*?(?=(?:contexts|variables):|\Z)', t)[0]
                    ext = re.search(r'^extends:((?:.*\n)(?:\s*-.*\n)*)', head, re.M)
                    refs = targets(yaml.load(ext[1], Loader=LOADER)) if ext else []
                    res[p] = t, {os.path.normpath(b) for b in (resolve(p, r) for r in refs) if b}
    return _checkouts[top]


def extending(path):
    """a syntax and all syntaxes extending it, transitively, of any package"""
    known, out = checkout(path), [os.path.abspath(path)]
    for p in out:
        out += [q for q, (_, ext) in known.items() if p in ext and q not in out]
    return out


def model(path):
    """(contexts {name: rules}, variables) of a syntax merged with its base syntaxes; every
    rule names its file (_file) and the context defining it (_ctx)."""
    path = os.path.abspath(path)
    if path in _models:
        return _models[path]
    with open(path, encoding='utf-8') as f:
        d = yaml.load(f, Loader=LOADER) or {}
    ctxs, variables = {}, {}
    ext = d.get('extends') or []
    for e in [ext] if isinstance(ext, str) else ext:
        b = resolve(path, e)
        if b:
            c, v = model(b)
            ctxs.update(c); variables.update(v)
    variables.update(d.get('variables') or {})
    for name, rules in (d.get('contexts') or {}).items():
        rules = [dict(r, _file=path, _ctx=name) for r in rules if isinstance(r, dict)] \
            if isinstance(rules, list) else []
        if any('meta_prepend' in r for r in rules):
            rules = rules + ctxs.get(name, [])
        elif any('meta_append' in r for r in rules):
            rules = ctxs.get(name, []) + rules
        ctxs[name] = rules
    _models[path] = ctxs, variables
    return _models[path]


def targets(value):
    """context names of a push, set or branch value"""
    if isinstance(value, str):
        return [value]
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def flat(ctxs, name, seen=()):
    """match rules of a context, includes resolved; _via: the contexts they came through"""
    out = []
    for r in ctxs.get(name, []):
        inc = r.get('include')
        if inc in ctxs and inc not in seen and inc != name:
            out += flat(ctxs, inc, seen + (name,))
        elif 'match' in r:
            out.append(dict(r, _via=seen + (name,)))
    return out


def ends(rule):
    return any(k in rule for k in ('pop', 'set', 'fail'))


def catch_all(rules):
    return next((r for r in rules if ends(r) and (r['match'] in CATCH or OPTIONAL.match(r['match']) or COMPLEMENT.match(r['match']))), None)


def is_text(ctxs, name):
    """strings, comments, names: every character belongs to them until their own end"""
    metas = [r for r in ctxs.get(name, []) if 'match' not in r and 'include' not in r]
    return any(r.get('meta_include_prototype') == 'false' or re.search(
        r'\b(?:string|comment)\.', r.get('meta_scope', '') + ' ' + r.get('meta_content_scope', '')) for r in metas)


def rules_of(ctxs, name=None):
    """the rules of a context (default: of all), those of its inline contexts included"""
    stack = [r for n in ([name] if name else ctxs) for r in ctxs[n]]
    while stack:
        r = stack.pop()
        yield r
        for key in ('push', 'set'):
            v = r.get(key)
            for x in v if isinstance(v, list) else ():  # [rule, ...] or [name, [rule, ...]]
                stack += [y for y in (x if isinstance(x, list) else [x]) if isinstance(y, dict)]


def entries(ctxs, name):
    """[(rule, on top)] of the rules pushing, setting or branching to a context"""
    out = []
    for r in rules_of(ctxs):
        for key in ('push', 'set', 'branch'):
            t = targets(r.get(key))
            if name in t:
                out.append((r, key == 'branch' or t[-1] == name))
    return out


def split_top(pattern):
    """the alternatives of a pattern outside of any brackets"""
    parts, depth, last = [], 0, 0
    for m in re.finditer(r'\\.|\[(?:\\.|[^\]\\])*\]|[()|]', pattern, re.S):
        if m[0] == '|' and not depth:
            parts.append(pattern[last:m.start()]); last = m.end()
        depth += {'(': 1, ')': -1}.get(m[0], 0)
    return parts + [pattern[last:]]


def alternatives(pattern, variables, depth=0):
    """the tokens a pattern starts with, as a set of plain texts, None if an alternative is
    no plain word list or character: `\\b(?i:a|b)\\b...` -> {a, b}, `\\(...` -> {(}"""
    parts = split_top(pattern.strip())
    if len(parts) > 1:
        res = [alternatives(p, variables, depth) for p in parts]
        return None if None in res else set().union(*res)
    p = re.sub(r'^(?:\\b|\\s[*+]|\s)+', '', parts[0])
    m = re.match(r'\(\?i:([\w|]+)\)(?![*?])', p)
    if m:
        return set(m[1].lower().split('|'))
    m = re.match(r'(\\[^\w\s]|[^\w\s\\()\[\]{}|?*+.^$])(?![*?])', p)
    if m:
        return {m[1].lstrip('\\')}
    m = re.match(r'\{\{(\w+)\}\}(?![*?])', p)
    if not m or depth > 9:
        return None
    if m[1].endswith(('_quote', 'identifier')) or m[1] not in variables:
        return {m[0]}  # compared by name: hosts override them
    return alternatives(variables[m[1]].strip() + p[m.end():], variables, depth + 1)


def guaranteed(ctxs, variables, name):
    """True when every entry of a one-shot context puts it on top of the stack by a lookahead
    at one of the tokens ending it: its final bailout is never reached unless an embedding
    syntax injects rules (with_prototype), so no fixture can test it."""
    take = set()
    for r in flat(ctxs, name):
        if not ends(r):
            if any('comment' in c for c in r['_via']):
                continue
            return False  # it stays: the next token may be any
        if not r['match'].startswith(('(?=', '(?!')) and r['match'] not in CATCH:
            take |= alternatives(r['match'], variables) or set()
        elif r['match'].startswith('(?=') and ends(r) and r['match'] not in CATCH:
            take |= alternatives(r['match'][3:-1], variables) or set()
    seen = entries(ctxs, name)
    if not seen or not take:
        return False
    for r, top in seen:
        i = r['match'].rfind('(?=') if top else -1
        # the lookahead must be the end of the pattern (one closing bracket: its own)
        ahead = r['match'][i + 3:] if i >= 0 else ''
        if not ahead.endswith(')') or tail_open(ahead[:-1]):
            return False
        alt = alternatives(ahead[:-1], variables)
        if not alt or not alt <= take:
            return False
    return True


def tail_open(p):
    """True when the brackets of a pattern part do not match (its group ended earlier)"""
    depth = 0
    for m in re.finditer(r'\\.|\[(?:\\.|[^\]\\])*\]|[()]', p, re.S):
        depth += {'(': 1, ')': -1}.get(m[0], 0)
        if depth < 0:
            return True
    return depth != 0


def reached(ctxs, start):
    """names reached from the start contexts by any reference"""
    todo, seen = [n for n in start if n in ctxs], set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for r in rules_of(ctxs, n):
            refs = targets(r.get('include')) + targets(r.get('embed')) + [
                q['include'] for q in r.get('with_prototype') or () if 'include' in q]
            for key in ('push', 'set', 'branch'):
                refs += targets(r.get(key))
            todo += [x for x in (y.rsplit('#', 1)[-1] for y in refs) if x in ctxs]
    return seen


def foreign_words(files):
    """words of the syntaxes which name one of the files, but are none of them"""
    known, names = checkout(files[0]), []
    for f in files:
        m = re.search(r'^scope:\s*([\w.+-]+)', known[f][0], re.M)
        names += ['/' + os.path.basename(f)] + (['scope:' + m[1]] if m else [])
    out = set()
    for f, (t, _) in known.items():
        if f not in files and any(n in t for n in names):
            out.update(re.findall(r'[\w-]+', t))
    return out


def line_of(path, name, cache={}):
    if path not in cache:
        cache[path] = open(path, encoding='utf-8').read().split('\n')
    return next((i for i, l in enumerate(cache[path], 1) if l.startswith('  %s:' % name)), 0)


def unreachable(paths):
    """{context: file} of the contexts defined in the given syntaxes which neither these nor
    any syntax extending them reach: a context is not visible elsewhere"""
    res = {}
    for path in map(os.path.abspath, paths):
        members = extending(path)
        other, alive = foreign_words(members), set()
        for p in members:
            ctxs, _ = model(p)
            alive |= reached(ctxs, ['main', 'prototype'] + [n for n in ctxs if n in other])
        for n, rules in model(path)[0].items():
            # (extensions and overrides of an inherited context live with it)
            if n not in alive and all(r['_file'] == path for r in rules):
                res[n] = path
    return res


def audit(paths, kinds):
    dead = unreachable(paths)
    found = collections.OrderedDict(  # (kind, file, context, message) once per family
        (('unreachable', f, n, 'referenced by nothing alive'), 1) for n, f in dead.items())

    def add(kind, ctxs, name, message):
        rules = ctxs[name]
        found[kind, rules[0]['_file'] if rules else '', name, message] = 1

    for path in paths:
        ctxs, _ = model(path)
        used, branches = set(), {}
        for name, rules in ctxs.items():
            for r in rules_of(ctxs, name) if name not in dead else ():
                for key in ('push', 'set', 'branch'):
                    used.update(targets(r.get(key)))
                t = targets(r.get('branch'))
                for i, n in enumerate(t):
                    branches.setdefault(n, set()).add((r.get('branch_point'), i == len(t) - 1))
        for name in ctxs:
            rules = flat(ctxs, name)
            if name not in used or name in dead or not rules:
                continue
            final = catch_all(rules)
            maybe = re.match(r'(?:\w+-)?maybe-', name)
            if maybe and not final and name not in branches:
                add('maybe', ctxs, name, 'no final `else-pop`')
            if maybe and name not in branches or is_text(ctxs, name):
                continue
            for point, last in sorted(branches.get(name, ()), key=str):
                if not final:
                    if not last or not any(not ends(r) for r in rules):
                        add('branch', ctxs, name, 'branch %s: no final %s' % (point, 'else-pop' if last else '`fail`'))
                elif last and final.get('fail') == point:
                    add('branch', ctxs, name, 'branch %s: the last context fails' % point)
            if final or name in branches:
                continue
            ending = [r for r in rules if ends(r)]
            looping = [r for r in rules if not ends(r) and not any('comment' in c for c in r['_via'])]
            body = all(any(SHARED.match(c) for c in r['_via']) for r in ending)
            if ending and not looping and not body:
                add('oneshot', ctxs, name, 'no final bailout after %s' % ', '.join(
                    '`%s`' % r['match'].replace('\n', ' ')[:30] for r in ending[:3]))
    return [(kind, f, line_of(f, n) if f else 0, n, msg) for kind, f, n, msg in found if kind in kinds]


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a or '-h' in a or '--help' in a:
        print(__doc__.strip()); sys.exit(0)
    kinds = ('oneshot', 'branch', 'maybe', 'unreachable')
    if '--list' in a:
        i = a.index('--list')
        if i + 1 >= len(a) or a[i + 1] not in kinds:
            sys.exit('--list takes one of: ' + ', '.join(kinds))
        kinds = (a[i + 1],)
        del a[i:i + 2]
    res = sorted(audit(a, kinds), key=lambda x: (x[0], x[1], x[2]))
    for kind, f, line, name, msg in res:
        print('%-11s %s:%d %s: %s' % (kind, os.path.basename(f), line, name, msg))
    sys.exit(1 if res else 0)
