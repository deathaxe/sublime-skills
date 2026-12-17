#!/usr/bin/env python3
"""metalist.py <syntax>... [--exclude <regex>]

Comma-separated meta scopes of the meta contexts (`<name>-meta` holding
`meta_include_prototype: false` + `meta_scope`) of the given syntaxes, for the
`--metas` argument of segmeta.py and metacover.py. --exclude drops scopes whose
part after `meta.` matches (e.g. 'statement|clause|function|block').

  metacover.py t.sql d.json --metas $(metalist.py *.sublime-syntax --exclude 'statement|clause')
"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__)
argv = sys.argv[1:]
ex = argv[argv.index('--exclude') + 1] if '--exclude' in argv else None
files = [a for k, a in enumerate(argv) if a != '--exclude' and (k == 0 or argv[k - 1] != '--exclude')]
rx = re.compile(r'^  [\w-]+-meta:\n    - meta_include_prototype: false\n    - meta_scope: (meta\.[\w.-]+)$', re.M)
ms = {m for f in files for m in rx.findall(open(f).read())}
if ex:
    ms = {m for m in ms if not re.match(r'meta\.(?:%s)\b' % ex, m)}
print(','.join(sorted(ms)))
