# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.6 UI 集成、新算子注册、热调兼容性、look_profiles 捕获恢复与版本一致性单测。"""
from __future__ import annotations

import ast
import importlib
import json
import re
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _PropDict(dict):
    def __bool__(self):
        return True


class _FakeSocket:
    def __init__(self, name='', default_value=0.0, is_linked=False):
        self.name = name
        self.default_value = default_value
        self.is_linked = is_linked


class _FakeInputs(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class _FakeNodeTree(_PropDict):
    def __init__(self, nodes=None, **props):
        super().__init__(props)
        self._nodes = {n.name: n for n in (nodes or ())}
        self.nodes = _FakeNodeCollection(self._nodes)
        self.update_calls = 0

    def update_tag(self):
        self.update_calls += 1


class _FakeNodeCollection:
    def __init__(self, mapping):
        self._mapping = mapping

    def get(self, name, default=None):
        return self._mapping.get(name, default)

    def __iter__(self):
        return iter(self._mapping.values())


class _FakeGroupNode:
    def __init__(self, name, inputs, node_tree=None):
        self.name = name
        self.type = 'GROUP'
        self.inputs = _FakeInputs(inputs)
        self.node_tree = node_tree


class _FakeViewLayer(_PropDict):
    def __init__(self, name, use=True, **props):
        super().__init__(props)
        self.name = name
        self.use = use


class _FakeLayout:
    def __init__(self, sink=None):
        self.sink = sink if sink is not None else []
        self.use_property_split = False
        self.use_property_decorate = True
        self.alert = False
        self.enabled = True
        self.scale_y = 1.0

    def _child(self):
        return _FakeLayout(self.sink)

    def box(self):
        return self._child()

    def row(self, **_kw):
        return self._child()

    def column(self, **_kw):
        return self._child()

    def grid_flow(self, **_kw):
        return self._child()

    def separator(self, **_kw):
        pass

    def label(self, text='', icon=''):
        self.sink.append(('label', text, icon))

    def prop(self, data, propname, text='', **_kw):
        self.sink.append(('prop', propname, text))

    def operator(self, bl_idname, text='', icon='', **_kw):
        op = types.SimpleNamespace(action='', name='', scale=1.0, framing='', lens=0.0, preset='', count=4)
        self.sink.append(('operator', bl_idname, text, icon, op))
        return op


class _FakeSceneClass(_PropDict):
    pass


@contextmanager
def _ui_import_env():
    """隔离注入最小 bpy stub，确保不污染其它单测模块。"""
    saved_modules = dict(sys.modules)
    orig_bpy = sys.modules.get('bpy')
    orig_bpy_attrs = {}

    def _prop_factory(kind):
        def _maker(*args, **kwargs):
            return {'__prop_kind__': kind, 'args': args, 'kwargs': kwargs}
        return _maker

    stub_props = types.ModuleType('bpy.props')
    for prop_name in (
        'StringProperty', 'BoolProperty', 'IntProperty', 'FloatProperty',
        'FloatVectorProperty', 'EnumProperty', 'CollectionProperty', 'PointerProperty',
    ):
        setattr(stub_props, prop_name, _prop_factory(prop_name))

    if orig_bpy is None:
        bpy_mod = types.ModuleType('bpy')
        sys.modules['bpy'] = bpy_mod
    else:
        bpy_mod = orig_bpy
        for attr in ('props', 'types', 'app', 'data', 'context', 'path', 'utils', 'ops'):
            if hasattr(bpy_mod, attr):
                orig_bpy_attrs[attr] = getattr(bpy_mod, attr)

    bpy_mod.props = stub_props
    bpy_mod.types = types.SimpleNamespace(
        NodeSocket=type('NodeSocket', (), {}),
        AddonPreferences=type('AddonPreferences', (), {}),
        PropertyGroup=type('PropertyGroup', (), {}),
        Operator=type('Operator', (), {}),
        UIList=type('UIList', (), {}),
        Panel=type('Panel', (), {}),
        Scene=_FakeSceneClass,
        Object=type('Object', (), {}),
    )
    bpy_mod.app = types.SimpleNamespace(
        version=(5, 3, 1),
        version_string='5.3.1',
        background=True,
        handlers=types.SimpleNamespace(
            persistent=lambda fn: fn,
            load_pre=[], load_post=[], depsgraph_update_post=[],
            frame_change_post=[], render_pre=[],
            animation_playback_pre=[], animation_playback_post=[],
        ),
    )
    bpy_mod.data = types.SimpleNamespace(scenes={}, objects={}, node_groups=[], texts=None)
    bpy_mod.context = types.SimpleNamespace(scene=None)
    bpy_mod.path = types.SimpleNamespace(abspath=lambda p: p, ensure_ext=lambda p, ext: p)

    sys.modules['bpy.props'] = stub_props
    sys.modules.setdefault('mathutils', types.SimpleNamespace(Matrix=object, Vector=object, Quaternion=object))
    sys.modules.setdefault('bmesh', types.ModuleType('bmesh'))
    obj_utils = types.SimpleNamespace(world_to_camera_view=lambda *a, **k: (0.5, 0.5, 1.0))
    sys.modules.setdefault('bpy_extras', types.SimpleNamespace(object_utils=obj_utils))
    sys.modules.setdefault('bpy_extras.object_utils', obj_utils)

    for key in list(sys.modules):
        if key == 'zzz_mmd_toon' or key.startswith('zzz_mmd_toon.'):
            sys.modules.pop(key, None)

    _MANAGED_PREFIXES = ('zzz_mmd_toon', 'bpy', 'mathutils', 'bmesh', 'bpy_extras')
    try:
        yield bpy_mod
    finally:
        for key in list(sys.modules):
            if key not in saved_modules and (key in _MANAGED_PREFIXES or any(key.startswith(p + '.') for p in _MANAGED_PREFIXES)):
                sys.modules.pop(key, None)
        for key, mod in saved_modules.items():
            if key in _MANAGED_PREFIXES or any(key.startswith(p + '.') for p in _MANAGED_PREFIXES):
                sys.modules[key] = mod
        if orig_bpy is not None:
            for attr in ('props', 'types', 'app', 'data', 'context', 'path', 'utils', 'ops'):
                if attr in orig_bpy_attrs:
                    setattr(orig_bpy, attr, orig_bpy_attrs[attr])
                elif hasattr(orig_bpy, attr):
                    delattr(orig_bpy, attr)


class TestV096VersionConsistency(unittest.TestCase):
    def test_all_version_sources_match_runtime(self):
        init_tree = ast.parse((ROOT / 'zzz_mmd_toon' / '__init__.py').read_text(encoding='utf-8'))
        bl_info = next(
            ast.literal_eval(n.value) for n in init_tree.body
            if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'bl_info' for t in n.targets)
        )
        from build_release import manifest_version
        expected = '.'.join(map(str, bl_info['version']))

        manifest = (ROOT / 'zzz_mmd_toon' / 'blender_manifest.toml').read_text(encoding='utf-8')
        m = re.search(r'^version\s*=\s*"([^"]+)"', manifest, flags=re.MULTILINE)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), manifest_version(bl_info['version']))

        for rel in ('zzz_mmd_toon/workflow.py', 'zzz_mmd_toon/workflow_helpers.py'):
            tree = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
            ver = next(
                ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'VERSION' for t in n.targets)
            )
            self.assertEqual(ver, expected, msg=rel)

        from zzz_mmd_toon.core import characters
        self.assertIn(expected, characters.SUPPORTED_RUN_VERSIONS)
        self.assertIn('0.9.7', characters._RUN_VERSIONS)
        self.assertIn('0.9.6', characters._RUN_VERSIONS)
        self.assertIn('0.9.6', characters.SUPPORTED_RUN_VERSIONS)
        self.assertIn('0.9.5', characters._RUN_VERSIONS)

        self.assertIn(expected, (ROOT / 'zzz_mmd_toon' / 'README.md').read_text(encoding='utf-8').splitlines()[0])
        self.assertIn(f'**{expected}**', (ROOT / 'README.md').read_text(encoding='utf-8'))
        self.assertIn(f'v{expected}　', (ROOT / 'docs' / 'README.en.md').read_text(encoding='utf-8'))
        self.assertIn(f'v{expected} 快速开始', (ROOT / 'docs' / '快速开始.md').read_text(encoding='utf-8'))
        self.assertTrue((ROOT / 'docs' / 'CONTRACT.md').read_text(encoding='utf-8').startswith(f'# v{expected} '))
        self.assertIn('v0.9.6', (ROOT / 'docs' / 'ROADMAP.md').read_text(encoding='utf-8'))


class TestV096UiIntegration(unittest.TestCase):
    def test_four_new_operators_registered_in_ui_classes(self):
        with _ui_import_env():
            ui_mod = importlib.import_module('zzz_mmd_toon.ui')
            ops_stage = importlib.import_module('zzz_mmd_toon.ui.operators_stage')
            expected = {
                'ZZZ_OT_merge_nla_to_actions': 'zzz_toon.merge_nla_to_actions',
                'ZZZ_OT_clean_physics': 'zzz_toon.clean_physics',
                'ZZZ_OT_bake_physics': 'zzz_toon.bake_physics',
                'ZZZ_OT_free_physics_bake': 'zzz_toon.free_physics_bake',
            }
            for cls_name, idname in expected.items():
                cls = getattr(ops_stage, cls_name)
                self.assertEqual(cls.bl_idname, idname)
                self.assertIn(cls, ui_mod.CLASSES)

    def test_new_stage_operators_execute_and_clear_inspect_cache(self):
        with _ui_import_env():
            ops_stage = importlib.import_module('zzz_mmd_toon.ui.operators_stage')

            def _make_op(cls):
                op = cls()
                reports = []
                op.report = lambda level, msg: reports.append((level, msg))
                return op, reports

            scene = _FakeSceneClass()
            scene.frame_start = 1
            scene.frame_end = 240
            scene.zzz_toon = types.SimpleNamespace(motion_include_camera=True)
            ctx = types.SimpleNamespace(scene=scene)

            with mock.patch.object(ops_stage.motion_60fps, 'clear_inspect_cache') as mock_clear:
                with mock.patch.object(
                    ops_stage.motion_60fps,
                    'merge_nla_to_actions',
                    return_value={
                        'status': 'merged', 'merged_holders': 2, 'promoted': 1, 'baked': 1,
                        'backup_path': '/tmp/ZZZ_NLA合并前_20270102.blend',
                    },
                ) as mock_merge:
                    op, reports = _make_op(ops_stage.ZZZ_OT_merge_nla_to_actions)
                    self.assertEqual(op.execute(ctx), {'FINISHED'})
                    mock_merge.assert_called_once_with(ctx, include_camera=True)
                    self.assertIn('ZZZ_NLA合并前_20270102.blend', reports[0][1])

                with mock.patch.object(
                    ops_stage.mmd_adapter,
                    'clean_scene_physics',
                    return_value={'status': 'cleaned', 'cleaned_roles': 2, 'elapsed_sec': 0.5},
                ):
                    op, reports = _make_op(ops_stage.ZZZ_OT_clean_physics)
                    self.assertEqual(op.execute(ctx), {'FINISHED'})
                    self.assertEqual(reports[0][0], {'INFO'})

                with mock.patch.object(
                    ops_stage.mmd_adapter,
                    'bake_scene_physics',
                    return_value={'status': 'baked', 'frame_start': 1, 'frame_end': 240, 'elapsed_sec': 1.2, 'is_baked': True},
                ):
                    op, reports = _make_op(ops_stage.ZZZ_OT_bake_physics)
                    self.assertEqual(op.execute(ctx), {'FINISHED'})
                    self.assertEqual(reports[0][0], {'INFO'})

                with mock.patch.object(
                    ops_stage.mmd_adapter,
                    'free_scene_physics_bake',
                    return_value={'status': 'freed', 'was_baked': True, 'is_baked': False},
                ):
                    op, reports = _make_op(ops_stage.ZZZ_OT_free_physics_bake)
                    self.assertEqual(op.execute(ctx), {'FINISHED'})
                    self.assertEqual(reports[0][0], {'INFO'})

                self.assertEqual(mock_clear.call_count, 4)

                with mock.patch.object(ops_stage.mmd_adapter, 'bake_scene_physics', side_effect=RuntimeError('boom')):
                    op, reports = _make_op(ops_stage.ZZZ_OT_bake_physics)
                    self.assertEqual(op.execute(ctx), {'CANCELLED'})
                    self.assertEqual(reports[0], ({'ERROR'}, 'boom'))

    def test_live_tune_eye_brow_sync_sleep_and_rim_chromatic_compat(self):
        with _ui_import_env():
            live_tune = importlib.import_module('zzz_mmd_toon.ui.live_tune')

            eye_node = _FakeGroupNode('ZZZ_EyeThrough', {
                'EyeOpacity': _FakeSocket('EyeOpacity', 0.30),
                'BrowOpacity': _FakeSocket('BrowOpacity', 0.20),
            })
            rim_node = _FakeGroupNode('Group', {
                'Brightness': _FakeSocket('Brightness', 1.0),
                'Width': _FakeSocket('Width', 6.0),
            })
            grade_node = _FakeGroupNode('ZZZ_ArtGrade', {
                'Chromatic': _FakeSocket('Chromatic', 0.0),
            })
            comp_tree = _FakeNodeTree([eye_node, rim_node, grade_node])

            scene = _FakeSceneClass(zzz_owner='a' * 32)
            scene.compositing_node_group = comp_tree
            scene.update_calls = 0
            scene.update_tag = lambda: setattr(scene, 'update_calls', scene.update_calls + 1)

            settings = _PropDict()
            settings.id_data = scene

            with mock.patch.object(live_tune.renderer, 'sync_eye_layer_sleep') as mock_sleep:
                live_tune._set_eye_opacity(settings, 0.0)
                self.assertEqual(eye_node.inputs['EyeOpacity'].default_value, 0.0)
                mock_sleep.assert_called_once_with(scene)
                self.assertEqual(comp_tree.update_calls, 1)
                self.assertEqual(scene.update_calls, 1)

                live_tune._set_brow_opacity(settings, 0.0)
                self.assertEqual(eye_node.inputs['BrowOpacity'].default_value, 0.0)
                self.assertEqual(mock_sleep.call_count, 2)
                self.assertEqual(comp_tree.update_calls, 2)
                self.assertEqual(scene.update_calls, 2)

            # Width / Chromatic 正常读写与范围夹紧
            self.assertAlmostEqual(live_tune._get_rim_width(settings), 6.0)
            live_tune._set_rim_width(settings, 15.0)
            self.assertAlmostEqual(rim_node.inputs['Width'].default_value, 12.0)
            live_tune._set_rim_width(settings, -2.0)
            self.assertAlmostEqual(rim_node.inputs['Width'].default_value, 0.0)

            self.assertAlmostEqual(live_tune._get_chromatic(settings), 0.0)
            live_tune._set_chromatic(settings, 0.35)
            self.assertAlmostEqual(grade_node.inputs['Chromatic'].default_value, 0.35)
            live_tune._set_chromatic(settings, 2.5)
            self.assertAlmostEqual(grade_node.inputs['Chromatic'].default_value, 1.0)

            # 旧 v0.9.5 工程缺少 Width / Chromatic 端口时不报错且返回默认值
            legacy_comp = _FakeNodeTree([
                _FakeGroupNode('Group', {'Brightness': _FakeSocket('Brightness', 1.0)}),
                _FakeGroupNode('ZZZ_ArtGrade', {'Vignette': _FakeSocket('Vignette', 0.0)}),
            ])
            scene.compositing_node_group = legacy_comp
            self.assertAlmostEqual(live_tune._get_rim_width(settings), 6.0)
            self.assertAlmostEqual(live_tune._get_chromatic(settings), 0.0)
            live_tune._set_rim_width(settings, 8.0)
            live_tune._set_chromatic(settings, 0.5)

    def test_appearance_labels_eye_action_and_look_profiles_capture_apply(self):
        with _ui_import_env():
            appearance = importlib.import_module('zzz_mmd_toon.ui.appearance')
            look_profiles = importlib.import_module('zzz_mmd_toon.scene.look_profiles')

            self.assertEqual(appearance.LABELS.get('Chromatic'), '镜头色散')
            self.assertEqual(appearance.LABELS.get('Width'), '边缘光宽度')

            # 验证 ZZZ_OT_look_action EYE 分支显式调用 sync_eye_layer_sleep
            scene = _FakeSceneClass(zzz_run='{"version":"0.9.6"}')
            scene.name = 'ZZZ_Scene'
            scene.objects = []
            scene.update_tag = mock.MagicMock()
            scene.zzz_toon = types.SimpleNamespace(eye_opacity=0.3, brow_opacity=0.2, look_name='', look_categories={'post'})
            ctx = types.SimpleNamespace(scene=scene)

            op = appearance.ZZZ_OT_look_action()
            op.action = 'EYE'
            op.name = '关闭'
            op.report = mock.MagicMock()
            with mock.patch.object(appearance.renderer, 'sync_eye_layer_sleep') as mock_sleep, \
                 mock.patch.object(appearance.look_profiles, 'material_cores', return_value=[]):
                self.assertEqual(op.execute(ctx), {'FINISHED'})
                self.assertEqual((scene.zzz_toon.eye_opacity, scene.zzz_toon.brow_opacity), (0.0, 0.0))
                mock_sleep.assert_called_once_with(scene)

            # 验证 look_profiles.capture / apply 覆盖 ZZZ_ArtGrade.Chromatic 与 Group.Width
            rim_tree = _PropDict(zzz_editable_inputs=json.dumps({
                'Brightness': {'type': 'FLOAT', 'min': 0.0, 'max': 10.0},
                'Width': {'type': 'FLOAT', 'min': 0.0, 'max': 12.0},
            }))
            grade_tree = _PropDict(zzz_editable_inputs=json.dumps({
                'Chromatic': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
                'Vignette': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
            }))
            rim_node = _FakeGroupNode('Group', {
                'Brightness': _FakeSocket('Brightness', 1.25),
                'Width': _FakeSocket('Width', 8.5),
            }, node_tree=rim_tree)
            grade_node = _FakeGroupNode('ZZZ_ArtGrade', {
                'Chromatic': _FakeSocket('Chromatic', 0.22),
                'Vignette': _FakeSocket('Vignette', 0.12),
            }, node_tree=grade_tree)
            comp_tree = _FakeNodeTree([rim_node, grade_node])

            lp_scene = _FakeSceneClass(zzz_owner='a' * 32)
            lp_scene.name = 'ZZZ_Render'
            lp_scene.objects = []
            lp_scene.compositing_node_group = comp_tree
            lp_scene.view_settings = types.SimpleNamespace()
            lp_scene.update_tag = mock.MagicMock()
            lp_scene.zzz_toon = types.SimpleNamespace(
                view_exposure=0.0,
                bl_rna=types.SimpleNamespace(properties={
                    'view_exposure': types.SimpleNamespace(hard_min=-3.0, hard_max=3.0),
                }),
            )

            with mock.patch.object(look_profiles.stage, '_current_sun', return_value=None):
                profile = look_profiles.capture(lp_scene, owner='a' * 32)
                by_addr = {tuple(item['address']): item['value'] for item in profile['values']}
                self.assertAlmostEqual(by_addr[('post', '', 'Group', 'Width')], 8.5)
                self.assertAlmostEqual(by_addr[('post', '', 'ZZZ_ArtGrade', 'Chromatic')], 0.22)

                # 改乱数值后用 look_profiles.apply 恢复
                rim_node.inputs['Width'].default_value = 2.0
                grade_node.inputs['Chromatic'].default_value = 0.0
                missing = look_profiles.apply(lp_scene, profile, categories=('post',))
                self.assertEqual(missing, [])
                self.assertAlmostEqual(rim_node.inputs['Width'].default_value, 8.5)
                self.assertAlmostEqual(grade_node.inputs['Chromatic'].default_value, 0.22)

    def test_state_and_panels_render_v096_controls(self):
        with _ui_import_env():
            state_mod = importlib.import_module('zzz_mmd_toon.ui.state')
            panels_mapping = importlib.import_module('zzz_mmd_toon.ui.panels_mapping')
            panels_stage = importlib.import_module('zzz_mmd_toon.ui.panels_stage')
            constants = importlib.import_module('zzz_mmd_toon.core.constants')

            ann = state_mod.ZZZ_Settings.__annotations__
            self.assertIn('rim_width', ann)
            self.assertIn('chromatic', ann)
            self.assertIn('fringe_viewport_fast', ann)
            self.assertEqual(ann['rim_width']['kwargs']['min'], 0.0)
            self.assertEqual(ann['rim_width']['kwargs']['max'], 12.0)
            self.assertEqual(ann['rim_width']['kwargs']['default'], 6.0)
            self.assertEqual(ann['chromatic']['kwargs']['default'], 0.0)
            self.assertEqual(ann['chromatic']['kwargs']['subtype'], 'FACTOR')
            self.assertEqual(ann['fringe_viewport_fast']['kwargs']['default'], False)
            self.assertIn('描边焊接', ann['fast_preview']['kwargs']['description'])

            # ZZZ_PT_live_tune：休眠提示 + rim_width + chromatic + fringe_viewport_fast + fast_preview 新提示
            rim_node = _FakeGroupNode('Group', {
                'Brightness': _FakeSocket('Brightness', 1.0),
                'Width': _FakeSocket('Width', 6.0),
            })
            grade_node = _FakeGroupNode('ZZZ_ArtGrade', {'Chromatic': _FakeSocket('Chromatic', 0.0)})
            bloom_node = _FakeGroupNode('ZZZ_MultiBloom', {'Enabled': _FakeSocket('Enabled', 1.0)})
            comp_tree = _FakeNodeTree([rim_node, grade_node, bloom_node])
            scene = _FakeSceneClass(zzz_owner='a' * 32)
            scene.compositing_node_group = comp_tree
            scene.objects = []
            scene.view_layers = [_FakeViewLayer('ViewLayer', use=True), _FakeViewLayer('Eye', use=False, **{constants.PAUSED_EYE_PROP: True})]
            scene.zzz_toon = types.SimpleNamespace(
                viewport_eye_preview=False, fast_preview=True, skin_smooth=False,
                lut_mode='1', bloom_mode='1',
            )
            prefs = types.SimpleNamespace(system=types.SimpleNamespace(ui_scale=1.0))
            ctx = types.SimpleNamespace(scene=scene, space_data=None, region=None, preferences=prefs)
            panel = panels_mapping.ZZZ_PT_live_tune()
            panel.layout = _FakeLayout()
            with mock.patch.object(panels_mapping.lighting, 'group_for', return_value={}), \
                 mock.patch.object(panels_mapping.live_tune, '_first_outline_scale_socket', return_value=None):
                panel.draw(ctx)
            labels = [entry[1] for entry in panel.layout.sink if entry[0] == 'label']
            props = [entry[1] for entry in panel.layout.sink if entry[0] == 'prop']
            self.assertIn('眼透层已自动休眠（渲染提速）', labels)
            self.assertIn('播放时跳过皮肤细分、光栅发影与描边焊接（F12 仍全精度）', labels)
            self.assertIn('rim_width', props)
            self.assertIn('chromatic', props)
            self.assertIn('fringe_viewport_fast', props)

            # ZZZ_PT_stage：ZZZ_SCROLLING_BG 显示底色与点缀色，不显示 stage_shadow_strength
            stage_scene = _FakeSceneClass(zzz_owner='')
            stage_scene.objects = []
            stage_scene.zzz_toon = types.SimpleNamespace(
                stage_preset='ZZZ_SCROLLING_BG', render_preset='STILL_HD', video_format='MP4',
            )
            stage_panel = panels_stage.ZZZ_PT_stage()
            stage_panel.layout = _FakeLayout()
            with mock.patch.object(panels_stage.lighting, 'group_for', return_value=None):
                stage_panel.draw(types.SimpleNamespace(scene=stage_scene, region=None, preferences=prefs))
            stage_props = [(entry[1], entry[2]) for entry in stage_panel.layout.sink if entry[0] == 'prop']
            self.assertIn(('stage_color', '底色'), stage_props)
            self.assertIn(('stage_accent_color', '点缀色'), stage_props)
            self.assertNotIn('stage_shadow_strength', [p for p, _ in stage_props])

            # ZZZ_PT_motion_60fps：NLA 按钮 + 最多 3 条特殊舞蹈骨提示 + 物理闭环 4 按钮
            motion_scene = _FakeSceneClass()
            motion_scene.objects = []
            motion_scene.zzz_toon = types.SimpleNamespace(motion_include_camera=True, physics_ncc_scale=1.5)
            motion_panel = panels_stage.ZZZ_PT_motion_60fps()
            motion_panel.layout = _FakeLayout()
            fake_info = {
                'fps': 30, 'frame_start': 1, 'frame_end': 100,
                'total_actions': 1, 'scaled_actions': 0, 'unscaled_actions': 1,
                'role_count': 1, 'role_actions': 1, 'camera_actions': 0,
                'has_nla': True, 'physics_baked': False, 'physics_built': False,
                'has_batch': False, 'timebase_mismatch': False,
                'special_bone_warnings': ['骨警告1', '骨警告2', '骨警告3', '骨警告4', '骨警告5'],
            }
            fake_pstat = {
                'roles': 1, 'built_roles': 1, 'total_rigids': 120, 'total_joints': 80,
                'is_baked': True, 'cache_start': 1, 'cache_end': 100, 'world_enabled': True,
            }
            with mock.patch.object(panels_stage.motion_60fps, 'inspect_motion_status', return_value=fake_info), \
                 mock.patch.object(panels_stage.mmd_adapter, 'inspect_physics_status', return_value=fake_pstat):
                motion_panel.draw(types.SimpleNamespace(scene=motion_scene, region=None, preferences=prefs))
            ops_drawn = [entry[1] for entry in motion_panel.layout.sink if entry[0] == 'operator']
            lbls_drawn = [entry[1] for entry in motion_panel.layout.sink if entry[0] == 'label']
            self.assertIn('zzz_toon.merge_nla_to_actions', ops_drawn)
            self.assertIn('zzz_toon.clean_physics', ops_drawn)
            self.assertIn('zzz_toon.fast_build_physics', ops_drawn)
            self.assertIn('zzz_toon.bake_physics', ops_drawn)
            self.assertIn('zzz_toon.free_physics_bake', ops_drawn)
            self.assertTrue(any('骨警告1' in s for s in lbls_drawn))
            self.assertTrue(any('骨警告3' in s for s in lbls_drawn))
            self.assertFalse(any('骨警告4' in s for s in lbls_drawn))


if __name__ == '__main__':
    unittest.main()
