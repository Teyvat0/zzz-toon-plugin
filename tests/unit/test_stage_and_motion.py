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

    def test_light_presets_bloom_calibrated_for_linear_hdr(self):
        self.assertAlmostEqual(stage_presets.LIGHT_PRESETS['STUDIO_SOFT']['bloom_intensity'], 0.28, places=6)
        for key, preset in stage_presets.LIGHT_PRESETS.items():
            self.assertGreaterEqual(preset['bloom_intensity'], 0.20, msg=key)

    def test_scale_and_restore_nonzero_frame_start_and_preset_60fps(self):
        class PropDict(dict):
            pass

        class FakeKP:
            def __init__(self, x, y):
                self.co = [float(x), float(y)]
                self.handle_left = [float(x) - 1.0, float(y)]
                self.handle_right = [float(x) + 1.0, float(y)]
                self.handle_left_type = 'FREE'
                self.handle_right_type = 'FREE'
                self.interpolation = 'BEZIER'

        class FakeFCurve:
            def __init__(self, pts):
                self.keyframe_points = [FakeKP(x, y) for x, y in pts]

            def update(self):
                pass

        class FakeAction(PropDict):
            def __init__(self, pts):
                super().__init__()
                self.fcurves = [FakeFCurve(pts)]

            def as_pointer(self):
                return id(self)

        class FakeObj(PropDict):
            def __init__(self, otype, action=None, mmd_type=None):
                super().__init__()
                self.type = otype
                self.mmd_type = mmd_type
                self.parent = None
                self.children = []
                self.mmd_root = types.SimpleNamespace(is_built=False)
                self.animation_data = types.SimpleNamespace(action=action, nla_tracks=[])

        class FakeScene(PropDict):
            def __init__(self, objs, frame_start=100, frame_end=200, fps=60):
                super().__init__()
                self.objects = objs
                self.camera = None
                self.frame_start = frame_start
                self.frame_end = frame_end
                self.render = types.SimpleNamespace(fps=fps, fps_base=1.0)
                self.rigidbody_world = None

        act = FakeAction([(100.0, 0.0), (150.0, 1.0)])
        arm = FakeObj('ARMATURE', action=act)
        root = FakeObj('EMPTY', mmd_type='ROOT')
        arm.parent = root
        root.children.append(arm)
        scene = FakeScene([root, arm], frame_start=100, frame_end=200, fps=60)
        ctx = types.SimpleNamespace(scene=scene, active_object=root)

        # 预设已把 fps 设为 60 时，首次倍帧仍必须以 frame_start=100 为中心放大 frame_end 与关键帧
        res = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(res['status'], 'scaled_to_60fps')
        self.assertEqual(res['scaled_actions'], 1)
        self.assertEqual(res['frame_end'], 300)
        self.assertTrue(scene.get(motion_60fps.RANGE_FLAG))
        kps = act.fcurves[0].keyframe_points
        self.assertAlmostEqual(kps[0].co[0], 100.0, places=6)
        self.assertAlmostEqual(kps[1].co[0], 200.0, places=6)

        # 第一次还原恢复 100..200 与 fps=30，第二次再点还原不得把 frame_end 砍半
        r1 = motion_60fps.restore_scene_to_30fps(ctx, include_camera=False)
        self.assertEqual(r1['restored_actions'], 1)
        self.assertEqual(r1['frame_end'], 200)
        self.assertEqual(r1['fps'], 30)
        self.assertAlmostEqual(kps[1].co[0], 150.0, places=6)

        r2 = motion_60fps.restore_scene_to_30fps(ctx, include_camera=False)
        self.assertEqual(r2['restored_actions'], 0)
        self.assertEqual(r2['frame_end'], 200)


if __name__ == '__main__':
    unittest.main()
