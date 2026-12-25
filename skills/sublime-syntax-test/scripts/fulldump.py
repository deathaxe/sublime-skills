#!/usr/bin/env python3
"""fulldump.py <runner_dir> <syntax> <testfile> <out.json> [--space-after-comment]

Scopes of every token of every fixture line of a syntax test file (JSON for scopediff.py,
genfix.py, segmeta.py, metacover.py, dumpgrep.py, normtests.py, testsections.py).
<syntax> is the path used in the test header, e.g. "Packages/SQL/MySQL.sublime-syntax".
--space-after-comment for syntaxes whose line comment needs trailing whitespace (MySQL `-- `;
found by the assertions of the test file, the option forces it). One dump at a time per
runner. The newline column is not dumped. Re-dump after editing a test file: dumps index its
lines. For an old/new comparison use dumpdiff.py.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stlib
stlib.usage(__doc__, 4)

args = [a for a in sys.argv[1:] if not a.startswith('--')]
runner, syntax, tf, outp = args
text = open(tf).read()
d = stlib.dump(runner, syntax, text, '--space-after-comment' in sys.argv or stlib.needs_space(text),
               ext=os.path.splitext(tf)[1])
json.dump(d, open(outp, 'w'))
