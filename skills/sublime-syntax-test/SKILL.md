---
name: sublime-syntax-test
description: "Write, normalize and verify Sublime Text syntax tests (syntax_test_* files) and run the syntax_tests runner: test-driven development of .sublime-syntax changes, red checks, scope dumps and dump diffs, mutation checks, assertion layout and segment-style meta assertions, generating or rewriting assertions, benchmarking the parse performance of syntaxes. Use for any work on syntax_test_* files and for verifying every .sublime-syntax change (together with the sublime-syntax-dev skill)."
---

# Sublime Text syntax tests

Companion skill: `sublime-syntax-dev` (workflow, syntax file layout, context
design, tree tools). Scope names come from its `references/scope-naming.md`.

## TDD

Every behaviour change (feature, fix, scope change, difference between derived
syntaxes) runs red, green, clean up:

1. **Red**: write or change assertions for the intended scopes, derived from the
   language specification and the scope-naming reference, never from current
   output. Run them and see them fail; one passing before the change tests
   nothing. A syntax failing to load is not red.
2. **Green**: the smallest syntax edit that passes them without breaking other
   tests.
3. **Clean up**: refactor while green; the full scope dump stays identical.

- No syntax change without a failing test; a rule no test needs is removed
  (except final bailouts `mutate.py` lists as defensive). A side effect on
  sibling syntaxes (a shared rule matching more) first gets a test pinning the
  intended behaviour.
- Refactorings (moves, renames, deduplication, reordering) are green to green;
  any scope-dump difference is a behaviour change needing its own red test.
- Changing an existing assertion is a behaviour change: justify it by the
  specification or conventions and check embedders asserting the same scopes.

## Testing

Scratch scripts, their output and copies of the package stay outside of it;
`git status` shows strays (`awk '… > 79'` without parentheses writes a file).

Keep tool output small, it is what a run costs: read test runs through
`runtests.py`, never raw `./syntax_tests` output; explore with `probe.py`; let
`mkfix.py --into` insert fixtures instead of printing them; don't `cat` dumps or
generated text; read a script's usage with `--help`, not its source. The scripts
below create the runners they need themselves (from
`~/.cache/st-syntax-tests/st.tar.xz`, env `ST_SYNTAX_TESTS_TAR`, downloaded from
https://download.sublimetext.com/latest/dev/linux/x64/syntax_tests if missing;
folders below `~/.cache/st-syntax-tests/auto/`). Sibling packages defining
scopes the package embeds (`scope:source.regexp`) are linked automatically (a
runner without them can spin at full CPU); pass `--with DIR` for others,
`--no-auto-with` to opt out.

Runners:

- `syntax_tests` is a Linux binary. On Windows it runs inside WSL (any
  distribution with `tar` and `xz`): the scripts do that themselves (runners
  stay on the Windows drive, package links are WSL symlinks, the tests run via
  `wsl.exe --cd <runner> --exec ./syntax_tests`), so run tests through
  `runtests.py` rather than by hand; never try the binary from Windows directly.
  `ST_SYNTAX_TESTS_WSL=1|0` overrides the detection (MSYS and Cygwin Pythons are
  detected as Windows).
- `./syntax_tests` (run in the runner folder) runs every test below
  `Data/Packages` (path arguments are ignored) and lists only failures; exit 0
  means all passed. A syntax failing to load (YAML error, missing embed target)
  is reported as a load error and its tests are **skipped**: a run with load
  errors is never green (`runtests.py` reports them first).
- Keep a fast runner (the package, the packages it embeds, the runner's
  `Default`) and a full runner, both made with `mkrunner.py` (every package:
  embedders assert the syntax's scopes, and recursion problems such as "Apparent
  recursion within a with_prototype action" only show there; run it before
  finishing and before each commit). Never mutate the working tree: the scripts
  work on copies.

Hangs: `syntax_tests` sporadically hangs (sleeping or at full CPU) and very
rarely passes by mistake. The scripts stop a run staying silent for long and
retry it, the last time with a limit of 120 s (env `ST_SYNTAX_TESTS_TIMEOUT`),
and report it (`TIMEOUT`, `FAILED, not compared`); such a result is no result,
run it again. A hang repeating on the same input is a loop in the syntax. Never
run the binary without a time limit.

Parallel runs: the binary uses one core, so the scripts split their work (test
files, dumps, mutations, audits) and share one slot per core, across all scripts
and sessions (env `ST_SYNTAX_TESTS_JOBS` changes the number; little free memory
lowers it). Just start independent scripts together; don't limit `--jobs` or
queue them by hand. A new script starts the binary through `stlib.run_tests()`,
`run()`, `first_failure()` or a `Dumper`, which take the slots; never through
`subprocess`. A `Dumper` dumps in processes, so its script needs a `__main__`
guard.

Verification: `check.py <package>` runs all of it in parallel (full runner, dump
diff, pattern diff, mutation check, red check, segments of new fixtures, lint of
the assertions, stress run, audits of `sublime-syntax-dev`); use it before each
commit. The single calls, for the steps between:

- Red check: `redcheck.py <package> [--rev HEAD]` runs the current tests against
  the syntaxes as of the revision and lists added code lines without a failing
  assertion (each needs one); `--verbose` lists new assertion lines passing
  before the change (fine for unchanged generic tokens and deliberate pins,
  useless otherwise). Load errors are no red. Test syntaxes added below `tests/`
  run over the old syntaxes too.
- Dump diff: `dumpdiff.py <package> [--rev HEAD]` dumps the snapshot test files
  (as of the revision) with old and new syntaxes and prints the changes grouped
  by added, removed or restacked scope, one example each; every change is
  intended, refactorings show none. `--current` dumps the working-tree test
  files instead (the new behaviour at a glance). Test files of added or renamed
  syntaxes are listed as skipped.
- Pattern diff: `patdiff.py <package> [--rev HEAD]` compares all patterns with
  their variables expanded, also in the syntaxes of other packages extending
  these. "equivalent" proves a refactoring of variables or notation within
  seconds, for patterns no fixture reaches, too. "No changes" of the dump diff
  with differences here means: no fixture covers the change.
- Structure of new fixtures: `segfix.py <package> [--rev HEAD]` lists added code
  lines whose structure metas are not asserted by complete segments of their
  own, `--write` rewrites them; after the intent assertions were red, reviewed
  like all generated assertions. `--all` checks every fixture of the package;
  there it leaves code lines without assertions directly above another one
  alone: assertion lines are comments, one in between may change what is tested.
- Series of commits split from one verified tree:
  `histcheck.py <package> REV..REV` tests each of them on its own; only the last
  one equals the verified tree.
- Mutation check: `mutate.py <package>` mutates each syntax line changed since
  HEAD (`--lines`, `--context`, a regex select others) in a copy: patterns never
  match, scopes become a dummy, chain entries `immediately-pop`, `set` a plain
  pop, `meta_include_prototype` turns on, other lines are deleted (`push:` with
  the block below it). Every mutation must fail a test (`UNCAUGHT`: add a
  fixture, or the rule is redundant and goes; load errors do not count). Which
  of both: copy the package to another folder of the same name, remove the rule
  there and compare edge cases with
  `probe.py <package> <syntax> -e CODE --diff <copy>`. Drop several uncaught
  lines one after the other, comparing after each: an include may be redundant
  only as long as another one stays. If a line merely keeps a wrong scope away,
  assert the token with a negative (`- meta.column-name`). Listed apart, no
  fixture needed: one-shot keyword pops (`pop: 1` before a closing `else-pop`;
  only a repeated keyword catches them) and defensive bailouts (every entry of
  the context is a lookahead at the token ending it). Contexts are compared by
  name, so sorting, moving or renaming them selects nothing; variables by
  meaning, so another notation selects nothing and every word added to a list is
  checked on its own. An uncaught rule may also be wrong instead of untested:
  probe valid code with and without it before writing a fixture (seen: a table
  alias expected behind a column option, `NOT` of `NOT NULL` became one).
- Lines you did not change lose their tests, too, once a changed context gives
  the same scopes as another one: `--callers` adds the lines referring to
  changed contexts, `--base REV` lists what was uncaught at REV already as
  `before`. `check.py` uses both. Close such a gap with code both contexts take
  differently (a qualifier, a quoted name, the form without `AS`), not with a
  weaker negative.
- Assertions: `assertlint.py <package> [--rev HEAD]` finds those which can't
  fail or are code: negatives of scopes no syntax has (anymore), implied ones,
  `--^` where `-- ^` is needed. Dead negatives are removed
  (`--only dead --write`), never kept as a guard against a removed scope: they
  hold whatever the syntax does.
- Probes of the engine or a pattern also cover line ends, empty lines, trailing
  blanks and constructs spanning lines: matches at a line break do not show
  within a line.
- Loop protection: `loopcheck.py <package>` simulates the context stack over
  the test code and hundreds of thousands of broken variants, and reports every
  zero-width match leading back to a stack seen at the same position. A syntax
  change ends with zero events; run it after adding or changing a zero-width
  `push`, `set` or `branch`, a bailout or a one-shot chain. The skipped
  character is often invisible, so neither tests nor `stress.py` show it
  (`--trace 8` shows how the stack came back; `-e CODE --syntax S` one case).
- Broken code: `stress.py <package>` breaks the statements of the test files
  (token dropped, swapped, cut off, a stray one) and compares old and new
  scopes. Every change recovers at least as well as before; words split by the
  new syntax only are a loop (`sublime-syntax-dev`, Entries without a token).
- Whole syntaxes take long (thousands of mutations): run
  `mutate.py --lines 1-99999 --resume <log>` in the background on a copy of the
  package; it reports the remaining time and continues after an interruption.
- Every `else-pop` needs a fixture with the incomplete clause, ended by the
  terminator (`ALTER TABLE t ATTACH;`), asserting the terminator outside the
  statement; every recovery bailout one with a following statement. These are
  the most frequent gaps.
- Every include in a dispatcher needs a fixture in each syntax that includes it:
  a mutation removing it from one derived syntax is uncaught when only a
  sibling's tests exercise the construct. Legacy empty switch-off contexts
  (`ctx: []`, avoided in new code, see `sublime-syntax-dev`) whose name the base
  does not define yet are dead code; when adding a base context, grep derived
  syntaxes for `name: []`: convert them to opt-in includes, or give the
  switch-off a negative fixture.

## Performance

Changes of patterns, variables or the contexts of frequent code are benchmarked:
`bench.py <package> [<syntax>...]` times the working tree against HEAD (`--rev`,
`--old DIR`) with Sublime Text's own profiler, in a private background instance.

- A change within the `noise` column (a few percent) is none; before reporting a
  smaller one, repeat with more `--runs`.
- Sublime Text combines the patterns of a context into one fast automaton; one
  it can't take (back references, atomic groups, ...) runs on the fallback
  engine at every position and costs most. `--compat` lists these; compare the
  counts with the old ones.
- The default input is the code of the syntax's tests; real files or a construct
  repeated (`--file`) tell what a test file does not stress: long lists, deep
  nesting, long strings.
- A time only compares with one of the same run: not across machines, builds or
  inputs.

## Writing assertions

- Intent fixtures with `mkfix.py <spec> --into <test file> --section <title>
  [--before|--after <regex>]`, or `%section <title>` lines in the spec (files
  with sections are never appended to by default; place by section: an anchor
  must match one line, else mkfix lists the matches and stops): state the scopes
  in a spec (`%bnf`, code lines, `%0`, `%seg`, `%tok`; see `--help`), columns,
  order, merging and spacing are computed; hand-counted carets and columns go
  wrong: refer to words and punctuation (`;`, `)#2`, `(#2..)#2`), also in `%seg`
  ranges. Generated assertions (`genfix.py`, `metacover.py --fill`) only
  complete the coverage of a fixture whose intent assertions were red, after
  reviewing every scope: dump-derived assertions lock in bugs (seen:
  `IS JSON OBJECT` asserted as type + column name).
- Adding or extending a meta scope (e.g. one per object kind):
  1. `scopediff.py --summary` old vs. new dump: every extent change intended?
  2. `metacover.py` lists stacked duplicates (`meta.x meta.x`, a derived
     syntax's own meta on top of the new one): positive assertions pass on them,
     so pin the fix with a negative (`- meta.x meta.x`; a derived meta only as
     long as a syntax still has it).
  3. `segmeta.py` inserts the meta into the existing segment assertions
     (`--metas` from `metalist.py`).
  4. `metacover.py --fill` closes columns carrying the meta without an
     assertion; unassertable: column 1 (and 2 with `-- `), comment-only lines.
  5. `mutate.py` on the references of the meta context.
- Renaming a scope across many rules (a new scope family, a keyword class):
  1. inventory: `dumpgrep.py` (e.g. `--opens meta.statement.` for the keywords
     opening statements, `--word`/`--scope` for look-alikes);
  2. known names: `assertfix.py <package> --rename OLD=NEW [--drop PARENT]`
     rewrites the assertions, negatives included, before the rules (red),
     embedders' packages likewise; else edit the rules first (by line number,
     asserting each old line), run the full runner and let `assertfix.py --to`
     (`--dry-run`: inventory) rewrite the failing assertions of all packages; it
     leaves negatives alone. Fix the SKIP lines by hand; rerun until green;
  3. `assertlint.py --rev HEAD`: no negative names the old scope;
  4. red check (every rewritten line fails against HEAD), dump diff (only the
     renamed tokens change), mutation check with `--callers --base HEAD`: a
     scope merged with another one no longer tells their contexts apart.
- Removing a meta scope, or keeping it in some places only:
  1. the rules first (`ctxdrop.py` of `sublime-syntax-dev` drops a meta context
     from every chain);
  2. gone everywhere: `assertfix.py <package> --remove SCOPE`; kept in places:
     `assertfix.py <package> --remove SCOPE --unmatched`, under a new name
     `--rename OLD=NEW --remove NEW --unmatched [--drop PARENT]` (a dump decides
     which positives stay);
  3. tests, `assertlint.py --rev REV`, dump diff (nothing but the removed or
     renamed scope), mutation check: what only carried the scope comes out as
     UNCAUGHT. A scope removed everywhere leaves no assertion to turn red (a
     negative of it would be dead): the dump diff is the proof.

## Syntax test files

- File name `syntax_test_*`; header `<comment> SYNTAX TEST [options]
  "Packages/X/X.sublime-syntax" <end-comment>?`; options `partial-symbols`,
  `reindent-unchanged`, `reindent-unindented`, `reindent`. Only the first line
  is a header: further `SYNTAX TEST` lines are ignored, so testing several
  syntaxes takes one test file each (generate them from one spec).
- Test-only syntaxes (embedding hosts, derived variants) live below `tests/`,
  are `hidden: true` and need unique names (`Test <what> in <syntax>`).
- Assertion lines below tested line: `^` (columns under the carets), `<-`
  (column of comment start), `@@@ local-definition|global-definition|
  definition|reference|none` symbol tests (all symbols checked unless
  `partial-symbols`). Selectors may contain negatives: `string - comment`.
- If comment token needs trailing whitespace (MySQL `-- `), write assertions as
  `-- ^`; `--^` is highlighted as code and changes the fixture (the scripts find
  the form used by a file themselves).
- If present, `<end-comment>` finalizes each assertion line.
- One empty line between fixtures. Never insert assertion lines inside
  multi-line strings, block comments or embedded code blocks (they become part
  of the fixture), nor comment lines between a code line and its assertions.
- Do not assert scopes of embedded foreign syntaxes token by token; assert the
  embed region once (e.g. `meta.block.x source.js.embedded.x`) so the tests do
  not depend on the other package's internals.
- Meta scopes describe syntax structure (statements, expressions, clauses, ...)
- Cover everything: `meta.*` assertions over the whole extent of a construct,
  negative assertions (`- meta.clause.x`) right after its end and on look-alike
  tokens that must stay outside, one assertion per token with its own scopes.
- Order inside an assertion group: statement metas, then clause metas, then
  tokens; each sorted by start column (`<-` first), longer ranges first on ties.
  Merge identical ranges (meta chains in scope-stack order, verified against a
  dump; negatives appended to positives), but never a segment with a token: `^`
  lines assert either structure metas (`meta.x - meta.y`) or token scopes, also
  in negatives and if both cover the same columns (`^ - meta.statement`,
  `^ punctuation.terminator`). Only `<-` lines may cover both.
- Segment-style meta assertions: one line per run of columns with a uniform meta
  stack (statement/clause, expression, group, function-call, string,
  interpolation, embedded, tag, brackets, set, ... scopes, metas between nested
  statements, metas explicitly requested), negatives for metas the neighbouring
  segments have; clause scopes are folded in:
  ```
  -- ^^ meta.statement.<type>.<lang> - meta.table
  --   ^^^ meta.statement.<type>.<lang> meta.table.<lang> - meta.group
  --      ^^^^ meta.statement.<type>.<lang> meta.table.<lang> meta.group.<lang>
  --          ^^ meta.statement.<type>.<lang> meta.table.<lang> - meta.group
  --            ^^^ meta.statement.<type>.<lang> meta.table.<lang> meta.group.<lang>
  --               ^ - meta.statement
  ```
  `meta.string`, `meta.interpolation`, `meta.embedded`, `meta.tag` and all
  brackets (`meta.group`, `parens`, `brackets`, `braces`, `sequence`, `mapping`,
  `set`) are structure metas, too: a string is a segment of its own
  (`^^^ meta.statement.<type>.<lang> meta.string.<lang>`, its neighbours
  `- meta.string`), its token lines carry only `string.quoted.*`,
  `punctuation.*`, `constant.*`, ... Names and values (`meta.*-name`,
  `meta.number`, `meta.alias`) stay in token lines. A boundary after a construct
  ending mid-line covers the rest of the line (`^^^^ - meta.clause.with`).
  Generate segments from a scope dump; make the generator idempotent (derived
  "between" metas must not count as explicitly requested on the next run) and
  keep token scopes out of the segments. `normtests.py --segments` rewrites
  every group and churns hand-maintained files; to add one meta to existing
  segments use the targeted `segmeta.py`, to take metas out of token lines its
  `--move`.
- Negatives match by prefix: `- meta.function` fails on `meta.function.body`.
- Verify assertion refactorings per fixture line: map failures against older
  syntax snapshots to their fixture line; the failing set must stay identical
  (counting failing assertions is misleading once lines are merged).

## Helper scripts

In `scripts/` (run with `python3 -I`, pass paths as arguments, `--help` for
usage); syntax tree and audit scripts live in the `sublime-syntax-dev` skill.
Everyday loop: `mkfix.py` → `runtests.py` → `check.py`.

- `check.py <package_dir> [--rev REV] [--jobs N] [--full RUNNER] [--no-mutate]`
  — all checks before a commit in parallel, findings only; cut sections keep
  their summary line and the full report goes to a log file it names.

- `bench.py <package_dir> [<syntax>...] [--rev REV | --old DIR | --no-old]
  [--file FILE]... [--kb N] [--runs N] [--compat] [--app DIR] [--window]` —
  parse times of syntaxes, old vs new, measured by Sublime Text (a portable copy
  of the installed one, without a window on Linux if `broadwayd` is there; needs
  Sublime Text 4).
- `mkrunner.py <runner_dir> <package_dir>... | --all <Packages dir>` — create or
  refresh a runner with the packages linked (fast: the package and what it
  embeds; full: `--all`); default folders `~/.cache/st-syntax-tests/fast|full`.
- `runtests.py <runner_dir> [--max N]` — run the tests, split over all cores,
  print status, load errors and one line per failing assertion (`file:line:col
  [L<assertion line>] <assertion> => <actual scopes>`), 30 at most: scripts
  evaluating the report pass a large `--max`.
- `mkfix.py <spec> [--into <test file> [--section <title>] [--before|--after
  <regex> [--nth N]|--end]]` — intent fixtures from a compact spec, inserted
  between fixtures with one empty line around them; without an anchor at the end
  of the section (import API `fixture()` for older generators).
- `redcheck.py <package_dir> [--rev REV] [--verbose]` — red check of the current
  tests against the syntaxes as of REV.
- `dumpdiff.py <package_dir> [--rev REV] [--current]` — scope dump diff of the
  test files, old vs new syntaxes, grouped by kind of change, the kinds of all
  files first (`stress.py`, too).
- `patdiff.py <package_dir> [--rev REV | --old DIR] [--max N]` — are all
  patterns equivalent to those of a revision or copy; lists differing ones with
  the variables at fault.
- `segfix.py <package_dir> [--rev REV | --all] [--tests GLOB] [--write] [--show
  N]` — new (or all) fixtures without complete segments of their structure
  metas, or with token scopes in them; `--write` rewrites them. Lines incomplete
  at REV already are only counted.
- `histcheck.py <package_dir> <REV>..<REV>` — tests of every commit of a range.
- `mutate.py <package_dir> [--diff REV [--callers [N]] | --lines A-B | --context
  RE | <regex>] [--base REV] [--sub TEXT] [--delete] [--with DIR]... [--jobs N]
  [--resume LOG] [--verbose]` — mutation check (runs only tests that see the
  file, stops at the first failure), prints only UNCAUGHT lines and a summary.
- `assertlint.py <package_dir> [--rev REV] [--only KIND] [--tests GLOB] [--max
  N] [--write]` — assertions which are code or can't fail (`--rev`: only those
  the changes since REV caused); `--write` removes such negatives.
- `stress.py <package_dir> [--rev REV] [--seed N] [--tests GLOB] [--end REGEX]`
  — scope changes on broken code lines, words split by loop protection.
- `probe.py <package_dir> <syntax file> -e CODE... [--only RE] [--diff REV|DIR]`
  — scopes of ad-hoc code, one row per token, or only the differences to a
  revision or another copy (exploration only, never the source of assertions).
  One call takes many `-e`; `--only` keeps the tokens in question
  (`--only with`). All `-e` are one document (state leaks into the next one),
  and assertion comment lines are put between the code lines: a probe differing
  from the test run means a context does not take comments.
- `loopcheck.py <package_dir> [--per N] [--seed N] [--tests GLOB] [--trace N]
  [--syntax S -e CODE...]` — places needing loop protection (needs PyYAML).
- `fulldump.py <runner_dir> <syntax> <testfile> <out.json>` — scopes of every
  token of every fixture line, as JSON for the scripts below (`dumpdiff.py`
  covers the old/new comparison).
- `scopediff.py <old.json> <new.json> [--summary]` — per-character scope
  differences of two dumps; `--summary` groups them by kind of change.
- `dumpgrep.py <package_dir | dump.json>... [--word <re>] [--scope <re>]
  [--opens <prefix>]` — inventory of tokens by word and scope (counts per file,
  one example).
- `genfix.py <dump.json> <first line index> <n lines> [--comment TOK]
  [--space-after-comment]` — assertion groups (segments, then tokens) for
  fixture lines of a dump (stdout); review the scopes before inserting them.
- `normtests.py <testfile> <dump.json> [--segments] [--space-after-comment]
  [--write]` — sort, group, dedupe and merge assertions (stdout unless
  `--write`); `--segments` writes statement assertions as uniform-meta segments
  and combines column-0 lines.
- `segmeta.py <testfile> <dump.json> --metas <scope,...> [--move]
  [--space-after-comment] [--write]` — insert metas into existing segment
  assertions (split at their boundaries, negatives on the other segments);
  targeted and idempotent. `--metas meta.string` names a family (all kinds);
  `--move` takes the metas from the token assertions to segments.
- `metacover.py <testfile> <dump.json> --metas <scope,...>
  [--space-after-comment] [--fill [--write]]` — unasserted columns carrying the
  metas and stacked duplicates; `--fill` extends or adds segments.
- `metalist.py <syntax>... [--exclude <regex>]` — comma list of the scopes of
  all `*-meta` contexts, for `--metas`.
- `testsections.py <testfile> <syntax> <orig dump.json> <out>
  [--space-after-comment]` (env `SYNTAX_TESTS_RUNNER`; `<syntax>` as in the test
  header, or a bare name for `Packages/SQL/<name>.sublime-syntax`; SQL test
  files only) — reorganize a test file into alphabetically sorted statement
  sections; keeps fixture blocks that depend on their predecessor or leak state
  into the next one together (isolation pass with probe lines) and verifies
  every fixture line against the original full dump.
- `covcheck.py <runner_dir> <package_dir> <test path> <variant> <snapshot>...` —
  fixture lines failing against older syntax snapshots (per-line coverage).
- `assertfix.py <runner output> <runner Data/Packages> <Packages dir> --to <re>
  [--dry-run]` — rewrite failing assertions to the one actual scope matching
  `--to` (mechanical renames); SKIP lines need a manual look.
- `assertfix.py <package_dir | test file>... [--rename OLD=NEW]... [--remove
  SCOPE]... [--drop SCOPE]... [--unmatched] [--dry-run]` — rename or remove
  scopes in all assertions, negatives included, without a test run; merges the
  segments which became identical. `--unmatched` (package folders): remove only
  where a dump of the syntax lacks the scope.
