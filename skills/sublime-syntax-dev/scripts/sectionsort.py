#!/usr/bin/env python3
"""sectionsort.py [--check] <syntax> <prefix>...

Sort each contiguous run of sections `###[ <prefix><X> ]###` alphabetically
by title (e.g. 'DDL CREATE ' sorts `DDL CREATE AGGREGATE STATEMENTS` ...);
the run's head section `###[ <prefix>STATEMENTS ]###` stays first. Only the
first contiguous run per prefix is sorted (a foreign section ends it). Pure
reordering: run tree_sort.py --check and compare a scope dump afterwards.
"""
import re, sys
if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    print(__doc__.strip()); sys.exit(0)
argv = sys.argv[1:]
check = '--check' in argv
argv = [a for a in argv if a != '--check']
p, prefixes = argv[0], argv[1:]
t = open(p).read(); orig = t
for pre in prefixes:
    parts = re.split(r'(?m)^(?=###\[ )', t)
    idx = [i for i, s in enumerate(parts) if s.startswith('###[ ' + pre) and not s.startswith('###[ %sSTATEMENTS ]' % pre)]
    if not idx:
        continue
    run = [idx[0]]
    for i in idx[1:]:
        if i != run[-1] + 1:
            break
        run.append(i)
    secs = [parts[i] if parts[i].endswith('\n\n') else parts[i] + '\n' for i in run]
    secs.sort(key=lambda s: s.split('\n', 1)[0])
    parts[run[0]:run[-1] + 1] = secs
    t = ''.join(parts)
if check:
    print('%s: %s' % (p, 'unsorted' if t != orig else 'ok')); sys.exit(t != orig)
open(p, 'w').write(t)
