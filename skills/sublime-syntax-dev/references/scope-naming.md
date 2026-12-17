# Scope naming

Conventions of sublimehq/Packages, surveyed across its ~100 syntaxes; they
beat the generic https://www.sublimetext.com/docs/scope_naming.html. Check a
maintained sibling (Python, Java, Go, JavaScript, C#, Bash) before inventing
a name; stay consistent within the syntax family.

## General

- Suffix = syntax name (`keyword.control.python`); borrowed scopes keep
  theirs (conflict markers `.diff`); embedded code
  `source.<lang>.embedded.<suffix>` / `text.html.embedded.<suffix>`.
- Derived syntaxes (`extends`): reserved keywords (symbol operators
  included) shared by several syntaxes of a family (dialects, files) carry
  the base syntax's suffix, whether a base or a dialect rule matches them
  (`keyword.other.ddl.sql`, `keyword.operator.assignment.sql`, also in
  PostgreSQL); only keywords unique to one derived syntax get its own
  suffix (`keyword.other.ddl.psql`, `keyword.operator.cast.psql`); a rule
  matching both takes the base suffix.
  A keyword a second dialect gains switches to the base suffix; prefer
  moving its rule or word list into the base.
- The suffix never justifies a separate rule; both halves of a pair carry
  one suffix (a begin rule whose end is a base helper uses the base suffix).
  When a derived syntax reuses a base rule the base suffix appears: accept
  it; prepend a rule for a different scope, never for the suffix alone.
- Name by meaning: keywords stay keywords (in phrases each keyword gets its
  own match, arguments their own scope); keyword *arguments* of clauses are
  modifiers or constants (`storage.modifier`, `constant.language.*`);
  `variable.function` only when called, `entity.name.*` only where defined.
- Specific kind last before the suffix (`keyword.control.loop.for`),
  attributes after it (`keyword.declaration.function.async`).
- `meta.*` is structure, never styled; consecutive parts replace each other
  via `clear_scopes: 1` (`meta.function.parameters`, `.return-type`,
  `.body`) instead of stacking.

## Tokens

- Comments: `comment.line.double-slash|number-sign|double-dash|percentage`,
  `comment.block`, `comment.{block,line}.documentation`; delimiters
  `punctuation.definition.comment` (line) / `.begin`/`.end` (block); `/**/`
  `comment.block.empty punctuation.definition.comment`; shebang
  `comment.line.shebang` with `constant.language.shebang`.
- Conflict markers (`prototype`): `meta.block.conflict.begin|separator|end.diff`,
  `punctuation.section.block[.begin|.end].diff`, `entity.name.section.diff`.
- Strings: `meta.string string.quoted.single|double[.block|.raw]`,
  `string.quoted.backtick|other`, `string.unquoted`, `string.regexp`;
  `meta.string` spans delimiters, prefixes, interpolations; delimiters
  `punctuation.definition.string.begin|end`; prefixes `storage.type.string`.
- Escapes `constant.character.escape[.octal|.hex|.unicode.16bit|.unicode.32bit]`;
  placeholders `constant.other.placeholder` +
  `punctuation.definition.placeholder[.begin|.end]`; interpolation
  `clear_scopes: 1` + `meta.interpolation`,
  `punctuation.section.interpolation.begin|end`, code as
  `source.<lang>.embedded`.
- Numbers: `meta.number.integer|float|imaginary|rational.decimal|hexadecimal|
  octal|binary|other` over the literal; parts `constant.numeric.base`
  (`0x`), `.value` (digits, exponent), `.suffix` (`L`, `f`, `i`),
  `punctuation.separator.decimal`.
- Constants: `constant.language.boolean.true|false`, `.null`, `.infinity`,
  `.nan`; user constants `entity.name.constant` (definition) /
  `variable.other.constant` (use); globs `constant.other.wildcard.asterisk|
  questionmark`.
- Control: `keyword.control.conditional.if|else|elseif|switch|case|default`,
  `.loop.for|while|do-while|in`, `.flow.return|break|continue|goto|throw`,
  `.exception.try|catch|finally`, `keyword.control.import`.
- Declarations: `keyword.declaration.function|class|struct|enum|union|
  interface|trait|type|namespace|module|variable|constant|import|alias`
  alone (`storage.type.function|class` is legacy); `storage.type[.primitive]`
  for built-in types, `storage.modifier[.extends|.implements|.access]`.
- Operators: `keyword.operator.arithmetic|assignment[.augmented]|comparison|
  logical|bitwise|ternary|range|concatenation|variadic|word`; rest
  `keyword.other`.

## Constructs

- Function definitions: `meta.function`, `entity.name.function[.constructor|
  .destructor]` in `meta.function.identifier`, `meta.function.parameters`
  with `punctuation.section.parameters.begin|end` (or `meta.group`),
  `variable.parameter`, `punctuation.separator.parameters`,
  `meta.function.return-type|body`, `meta.function.anonymous`.
- Calls: `meta.function-call.identifier` + `variable.function` or
  `support.function[.builtin]`; `meta.function-call.arguments meta.group`,
  `punctuation.section.group.begin|end`, `punctuation.separator.arguments|
  sequence`.
- Types: `meta.class|struct|enum|union|interface[.identifier|.body]`,
  `entity.name.class|struct|enum|union|interface|trait|type|namespace`,
  `entity.other.inherited-class`.
- Names: `variable.other.readwrite|member|constant`, `variable.parameter`,
  `variable.language.this|super`; qualified names `meta.path` +
  `variable.namespace` + `punctuation.accessor.dot|double-colon|arrow`;
  labels `entity.name.label` / `variable.label`; annotations
  `meta.annotation[.identifier|.parameters]`, `variable.annotation`,
  `punctuation.definition.annotation`; library names
  `support.function|type|class|constant[.builtin]`.
- Markers: `punctuation.definition.variable|constant|keyword`,
  `punctuation.definition.tag|generic.begin|end`.
- Pairs: `punctuation.section.<kind>.begin|end` inside `meta.<kind>` for
  `block`, `group` (parentheses), `brackets`, `braces`, `parens`,
  `sequence`, `mapping`, `embedded`, `interpolation`.
- Separators `punctuation.separator.sequence|key-value|path|continuation.line`;
  terminators `punctuation.terminator[.statement]`; data
  `meta.mapping[.key|.value]`, `meta.sequence[.list|.tuple|.array][.empty]`;
  statements `meta.statement.<kind>` (terminator excluded), clauses
  `meta.clause.<kind>`; headings `entity.name.section`.
- Invalid: `invalid.illegal.<reason>` (`stray`, `stray-bracket-end`,
  `unexpected-token`, `unclosed-string`, `numeric`, `identifier`, `newline`,
  `escape`), `invalid.deprecated`; only for certainly wrong tokens.
