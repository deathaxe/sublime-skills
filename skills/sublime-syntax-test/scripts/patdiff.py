#!/usr/bin/env python3
"""patdiff.py <package_dir> [--rev REV | --old DIR] [--max N]

Are the syntaxes of a package equivalent to those of a revision (default HEAD) or another copy
of the package? Compares every pattern of every syntax with all variables expanded, also of
syntaxes of the sibling packages extending them (overridden variables reach the patterns of the
base), as normalized trees: blanks, comments, redundant groups and the place of flags make no
difference, everything else does. The rest of the definitions is compared literally.

For refactorings of notation and variables: takes seconds, needs no runner and covers patterns
no fixture reaches. A dump diff stays necessary where rules or contexts moved: that is a
difference here. Lists the differing patterns with the changed variables they use, grouped over
all syntaxes. Exit 0 equivalent, 1 differences, 2 a syntax or pattern could not be read.
"""
import glob, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', '..', 'sublime-syntax-dev', 'scripts')]
import stlib
stlib.usage(__doc__)
try:
    import rxlib
    import bailout_audit
except ImportError:
    sys.exit('patdiff.py needs the sublime-syntax-dev skill next to this one')
import yaml

LOADER = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)
PATTERNS = ('match', 'escape', 'first_line_match')
a = sys.argv[1:]
opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
pkg = os.path.realpath([x for i, x in enumerate(a) if not x.startswith('--') and a[i - 1] not in ('--rev', '--old', '--max')][0])
limit = int(opt('--max', 20))
if '--old' in a:
    old, side = os.path.realpath(opt('--old')), opt('--old')
else:
    side = opt('--rev', 'HEAD')
    old = stlib.export_rev(pkg, side, os.path.join(stlib.auto_runner('pd-src', pkg), os.path.basename(pkg)))
_docs, _trees = {}, {}


def load(path):
    if path not in _docs:
        _docs[path] = yaml.load(open(path, encoding='utf-8', errors='replace'), Loader=LOADER) or {}
    return _docs[path]


def swap(path, tree):
    """the file in the old or new copy of the package; other packages have one"""
    return os.path.join(tree, os.path.relpath(path, pkg)) if path.startswith(pkg + os.sep) else path


def chain(path, tree):
    """the syntax files `path` consists of, bases first (paths as in the package)"""
    ext = load(swap(path, tree)).get('extends') or []
    out = []
    for e in [ext] if isinstance(ext, str) else ext:
        base = bailout_audit.resolve(path, e)
        if base is None and os.path.exists(swap(path, tree)):  # a base only the old copy has
            base = bailout_audit.resolve(swap(path, tree), e)
            base = base and os.path.join(pkg, os.path.relpath(base, tree))
        if base is None:
            raise FileNotFoundError('%s extends %s' % (os.path.basename(path), e))
        out += [b for b in chain(os.path.normpath(base), tree) if b not in out]
    return out + [path]


def tree_of(p):
    if p not in _trees:
        _trees[p] = rxlib.tree(p)
    return _trees[p]


def walk(x, y, path):
    """(path, old, new) of all scalars; None for a missing side, a whole rule list if its length differs"""
    if isinstance(x, dict) and isinstance(y, dict):
        for k in {**x, **y}:
            yield from walk(x.get(k), y.get(k), path + (k,))
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for n, (u, v) in enumerate(zip(x, y)):
            yield from walk(u, v, path + (n,))
    elif x is not None or y is not None:
        yield path, x, y


def used(p, known, seen=None):
    """variables p uses, directly or not"""
    seen = set() if seen is None else seen
    for v in rxlib.VAR.findall(p):
        if v in known and v not in seen:
            seen.add(v)
            used(known[v], known, seen)
    return seen


files = {os.path.relpath(f, t) for t in (old, pkg) for f in glob.glob(glob.escape(t) + '/**/*.sublime-syntax', recursive=True)}
both = sorted(f for f in files if os.path.exists(os.path.join(old, f)) and os.path.exists(os.path.join(pkg, f)))
found, errors, count = {}, [], 0
for f in sorted(files - set(both)):
    found[(f, (), 'only in the ' + ('old' if os.path.exists(os.path.join(old, f)) else 'new') + ' package', None)] = [set(), 1]
syntaxes = []
for f in both:
    try:
        syntaxes += [p for p in bailout_audit.extending(os.path.join(pkg, f)) if p not in syntaxes]
    except Exception as e:
        errors.append('%s: %s' % (f, str(e).split('\n')[0]))
for s in syntaxes:
    name = os.path.relpath(s, pkg if s.startswith(pkg + os.sep) else os.path.dirname(pkg))
    try:
        if not os.path.exists(swap(s, old)):
            continue
        chains = chain(s, old), chain(s, pkg)
        variables = []
        for tree, files_ in zip((old, pkg), chains):
            V = {}
            for c in files_:
                V.update({k: v for k, v in (load(swap(c, tree)).get('variables') or {}).items() if isinstance(v, str)})
            variables.append(V)
    except Exception as e:
        errors.append('%s: %s' % (name, str(e).split('\n')[0]))
        continue
    changed = {k for k in {**variables[0], **variables[1]} 
               if not (k in variables[0] and k in variables[1] and rxlib.same(variables[0][k], variables[1][k]))}
    if chains[0] != chains[1]:
        found.setdefault((name, ('extends',), None, None), [set(), 0])[1] += 1
    for c in chains[1]:
        if not os.path.exists(swap(c, old)):
            continue
        x, y = load(swap(c, old)), load(c)
        part = lambda d: {k: v for k, v in d.items() if k != 'variables'}
        for path, u, v in walk(part(x), part(y), ()):
            count += 1
            names = set()
            if isinstance(u, str) and isinstance(v, str) and path[-1] in PATTERNS:
                try:
                    if tree_of(rxlib.expand(u, variables[0])) == tree_of(rxlib.expand(v, variables[1])):
                        continue
                except rxlib.PatternError as e:
                    errors.append('%s: %s: %s' % (name, '/'.join(map(str, path)), e))
                    continue
                names = (used(u, variables[0]) | used(v, variables[1])) & changed
            elif u == v:
                continue
            key = (os.path.relpath(c, pkg), path, u if isinstance(u, str) else repr(u), v if isinstance(v, str) else repr(v))
            entry = found.setdefault(key, [set(), 0])
            entry[0] |= names
            entry[1] += 1
short = lambda t: re.sub(r'\s+', ' ', t)[:150]
for n, ((f, path, u, v), (names, times)) in enumerate(found.items()):
    if n == limit:
        print('... %d more' % (len(found) - limit))
        break
    print('%s%s (%d syntaxes)%s' % (f, ': ' + '/'.join(map(str, path)) if path else '', times,
                                    ', changed variables: ' + ', '.join(sorted(names)) if names else ''))
    if u == v and u is not None:
        print('    ' + short(u))
    elif v is not None or u is not None:
        print('    - %s\n    + %s' % (short(u or 'nothing'), short(v or 'nothing')) if v is not None else '    ' + u)
for e in errors[:limit]:
    print('ERROR ' + e[:200])
print('%s to %s: %d syntaxes, %d patterns and settings%s' % (
    'NOT READ, no result' if errors else '%d differences' % len(found) if found else 'equivalent', side, len(syntaxes), count,
    ', %d errors' % len(errors) if errors else ''))
sys.exit(2 if errors else 1 if found else 0)
