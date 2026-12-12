# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
import numpy as np

from zzz_mmd_toon.mapping import texture_fingerprint as uv


def gradient(size):
    y, x = np.meshgrid(np.linspace(0, 1, size), np.linspace(0, 1, size), indexing='ij')
    return np.stack((x, y, (x + y) * .5, np.ones_like(x)), axis=-1)


class TextureFingerprintTests(unittest.TestCase):
    def setUp(self):
        grid = np.linspace(.20, .55, 10)
        self.points = np.array([(x, y) for y in grid for x in grid])
        self.border = np.empty((0, 2, 2))

    def test_resized_and_recolored_source_matches_visible_slot(self):
        original = gradient(128)
        source = gradient(64)
        source[:, :, :3] *= .96
        source[:, 44:, :3] = 0   # author changes a different UV island
        wrong = 1 - original
        wrong[..., 3] = 1
        for items in ([('right', original), ('wrong', wrong)], [('wrong', wrong), ('right', original)]):
            result = uv.rank(self.points, self.border, source, iter(items))
            self.assertTrue(result['accepted'], result)
            self.assertEqual(result['path'], 'right')

    def test_equal_or_single_candidate_abstains(self):
        source = gradient(64)
        for candidates in [[('a', source), ('b', source)], [('a', source)]]:
            result = uv.rank(self.points, self.border, source, iter(candidates))
            self.assertFalse(result['accepted'])

    def test_flat_or_transparent_source_produces_no_pixel_proof(self):
        flat = np.ones((64, 64, 4))
        transparent = gradient(64)
        transparent[..., 3] = 0
        for image in (flat, transparent, None):
            result = uv.rank(self.points, self.border, image,
                             iter([('a', gradient(64)), ('b', gradient(32))]))
            self.assertFalse(result['accepted'])
            self.assertEqual(result['method'], 'UV_NONE')

    def test_boundary_signal_without_source_is_suggestion_only(self):
        border = np.array([[(.49, y), (.51, y)] for y in np.linspace(.15, .85, 30)])
        image = np.ones((128, 128, 4))
        image[:, 64:, :3] = 0
        image[:, 64:, 3] = .25
        flat = np.ones_like(image)
        result = uv.rank(self.points, border, None, iter([('flat', flat), ('border', image)]))
        self.assertEqual((result['method'], result['path'], result['accepted']), ('UV_BOUNDARY', 'border', False))

