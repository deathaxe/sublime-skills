---
name: sublime-completions
description: "Write, review and verify Sublime Text completions (*.sublime-completions) and snippets (*.sublime-snippet) for any syntax: collecting keywords, built-ins and constants, kind, annotation and details, scope selectors restricting words to the constructs supporting them, insertion pitfalls, and checks against a package's syntax tests. Use whenever completions, autocomplete entries, tab triggers or snippets are to be created, extended or debugged (a completion not showing up, showing up in the wrong place or inserting the wrong text), and after changing scopes of a syntax which completion selectors name."
---

# Sublime Text completions and snippets

Companion skills: `sublime-syntax-dev` (scope names, syntax changes),
`sublime-syntax-test` (runners; `check.py` uses its scripts).

## Workflow

1. Read the syntax: base scope, the `meta.*` scope of each construct (all a
   selector can tell apart), word lists and variables, `word_separators` of
   its `.sublime-settings`.
2. Collect words: word lists of the syntax, its tests, grammar or
   specification files, reference documentation. Look at existing completions
   of the package (and of extended syntaxes) to extend, not duplicate them.
3. Write the files.
4. `scripts/lint.py`, then `scripts/check.py`; fix until both are clean or
   each finding is explained.
5. Report: counts, what was left out and why, which descriptions are from
   memory, findings left open, whether anything was tried in the editor.

## Content

- The language only: no commands of its client programs, no words of other
  dialects the syntax merely tolerates, unless asked.
- Don't invent names, signatures or options; check doubtful ones against the
  specification. Without one, leave `details` out or report which are
  inferred.
- One trigger per meaning: a word which is two things (keyword and function)
  gets two entries with different `kind`s.

## Files

- Completions: one file per topic and selector
  (`Functions - Math.sublime-completions`), as a file has a single `scope`.
  Comments and trailing commas are allowed.
- Snippets: anything larger than a call gets a `.sublime-snippet` file of its
  own, not an entry of a completion file: users turn single files off with the
  `ignored_snippets` setting.
- Several syntaxes or dialects: a folder each; same tab trigger for the same
  thing in all of them.

## Completion entries

```json
{
    "scope": "source.x - source.x comment - source.x string",
    "completions": [
        {
            "trigger": "max",
            "contents": "max(${1:a}, ${2:b})$0",
            "kind": ["function", "f", "Function"],
            "annotation": "math",
            "details": "Returns the larger value"
        }
    ]
}
```

- `kind`: `[category, letter, name]`; the category gives the colour. Keep one
  triple per meaning throughout the package.

  | category | usual entries (letter) |
  |----------|------------------------|
  | `keyword` | keyword (k), statement (s), clause (c), operator (o), modifier (m), control flow (f) |
  | `type` | data type (t), class (c) |
  | `function` | function (f), method (m), macro (a) |
  | `variable` | variable (v), constant (c), option or property (p) |
  | `namespace` | module, schema (n) |
  | `markup` | tag, attribute, directive |
  | `navigation`, `snippet`, `ambiguous` | labels, snippets, unknown |

- `annotation`: a word or two (module, type, origin), shown to the right.
- `details`: one line saying what it does; only `<a href>`, `<b>`, `<strong>`,
  `<i>`, `<em>`, `<u>`, `<tt>`, `<code>`; write `&lt;` for `<`.
- `contents`: a snippet. `$0` cursor, `${1:name}` field, `\$` a literal `$`
  (`\\$` in JSON).

## Snippets

```xml
<snippet>
    <content><![CDATA[for ${1:item} in ${2:items}:
	$0]]></content>
    <tabTrigger>for</tabTrigger>
    <scope>source.x - source.x comment - source.x string</scope>
    <description>Loop over items</description>
</snippet>
```

Indent with tabs: they are converted to the view's indentation. A literal
`]]>` can't be written within CDATA.

- A typed word finds every trigger which holds its letters in that order,
  anywhere (`in` finds `ins`, `begin` finds `beginex`), and a snippet may rank
  above the word's completion, more so typed in lower case: Enter then expands
  it although the word was meant. A trigger leaving out a letter of the keyword
  (`cas`, `mrg`, `bexc`) is not found by the whole word. Type the keywords in
  the editor to see which win.
- Keep statement snippets out of constructs where no statement begins, as far
  as the syntax tells (`- source.x meta.statement.print`): they match and rank
  high in expressions, too.

## What accepting inserts

Tried in the popup of Sublime Text 4215:

- A completion replaces only the word typed so far, as `word_separators`
  define words; punctuation before it stays. Default, unless the syntax sets
  its own: ``./\()"'-:,.;<>~!@#$%^&*|+=[]{}`~?``. Trigger beginning with
  punctuation (`@name`, `$id`, `#tag`, `.class`, `<tag`):
  - `contents` must not begin with that punctuation, else typing `$i` gives
    `$$id`: start it behind the punctuation or leave it out.
  - Typing the word without the punctuation then inserts it without; no
    variant gets both ways right.
  - If the syntax keeps the character within words, it is replaced, too:
    `contents` repeats it (`\$`); a `$` trigger without `contents` inserts
    nothing.
- Punctuation within a trigger (`a.b`, `a-b`, `a::b`) works with and without
  `contents`.
- A trigger of several words (`order by`) works while its first word is typed;
  accepted after the space it gives `order order by`. Weigh that against
  offering the phrase.
- Without `contents` the trigger is inserted as written, read as a snippet
  (`a$b` loses `$b`).
- A snippet file replaces its whole tab trigger, punctuation included.

## Selectors

- Matched where the typed word starts, not at the cursor; completions and
  snippets alike.
- Precedence, tightest first: `()`, `-`, `&`, `|`, `,`. So each `,` member
  needs its own exclusions.
- Exclude comments, strings and embedded foreign code **below the own base
  scope**: `source.x - source.x comment - source.x string`. A bare `- string`
  disables everything in code embedded in a host language's string.
- A base scope matches its sub scopes (`source.x` also `source.x.dialect`):
  exclude the dialects which have files of their own.
- Restrict contextual (non-reserved) words to the constructs supporting them:
  `source.x & (meta.a | meta.b) - source.x comment - source.x string`.
  Reserved words and words beginning a construct stay unrestricted, even if
  only one construct uses them.
- A half typed word is an identifier to the syntax, often before the
  construct has its scope. Restrict no narrower than what the syntax knows at
  that point; `check.py` simulates it. Where the construct is not yet
  recognised, offer the word outside all constructs, too:
  `source.x - source.x meta.statement, source.x & meta.statement.a` (plus the
  exclusions in each member).
- A selector naming a scope no syntax has (any more) matches nothing, without
  any message: run `lint.py` after scope changes.
- Never try selectors out with syntax test assertions: `syntax_tests` answers
  differently from the editor for some combined ones (several `&` terms joined
  by `,`, `&` next to `|` in parentheses).

## Scripts

Run with `python3 -I`, `--help` for usage.

- `lint.py <package> [<file or folder>...] [--syntax-dir DIR]` — files load,
  kinds, details, `$`, doubled punctuation, duplicates, selector syntax and
  scopes no syntax has.
- `check.py <package> <syntax> <file or folder>...` — against the code of the
  syntax's tests:
  - `narrow`: a word the code uses is not offered there; widen the selector.
  - `typing`: not offered while being typed; the syntax doesn't know the
    construct yet. Its `cases`: each restricted word once per construct.
  - `leaking`: offered in comments or strings; add the exclusion.
  - `unused`: selector matches nowhere: wrong scope name, or tests lack the
    construct.
  - `--missing`: keyword-like words no file lists, candidates to add.

  Snippets are only checked for `leaking` and `unused`. Findings are only as
  good as the tests: a construct without fixtures is not checked, and words
  used as names in fixtures show up as noise. For missing constructs write a
  scratch test file (same header) outside the package and pass it with
  `--tests`; that replaces the package's tests, so run both. `--word` sets
  what a word is for languages with hyphens or sigils in words, `--scopes`
  which scopes make a word worth completing.
- `scopesel.py` — selector parsing and matching (import).
