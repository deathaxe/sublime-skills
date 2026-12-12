#!/usr/bin/env python3
"""mkfix.py <spec> [--into TESTFILE (--before REGEX | --after REGEX | --end)] [--comment TOK]
                [--space] [--no-merge]

Build intent fixtures with computed columns from a compact spec: you state the scopes you
intend (from the specification), the script counts the columns, orders and merges the
assertions, and inserts the fixtures into the test file (one empty line around each).
Without --into the fixtures are printed. --comment: the comment token (default: from the
test file header, else `--`); --space: the comment token needs a following space (MySQL
`-- `: assertions are written `-- ^`).

Spec (one directive per line; every other non-empty line is a code line, verbatim;
`%%` at the start escapes a code line beginning with `%`):

  %bnf <grammar comment>      starts a fixture (written as `<comment token> <text>`)
  <code line>                 a line of the fixture; directives below refer to the last one
  %0 <selector>               `<-` assertion (column 0)
  %seg <ref> <selector>       segment from <ref> up to the next %seg of the line (or the
  %seg <ref>..<ref> <sel>     line end); with `..` an explicit range
  %tok <ref> <selector>       token: the range of <ref>; `<ref>..<ref>` spans several
  %raw <text>                 a literal line (hand-made assertion)
  %blank                      an empty line inside a fixture

<ref>: a word, matched whole (`v` does not match inside `VIEW` or `dbo.v`); `word#n` its
n-th occurrence; an int column; `"10"` the literal word 10; `$` the last column; `eol`
the newline column (assert what follows a construct ending at the line end). A segment or token starting at column
0 is asserted from the first assertable column. Example:

  %bnf if <expression> then <statement> end
  if a then print a; end;
  %0 meta.statement.if.toy keyword.control.conditional.if.toy
  %seg 0 meta.statement.if.toy - meta.statement.print
  %seg print meta.statement.if.toy meta.statement.print.toy
  %seg ;#1 meta.statement.if.toy - meta.statement.print
  %seg ;#2 - meta.statement
  %tok then keyword.control.conditional.then.toy
  %tok end keyword.control.conditional.end.toy

Assertion order per code line: `<-`, segments, tokens, each by start column (longer
first); identical ranges are merged (positives in order, negatives appended) unless
--no-merge. Import API (older scripts): fixture(bnf, line, col0, segments, tokens,
mysql=False, comment='--') with segments [(ref, ref, sel)] and tokens [(ref, sel)].
"""
import os, re, sys


def find(line, ref):
    if isinstance(ref, int):
        return ref, ref + 1
    if ref == '$':
        return len(line) - 1, len(line)
    if ref == 'eol':
        return len(line), len(line) + 1
    if re.fullmatch(r'\d+', ref):
        return int(ref), int(ref) + 1
    m = re.fullmatch(r'(.+)#(\d+)', ref)
    word, n = (m.group(1), int(m.group(2))) if m else (ref, 1)
    if len(word) > 2 and word[0] == word[-1] == '"':  # quoted: a literal word, e.g. "10"
        word = word[1:-1]
    pat = re.escape(word)
    if word[:1].isalnum():
        pat = r'(?<![\w.])' + pat
    if word[-1:].isalnum():
        pat = pat + r'(?!\w)'
    found = list(re.finditer(pat, line))
    if len(found) < n:
        raise ValueError('%r not found %d times in %r' % (word, n, line))
    return found[n - 1].start(), found[n - 1].end()


def span(line, ref):
    a, _, b = ref.partition('..')
    s = find(line, a)[0]
    e = find(line, b)[1] if b else find(line, a)[1]
    return s, e


def merge_sel(sels):
    pos, neg = [], []
    for s in sels:
        p, *n = [x.strip() for x in (' ' + s.strip()).split(' - ')]
        if p:
            pos.append(p)
        neg += [x for x in n if x and x not in neg]
    return ' '.join(pos) + ''.join(' - ' + x for x in neg)


def assertions(line, col0, segs, toks, comment='--', space=False, merge=True, raws=(), sort=True):
    first = len(comment) + (1 if space else 0)
    pre = comment + ' ' if space else comment
    items = []
    for k, (a, b, sel) in enumerate(segs):
        items.append((0, max(a, first), b, sel))
    for a, b, sel in toks:
        items.append((1, max(a, first), b, sel))
    items = [x for x in items if x[2] > x[1]]
    if sort:
        items.sort(key=lambda x: (x[0], x[1], -(x[2] - x[1])))
    if merge:
        grouped, order = {}, []
        for g, a, b, sel in items:
            if (a, b) not in grouped:
                grouped[(a, b)] = [g, []]; order.append((a, b))
            grouped[(a, b)][1].append(sel)
        items = [(grouped[k][0], k[0], k[1], merge_sel(grouped[k][1])) for k in order]
    out = [comment + ' <- ' + col0] if col0 else []
    out += [pre + ' ' * (a - len(pre)) + '^' * (b - a) + ' ' + sel.strip() for g, a, b, sel in items]
    return out + list(raws)


def fixture(bnf, line, col0, segments, tokens, mysql=False, comment='--'):
    """Import API: segments run from the start of their first reference to the end of their second."""
    segs = [(find(line, a)[0], find(line, b)[1], sel) for a, b, sel in segments]
    toks = [find(line, r) + (sel,) for r, sel in tokens]
    return '\n'.join([comment + ' ' + bnf, line] + assertions(line, col0, segs, toks, comment, mysql, False, sort=False)) + '\n'


def build(spec, comment, space, merge):
    fixtures, cur, code = [], None, None
    pend = {}

    def flush():
        if code is None:
            return
        line = cur[code]
        segs = []
        starts = [(span(line, r)[0], r, sel, '..' in r) for r, sel in pend.get('seg', [])]
        for k, (s, r, sel, explicit) in enumerate(starts):
            if explicit:
                segs.append(span(line, r) + (sel,))
            else:
                nxt = [x[0] for x in starts if x[0] > s]
                segs.append((s, min(nxt) if nxt else len(line), sel))
        toks = [span(line, r) + (sel,) for r, sel in pend.get('tok', [])]
        cur.extend(assertions(line, pend.get('0'), segs, toks, comment, space, merge, pend.get('raw', [])))
        pend.clear()

    for n, l in enumerate(spec.split('\n'), 1):
        try:
            if l.startswith('%bnf'):
                flush(); code = None
                cur = [comment + ' ' + l[4:].strip()]
                fixtures.append(cur)
            elif l.startswith('%%') or (l.strip() and not l.startswith('%')):
                flush()
                cur.append(l[1:] if l.startswith('%%') else l)
                code = len(cur) - 1
            elif l.startswith('%0'):
                pend['0'] = l[2:].strip()
            elif l.startswith('%seg') or l.startswith('%tok'):
                ref, _, sel = l[4:].strip().partition(' ')
                pend.setdefault(l[1:4], []).append((ref, sel.strip()))
            elif l.startswith('%raw'):
                pend.setdefault('raw', []).append(l[5:])
            elif l.startswith('%blank'):
                flush(); code = None; cur.append('')
            elif l.strip():
                raise ValueError('unknown directive')
        except (ValueError, TypeError) as e:
            sys.exit('spec line %d: %s: %s' % (n, e, l))
    try:
        flush()
    except ValueError as e:
        sys.exit('spec end: %s' % e)
    return fixtures


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__.strip()); sys.exit(0)
    a = sys.argv[1:]
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    spec = open(a[0]).read()
    into = opt('--into')
    text = open(into).read() if into else None
    comment = opt('--comment') or (re.match(r'^(\S+)\s+SYNTAX TEST', text).group(1) if text else '--')
    fx = build(spec, comment, '--space' in a, '--no-merge' not in a)
    block = '\n\n'.join('\n'.join(f) for f in fx)
    if not into:
        print(block)
        return
    L = text.rstrip('\n').split('\n')
    if '--before' in a:
        R = re.compile(opt('--before'))
        k = next(i for i, l in enumerate(L) if R.search(l))
    elif '--after' in a:
        R = re.compile(opt('--after'))
        k = next(i for i, l in enumerate(L) if R.search(l))
        while k < len(L) and L[k].strip():
            k += 1
    else:
        k = len(L)
    head, tail = L[:k], L[k:]
    while head and not head[-1].strip():
        head.pop()
    while tail and not tail[0].strip():
        tail.pop(0)
    new = head + [''] + block.split('\n') + ([''] + tail if tail else [])
    open(into, 'w').write('\n'.join(new) + '\n')
    print('inserted %d fixtures (%d lines) at line %d of %s' % (len(fx), block.count('\n') + 1, len(head) + 2,
                                                                  os.path.basename(into)))


if __name__ == '__main__':
    main()
