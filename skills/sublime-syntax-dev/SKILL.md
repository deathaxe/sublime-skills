---
name: sublime-syntax-dev
description: "Write, refactor and audit Sublime Text .sublime-syntax definitions (YAML, version 2): adding or fixing highlighting, designing contexts and choosing scope names, extends/meta_prepend/meta_append, embedding other syntaxes, refactoring or deduplicating rules, speeding up slow parsing, reducing compiled syntax cache size, file layout and context trees. Use for any edit of a *.sublime-syntax file; pair it with the sublime-syntax-test skill, which holds the TDD, syntax test and runner rules every change must follow."
---

# Sublime Text syntax definitions

Companion skill: `sublime-syntax-test` (TDD, runners, verification, writing
assertions, syntax test files, dump and mutation scripts). Every syntax change
follows it; load it too.

References (read when needed):

- `references/scope-naming.md`: scope names of the default packages; read before
  choosing or changing scopes.
- `references/syntax-reference.md`: syntax file format

## General

- Syntax engine is a push-down automaton.
- Syntax is for editors; incomplete statements, expressions or constructs are
  common; be error tolerant; recover correct scoping as soon as possible.
- Syntax is for humans; beautiful, easy to read, easy to follow structure
- Reserved words (according to specification) match unconditionally; start
  related syntax trees; terminate non-supporting contexts; precede normal
  identifiers.
- Non-reserved words require context to be matched
- Prefer short and simple regexp.
- Modular context design; don't repeat yourself.
- Follow clean code principles.

## Workflow

1. Find the syntax, its `extends` chain and every package embedding or including
   it (`grep -r "scope:source.x\|Packages/X/" --include=*.sublime-syntax`);
   their tests assert its scopes.
2. Note the baseline revision before the first edit: `HEAD`, or
   `git stash create` when the tree holds uncommitted work to build on (prints a
   commit of the working tree without touching it); the test scripts compare
   against it (`--rev`). Before continuing after a pause and before committing,
   check `git log`, `git status` and diff against your last verified copy: users
   edit, commit, amend, squash or rebase between turns and while a run takes;
   build on their changes. Pass the baseline as a hash (`HEAD` moves), commit by
   naming your files (never `git add -u` or `-a`), and with foreign uncommitted
   changes in the tree work in a `git worktree` of `HEAD` (the scripts handle
   it), then apply the finished diff.
3. Changes touching many rules (a scope family, a class of keywords): take an
   inventory first (`dumpgrep.py` of `sublime-syntax-test`), sort the hits by
   role, and put a concrete classification to the user before editing; ambiguous
   words (a verb vs. a name, state or option spelled alike) are listed
   explicitly.
4. Work test-driven (TDD, `sublime-syntax-test`). Run the fast runner after each
   edit batch, the full runner before finishing, both through `runtests.py`
   (runners: `mkrunner.py`); audit touched syntaxes with `prepend_audit.py`,
   `bailout_audit.py`, `duprules.py`, `tree_audit.py`, `tree_sort.py --check`,
   `bnf_audit.py`, `varfmt.py`, `wordsort.py` (`check.py` of
   `sublime-syntax-test` runs them all but `duprules.py`, with the tests).
5. Report what changed, tests added or changed (with reasons), fast and full
   runner results, open items. No commits, pushes or PRs unless asked. Asked to
   commit fixes individually: one commit per fix with its syntax change,
   fixtures and regenerated assertions; rerun the assertion generators, coverage
   checks, the audits of step 4 and the full runner before each commit (a later
   fix adding a meta to more constructs needs its segments too). Splitting a
   finished change: build a copy of the package per commit (each adds the syntax
   hunks of one fix) and run the final tests on all of them; a fixture belongs
   to the first copy passing it, those passing on the old syntax into a commit
   of their own. Run each copy with its own fixtures, then commit its files
   through the index (`git hash-object -w`, `git update-index --cacheinfo`): the
   working tree stays as verified.

## YAML pitfalls

- A never-matching pattern (the "empty" default of a variable meant for
  overriding) is `(?!x)x`, never `(?!)`: Sublime's engine matches a bare `(?!)`,
  also as alternative (`(?=a|(?!))`), at the end of each line. Contexts are
  entered or left at line breaks, which fixtures of a single line do not show.
- Never write non-ASCII characters as `"\xHH"` escapes: Sublime reads them as
  raw bytes, and a pattern with invalid UTF-8 hangs it (at 100 % CPU, no load
  error). Write them literally or as `\uHHHH`; scripts dumping syntaxes with
  PyYAML need `allow_unicode=True`.
- Script edits: apply all replacements in memory, check that every anchor
  matched exactly once, write only if all matched (avoid half-applied edits).
  Beware heredoc/escaping layers when anchors contain backslashes.

## File layout

- Sort with `tree_sort.py` (check with `--check`, `tree_audit.py`), move
  contexts between sections with `ctxmove.py`, order sections of one family (one
  per object or statement kind) with `sectionsort.py`, and verify the reordering
  with a scope dump diff (expect zero changes). New sections go to their sorted
  place, not before the next familiar one.
- details in `references/syntax-reference.md`

## Context design

- **Inheritance (`extends`)**: dialects extend base contexts with
  `meta_prepend`/`meta_append`. Avoid wholesale overrides. Keywords and symbol
  operators shared by several dialects keep the base scope suffix, only those
  unique to one dialect get its suffix (`references/scope-naming.md`).
- **Optional features are opt-in, not switched off**: a construct only some
  derived syntaxes have, keeps its context tree in the base, but the base
  dispatcher includes only what every derived syntax has; derived syntaxes
  having the construct include its tree in a `meta_prepend` of the dispatcher.
  No empty switch-off contexts (`ctx: []`) for them: those silently activate
  base additions in syntaxes lacking them.
- **Shared rules may be lenient.** A shared rule may accept parts a derived
  syntax lacks (an optional clause like `IF EXISTS`, an extra option) as long as
  that causes no conflict or bug there: no token of a valid construct is taken,
  no ambiguity with the syntax's own rules, no wrong scope on valid code. Prefer
  one shared rule to strict per-syntax copies; whole statements and clause trees
  stay opt-in (rule above).
- **A `meta_prepend` must extend, not replace.** Never prepend a catch-all
  (`(?=\S)`, `''` with `set`/`pop`, `else-pop`, or an include leading to one):
  it shadows every base rule, base changes silently stop applying. Prepend
  specific rules and let the base context's own `else-pop` end it: enter dialect
  content via a token lookahead (`(?=[\w"])` for a name), and put an optional
  clause every dialect may use (`maybe-if-exists-clause`) into the base chain
  instead of prepending it. If a dialect needs to continue after a base chain
  (e.g. after an alias name, whose base context is only a meta scope plus
  `immediately-pop`), add a hook context with its own `else-pop` to the base
  chain (`set: [after-x, x, ...]`), put the standard rules there, and let
  dialects prepend specific rules to the hook.
- **Replacing wholesale overrides**: mark the override `meta_prepend: true`,
  then diff all fixture scopes. Express remaining differences as variables
  (differing patterns), hook contexts in base chains (with their own
  `else-pop`), opt-in includes (see above), or `set` chains so a dialect
  construct ends on its own. Delete contexts left with nothing but
  `meta_prepend`/`meta_append`.
- **Never repeat a rule** in several contexts: move it into a dedicated, named
  context (`group-end`, `pop-before-terminator`, `function-call-arguments-end`,
  ...) and include it. Dialects include base helpers instead of copying rules;
  rules differing only in the scope suffix are repeats. Delete dialect contexts
  that are identical copies of base contexts.
- **Consume keywords individually and push/set argument contexts** instead of
  one regex with capture groups: match the keyword alone, push a meta context
  plus an argument context that consumes the arguments and `else-pop`s.
  Independent modifiers become separate tokens. Line blindness: patterns match
  within one line (`\s` never spans a line break), but clauses may span several
  lines, so even fixed multi-word terms (`TIME ZONE`, `ORDER BY`) are consumed
  word by word, the following words matched in the pushed context; test them
  split over lines. Words are scoped individually: whitespace between them never
  gets the token scope (use captures per word where a multi-word pattern
  remains). Exception only where the project asks for it: closing phrases whose
  first word alone means something else (`END IF`, `END LOOP` vs. `END` of a
  block) may be one token.
- No needless context switches: `- match: \(` + `set: inside-group`, not
  `(?=\()` + `set: group`.
- **Avoid lookaheads after a keyword** where the host context is specific: then
  incomplete or wrong arguments still highlight the keyword and the clause. Keep
  a lookahead only where the host is generic (reachable from all expressions)
  and an unconditional match would steal other constructs. No complex lookaheads
  after a consuming pattern.
- **Captures, not lookaheads, for a second keyword**: if position does not
  decide and only the next word tells what a keyword means, match both words
  with a capture group each (`\b(?i:(with)\s+(time))\b`), not the first one with
  a lookahead (`with(?=\s+time)`) and the second one again in another context. A
  lookahead remains where the second token is not to be consumed
  (`word(?=\s*\()` for calls, a name of another context).
- Bailouts (`pop-before-terminator`, `(?=;)`) always follow the normal endings
  of a context (`group-end`, …); a statement never extends past its terminator.
  Looping contexts bail out before the terminator, except those containing it
  (bodies, blocks, strings, comments).
- **One-shot and branch contexts always bail out**: a context whose rules all
  end it ends with `else-pop` (then it is a `maybe-<x>`) or a rule scoping
  anything else invalid (`expect-<x>`); a branch context with `(?=\S)` +
  `fail: <branch point>`, the last one with `else-pop`. Else it stays on the
  stack until its token shows up anywhere later. That holds where the entry's
  lookahead guarantees the token, too: embedding syntaxes inject rules, entries
  change. Push the `maybe-` form of brackets, lists and separators
  (`maybe-group`), not the bare one. Without a final bailout: strings, comments,
  names, groups, looping hosts and bodies, which end by their own end or a
  shared bailout; a complementary lookahead (`(?=\s*(?!\()\S)`) is one.
  `bailout_audit.py` finds the gaps.
- **Never rely on loop protection**: a lookahead rule which pushes (or `set`s
  within a chain) is allowed only if that chain consumes something wherever the
  lookahead matches. If it can give up at once, the rule matches again at the
  same position; what Sublime does then is often invisible, else words split
  into `s` + `elect` or brackets become stray. Such a design is wrong, not
  unlucky; `loopcheck.py` (`sublime-syntax-test`) finds every case:
  - list hosts never push on `(?=\S)`: a stray `]`, digit, quote or operator
    makes the item chain give up. Guard with what an item may start with (a
    variable, overridden by dialects with further starts), with a word
    boundary, else it matches within `0x1F`
  - name entries need `{{name_begin}}`: an identifier start alone lets reserved
    words in, which the name context pops before
  - the guard excludes what the chain's bailouts pop at (statement end words
    which are not reserved)
  - an entry narrowed from `(?=\S)` no longer hands comments (nor `*` and other
    symbols the chain consumed) to the chain: the host includes `comments`
    itself
  - don't test twice: where rules in front consume the reserved words, the
    guard only checks the identifier start; rather than `(?=x)` pushing a
    context which tests x again, match x and push the name contexts
  - a one-shot context's rules (`never-name` pops) don't belong into a looping
    host: including them ends the host
- **Bailouts are shared helpers**: every bailout (pop before a terminator, list
  separator, closing bracket, reserved word, next statement keyword) is a named
  context `pop-before-<what>` in the trailing prototypes section and is
  included, never copied inline with a slightly different lookahead. Combine
  helpers instead of writing union lookaheads (`pop-before-next-item` +
  `pop-before-terminator` for `[,;)]`), and drop rules a following helper
  already covers. Only a bailout that really differs stays inline, with a
  comment saying why.
- **Recovery bailouts vs. function-like keywords**: a bailout popping at
  reserved words also fires on reserved words used as function names
  (`LEFT ( ... )`, `INSERT ( ... )`) and cuts a meta scope there. Contexts with
  a meta scope (e.g. a `CASE` missing its `END`) exclude `\s*\(` after the word
  or match function calls first; never put that exclusion into the shared
  helper, it would stop clauses ending at `WHERE (`, `ON (`.
- **Nesting constructs nest**: a context for a bracketed construct
  (`CASE ... END`, `BEGIN ... END`) pops only at its own end; the inner start
  keyword pushes a new instance (via the generic expressions it includes), so
  the inner end never closes the outer construct. Test nested instances and a
  missing end.
- One argument context per clause, shared by sibling keywords (e.g.
  WITH/WITHOUT), named `inside-<host>-<keyword>-clause`, placed right after the
  host context. Dialects extend it via `meta_prepend` with specific rules.
- **Context names**: singular if the context pops or `set`s (own rules or
  included `else-pop`, `*-end`, `pop-before-*`; loops are `*-list`), plural for
  rule collections that only match and push (`*-clauses`, `*-keywords`), each
  singular directly after its plural pendant (`x-string` after `x-strings`;
  `tree_sort.py` places, `tree_audit.py` checks it); exempt `main`, prototypes,
  expression collections ending their includer via a bailout, keyword-named
  contexts (`maybe-rows`) and actions (`else-pop`, `immediately-pop`). Prefixes:
  language/dialect first, then `inside-` for the content after an opening
  keyword or bracket (`inside-<x>-statement`, `inside-<host>-<keyword>-clause`,
  `inside-<name>-group`), also when it ends with `else-pop`; `maybe-` for other
  contexts ending with `else-pop` (optional parts, directly or via the last
  include); `expect-` only for contexts that always consume a token: no
  `else-pop`, anything else falls back to a rule scoping it `invalid.illegal.*`
  (a required name ending with `else-pop` is `maybe-<x>-name`); suffixes
  `-meta`, `-end`. Function arguments `<function>-argument-list` +
  `inside-<function>-argument-list`. Name constructs after their grammar
  production (BNF: `with-list-element`, `query-name`). Rename with
  `ctxrename.py` (whole family, headers and references only, checked and
  re-sorted), adapt the comments it lists, expect an unchanged scope dump.
- **Grammar comments**: every rule or context implementing a grammar construct
  carries its production and a verified link (page and anchor exist):
  ```yaml
    # <create index statement> ::= CREATE [ UNIQUE ] INDEX [ CONCURRENTLY ]
    #   [ [ IF NOT EXISTS ] <index name> ] ON [ ONLY ] <table name> ...
    # https://www.postgresql.org/docs/current/sql-createindex.html
  ```
  One production per construct (elsewhere `# see <name>`), specification names
  (`tbl_name` → `<table name>`), keywords uppercase, `[ ]` optional, `{ a | b }`
  choice, `...` elision, continuation `# `, URL last, lines ≤ 100; none on pure
  helpers (`*-meta`, `else-pop`, name wrappers). Literal tokens which are
  notation are quoted, above all the alternation operator: `'|'`, `'||'`,
  `'|='`, also `'['` or `'<='`. Productions taken from vendor pages need
  checking: those write the operator like the choice.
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
  `maybe-filegroup`) are outside the scope — restructure `set` chains so
  trailing parts are not above the meta context. Moving a `meta_scope` from a
  content context into such a meta context extends it: it now lasts until the
  whole chain is popped, also over parts a rule `set`s to (an event body after
  `DO`, which a content context's own scope ended at). Decide the extent (bodies
  usually lie inside their object, like function bodies) and fix the negatives.
  Adding a meta context to a base chain: derived syntaxes that prepend a
  `meta_scope` to a context of that chain now stack two metas, and derived `set`
  chains for the same kind (own contexts for a dialect form of the object) lack
  it; grep for both and reuse the base meta context. Update the tests as
  `sublime-syntax-test` describes (Writing assertions, meta scopes). Removing
  such a scope: `ctxdrop.py <syntax> <name>-meta`, then the tests
  (`sublime-syntax-test`, removing a meta scope). A `push` which only made room
  for the meta context may now push rules the context below has already
  (`mutate.py`: UNCAUGHT): delete it with its context, and probe unterminated
  statements, where the pushed copy may have ended differently.
- A construct handled by a generic fallback (`drop-other`) that needs a scope of
  its own gets a small tree of its own; the fallback's hook for derived syntaxes
  becomes a shared hook (`inside-drop-common-statement`) that both use, so
  derived extensions keep applying.
- Statement/clause scopes: decide extents by the language grammar; keep "clauses
  are not statements"; nested statements only where the grammar nests them. A
  rule starting a statement in a statement list also takes its word behind
  statements without rules of their own, whose other words are loose there:
  probe each syntax of the family with its statements using that word, and give
  those a rule.
- A generic operator context that pops after one operator (e.g.
  `maybe-operator`) can swallow the first word of a multi-word predicate defined
  elsewhere; let it pop on a lookahead for that predicate.
- **Token lists in variables**: move keyword alternations which are used
  repeatedly, overridden by derived syntaxes or exceed column 79 of their rule
  out of patterns into variables named after their content (notation:
  Variables); a list used once which fits stays inline. Variables are inherited,
  so a dialect variable with a base variable's name *replaces* it for every base
  pattern — keep names unique unless an override is intended. Before removing
  words from a variable (to match them elsewhere with another scope), grep every
  use: the same list often feeds lookaheads of other rules, which then stop
  matching. Large lists and patterns expand into every including context:
  watch fan-out and compiled cache size (Performance).

## Performance

Parse time goes into the contexts tried at (nearly) every token: expressions,
the context looking for an operator behind an operand, statement and body
dispatchers. A rule there costs whether it ever matches or not. Changes to them
are benchmarked (`sublime-syntax-test`, Performance); of two ways about as fast,
take the simpler.

Find the cost in the merged rules of a hot context, includes and inherited rules
resolved:

- patterns of the fallback engine (`bench.py --compat`) first, then
  **lookaheads**, also those hidden in variables
- the most a rule can cost: make its pattern unmatchable (`\x{1}`) in a copy of
  the package and time the copy (`bench.py --old`). On a large syntax single
  lookaheads cost 2 to 12 % of the parse time, one scanning whole qualified
  names 20 %, others nothing: measure, don't guess.

Reduce it, in this order of preference:

1. **Drop the rule**: let the rules behind it exclude what it looked for and the
   final `else-pop` end the context (`<(?!<)` for the comparison instead of a
   `(?=<<)` pop in front of it).
2. **Consume instead of looking**: match the token with its scope and keep only
   the lookahead behind it (`u(?=")` instead of `(?=u")`).
   - Branches which scope the word differently: consume it without a scope; each
     branch gives it its scope by `meta_scope` (with the scopes a `set` target
     would have added) and `set`s on an empty match. Such a context sets
     `meta_include_prototype: false`, else a comment behind the word gets the
     scope.
     ```yaml
     - match: \bword\b
       branch_point: word
       branch: [word-as-keyword, word-as-name]
     word-as-keyword:
       - meta_include_prototype: false
       - meta_scope: keyword.other.x
       - match: ''
         set: inside-word-clause  # fails if there is none
     ```
   - A `branch_point` is defined once: rules entering it by `push` and by `set`
     share a context holding it.
3. **Decide behind a rule which matches there anyway**: widen the pattern
   opening names (keywords called as functions: relax its reserved word
   exclusion before `(`), or test in a context pushed by it, where the rule is
   tried once per name instead of once per token. Time the spellings: an added
   alternative with a lookahead can cost as much as the rule it replaces.
4. **Match the few tokens of a position** instead of including all expressions
   where the grammar takes names, literals or keywords only. It can change the
   scopes of keywords there: a behaviour change, so test it first.

Also:

- The same pattern twice in a flattened context is searched twice: override a
  context rather than prepend a copy of its rule with other actions.
- Keep a lookahead which costs nothing measurable, is needed to end a construct
  in front of a token of the parent, or is tried only once per statement.
- Reordering lookaheads gains nothing.
- Speeding up is refactoring: the dump diff stays empty. Check broken code, too
  (`stress.py`), as recovery may change.

### Compiled cache size

Compiled `.rcache` size is governed by the **expanded footprint**:
`Σ over contexts (flattened rule occurrences)` and
`Σ over rules (expanded pattern bytes × transitive host contexts)`.
It does not track source size or the number of unique regexes: `include:`
inserts rules into each host context at compile time, and variables expand
textually at every use. Exact-regex deduplication does not avoid per-context
rule entries (scope, captures, actions) or the surrounding combined context
regex. All contexts of the merged syntax are compiled, including inherited
contexts unreachable from `main`/`prototype`.

- **Respect fan-out.** A 3 KB list included in 200 contexts is ~600 KB of
  expanded pattern text, far more expensive than a large pattern used once.
  Large variables and helpers belong in a few contexts; never chain them into
  generic shared bailout/name helpers included everywhere.
- **Do not duplicate large expansions.** Two rules with the same big variable
  (e.g. qualifier + name variants, or wrappers differing by captures) expand
  the list twice per host; aliases and dialect variables expand fully at each
  use. Consolidate behavior into one rule/context path where possible.
- **`push`/`set` shares a context; `include` does not.** Moving a large check
  into a context reached by `push`/`set` compiles it once, but adds context
  transitions. Gate it behind a cheap anchor or rare-token test; never put an
  extra context switch or zero-width gate on a hot token path without
  benchmarking (`sublime-syntax-test`, Performance).
- **Do not rely on unused-tree pruning.** `bailout_audit.py --list unreachable`
  lists contexts nothing reaches; they still cost cache. Either remove dead
  definitions or account for unreachable inherited trees when changing
  `extends` structure.
- **Measure compiled size, not source size.** A tiny source change adding one
  large list to a high-fan-out helper can multiply cache size. Compare fresh
  `.rcache` sizes after deleting the cache (stale caches lie): at offset
  `0x10`, two little-endian uint32 values give uncompressed and payload sizes.
  Measure all affected syntaxes and dialects, not only the edited file.
- A smaller cache never excuses slower parsing: run the parse benchmarks too.

## Variables

`varfmt.py` checks this notation and writes it (`--write`), `patdiff.py`
(`sublime-syntax-test`) proves that no pattern changed:

- **Lists of alternatives** (words, tokens or patterns, also within a lookahead
  or with a common prefix or suffix) are block scalars with one extended group:

  ```yaml
  simple_types: |-
    (?xi: smallint | int(?: eger | [248] )? | bigint | real | char(?:acter)?
    | double\s+precision | reg(?: class | collation | config | database
      | dictionary | namespace ) )
  ```

  Lines are filled to 79 columns (the width of the section headers) and continue
  with `| `, two blanks deeper per nested group; the alternatives of inner
  groups are padded, too, optional parts without alternatives stay compact. The
  `i` flag belongs to the outermost group. A comment within the list starts a
  new line.
- **Word lists are sorted** alphabetically, in rules and variables
  (`wordsort.py`), each part below a comment on its own. The order decides where
  an alternative is the beginning of another one and the pattern may go on
  behind it: `double\s+precision` stays before `double`, `integer` before `int`
  unless a word boundary follows.
- **Anything else** stays inline and compact: empty and simple patterns, single
  `{{variables}}`, quoted characters. A block only if the line exceeds 100
  columns.
- **A variable is text**, pasted into the patterns: group alternatives (`a|b`
  turns `x{{v}}y` into `xa|by`) and never start with a free `(?x)` (the rest of
  the using pattern becomes extended). A variable used in a character class is a
  plain list of characters.
- **Extended mode reaches nested variables**: a blank or `#` to be matched needs
  a backslash or class in every variable, also in the overrides of derived
  syntaxes and other packages (an interpolation opener `#{` turns the rest of
  the line into a comment).

A change of notation over many variables is done by a script working on the
baseline revision, not on its own last result: settle the rules on a sample, and
when they change, run it again.

## Interpolation

Hosts (format strings, templates) inject placeholders: they `extends` a syntax,
prepend its prototypes and override its variables. A syntax meant for that
offers

- **hooks**: beside `prototype` empty contexts included by the content contexts
  of comments, names and strings (`comment-prototype`, `identifier-prototype`,
  `string-prototype`), and a never-matching variable
  (`interpolation_start: (?!x)x`) as an alternative wherever a name may begin;
- **variables for what placeholders collide with**, used in every pattern and
  lookahead instead of the literal character:
  - quotes may become two characters (`\\"`): write a doubled one
    `(?:{{single_quote}}){2}`, keep it out of character classes, and let escape
    rules not take the closing quote (`(?!{{single_quote}})`);
  - `brace_start`, `brace_end`: template hosts exclude their openers (`{{`,
    `{%`, `{#`);
  - `backslash` and what it escapes (`escaped_character`): hosts double it.

Template hosts scope output (`{{ x }}`) through the hooks, but statements and
comments (`{% tag %}`, `{# … #}`) by prepending `comments` and
`string-prototype`: these are skipped like comments on the way to a name.

A prepended rule wins ties at the same position, so every context pushed on the
way to a name sets `meta_include_prototype: false` (and gets comments, own or
included), else the placeholder is taken before the name context sees it. The
setting of a merely *included* context is ignored. Only contexts a valid
statement passes on the way to a name need it.

Lookaheads for whole names (`(?={{identifier}}\s*=)`) use one variable for a
name, never an inline `\w+`: hosts whose placeholders have an end override it to
span them, so names built from text and placeholders (`v_{{ x }} = 1`) need no
rule of their own.

Tests: hidden hosts and one test file per derived syntax below `tests/`; compare
a real name to a placeholder in every name position, and add a fixture with each
new position. The expected scopes are those of the statement with a real name,
dumped alone (an open statement leaks into the next one). Excluding the
prototype excludes its comments, too: put a comment into each gap of the test
statements and compare old and new scopes.

## Things that break other packages

- **Never use `with_prototype`** in syntaxes that others embed: combined with
  the embedding syntax's `with_prototype` compilation recurses endlessly.
- **Never embed a syntax that embeds you** (cycle A → B → A, e.g. SQL embedding
  JavaScript which embeds SQL in templates): fine alone, but embedders using
  `with_prototype` hit the recursion limit. Scope such regions as
  `meta.block.x source.<lang>.embedded.x` without tokenizing.
- Missing embed targets make the syntax fail to load in minimal runners; link
  the embedded packages (and their dependencies) into the fast runner.
- Avoid lookbehinds; use `\B`, context structure or `^` anchors.
- `(?i:a|b)\s+(?:c|d)` is case-insensitive only inside the group: wrap the whole
  phrase (`(?i:(?:a|b)\s+(?:c|d))`), especially in lookaheads.
- Adding words to global "reserved/statement end" variables changes where names
  and statements end in every derived syntax; check all dialect tests.

## Helper scripts

In `scripts/` (run with `python3 -I`, pass paths as arguments); dump, assertion
and mutation scripts live in the `sublime-syntax-test` skill.

- `duprules.py <base.sublime-syntax> [dialect.sublime-syntax ...]` — identical
  rules repeated in several contexts (and dialect rules duplicating base rules).
- `tree_audit.py <syntax> ...` — duplicate/empty sections and contexts defined
  before all of their referencing contexts (child before parent), singular
  contexts not directly after their plural pendant.
- `tree_sort.py [--check] <syntax> ...` (`--check`: names the contexts out of
  place) — sort contexts per section depth first, siblings alphabetically,
  singulars directly after their plural pendant, using the merged tree of the
  whole syntax family (the root base syntax and every syntax of its package
  extending it), the base included: a base context ranks by the references
  dialects add to it (`strings` before the `dollar-quoted-strings` a dialect
  prepends), dialect contexts never place base ones; moves extensions into the
  section of their base context, singulars into that of their plural (pure
  reordering, checked); `tree_audit.py` uses the same family references.
- `ctxmove.py <syntax> ctx@after:other | ctx@section-start:NAME |
  ctx@section-end:NAME ...` — move context blocks (pure reordering, checked).
- `sectionsort.py [--check] <syntax> <prefix>...` — sort contiguous runs of
  sections `###[ <prefix><X> ]###` alphabetically (pure reordering).
- `ctxrename.py [--dry-run] <syntax> <old>=<new> ...` — rename contexts in all
  syntaxes of the package connected by `extends` (swaps work); writes only if
  the parsed syntaxes differ in nothing but the names, then sorts them.
- `ctxdrop.py [--dry-run] <syntax> <context> ...` — removes a meta scope which
  is gone: drops contexts which only give one from every `push` and `set` of the
  family and deletes them (`set:` of one becomes `pop: 1`); writes only if the
  parsed syntaxes differ in nothing but these references.
- `bailout_audit.py [--list oneshot|branch|maybe|unreachable] <syntax> ...` —
  one-shot, branch and `maybe-` contexts without a final bailout, and contexts
  nothing reaches (dead code).
- `prepend_audit.py <syntax> ...` — `meta_prepend` contexts that begin with a
  catch-all and therefore shadow the base context (includes are resolved through
  the `extends` chain).
- `varfmt.py [--write] [--rev REV] [--width N] [--max N] <syntax> ...` —
  notation of the variables (Variables), ungrouped ones which split patterns
  using them, bare `(?!)`, empty alternatives; `--rev`: only variables changed
  since. Knows the syntaxes extending the file.
- `wordsort.py [--write] [--rev REV] [--list] <syntax> ...` — alphabetical order
  of the word lists in variables and `match` patterns; keeps the order where it
  decides (it knows what follows a list in all patterns using it, those of
  derived syntaxes included). `--list`: the lists which could not be sorted
  fully. Blocks (`match: |-`) are reported only.
- `rxlib.py` — import API for patterns: `alternatives()`, `groups()`, `expand()`
  (variables), `tree()` (normalized, equal for equivalent notations), `same()`.
- `bnf_audit.py <base syntax> <dialect>... [--list
  dup|undefined|mismatch|undocumented|style|nolink]` — grammar comments:
  repeated, undefined or misnamed productions, contexts without one, missing
  links (base first; without `--list` counts only). A statement context may
  alias its production: `# <create schema statement> ::= <schema definition>`.
