# Sublime Text Development Skills

This repository provides [Claude Code][claude-ai] skills for working on [Sublime Text][sublime-text].

## Skills

### sublime-syntax-developer

- architecture rules
- file layout guidelines
  - main key ordering rules
  - context ordering rules
  - rules for commenting contexts and patterns
  - sections sepearated by `###[ ... ]###` comments
- parse performance strategy
- syntax reference (from [official sublimehq syntax definition docs][sublimehq-syntax-dev] )
- scope naming references (from [official sublimehq scope naming guidelines][sublimehq-scope-naming])
  filled with learnings from sublimehq/Packages

### sublime-syntax-test

- strictly test driven design (TDD) prinicples
- test tooling rules using sublimehq's official syntax test runner (requires WSL on Windows)
- test file layout rules
- test fixture layout rules
- test assercion layout rules
- parse performance benchmarks using a private, portable Sublime Text instance

### sublime-completions

- completion and snippet files for any syntax: content, kinds, file layout
- what accepting a completion inserts
- scope selectors restricting words to constructs
- static checks and checks against the syntax tests, including half typed words
  (uses the scripts of `sublime-syntax-test`)

---

## Skill Development

Skills are created, tested, optimized and benchmarked using `antrophic:skill-creator` plugin.

> [!NOTE]
>
> Skills are created while working on SQL syntax definitions. 
> Despite being intented for general purpose usage they still might be biased or optimized for SQL, only.

[claude-ai]: claude.ai
[sublimehq-syntax-dev]: https://www.sublimetext.com/docs/syntax.html
[sublimehq-scope-naming]: https://www.sublimetext.com/docs/scope_naming.html
[sublime-text]: https://sublimetext.com
