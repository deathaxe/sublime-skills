#!/usr/bin/env python3
"""fulldump.py <runner_dir> <syntax> <testfile> <out.json> [--space-after-comment]

Scopes of every token of every fixture line of a syntax test file (JSON for scopediff.py,
genfix.py, segmeta.py, metacover.py, dumpgrep.py, normtests.py, testsections.py).
<syntax> is the path used in the test header, e.g. "Packages/SQL/MySQL.sublime-syntax".
--space-after-comment for syntaxes whose line comment needs trailing whitespace (MySQL
`-- `). One dump at a time per runner. The newline column is not dumped. Re-dump after
editing a test file: dumps index its lines. For an old/new comparison use dumpdiff.py.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 4)

args = [a for a in sys.argv[1:] if not a.startswith('--')]
runner, syntax, tf, outp = args
d = stlib.dump(runner, syntax, open(tf).read(), '--space-after-comment' in sys.argv,
               ext=os.path.splitext(tf)[1])
json.dump(d, open(outp, 'w'))
