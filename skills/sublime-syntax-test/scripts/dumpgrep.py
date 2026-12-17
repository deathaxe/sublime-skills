#!/usr/bin/env python3
"""dumpgrep.py <dump.json>... [--word <regex>] [--scope <regex>] [--opens <scope prefix>]

Query fulldump.py dumps: tokens of fixture lines (assertion lines skipped) whose
text matches --word (case-insensitive, whole token) and whose scope stack has a
scope matching --scope; --opens <prefix> keeps only tokens where a scope with
that prefix starts (e.g. 'meta.statement.' for the keyword opening a statement).
Prints one line per (word, innermost matching scope) with counts per dump and
an example line: the inventory before a scope change across many rules.

  dumpgrep.py ansi.json mysql.json --opens meta.statement. --scope '^keyword'
  dumpgrep.py *.json --word 'select|insert|update|delete' --scope '^(constant|storage)'
"""
import collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)
argv = sys.argv[1:]
def opt(n):
    return argv[argv.index(n) + 1] if n in argv else None
word, scope, opens = opt('--word'), opt('--scope'), opt('--opens')
dumps = [a for k, a in enumerate(argv) if not a.startswith('--') and (k == 0 or argv[k - 1] not in ('--word', '--scope', '--opens'))]
W = re.compile(r'(?i:%s)$' % word) if word else None
SC = re.compile(scope) if scope else None
res = collections.defaultdict(lambda: collections.defaultdict(int)); ex = {}
for f in dumps:
    d = json.load(open(f)); name = os.path.basename(f).rsplit('.', 1)[0]
    prev = []
    for ln in sorted(d['tokens'], key=int):
        line = d['lines'][int(ln)]
        if re.match(r'\s*(--|//|#|/\*)\s*(<-|\^)', line):
            continue
        for s, e, sc in d['tokens'][ln]:
            w = line[s:e].strip()
            if opens:
                a = [x for x in sc if x.startswith(opens)]; b = [x for x in prev if x.startswith(opens)]
                prev = sc
                if not a or (len(a) <= len(b) and a == b):
                    continue
            if not w or (W and not W.match(w)):
                continue
            hit = [x for x in sc if SC.search(x)] if SC else sc[-1:]
            if not hit:
                continue
            k = (w.upper(), hit[-1]); res[k][name] += 1; ex.setdefault(k, line.strip()[:70])
for k in sorted(res):
    print('%-14s %-44s %-30s | %s' % (k[0], k[1], ' '.join('%s:%d' % i for i in sorted(res[k].items())), ex[k]))
