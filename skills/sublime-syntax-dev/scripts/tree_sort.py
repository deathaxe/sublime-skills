#!/usr/bin/env python3
"""tree_sort.py [--check] <syntax> ...

Sorts the contexts of each section (`###[ NAME ]###`, plus the area before
the first section) as a tree, depth first.

The syntax tree is the merged tree of the whole syntax family: the root base
syntax of the file (`extends:` chain, resolved as `Packages/<pkg>/<file>` next
to the file's package, or a bare name next to the file) and every syntax of the root's package folder extending
it, directly or transitively; every member is sorted by the same tree, the
base too. A dialect context of a base context's name (`meta_prepend`,
`meta_append` or override) adds its references to the base context. Sections
of the merged syntax are the base sections plus the dialects' own sections.

Order of the merged tree, per section:
- roots (contexts, or cycles of contexts, not referenced by another context of
  the same section) are sorted alphabetically, after `prototype` and `main`
  and the section's namesake (`control-statements` or `control-statement` of
  `CONTROL STATEMENTS`); a cycle is entered at the namesake, else at the
  context referenced most from other sections (by contexts of the same or a
  shallower syntax; then the original order), and sorts by that context
- every context is followed by its children (contexts of the same section it
  references via include/push/set/embed), siblings sorted alphabetically,
  each child followed by its own subtree
- a singular context directly follows its plural (`x-statement` after
  `x-statements`, `x-query` after `x-queries`, `x-index` after `x-indexes`),
  as its first child, also when other contexts reference it first; it moves
  into the section of its plural
- a context referenced by several parents follows the last one: it is placed
  where the walk reaches its last reference (from outside its cycle; within a
  cycle the first reference places it); references into other sections do
  not count
- a context of a dialect never places a context of its base (only parents
  defined in the same or a shallower syntax do): a base context referenced
  only by dialect contexts is a root

Contexts extending or overriding a base context move into the section of the
base context (the section is created if missing); contexts of the file itself
keep their section. Sections follow the base section order, own sections stay
after the section they follow; a created section goes after the closest base
section before it, among that section's own sections by name (sections of a
group are alphabetical); empty sections are dropped. Each section is
sorted by the merged order.

Comment lines directly above a context header move with the context.
Pure reordering: the multiset of lines is checked before writing.
--check only reports files whose order differs and exits 1 then.
"""
import difflib, os, re, sys

HDR = re.compile(r'^  ([\w-]+):')
SEC = re.compile(r'^###\[\s*(.*?)\s*\]#*\s*$')
TOP = '(top)'

def split_blocks(body):
    """body lines of a section -> (lead lines, [(name, lines)], tail lines);
    a block ends at its first non-blank line in column 0 (a closing `####`
    delimiter): such lines and those after them up to the next block are the
    section's tail and stay at its end"""
    idx = [i for i, l in enumerate(body) if HDR.match(l)]
    if not idx:
        return body, [], []
    starts = []
    for i in idx:
        s = i
        while s > 0 and body[s - 1].startswith('  # '):
            s -= 1
        starts.append(s)
    blocks, tail = [], []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else len(body)
        chunk = body[s:e]
        cut = next((k for k in range(idx[n] - s + 1, len(chunk))
                    if chunk[k].strip() and not chunk[k][0].isspace()), len(chunk))
        rest = chunk[cut:]
        chunk = chunk[:cut]
        while chunk and not chunk[-1].strip():
            chunk.pop()
        while rest and not rest[-1].strip():
            rest.pop()
        if rest:
            tail += rest + ['']
        blocks.append((HDR.match(body[idx[n]]).group(1), chunk))
    return body[:starts[0]], blocks, tail

def refs_of(chunk):
    out, in_list = [], False
    for l in chunk[1:]:
        m = re.match(r'^\s+(?:-\s+)?(?:include|push|set|embed):\s*([\w-]+)\s*$', l)
        if m:
            out.append(m.group(1)); in_list = False; continue
        m = re.match(r'^\s+(?:-\s+)?(?:push|set|branch):\s*\[([^\]]*)\]', l)
        if m:
            out += [x.strip() for x in m.group(1).split(',')]; in_list = False; continue
        if re.match(r'^\s+(?:-\s+)?(?:push|set|embed|branch):\s*$', l):
            in_list = True; continue
        if in_list:
            m = re.match(r'^\s+-\s+([\w-]+)\s*$', l)
            if m:
                out.append(m.group(1)); continue
            in_list = False
    return out

def singular_of(name, names):
    """the singular pendant of a plural context name among names, or None"""
    for cut, add in ((1, ''), (2, ''), (3, 'y')):
        tail = {1: 's', 2: 'es', 3: 'ies'}[cut]
        if name.endswith(tail) and name[:-cut] + add in names and name[:-cut] + add != name:
            return name[:-cut] + add
    return None

def plurals(names):
    """singular -> its plural pendant"""
    res = {}
    for n in sorted(names):
        s = singular_of(n, names)
        if s and s not in res:
            res[s] = n
    return res

def is_extension(chunk):
    return any(re.match(r'^\s+- meta_(?:prepend|append):\s*true', l) for l in chunk)

class Syntax:
    def __init__(self, fn):
        self.fn = fn
        self.lines = open(fn, encoding='utf-8').read().split('\n')
        self.extends = None
        for l in self.lines:
            m = re.match(r'^extends:\s*(.+?)\s*$', l)
            if m:
                self.extends = m.group(1)
            if l.startswith('contexts:'):
                break
        self.secs = []           # [(header line or None, section name, body lines)]
        if 'contexts:' not in self.lines:
            self.c0 = self.v0 = None
            return
        self.c0 = self.lines.index('contexts:') + 1
        self.v0 = next((i for i in range(self.c0, len(self.lines))
                        if self.lines[i].startswith('variables:')), len(self.lines))
        h, name, cur = None, TOP, []
        for l in self.lines[self.c0:self.v0]:
            m = SEC.match(l)
            if m:
                self.secs.append((h, name, cur)); h, name, cur = l, m.group(1), []
            else:
                cur.append(l)
        self.secs.append((h, name, cur))

    def contexts(self):
        """[(name, section, chunk)] in file order"""
        res = []
        for h, sec, body in self.secs:
            for name, chunk in split_blocks(body)[1]:
                res.append((name, sec, chunk))
        return res

def resolve(fn, extends):
    # Packages/<pkg>/<path>: look next to the package folder of fn
    m = re.match(r'^Packages/([^/]+)/(.+)$', extends)
    if not m:  # a bare name: only a file directly next to fn
        near = os.path.join(os.path.dirname(os.path.abspath(fn)), extends)
        return near if '/' not in extends and os.path.exists(near) else None
    pkgdir = os.path.dirname(os.path.abspath(fn))
    # walk up until a folder named like the package is found
    d = pkgdir
    while d != os.path.dirname(d):
        if os.path.basename(d) == m.group(1) and os.path.exists(os.path.join(d, m.group(2))):
            return os.path.join(d, m.group(2))
        d = os.path.dirname(d)
    cand = os.path.join(pkgdir, m.group(2))
    return cand if os.path.exists(cand) else None

def family(root):
    """root and all syntaxes of its package folder extending it (transitively),
    base first, then breadth first by extends depth"""
    rootdir = os.path.dirname(os.path.abspath(root))
    parent = {}
    for d, dirs, files in os.walk(rootdir):
        dirs[:] = [x for x in dirs if not x.startswith('.')]
        for f in sorted(files):
            if f.endswith('.sublime-syntax'):
                p = os.path.abspath(os.path.join(d, f))
                s = Syntax(p)
                b = resolve(p, s.extends) if s.extends else None
                parent[p] = os.path.abspath(b) if b else None
    out, level, depth = [os.path.abspath(root)], [os.path.abspath(root)], 0
    depths = {out[0]: 0}
    while level:
        depth += 1
        level = sorted(p for p, b in parent.items() if b in level and p not in out)
        out += level
        depths.update((p, depth) for p in level)
    return out, depths

def merged(fn):
    """merged model of the syntax family of fn (its root base syntax and every
    syntax extending it, transitively): names -> {'sec', 'refs', 'pos'},
    section order list; extensions and overrides of all dialects add their
    references, so every member of the family sorts by the same tree"""
    chain = []
    cur = fn
    while cur:
        s = Syntax(cur)
        chain.append(s)
        cur = resolve(cur, s.extends) if s.extends else None
    chain.reverse()          # base first
    members, depths = family(chain[0].fn)
    if os.path.abspath(fn) not in members:
        members = [os.path.abspath(s.fn) for s in chain]
        depths = {p: i for i, p in enumerate(members)}
    syntaxes = [chain[-1] if os.path.abspath(p) == os.path.abspath(fn) else Syntax(p)
                for p in members]
    model, sec_order, pos = {}, [], 0
    for s in syntaxes:
        for h, sec, body in s.secs:
            if sec not in sec_order:
                sec_order.append(sec)
        for name, sec, chunk in s.contexts():
            refs = refs_of(chunk)
            if name in model:
                # extensions and overrides of all dialects: union of references
                model[name]['refs'] = model[name]['refs'] + refs
            else:
                model[name] = {'sec': sec, 'refs': refs, 'pos': pos,
                               'depth': depths[os.path.abspath(s.fn)]}
                pos += 1
    # a singular context lives in the section of its plural
    for s, p in plurals(set(model)).items():
        model[s]['sec'] = model[p]['sec']
    return model, sec_order, chain[-1]

def scc(nodes, children):
    """node -> component id (Tarjan, iterative)"""
    index, low, comp, stack, on = {}, {}, {}, [], set()
    counter = [0]
    for root in nodes:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter[0]; counter[0] += 1
                stack.append(v); on.add(v)
            kids = children[v]
            for j in range(i, len(kids)):
                w = kids[j]
                if w not in index:
                    work.append((v, j + 1)); work.append((w, 0))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                if low[v] == index[v]:
                    while True:
                        w = stack.pop(); on.discard(w); comp[w] = v
                        if w == v:
                            break
                if work:
                    u = work[-1][0]
                    low[u] = min(low[u], low[v])
    return comp

def tree_order(model):
    """global ranking of all contexts of the merged model"""
    names = set(model)
    owner = {n: model[n]['sec'] for n in names}
    external = {}
    for n in names:
        for r in set(model[n]['refs']):
            if r in names and owner[r] != owner[n] and model[r]['depth'] >= model[n]['depth']:
                external[r] = external.get(r, 0) + 1
    rank = {}
    bysec = {}
    for n in names:
        bysec.setdefault(owner[n], set()).add(n)
    for sec, members in bysec.items():
        # a context defined in a deeper syntax (a dialect) never places one of a
        # shallower syntax (its base): base contexts follow their base parents
        children = {n: sorted({r for r in model[n]['refs'] if r in members
                               and model[r]['depth'] >= model[n]['depth']} - {n})
                    for n in members}
        # a singular context (`x-statement`) directly follows its plural (`x-statements`):
        # only its plural places it
        plural = {s: p for s, p in plurals(members).items()}
        for n in members:
            children[n] = [c for c in children[n] if plural.get(c, n) == n]
        for s, p in plural.items():
            children[p] = [s] + [c for c in children[p] if c != s]
        # roots: strongly connected components no other context of the section
        # references (a cycle through `x-statement-list-item` back to
        # `control-statement` is one root, not a root per member)
        comp = scc(sorted(members), children)
        # a context follows its last parent: a component is entered where the
        # walk reaches the last of its references from other components, at
        # the context referenced there; within a component the first reference
        # places a context (a cycle has no last parent)
        remaining = {}
        for n in members:
            for c in children[n]:
                if comp[c] != comp[n]:
                    remaining[comp[c]] = remaining.get(comp[c], 0) + 1
        order, seen = [], set()
        def visit(n):
            if n in seen:
                return
            seen.add(n); order.append(n)
            path, kids = [n], [iter(children[n])]
            while kids:
                x = path[-1]
                for c in kids[-1]:
                    if comp[c] != comp[x]:
                        remaining[comp[c]] -= 1
                        if remaining[comp[c]]:
                            continue
                    if c in seen:
                        continue
                    seen.add(c); order.append(c)
                    path.append(c); kids.append(iter(children[c]))
                    break
                else:
                    path.pop(); kids.pop()
        has_parent = {comp[c] for n in members for c in children[n] if comp[c] != comp[n]}
        groups = {}
        for n in members:
            if comp[n] not in has_parent:
                groups.setdefault(comp[n], []).append(n)
        # the context named after the section (`control-statements` or
        # `control-statement` of `CONTROL STATEMENTS`) leads it
        key = sec.lower().replace(' ', '-')
        namesakes = [key, key[:-1] if key.endswith('s') else key + 's']
        def entry(group):
            for n in namesakes:
                if n in group:
                    return n
            # a cycle starts at the context referenced most from other
            # sections, then the original order
            n = min(group, key=lambda n: (-external.get(n, 0), model[n]['pos']))
            while n in plural and plural[n] in group:  # never a singular before its plural
                n = plural[n]
            return n
        starts = [entry(g) for g in groups.values()]
        # `prototype`, then `main`, then the namesake lead the roots (see
        # references/syntax-reference.md), the others alphabetically
        lead = {'prototype': 0, 'main': 1}
        lead.update((n, 2) for n in namesakes)
        for r in sorted(starts, key=lambda n: (lead.get(n, 3), n)):
            visit(r)
        while members - seen:  # not expected: every component is reachable from a root
            visit(min(members - seen, key=lambda n: model[n]['pos']))
        for i, n in enumerate(order):
            rank[n] = i
    return rank

def header(name):
    t = '###[ %s ]' % name
    return t + '#' * max(0, 79 - len(t))

def misplaced(old, new, limit=5):
    """the contexts to move from the order of `old` to the one of `new`"""
    names = lambda ls: [m[1] for m in map(re.compile(r'  ([\w-]+):').match, ls) if m]
    a, b = names(old), names(new)
    moved = [n for tag, _, _, i, j in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
             if tag in ('insert', 'replace') for n in b[i:j]]
    if not moved:
        return 'section headers or blank lines'
    return ', '.join(moved[:limit]) + ' and %d more' % (len(moved) - limit) * (len(moved) > limit)


def process(fn, check):
    model, sec_order, syn = merged(fn)
    if syn.c0 is None:
        return
    rank = tree_order(model)
    base_names = set()
    cur = resolve(fn, syn.extends) if syn.extends else None
    while cur:
        b = Syntax(cur)
        base_names |= {n for n, _, _ in b.contexts()}
        cur = resolve(cur, b.extends) if b.extends else None
    # sections of the file: keep headers, collect blocks per target section
    file_secs = [sec for h, sec, body in syn.secs]
    headers = {sec: h for h, sec, body in syn.secs}
    leads, tails = {}, {}
    content = {sec: [] for sec in file_secs}
    singulars = plurals(set(model))
    for h, sec, body in syn.secs:
        lead, blocks, tail = split_blocks(body)
        leads[sec] = lead if blocks else body
        tails[sec] = tail
        for name, chunk in blocks:
            target = model[name]['sec'] if name in base_names or name in singulars else sec
            if target != sec:
                print('%s: %s moves from [%s] to [%s]' % (fn, name, sec, target))
            content.setdefault(target, []).append((name, chunk))
    # section order: base sections in base order, own sections after the
    # section they follow in the file
    base_secs = [x for x in sec_order if x not in file_secs or x in sec_order[:len(sec_order)]]
    order_key = {}
    anchor, off = -1, 0
    base_index = {}
    idx = 0
    for x in sec_order:
        base_index.setdefault(x, idx); idx += 1
    own = {sec for sec in file_secs}
    # sections defined in a base syntax
    base_defined = set()
    cur = resolve(fn, syn.extends) if syn.extends else None
    while cur:
        b = Syntax(cur)
        base_defined |= {sec for _, sec, _ in b.secs}
        cur = resolve(cur, b.extends) if b.extends else None
    for sec in file_secs:
        if sec in base_defined:
            anchor, off = base_index[sec], 0
            order_key[sec] = (anchor, 0)
        else:
            off += 1
            order_key[sec] = (anchor, off)
    for sec in content:
        if sec not in order_key:
            # a base section the file lacks: after the closest base section of
            # the file before it, among that section's own sections by name
            # (sections of a group are alphabetical)
            bi = base_index.get(sec, 10 ** 6)
            prev = [order_key[x][0] for x in file_secs
                    if x in base_defined and base_index[x] < bi]
            if not prev:
                order_key[sec] = (bi, 0)
                continue
            a = max(prev)
            offs = [order_key[x][1] for x in file_secs
                    if order_key[x][0] == a and order_key[x][1] and x < sec]
            order_key[sec] = (a, max(offs, default=0) + 0.5)
    out = []
    for sec in sorted(content, key=lambda x: order_key[x]):
        blocks = content[sec]
        if not blocks and not (sec == TOP):
            continue
        if sec != TOP:
            out.append(headers.get(sec) or header(sec))
        out += [l for l in leads.get(sec, ['']) if not l.strip()][:1] or ['']
        blocks.sort(key=lambda b: (rank[b[0]], b[0]))
        for name, chunk in blocks:
            out += chunk + ['']
        out += tails.get(sec, [])
    lines = syn.lines
    new = lines[:syn.c0] + out + lines[syn.v0:]
    res = []
    for l in new:
        if SEC.match(l) or l.startswith('variables:'):
            while res and not res[-1].strip():
                res.pop()
            res.append('')
        res.append(l)
    new = res
    strip = lambda ls: sorted(x for x in ls if x.strip() and not SEC.match(x))
    if strip(new) != strip(lines):
        sys.exit('%s: line multiset changed; not written' % fn)
    if new != lines:
        print('%s: %s' % (fn, 'order differs: ' + misplaced(lines, new) if check else 'sorted'))
        if not check:
            open(fn, 'w', encoding='utf-8').write('\n'.join(new))
        return True
    return False

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__.strip()); sys.exit(0)
    check = '--check' in sys.argv
    differs = [process(fn, check) for fn in sys.argv[1:] if fn != '--check']
    sys.exit(1 if check and any(differs) else 0)
