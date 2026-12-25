#!/usr/bin/env python3
"""mkfix.py <spec> [--into TESTFILE [--section TITLE] [--before REGEX | --after REGEX | --end]
                [--nth N]] [--comment TOK] [--space] [--no-merge]

Build intent fixtures with computed columns from a compact spec: you state the scopes you
intend (from the specification), the script counts the columns, orders and merges the
assertions, and inserts the fixtures into the test file (one empty line around each).
Without --into the fixtures are printed. --comment: the comment token (default: from the
test file header, else `--`); --space: the comment token needs a following space (MySQL
`-- `: assertions are written `-- ^`; default with --into: as the test file writes them).

Placement: --section TITLE confines the insertion to the test section titled TITLE (its
`<comment> TITLE` line between two rule lines; matched case-insensitively, whole title);
without --before/--after the fixtures go to the end of that section. --before REGEX inserts
before and --after REGEX after the fixture (non-empty block) holding the matching line,
never inside it; the REGEX must match exactly one line (of the section, or of the file without
--section), else the script stops and lists the matches: narrow the REGEX, add --section,
or pick one with --nth N (1-based). Section header lines never count as matches. --end (or
no placement option) appends to the file.

A file with sections needs a placement: --section, --before, --after, %section or an explicit
--end. %section titles are whole header titles; a missing section is created among the sections
starting with the same word, else in alphabetical order (not with --before/--after).

Spec (one directive per line; every other non-empty line is a code line, verbatim;
`%%` at the start escapes a code line beginning with `%`):

  %section <title>            section of the following fixtures (until the next %section)
  %bnf <grammar comment>      starts a fixture (written as `<comment token> <text>`); directly
                              following %bnf lines continue the comment (their indentation is kept)
  <code line>                 a line of the fixture; directives below refer to the last one
  %0 <selector>               `<-` assertion (column 0)
  %seg <ref> <selector>       segment from <ref> up to the next %seg of the line (or the
  %seg <ref>..<ref> <sel>     line end); with `..` an explicit range
  %tok <ref> <selector>       token: the range of <ref>; `<ref>..<ref>` spans several
  %raw <text>                 a literal line (hand-made assertion)
  %blank                      an empty line inside a fixture

<ref>: a word, matched whole (`v` does not match inside `VIEW`, nor in `dbo.v` unless there
is no other: `u`, `v` name the parts of `u.v`); `word#n` its n-th occurrence; an int column;
`"10"` the literal word 10; `$` the last column; `eol` the newline column (assert what
follows a construct ending at the line end). Prefer references to counted columns,
punctuation included: `(`, `)#2`, `;`, `(#2..)#2`. A segment without `..` runs up to the
next one, the space after a `)` included. A segment or token starting at column 0 is
asserted from the first assertable column. Example:

  %bnf if <expression> then <statement> end
  if a then print a; end;
  %0 meta.statement.if.toy keyword.control.conditional.if.toy
  %seg 0 meta.statement.if.toy - meta.statement.print
  %seg print meta.statement.if.toy meta.statement.print.toy
  %seg ;#1 meta.statement.if.toy - meta.statement.print
  %seg ;#2 - meta.statement
  %tok then keyword.control.conditional.then.toy
  %tok end keyword.control.conditional.end.toy

Assertion order per code line: `<-`, segments, tokens, each by start column (longer first);
identical ranges of segments, and of tokens, are merged (positives in order, negatives
appended) unless --no-merge; a segment and a token never share a `^` line. Import API (older
scripts): fixture(bnf, line, col0, segments, tokens, mysql=False, comment='--') with
segments [(ref, ref, sel)] and tokens [(ref, sel)].
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib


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
    if word[-1:].isalnum():
        pat = pat + r'(?!\w)'
    # a part behind a dot only if the word does not occur often enough on its own
    for before in (r'(?<![\w.])', r'(?<!\w)') if word[:1].isalnum() else ('',):
        found = list(re.finditer(before + pat, line))
        if len(found) >= n:
            break
    if len(found) < n:
        raise ValueError('%r not found %d times in %r' % (word, n, line))
    return found[n - 1].start(), found[n - 1].end()


def span(line, ref):
    a, _, b = ref.partition('..')
    if a and b:
        try:
            return find(line, ref)  # a word with dots, e.g. `dbo..t`
        except ValueError:
            pass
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
            if (g, a, b) not in grouped:  # segments and tokens never share a line
                grouped[g, a, b] = []; order.append((g, a, b))
            grouped[g, a, b].append(sel)
        items = [k + (merge_sel(grouped[k]),) for k in order]
    out = [comment + ' <- ' + col0] if col0 else []
    out += [pre + ' ' * (a - len(pre)) + '^' * (b - a) + ' ' + sel.strip() for g, a, b, sel in items]
    return out + list(raws)


def fixture(bnf, line, col0, segments, tokens, mysql=False, comment='--'):
    """Import API: segments run from the start of their first reference to the end of their second."""
    segs = [(find(line, a)[0], find(line, b)[1], sel) for a, b, sel in segments]
    toks = [find(line, r) + (sel,) for r, sel in tokens]
    return '\n'.join([comment + ' ' + bnf, line] + assertions(line, col0, segs, toks, comment, mysql, False, sort=False)) + '\n'


def build(spec, comment, space, merge, titles=None):
    """The fixtures of a spec; `titles` collects the %section title (or None) of each."""
    fixtures, cur, code, title = [], None, None, None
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
            if l.startswith('%section'):
                flush()
                title, cur, code = l[8:].strip(), None, None  # ends the fixture
                if not title:
                    raise ValueError('%section without a title')
            elif l.startswith('%bnf'):
                flush()
                if code is None and cur and cur[-1].startswith(comment + ' '):
                    cur.append(comment + ' ' + l[4:].rstrip()[1:])  # continues the comment
                    continue
                code = None
                cur = [comment + ' ' + l[4:].strip()]
                fixtures.append(cur)
                if titles is not None:
                    titles.append(title)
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


def sections(L, comment):
    """[(title, header line, body start, body end)] of the `<rule> / <title> / <rule>` headers."""
    rule = re.compile(r'^%s\s*-{20,}\s*$' % re.escape(comment))
    heads = [i for i in range(len(L) - 2)
             if rule.match(L[i]) and rule.match(L[i + 2]) and L[i + 1].startswith(comment)]
    return [(L[h + 1][len(comment):].strip(), h, h + 3, heads[j + 1] if j + 1 < len(heads) else len(L))
            for j, h in enumerate(heads)]


def place(L, comment, section, before, after, nth):
    """The index to insert at and a note for the report; exits on ambiguous or missing anchors."""
    secs = sections(L, comment)
    header = {i for _, h, _, _ in secs for i in (h, h + 1, h + 2)}
    lo, hi, where = 0, len(L), ''
    if section:
        hits = [s for s in secs if s[0].lower() == section.strip().lower()]
        if len(hits) != 1:
            near = [s[0] for s in secs if section.strip().lower() in s[0].lower()]
            sys.exit('--section %r: %d sections match%s' % (
                section, len(hits), ('; similar: ' + ', '.join(near[:10])) if near else ''))
        title, _, lo, hi = hits[0]
        where = ' (section %s)' % title
    regex = before or after
    if not regex:
        if not section:
            return len(L), where
        k = hi
        while k > lo and not L[k - 1].strip():
            k -= 1
        return k, where
    R = re.compile(regex)
    hits = [i for i in range(lo, hi) if i not in header and R.search(L[i])]
    if nth:
        n = int(nth)
        if not 1 <= n <= len(hits):
            sys.exit('--nth %d: %r matches %d lines' % (n, regex, len(hits)))
        hits = [hits[n - 1]]
    scope = where.replace(' (section', ' in section').rstrip(')')
    if not hits:
        sys.exit('%r matches no line%s (section headers do not count)' % (regex, scope))
    if len(hits) > 1:
        lst = '\n'.join('  %d: %s' % (i + 1, L[i][:100]) for i in hits[:10])
        more = '\n  ... %d more' % (len(hits) - 10) if len(hits) > 10 else ''
        sys.exit('%r matches %d lines%s; narrow it, add --section or --nth:\n%s%s' % (
            regex, len(hits), scope, lst, more))
    k = hits[0]
    if after:  # after the fixture holding the match
        while k < hi and L[k].strip():
            k += 1
    else:  # before the fixture holding the match
        while k > lo and L[k - 1].strip():
            k -= 1
    return k, where


def new_section(L, comment, title):
    """Add an empty section in sorted place among those starting with the same word."""
    secs = sections(L, comment)
    key = title.lower()
    kin = [s for s in secs if s[0].lower().split()[:1] == key.split()[:1]] or secs
    later = [s for s in kin if s[0].lower() > key]
    k = later[0][1] if later else kin[-1][3] if kin else len(L)
    rule = L[secs[0][1]] if secs else comment + ' ' + '-' * 76
    head, tail = L[:k], L[k:]
    while head and not head[-1].strip():
        head.pop()
    L[:] = head + ['', rule, comment + ' ' + title, rule, ''] + tail


def insert(L, comment, fixtures, section, before, after, nth):
    """Insert into L in place; returns (first line number, note) of the report."""
    k, where = place(L, comment, section, before, after, nth)
    block = '\n\n'.join('\n'.join(f) for f in fixtures)
    head, tail = L[:k], L[k:]
    while head and not head[-1].strip():
        head.pop()
    while tail and not tail[0].strip():
        tail.pop(0)
    L[:] = head + [''] + block.split('\n') + ([''] + tail if tail else [])
    return len(head) + 2, where


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__.strip()); sys.exit(0)
    a = sys.argv[1:]
    opt = lambda k: a[a.index(k) + 1] if k in a else None
    spec = open(a[0]).read()
    into = opt('--into')
    text = open(into).read() if into else None
    comment = opt('--comment') or (re.match(r'^(\S+)\s+SYNTAX TEST', text).group(1) if text else '--')
    titles = []
    space = '--space' in a or bool(text) and stlib.needs_space(text)
    fx = build(spec, comment, space, '--no-merge' not in a, titles)
    if not into:
        print('\n\n'.join('\n'.join(f) for f in fx))
        return
    L = text.rstrip('\n').split('\n')
    anchor = opt('--before') or opt('--after')
    if anchor and any(titles):
        sys.exit('%section cannot be combined with --before/--after')
    if None in titles and not (anchor or opt('--section') or '--end' in a) and sections(L, comment):
        sys.exit('%s has sections: place with --section, %%section or --before/--after '
                 '(--end appends on purpose)' % os.path.basename(into))
    groups = {}
    for title, f in zip(titles, fx):
        groups.setdefault(title or opt('--section'), []).append(f)
    report = []
    for title, group in groups.items():
        if title and title != opt('--section') and not any(
                s[0].lower() == title.lower() for s in sections(L, comment)):
            new_section(L, comment, title)
        line, where = insert(L, comment, group, title, opt('--before'), opt('--after'), opt('--nth'))
        report.append('inserted %d fixtures at line %d of %s%s' % (
            len(group), line, os.path.basename(into), where))
    open(into, 'w').write('\n'.join(L) + '\n')  # only after every group was placed
    print('\n'.join(report))


if __name__ == '__main__':
    main()
