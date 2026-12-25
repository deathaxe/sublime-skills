#!/usr/bin/env python3
"""testsections.py <test file> <syntax> <orig dump.json> <out file> [--space-after-comment]

SQL test files only (`--` comments, SQL object names). <syntax> is the path used in the
test header, or a bare name like "MySQL" for Packages/SQL/<name>.sublime-syntax; the
original dump comes from fulldump.py; env SYNTAX_TESTS_RUNNER names the runner folder.
--space-after-comment (alias --mysql): assertions are written `-- ^`
(found by its assertions, the option forces it).

Reorganize a syntax test file into statement sections (alphabetical), keeping
every fixture block whose scopes depend on its predecessor together with it.
Iterates: rebuild -> full scope dump -> merge blocks whose scopes changed.
"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 4)


ASSERT = re.compile(r'^\s*--\s*(?:\^|<-)')
HEADER_RULE = re.compile(r'^--\s*-{10,}\s*$')

def is_assert(line):
    return bool(ASSERT.match(line))


def is_comment(line):
    s = line.strip()
    return s.startswith(('--', '/*', '*/', '#', '//')) or (s.startswith('*') and not s.startswith('*='))


def split_blocks(lines):
    """-> header lines, list of blocks (lists of lines); blank lines separate blocks"""
    i = 0
    head = []
    while i < len(lines) and lines[i].strip():
        head.append(lines[i]); i += 1
    blocks, cur = [], []
    for l in lines[i:]:
        if l.strip():
            cur.append(l)
        elif cur:
            blocks.append(cur); cur = []
    if cur:
        blocks.append(cur)
    return head, blocks


def is_section_header(block):
    return any(HEADER_RULE.match(l) for l in block) and not any(is_assert(l) for l in block)


def is_prose(block):
    """comment-only block without assertions (description of the next fixture)"""
    return all(is_comment(l) for l in block) and not any(is_assert(l) for l in block)


S = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.environ['SYNTAX_TESTS_RUNNER']  # runner folder (contains syntax_tests and Data/)
FULLDUMP = os.path.join(S, 'fulldump.py')
RULE = '-- ' + '-' * 76

OBJECTS = [
    'JSON RELATIONAL DUALITY VIEW', 'JSON DUALITY VIEW', 'FOREIGN DATA WRAPPER',
    'MATERIALIZED VIEW', 'PROPERTY GRAPH', 'MASKING POLICY', 'FOREIGN TABLE',
    'EVENT TRIGGER', 'ACCESS METHOD', 'OPERATOR CLASS', 'OPERATOR FAMILY',
    'USER MAPPING', 'CHARACTER SET', 'TEXT SEARCH', 'AGGREGATE FUNCTION',
    'TABLE', 'VIEW', 'INDEX', 'FUNCTION', 'PROCEDURE', 'PROC', 'TRIGGER', 'SEQUENCE',
    'SCHEMA', 'DATABASE', 'TYPE', 'DOMAIN', 'ROLE', 'USER', 'EVENT', 'KEYSPACE',
    'EXTENSION', 'PUBLICATION', 'SUBSCRIPTION', 'SERVER', 'TABLESPACE', 'LIBRARY',
    'ASSERTION', 'CAST', 'TRANSFORM', 'COLLATION', 'CONVERSION', 'RULE', 'POLICY',
    'STATISTICS', 'LANGUAGE', 'AGGREGATE', 'TRANSLATION', 'LOGIN', 'SYNONYM',
]
ALIASES = {'PROC': 'PROCEDURE', 'AGGREGATE FUNCTION': 'FUNCTION'}


def key_of(block):
    code = [l for l in block if not is_assert(l)]
    stmt = [l for l in code if not is_comment(l)]
    if not stmt:
        return 'Comments'
    text = ' '.join(l.strip() for l in stmt[:4])
    text = re.sub(r"'[^']*'|`[^`]*`|\"[^\"]*\"|\[[^\]]*\]|@\S*", ' ', text)
    text = re.sub(r'^[(\s]+', '', text)
    text = re.sub(r'^\w+\s*:\s+(?=[A-Za-z])', '', text)     # labels
    m = re.match(r'[A-Za-z_]+', text)
    if not m:
        return 'Expressions'
    w0 = m.group(0).upper()
    if w0 in ('CREATE', 'ALTER', 'DROP'):
        rest = ' ' + ' '.join(re.findall(r'[A-Za-z_]+', text[m.end():])).upper() + ' '
        best = None
        for o in OBJECTS:
            k = rest.find(' ' + o + ' ')
            if k >= 0 and (best is None or k < best[0] or (k == best[0] and len(o) > len(best[1]))):
                best = (k, o)
        if best:
            return f'{w0} {ALIASES.get(best[1], best[1])}'
        return w0
    return w0


def parse(lines):
    """-> head length, list of units (start, end) = original line ranges (end exclusive)"""
    i = 0
    while i < len(lines) and lines[i].strip():
        i += 1
    units, k = [], i
    while k < len(lines):
        if not lines[k].strip():
            k += 1; continue
        s = k
        while k < len(lines) and lines[k].strip():
            k += 1
        units.append((s, k))
    return i, units


def classify(lines, g, orig):
    blk = [l for l in lines[g[0]:g[1]] if l.strip()]
    key = key_of(blk)
    if key == 'Comments':
        return key
    n = next(n for n in range(g[0], g[1])
             if lines[n].strip() and not is_assert(lines[n]) and not is_comment(lines[n]))
    toks = [t for t in orig.get(str(n), []) if lines[n][t[0]:t[1]].strip()]
    if not toks:
        return 'Expressions'
    sc = toks[0][2]
    stmts = [s for s in sc if s.startswith('meta.statement.') and 'conditional' not in s]
    is_kw = any(s.startswith(('keyword.', 'storage.')) for s in sc)
    if not stmts:
        if not lines[n][:1].isspace() and any(s.startswith('keyword.control') for s in sc):
            return key
        return 'Expressions'
    if not is_kw:
        return stmts[0].split('.')[2].upper()
    return key


def build(lines, head, groups, orig):
    """groups: list of [start, end) original ranges -> new lines, new->orig index map"""
    secs = {}
    for g in groups:
        secs.setdefault(classify(lines, g, orig), []).append(g)
    lexical = [k for k in ('Comments', 'Expressions') if k in secs]
    order = lexical + sorted((k for k in secs if k not in lexical), key=str.upper)
    out, src = list(lines[:head]), list(range(head))
    for k in order:
        title = k if k in lexical else f'{k} statements'
        for l in ['', RULE, '-- ' + title, RULE]:
            out.append(l); src.append(None)
        for g in secs[k]:
            out.append(''); src.append(None)
            for n in range(g[0], g[1]):
                out.append(lines[n]); src.append(n)
    return out, src, order, secs


def dump(path, syntax, outp, mysql):
    args = ['python3', '-I', FULLDUMP] + (['--space-after-comment'] if mysql else [])
    syn = syntax if '/' in syntax else f'Packages/SQL/{syntax}.sublime-syntax'
    subprocess.run(args + [RUNNER, syn, path, outp],
                   check=True, capture_output=True, cwd=os.path.dirname(RUNNER))
    return json.load(open(outp))['tokens']


def main():
    tf, syntax, odump, outf = (os.path.abspath(a) if i != 1 else a for i, a in enumerate(sys.argv[1:5]))
    lines = open(tf).read().split('\n')
    mysql = ('--mysql' in sys.argv or '--space-after-comment' in sys.argv
             or stlib.needs_space('\n'.join(lines)))
    while lines and not lines[-1].strip():
        lines.pop()
    orig = json.load(open(odump))['tokens']
    head, units = parse(lines)
    # drop section headers, attach prose to the next block
    blocks = []
    pending = None
    for s, e in units:
        blk = lines[s:e]
        if is_section_header(blk):
            continue
        if is_prose(blk):
            pending = pending if pending is not None else s
            continue
        blocks.append([pending if pending is not None else s, e])
        pending = None
    groups = [list(b) for b in blocks]
    # phase 1: isolate groups (self-contained + not leaking into a probe line)
    probe = 'SELECT 1;'
    it = 0
    while True:
        it += 1
        out, src, pos = list(lines[:head]) + ['', probe], list(range(head)) + [None, None], []
        canon = len(out) - 1
        for g in groups:
            out.append(''); src.append(None)
            for n in range(g[0], g[1]):
                out.append(lines[n]); src.append(n)
            out += ['', probe]; src += [None, None]
            pos.append(len(out) - 1)
        open(outf, 'w').write('\n'.join(out) + '\n')
        new = dump(outf, syntax, outf + '.json', mysql)
        dep, leak = set(), set()
        o2g = {}
        for gi, g in enumerate(groups):
            for n in range(g[0], g[1]):
                o2g[n] = gi
        for n, o in enumerate(src):
            if o is None or is_assert(lines[o]) or not lines[o].strip():
                continue
            if orig.get(str(o)) != new.get(str(n)):
                dep.add(o2g[o])
        for gi, p_ in enumerate(pos):
            if new.get(str(p_)) != new.get(str(canon)):
                leak.add(gi)
        print(f'isolation {it}: {len(groups)} groups, {len(dep)} dependent, {len(leak)} leaking', flush=True)
        if not dep and not leak:
            break
        merged = []
        join_next = False
        for gi, g in enumerate(groups):
            if merged and (join_next or gi in dep):
                merged[-1][1] = g[1]
            else:
                merged.append(list(g))
            join_next = gi in leak
        if len(merged) == len(groups):
            sys.exit('cannot resolve isolation')
        groups = merged
    it = 0
    while True:
        it += 1
        out, src, order, secs = build(lines, head, groups, orig)
        open(outf, 'w').write('\n'.join(out) + '\n')
        new = dump(outf, syntax, outf + '.json', mysql)
        bad = set()
        for n, o in enumerate(src):
            if o is None or is_assert(lines[o]) or not lines[o].strip():
                continue
            if orig.get(str(o)) != new.get(str(n)):
                for gi, g in enumerate(groups):
                    if g[0] <= o < g[1]:
                        bad.add(gi)
        print(f'iteration {it}: {len(groups)} groups, {len(bad)} changed', flush=True)
        if not bad:
            break
        # merge each changed group into its original predecessor (groups are in original order)
        merged = []
        for gi, g in enumerate(groups):
            if gi in bad and merged:
                merged[-1][1] = g[1]
            else:
                merged.append(list(g))
        if len(merged) == len(groups):
            sys.exit('cannot resolve: first group changed')
        groups = merged
    print('sections:', ', '.join(f'{k}:{len(secs[k])}' for k in order))


main()
