---
tags: [sublime-syntax]
max_turns: 60
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

ToyPlus (Toy/ToyPlus.sublime-syntax) extends Toy. Unlike Toy, it supports a target stream on print:

    print <expression> [ , <expression> ]... to <stream name>

`<stream name>` is `stdout`, `stderr` or any identifier. Add this to ToyPlus only: Toy itself must not change behaviour. Add tests; keep the runner green.

Input files: Toy/
