# SPDX-License-Identifier: GPL-3.0-or-later
"""侧栏回归：用遍历次数约束复杂度，不依赖测试机速度。"""
import importlib
from types import SimpleNamespace
import unittest
from unittest import mock

from test_v096_ui_and_version import _FakeLayout, _FakeSceneClass, _ui_import_env


class _Object(dict):
    def __init__(self, kind, parent=None, obj_type='EMPTY'):
        super().__init__()
        self.type, self.mmd_type, self.parent = obj_type, kind, parent
        self.mmd_root = SimpleNamespace(is_built=False)
        self.animation_data = None
        self.data = SimpleNamespace(shape_keys=None, materials=[])
        self.name = kind

    def as_pointer(self):
        return id(self)

    @property
    def children(self):
        raise AssertionError('逐节点读取 Object.children 会反复遍历整个文件')


def _scene(objects):
    sc = _FakeSceneClass()
    sc.objects = objects
    sc.frame_start, sc.frame_end, sc.camera = 1, 100, None
    sc.render = SimpleNamespace(fps=30, fps_base=1.0)
    sc.zzz_toon = SimpleNamespace(motion_include_camera=True, physics_ncc_scale=1.5)
    return sc


class TestSidebarPerformance(unittest.TestCase):
    def test_member_reuse_ends_even_if_a_draw_raises(self):
        with _ui_import_env():
            chars = importlib.import_module('zzz_mmd_toon.core.characters')
            scene = _scene({'hidden': 'excluded'})
            ctx = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(objects={'visible': 'current'}))

            @chars.reuse_panel_members
            def panel(self, context):
                self.assertEqual(chars.scene_object(scene, 'visible'), 'current')
                self.assertEqual(chars.scene_object(scene, 'hidden'), 'excluded')
                chars.list_characters(scene)
                chars.list_characters(scene)
                raise RuntimeError('stop draw')

            with mock.patch.object(chars, '_read_characters', return_value=()) as read:
                with self.assertRaisesRegex(RuntimeError, 'stop draw'):
                    panel(self, ctx)
                self.assertEqual(read.call_count, 1)
                self.assertIsNone(chars.scene_object(scene, 'visible'))
                chars.list_characters(scene)
                self.assertEqual(read.call_count, 2)

    def test_playback_does_not_rescan_until_changed_or_stopped(self):
        with _ui_import_env():
            motion = importlib.import_module('zzz_mmd_toon.mmd.motion_60fps')
            ctx = SimpleNamespace(scene=_scene([]), screen=SimpleNamespace(is_animation_playing=True))
            with mock.patch.object(motion, '_scene_roots', return_value=[]) as scan, \
                    mock.patch.object(motion.time, 'monotonic', return_value=0) as now:
                motion.inspect_motion_status(ctx)
                now.return_value = 3
                motion.inspect_motion_status(ctx)
                self.assertEqual(scan.call_count, 1)
                ctx.scene.frame_end = 250
                self.assertEqual(motion.inspect_motion_status(ctx)['frame_end'], 250)
                self.assertEqual(scan.call_count, 2)
                ctx.screen.is_animation_playing = False
                now.return_value = 4
                motion.inspect_motion_status(ctx)
                self.assertEqual(scan.call_count, 3)

    def test_eyes_and_highlight_only_query_the_matching_part(self):
        with _ui_import_env():
            slot = importlib.import_module('zzz_mmd_toon.ui.slot_highlight')
            adapter = slot.mmd_adapter
            mat = _Object('eye')
            mat['zzz_source_slot'] = 3
            root = object()
            scene = _scene([])
            scene.zzz_toon = SimpleNamespace(row_index=0, scan_root=root,
                                            rows=[SimpleNamespace(slot=3, source_name='eye')])
            ctx = SimpleNamespace(scene=scene, view_layer=None)
            match = SimpleNamespace(data=SimpleNamespace(materials=[mat]), visible_get=lambda **kw: True)
            other = SimpleNamespace(data=SimpleNamespace(materials=[]))
            with mock.patch.object(adapter, 'selected', return_value=(None, None, root, None, [match, other])), \
                    mock.patch.object(adapter, 'original_materials', return_value=[mat]), \
                    mock.patch.object(adapter, 'material_name', return_value='eye'):
                self.assertEqual(slot._current(ctx)[3:], ([match], 0))
                self.assertEqual(slot.slot_edges(other.data, mat), set())
                scene.zzz_toon.scan_root = object()
                with self.assertRaises(RuntimeError):
                    slot._current(ctx)

    def test_draw_uses_index_and_reuses_counts_until_invalidated(self):
        with _ui_import_env():
            ui = importlib.import_module('zzz_mmd_toon.ui')
            stage = ui.panels_stage
            root = _Object('ROOT')
            arm = _Object('NONE', root, 'ARMATURE')
            group = _Object('RIGID_GRP_OBJ', root)
            joints = _Object('JOINT_GRP_OBJ', root)
            objects = [root, arm, group, joints, _Object('RIGID_BODY', group, 'MESH'),
                       _Object('RIGID_BODY', arm, 'MESH'), _Object('JOINT', joints),
                       _Object('RIGID_BODY'), _Object('NONE', arm, 'MESH')]
            ui.bpy.data.objects = objects
            scene = _scene(objects)
            ctx = SimpleNamespace(scene=scene, region=None, preferences=SimpleNamespace(
                system=SimpleNamespace(ui_scale=1)))
            panel = stage.ZZZ_PT_motion_60fps()
            adapter = stage.mmd_adapter
            with mock.patch.object(adapter, 'native', return_value=(None, lambda r: object())), \
                    mock.patch.object(adapter, 'inspect_physics_status', wraps=adapter.inspect_physics_status) as inspect:
                def draw():
                    panel.layout = _FakeLayout()
                    panel.draw(ctx)
                    return ' '.join(row[1] for row in panel.layout.sink if row[0] == 'label')

                self.assertIn('已构建 0/1 角色 · 刚体 1 ', draw())
                draw()
                self.assertEqual(inspect.call_count, 1)
                root.mmd_root.is_built = True
                stage.motion_60fps.clear_inspect_cache()
                self.assertIn('已构建 1/1 角色 · 刚体 2 ', draw())
                self.assertEqual(inspect(scene)['total_joints'], 1)
                objects.append(_Object('RIGID_BODY', group, 'MESH'))
                self.assertIn('刚体 3 ', draw())
                scene.rigidbody_world = SimpleNamespace(point_cache=SimpleNamespace(
                    is_baked=True, frame_start=2, frame_end=67))
                self.assertIn('已烘焙(2–67)', draw())
                ctx.scene = _scene([])
                self.assertIn('已构建 0/0 角色 · 刚体 0 ', draw())
                ctx.scene['zzz_characters'] = '{'
                self.assertIn('物理状态不可用', draw())

    def test_stage_cache_is_scene_local_and_resettable(self):
        with _ui_import_env():
            ui = importlib.import_module('zzz_mmd_toon.ui')
            stage = ui.panels_stage
            panel = stage.ZZZ_PT_stage()
            s1, s2 = _scene([]), _scene([])
            for sc in (s1, s2):
                sc['zzz_owner'] = 'owner'
                sc.zzz_toon = SimpleNamespace(stage_preset='NONE', framing_preset='HALF',
                    camera_lens=50, dof_enabled=False, render_preset='STILL_HD')
            with mock.patch.object(stage.lighting, 'group_for', return_value={}), \
                    mock.patch.object(stage.lighting, 'inspect_scene_lights', wraps=stage.lighting.inspect_scene_lights) as scan:
                for sc in (s1, s1, s2, s2):
                    panel.layout = _FakeLayout()
                    panel.draw(SimpleNamespace(scene=sc))
                self.assertEqual(scan.call_count, 2)
                ui._clear_caches_on_load()
                panel.draw(SimpleNamespace(scene=s2))
                self.assertEqual(scan.call_count, 3)

    def test_look_profiles_caches_slot_core_lookup(self):
        with _ui_import_env():
            appearance = importlib.import_module('zzz_mmd_toon.ui.appearance')
            appearance.clear_cache()
            owner = 'a' * 32
            core_tree = {'zzz_owner': owner}
            core = SimpleNamespace(type='GROUP', node_tree=core_tree, inputs={}, id_data=SimpleNamespace(nodes={}))
            mat_tree = SimpleNamespace(nodes={'ZZZ_Toon': core})
            mat = _Object('HairMat')
            mat.node_tree = mat_tree
            mat['preview_role'] = 'hair'
            ob = _Object('HairObj', obj_type='MESH')
            ob['zzz_owner'] = owner
            ob['zzz_source_slot'] = 2
            ob.data = SimpleNamespace(materials=[mat])
            ob.modifiers = []
            scene = _scene({'HairObj': ob})
            scene['zzz_owner'] = owner
            scene['zzz_run'] = '{"owner": "' + owner + '"}'
            scene.zzz_toon = SimpleNamespace(
                row_index=0, scan_root=None,
                rows=[SimpleNamespace(slot=2, source_name='Hair')],
                look_name='', look_categories={'material'},
            )
            appearance.bpy.data.materials = {'HairMat': mat}
            panel = appearance.ZZZ_PT_look_profiles()
            ctx = SimpleNamespace(scene=scene, view_layer=None)
            with mock.patch.object(appearance.characters, 'active_owner', return_value=owner), \
                    mock.patch.object(appearance.look_profiles, 'material_cores', return_value=[(ob, mat, core)]) as scan, \
                    mock.patch.object(appearance.queries, 'scene_compositor_tree', return_value=None):
                for _ in range(3):
                    panel.layout = _FakeLayout()
                    panel.draw(ctx)
                self.assertEqual(scan.call_count, 1)
                appearance.clear_cache()
                panel.layout = _FakeLayout()
                panel.draw(ctx)
                self.assertEqual(scan.call_count, 2)
