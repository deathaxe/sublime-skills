# Syntax test file format

Condensed from https://www.sublimetext.com/docs/syntax.html#testing.

- File name `syntax_test_*`; header
  `<comment> SYNTAX TEST [options] "Packages/X/X.sublime-syntax"`; options
  `partial-symbols`, `reindent-unchanged`, `reindent-unindented`,
  `reindent`; several header lines define several test syntaxes.
- Assertion lines below the tested line: `^` (columns under the carets),
  `<-` (column of the comment start), `@@@ local-definition|global-definition|
  definition|reference|none` symbol tests (all symbols checked unless
  `partial-symbols`). Selectors may contain negatives: `string - comment`.
