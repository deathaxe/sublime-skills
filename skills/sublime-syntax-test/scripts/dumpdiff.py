#!/usr/bin/env python3
"""dumpdiff.py <package_dir> [--rev REV] [--current] [--tests GLOB] [--with DIR]... [--space-after-comment]

Scope dump diff in one call: dumps the test files with the syntaxes as of REV (default
HEAD) and with the working-tree syntaxes, and prints per file the changed characters
grouped by kind of change (scopes added, removed, restacked) with one example line each;
of several changed files the kinds there are come first.
By default the test files as of REV are dumped (the snapshot: what existed must not
change unless intended); --current dumps the working-tree test files instead. Refactorings
must print no changes. Runners: ~/.cache/st-syntax-tests/auto/dd-{old,new}-<package>.
Test files whose assertions are all written `<token> ^` (MySQL `-- `) are dumped that way;
--space-after-comment forces it for all files.
Test files whose syntax exists on one side only (added, renamed) are skipped. Dumps run in parallel.
Exit 0 when nothing changed, 1 on changes, 2 when a dump failed (timeout, load error).
"""
import fnmatch, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)


def main():
    a = sys.argv[1:]
    opt = lambda k, d: a[a.index(k) + 1] if k in a else d
    withs = [a[i + 1] for i, x in enumerate(a) if x == '--with']
    pkg = os.path.abspath([x for i, x in enumerate(a) if not x.startswith('--') and a[i - 1] not in ('--rev', '--with', '--tests')][0])
    withs = stlib.auto_withs(pkg, withs, a)  # embedded packages (--no-auto-with: off)
    rev, glob = opt('--rev', 'HEAD'), opt('--tests', '*')
    space = '--space-after-comment' in a
    name = os.path.basename(pkg)
    old = stlib.export_rev(pkg, rev, os.path.join(stlib.auto_runner('dd-src', pkg), name))
    dumpers = [stlib.Dumper('dd-' + side, pkg, withs + [p]) for side, p in (('old', old), ('new', pkg))]
    src = pkg if '--current' in a else old
    changed = 0
    work = []
    for t in stlib.test_files(src):
        if not fnmatch.fnmatch(os.path.basename(t), glob):
            continue
        text = open(os.path.join(src, t)).read()
        syn = stlib.header_syntax(text)
        ext = os.path.splitext(t)[1]
        gone = [s for s, tree in (('old', old), ('new', pkg)) if stlib.missing_in(tree, name, syn)]
        if gone:  # added, removed or renamed: nothing to compare
            print('%s: skipped, %s is not in the %s tree' % (os.path.basename(t), syn, ' and '.join(gone)))
            continue
        sp = space or stlib.needs_space(text)
        work.append((t, [d.submit(syn, text, sp, ext=ext) for d in dumpers]))
    failed = False
    out, summaries = [], []
    for t, futures in work:
        try:
            da, db = [f.result() for f in futures]
        except RuntimeError as e:
            out.append('%s: FAILED, not compared: %s' % (os.path.basename(t), e)); failed = True
            continue
        s = stlib.diff_summary(da, db)
        summaries.append(s)
        n = sum(x[0] for x in s)
        changed += n
        out.append('%s: %s' % (os.path.basename(t), '%d characters changed' % n if n else 'no changes'))
        for cnt, add, rem, (ln, ex) in s[:20]:
            out.append('  %5d %s %s | L%d %s' % (cnt, add, rem, ln, ex))
    print('\n'.join(stlib.total_summary(summaries) + out))
    sys.exit(2 if failed else 1 if changed else 0)


if __name__ == '__main__':
    main()
