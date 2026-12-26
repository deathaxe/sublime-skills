#!/usr/bin/env python3
"""check.py <package_dir> <syntax> <file or folder>... [--tests FILE]... [--word RE] [--scopes RE]
                [--with DIR]... [--max N] [--no-typing] [--missing]

Are the completions below the files or folders offered where the code of the syntax tests needs
them? Snippets have no words to look for: they are only checked for leaking and unused.
<syntax>: path of a syntax relative to <package_dir>; its test files are the default input
(--tests: others instead, with the same header).

- narrow: a word of the code which is a trigger and scoped like a keyword, but whose files'
  selectors don't match there
- typing: the same words with the text cut behind their first letter, as when completions pop up:
  the syntax often can't tell yet what a half typed word will be. Cases: each word offered by
  restricted files only, once per construct the code uses it in
- leaking: selectors matching inside comments or strings
- unused: selectors matching no place of the tests
- --missing: words scoped like a keyword which no file lists

--word: what a word is (default: a letter or `_`, then word characters). A trigger of several
words covers all of them where the code has them in a row and it is offered at the first. --scopes: which scopes make a word worth completing (default: keywords,
storage, language constants, support and language variables, tags and attributes).

Scopes come from Sublime Text's syntax_tests binary (dump helpers and runners of the
sublime-syntax-test skill); selectors are evaluated here, as that binary gets some wrong.
"""
import collections, os, re, sys
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'sublime-syntax-test', 'scripts'))
import scopesel
from lint import relaxed_json, walk
try:
    import stlib
except ImportError:
    sys.exit('check.py needs the scripts of the sublime-syntax-test skill next to this one')
import xml.etree.ElementTree as ET

WORD = r'[^\W\d]\w*'
SCOPES = (r'keyword|storage\.|constant\.language|support\.|variable\.language|'
          r'entity\.name\.tag|entity\.other\.attribute-name')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def load(paths, word):
    """-> ([(file, selector tree)], {first word: {words of a trigger: {file index}}});
    snippets have no words."""
    files, words = [], collections.defaultdict(lambda: collections.defaultdict(set))
    for path in paths:
        for f in walk(path, ('.sublime-completions', '.sublime-snippet')):
            if f.endswith('.sublime-snippet'):
                files.append((f, scopesel.parse(ET.parse(f).getroot().findtext('scope') or '')))
                continue
            data = relaxed_json(read(f))
            files.append((f, scopesel.parse(data['scope'])))
            for entry in data['completions']:
                if isinstance(entry, dict):
                    kind = entry.get('kind', '')
                    if (kind if isinstance(kind, str) else kind[0]) == 'snippet':
                        continue
                    entry = entry['trigger']
                parts = tuple(w.casefold() for w in word.findall(entry))
                if parts:
                    words[parts[0]][parts].add(len(files) - 1)
    return files, words


def case_text(code, column, token, end, space, syntax):
    """A test file ending within `code[-1]`, asserting nonsense at `column` to learn its scopes."""
    pre = token + (' ' if space else '')
    if column >= len(pre):
        assertion = pre + ' ' * (column - len(pre)) + '^ xxx.bogus'
    else:
        assertion = ' ' * column + token + ' <- xxx.bogus'
    return '\n'.join(['%s SYNTAX TEST "%s"%s' % (token, syntax, end)] + code + [assertion + end, ''])


def main(args):
    opts = {'--tests': [], '--with': [], '--word': WORD, '--scopes': SCOPES, '--max': '30'}
    flags, pos = set(), []
    it = iter(args)
    for a in it:
        if isinstance(opts.get(a), list):
            opts[a].append(next(it))
        elif a in opts:
            opts[a] = next(it)
        elif a.startswith('--'):
            flags.add(a)
        else:
            pos.append(a)
    package = os.path.abspath(pos[0])
    name = os.path.basename(package)
    syntax = 'Packages/%s/%s' % (name, pos[1])
    base = re.search(r'^scope:\s*([\w.+-]+)', read(os.path.join(package, pos[1])), re.M)[1]
    word, scopes, limit = re.compile(opts['--word']), re.compile(opts['--scopes']), int(opts['--max'])
    files, words = load(pos[2:], word)
    tests = opts['--tests'] or [os.path.join(package, t) for t in stlib.test_files(package)
                                if stlib.header_syntax(read(os.path.join(package, t))) == syntax]
    if not tests or not files:
        sys.exit('no %s' % ('test file of ' + syntax if not tests else 'completions or snippets'))

    withs = stlib.auto_withs(package, opts['--with'], args)
    runner = stlib.make_runner(stlib.auto_runner('complete', package), bare=withs + [package])
    label = [os.path.relpath(f, package) for f, _ in files]
    unrestricted = {i for i, (_, tree) in enumerate(files) if scopesel.match(tree, [base])}
    narrow, missing = collections.defaultdict(list), collections.Counter()
    leaking, used, cases = {}, set(), {}
    for test in tests:
        text = read(test)
        token, end, space = stlib.comment_token(text), stlib.comment_end(text.split('\n')[0]), stlib.needs_space(text)
        dump = stlib.dump(runner, syntax, text, space, ext=os.path.splitext(test)[1])
        assertion = stlib.assertion_re(token)
        code = []
        for n, line in enumerate(dump['lines']):
            if n == 0 or assertion.match(line):
                continue
            tokens = dump['tokens'].get(str(n), [])
            stacks = {c: [base] + sc for s, e, sc in tokens for c in range(s, e)}
            for stack in {tuple(s) for s in stacks.values()}:
                inside = any(x.startswith(('comment', 'string')) for x in stack)
                for i, (_, tree) in enumerate(files):
                    if (i not in used or inside and i not in leaking) and scopesel.match(tree, stack):
                        used.add(i)
                        if inside:
                            leaking[i] = line.strip()
            found_words = list(word.finditer(line))
            folded = [m[0].casefold() for m in found_words]
            # positions covered by a trigger of several words offered where it starts
            covered = set()
            for i, m in enumerate(found_words):
                for parts, offered in words.get(folded[i], {}).items():
                    if (len(parts) > 1 and tuple(folded[i:i + len(parts)]) == parts
                            and m.start() in stacks
                            and any(scopesel.match(files[f][1], stacks[m.start()]) for f in offered)):
                        covered.update(range(i + 1, i + len(parts)))
            for i, m in enumerate(found_words):
                stack = stacks.get(m.start())
                if (not stack or any(x.startswith(('comment', 'string')) for x in stack)
                        or not any(scopes.match(x) for x in stack)):
                    continue
                if i in covered:
                    continue
                key = folded[i]
                offered = set().union(*words[key].values()) if key in words else set()
                if not offered:
                    missing[m[0]] += 1
                    continue
                if not any(scopesel.match(files[i][1], stack) for i in offered):
                    narrow[m[0]].append((line.strip(), ' '.join(x for x in stack if x.startswith('meta.'))))
                if not offered & unrestricted:
                    case = key, tuple(x for x in stack if x.startswith('meta.'))
                    if case not in cases:
                        cut = code + [line[:m.start() + 1]]
                        cases[case] = (case_text(cut, m.start(), token, end, space, syntax),
                                       os.path.splitext(test)[1], offered, m[0], line.strip(), cut[-1])
            code.append(line)

    typing = collections.defaultdict(list)
    if cases and '--no-typing' not in flags:
        folder = os.path.join(runner, 'Data', 'Packages', 'Cases')
        stlib.rm(folder)
        os.makedirs(folder)
        found = {}
        for i, case in enumerate(cases.values()):
            found['syntax_test_%05d%s' % (i, case[1])] = case
            with open(os.path.join(folder, 'syntax_test_%05d%s' % (i, case[1])), 'w', encoding='utf-8') as f:
                f.write(case[0])
        try:
            result = stlib.run_tests(runner)
        finally:
            stlib.rm(folder)
        stacks = {f.file: f.actual[0].split() for f in result.failures if f.file in found and f.actual}
        if result.timed_out or len(stacks) != len(found):
            sys.exit('typing check incomplete (%d of %d cases ran): %s'
                     % (len(stacks), len(found), '; '.join(result.load_errors) or 'run it again'))
        for file, (_, _, offered, spelled, line, partial) in found.items():
            if not any(scopesel.match(files[i][1], stacks[file]) for i in offered):
                typing[spelled].append((line, partial.strip(), ' '.join(
                    x for x in stacks[file] if x.startswith('meta.'))))

    def section(title, found, show):
        print('%s: %d' % (title, len(found)))
        for item in found[:limit]:
            print('  ' + show(item))
        if len(found) > limit:
            print('  ... %d more (--max)' % (len(found) - limit))

    print('%d files, %d first words of triggers, %d test files' % (len(files), len(words), len(tests)))
    section('narrow words', sorted(narrow.items()), lambda x: '%s (%d×): %s  [%s]' % (
        x[0], len(x[1]), x[1][0][0][:80], x[1][0][1]))
    if '--no-typing' not in flags:
        section('not offered while typing (%d cases)' % len(cases), sorted(typing.items()),
                lambda x: '%s (%d×): |%s| of %s  [%s]' % (
                    x[0], len(x[1]), x[1][0][1][-50:], x[1][0][0][:50], x[1][0][2]))
    section('selectors leaking into comments or strings', sorted(leaking.items()),
            lambda x: '%s: %s' % (label[x[0]], x[1][:80]))
    section('selectors matching nothing in the tests', [label[i] for i in range(len(files)) if i not in used], str)
    if '--missing' in flags:
        section('words no file lists', [w for w, _ in missing.most_common()], str)
    else:
        print('words no file lists: %d (--missing)' % len(missing))
    return 1 if narrow or typing or leaking else 0


if __name__ == '__main__':
    stlib.usage(__doc__, 3)
    sys.exit(main(sys.argv[1:]))
