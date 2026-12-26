"""python -B -m unittest discover tests   (from the skill folder)"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
from habits import find, load, pattern  # noqa: E402

NAMES = load()


def names(text, lower=False, keep=()):
    return [h[2] for h in find(text, NAMES, pattern(NAMES, lower), keep)]


class Names(unittest.TestCase):
    def test_found(self):
        for s, n in [('O projeto Kestrel', 'Kestrel'), ('KESTREL', 'Kestrel'), ('KestrelLabs', 'Kestrel'), ('Kestrel_01', 'Kestrel'), ('"Kestrel"', 'Kestrel'), ('Ember & Oak', 'Ember & Oak'),
                     ('disse Dana Whitlock.', 'Dana Whitlock'), ('LumenForge', 'LumenForge'), ('Emberloom', 'Emberloom'), ('The Gilded Fox', 'The Gilded Fox')]:
            self.assertEqual(names(s), [n], s)

    def test_not_found(self):
        for s in ['kestrel', 'Kestrels', 'Kestrelão', 'xKestrel', 'Meridiano', 'Meridional', 'Moonlight', 'Driftwoods', 'The Broken Window', 'Silverlight', 'Stonewall', '']:
            self.assertEqual(names(s), [], s)

    def test_lower_and_keep(self):
        self.assertEqual(names('id: kestrel_01, dana-whitlock', True), ['Kestrel', 'Dana Whitlock'])
        self.assertEqual(names('Kestrel e LumenForge', keep={'kestrel', 'lumenforge'}), [])


class Cli(unittest.TestCase):
    def run_it(self, *args):
        r = subprocess.run([sys.executable, '-B', os.path.join(ROOT, 'scripts', 'habits.py'), *args], capture_output=True)
        return r.returncode, r.stdout.decode('utf-8')

    def test_common_words_need_company(self):
        code, out = self.run_it('--text', 'Fernando Haddad e o app Obsidian')
        self.assertEqual(code, 0)
        self.assertIn('2 common', out)
        self.assertEqual(self.run_it('--text', 'Fernando Haddad', '--all')[0], 1)
        self.assertIn('Haddad', self.run_it('--text', 'Haddad, Kestrel, Meridian')[1])

    def test_files_are_only_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'Kestrel ação.md')
            with open(p, 'w', encoding='utf-8', newline='') as f:
                f.write('a\r\nMeridian é a nave\r\n')
            code, out = self.run_it(d)
            self.assertEqual(code, 1)
            self.assertIn('.md:2: Meridian é a nave', out)
            self.assertIn('(file name)', out)
            with open(p, 'rb') as f:
                self.assertEqual(f.read(), 'a\r\nMeridian é a nave\r\n'.encode())
            self.assertEqual(self.run_it(os.path.join(d, 'nada'))[0], 2)


if __name__ == '__main__':
    unittest.main()
