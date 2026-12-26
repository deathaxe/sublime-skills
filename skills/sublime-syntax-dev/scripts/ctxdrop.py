#!/usr/bin/env python3
"""ctxdrop.py [--dry-run] [--no-sort] <syntax> <context> [<context> ...]

Removes a meta scope which is gone: drops contexts which only give one (`meta_scope`,
`meta_content_scope`, ... and a pop without a token) from every `push` and `set` of the syntax
family of <syntax> and deletes them. `push: <context>` goes, `set: <context>` becomes `pop: 1`
(what it did), a list of one name becomes the name.

Stops without writing when a name is no context, a context matches tokens or is referenced in
another way (include, branch, embed, ...), or the parsed syntaxes differ in anything but the
dropped references. Sorts the changed files afterwards with tree_sort.py (--no-sort: not) and
lists comments which name a dropped context.

Then remove the scope from the tests (assertfix.py --remove) and run mutate.py: a push whose
context repeats what is below it (it only carried the scope) comes out as UNCAUGHT.
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tree_sort, bailout_audit, ctxrename
import yaml

META = {'meta_scope', 'meta_content_scope', 'meta_include_prototype', 'meta_prepend', 'meta_append'}
NO_TOKEN = {'', r'(?=\S)'}


def load(text):
    return yaml.load(text, Loader=bailout_audit.LOADER) or {}


def is_chain(value):
    """names (or anonymous contexts) to push, not the rules of one anonymous context"""
    return isinstance(value, list) and any(not isinstance(v, dict) for v in value)


def pops_only(rule, contexts):
    if set(rule) <= META:
        return True
    if set(rule) == {'include'}:
        rules = contexts.get(rule['include'])
        return bool(rules) and all(pops_only(r, contexts) for r in rules)
    return set(rule) == {'match', 'pop'} and rule['match'] in NO_TOKEN


def other_uses(node, names, key=None):
    """(key, name) of every reference which is no push or set"""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from other_uses(v, names, k)
    elif isinstance(node, list):
        for v in node:
            yield from other_uses(v, names, key)
    elif key in ('include', 'branch', 'embed') and node.rpartition('#')[2] in names:
        yield key, node


def expected(node, names):
    """the parsed syntax without the references, for comparison; lists of one name as the name"""
    if isinstance(node, list):
        return [expected(v, names) for v in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        v = expected(v, names)
        if k in ('push', 'set') and (is_chain(v) or isinstance(v, str)):
            chain = v if isinstance(v, list) else [v]
            kept = [x for x in chain if not (isinstance(x, str) and x in names)]
            if not kept:
                if k == 'set':
                    out['pop'] = '1'
                continue
            v = kept[0] if len(kept) == 1 and isinstance(kept[0], str) else kept
        out[k] = v
    return out


def edit(lines, names):
    """the lines of a syntax without the definitions and references"""
    out, i, inside = [], 0, False
    while i < len(lines):
        l = lines[i].rstrip('\r')
        cr = lines[i][len(l):]
        i += 1
        if re.match(r'\w+:', l):
            inside = l.startswith('contexts:')
        header = inside and re.match(r'  ([\w-]+):\s*(?:#.*)?$', l)
        if header and header[1] in names:
            while i < len(lines) and not re.match(r' {0,2}\S', lines[i]):
                i += 1
            continue
        m = inside and re.match(r'(\s+(?:- )?)(push|set):(\s*)(.*?)(\s+#.*)?$', l)
        if not m:
            out.append(lines[i - 1])
            continue
        lead, key, gap, value, comment = m.groups('')
        pop = lead + 'pop: 1' + comment + cr
        if value in names:
            out += [pop] if key == 'set' else []
        elif re.match(r'\[[\w\s,-]*\]$', value):
            chain = [x.strip() for x in value[1:-1].split(',') if x.strip()]
            kept = [x for x in chain if x not in names]
            if kept == chain:
                out.append(lines[i - 1])
            elif kept:
                out.append(lead + key + ':' + gap + (kept[0] if len(kept) == 1 else '[%s]' % ', '.join(kept))
                           + comment + cr)
            elif key == 'set':
                out.append(pop)
        elif not value:  # a block list: its items and the comments between them
            column, items, j = len(lead), [], i
            while j < len(lines):
                item = re.match(r'(\s*)- ([\w-]+)(\s*(?:#.*)?)$', lines[j].rstrip('\r'))
                if item and len(item[1]) >= column:
                    items.append((j, item[2], item[3]))
                elif not re.match(r'\s*#', lines[j]):
                    break
                j += 1
            end = items[-1][0] + 1 if items else i
            body = lines[i:end]
            gone = {j - i for j, name, _ in items if name in names}
            if not gone:
                out.append(lines[i - 1])
                continue
            body = [x for k, x in enumerate(body) if k not in gone]
            kept = [x for x in items if x[1] not in names]
            if len(kept) == 1 and len(body) == 1:
                out.append(lead + key + ': ' + kept[0][1] + (kept[0][2] or comment).rstrip() + cr)
            elif kept:
                out += [lines[i - 1]] + body
            else:
                out += ([pop] if key == 'set' else []) + body
            i = end
        else:
            out.append(lines[i - 1])
    return out


def main():
    a = sys.argv[1:]
    if len(a) < 2 or '-h' in a or '--help' in a:
        print(__doc__.strip()); sys.exit(0)
    dry, sort = '--dry-run' in a, '--no-sort' not in a
    a = [x for x in a if x not in ('--dry-run', '--no-sort')]
    names = set(a[1:])
    files = ctxrename.family(os.path.abspath(a[0]))
    texts = {}
    for f in files:
        with open(f, encoding='utf-8', newline='') as fh:
            texts[f] = fh.read()
    parsed = {f: load(t) for f, t in texts.items()}
    contexts = {}
    for d in parsed.values():
        for n, rules in (d.get('contexts') or {}).items():
            contexts.setdefault(n, []).extend(rules)
    bad = ['no context %s' % n for n in sorted(names) if n not in contexts]
    bad += ['%s matches tokens or does more than pop' % n for n in sorted(names)
            if n in contexts and not all(pops_only(r, contexts) for r in contexts[n])]
    bad += sorted({'%s: %s' % use for d in parsed.values() for use in other_uses(d.get('contexts'), names)})
    if bad:
        sys.exit('nothing written: ' + '; '.join(bad))
    out, mentions = {}, []
    for f, t in texts.items():
        lines = t.split('\n')
        mentions += ['%s:%d %s' % (os.path.basename(f), i + 1, l.strip()[:90]) for i, l in enumerate(lines)
                     if re.match(r'\s*#', l) and any(re.search(r'(?<![\w-])%s(?![\w-])' % re.escape(n), l)
                                                     for n in names)]
        new = '\n'.join(edit(lines, names))
        want = dict(parsed[f])
        if want.get('contexts'):
            want['contexts'] = {k: v for k, v in want['contexts'].items() if k not in names}
        if expected(load(new), set()) != expected(want, names):
            sys.exit('%s: more or less than the references would change; nothing written' % os.path.basename(f))
        if new != t:
            out[f] = new
    for f, new in out.items():
        was, now = texts[f].split('\n'), new.split('\n')
        print('%s: %d lines less%s' % (os.path.basename(f), len(was) - len(now), ' (dry run)' if dry else ''))
        if not dry:
            with open(f, 'w', encoding='utf-8', newline='') as fh:
                fh.write(new)
    if sort and not dry:
        for f in out:
            tree_sort.process(f, False)
    for m in mentions:
        print('comment, not changed: ' + m)


if __name__ == '__main__':
    main()
