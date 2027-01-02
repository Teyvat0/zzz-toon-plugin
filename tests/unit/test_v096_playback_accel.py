# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.6 播放性能提速单元测试：发影光栅短路、视口快影、描边播放跳过焊接。"""
from __future__ import annotations

import json
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

import bpy  # noqa: E402

if not hasattr(bpy, 'types'):
    bpy.types = types.SimpleNamespace()
if not hasattr(bpy.types, 'NodeSocket'):
    bpy.types.NodeSocket = type('NodeSocket', (), {})
for _cls_name in ('Operator', 'Panel', 'UIList', 'PropertyGroup', 'AddonPreferences'):
    if not hasattr(bpy.types, _cls_name):
        setattr(bpy.types, _cls_name, type(_cls_name, (), {}))
if 'bpy.props' not in sys.modules:
    _props = types.ModuleType('bpy.props')
    for _fn in ('BoolProperty', 'StringProperty', 'FloatProperty', 'IntProperty',
                'EnumProperty', 'FloatVectorProperty', 'CollectionProperty', 'PointerProperty'):
        setattr(_props, _fn, lambda **kw: kw)
    sys.modules['bpy.props'] = _props
if 'bmesh' not in sys.modules:
    sys.modules['bmesh'] = types.ModuleType('bmesh')
if 'bpy_extras' not in sys.modules:
    _be = types.ModuleType('bpy_extras')
    _be_obj = types.ModuleType('bpy_extras.object_utils')
    _be_obj.world_to_camera_view = lambda *a, **k: (0.5, 0.5, 1.0)
    _be.object_utils = _be_obj
    sys.modules['bpy_extras'] = _be
    sys.modules['bpy_extras.object_utils'] = _be_obj

from zzz_mmd_toon.core import constants  # noqa: E402
from zzz_mmd_toon.shader import fringe_depth, outline_geometry, viewport_preview  # noqa: E402


class _FakeVector(np.ndarray):
    def __new__(cls, seq=(0.0, 0.0, 0.0)):
        return np.asarray(seq, dtype=np.float32).view(cls)

    @property
    def z(self):
        return float(self[2])

    def cross(self, other):
        return _FakeVector(np.cross(self, other))

    def normalized(self):
        n = float(np.linalg.norm(self))
        return _FakeVector(self / n if n > 1e-12 else (0.0, 0.0, 0.0))


class _FakeQuat:
    def __matmul__(self, vec):
        return _FakeVector(vec)


class _FakePixels(list):
    def __init__(self, count):
        super().__init__([1.0] * count)
        self.set_calls = 0

    def foreach_set(self, arr):
        buf = np.asarray(arr, dtype=np.float32).ravel()
        self[:] = buf.tolist()
        self.set_calls += 1


class _FakeImage:
    def __init__(self, name, size=4, owner='owner1', has_data=True):
        self.name = name
        self.size = (size, size)
        self.has_data = has_data
        self.pixels = _FakePixels(size * size * 4) if has_data else _FakePixels(0)
        self.update_calls = 0
        self.session_uid = 101
        self._props = {'zzz_owner': owner, 'zzz_dynamic_fringe_depth': True}

    def get(self, key, default=None):
        return self._props.get(key, default)

    def update(self):
        self.update_calls += 1

    def scale(self, w, h):
        self.size = (w, h)
        self.pixels = _FakePixels(w * h * 4)

    def as_pointer(self):
        return id(self)


class _FakeSocket(bpy.types.NodeSocket):
    def __init__(self, node, name, kind='FLOAT', is_output=False):
        self.node = node
        self.name = name
        self.type = kind
        self.is_output = is_output
        self.default_value = 0.0
        self.links = []
        self.enabled = True

    def driver_add(self, _prop):
        driver = types.SimpleNamespace(type='', expression='', variables=[])

        def _new_var():
            target = types.SimpleNamespace(id_type='', id=None, data_path='')
            var = types.SimpleNamespace(name='', type='', targets=[target])
            driver.variables.append(var)
            return var

        driver.variables = _VarList(_new_var)
        self.node.tree.drivers.append(driver)
        return types.SimpleNamespace(driver=driver)


class _VarList(list):
    def __init__(self, factory):
        super().__init__()
        self._factory = factory

    def new(self, *args, **kwargs):
        return self._factory(*args, **kwargs)


class _FakeLink:
    def __init__(self, from_socket, to_socket):
        self.from_socket = from_socket
        self.to_socket = to_socket
        self.from_node = from_socket.node
        self.to_node = to_socket.node


class _FakeSockContainer:
    def __init__(self, node, names, is_output=False):
        self._node = node
        self._is_output = is_output
        self._items = [_FakeSocket(node, n, is_output=is_output) for n in names]

    def __getitem__(self, key):
        if isinstance(key, int):
            while key >= len(self._items):
                self._items.append(_FakeSocket(self._node, f'sock_{len(self._items)}', is_output=self._is_output))
            return self._items[key]
        for s in self._items:
            if s.name == key:
                return s
        s = _FakeSocket(self._node, key, is_output=self._is_output)
        self._items.append(s)
        return s

    def get(self, name, default=None):
        for s in self._items:
            if s.name == name:
                return s
        return default

    def __iter__(self):
        return iter(self._items)


class _FakeNode:
    def __init__(self, tree, bl_idname):
        self.tree = tree
        self.bl_idname = bl_idname
        self.type = bl_idname
        self.label = ''
        self.location = (0.0, 0.0)
        self.parent = None
        self.node_tree = None
        self.operation = ''
        self.data_type = ''
        self.domain = ''
        self.mode = ''
        self.input_type = ''
        self.clamp_factor = False
        self.use_clamp = False
        self.transform_space = ''
        self.capture_items = _VarList(lambda *a, **k: types.SimpleNamespace())
        self.inputs = _FakeSockContainer(self, ['Geometry', 'Mesh', 'Selection', 'Switch', 'False', 'True', 'Name', 'Value', 'Distance', 'Shade Smooth', 'Offset', 'Object', 'Vector', 'Scale'], is_output=False)
        self.outputs = _FakeSockContainer(self, ['Geometry', 'Mesh', 'Selection', 'Output', 'Value', 'Vector', 'Result', 'Material Index', 'Position', 'Normal', 'True Normal', 'Location', 'Rotation', 'Active Camera', 'Area', 'Island Index', 'Total', 'Face Index', 'Corner Index', 'Vertex Index', 'Attribute', 'X', 'Y', 'Z', 'ref_smooth_n'], is_output=True)


class _FakeNodes(list):
    def __init__(self, tree):
        super().__init__()
        self._tree = tree

    def new(self, bl_idname):
        node = _FakeNode(self._tree, bl_idname)
        self.append(node)
        return node


class _FakeLinks(list):
    def new(self, from_socket, to_socket):
        link = _FakeLink(from_socket, to_socket)
        self.append(link)
        from_socket.links.append(link)
        to_socket.links.append(link)
        return link

    def remove(self, link):
        if link in self:
            super().remove(link)
        if link in link.from_socket.links:
            link.from_socket.links.remove(link)
        if link in link.to_socket.links:
            link.to_socket.links.remove(link)


class _FakeInterface:
    def __init__(self):
        self.items_tree = []

    def new_socket(self, *, name, in_out, socket_type):
        item = types.SimpleNamespace(
            name=name,
            in_out=in_out,
            socket_type=socket_type,
            identifier=f'Socket_{len(self.items_tree) + 1}',
            default_value=0.0,
            min_value=0.0,
            max_value=1.0,
        )
        self.items_tree.append(item)
        return item


class _FakeTree(dict):
    def __init__(self, name, kind):
        super().__init__()
        self.name = name
        self.kind = kind
        self.interface = _FakeInterface()
        self.nodes = _FakeNodes(self)
        self.links = _FakeLinks()
        self.drivers = []


class _FakeMod(dict):
    def __init__(self, name, mod_type):
        super().__init__()
        self.name = name
        self.type = mod_type
        self.node_group = None


class _FakeModifiers(list):
    def new(self, name, mod_type):
        mod = _FakeMod(name, mod_type)
        self.append(mod)
        return mod


class TestV096PlaybackAccel(unittest.TestCase):
    def setUp(self):
        fringe_depth.clear()

    def tearDown(self):
        fringe_depth.clear()

    def test_should_skip_preview_raster_conditions(self):
        def _scene(**kw):
            return types.SimpleNamespace(zzz_toon=types.SimpleNamespace(**kw))

        self.assertFalse(fringe_depth._should_skip_preview_raster(types.SimpleNamespace()))
        self.assertFalse(fringe_depth._should_skip_preview_raster(_scene(fast_preview=False, preview_playing=False, fringe_viewport_fast=False)))
        self.assertFalse(fringe_depth._should_skip_preview_raster(_scene(fast_preview=True, preview_playing=False, fringe_viewport_fast=False)))
        self.assertFalse(fringe_depth._should_skip_preview_raster(_scene(fast_preview=False, preview_playing=True, fringe_viewport_fast=False)))
        self.assertTrue(fringe_depth._should_skip_preview_raster(_scene(fast_preview=True, preview_playing=True, fringe_viewport_fast=False)))
        self.assertTrue(fringe_depth._should_skip_preview_raster(_scene(fast_preview=False, preview_playing=False, fringe_viewport_fast=True)))

    def test_deactivate_raster_image_deduplicates_zero_fill(self):
        img = _FakeImage('fringe', size=4)
        key = 12345
        fringe_depth._deactivate_raster_image(img, key)
        self.assertEqual(fringe_depth._last[key], 'skipped')
        self.assertEqual(img.pixels.set_calls, 1)
        self.assertEqual(img.update_calls, 1)
        self.assertTrue(all(v == 0.0 for v in img.pixels))

        # 重复调用零写入、零 update
        fringe_depth._deactivate_raster_image(img, key)
        self.assertEqual(img.pixels.set_calls, 1)
        self.assertEqual(img.update_calls, 1)

        # 无像素数据也标记 skipped
        empty_img = _FakeImage('empty', size=4, has_data=False)
        fringe_depth._deactivate_raster_image(empty_img, 999)
        self.assertEqual(fringe_depth._last[999], 'skipped')
        self.assertEqual(empty_img.update_calls, 0)

    def test_refresh_skips_preview_and_restores_on_f12_render(self):
        owner = 'owner_xyz'
        img = _FakeImage('ZZZ_Fringe_Test', size=192, owner=owner)
        center = types.SimpleNamespace(
            name='HeadCenter', type='EMPTY',
            get=lambda k, d=None: owner if k == 'zzz_owner' else d,
            evaluated_get=lambda _dg: types.SimpleNamespace(matrix_world=types.SimpleNamespace(translation=_FakeVector((0, 0, 0)))),
        )
        sun = types.SimpleNamespace(
            name='Sun', type='LIGHT',
            data=types.SimpleNamespace(type='SUN'),
            evaluated_get=lambda _dg: types.SimpleNamespace(matrix_world=types.SimpleNamespace(to_quaternion=lambda: _FakeQuat())),
        )
        fringe_sock = types.SimpleNamespace(default_value=2)
        core = types.SimpleNamespace(inputs={'Fringe Mode': fringe_sock})
        mat_tree = types.SimpleNamespace(
            nodes={'ZZZ_Toon': core},
            get=lambda k, d=None: owner if k == 'zzz_owner' else d,
        )
        cfg = json.dumps({'image': img.name, 'center': 'HeadCenter', 'sun': 'Sun', 'scale': 1.0, 'materials': ['MatTree']})
        scene_props = {fringe_depth.CONFIG: cfg, 'zzz_owner': owner, 'zzz_run': '{}'}
        scene = types.SimpleNamespace(
            name='Scene',
            objects={'HeadCenter': center, 'Sun': sun},
            render=types.SimpleNamespace(resolution_x=1920, resolution_y=1080, resolution_percentage=100),
            zzz_toon=types.SimpleNamespace(fast_preview=True, preview_playing=True, fringe_viewport_fast=False),
            get=lambda k, d=None: scene_props.get(k, d),
            as_pointer=lambda: 777,
        )
        fake_mathutils = types.ModuleType('mathutils')
        fake_mathutils.Vector = _FakeVector
        fake_data = types.SimpleNamespace(
            node_groups={'MatTree': mat_tree},
            images={img.name: img},
            objects={'HeadCenter': center, 'Sun': sun},
        )
        verts = np.array([[0.0, 0.0, 0.0], [0.2, 0.0, 0.0], [0.0, 0.2, 0.0]], dtype=np.float32)
        tris = np.array([[0, 1, 2]], dtype=np.int32)
        sources_called = []

        def _fake_sources(_scene, _owner=None):
            sources_called.append(True)
            return [object()]

        with mock.patch.dict(sys.modules, {'mathutils': fake_mathutils}), \
                mock.patch.object(bpy, 'data', fake_data, create=True), \
                mock.patch.object(fringe_depth, '_sources', side_effect=_fake_sources), \
                mock.patch.object(fringe_depth, '_triangles', return_value=(verts, tris)):
            # 1. 快速播放预览 -> 短路清零，不调用 _sources
            fringe_depth.refresh(scene, object(), preview=True)
            self.assertEqual(fringe_depth._last[777], 'skipped')
            self.assertEqual(sources_called, [])
            self.assertEqual(img.pixels.set_calls, 1)
            self.assertEqual(img.update_calls, 1)

            # 2. 再次预览 -> 完全零开销短路
            fringe_depth.refresh(scene, object(), preview=True)
            self.assertEqual(sources_called, [])
            self.assertEqual(img.pixels.set_calls, 1)

            # 3. F12 渲染（preview=False）即使开启 fast_preview/preview_playing/fringe_viewport_fast 仍全精度光栅化并自动恢复
            scene.zzz_toon.fringe_viewport_fast = True
            fringe_depth.refresh(scene, object(), preview=False)
            self.assertEqual(len(sources_called), 1)
            self.assertIsInstance(fringe_depth._last[777], bytes)
            self.assertEqual(tuple(img.size), (480, 480))
            self.assertEqual(img.pixels.set_calls, 1)
            self.assertEqual(img.pixels[2], 1.0)

            # 4. 切回预览并开视口快影 -> 再次清零（Active 通道置 0 防粘脸残影）
            fringe_depth.refresh(scene, object(), preview=True)
            self.assertEqual(fringe_depth._last[777], 'skipped')
            self.assertEqual(len(sources_called), 1)
            self.assertEqual(img.pixels.set_calls, 2)
            self.assertTrue(all(v == 0.0 for v in img.pixels))

            # 5. 关闭快影且停止播放 -> 预览也自动从 skipped 恢复光栅化
            scene.zzz_toon.fringe_viewport_fast = False
            scene.zzz_toon.preview_playing = False
            fringe_depth.refresh(scene, object(), preview=True)
            self.assertEqual(len(sources_called), 2)
            self.assertIsInstance(fringe_depth._last[777], bytes)
            self.assertEqual(tuple(img.size), (192, 192))
            self.assertEqual(img.pixels[2], 1.0)

    def test_viewport_preview_refresh_fringe_mode_and_playback_end(self):
        tags = []
        preview_calls = []
        dg_calls = []
        fake_dg = object()
        settings = types.SimpleNamespace(fast_preview=True, preview_playing=True)
        scene = types.SimpleNamespace(
            zzz_toon=settings,
            update_tag=lambda: tags.append(True),
        )
        settings.id_data = scene
        fake_ctx = types.SimpleNamespace(
            scene=scene,
            evaluated_depsgraph_get=lambda: (dg_calls.append(True) or fake_dg),
        )

        with mock.patch.object(bpy, 'context', fake_ctx, create=True), \
                mock.patch.object(fringe_depth, 'has_config', return_value=True), \
                mock.patch.object(fringe_depth, 'update_preview', side_effect=lambda s, d: preview_calls.append((s, d))):
            # 主线程调用 refresh_fringe_mode
            viewport_preview.refresh_fringe_mode(settings, fake_ctx)
            self.assertEqual(len(tags), 1)
            self.assertEqual(len(dg_calls), 1)
            self.assertEqual(preview_calls, [(scene, fake_dg)])

            # 后台渲染线程调用 -> 仅 update_tag，不触碰 evaluated_depsgraph_get
            def _bg():
                viewport_preview.refresh_fringe_mode(settings, fake_ctx)

            t = threading.Thread(target=_bg)
            t.start()
            t.join()
            self.assertEqual(len(tags), 2)
            self.assertEqual(len(dg_calls), 1)
            self.assertEqual(len(preview_calls), 1)

            # playback_end 在 fast_preview=True 时停止播放并触发恢复
            viewport_preview.playback_end(scene)
            self.assertFalse(settings.preview_playing)
            self.assertEqual(len(tags), 3)
            self.assertEqual(len(dg_calls), 2)
            self.assertEqual(len(preview_calls), 2)

            # 异常被兜底不抛错
            with mock.patch.object(fringe_depth, 'update_preview', side_effect=RuntimeError('boom')):
                viewport_preview.refresh_fringe_mode(settings, fake_ctx)

        # 无配置场景 playback_end 不触发 evaluated_depsgraph_get
        dg_calls.clear()
        settings.preview_playing = True
        with mock.patch.object(bpy, 'context', fake_ctx, create=True), \
                mock.patch.object(fringe_depth, 'has_config', return_value=False):
            viewport_preview.playback_end(scene)
            self.assertFalse(settings.preview_playing)
            self.assertEqual(dg_calls, [])

    def test_outline_geometry_switch_topology_and_authored_mesh_guard(self):
        created_trees = []
        fake_data = types.SimpleNamespace(
            node_groups=types.SimpleNamespace(
                new=lambda name, kind: (created_trees.append(_FakeTree(name, kind)) or created_trees[-1])
            )
        )
        fake_types = types.SimpleNamespace(
            NodeSocket=bpy.types.NodeSocket,
            GeometryNodeIsViewport=object,
            GeometryNodeSwitch=object,
            GeometryNodeInputActiveCamera=object,
            FunctionNodeRotateVector=object,
        )
        owner = 'owner_outline'
        scene = types.SimpleNamespace(get=lambda k, d=None: owner if k == 'zzz_owner' else d, camera=None)
        cam = types.SimpleNamespace(data=None, users_scene=[scene])
        attrs = {constants.FBX_SMOOTH_NORMAL_LOCAL_ATTR: object()}

        class _FakeObj(dict):
            def __init__(self):
                super().__init__()
                self.name = 'BodyMesh'
                self.data = types.SimpleNamespace(attributes=attrs)
                self.modifiers = _FakeModifiers()

            def driver_add(self, _path):
                d = types.SimpleNamespace(type='', expression='', variables=_VarList(lambda: None))
                return types.SimpleNamespace(driver=d)

        ob = _FakeObj()
        fake_mat = types.SimpleNamespace(name='BodyMat')
        slot_specs = {0: {'enabled': True, 'width': 1.2, 'material': fake_mat, 'role': 'body'}}
        light_group = types.SimpleNamespace(name='LightHead')
        fake_ctx = types.SimpleNamespace(scene=scene)

        with mock.patch.object(bpy, 'data', fake_data, create=True), \
                mock.patch.object(bpy, 'types', fake_types, create=True), \
                mock.patch.object(bpy, 'context', fake_ctx, create=True), \
                mock.patch('zzz_mmd_toon.shader.outline_geometry.node_layout.layout_tree'):
            info = outline_geometry.attach(ob, slot_specs, light_group, owner, camera=cam, scene=scene)
            # 兼容旧调用（不显式传 scene，通过 cam.users_scene 查找 target_scene）
            cam_legacy = types.SimpleNamespace(data=object(), users_scene=[scene])
            ob_legacy = _FakeObj()
            with mock.patch.object(outline_geometry, '_drive') as drive_mock:
                info_legacy = outline_geometry.attach(ob_legacy, slot_specs, light_group, owner, camera=cam_legacy)
            drive_mock.assert_called_once()
            self.assertIs(drive_mock.call_args[0][3], scene)
        self.assertTrue(info_legacy['source_mesh_unchanged'])
        self.assertEqual(len(created_trees), 2)
        self.assertEqual(len([n for n in created_trees[1].nodes if n.bl_idname == 'GeometryNodeSwitch']), 1)
        tree = created_trees[0]

        self.assertTrue(info['source_mesh_unchanged'])
        self.assertTrue(info['source_material_slots_unchanged'])
        self.assertEqual(info['shell_attribute'], outline_geometry.SHELL_ATTRIBUTE)

        # 确认 GeometryNodeIsViewport 与 driven_toggle 绑定到指定 scene
        vp_nodes = [n for n in tree.nodes if n.bl_idname == 'GeometryNodeIsViewport']
        self.assertEqual(len(vp_nodes), 1)
        self.assertEqual(len(tree.drivers), 1)
        drv = tree.drivers[0]
        self.assertEqual(drv.expression, 'fast_preview * preview_playing')
        self.assertEqual([v.name for v in drv.variables], ['fast_preview', 'preview_playing'])
        self.assertTrue(all(v.targets[0].id is scene for v in drv.variables))

        # 确认 Switch 拓扑：False 走焊接+碎面删除，True 走快速 SetShadeSmooth，共同继承平滑法线捕获
        sw_nodes = [n for n in tree.nodes if n.bl_idname == 'GeometryNodeSwitch']
        self.assertEqual(len(sw_nodes), 1)
        sw = sw_nodes[0]
        self.assertEqual(sw.input_type, 'GEOMETRY')
        self.assertEqual(sw.inputs['Switch'].links[0].from_node.operation, 'GREATER_THAN')
        self.assertEqual(sw.inputs['False'].links[0].from_node.bl_idname, 'GeometryNodeDeleteGeometry')
        fast_node = sw.inputs['True'].links[0].from_node
        self.assertEqual(fast_node.bl_idname, 'GeometryNodeSetShadeSmooth')
        self.assertEqual(sw.outputs['Output'].links[0].to_node.bl_idname, 'GeometryNodeFlipFaces')

        # 验证两个分支上游均出自同一个 CaptureAttribute(ref_smooth_n)
        fast_src = fast_node.inputs[0].links[0].from_node
        weld_node = next(n for n in tree.nodes if n.bl_idname == 'GeometryNodeMergeByDistance')
        weld_src = weld_node.inputs['Geometry'].links[0].from_node
        self.assertEqual(fast_src.bl_idname, 'GeometryNodeCaptureAttribute')
        self.assertIs(fast_src, weld_src)

        # 验证 application.py 已传 scene=
        app_src = (ROOT / 'zzz_mmd_toon/application.py').read_text(encoding='utf-8')
        self.assertIn('outline_geometry.attach(ob, specs, groups[\'LightHead\'], owner, camera=camera, scene=', app_src)


if __name__ == '__main__':
    unittest.main()
