# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests verifying v0.9.1 audit fixes across Batch 1-3."""
from __future__ import annotations

import json
import sys
import tempfile
import time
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
    bpy_stub.types = types.SimpleNamespace(
        NodeSocket=type('NodeSocket', (), {}),
        Operator=type('Operator', (), {}),
        Panel=type('Panel', (), {}),
        PropertyGroup=type('PropertyGroup', (), {}),
        AddonPreferences=type('AddonPreferences', (), {}),
        UIList=type('UIList', (), {}),
    )
    sys.modules['bpy'] = bpy_stub
for _mod in ('bmesh', 'mathutils', 'bpy_extras', 'bpy_extras.object_utils'):
    if _mod not in sys.modules:
        m = types.ModuleType(_mod)
        if _mod == 'mathutils':
            m.Matrix = object
            m.Vector = object
            m.Quaternion = object
        elif _mod == 'bpy_extras.object_utils':
            m.world_to_camera_view = lambda *a, **k: None
        sys.modules[_mod] = m


class TestBatch1Contracts(unittest.TestCase):
    def test_live_outline_scale_sockets_rejects_empty_owner(self):
        from zzz_mmd_toon.ui import live_tune

        class FakeMod:
            type = 'NODES'
            node_group = types.SimpleNamespace(
                get=lambda k, d=None: None,
                interface=types.SimpleNamespace(items_tree=[]),
            )

        class FakeObj(dict):
            type = 'MESH'
            modifiers = [FakeMod()]

        class FakeScene(dict):
            objects = [FakeObj()]

        scene = FakeScene()
        self.assertEqual(live_tune._outline_scale_sockets(scene, None), [])
        self.assertEqual(live_tune._outline_scale_sockets(scene, ''), [])

    def test_workflow_batch1_invariants_present(self):
        src = (ROOT / 'zzz_mmd_toon' / 'workflow_members.py').read_text(encoding='utf-8')
        # P1-02: upgrade & join backfill container without touching zzz_run
        self.assertIn('renderer.ensure_member_container(', src)
        # P1-05: rejoin validates before commit_members and rolls back on error
        rejoin_src = src[src.index('def rejoin_character('):src.index('def build_physics(')]
        self.assertLess(rejoin_src.index('_validate_member(context, root, data)'),
                        rejoin_src.index('characters.commit_members('))
        # P1-07: exception handler resets both building and built_saved
        phys_src = src[src.index('def build_scene_physics('):]
        self.assertIn("{'building', 'built_saved'}", phys_src)
        self.assertIn('if not world.enabled:', phys_src)
        # P1-08: supports skipping members without rigid bodies/joints
        self.assertIn('skipped_no_physics', phys_src)

    def test_operators_main_batch1_rejoin_and_checkpoint_order(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'operators_main.py').read_text(encoding='utf-8')
        self.assertIn("bl_idname = 'zzz_toon.rejoin_member'", src)
        self.assertIn("scene.get('zzz_checkpoint', '') or member.root.get('zzz_checkpoint', '')", src)

    def test_panels_main_exposes_detached_rejoin(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'panels_main.py').read_text(encoding='utf-8')
        self.assertIn('def _detached_roots(', src)
        self.assertIn("'zzz_toon.rejoin_member'", src)

    def test_ui_init_registers_rejoin_operator(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / '__init__.py').read_text(encoding='utf-8')
        self.assertIn('operators_main.ZZZ_OT_rejoin_member', src)


class TestBatch2And3Fixes(unittest.TestCase):
    def test_p1_14_baked_camera_curve_not_turned_constant(self):
        from zzz_mmd_toon.mmd import motion_60fps

        # Smooth per-frame baked camera curve (frames 1..10): must NOT be flagged as hard cuts
        baked = [
            {'co': (float(f), float(f) * 0.15), 'handle_left': (f - 0.3, f * 0.15),
             'handle_right': (f + 0.3, f * 0.15), 'interpolation': 'BEZIER'}
            for f in range(1, 11)
        ]
        scaled, hc = motion_60fps.scale_keyframes_data(baked, 2.0, pivot=1.0, protect_hard_cuts=True)
        self.assertEqual(hc, {})
        self.assertTrue(all(pt['interpolation'] == 'BEZIER' for pt in scaled))

    def test_p1_12_and_p2_07_incremental_longer_vmd_and_point_cache_restore(self):
        from zzz_mmd_toon.mmd import motion_60fps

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
            def __init__(self, name, pts):
                super().__init__()
                self.name = name
                self.fcurves = [FakeFCurve(pts)]

            def as_pointer(self):
                return id(self)

        class FakeObj(PropDict):
            def __init__(self, otype, action=None, mmd_type=None, parent=None):
                super().__init__()
                self.type = otype
                self.mmd_type = mmd_type
                self.parent = parent
                self.children = []
                self.data = None
                self.constraints = []
                self.mmd_root = types.SimpleNamespace(is_built=False)
                self.animation_data = types.SimpleNamespace(action=action, nla_tracks=[])

        class FakeScene(PropDict):
            def __init__(self, objs, frame_start=1, frame_end=100, fps=30, pc_start=5, pc_end=90):
                super().__init__()
                self.objects = list(objs)
                self.camera = None
                self.frame_start = frame_start
                self.frame_end = frame_end
                self.render = types.SimpleNamespace(fps=fps, fps_base=1.0)
                self.rigidbody_world = types.SimpleNamespace(
                    point_cache=types.SimpleNamespace(frame_start=pc_start, frame_end=pc_end, is_baked=False)
                )

        act1 = FakeAction('A1', [(1.0, 0.0), (100.0, 1.0)])
        arm1 = FakeObj('ARMATURE', action=act1)
        root1 = FakeObj('EMPTY', mmd_type='ROOT')
        arm1.parent = root1
        root1.children.append(arm1)
        scene = FakeScene([root1, arm1], frame_start=1, frame_end=100, fps=30, pc_start=5, pc_end=90)
        ctx = types.SimpleNamespace(scene=scene, active_object=root1)

        r1 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r1['status'], 'scaled_to_60fps')
        self.assertEqual(scene.frame_end, 199)

        # Add Role 2 with longer 30fps VMD (301 frames)
        act2 = FakeAction('A2', [(1.0, 0.0), (301.0, 2.0)])
        arm2 = FakeObj('ARMATURE', action=act2)
        root2 = FakeObj('EMPTY', mmd_type='ROOT')
        arm2.parent = root2
        root2.children.append(arm2)
        scene.objects.extend([root2, arm2])
        scene.render.fps = 30
        scene.frame_end = 301

        r2 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r2['status'], 'scaled_to_60fps')
        self.assertEqual(scene.frame_end, 601)

        # Restore 30fps must NOT truncate frame_end back to 100, and must preserve cache start=5!
        restored = motion_60fps.restore_scene_to_30fps(ctx, include_camera=False)
        self.assertEqual(restored['status'], 'restored_to_30fps')
        self.assertGreaterEqual(scene.frame_end, 301)
        self.assertEqual(scene.rigidbody_world.point_cache.frame_start, 5)
        self.assertGreaterEqual(scene.rigidbody_world.point_cache.frame_end, 301)

    def test_p1_17_zero_energy_shadow_sun_does_not_zero_new_main_sun_diffuse(self):
        from zzz_mmd_toon.scene import light_rig

        class FakeObj(dict):
            def __init__(self, otype, *, role=None, diffuse=1.0, energy=1.0, hide_render=False):
                super().__init__()
                self.type = otype
                self.hide_render = hide_render
                self.rotation_euler = (0.0, 0.0, 0.0)
                self.data = types.SimpleNamespace(diffuse_factor=diffuse, energy=energy)
                self.constraints = types.SimpleNamespace(get=lambda n: None, new=lambda t: types.SimpleNamespace(name='', target=None))
                if role:
                    self['zzz_stage_role'] = role

        old_sun = FakeObj('LIGHT', diffuse=1.0)
        new_sun = FakeObj('LIGHT', diffuse=1.0)
        disabled_shadow = FakeObj('LIGHT', role='shadow_sun', energy=0.0, hide_render=True)
        scene = types.SimpleNamespace(objects=[old_sun, new_sun, disabled_shadow])
        light_rig.sync_shadow_sun_target(scene, new_sun, previous_sun=old_sun)
        self.assertAlmostEqual(new_sun.data.diffuse_factor, 1.0)
        self.assertNotIn('zzz_prev_diffuse_factor', new_sun)

    def test_p2_03_look_profiles_eye_bridge_with_owner_suffix_and_material_category(self):
        from zzz_mmd_toon.scene import look_profiles

        owner_b_vals = {('post', '', 'ZZZ_EyeThrough_' + 'b' * 32, 'EyeOpacity'): 0.44}
        self.assertEqual(
            look_profiles._eye_source_key(('material', 'eye', '@eye', 'EyeOpacity'), owner_b_vals, {'material'}),
            ('post', '', 'ZZZ_EyeThrough_' + 'b' * 32, 'EyeOpacity'),
        )
        multi_vals = {('material', 'eye', '@eye', 'EyeOpacity'): 0.66}
        self.assertEqual(
            look_profiles._eye_source_key(('post', '', 'ZZZ_EyeThrough_' + 'b' * 32, 'EyeOpacity'), multi_vals, {'material'}),
            ('material', 'eye', '@eye', 'EyeOpacity'),
        )

    def test_p2_09_camera_data_nla_yield(self):
        from zzz_mmd_toon.scene import stage

        cam_data = types.SimpleNamespace(
            lens=50.0,
            animation_data=types.SimpleNamespace(action=None, nla_tracks=[object()]),
            update_tag=lambda: None,
        )
        cam = types.SimpleNamespace(type='CAMERA', parent=None, animation_data=None, data=cam_data)
        self.assertTrue(stage._has_camera_animation(cam))
        scene = {'zzz_owner': 'a' * 32}
        ns_scene = types.SimpleNamespace(camera=cam, get=scene.get, __contains__=scene.__contains__)
        # Yield enabled -> lens stays 50.0
        self.assertAlmostEqual(stage.apply_camera_lens(ns_scene, 85.0, vmd_camera_yield=True), 50.0)
        self.assertAlmostEqual(cam_data.lens, 50.0)

    def test_p2_12_update_check_worker_exception_does_not_stick_checking(self):
        from zzz_mmd_toon.core import update_check

        def boom(*_args, **_kwargs):
            raise RuntimeError('simulated IncompleteRead')

        update_check.reset()
        orig_allow = update_check._allow_online
        update_check._allow_online = lambda: True
        try:
            started = update_check.start_check(manual=True, fetcher=boom)
            self.assertTrue(started)
            for _ in range(50):
                if update_check.get_state()['status'] != 'checking':
                    break
                time.sleep(0.02)
            st = update_check.get_state()
            self.assertEqual(st['status'], 'error')
            self.assertIn('IncompleteRead', st['message'])
        finally:
            update_check._allow_online = orig_allow
            update_check.reset()

    def test_p2_13_dependencies_parts_key_tracks_hide_render(self):
        from zzz_mmd_toon.core import dependencies

        ob = types.SimpleNamespace(
            as_pointer=lambda: 12345,
            hide_render=False,
            data=types.SimpleNamespace(materials=[]),
        )
        k1 = dependencies._parts_key({0: ob})
        ob.hide_render = True
        k2 = dependencies._parts_key({0: ob})
        self.assertNotEqual(k1, k2)

    def test_p2_15_transaction_restore_rejects_invalid_save_marker(self):
        from zzz_mmd_toon.core import transaction

        bpy_mod = sys.modules['bpy']
        orig_path = getattr(bpy_mod, 'path', None)
        bpy_mod.path = types.SimpleNamespace(abspath=lambda p: p)
        try:
            with tempfile.TemporaryDirectory() as td:
                blend = Path(td) / 'cp.blend'
                blend.write_bytes(b'BLENDER')
                marker = Path(td) / 'cp.blend.INVALID_SAVE.json'
                marker.write_text('{"invalid": true}', encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, 'INVALID_SAVE'):
                    transaction.restore(str(blend))
        finally:
            if orig_path is None:
                delattr(bpy_mod, 'path')
            else:
                bpy_mod.path = orig_path


if __name__ == '__main__':
    unittest.main()
