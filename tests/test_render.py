"""Copper colour, trimming and zoom-out of board renders: finding the drawn pixels, telling when a part is cut off at
the image edge, and the zoom/size of each try. Run: python -m unittest discover -s tests"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'plugins'))
sys.modules.setdefault('wx', types.ModuleType('wx'))        # export imports wx; these tests need none of it
import export  # noqa: E402


def alpha(rows):
    """Alpha bytes from rows such as '..#.', '#' opaque."""
    return b''.join(bytes(255 if c == '#' else 0 for c in row) for row in rows), len(rows[0]), len(rows)


class OpaqueBoxTest(unittest.TestCase):
    def test_box_of_the_drawn_pixels(self):
        self.assertEqual(export._opaque_box(*alpha(['.....',
                                                    '..#..',
                                                    '.###.',
                                                    '.....'])), (1, 1, 4, 3))

    def test_transparent_image_has_no_box(self):
        self.assertIsNone(export._opaque_box(*alpha(['...', '...'])))


class ClippedTest(unittest.TestCase):
    def test_board_with_margin_is_not_clipped(self):
        data, w, h = alpha(['....', '.##.', '....'])
        self.assertFalse(export._clipped(export._opaque_box(data, w, h), w, h))

    def test_part_touching_any_edge_is_clipped(self):
        for rows in (['.#..', '.##.', '....'],      # buzzer over the top edge
                     ['....', '.##.', '..#.'],      # bottom
                     ['....', '###.', '....'],      # left
                     ['....', '.###', '....']):     # right
            data, w, h = alpha(rows)
            self.assertTrue(export._clipped(export._opaque_box(data, w, h), w, h), rows)

    def test_empty_image_is_not_clipped(self):
        self.assertFalse(export._clipped(None, 4, 3))


class ZoomsTest(unittest.TestCase):
    def test_each_try_zooms_out_and_grows_the_image_to_keep_the_board_size(self):
        tries = list(export._zooms())
        self.assertEqual(len(tries), export.ZOOM_TRIES)
        self.assertEqual(tries[0], (1.0, export.RENDER_SIZE))
        for (zoom, size), (next_zoom, next_size) in zip(tries, tries[1:]):
            self.assertLess(next_zoom, zoom)
            for s, z in zip(next_size, export.RENDER_SIZE):
                self.assertAlmostEqual(s * next_zoom, z, delta=1)


class CopperTest(unittest.TestCase):
    """All exposed copper must render in one colour: paste hidden, bare-copper finishes left to the preset."""

    def test_bare_copper_finishes_are_left_out(self):
        for finish in ('OSP', 'HT_OSP', 'None', 'User defined'):
            text = f'(stackup\n\t\t\t(copper_finish "{finish}")\n\t\t\t(dielectric_constraints no)\n)'
            self.assertNotIn('copper_finish', export._bare_copper_finish(text), finish)

    def test_finishes_with_their_own_colour_stay(self):
        for finish in ('ENIG', 'HAL SnPb', 'HAL lead-free', 'Immersion silver'):
            text = f'(copper_finish "{finish}")'
            self.assertEqual(export._bare_copper_finish(text), text)

    def test_preset_hides_paste_and_sets_copper(self):
        preset = export._preset()
        self.assertEqual(preset['name'], export.PRESET)
        self.assertNotIn('solderpaste', preset['layers'])
        self.assertIn('copper', preset['layers'])
        self.assertEqual({c['layer']: c['color'] for c in preset['colors']},
                         {'copper': export.COPPER, 'copper_bottom': export.COPPER})


if __name__ == '__main__':
    unittest.main()
