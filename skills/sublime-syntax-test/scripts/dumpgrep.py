#!/usr/bin/env python3
"""dumpgrep.py <package_dir | dump.json>... [--word <regex>] [--scope <regex>] [--opens <scope prefix>]
            [--tests GLOB] [--with DIR]...

Query scope dumps: tokens of fixture lines (assertion lines skipped) whose text matches --word
(case-insensitive, whole token) and whose scope stack has a scope matching --scope;
--opens <prefix> keeps only tokens where a scope with that prefix starts (e.g.
'meta.statement.' for the keyword opening a statement). A package folder stands for dumps of
all its test files (--tests: those matching), a file for a fulldump.py dump. Prints one line
per (word, innermost matching scope) with counts per dump and an example line: the inventory
before a scope change across many rules.

  dumpgrep.py Packages/SQL --opens meta.statement.with
  dumpgrep.py *.json --word 'select|insert|update|delete' --scope '^(constant|storage)'
"""
import collections, fnmatch, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib


def package_dumps(pkg, glob, argv):
    """[(test file, dump)] of the test files of a package folder"""
    withs = [argv[i + 1] for i, x in enumerate(argv) if x == '--with']
    dumper = stlib.Dumper('dumpgrep', pkg, stlib.auto_withs(pkg, withs, argv) + [pkg])
    jobs = []
    for t in stlib.test_files(pkg):
        if not fnmatch.fnmatch(os.path.basename(t), glob):
            continue
        with open(os.path.join(pkg, t), encoding='utf-8') as f:
            text = f.read()
        syn = stlib.header_syntax(text)
        if syn:
            jobs.append((os.path.basename(t), dumper.submit(syn, text, stlib.needs_space(text),
                                                            ext=os.path.splitext(t)[1])))
    for t, future in jobs:
        try:
            yield t, future.result()
        except RuntimeError as e:
            print('%s: FAILED, not searched: %s' % (t, e), file=sys.stderr)


def main():
    stlib.usage(__doc__)
    argv = sys.argv[1:]
    opt = lambda n, d=None: argv[argv.index(n) + 1] if n in argv else d
    word, scope, opens = opt('--word'), opt('--scope'), opt('--opens')
    valued = ('--word', '--scope', '--opens', '--tests', '--with')
    args = [a for k, a in enumerate(argv) if not a.startswith('--') and not (k and argv[k - 1] in valued)]
    W = re.compile(r'(?i:%s)$' % word) if word else None
    SC = re.compile(scope) if scope else None
    res, ex = collections.defaultdict(lambda: collections.defaultdict(int)), {}

    def dumps():
        for x in args:
            if os.path.isdir(x):
                yield from package_dumps(os.path.abspath(x), opt('--tests', '*'), argv)
            else:
                with open(x, encoding='utf-8') as f:
                    yield os.path.basename(x), json.load(f)

    for name, d in dumps():
        name, prev = name.rsplit('.', 1)[0].replace('syntax_test_', ''), []
        for ln in sorted(d['tokens'], key=int):
            line = d['lines'][int(ln)]
            if re.match(r'\s*(--|//|#|/\*)\s*(<-|\^)', line):
                continue
            for s, e, sc in d['tokens'][ln]:
                w = line[s:e].strip()
                if opens:
                    a = [x for x in sc if x.startswith(opens)]
                    b = [x for x in prev if x.startswith(opens)]
                    prev = sc
                    if not a or (len(a) <= len(b) and a == b):
                        continue
                if not w or (W and not W.match(w)):
                    continue
                hit = [x for x in sc if SC.search(x)] if SC else sc[-1:]
                if not hit:
                    continue
                k = (w.upper(), hit[-1])
                res[k][name] += 1
                ex.setdefault(k, line.strip()[:70])
    for k in sorted(res):
        print('%-14s %-44s %-30s | %s' % (k[0], k[1], ' '.join('%s:%d' % i for i in sorted(res[k].items())), ex[k]))


if __name__ == '__main__':
    main()
