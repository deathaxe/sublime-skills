#!/usr/bin/env python3
"""duprules.py <base.sublime-syntax> [derived.sublime-syntax ...]

Identical rules (same match, scope, captures, actions) used in several contexts,
within a file and, for derived syntaxes, duplicating rules of the base file.
"""
import collections, json, re, sys
if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    print(__doc__.strip()); sys.exit(0)
import yaml

def load(path):
    d = yaml.load(open(path), Loader=getattr(yaml, 'CBaseLoader', yaml.BaseLoader))
    out = collections.defaultdict(list)
    # syntaxes that only extend another one may have no contexts
    for ctx, rules in (d.get('contexts') or {}).items():
        if not isinstance(rules, list):
            continue
        for r in rules:
            if isinstance(r, dict) and 'match' in r:
                key = json.dumps({k: (re.sub(r'\s+', '', v) if k == 'match' else v) for k, v in r.items()}, sort_keys=True)
                out[key].append(ctx)
    return out

base = load(sys.argv[1])
for i, path in enumerate(sys.argv[1:]):
    d = base if i == 0 else load(path)
    print('=====', path)
    for k, ctxs in d.items():
        allc = ctxs + (['base:' + c for c in base.get(k, [])] if i else [])
        if len(allc) > 1:
            r = json.loads(k)
            print('  %d %-60s %s' % (len(allc), r['match'][:60], ', '.join(allc)[:120]))
