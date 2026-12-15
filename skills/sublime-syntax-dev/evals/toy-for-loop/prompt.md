---
tags: [sublime-syntax]
max_turns: 60
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

The Toy package (folder `Toy/`) holds a small syntax for a statement language. Add `for` loops to Toy.sublime-syntax:

    for <variable name> in <expression> do <statement>... end

Loops nest and may contain any statement (if, let, print, other loops). Highlight it properly and add syntax tests; the runner must stay green.

Input files: Toy/
