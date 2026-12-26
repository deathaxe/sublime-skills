#!/usr/bin/env python3
"""ctxrename.py [--dry-run] [--no-sort] <syntax> <old>=<new> [<old>=<new> ...]

Renames contexts in the whole syntax family of <syntax> (every syntax of the package
connected to it by `extends`): headers and references (include, push, set, branch, embed, list
items, `#<context>` suffixes), never patterns, scopes, URLs or comments. All renames are
applied at once (swaps work).

Stops without writing when an old name is no context, a new one exists already, or the
parsed syntaxes differ in anything but the names. Sorts the changed files afterwards with
tree_sort.py (--no-sort: not). Lists what it leaves alone: comments naming an old context
and names used by syntaxes of sibling packages which extend or include the family (one-word
names are not looked for: they are prose there).
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tree_sort, bailout_audit
import yaml

KEYS = 'include|push|set|branch|embed|escape_captures'
REFS = ('include', 'push', 'set', 'branch', 'embed')


def rename_line(line, names):
    new = lambda n: names.get(n, n)
    m = re.match(r'^(  )([\w-]+)(:.*)$', line)
    if m:
        return m[1] + new(m[2]) + m[3]
    m = re.match(r'^(\s+(?:- )?(?:%s):\s*)\[(.*)\](\s*(?:#.*)?)$' % KEYS, line)
    if m:
        return m[1] + '[' + re.sub(r'[\w-]+', lambda x: new(x[0]), m[2]) + ']' + m[3]
    m = re.match(r'^(\s+(?:- )?(?:(?:%s):\s*)?(?:\S*#)?)([\w-]+)(\s*(?:#.*)?)$' % KEYS, line)
    if m and (re.match(r'^\s+- ', line) or ':' in m[1]):
        return m[1] + new(m[2]) + m[3]
    return line


def renamed(node, names, key=None):
    """the parsed syntax with the names replaced, for comparison"""
    if isinstance(node, dict):
        return {k: renamed(v, names, k) for k, v in node.items()}
    if isinstance(node, list):
        return [renamed(v, names, key) for v in node]
    if key in REFS and node:
        head, hash_, tail = node.rpartition('#')
        return head + hash_ + names.get(tail, tail)
    return node


def family(path):
    """the syntaxes of the package connected to a syntax by `extends`, bases first"""
    known, pkg = bailout_audit.checkout(path), os.path.dirname(path) + os.sep
    out = [path]
    for p in out:
        out += [q for q, (_, ext) in known.items() if q.startswith(pkg) and q not in out
                and (p in ext or q in known[p][1])]
    order = {p: len([q for q in out if p in bailout_audit.extending(q)]) for p in out}
    return sorted(out, key=lambda p: (order[p], p))


def main():
    a = sys.argv[1:]
    if len(a) < 2 or '-h' in a or '--help' in a:
        print(__doc__.strip()); sys.exit(0)
    dry, sort = '--dry-run' in a, '--no-sort' not in a
    a = [x for x in a if x not in ('--dry-run', '--no-sort')]
    names = dict(x.split('=', 1) for x in a[1:])
    files = family(os.path.abspath(a[0]))
    texts = {f: open(f, encoding='utf-8').read() for f in files}
    parsed = {f: yaml.load(t, Loader=bailout_audit.LOADER) or {} for f, t in texts.items()}
    known = {n for d in parsed.values() for n in d.get('contexts') or {}}
    bad = ['no context %s' % n for n in names if n not in known]
    bad += ['%s exists already' % n for n in names.values() if n in known and n not in names]
    bad += ['two contexts become %s' % n for n in set(names.values()) if list(names.values()).count(n) > 1]
    if bad:
        sys.exit('nothing written: ' + '; '.join(bad))
    out, mentions = {}, []
    for f, t in texts.items():
        lines, inside = t.split('\n'), False
        for i, l in enumerate(lines):
            if re.match(r'^\w+:', l):
                inside = l.startswith('contexts:')
            elif inside and re.match(r'^\s*#', l):
                hit = [n for n in names if '-' in n and re.search(r'(?<![\w-])%s(?![\w-])' % re.escape(n), l)]
                mentions += ['%s:%d %s' % (os.path.basename(f), i + 1, l.strip()[:90])] if hit else []
            elif inside:
                lines[i] = rename_line(l, names)
        new = '\n'.join(lines)
        want = dict(parsed[f])
        if want.get('contexts'):
            want['contexts'] = {names.get(k, k): renamed(v, names) for k, v in want['contexts'].items()}
        if (yaml.load(new, Loader=bailout_audit.LOADER) or {}) != want:
            sys.exit('%s: more or less than the names would change; nothing written' % os.path.basename(f))
        if new != t:
            out[f] = new
    for f, new in out.items():
        n = sum(x != y for x, y in zip(texts[f].split('\n'), new.split('\n')))
        print('%s: %d lines%s' % (os.path.basename(f), n, ' (dry run)' if dry else ''))
        if not dry:
            open(f, 'w', encoding='utf-8').write(new)
    if sort and not dry:
        for f in out:
            tree_sort.process(f, False)
    for m in mentions:
        print('comment, not changed: ' + m)
    for n in sorted(x for x in set(names) & bailout_audit.foreign_words(files) if '-' in x):
        print('mentioned by a sibling package, not changed: ' + n)


if __name__ == '__main__':
    main()
