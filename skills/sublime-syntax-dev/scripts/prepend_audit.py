#!/usr/bin/env python3
"""prepend_audit.py <syntax> ...: meta_prepend contexts starting with a catch-all (they shadow all base rules)

Includes are resolved through the `extends` chain (relative to the syntax file).
"""
import functools, os, sys
if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    print(__doc__.strip()); sys.exit(0)
import yaml

LOADER = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)

@functools.cache
def load(path):
    return yaml.load(open(path), Loader=LOADER) or {}

def contexts(path):
    """contexts of a syntax merged with those of its base syntaxes"""
    d = load(path)
    merged = {}
    base = d.get('extends')
    if base:
        bpath = os.path.join(os.path.dirname(path), os.path.basename(base))
        if os.path.exists(bpath):
            merged.update(contexts(bpath))
    for k, v in (d.get('contexts') or {}).items():
        if isinstance(v, list) and any(isinstance(r, dict) and r.get('meta_prepend') == 'true' for r in v):
            merged[k] = v + [r for r in merged.get(k, []) if not (isinstance(r, dict) and 'meta_prepend' in r)]
        elif isinstance(v, list) and any(isinstance(r, dict) and r.get('meta_append') == 'true' for r in v):
            merged[k] = merged.get(k, []) + v
        else:
            merged[k] = v
    return merged

for path in sys.argv[1:]:
    own = load(path).get('contexts') or {}
    ctxs = contexts(path)

    def catchall(rules, seen=()):
        for r in rules:
            if not isinstance(r, dict):
                continue
            if 'match' in r and r['match'] in ('(?=\\S)', ''):
                return 'match %r' % r['match']
            inc = r.get('include')
            if inc in ('else-pop', 'immediately-pop'):
                return inc
            if inc in ctxs and inc not in seen and isinstance(ctxs[inc], list):
                c = catchall(ctxs[inc], seen + (inc,))
                if c:
                    return '%s -> %s' % (inc, c)

    for name, rules in own.items():
        if isinstance(rules, list) and any(isinstance(r, dict) and r.get('meta_prepend') == 'true' for r in rules):
            c = catchall(rules)
            if c:
                print('%-30s %-34s %s' % (path, name, c))
