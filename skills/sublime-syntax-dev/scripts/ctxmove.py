#!/usr/bin/env python3
"""ctxmove.py <syntax> <op> [<op> ...]

Moves context blocks (header line, body, trailing blank lines and comment lines
directly above the header) inside the `contexts:` mapping. Operations, applied in order:

  ctx@after:other        move ctx right after context `other`
  ctx@section-end:NAME   move ctx to the end of section `###[ NAME ]`
  ctx@section-start:NAME move ctx to the start of section `###[ NAME ]`

All operations are checked before the file is written (pure reordering:
the multiset of lines stays the same).
"""
import re, sys
if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
    print(__doc__.strip()); sys.exit(0)

HDR = re.compile(r'^  ([\w-]+):')
SEC = re.compile(r'^###\[\s*(.*?)\s*\]#*\s*$')

def blocks(lines):
    """index ranges [start, end) of context blocks"""
    res = {}
    ctx_start = lines.index('contexts:') + 1
    end_all = next((i for i, l in enumerate(lines) if l.startswith('variables:') and i > ctx_start), len(lines))
    idx = [i for i in range(ctx_start, end_all) if HDR.match(lines[i])]
    for n, i in enumerate(idx):
        s = i
        while s - 1 >= ctx_start and lines[s - 1].startswith('  # '):
            s -= 1
        e = idx[n + 1] if n + 1 < len(idx) else end_all
        # stop at a section header between the blocks
        for k in range(i + 1, e):
            if SEC.match(lines[k]):
                e = k
                break
        # leading comments of the next block belong to it
        while e - 1 > i and lines[e - 1].startswith('  # '):
            e -= 1
        res[HDR.match(lines[i]).group(1)] = (s, e)
    return res

def main():
    fn, ops = sys.argv[1], sys.argv[2:]
    lines = open(fn, encoding='utf-8').read().split('\n')
    before = sorted(lines)
    for op in ops:
        ctx, where = op.split('@', 1)
        kind, target = where.split(':', 1)
        b = blocks(lines)
        if ctx not in b:
            sys.exit('unknown context %s' % ctx)
        s, e = b[ctx]
        chunk = lines[s:e]
        if chunk[-1].strip():
            chunk.append('')
        rest = lines[:s] + lines[e:]
        # trim a double blank line left behind
        if s < len(rest) and s > 0 and not rest[s - 1].strip() and not rest[s].strip():
            del rest[s]
        lines = rest
        b = blocks(lines)
        if kind == 'after':
            if target not in b:
                sys.exit('unknown context %s' % target)
            pos = b[target][1]
        elif kind in ('section-end', 'section-start'):
            secs = [i for i, l in enumerate(lines) if SEC.match(l) and SEC.match(l).group(1) == target]
            if len(secs) != 1:
                sys.exit('section %s found %d times' % (target, len(secs)))
            i = secs[0]
            if kind == 'section-start':
                pos = i + 1
                while not lines[pos].strip():
                    pos += 1
            else:
                pos = i + 1
                while pos < len(lines) and not SEC.match(lines[pos]) and not lines[pos].startswith('variables:'):
                    pos += 1
                while not lines[pos - 1].strip():
                    pos -= 1
                pos += 1  # keep one blank line
                if pos > len(lines) or lines[pos - 1].strip():
                    pos -= 1
        else:
            sys.exit('unknown op %s' % kind)
        # ensure a blank line separates the previous block
        if pos > 0 and lines[pos - 1].strip():
            chunk.insert(0, '')
        lines[pos:pos] = chunk
    if sorted(l for l in lines if l.strip()) != sorted(l for l in before if l.strip()):
        sys.exit('line multiset changed; not written')
    open(fn, 'w', encoding='utf-8').write('\n'.join(lines))

main()
