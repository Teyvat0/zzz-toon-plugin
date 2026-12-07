# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.6.0 stage_presets and motion_60fps pure-Python unit tests."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = bpy_stub

from zzz_mmd_toon import motion_60fps, stage_presets  # noqa: E402


class TestStagePresets(unittest.TestCase):
    def test_preset_catalogs_complete(self):
        self.assertEqual(set(stage_presets.STAGE_PRESET_ORDER), set(stage_presets.STAGE_PRESETS.keys()))
        self.assertEqual(len(stage_presets.STAGE_PRESETS), 5)
        self.assertEqual(set(stage_presets.ASPECT_RATIO_ORDER), {'16:9', '9:16', '4:3', '1:1'})
        self.assertEqual(stage_presets.DEFAULT_ASPECT_RATIO, '16:9')
        self.assertEqual(set(stage_presets.FRAMING_PRESET_ORDER), {'FULL', 'HALF', 'CLOSEUP', 'HERO_45'})
        self.assertEqual(set(stage_presets.LIGHT_PRESET_ORDER),
                         {'STUDIO_SOFT', 'DAYLIGHT', 'SUNSET', 'NEON_NIGHT', 'BACKLIT'})
        self.assertEqual(set(stage_presets.RENDER_PRESET_ORDER), {'PREVIEW', 'STILL_HD', 'DANCE_60FPS'})

    def test_resolution_for_aspect_keeps_even_width_and_legacy_compat(self):
        self.assertEqual(stage_presets.resolution_for_aspect(960, None), (1280, 960))
        self.assertEqual(stage_presets.resolution_for_aspect(1080, '16:9'), (1920, 1080))
        self.assertEqual(stage_presets.resolution_for_aspect(1080, '9:16'), (608, 1080))
        self.assertEqual(stage_presets.resolution_for_aspect(720, '1:1'), (720, 720))
        for h in (480, 720, 960, 1080):
            for key in stage_presets.ASPECT_RATIO_ORDER:
                w, out_h = stage_presets.resolution_for_aspect(h, key)
                self.assertEqual(out_h, h)
                self.assertEqual(w % 2, 0)

    def test_sun_angles_euler_roundtrip_all_quadrants(self):
        cases = [
            (0.0, 0.0),
            (-38.0, 34.0),
            (45.0, 60.0),
            (90.0, 20.0),
            (-120.0, 15.0),
            (152.0, 28.0),
            (-175.0, -10.0),
            (180.0, 42.0),
            (-15.0, 82.0),
        ]
        for az, el in cases:
            euler = stage_presets.sun_euler_from_angles(az, el)
            az2, el2 = stage_presets.sun_angles_from_euler(*euler)
            # Wrap +-180 symmetry check
            diff_az = abs(((az2 - az + 180.0) % 360.0) - 180.0)
            self.assertLess(diff_az, 1e-2, f'az mismatch for {(az, el)}: got {(az2, el2)}')
            self.assertLess(abs(el2 - el), 1e-2, f'el mismatch for {(az, el)}: got {(az2, el2)}')


class TestMotion60FpsMath(unittest.TestCase):
    def test_scale_and_restore_keyframes_with_handles(self):
        pts = [
            {'co': (1.0, 0.0), 'handle_left': (0.0, 0.0), 'handle_right': (2.5, 0.2), 'interpolation': 'BEZIER'},
            {'co': (16.0, 1.0), 'handle_left': (14.5, 0.8), 'handle_right': (18.0, 1.0), 'interpolation': 'BEZIER'},
        ]
        scaled, hc = motion_60fps.scale_keyframes_data(pts, 2.0, pivot=1.0, protect_hard_cuts=False)
        self.assertEqual(hc, {})
        self.assertEqual(scaled[0]['co'], (1.0, 0.0))
        self.assertEqual(scaled[0]['handle_right'], (4.0, 0.2))
        self.assertEqual(scaled[1]['co'], (31.0, 1.0))
        self.assertEqual(scaled[1]['handle_left'], (28.0, 0.8))

        restored, _ = motion_60fps.scale_keyframes_data(scaled, 0.5, pivot=1.0, protect_hard_cuts=False)
        for orig, res in zip(pts, restored):
            self.assertAlmostEqual(orig['co'][0], res['co'][0], places=6)
            self.assertAlmostEqual(orig['handle_left'][0], res['handle_left'][0], places=6)
            self.assertAlmostEqual(orig['handle_right'][0], res['handle_right'][0], places=6)

    def test_camera_hard_cut_protection(self):
        cam_pts = [
            {'co': (1.0, 0.0), 'handle_left': (0.0, 0.0), 'handle_right': (2.0, 0.0), 'interpolation': 'BEZIER'},
            {'co': (20.0, 0.0), 'handle_left': (19.0, 0.0), 'handle_right': (20.5, 0.0), 'interpolation': 'BEZIER'},
            {'co': (21.0, 5.0), 'handle_left': (20.5, 5.0), 'handle_right': (22.0, 5.0), 'interpolation': 'BEZIER'},
            {'co': (40.0, 6.0), 'handle_left': (39.0, 6.0), 'handle_right': (41.0, 6.0), 'interpolation': 'BEZIER'},
        ]
        scaled, hc = motion_60fps.scale_keyframes_data(cam_pts, 2.0, pivot=1.0, protect_hard_cuts=True)
        # Index 1 -> Index 2 was a 1-frame jump (20 -> 21, y: 0 -> 5): left keyframe forced CONSTANT
        self.assertEqual(hc, {'1': 'BEZIER'})
        self.assertEqual(scaled[1]['interpolation'], 'CONSTANT')
        self.assertEqual(scaled[1]['co'], (39.0, 0.0))
        self.assertEqual(scaled[2]['co'], (41.0, 5.0))
        self.assertEqual(scaled[0]['interpolation'], 'BEZIER')

    def test_estimate_scaled_frame_end(self):
        self.assertEqual(motion_60fps.estimate_scaled_frame_end(1, 301, 2.0), 601)
        self.assertEqual(motion_60fps.estimate_scaled_frame_end(1, 601, 0.5), 301)


if __name__ == '__main__':
    unittest.main()
