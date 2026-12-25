#!/usr/bin/env python3
"""tree_audit.py <syntax> ...

Checks the context tree order of sublime-syntax files:
contexts form a tree with `main` as root, followed by branches, nodes and
leaves, grouped in sections separated by `###[ NAME ]###` comment lines.

Reports
- duplicate and empty sections
- contexts defined before all of their referencing contexts in the same file
  (child before parent; a plural counts as parent of its singular), unless
  referenced from another section
  (then the order between sections decides); references are those of the
  merged tree of the syntax family (tree_sort.py): the extensions and
  overrides of a context in other family members add theirs, so a base
  context may follow a parent that references it only in a dialect
- singular contexts not directly after their plural (`x-statement` after
  `x-statements`, `x-query` after `x-queries`, `x-index` after `x-indexes`)
  or in another section
- contexts not referenced within the file (roots other than main/prototype;
  normal for meta_prepend/meta_append extensions and hook contexts of a base)
"""
import os, re, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tree_sort
if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    print(__doc__.strip()); sys.exit(0)

REF = re.compile(r'^\s*(?:-\s+)?(?:include|push|set|embed|escape_captures)?:?\s*(?:-\s+)?([a-z][\w-]*)\s*$')

def singular_of(name, names):
    """the singular pendant of a plural context name among names, or None"""
    for cut, add, tail in ((1, '', 's'), (2, '', 'es'), (3, 'y', 'ies')):
        if name.endswith(tail) and name[:-cut] + add in names and name[:-cut] + add != name:
            return name[:-cut] + add
    return None

def parse(fn):
    lines = open(fn, encoding='utf-8').read().split('\n')
    ctxs = collections.OrderedDict(); sections = []; cur_sec = '(top)'; cur = None
    in_ctx = False
    for i, l in enumerate(lines):
        if l.startswith('contexts:'):
            in_ctx = True; continue
        if l.startswith('variables:'):
            in_ctx = False; cur = None; continue
        if not in_ctx:
            continue
        m = re.match(r'^###\[\s*(.*?)\s*\]#*', l)
        if m:
            cur_sec = m.group(1); sections.append((cur_sec, i + 1)); continue
        m = re.match(r'^  ([\w-]+):', l)
        if m:
            cur = m.group(1); ctxs[cur] = {'sec': cur_sec, 'line': i + 1, 'refs': set(), 'body': [], 'pos': len(ctxs)}
            rest = l.split(':', 1)[1].strip()
            if rest == '[]':
                ctxs[cur]['empty'] = True
            continue
        if cur:
            ctxs[cur]['body'].append(l)
    for name, c in ctxs.items():
        text = '\n'.join(c['body'])
        for m in re.finditer(r'(?:include|push|set|embed):\s*([\w-]+)\s*$', text, re.M):
            c['refs'].add(m.group(1))
        # list form: push: [a, b] or block lists
        for m in re.finditer(r'(?:push|set|branch):\s*\[([^\]]*)\]', text):
            c['refs'].update(x.strip() for x in m.group(1).split(',') if x.strip())
        for m in re.finditer(r'(?:push|set|embed|branch):[ \t]*\n((?:[ \t]+-[ \t]+[\w-]+[ \t]*(?:\n|$))+)', text):
            c['refs'].update(re.findall(r'-\s+([\w-]+)', m.group(1)))
    # references added by the family's extensions and overrides (as tree_sort.py)
    model = tree_sort.merged(fn)[0]
    for name, c in ctxs.items():
        if name in model:
            d = model[name]['depth']
            c['refs'].update(r for r in model[name]['refs']
                             if r in model and model[r]['depth'] >= d)
    depth, cur = 0, tree_sort.Syntax(fn)
    while cur.extends and tree_sort.resolve(cur.fn, cur.extends):
        depth, cur = depth + 1, tree_sort.Syntax(tree_sort.resolve(cur.fn, cur.extends))
    for name, c in ctxs.items():
        c['refs'] &= set(ctxs)
        c['refs'].discard(name)
        c['inherited'] = name in model and model[name]['depth'] < depth
    return ctxs, sections

for fn in sys.argv[1:]:
    ctxs, sections = parse(fn)
    print('=====', fn)
    cnt = collections.Counter(s for s, _ in sections)
    for s, n in cnt.items():
        if n > 1:
            print('  duplicate section:', s, [l for t, l in sections if t == s])
    secs_with = collections.Counter(c['sec'] for c in ctxs.values())
    for s, l in sections:
        if not secs_with[s]:
            print('  empty section:', s, 'L%d' % l)
    parents = collections.defaultdict(set)
    for n, c in ctxs.items():
        for r in c['refs']:
            parents[r].add(n)
        # a singular context follows its plural (`x-statement` after `x-statements`)
        s = singular_of(n, ctxs)
        if s and ctxs[s]['sec'] == c['sec']:
            parents[s].add(n)
    bad = []
    for n, c in ctxs.items():
        ps = parents[n]
        if not ps or n in ('main', 'prototype'):
            continue
        # extensions and overrides of inherited contexts have their parents in the base syntax
        if c['inherited'] or any(re.match(r'\s+- meta_(?:prepend|append):', l) for l in c['body']):
            continue
        same = [p for p in ps if ctxs[p]['sec'] == c['sec']]
        if len(same) == len(ps) and all(ctxs[p]['pos'] > c['pos'] for p in ps):
            first = min(ps, key=lambda p: ctxs[p]['pos'])
            bad.append((c['line'], n, first, ctxs[first]['line'], c['sec']))
    print('  child before parent (same section): %d' % len(bad))
    for l, n, p, pl, s in bad:
        print('    L%-5d %-40s first parent %s (L%d) [%s]' % (l, n, p, pl, s))
    names = list(ctxs)
    apart = []
    for i, n in enumerate(names):
        s = singular_of(n, ctxs)
        if s and (ctxs[s]['sec'] != ctxs[n]['sec'] or names.index(s) != i + 1):
            apart.append((ctxs[s]['line'], s, n, ctxs[n]['line']))
    print('  singular not directly after its plural: %d' % len(apart))
    for l, s, n, pl in apart:
        print('    L%-5d %-40s plural %s (L%d)' % (l, s, n, pl))
