#!/usr/bin/env python3
"""lint.py <package_dir> [<file or folder>...] [--syntax-dir DIR]... [--max N]

Static checks of the .sublime-completions and .sublime-snippet files of a package (default: all
below <package_dir>):

- files load: JSON (comments and trailing commas are fine) and XML, known keys and kinds
- `details`: only the tags Sublime Text supports, `<` escaped
- `$name` in contents which is no known variable (inserted as nothing unless defined)
- triggers beginning with punctuation whose contents repeat it (inserted twice), or whose
  `$` belongs to the word and has no contents (inserts nothing)
- a trigger listed twice with the same kind, a tab trigger of two snippets, in one folder
- selectors: syntax of them, and scope names no syntax defines (a removed or misspelled scope
  silently disables the file). Syntaxes: those of <package_dir>; --syntax-dir adds the folders
  of embedded or extended ones.

Also prints how many triggers have several words. Exit 1 when there are findings.
"""
import collections, json, os, re, sys, xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scopesel

# the default `word_separators` setting
SEPARATORS = './\\()"\'-:,.;<>~!@#$%^&*|+=[]{}`~?'
CATEGORIES = ('ambiguous', 'function', 'keyword', 'markup', 'namespace', 'navigation', 'snippet',
              'type', 'variable')
KEYS = {'trigger', 'contents', 'annotation', 'kind', 'details'}
VARIABLES = re.compile(r'SELECTION$|TM_')
TAG = re.compile(r'</?(?:b|strong|i|em|u|tt|code)\s*>|<a\s+href=(?:"[^"]*"|\'[^\']*\')\s*>|</a>')
SCOPE = re.compile(r'(?<![\w.$-])[a-z][\w+-]*(?:\.[\w+-]+)+')


def relaxed_json(text):
    string = r'("(?:\\.|[^"\\])*")'
    text = re.sub(string + r'|//[^\n]*|/\*.*?\*/', lambda m: m[1] or ' ', text, flags=re.S)
    return json.loads(re.sub(string + r'|,(?=\s*[\]}])', lambda m: m[1] or '', text))


def walk(path, suffixes):
    if os.path.isfile(path):
        if path.endswith(suffixes):
            yield path
        return
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for f in sorted(files):
            if f.endswith(suffixes):
                yield os.path.join(root, f)


def syntaxes(folders):
    """-> (scope names named in the syntaxes, {base scope: word separators})"""
    known, separators = set(), {}
    for folder in folders:
        for path in walk(folder, ('.sublime-syntax',)):
            text = open(path, encoding='utf-8').read()
            for line in text.split('\n'):
                if not line.lstrip().startswith('#'):
                    known.update(SCOPE.findall(line))
            base = re.search(r'^scope:\s*([\w.+-]+)', text, re.M)
            settings = path[:-len('.sublime-syntax')] + '.sublime-settings'
            if base and os.path.exists(settings):
                value = relaxed_json(open(settings, encoding='utf-8').read()).get('word_separators')
                if value is not None:
                    separators[base[1]] = value
    return known, separators


def bad_variables(contents):
    for name in re.findall(r'\\.|\$\{?([A-Za-z_]\w*)', contents):
        if name and not VARIABLES.match(name):
            yield name


class Linter:
    def __init__(self, known, separators):
        self.known, self.separators = known, separators
        self.findings = []
        self.seen = collections.defaultdict(list)
        self.phrases = self.files = self.entries = self.snippets = 0

    def report(self, path, message):
        self.findings.append('%s: %s' % (path, message))

    def selector(self, path, text):
        """-> base scope of a selector (its first scope name), checking it."""
        try:
            names = list(scopesel.atoms(scopesel.parse(text)))
        except ValueError as e:
            self.report(path, 'scope: %s' % e)
            return ''
        if self.known:
            for name in sorted(set(names)):
                if name.split('.')[0] not in ('comment', 'string') and not any(
                        scopesel.covers(name, k) for k in self.known):
                    self.report(path, 'scope: no syntax has `%s`' % name)
        return names[0] if names else ''

    def punctuation(self, path, base, trigger, contents):
        lead = re.match(r'[^\w\s]*', trigger)[0]
        if not lead or lead == trigger:
            return
        separators = SEPARATORS
        for scope in sorted(self.separators, key=len):
            if scopesel.covers(scope, base) or scopesel.covers(base, scope):
                separators = self.separators[scope]
        if all(c in separators for c in lead):
            if contents is not None and re.sub(r'\\(.)', r'\1', contents).startswith(lead):
                self.report(path, '%s: typing `%s` and accepting inserts it twice; drop it from '
                            'contents' % (trigger, lead))
        elif '$' in lead and contents is None and not any(c in separators for c in lead):
            self.report(path, '%s: `$` belongs to the word here: without contents it inserts '
                        'nothing' % trigger)

    def completions(self, path):
        self.files += 1
        try:
            data = relaxed_json(open(path, encoding='utf-8').read())
            scope, entries = data['scope'], data['completions']
        except (ValueError, KeyError, TypeError) as e:
            self.report(path, 'does not load: %r' % e)
            return
        base = self.selector(path, scope)
        for entry in entries:
            self.entries += 1
            if isinstance(entry, str):
                entry = {'trigger': entry}
            trigger = entry.get('trigger') if isinstance(entry, dict) else None
            if not isinstance(trigger, str) or not trigger:
                self.report(path, 'entry without trigger: %r' % (entry,))
                continue
            if set(entry) - KEYS:
                self.report(path, '%s: unknown keys %s' % (trigger, ', '.join(sorted(set(entry) - KEYS))))
            kind = entry.get('kind', 'ambiguous')
            if not (kind in CATEGORIES if isinstance(kind, str) else
                    len(kind) == 3 and kind[0] in CATEGORIES and len(kind[1]) == 1):
                self.report(path, '%s: invalid kind %r' % (trigger, kind))
            details = entry.get('details', '')
            if '<' in TAG.sub('', details):
                self.report(path, '%s: details: unsupported tag or unescaped `<`' % trigger)
            contents = entry.get('contents')
            for name in bad_variables(trigger if contents is None else contents):
                # without contents, punctuation in front of the word is not inserted
                if contents is not None or not trigger.startswith('$' + name):
                    self.report(path, '%s: `$%s` is a variable, write `\\$` for a literal `$`'
                                % (trigger, name))
            self.punctuation(path, base, trigger, contents)
            self.phrases += ' ' in trigger
            name = kind if isinstance(kind, str) else kind[-1]
            self.seen[os.path.dirname(path), trigger, name].append(os.path.basename(path))

    def snippet(self, path):
        self.snippets += 1
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as e:
            self.report(path, 'does not load: %s' % e)
            return
        content, scope = root.findtext('content'), root.findtext('scope')
        if not content:
            self.report(path, 'no content')
            return
        for name in bad_variables(content):
            self.report(path, '`$%s` is a variable, write `\\$` for a literal `$`' % name)
        if scope:
            self.selector(path, scope)
        else:
            self.report(path, 'no scope: offered in every file')
        if root.findtext('tabTrigger'):
            key = os.path.dirname(path), root.findtext('tabTrigger'), scope
            self.seen[key].append(os.path.basename(path))

    def finish(self):
        for (folder, trigger, what), names in sorted(self.seen.items(), key=str):
            if len(names) > 1:
                self.report(folder, '%s: listed by %s' % (trigger, ', '.join(names)))


def main(args):
    folders, paths, limit = [], [], 50
    it = iter(args)
    for a in it:
        if a == '--syntax-dir':
            folders.append(next(it))
        elif a == '--max':
            limit = int(next(it))
        else:
            paths.append(a)
    package = paths.pop(0)
    lint = Linter(*syntaxes([package] + folders))
    for path in paths or [package]:
        for f in walk(path, ('.sublime-completions', '.sublime-snippet')):
            (lint.snippet if f.endswith('.sublime-snippet') else lint.completions)(f)
    lint.finish()
    for line in lint.findings[:limit]:
        print(line)
    if len(lint.findings) > limit:
        print('... %d more (--max)' % (len(lint.findings) - limit))
    print('%d completion files (%d entries), %d snippets: %d findings'
          % (lint.files, lint.entries, lint.snippets, len(lint.findings)))
    if lint.phrases:
        print('%d triggers of several words: accepted after a space, they repeat the words typed'
              % lint.phrases)
    if not lint.known:
        print('no syntax found: scope names not checked')
    return 1 if lint.findings else 0


if __name__ == '__main__':
    if len(sys.argv) < 2 or '-h' in sys.argv or '--help' in sys.argv:
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(main(sys.argv[1:]))
