# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests verifying v0.9.0 audit bug fixes."""
from __future__ import annotations

import json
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

from zzz_mmd_toon.core import characters, queries, ui_hooks  # noqa: E402
from zzz_mmd_toon.mapping import user_mapping  # noqa: E402
from zzz_mmd_toon.mmd import motion_60fps  # noqa: E402
from zzz_mmd_toon.scene import look_profiles  # noqa: E402


class TestAuditFixes090(unittest.TestCase):
    def test_eye_node_name_and_resolve_root_none(self):
        empty_scene = {}
        self.assertEqual(characters.eye_node_name(empty_scene), '')
        self.assertEqual(characters.eye_node_name(None), '')
        with self.assertRaises(ValueError):
            characters.resolve_root(empty_scene, None)

    def test_ui_hooks_nested_populating(self):
        ui_hooks.set_populating(False)
        ui_hooks.set_populating(True)
        ui_hooks.set_populating(True)
        self.assertTrue(ui_hooks.is_populating())
        ui_hooks.set_populating(False)
        self.assertTrue(ui_hooks.is_populating())
        ui_hooks.set_populating(False)
        self.assertFalse(ui_hooks.is_populating())

    def test_user_mapping_schema_and_draft_override_back_to_default(self):
        plan = {
            'material_names': ['Hair'],
            'rows': [{
                'slot': 0, 'name': 'Hair', 'stem': 'MAT_Hair', 'keep_original': False,
                'cull': 'ON', 'transparency': 'AUTO', 'special_surface': 'NONE',
                'choices': [{'stem': 'MAT_Hair', 'texture_overrides': {}}],
            }],
            'warnings': [], 'errors': [], 'slot_errors': [],
        }
        # Invalid schema is rejected
        user_mapping.apply_saved(plan, data={'schema': 'bad-schema', 'slots': []})
        self.assertTrue(any('不受支持' in w for w in plan['warnings']))
        # Valid draft can override shared cull='ON' back to 'AUTO'
        draft = {
            'schema': user_mapping.SCHEMA,
            'slots': [{'slot': 0, 'name': 'Hair', 'keep_original': False, 'cull': 'AUTO', 'transparency': 'AUTO'}],
        }
        user_mapping.apply_saved(plan, data=draft, source_label='角色映射草稿')
        self.assertEqual(plan['rows'][0]['cull'], 'AUTO')
        self.assertTrue(any('角色映射草稿' in w for w in plan['warnings']))

    def test_look_profiles_eye_address_bridge(self):
        legacy_vals = {('post', '', 'ZZZ_EyeThrough', 'EyeOpacity'): 0.42}
        self.assertEqual(
            look_profiles._eye_source_key(('material', 'eye', '@eye', 'EyeOpacity'), legacy_vals, {'material'}),
            ('post', '', 'ZZZ_EyeThrough', 'EyeOpacity'),
        )
        multi_vals = {('material', 'eye', '@eye', 'EyeOpacity'): 0.55}
        self.assertEqual(
            look_profiles._eye_source_key(('post', '', 'ZZZ_EyeThrough', 'EyeOpacity'), multi_vals, {'post'}),
            ('material', 'eye', '@eye', 'EyeOpacity'),
        )

    def test_queries_escape_and_output_order(self):
        mod = types.SimpleNamespace(name='ZZZ "Outline" \\ 1')
        path = queries.gn_mod_input_data_path(mod, 'Socket_2')
        self.assertIn(r'modifiers["ZZZ \"Outline\" \\ 1"]', path)

        def _prop(ident):
            return types.SimpleNamespace(identifier=ident, is_readonly=False, type='ENUM')

        img_settings = types.SimpleNamespace(
            file_format='FFMPEG',
            media_type='VIDEO',
            color_mode='RGB',
            bl_rna=types.SimpleNamespace(properties=[_prop('color_mode'), _prop('file_format'), _prop('media_type')]),
        )
        render = types.SimpleNamespace(image_settings=img_settings, ffmpeg=None)
        ordered = [name for _, name, _ in queries.render_output_settings(render)]
        self.assertLess(ordered.index('media_type'), ordered.index('file_format'))
        self.assertLess(ordered.index('file_format'), ordered.index('color_mode'))

    def test_motion_60fps_source_scene_allowed_and_incremental_second_role(self):
        class PropDict(dict):
            pass

        class FakeKP:
            def __init__(self, x, y, htype='AUTO'):
                self.co = [float(x), float(y)]
                self.handle_left = [float(x) - 1.0, float(y)]
                self.handle_right = [float(x) + 1.0, float(y)]
                self.handle_left_type = htype
                self.handle_right_type = htype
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
            def __init__(self, otype, action=None, mmd_type=None, users_scene=()):
                super().__init__()
                self.type = otype
                self.mmd_type = mmd_type
                self.parent = None
                self.children = []
                self.users_scene = tuple(users_scene)
                self.mmd_root = types.SimpleNamespace(is_built=False)
                self.animation_data = types.SimpleNamespace(action=action, nla_tracks=[])

        class FakeScene(PropDict):
            def __init__(self, objs=(), frame_start=1, frame_end=100, fps=30):
                super().__init__()
                self.objects = list(objs)
                self.camera = None
                self.frame_start = frame_start
                self.frame_end = frame_end
                self.render = types.SimpleNamespace(fps=fps, fps_base=1.0)
                self.rigidbody_world = None

        source_scene = FakeScene()
        source_scene.name = 'SourceScene'
        unrelated_scene = FakeScene()
        unrelated_scene.name = 'UnrelatedScene'
        render_scene = FakeScene()
        render_scene.name = 'RenderScene'
        render_scene['zzz_run'] = json.dumps({'owner': 'a' * 32})
        render_scene['zzz_source_scenes'] = json.dumps(['SourceScene'])
        other_render_scene = FakeScene()
        other_render_scene.name = 'OtherRenderScene'
        other_render_scene['zzz_run'] = json.dumps({'owner': 'b' * 32})

        self.assertFalse(motion_60fps._is_conflicting_scene(render_scene, source_scene))
        self.assertTrue(motion_60fps._is_conflicting_scene(render_scene, unrelated_scene))
        self.assertTrue(motion_60fps._is_conflicting_scene(render_scene, other_render_scene))
        self.assertTrue(motion_60fps._is_conflicting_scene(source_scene, FakeScene()))

        # Role 1 action scaled first
        act1 = FakeAction('Role1', [(1.0, 0.0), (51.0, 1.0)])
        arm1 = FakeObj('ARMATURE', action=act1, users_scene=(source_scene, render_scene))
        root1 = FakeObj('EMPTY', mmd_type='ROOT', users_scene=(source_scene, render_scene))
        arm1.parent = root1
        root1.children.append(arm1)
        render_scene.objects.extend([root1, arm1])
        ctx = types.SimpleNamespace(scene=render_scene, active_object=root1)

        r1 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r1['status'], 'scaled_to_60fps')
        self.assertEqual(r1['scaled_actions'], 1)
        self.assertEqual(act1.fcurves[0].keyframe_points[1].handle_left_type, 'AUTO')

        # Role 2 joins later with a new 30fps action; scaling again scales only Role 2
        act2 = FakeAction('Role2', [(1.0, 0.0), (31.0, 0.5)])
        arm2 = FakeObj('ARMATURE', action=act2, users_scene=(render_scene,))
        root2 = FakeObj('EMPTY', mmd_type='ROOT', users_scene=(render_scene,))
        arm2.parent = root2
        root2.children.append(arm2)
        render_scene.objects.extend([root2, arm2])

        r2 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r2['status'], 'scaled_to_60fps')
        self.assertEqual(r2['scaled_actions'], 1)
        self.assertEqual(r2['skipped_already_scaled'], 1)
        self.assertAlmostEqual(act1.fcurves[0].keyframe_points[1].co[0], 101.0, places=6)
        self.assertAlmostEqual(act2.fcurves[0].keyframe_points[1].co[0], 61.0, places=6)

        # Restoring restores both actions cleanly
        restored = motion_60fps.restore_scene_to_30fps(ctx, include_camera=False)
        self.assertEqual(restored['restored_actions'], 2)
        self.assertAlmostEqual(act1.fcurves[0].keyframe_points[1].co[0], 51.0, places=6)
        self.assertAlmostEqual(act2.fcurves[0].keyframe_points[1].co[0], 31.0, places=6)

    def test_motion_60fps_compressed_batch_timebase_repair_and_member_prune(self):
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
                self.mmd_root = types.SimpleNamespace(is_built=False)
                self.animation_data = types.SimpleNamespace(action=action, nla_tracks=[])

        class FakeScene(PropDict):
            def __init__(self, objs=(), frame_start=1, frame_end=100, fps=30):
                super().__init__()
                self.objects = list(objs)
                self.camera = None
                self.frame_start = frame_start
                self.frame_end = frame_end
                self.render = types.SimpleNamespace(fps=fps, fps_base=1.0)
                self.rigidbody_world = types.SimpleNamespace(
                    point_cache=types.SimpleNamespace(frame_start=frame_start, frame_end=frame_end, is_baked=False)
                )

        # 1. Encode/decode compressed batch + legacy plain JSON compatibility
        payload = {'time': [30, 1.0, 1, 100, 1, 0.0], 'actions': [{'token': 't1', 'original': [], 'scaled': 'abc'}]}
        encoded = motion_60fps._encode_batch(payload)
        self.assertTrue(encoded.startswith(motion_60fps._BATCH_ZLIB_PREFIX))
        self.assertEqual(motion_60fps._decode_batch(encoded), payload)
        self.assertEqual(motion_60fps._decode_batch(json.dumps(payload)), payload)

        # 2. Scale Role 1, then simulate MMD Tools resetting fps=30 & frame_end when importing Role 2 + Camera
        act1 = FakeAction('Role1_bone', [(1.0, 0.0), (51.0, 1.0)])
        arm1 = FakeObj('ARMATURE', action=act1)
        root1 = FakeObj('EMPTY', mmd_type='ROOT')
        arm1.parent = root1
        root1.children.append(arm1)

        scene = FakeScene([root1, arm1], frame_start=1, frame_end=51, fps=30)
        ctx = types.SimpleNamespace(scene=scene, active_object=root1)
        r1 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=True)
        self.assertEqual(r1['fps'], 60)
        self.assertEqual(r1['frame_end'], 101)
        self.assertTrue(str(scene[motion_60fps.BATCH]).startswith(motion_60fps._BATCH_ZLIB_PREFIX))

        # Import Role 2 (200 frames) & MMD Camera (250 frames): MMD Tools resets fps=30 and frame_end=250
        act2 = FakeAction('Role2_bone', [(1.0, 0.0), (201.0, 0.5)])
        arm2 = FakeObj('ARMATURE', action=act2)
        root2 = FakeObj('EMPTY', mmd_type='ROOT')
        arm2.parent = root2
        root2.children.append(arm2)
        cam_act = FakeAction('Cam_vmd', [(1.0, 0.0), (251.0, 2.0)])
        cam_root = FakeObj('EMPTY', action=cam_act, mmd_type='CAMERA')
        cam_child = FakeObj('CAMERA', parent=cam_root)
        cam_root.children.append(cam_child)
        scene.objects.extend([root2, arm2, cam_root, cam_child])
        scene.camera = cam_child
        scene.render.fps = 30
        scene.frame_end = 251

        st_before = motion_60fps.inspect_motion_status(ctx, include_camera=True)
        self.assertEqual(st_before['role_count'], 2)
        self.assertEqual(st_before['role_actions'], 2)
        self.assertEqual(st_before['camera_actions'], 1)
        self.assertTrue(st_before['timebase_mismatch'])

        r2 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=True)
        self.assertEqual(r2['status'], 'scaled_to_60fps')
        self.assertEqual(r2['scaled_actions'], 2)
        self.assertEqual(r2['fps'], 60)
        self.assertEqual(scene.render.fps, 60)
        self.assertEqual(scene.frame_end, 501)
        self.assertEqual(scene.rigidbody_world.point_cache.frame_end, 501)
        self.assertAlmostEqual(act2.fcurves[0].keyframe_points[1].co[0], 401.0, places=6)
        self.assertAlmostEqual(cam_act.fcurves[0].keyframe_points[1].co[0], 501.0, places=6)

        # 3. Replace Role 2 action with a fresh 30fps action (old action removed): batch prunes stale token and scales new action
        act2_new = FakeAction('Role2_bone_v2', [(1.0, 0.0), (151.0, 0.8)])
        arm2.animation_data.action = act2_new
        scene.render.fps = 30
        r3 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=True)
        self.assertEqual(r3['status'], 'scaled_to_60fps')
        self.assertEqual(r3['scaled_actions'], 1)
        self.assertEqual(scene.render.fps, 60)
        self.assertAlmostEqual(act2_new.fcurves[0].keyframe_points[1].co[0], 301.0, places=6)

        # 4. Restore restores all remaining live actions cleanly
        restored = motion_60fps.restore_scene_to_30fps(ctx, include_camera=True)
        self.assertEqual(restored['restored_actions'], 3)
        self.assertEqual(restored['fps'], 30)
        self.assertAlmostEqual(act1.fcurves[0].keyframe_points[1].co[0], 51.0, places=6)
        self.assertAlmostEqual(act2_new.fcurves[0].keyframe_points[1].co[0], 151.0, places=6)
        self.assertAlmostEqual(cam_act.fcurves[0].keyframe_points[1].co[0], 251.0, places=6)

    def test_motion_60fps_skips_physics_helpers_and_caches_inspect(self):
        class PropDict(dict):
            pass

        class FakeObj(PropDict):
            def __init__(self, otype, mmd_type='NONE', children=()):
                super().__init__()
                self.type = otype
                self.mmd_type = mmd_type
                self.parent = None
                self.children = list(children)
                self.data = types.SimpleNamespace(shape_keys=None, materials=())
                self.mmd_root = types.SimpleNamespace(is_built=False)
                self.animation_data = None

        rigid = FakeObj('MESH', mmd_type='RIGID_BODY')
        rigid_grp = FakeObj('EMPTY', mmd_type='RIGID_GRP_OBJ', children=[rigid])
        mesh = FakeObj('MESH', mmd_type='NONE')
        arm = FakeObj('ARMATURE', mmd_type='NONE', children=[mesh])
        root = FakeObj('EMPTY', mmd_type='ROOT', children=[arm, rigid_grp])
        scene = PropDict()
        scene.objects = [root, arm, mesh, rigid_grp, rigid]
        arms, meshes = motion_60fps._find_character_objects(scene, root)
        self.assertEqual(arms, [arm])
        self.assertEqual(meshes, [mesh])


if __name__ == '__main__':
    unittest.main()
