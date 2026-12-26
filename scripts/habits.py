#!/usr/bin/env python3
"""Report the invented names Claude falls back on (Kestrel, Meridian, Dana Whitlock...). Report only: it never changes a file.

  python habits.py <path> [<path> ...]      names in the text and in file names
  python habits.py --text "a, b, c"         check a list of names before using it
  --lower            also count names in small letters (ids, slugs, file names)
  --all              also show the common words and surnames when nothing strong stands next to them
  --keep A,B         names to accept (real people, real companies, names the user chose)

A hit is a habit, not proof of who wrote something. The names are in habits.txt.
Exit code: 0 = nothing, 1 = findings, 2 = error.
"""
import argparse
import os
import re
import sys

from scan import iter_files

HERE = os.path.dirname(os.path.abspath(__file__))
FIRST = 'Lumen|Ember|Iron|Copper|Bright|Hollow|Drift|Tide|Quill|Loom|Cinder|Stone|Silver|Thorn|Salt|Dusk|Ash|Elder|Raven|Star|Solar|Volt|Tensor|Neuro|Cortex|Synth|Kiln|Lattice|Frost|Moss|Fern|Storm|Moon'
SECOND = 'forge|loom|line|kit|works|light|well|wick|mere|moor|haven|hollow|marrow|vane|fall|fox|finch|lattice|wafer|mind|mynd|deck|bloom|weave|vault|peak|field|brook|wood'
WORDS = {'moonlight', 'starlight', 'ironworks', 'stonework', 'stoneworks', 'silverlight', 'driftwood', 'starfield', 'copperfield', 'hollowell'}
SHAPES = [
    (re.compile(rf'(?=[A-Z])(?<![A-Za-z])(?:{FIRST})(?:{SECOND}|{SECOND.title()})(?![a-z])'), 'two nice words glued together'),
    (re.compile(r'\bThe (?:Drowned|Gilded|Sleeping|Crooked|Drunken|Rusty|Wandering|Weary|Laughing|Prancing) [A-Z][a-z]+\b'), 'The [participle] [thing]'),
    (re.compile(r'\b(?:Patient|Quiet|Unsent|Borrowed) (?:Meridian|Arithmetic|Lantern|Winter|Letter|Apology|Horizon|Vector)\b'), 'named like a poem'),
]


def load(path=os.path.join(HERE, 'habits.txt')):
    names = {}
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            if line.strip() and not line.startswith('#'):
                tier, name, seen = line.strip().split(' | ')
                names[name.lower()] = (tier, name, seen)
    return names


def pattern(names, lower=False):
    """Kestrel, KESTREL, KestrelLabs and kestrel_01 (lower), but not a word that only contains the name."""
    forms = {f for _, n, _ in names.values() for f in ([n, n.upper()] + ([n.lower(), n.lower().replace(' ', '-'), n.lower().replace(' ', '_')] if lower else []))}
    first = ''.join(sorted({f[0] for f in forms}))  # looked at before anything else: most letters stop here
    return re.compile('(?=[' + first + r'])(?<![^\W\d_])(?:' + '|'.join(re.escape(f) for f in sorted(forms, key=lambda f: (-len(f), f))) + r')(?![^\W\d_A-Z])')


def find(text, names, rx, keep=()):
    """[(offset, tier, name, why)], one for each place."""
    out = []
    for m in rx.finditer(text):
        tier, name, seen = names[re.sub('[-_]', ' ', m[0].lower())]
        if name.lower() not in keep:
            out.append((m.start(), tier, name, seen))
    taken = {o[0] for o in out}
    for shape, why in SHAPES:
        for m in shape.finditer(text):
            if m.start() not in taken and m[0].lower() not in WORDS and m[0].lower() not in keep:
                out.append((m.start(), 'common', m[0], why))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('paths', nargs='*')
    ap.add_argument('--text')
    ap.add_argument('--lower', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--keep', default='')
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding='utf-8', errors='backslashreplace')
    missing = [p for p in a.paths if not os.path.exists(p)]
    if missing or not (a.paths or a.text is not None):
        print('not found: ' + ', '.join(missing) if missing else 'give a path or --text', file=sys.stderr)
        return 2
    names = load()
    rx = pattern(names, a.lower)
    keep = {k.strip().lower() for k in a.keep.split(',') if k.strip()}
    hits, unread = {}, 0

    def add(text, label):
        for pos, tier, name, why in find(text, names, rx, keep):
            line = text.count('\n', 0, pos) + 1
            a0, z0 = max(text.rfind('\n', 0, pos) + 1, pos - 40), pos + 60
            hits.setdefault(name, (tier, why, []))[2].append(f'{label}:{line}: {text[a0:z0].splitlines()[0].strip()}')

    if a.text is not None:
        add(a.text, '<text>')
    own = {os.path.join(HERE, 'habits.txt'), os.path.join(HERE, 'habits.py'), os.path.join(os.path.dirname(HERE), 'tests', 'test_habits.py')}
    for fp, kind in iter_files(a.paths):
        if os.path.abspath(fp) in own:
            continue
        add(os.path.basename(fp), f'{fp} (file name)')
        if kind in ('office', 'unread'):
            unread += 1
            continue
        try:
            with open(fp, encoding='utf-8') as fh:
                add(fh.read(), fp)
        except (UnicodeDecodeError, OSError):
            unread += 1

    strong = sum(h[0] == 'strong' for h in hits.values())
    show = {n: h for n, h in hits.items() if a.all or strong >= 2 or h[0] == 'strong'}
    for n, (tier, why, places) in sorted(show.items(), key=lambda x: (x[1][0] != 'strong', -len(x[1][2]), x[0])):
        print(f'[habit] {n} x{len(places)} ({why})')
        for p in places[:5]:
            print('   ' + p)
    hidden = len(hits) - len(show)
    print(f'\n{len(show)} name(s) Claude repeats.' + (f' {hidden} common word(s) or surname(s) not shown (--all).' if hidden else '') + (f' {unread} file(s) not read.' if unread else ''))
    return 1 if show else 0


if __name__ == '__main__':
    sys.exit(main())
