# .sublime-syntax reference

Condensed from https://www.sublimetext.com/docs/syntax.html.

## File and header

- YAML without tabs; quote patterns starting with `#`, `{`, `[`, `-`, `>`,
  `'`, `"` or containing `: `; `main` is required.
- Header keys: `name` (defaults to file name), `scope` (e.g. `source.c`),
  `version` (`2` for new syntaxes; absent means 1), `extends` (path or list),
  `hidden` (not in the menu, still embeddable), `file_extensions`,
  `hidden_file_extensions` (dotfiles with leading dot), `first_line_match`
  (tested on line 1 when the extension is unknown); top-level `variables:`
  and `contexts:`.
- Regexes (Oniguruma) run one line at a time; leftmost match wins, then rule
  order.

## Contexts

- Meta items come first: `meta_scope` (includes the push/pop text),
  `meta_content_scope` (excludes it), `meta_include_prototype: false`,
  `clear_scopes: N|true` (applied before the meta scopes),
  `meta_prepend`/`meta_append` (merge into the parent's same-named context).
- `prototype` is included at the top of every context without
  `meta_include_prototype: false`.
- `include: ctx` inserts the context's match/include rules in place (meta
  items ignored); `include: scope:source.x` includes another syntax
  (`apply_prototype: true` brings its prototype).
- Anonymous contexts: inline lists under `push`/`set`.

## Match rules

- `match`, `scope`, `captures` (group → scope).
- `push`: name, list (last item ends on top), inline context, or
  `Packages/X/X.sublime-syntax` (its `main`).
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
  usually a lookahead pop at the closing delimiter (`(?=</script>)`).
- Popping rules may use backreferences to the pushing match (`^\1;`,
  heredocs).

## Variables and inheritance

- `{{name}}` in regexes; variables may reference variables; only
  `{{[A-Za-z0-9_]+}}` is substituted.
- `extends` inherits `variables` and `contexts` only (not `name`, `scope`,
  `file_extensions`, ...). Same-named variables override and are seen by
  parent contexts; same-named contexts replace the parent's unless marked
  `meta_prepend`/`meta_append`. Several parents must share a base; the whole
  chain shares one `version`.

## Version 2 fixes (vs 1)

1. `embed_scope` replaces the embedded syntax's scope instead of stacking.
2. `set` no longer gives the match the popped `meta_content_scope`.
3. `set` into a context with `clear_scopes` clears correctly.
4. The `escape` match no longer gets the embedding context's meta scopes.
5. Pushing several contexts with `clear_scopes` applies them correctly.
6. Captures are kept when a lower-numbered group matches after a higher one.

Syntax test files: see the `sublime-syntax-test` skill
(`references/test-format.md`).
