"""The remembered choices: project file first, then the user's, then the defaults; values that do not fit
fall back to the default one by one. Run: python -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'plugins'))
import options  # noqa: E402

CHOSEN = {'parts': ['back', 'front'], 'style': 'shaded', 'other_side': True, 'default_colors': True}


class OptionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = os.path.join(self.tmp.name, 'img')      # not created yet, as before a first export
        self.user = os.path.join(self.tmp.name, 'user')
        os.makedirs(self.user)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, folder, text):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, options.FILE), 'w', encoding='utf-8') as f:
            f.write(text)

    def test_nothing_saved_gives_the_defaults(self):
        self.assertEqual(options.load([self.project, self.user]), options.DEFAULTS)

    def test_saved_choices_come_back_in_both_places(self):
        options.save([self.project, self.user], CHOSEN)
        expected = dict(CHOSEN, parts=['front', 'back'])            # in the window's order
        self.assertEqual(options.load([self.project]), expected)
        self.assertEqual(options.load([self.user]), expected)
        with open(os.path.join(self.project, options.FILE), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['version'], options.VERSION)

    def test_the_project_file_wins_over_the_user_file(self):
        options.save([self.user], CHOSEN)
        options.save([self.project], {'style': 'basic'})
        self.assertEqual(options.load([self.project, self.user])['style'], 'basic')

    def test_a_project_without_a_file_starts_from_the_user_file(self):
        options.save([self.user], CHOSEN)
        self.assertEqual(options.load([self.project, self.user])['style'], 'shaded')

    def test_values_that_do_not_fit_are_the_defaults(self):
        self.write(self.project, json.dumps({'parts': ['back', 'gerbers'], 'style': 'raytraced',
                                             'other_side': 'yes', 'default_colors': True, 'version': 99}))
        self.assertEqual(options.load([self.project]),
                         dict(options.DEFAULTS, parts=['back'], default_colors=True))

    def test_no_known_image_gives_all_images(self):
        for parts in ([], ['gerbers'], 'front', [1]):
            self.assertEqual(options.clean({'parts': parts})['parts'], list(options.PARTS))

    def test_a_broken_project_file_is_skipped(self):
        options.save([self.user], CHOSEN)
        for text in ('{not json', '[1, 2]', ''):
            self.write(self.project, text)
            self.assertEqual(options.load([self.project, self.user])['style'], 'shaded')

    def test_a_folder_that_cannot_be_written_is_skipped(self):
        blocked = os.path.join(self.tmp.name, 'file')
        open(blocked, 'w').close()                                  # a file where the folder should be
        options.save([blocked, self.user, None], CHOSEN)
        self.assertEqual(options.load([self.user])['style'], 'shaded')

    def test_defaults_are_not_changed_by_a_caller(self):
        options.load([])['parts'].append('x')
        self.assertEqual(options.DEFAULTS['parts'], list(options.PARTS))


if __name__ == '__main__':
    unittest.main()
