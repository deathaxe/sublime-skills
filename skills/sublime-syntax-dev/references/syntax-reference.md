# .sublime-syntax reference

# File format

- YAML 1.2 without tabs
  - escape special chars like `#`, `{`, `[`, `-`, `>`, `'`, `"`
  - quote patterns starting with `{{variables}}` or containing `: `
  - avoid double quoted patterns

## File layout

- **Header keys**: `name` (defaults to file name), `scope` (e.g. `source.c`),
  `version` (`2` for new syntaxes; absent means 1), `hidden` (not in the menu,
  still embeddable), `extends` (path or list), `file_extensions`,
  `hidden_file_extensions` (dotfiles with leading dot), `first_line_match`
  (tested on line 1 when extension is unknown); `contexts:` then top-level
  `variables:` with 79-`#` line before surrounded with empty lines.
- **Context list is a tree**: Optional `prototype` top-level dispatch,
  followed by `main` as roots, then branches, nodes and leaf nodes, grouped in
  sections separated by `###[ NAME ]###` lines padded with `#` to 79 chars.
  Within a section contexts are ordered depth first: roots (not referenced
  from the same section; a cycle counts as one root) alphabetically, led by
  the section's namesake (`control-statement(s)` of `CONTROL STATEMENTS`),
  children following the last referencing parent, sibling nodes sorted
  alphabetically; a cycle starts at the namesake, else at the context
  referenced most from other sections; children used in several
  sections go into a separate utility section.
- **Singular contexts follow their plural pendants**: a context named like
  the singular of another (`x-statement` of `x-statements`, `x-query` of
  `x-queries`, `x-index` of `x-indexes`) sits directly after it, in its
  section, even if other contexts reference it first or from other sections.
- **Sections group contexts top to bottom**: `COMMENTS`, `MERGE CONFLICTS`,
  `ANNOTATIONS`, then sections for top-level `DECLARATIONS`, `STATEMENTS`,
  then `EXPRESSIONS`, `CLAUSES` and helper sections like `IDENTIFIERS`,
  `LITERALS`, `OPERATORS`, `VARIABLES`, `ILLEGALS`, `PROTOTYPES`; each group
  naming sub-sections like `x STATEMENTS`, `x EXPRESSIONS`, `x CLAUSES`.
  Clauses shared by several statements (`x-clauses` with their parts and
  values) go into their own `x CLAUSES` section (alphabetical within the
  group), not into `EXPRESSIONS` or `TYPES`.
- Generic leaf helpers used across sections go into trailing sections
  (`LITERALS`, `OPERATORS`, `PROTOTYPES`); contexts for illegal expressions
  into `ILLEGALS`; lookahead-only and bailout contexts into `PROTOTYPES`; No
  duplicate or empty sections.
- Syntaxes follow the merged tree of their whole family (the root base syntax
  and every syntax extending it, directly or transitively), the base syntax
  too: references a dialect adds to a base context rank it in the base
  (`strings` precedes the `dollar-quoted-strings` dialects prepend to it), a
  dialect context never places a base context; extensions and overrides go
  into the section of base syntax, ordered by the merged tree; sections follow
  the base order and reuse base names; own sections come right after the base
  section they follow.

## Inheritance

- `extends` takes single or list of parent syntaxes; several parents must
  share a base; whole chain shares one `version`. A parent is
  `Packages/<package>/<file>`, or a bare file name if it lies directly next to
  the current file.
- `extends` inherits `variables:` and `contexts:`, only.
- Same-named variables override and are seen by parent contexts.
- Same-named contexts replace the parent's unless marked
  `meta_prepend`/`meta_append`.
- A load error in a base syntax breaks every syntax extending it.

## Contexts

- Meta items, if required, come first in given order:
  - one of `meta_prepend`/`meta_append` (merge into the parent's same-named
    context; no replacement)
  - `clear_scopes: N|true` (remove `N` meta scopes from stack), 
  - `meta_include_prototype: false` (don't include `prototype`)
  - `meta_scope` (includes the push/pop text)
  - `meta_content_scope` (excludes it),
- `prototype` context is included first, implicitly
- `include: ctx` inserts the context's match/include rules in place (meta
  items ignored); `include: scope:source.x` or `include: <File
  Path>.sublime-syntax` includes another syntax (`apply_prototype: true`
  brings its prototype); single context via `#ctx` suffix.
  - Inclusion is compile-time flattening: each include site adds the included
    rules and metadata to the host context, so a widely included rule is
    repeated in every host's compiled layout. `push`/`set` instead reference a
    context by name, which is compiled once and shared.
  - All contexts of the merged syntax are compiled, even contexts unreachable
    from `main`/`prototype`.
- Anonymous contexts: inline lists under `push`/`set`.
- All rules form a single regexp per context.
- Equal regexes are deduplicated for optimal compiled syntax cache size
  (per-context rule entries and surrounding combined regexes still remain).

## Match rules

- Regexes run one line at a time; leftmost match wins, then rule order.
- Regexes without lookbehinds `(?<=x)`, `(?<!x)` or backrefs `\1`
  use faster sregex engine, fallback to Oniguruma otherwise; try to avoid.
- `match`, `scope`, `captures` (first match each group → scope).
- `push`: name, list (last item ends on top), inline context; external syntax
  via `scope:source.x` or `Packages/X/X.sublime-syntax` (its `main`), `#any-context`.
- `pop: true|N`; `set` = pop then push (the match gets the meta scopes of
  popped and pushed contexts); `pop: N` with `push`/`embed`/`branch` acts as
  lookahead (the match does not get the popped meta scopes).
- `embed: ctx | scope:source.x` + required `escape` (backrefs refer to
  `match` groups; one escape leaves any nesting), `embed_scope`,
  `escape_captures` (0 = whole escape).
- `branch_point` + `branch: [ctx, ...]` (most likely first); `fail:
  <branch_point>` rewinds to the next alternative, at most 128 lines back;
  no-op if the branch point is no longer on the stack.
- `with_prototype`: rules injected into every context of the pushed syntax,
  usually a lookahead pop at the closing delimiter (`(?=</script>)`),
  ignores `meta_include_prototype`; avoid if possible.
- Popping rules may use backreferences to the pushing match (`^\1;`,
  heredocs).
- line blindness: `\s` can't look beyond current line.

## Variables

- `{{name}}` in regexes; variables may reference variables; only
  `{{[A-Za-z0-9_]+}}` is substituted.
- Variables are text-expanded at compile time at every use (and in every
  overridden/referencing pattern); a large variable costs its expanded size in
  each context that includes a pattern using it. Compiled cache size therefore
  grows with expanded pattern bytes × transitive host contexts.

## Version 2 fixes (vs 1)

1. `embed_scope` replaces the embedded syntax's scope instead of stacking.
2. `set` no longer gives the match the popped `meta_content_scope`.
3. `set` into a context with `clear_scopes` clears correctly.
4. The `escape` match no longer gets the embedding context's meta scopes.
5. Pushing several contexts with `clear_scopes` applies them correctly.
6. Captures are kept when a lower-numbered group matches after a higher one.
