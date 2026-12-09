# SPDX-License-Identifier: GPL-3.0-or-later
"""D37：游戏图集在丝袜槽 UV 区域为空、PMX 源贴图有作者自绘时，底色改用源贴图。"""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

import numpy as np
from zzz_mmd_toon.mapping import auto_mapping


def image(h, w, rgb, region=None, fill=None):
    px = np.zeros((h, w, 4), dtype=np.float32); px[..., :3] = rgb; px[..., 3] = 1.
    if region is not None:
        x0, x1, y0, y1 = region
        px[y0:y1, x0:x1, :3] = fill
    return px


class EmptyAtlasRegionTests(unittest.TestCase):
    def setUp(self):
        # Slot UVs live in the lower-right corner: u 0.8..1, v 0..0.4 (rows 0..40 of 100).
        rng = np.random.default_rng(7)
        self.uv = np.column_stack([rng.uniform(.8, .99, 400), rng.uniform(.01, .39, 400)]).astype(np.float32)

    def region(self, atlas, source):
        return auto_mapping._atlas_region_empty(auto_mapping._uv_sample(atlas, self.uv),
                                                auto_mapping._uv_sample(source, self.uv))

    def test_blank_game_region_with_painted_source_is_empty(self):
        atlas = image(100, 100, .5, region=(78, 100, 0, 42), fill=0.)
        source = image(100, 100, .5, region=(78, 100, 0, 42), fill=.12)
        result = self.region(atlas, source)
        self.assertTrue(result['empty'])
        self.assertEqual(result['atlas_black_fraction'], 1.0)
        self.assertEqual(result['schema'], 'empty-atlas-uv-region.v1')

    def test_painted_game_region_is_not_empty(self):
        atlas = image(100, 100, .5, region=(78, 100, 0, 42), fill=.08)
        source = image(100, 100, .5, region=(78, 100, 0, 42), fill=.12)
        self.assertFalse(self.region(atlas, source)['empty'])

    def test_both_black_keeps_game_binding(self):
        # Genuinely black stockings in both textures: nothing to recover from the source.
        atlas = image(100, 100, .5, region=(78, 100, 0, 42), fill=0.)
        source = image(100, 100, .5, region=(78, 100, 0, 42), fill=0.)
        self.assertFalse(self.region(atlas, source)['empty'])

    def test_too_few_corners_gives_no_evidence(self):
        atlas = image(10, 10, 0.); source = image(10, 10, .2)
        uv = self.uv[:8]
        self.assertIsNone(auto_mapping._atlas_region_empty(auto_mapping._uv_sample(atlas, uv),
                                                           auto_mapping._uv_sample(source, uv)))

    def test_uv_sample_wraps_like_repeat(self):
        px = image(4, 4, 0., region=(0, 1, 0, 1), fill=1.)
        got = auto_mapping._uv_sample(px, np.array([[1.0, 1.0], [2.0, 0.0]], dtype=np.float32))
        self.assertTrue(np.allclose(got, 1.))

    def test_partly_painted_region_below_threshold_is_not_empty(self):
        atlas = image(100, 100, .5, region=(78, 100, 0, 42), fill=0.)
        atlas[0:42, 78:89, :3] = .3   # about half of the slot region painted in the game atlas
        source = image(100, 100, .5, region=(78, 100, 0, 42), fill=.12)
        self.assertFalse(self.region(atlas, source)['empty'])


if __name__ == '__main__':
    unittest.main()