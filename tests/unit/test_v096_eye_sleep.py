# SPDX-License-Identifier: GPL-3.0-or-later
"""单元测试：关眼透自动休眠眼部视图层与校验精确放行。"""
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.__path__ = []
    bpy_stub.types = types.SimpleNamespace(
        NodeSocket=type('NodeSocket', (), {}),
        Operator=type('Operator', (), {}),
        Panel=type('Panel', (), {}),
        PropertyGroup=type('PropertyGroup', (), {}),
        AddonPreferences=type('AddonPreferences', (), {}),
        UIList=type('UIList', (), {}),
        Object=type('Object', (), {}),
        Scene=type('Scene', (), {}),
        Material=type('Material', (), {}),
        Image=type('Image', (), {}),
    )
    props_mod = types.ModuleType('bpy.props')
    for _pname in (
        'PointerProperty', 'BoolProperty', 'IntProperty', 'FloatProperty',
        'StringProperty', 'EnumProperty', 'FloatVectorProperty', 'CollectionProperty',
    ):
        setattr(props_mod, _pname, lambda **_k: None)
    bpy_stub.props = props_mod
    bpy_stub.app = types.SimpleNamespace(
        handlers=types.SimpleNamespace(persistent=lambda fn: fn),
        background=True,
        online_access=True,
    )
    sys.modules['bpy'] = bpy_stub
    sys.modules['bpy.props'] = props_mod
if 'mathutils' not in sys.modules:
    mathutils_stub = types.ModuleType('mathutils')
    mathutils_stub.Matrix = object
    mathutils_stub.Vector = object
    mathutils_stub.Quaternion = object
    sys.modules['mathutils'] = mathutils_stub
if 'bpy_extras' not in sys.modules:
    bpy_extras_stub = types.ModuleType('bpy_extras')
    bpy_extras_stub.__path__ = []
    sys.modules['bpy_extras'] = bpy_extras_stub
if 'bpy_extras.object_utils' not in sys.modules:
    obj_utils_stub = types.ModuleType('bpy_extras.object_utils')
    obj_utils_stub.world_to_camera_view = lambda *a, **k: None
    sys.modules['bpy_extras.object_utils'] = obj_utils_stub

from zzz_mmd_toon.core import characters, validation
from zzz_mmd_toon.core.constants import EYE_SLEEP_EPSILON, PAUSED_EYE_PROP
from zzz_mmd_toon.scene import renderer


class _FakeSocket:
    def __init__(self, name, default_value=0.0, is_linked=False):
        self.name = name
        self.default_value = default_value
        self.is_linked = is_linked
        self.links = []


class _FakeLink:
    def __init__(self, from_node, to_node, from_socket=None, to_socket=None):
        self.from_node = from_node
        self.to_node = to_node
        self.from_socket = from_socket
        self.to_socket = to_socket


class _FakeNode:
    def __init__(self, name, node_type, *, scene=None, layer=None, inputs=None, outputs=None):
        self.name = name
        self.type = node_type
        self.scene = scene
        self.layer = layer
        self.inputs = inputs if inputs is not None else {}
        self.outputs = outputs if outputs is not None else []


class _FakeTree(dict):
    def __init__(self, nodes=(), links=(), role='ZZZ_Compositor'):
        super().__init__()
        if role is not None:
            self['zzz_role'] = role
        self.nodes = list(nodes)
        self.links = list(links)


class _FakeLayerCollection:
    def __init__(self, children=()):
        self.children = list(children)


class _FakeViewLayer(dict):
    def __init__(self, name, *, use=True, use_pass_z=True):
        super().__init__()
        self.name = name
        self.use = use
        self.use_pass_z = use_pass_z
        self.layer_collection = _FakeLayerCollection()


class _FakeViewLayers(dict):
    def __iter__(self):
        return iter(self.values())


class _FakeObjects(list):
    def get(self, name):
        return next((obj for obj in self if obj.name == name), None)


class _FakeRoot(dict):
    mmd_type = 'ROOT'
    type = 'EMPTY'

    def __init__(self, name, owner, eye_layer):
        super().__init__(
            zzz_run=json.dumps({'version': '0.9.5', 'owner': owner, 'eye_layer': eye_layer}),
            zzz_phase='configured_saved',
        )
        self.name = name

    def as_pointer(self):
        return id(self)

    __eq__ = object.__eq__


class _FakeScene(dict):
    def __init__(self, *, view_layers=(), comp_tree=None, file_format='PNG', use_compositing=True, objects=()):
        super().__init__()
        self.view_layers = _FakeViewLayers({vl.name: vl for vl in view_layers})
        self.compositing_node_group = comp_tree
        self.use_nodes = False
        self.node_tree = None
        self.render = types.SimpleNamespace(
            use_compositing=use_compositing,
            image_settings=types.SimpleNamespace(file_format=file_format),
        )
        self.objects = _FakeObjects(objects)


def _make_eye_group(name, eye_opacity=0.0, brow_opacity=0.0, *, eye_linked=False, brow_linked=False):
    return _FakeNode(
        name,
        'GROUP',
        inputs={
            'EyeOpacity': _FakeSocket('EyeOpacity', eye_opacity, eye_linked),
            'BrowOpacity': _FakeSocket('BrowOpacity', brow_opacity, brow_linked),
        },
    )


def _make_comp_output(linked=True):
    return _FakeNode('Composite', 'COMPOSITE', inputs=[_FakeSocket('Image', is_linked=linked)])


class EyeSleepTest(unittest.TestCase):
    def test_single_player_sleep_and_resume(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye')
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree)
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        tree.links.extend([
            _FakeLink(rl_eye, eye_group),
            _FakeLink(rl_eye, eye_group),
            _FakeLink(rl_main, comp_out),
        ])

        self.assertIs(renderer.PAUSED_EYE_PROP, PAUSED_EYE_PROP)

        # 归零：休眠 Eye 层并记录标记
        res = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res, {'paused': ['Eye'], 'resumed': []})
        self.assertFalse(eye_vl.use)
        self.assertTrue(eye_vl.get(PAUSED_EYE_PROP))
        self.assertTrue(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        # _check_render_compositor 精确放行受管休眠态
        validation._check_render_compositor(scene, None)

        # 幂等：再次同步不重复记入 paused
        res_again = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res_again, {'paused': [], 'resumed': []})
        self.assertFalse(eye_vl.use)

        # 恢复 EyeOpacity > epsilon：自动唤醒并清除标记
        eye_group.inputs['EyeOpacity'].default_value = EYE_SLEEP_EPSILON * 5
        res_wake = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res_wake, {'paused': [], 'resumed': ['Eye']})
        self.assertTrue(eye_vl.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_vl)
        validation._check_render_compositor(scene, None)

    def test_multi_player_independent_sleep_and_resume(self):
        owner_a = 'a' * 32
        owner_b = 'b' * 32
        root_a = _FakeRoot('Role A', owner_a, 'Eye')
        root_b = _FakeRoot('Role B', owner_b, f'ZZZ_Eye_{owner_b}')
        main_vl = _FakeViewLayer('ViewLayer')
        eye_a = _FakeViewLayer('Eye')
        eye_b = _FakeViewLayer(f'ZZZ_Eye_{owner_b}')
        grp_a = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        grp_b = _make_eye_group(f'ZZZ_EyeThrough_{owner_b}', 0.3, 0.0)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, grp_a, grp_b])
        scene = _FakeScene(
            view_layers=[main_vl, eye_a, eye_b],
            comp_tree=tree,
            objects=[root_a, root_b],
        )
        scene['zzz_owner'] = owner_a
        characters.commit_members(scene, [
            characters.Character(owner_a, root_a, owner_a, 1),
            characters.Character(owner_b, root_b, owner_b, 1),
        ])
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_a = _FakeNode('RL_A', 'R_LAYERS', scene=scene, layer='Eye')
        rl_b = _FakeNode('RL_B', 'R_LAYERS', scene=scene, layer=f'ZZZ_Eye_{owner_b}')
        tree.nodes.extend([rl_main, rl_a, rl_b])
        tree.links.extend([
            _FakeLink(rl_a, grp_a),
            _FakeLink(rl_b, grp_b),
            _FakeLink(rl_main, comp_out),
        ])

        # 仅 A 满足休眠，B 保持启用
        res = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res, {'paused': ['Eye'], 'resumed': []})
        self.assertFalse(eye_a.use)
        self.assertTrue(eye_a.get(PAUSED_EYE_PROP))
        self.assertTrue(eye_b.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_b)
        validation._check_render_compositor(scene, None)

        # B 也归零，A 恢复
        grp_a.inputs['BrowOpacity'].default_value = 0.2
        grp_b.inputs['EyeOpacity'].default_value = 0.0
        res2 = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res2, {'paused': [f'ZZZ_Eye_{owner_b}'], 'resumed': ['Eye']})
        self.assertTrue(eye_a.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_a)
        self.assertFalse(eye_b.use)
        self.assertTrue(eye_b.get(PAUSED_EYE_PROP))
        validation._check_render_compositor(scene, None)

    def test_multilayer_exr_refuses_sleep_and_wakes_sleeping_layer(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye')
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree, file_format='PNG')
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        tree.links.extend([_FakeLink(rl_eye, eye_group), _FakeLink(rl_main, comp_out)])

        # 先在 PNG 下休眠
        renderer.sync_eye_layer_sleep(scene)
        self.assertFalse(eye_vl.use)

        # 切换到多层 EXR：校验不允许放行休眠态，同步必须自动唤醒
        scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)

        res = renderer.sync_eye_layer_sleep(scene)
        self.assertEqual(res, {'paused': [], 'resumed': ['Eye']})
        self.assertTrue(eye_vl.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_vl)

        # 多层 EXR 下再次同步不得休眠
        self.assertEqual(renderer.sync_eye_layer_sleep(scene), {'paused': [], 'resumed': []})
        self.assertTrue(eye_vl.use)

    def test_custom_external_consumer_refuses_sleep_and_blocks_validation(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye')
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        external = _FakeNode('CustomViewer', 'VIEWER')
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group, external])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree)
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        ext_link = _FakeLink(rl_eye, external)
        tree.links.extend([_FakeLink(rl_eye, eye_group), ext_link, _FakeLink(rl_main, comp_out)])

        # 有外部消费节点：不得休眠
        self.assertEqual(renderer.sync_eye_layer_sleep(scene), {'paused': [], 'resumed': []})
        self.assertTrue(eye_vl.use)

        # 伪造休眠态标记时，校验仍必须拦截
        eye_vl.use = False
        eye_vl[PAUSED_EYE_PROP] = True
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)

        # 同步时应主动唤醒
        self.assertEqual(renderer.sync_eye_layer_sleep(scene), {'paused': [], 'resumed': ['Eye']})
        self.assertTrue(eye_vl.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_vl)

    def test_never_force_reopen_manually_closed_layer(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye', use=False)
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.5, 0.5)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree)
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        tree.links.extend([_FakeLink(rl_eye, eye_group), _FakeLink(rl_main, comp_out)])

        # 用户手工关闭且无标记：即使权重 > epsilon 也不得强开
        self.assertEqual(renderer.sync_eye_layer_sleep(scene), {'paused': [], 'resumed': []})
        self.assertFalse(eye_vl.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_vl)
        # 校验必须拒绝未标记的手工关闭眼层
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)

        # 即使权重归零，也不得给用户手工关闭的层补打休眠标记
        eye_group.inputs['EyeOpacity'].default_value = 0.0
        eye_group.inputs['BrowOpacity'].default_value = 0.0
        self.assertEqual(renderer.sync_eye_layer_sleep(scene), {'paused': [], 'resumed': []})
        self.assertFalse(eye_vl.use)
        self.assertNotIn(PAUSED_EYE_PROP, eye_vl)
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))

    def test_validation_guards_viewlayer_depth_linked_socket_and_role(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye', use=False, use_pass_z=True)
        eye_vl[PAUSED_EYE_PROP] = True
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree)
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        tree.links.extend([_FakeLink(rl_eye, eye_group), _FakeLink(rl_main, comp_out)])

        # 基准有效
        validation._check_render_compositor(scene, None)

        # ViewLayer 关闭始终报错
        main_vl.use = False
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: ViewLayer'):
            validation._check_render_compositor(scene, None)
        main_vl.use = True

        # Eye 深度通道关闭始终报错
        eye_vl.use_pass_z = False
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)
        eye_vl.use_pass_z = True

        # EyeOpacity 已连线则拒绝放行
        eye_group.inputs['EyeOpacity'].is_linked = True
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)
        eye_group.inputs['EyeOpacity'].is_linked = False

        # 非受管合成器拒绝放行
        tree['zzz_role'] = 'Custom'
        self.assertFalse(validation.is_managed_sleeping_eye_layer(scene, tree, eye_vl))
        with self.assertRaisesRegex(RuntimeError, '必需渲染层或深度通道被关闭: Eye'):
            validation._check_render_compositor(scene, None)

    def test_sync_eye_layer_calls_sleep_and_returns_int(self):
        main_vl = _FakeViewLayer('ViewLayer')
        eye_vl = _FakeViewLayer('Eye')
        eye_group = _make_eye_group('ZZZ_EyeThrough', 0.0, 0.0)
        comp_out = _make_comp_output(linked=True)
        tree = _FakeTree(nodes=[comp_out, eye_group])
        scene = _FakeScene(view_layers=[main_vl, eye_vl], comp_tree=tree)
        rl_main = _FakeNode('RL_Main', 'R_LAYERS', scene=scene, layer='ViewLayer')
        rl_eye = _FakeNode('RL_Eye', 'R_LAYERS', scene=scene, layer='Eye')
        tree.nodes.extend([rl_main, rl_eye])
        tree.links.extend([_FakeLink(rl_eye, eye_group), _FakeLink(rl_main, comp_out)])

        changed = renderer.sync_eye_layer(scene)
        self.assertIsInstance(changed, int)
        self.assertFalse(eye_vl.use)
        self.assertTrue(eye_vl.get(PAUSED_EYE_PROP))


if __name__ == '__main__':
    unittest.main()
