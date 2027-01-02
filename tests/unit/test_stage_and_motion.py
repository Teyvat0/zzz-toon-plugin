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

from zzz_mmd_toon.mmd import motion_60fps  # noqa: E402
from zzz_mmd_toon.scene import stage_presets  # noqa: E402


class TestStagePresets(unittest.TestCase):
    def test_preset_catalogs_complete(self):
        self.assertEqual(set(stage_presets.STAGE_PRESET_ORDER), set(stage_presets.STAGE_PRESETS.keys()))
        self.assertEqual(len(stage_presets.STAGE_PRESETS), 6)
        self.assertIn('ZZZ_SCROLLING_BG', stage_presets.STAGE_PRESETS)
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
        self.assertAlmostEqual(stage_presets.LIGHT_PRESETS['STUDIO_SOFT']['bloom_intensity'], 0.72, places=6)
        self.assertAlmostEqual(stage_presets.LIGHT_PRESETS['STUDIO_SOFT']['bloom_threshold'], 0.58, places=6)
        for key, preset in stage_presets.LIGHT_PRESETS.items():
            self.assertGreaterEqual(preset['bloom_intensity'], 0.40, msg=key)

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
        scene['zzz_render_preset'] = 'DANCE_60FPS'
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


class TestGuiCrashGuards(unittest.TestCase):
    def test_workflow_no_redraw_timer_and_balanced_progress(self):
        src = (ROOT / 'zzz_mmd_toon' / 'workflow.py').read_text(encoding='utf-8')
        self.assertNotIn('redraw_timer', src)
        self.assertIn('_PROGRESS_ACTIVE', src)

    def test_lighting_current_handles_invalid_and_deleted_sun(self):
        from zzz_mmd_toon.scene import lighting

        class DeadSun:
            @property
            def type(self):
                raise ReferenceError('StructRNA of type Object has been removed')

        fallback = types.SimpleNamespace(
            name='Sun', type='LIGHT', data=types.SimpleNamespace(type='SUN')
        )
        deleted = types.SimpleNamespace(
            name='DeletedSun', type='LIGHT', data=types.SimpleNamespace(type='SUN')
        )
        fake_data = types.SimpleNamespace(objects={'Sun': fallback})
        orig_data = getattr(sys.modules['bpy'], 'data', None)
        sys.modules['bpy'].data = fake_data
        try:
            self.assertIs(lighting.current({lighting.KEY: DeadSun()}, fallback), fallback)
            self.assertIs(lighting.current({lighting.KEY: deleted}, fallback), fallback)
            self.assertIs(lighting.current({lighting.KEY: fallback}, fallback), fallback)
        finally:
            if orig_data is None and hasattr(sys.modules['bpy'], 'data'):
                delattr(sys.modules['bpy'], 'data')
            elif orig_data is not None:
                sys.modules['bpy'].data = orig_data

    def test_choice_items_reuses_cached_list_without_uaf_churn(self):
        import json as _json
        stub_props = types.ModuleType('bpy.props')
        for fn_name in ('StringProperty', 'BoolProperty', 'IntProperty', 'FloatProperty',
                        'FloatVectorProperty', 'EnumProperty', 'CollectionProperty', 'PointerProperty'):
            setattr(stub_props, fn_name, lambda *a, **k: None)
        bpy_mod = sys.modules['bpy']
        orig_props = getattr(bpy_mod, 'props', None)
        orig_types = bpy_mod.types
        bpy_mod.props = stub_props
        bpy_mod.types = types.SimpleNamespace(
            NodeSocket=getattr(orig_types, 'NodeSocket', object),
            AddonPreferences=type('AddonPreferences', (), {}),
            PropertyGroup=type('PropertyGroup', (), {}),
            Operator=type('Operator', (), {}),
            UIList=type('UIList', (), {}),
            Panel=type('Panel', (), {}),
            Scene=type('Scene', (), {}),
            Object=type('Object', (), {}),
        )
        saved_modules = {k: sys.modules.get(k) for k in (
            'bpy.props', 'mathutils', 'bmesh', 'bpy_extras', 'bpy_extras.object_utils',
            'zzz_mmd_toon.ui', 'zzz_mmd_toon.ui.state', 'zzz_mmd_toon.ui.live_tune',
            'zzz_mmd_toon.ui.panels_main', 'zzz_mmd_toon.ui.panels_mapping', 'zzz_mmd_toon.ui.panels_stage',
            'zzz_mmd_toon.ui.operators_main', 'zzz_mmd_toon.ui.operators_stage',
            'zzz_mmd_toon.workflow', 'zzz_mmd_toon.scene.renderer', 'zzz_mmd_toon.scene.stage',
        )}
        sys.modules['bpy.props'] = stub_props
        sys.modules.setdefault('mathutils', types.SimpleNamespace(Matrix=object, Vector=object))
        sys.modules.setdefault('bmesh', types.ModuleType('bmesh'))
        obj_utils = types.SimpleNamespace(world_to_camera_view=lambda *a, **k: (0.5, 0.5, 1.0))
        sys.modules.setdefault('bpy_extras', types.SimpleNamespace(object_utils=obj_utils))
        sys.modules.setdefault('bpy_extras.object_utils', obj_utils)
        try:
            import importlib
            for key in list(sys.modules):
                if key == 'zzz_mmd_toon.ui' or key.startswith('zzz_mmd_toon.ui.'):
                    sys.modules.pop(key, None)
            ui_mod = importlib.import_module('zzz_mmd_toon.ui')
            ev = _json.dumps({'choices': [{'stem': 'MAT_A_Body', 'same_role': True}]}, ensure_ascii=False)
            settings = types.SimpleNamespace(row_index=0, rows=[types.SimpleNamespace(evidence_json=ev)])
            ctx = types.SimpleNamespace(scene=types.SimpleNamespace(zzz_toon=settings))
            first = ui_mod._choice_items(settings, ctx)
            second = ui_mod._choice_items(settings, ctx)
            self.assertIs(first, second)
            self.assertEqual(first[0][0], 'MAT_A_Body')

            ui_src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'state.py').read_text(encoding='utf-8')
            for prop in ('rim_brightness', 'lut_strength', 'lut_exposure', 'lut_contrast', 'bloom_threshold', 'bloom_intensity'):
                self.assertIn(prop + ':', ui_src)
                self.assertIn('description=', ui_src)
        finally:
            bpy_mod.types = orig_types
            if orig_props is None and hasattr(bpy_mod, 'props'):
                delattr(bpy_mod, 'props')
            elif orig_props is not None:
                bpy_mod.props = orig_props
            for k, v in saved_modules.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


if __name__ == '__main__':
    unittest.main()
