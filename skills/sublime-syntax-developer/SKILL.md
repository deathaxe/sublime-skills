---
name: sublime-syntax-developer
description: "Write, refactor and audit Sublime Text .sublime-syntax definitions (YAML, version 2): adding or fixing highlighting, designing contexts and choosing scope names, extends/meta_prepend/meta_append, embedding other syntaxes, refactoring or deduplicating rules, file layout and context trees. Use for any edit of a *.sublime-syntax file; pair it with the sublime-syntax-test skill, which holds the TDD, syntax test and runner rules every change must follow."
---

# Sublime Text syntax definitions

Lessons from large refactorings (SQL dialect family with an inheritance tree
and embedding packages). Project instructions (`AGENTS.md`, `CLAUDE.md`,
notes in the package and repository root) win where they differ.

Companion skill: `sublime-syntax-test` (TDD, runners, verification, writing
assertions, syntax test files, dump and mutation scripts). Every syntax change
follows it; load it too.

References (read when needed):

- `references/scope-naming.md`: scope names of the default packages; read
  before choosing or changing scopes.
- `references/syntax-reference.md`: syntax file format, condensed from
  https://www.sublimetext.com/docs/syntax.html.

## Workflow

1. Find the syntax, its `extends` chain and every package embedding or
   including it (`grep -r "scope:source.x\|Packages/X/"
   --include=*.sublime-syntax`); their tests assert its scopes.
2. Note the baseline revision before the first edit: `HEAD`, or `git stash
   create` when the tree holds uncommitted work to build on (prints a commit
   of the working tree without touching it); the test scripts compare
   against it (`--rev`). Before continuing after a pause and before
   committing, check `git log`, `git status` and diff against your last
   verified copy: users edit, amend, squash or rebase between turns; build on
   their changes.
3. Changes touching many rules (a scope family, a class of keywords): take an
   inventory first (`dumpgrep.py` of `sublime-syntax-test`), sort the hits by
   role, and put a concrete classification to the user before editing;
   ambiguous words (a verb vs. a name, state or option spelled alike) are
   listed explicitly.
4. Work test-driven (TDD, `sublime-syntax-test`). Run the fast runner after
   each edit batch, the full runner before finishing, both through
   `runtests.py`; audit touched syntaxes
   with `prepend_audit.py`, `duprules.py`, `tree_audit.py`, `tree_sort.py
   --check`.
5. Report what changed, tests added or changed (with reasons), fast and full
   runner results, open items. No commits, pushes or PRs unless asked.
   Asked to commit fixes individually: one commit per fix with its syntax
   change, fixtures and regenerated assertions; rerun the assertion
   generators and coverage checks and the full runner before each commit
   (a later fix adding a meta to more constructs needs its segments too).

## YAML pitfalls

- `- match: \b(?xi: foo )\b` fails with "two colons on same line": a `: ` inside a
  plain scalar breaks YAML. Use a block scalar (`match: |-` + indented regex) for
  any pattern containing `: ` (typically `(?xi: ...`). Quote patterns starting
  with `#`, `{`, `[`, `-`, `>`, `'` or `"`.
- A load error in a base syntax breaks every syntax extending it — run the tests
  right after each edit batch.
- Script edits: apply all replacements in memory, check that every anchor matched
  exactly once, write only if all matched (avoid half-applied edits). Beware
  heredoc/escaping layers when anchors contain backslashes.

## File layout

- Header order: `name`, `scope`, `version`, `hidden`?, `extends`?,
  `file_extensions`, `hidden_file_extensions`?, `first_line_match`?, then
  `contexts`, then `variables`. New syntaxes use `version: 2`.
- **The context list is a tree**: `main` (and `prototype`, top-level
  dispatch) as roots, then branches, nodes and leaf nodes, grouped in
  sections separated by `###[ NAME ]###` lines padded with `#` to 79
  characters. Within a section contexts are ordered depth first: roots (not
  referenced from the same section) alphabetically, every context followed by
  its children, sibling nodes sorted alphabetically, a singular context
  directly after its plural (`x-statement` after `x-statements`); cycles
  start at the context referenced most from other sections.
- Generic leaf helpers used across sections go into trailing sections
  (`LITERALS`, `OPERATORS`, `PROTOTYPES`); lookahead-only and bailout
  contexts into `PROTOTYPES`. No duplicate or empty sections.
- Derived syntaxes follow the merged tree of their `extends` chain:
  extensions and overrides go into the section of the base context, ordered
  by the merged tree; sections follow the base order and reuse base names;
  own sections come right after the base section they follow.
- Sort with `tree_sort.py` (check with `--check`, `tree_audit.py`), move
  contexts between sections with `ctxmove.py`, order sections of one family
  (one per object or statement kind) with `sectionsort.py`, and verify the
  reordering with a scope dump diff (expect zero changes). New sections go to
  their sorted place, not before the next familiar one.

## Context design

- **Inheritance (`extends`)**: dialects extend base contexts with
  `meta_prepend`/`meta_append`. Avoid wholesale overrides.
- **Optional features are opt-in, not switched off**: a construct only some
  derived syntaxes have (a DDL object, a statement) keeps its context tree in
  the base, but the base dispatcher includes only what every derived syntax
  has; derived syntaxes having the construct include its tree in a
  `meta_prepend` of the dispatcher. No empty switch-off contexts (`ctx: []`)
  for them: those silently activate base additions in syntaxes lacking them.
  Empty contexts remain for disabling generic behaviour shared by all but a
  few (a clause kind, a keyword group).
- **A `meta_prepend` must extend, not replace.** Never prepend a catch-all
  (`(?=\S)`, `''` with `set`/`pop`, `else-pop`, or an include leading to one): it
  shadows every base rule, base changes silently stop applying. Prepend specific
  rules and let the base context's own `else-pop` end it. If a dialect needs to
  continue after a base chain (e.g. after an alias name, whose base context is
  only a meta scope plus `immediately-pop`), add a hook context with its own
  `else-pop` to the base chain (`set: [after-x, x, ...]`), put the standard rules
  there, and let dialects prepend specific rules to the hook.
- **Replacing wholesale overrides**: mark the override `meta_prepend: true`, then
  diff all fixture scopes. Express remaining differences as variables (differing
  patterns), hook contexts in base chains (with their own `else-pop`), empty
  switch-off contexts, or `set` chains so a dialect construct ends on its own.
  Then check two traps: a narrower dialect rule now lets the base rule match
  (e.g. base `--` behind MySQL `--(?=\s)`), and an include that was redundant with
  the base may still be needed at its earlier position (keep it, comment why).
  Delete contexts left with nothing but `meta_prepend`/`meta_append`.
- **Never repeat a rule** in several contexts: move it into a dedicated, named
  context (`group-end`, `pop-before-terminator`, `function-call-arguments-end`,
  ...) and include it. Dialects include base helpers instead of copying rules;
  rules differing only in the scope suffix are repeats. Delete dialect
  contexts that are identical copies of base contexts.
- **Consume keywords individually and push/set argument contexts** instead of one
  regex with capture groups: match the keyword alone, push a meta context plus an
  argument context that consumes the arguments and `else-pop`s. Independent
  modifiers become separate tokens. Line blindness: patterns match within one
  line (`\s` never spans a line break), but clauses may span several lines, so
  even fixed multi-word terms (`TIME ZONE`, `ORDER BY`) are consumed word by word,
  the following words matched in the pushed context; test them split over lines.
  Words are scoped individually: whitespace between them never gets the token
  scope (use captures per word where a multi-word pattern remains).
  Exception only where the project asks for it: closing phrases whose first
  word alone means something else (`END IF`, `END LOOP` vs. `END` of a block)
  may be one token.
- No needless context switches: `- match: \(` + `set: inside-group`, not
  `(?=\()` + `set: group`.
- **Avoid lookaheads after a keyword** where the host context is specific: then
  incomplete or wrong arguments still highlight the keyword and the clause.
  Keep a lookahead only where the host is generic (reachable from all
  expressions) and an unconditional match would steal other constructs. No
  complex lookaheads after a consuming pattern.
- Bailouts (`pop-before-terminator`, `(?=;)`) always follow the normal endings of
  a context (`group-end`, …); a statement never extends past its terminator.
  Looping contexts bail out before the terminator, except those containing it
  (bodies, blocks, strings, comments).
- **Bailouts are shared helpers**: every bailout (pop before a terminator,
  list separator, closing bracket, reserved word, next statement keyword) is a
  named context `pop-before-<what>` in the trailing prototypes section and is
  included, never copied inline with a slightly different lookahead. Combine
  helpers instead of writing union lookaheads (`pop-before-next-item` +
  `pop-before-terminator` for `[,;)]`), and drop rules a following helper
  already covers. Only a bailout that really differs stays inline, with a
  comment saying why.
- **Recovery bailouts vs. function-like keywords**: a bailout popping at
  reserved words also fires on reserved words used as function names
  (`LEFT ( ... )`, `INSERT ( ... )`) and cuts a meta scope there. Contexts
  with a meta scope (e.g. a `CASE` missing its `END`) exclude `\s*\(` after
  the word or match function calls first; never put that exclusion into the
  shared helper, it would stop clauses ending at `WHERE (`, `ON (`.
- **Nesting constructs nest**: a context for a bracketed construct
  (`CASE ... END`, `BEGIN ... END`) pops only at its own end; the inner start
  keyword pushes a new instance (via the generic expressions it includes), so
  the inner end never closes the outer construct. Test nested instances and a
  missing end.
- One argument context per host context, shared by sibling keywords
  (e.g. WITH/WITHOUT), named `maybe-<host>-<keyword>-clause-arg-list`, placed
  right after the host context. Dialects extend it via `meta_prepend` with specific rules.
- **Context names**: singular if the context pops or `set`s (own rules or
  included `else-pop`, `*-end`, `pop-before-*`; loops are `*-list`), plural for
  rule collections that only match and push (`*-clauses`, `*-keywords`);
  exempt `main`, prototypes, expression collections ending their includer via
  a bailout, keyword-named contexts (`maybe-rows`) and actions (`else-pop`,
  `immediately-pop`). Prefixes: language/dialect first, then `maybe-` for
  every context ending with `else-pop` (directly or via its last include),
  else `expect-` (required part) or `inside-` (after an opening bracket);
  suffixes `-meta`, `-end`. Function arguments `<function>-argument-list` +
  `inside-<function>-argument-list`.
  Name constructs after their grammar production (BNF: `with-list-element`,
  `query-name`). Rename with a global map applied to headers and references
  only (not regexes, URLs), check collisions and dangling references,
  re-sort, expect an unchanged scope dump.
- **Grammar comments**: every rule or context implementing a grammar
  construct carries its production and a verified link (page and anchor
  exist):
  ```yaml
    # <create index statement> ::= CREATE [ UNIQUE ] INDEX [ CONCURRENTLY ]
    #   [ [ IF NOT EXISTS ] <index name> ] ON [ ONLY ] <table name> ...
    # https://www.postgresql.org/docs/current/sql-createindex.html
  ```
  One production per construct (elsewhere `# see <name>`), specification
  names (`tbl_name` → `<table name>`), keywords uppercase, `[ ]` optional,
  `{ a | b }` choice, `...` elision, continuation `#   `, URL last, lines
  ≤ 100; none on pure helpers (`*-meta`, `else-pop`, name wrappers).
- **Meta scopes over several contexts**: push a tiny meta context below the
  content contexts:

  ```yaml
  - match: \b(?i:with)\b
    scope: keyword.other.x
    push: [with-clause-meta, inside-clause]
  with-clause-meta:
    - meta_include_prototype: false
    - meta_scope: meta.clause.with.x
    - include: immediately-pop
  ```

  The keyword gets the meta scope (pushed contexts' `meta_scope` applies to the
  match), everything above it on the stack too; it pops itself once uncovered.
  Order matters: contexts pushed *below* the meta context (e.g. a trailing
  `maybe-filegroup`) are outside the scope — restructure `set` chains so trailing
  parts are not above the meta context.
  Moving a `meta_scope` from a content context into such a meta context
  extends it: it now lasts until the whole chain is popped, also over parts a
  rule `set`s to (an event body after `DO`, which a content context's own scope
  ended at). Decide the extent (bodies usually lie inside their object, like
  function bodies) and fix the negatives.
  Adding a meta context to a base chain: derived syntaxes that prepend a
  `meta_scope` to a context of that chain now stack two metas, and derived
  `set` chains for the same kind (own contexts for a dialect form of the
  object) lack it; grep for both and reuse the base meta context. Update the
  tests as `sublime-syntax-test` describes (Writing assertions, meta scopes).
- A construct handled by a generic fallback (`drop-other`) that needs a scope of
  its own gets a small tree of its own; the fallback's hook for derived
  syntaxes becomes a shared hook (`inside-drop-common-statement`) that both
  use, so derived extensions keep applying.
- Statement/clause scopes: decide extents by the language grammar; keep "clauses
  are not statements"; nested statements only where the grammar nests them.
- A generic operator context that pops after one operator (e.g. `maybe-operator`)
  can swallow the first word of a multi-word predicate defined elsewhere; let it
  pop on a lookahead for that predicate.
- Reserved words should end alias/identifier contexts (pop on a lookahead for the
  keyword) instead of being taken as names.
- **Token lists in variables**: move keyword alternations (3+ alternatives) out
  of patterns into variables named after their content. Variables are
  inherited, so a dialect variable with a base variable's name *replaces* it
  for every base pattern — keep names unique unless an override is intended.
  Pure refactoring: verify with a full scope dump diff (expect zero changes).
  Before removing words from a variable (to match them elsewhere with another
  scope), grep every use: the same list often feeds lookaheads of other
  rules, which then stop matching.
- **Scope by role, not by word**: a keyword gets the scope of what it does
  at that position. The same word may be a statement verb, a privilege
  naming that action, an option value (`ALGORITHM = MERGE`), a state
  (`ACCOUNT LOCK`) or a noun (`PARTITION BY LIST`); scope each position by
  its role and keep a fixture for the look-alikes.

## Things that break other packages

- **Never use `with_prototype`** in syntaxes that others embed: combined with the
  embedding syntax's `with_prototype` compilation recurses endlessly.
- **Never embed a syntax that embeds you** (cycle A → B → A, e.g. SQL embedding
  JavaScript which embeds SQL in templates): fine alone, but embedders using
  `with_prototype` hit the recursion limit. Scope such regions as
  `meta.block.x source.<lang>.embedded.x` without tokenizing.
- Missing embed targets make the syntax fail to load in minimal runners; link the
  embedded packages (and their dependencies) into the fast runner.
- Avoid lookbehinds; use `\B`, context structure or `^` anchors.
- `(?i:a|b)\s+(?:c|d)` is case-insensitive only inside the group: wrap the
  whole phrase (`(?i:(?:a|b)\s+(?:c|d))`), especially in lookaheads.
- Adding words to global "reserved/statement end" variables changes where names
  and statements end in every derived syntax; check all dialect tests.

## Helper scripts

In `scripts/` (run with `python3 -I`, pass paths as arguments); dump,
assertion and mutation scripts live in the `sublime-syntax-test` skill.

- `duprules.py <base.sublime-syntax> [dialect.sublime-syntax ...]` — identical rules
  repeated in several contexts (and dialect rules duplicating base rules).
- `tree_audit.py <syntax> ...` — duplicate/empty sections and contexts defined
  before all of their referencing contexts (child before parent).
- `tree_sort.py [--check] <syntax> ...` — sort contexts per section depth first,
  siblings alphabetically, using the merged tree of the `extends` chain; moves
  extensions into the section of their base context (pure reordering, checked).
- `ctxmove.py <syntax> ctx@after:other | ctx@section-start:NAME |
  ctx@section-end:NAME ...` — move context blocks (pure reordering, checked).
- `sectionsort.py [--check] <syntax> <prefix>...` — sort contiguous runs of
  sections `###[ <prefix><X> ]###` alphabetically (pure reordering).
- `prepend_audit.py <syntax> ...` — `meta_prepend` contexts that begin with a
  catch-all and therefore shadow the base context (includes are resolved
  through the `extends` chain).
- `bench.py <runner_dir> <package_dir> --old <rev> [--new <rev>] [--repeat N]
  [--runs N] [--tests <glob>]` — parse-time benchmark of the package's
  syntaxes at two revisions on the same (repeated) test input.
