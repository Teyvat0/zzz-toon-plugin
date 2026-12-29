# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.modules.setdefault('bpy', types.ModuleType('bpy'))

from zzz_mmd_toon.core import characters
from zzz_mmd_toon.mmd import game_bridge, motion_60fps
from zzz_mmd_toon.shader import face_sdf_baker, fringe_depth, special_surfaces


class _PropDict(dict):
    pass


class _FakeKP:
    def __init__(self, x, y, htype='AUTO'):
        self.co = [float(x), float(y)]
        self.handle_left = [float(x) - 1.0, float(y)]
        self.handle_right = [float(x) + 1.0, float(y)]
        self.handle_left_type = htype
        self.handle_right_type = htype
        self.interpolation = 'BEZIER'


class _FakeFCurve:
    def __init__(self, pts):
        self.keyframe_points = [_FakeKP(x, y) for x, y in pts]

    def update(self):
        pass


class _FakeAction(_PropDict):
    def __init__(self, name, pts):
        super().__init__()
        self.name = name
        self.fcurves = [_FakeFCurve(pts)]

    def as_pointer(self):
        return id(self)


class _FakeObj(_PropDict):
    def __init__(self, name, otype='EMPTY', action=None, mmd_type=None, users_scene=(), children=()):
        super().__init__()
        self.name = name
        self.type = otype
        self.mmd_type = mmd_type
        self.parent = None
        self.children = list(children)
        self.users_scene = tuple(users_scene)
        self.mmd_root = types.SimpleNamespace(is_built=False)
        self.animation_data = types.SimpleNamespace(action=action, nla_tracks=[])


class _FakeScene(_PropDict):
    def __init__(self, name='Scene', objs=(), frame_start=1, frame_end=100, fps=30, fps_base=1.0):
        super().__init__()
        self.name = name
        self.objects = list(objs)
        self.camera = None
        self.frame_start = frame_start
        self.frame_end = frame_end
        self.frame_current = frame_start
        self.frame_subframe = 0.0
        self.render = types.SimpleNamespace(fps=fps, fps_base=fps_base)
        self.rigidbody_world = None


class TestAudit094Fixes(unittest.TestCase):
    def test_b01_incremental_scale_rejects_nonstandard_fps_without_mutation(self):
        scene = _FakeScene('Render', fps=30)
        scene['zzz_run'] = json.dumps({'owner': 'a' * 32})
        act1 = _FakeAction('A', [(1.0, 0.0), (31.0, 1.0)])
        arm1 = _FakeObj('ArmA', 'ARMATURE', action=act1, users_scene=(scene,))
        root1 = _FakeObj('RootA', 'EMPTY', mmd_type='ROOT', users_scene=(scene,), children=(arm1,))
        arm1.parent = root1
        scene.objects.extend([root1, arm1])
        ctx = types.SimpleNamespace(scene=scene, active_object=root1)

        r1 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r1['status'], 'scaled_to_60fps')
        batch_before = scene[motion_60fps.BATCH]

        # 切换到 24fps 并添加未倍帧新动作
        scene.render.fps = 24
        act2 = _FakeAction('B', [(1.0, 0.0), (25.0, 1.0)])
        arm2 = _FakeObj('ArmB', 'ARMATURE', action=act2, users_scene=(scene,))
        root2 = _FakeObj('RootB', 'EMPTY', mmd_type='ROOT', users_scene=(scene,), children=(arm2,))
        arm2.parent = root2
        scene.objects.extend([root2, arm2])

        with self.assertRaises(RuntimeError):
            motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(scene.render.fps, 24)
        self.assertEqual(act2.fcurves[0].keyframe_points[-1].co[0], 25.0)
        self.assertEqual(scene[motion_60fps.BATCH], batch_before)
        self.assertNotIn(motion_60fps.ACTION_TOKEN, act2)

        # 恢复 60fps（或 30fps）后增量倍帧允许通过
        scene.render.fps = 60
        r2 = motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(r2['status'], 'scaled_to_60fps')
        self.assertEqual(act2.fcurves[0].keyframe_points[-1].co[0], 49.0)

    def test_b01_replaced_last_action_still_checks_current_fps(self):
        scene = _FakeScene()
        action = _FakeAction('A', [(1, 0), (31, 1)])
        arm = _FakeObj('Arm', 'ARMATURE', action=action, users_scene=(scene,))
        root = _FakeObj('Root', mmd_type='ROOT', users_scene=(scene,), children=(arm,))
        arm.parent = root
        scene.objects.extend([root, arm])
        ctx = types.SimpleNamespace(scene=scene, active_object=root)
        motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        batch = scene[motion_60fps.BATCH]
        scene.render.fps = 24
        replacement = _FakeAction('B', [(1, 0), (25, 1)])
        arm.animation_data.action = replacement
        with mock.patch.object(motion_60fps.bpy, 'data', types.SimpleNamespace(actions=[replacement]), create=True):
            with self.assertRaisesRegex(RuntimeError, '增量倍帧'):
                motion_60fps.scale_scene_to_60fps(ctx, include_camera=False)
        self.assertEqual(scene[motion_60fps.BATCH], batch)
        self.assertEqual(scene.render.fps, 24)
        self.assertEqual(replacement.fcurves[0].keyframe_points[-1].co[0], 25)

    def test_cross_scene_conflict_guard_only_allows_confirmed_source(self):
        render = _FakeScene('Render')
        render['zzz_run'] = json.dumps({'owner': 'a' * 32})
        render['zzz_checkpoint'] = 'D:/tmp/00.blend'
        render['zzz_source_scenes'] = json.dumps(['OrigSource'])

        orig_source = _FakeScene('OrigSource')
        legacy_source = _FakeScene('LegacySource')
        legacy_source['zzz_checkpoint'] = 'D:/tmp/00.blend'
        preparing_source = _FakeScene('PrepSource')
        preparing_source['zzz_phase'] = 'preparing'
        unrelated = _FakeScene('AnotherProject')

        self.assertFalse(motion_60fps._is_conflicting_scene(render, orig_source))
        self.assertTrue(motion_60fps._is_conflicting_scene(render, legacy_source))
        self.assertTrue(motion_60fps._is_conflicting_scene(render, preparing_source))
        self.assertTrue(motion_60fps._is_conflicting_scene(render, unrelated))

        del render['zzz_source_scenes']
        scenes = [render, legacy_source, preparing_source]
        with mock.patch.object(motion_60fps.bpy, 'data', types.SimpleNamespace(scenes=scenes), create=True):
            self.assertFalse(motion_60fps._is_conflicting_scene(render, legacy_source))
            self.assertTrue(motion_60fps._is_conflicting_scene(render, preparing_source))
            duplicate = _FakeScene('LinkedCopy')
            duplicate.update(legacy_source)
            scenes.append(duplicate)
            self.assertTrue(motion_60fps._is_conflicting_scene(render, legacy_source))
            self.assertTrue(motion_60fps._is_conflicting_scene(render, duplicate))

    def test_b02_fringe_update_preview_uses_full_res_on_render_depsgraph(self):
        scene = object()
        dg_render = types.SimpleNamespace(mode='RENDER')
        dg_viewport = types.SimpleNamespace(mode='VIEWPORT')
        with mock.patch.object(fringe_depth, 'update') as mocked:
            fringe_depth.update_preview(scene, dg_render)
            fringe_depth.update_preview(scene, dg_viewport)
            fringe_depth.update_preview(scene, None)
        self.assertEqual(mocked.call_args_list, [
            mock.call(scene, dg_render, preview=False),
            mock.call(scene, dg_viewport, preview=True),
            mock.call(scene, None, preview=True),
        ])

    def test_b03_bloom_mode_getter_setter_int_roundtrip(self):
        import importlib.util

        live_tune_path = ROOT / 'zzz_mmd_toon' / 'ui' / 'live_tune.py'
        spec = importlib.util.spec_from_file_location('zzz_mmd_toon.ui._live_tune_b03', live_tune_path)
        live_tune = importlib.util.module_from_spec(spec)
        # 避免导入 ui/__init__.py 触发 bpy.props
        fake_ui_pkg = types.ModuleType('zzz_mmd_toon.ui')
        fake_ui_pkg.__path__ = [str(ROOT / 'zzz_mmd_toon' / 'ui')]
        with mock.patch.dict(sys.modules, {
            'zzz_mmd_toon.ui': fake_ui_pkg,
            'zzz_mmd_toon.scene.stage': types.ModuleType('zzz_mmd_toon.scene.stage'),
        }):
            spec.loader.exec_module(live_tune)

        mode_sock = types.SimpleNamespace(default_value=1.0)
        node = types.SimpleNamespace(inputs={'Mode': mode_sock})
        scene = _PropDict()
        with (
            mock.patch.object(live_tune, '_owner_scene', return_value=scene),
            mock.patch.object(live_tune, '_comp_node', return_value=node),
            mock.patch.object(live_tune, '_tag_compositor') as tag_mock,
        ):
            self.assertIs(live_tune._get_bloom_mode(None), 1)
            live_tune._set_bloom_mode(None, 0)
            self.assertEqual(mode_sock.default_value, 0.0)
            self.assertIs(live_tune._get_bloom_mode(None), 0)
            live_tune._set_bloom_mode(None, 1)
            self.assertEqual(mode_sock.default_value, 1.0)
            self.assertIs(live_tune._get_bloom_mode(None), 1)
            # 字符串入参兼容
            live_tune._set_bloom_mode(None, '0')
            self.assertEqual(mode_sock.default_value, 0.0)
            self.assertEqual(tag_mock.call_count, 3)

    def test_b04_b05_b06_b07_face_sdf_aux_cache_uv_transform_and_layer(self):
        class _Vec:
            def __init__(self, x, y, z=0.0):
                self.x, self.y, self.z = float(x), float(y), float(z)
                self.co = (float(x), float(y), float(z))
                self.uv = (float(x), float(y))

            def __getitem__(self, idx):
                return (self.x, self.y, self.z)[idx]

        class _Mat:
            def __init__(self, name):
                self.name = name

            def as_pointer(self):
                return id(self)

        class _UVLayer:
            def __init__(self, name, uvs, active_render=False):
                self.name = name
                self.active_render = active_render
                self.data = [_Vec(u, v) for u, v in uvs]

        class _UVLayers(list):
            def __init__(self, items, active_idx=0):
                super().__init__(items)
                self.active = items[active_idx]

            def get(self, name):
                return next((x for x in self if x.name == name), None)

        class _Poly:
            def __init__(self, mi, verts, loops, normal=(0.0, -1.0, 0.0)):
                self.material_index = mi
                self.vertices = verts
                self.loop_indices = loops
                self.normal = _Vec(*normal)

        class _Mesh:
            def __init__(self, mats, verts, polys, uv_layers=None):
                self.materials = mats
                self.vertices = [_Vec(*p) for p in verts]
                self.polygons = polys
                self.uv_layers = uv_layers or []

        class _MeshObj:
            def __init__(self, mesh):
                self.type = 'MESH'
                self.data = mesh
                self.matrix_world = None

        face_mat = _Mat('Face')
        eye_mat = _Mat('EyeWhite')
        mouth_mat = _Mat('Mouth')

        n = 5
        verts = [(i * 0.05 - 0.1, 0.0, j * 0.05 - 0.1) for j in range(n) for i in range(n)]
        polys = []
        uv_a = []
        uv_b = []
        li = 0
        for j in range(n - 1):
            for i in range(n - 1):
                a = j * n + i
                vs = (a, a + 1, a + n + 1, a + n)
                polys.append(_Poly(0, vs, (li, li + 1, li + 2, li + 3)))
                for vi in vs:
                    u = (vi % n) / (n - 1)
                    v = (vi // n) / (n - 1)
                    uv_a.append((1.1 + 0.3 * u, 0.2 + 0.5 * v))
                    uv_b.append((0.1 + 0.3 * u, 0.2 + 0.5 * v))
                li += 4
        # B07: active_render=UV_A, edit active=UV_B
        uvs = _UVLayers([_UVLayer('UV_A', uv_a, active_render=True), _UVLayer('UV_B', uv_b, active_render=False)], active_idx=1)
        face_ob = _MeshObj(_Mesh([face_mat], verts, polys, uvs))

        # B04: 独立眼/口分部（无脸槽，无 UV 层也应被采集）
        eye_verts = [(0.01 * k, -0.02, 0.03) for k in range(8)]
        eye_polys = [_Poly(0, (0, 1, 2), ()), _Poly(0, (3, 4, 5), ()), _Poly(0, (5, 6, 7), ())]
        eye_ob = _MeshObj(_Mesh([eye_mat], eye_verts, eye_polys, uv_layers=[]))
        mouth_verts = [(0.01 * k, -0.02, -0.04) for k in range(8)]
        mouth_polys = [_Poly(0, (0, 1, 2), ()), _Poly(0, (3, 4, 5), ()), _Poly(0, (5, 6, 7), ())]
        mouth_ob = _MeshObj(_Mesh([mouth_mat], mouth_verts, mouth_polys, uv_layers=[]))

        geom = face_sdf_baker.extract_face_geometry_from_meshes([face_ob, eye_ob, mouth_ob], face_mat)
        self.assertIsNotNone(geom)
        self.assertEqual(geom.uv_layer_name, 'UV_A')
        self.assertIsNotNone(geom.eye_points_world)
        self.assertEqual(len(geom.eye_points_world), 8)
        self.assertIsNotNone(geom.mouth_points_world)
        self.assertEqual(len(geom.mouth_points_world), 8)

        # B06: U 整体平移 +1 记录精确 offset_u=1.0
        _, tf = face_sdf_baker._normalize_uvs_with_transform(geom.uvs)
        self.assertEqual(tf, {'offset_u': 1.0, 'offset_v': 0.0, 'wrap_u': False, 'wrap_v': False})

        # B05: 仅移动眼部点，摘要必须改变
        d1 = face_sdf_baker._geometry_digest(geom, 128, None, None)
        geom2 = face_sdf_baker.FaceGeometry(
            verts_world=geom.verts_world,
            triangles=geom.triangles,
            uvs=geom.uvs,
            poly_normals=geom.poly_normals,
            head_forward=geom.head_forward,
            head_up=geom.head_up,
            eye_points_world=geom.eye_points_world + np.array([0.0, 0.0, -0.02]),
            mouth_points_world=geom.mouth_points_world,
            uv_layer_name=geom.uv_layer_name,
        )
        d2 = face_sdf_baker._geometry_digest(geom2, 128, None, None)
        self.assertNotEqual(d1[0], d2[0])

    def test_b08_copy_graph_preserves_voronoi_and_maprange_properties(self):
        class _FakeSock:
            def __init__(self, name, val=0.0):
                self.name = name
                self.default_value = val
                self.is_linked = False
                self.links = []

            def as_pointer(self):
                return id(self)

        class _FakeNode:
            def __init__(self, bl_idname, name='', ntype='', **attrs):
                self.bl_idname = bl_idname
                self.name = name
                self.type = ntype
                self.label = name
                self.location = (0.0, 0.0)
                self.inputs = [_FakeSock('x', 0.0)]
                self.outputs = [_FakeSock('y', 0.0)]
                for k, v in attrs.items():
                    setattr(self, k, v)

        class _FakeTree:
            def __init__(self, nodes=()):
                self.nodes = list(nodes)
                self.links = []

            def __setitem__(self, k, v):
                pass

        weave_node = _FakeNode('ShaderNodeTexVoronoi', 'Weave', 'TEX_VORONOI', feature='DISTANCE_TO_EDGE', voronoi_dimensions='2D', distance='EUCLIDEAN')
        mask_node = _FakeNode('ShaderNodeMapRange', 'Mask', 'MAP_RANGE', interpolation_type='SMOOTHSTEP', data_type='FLOAT', clamp=True)
        surf_sock = _FakeSock('Surface')
        surf_sock.is_linked = True
        surf_sock.links = [types.SimpleNamespace(from_node=weave_node, from_socket=weave_node.outputs[0])]
        out_node = _FakeNode('ShaderNodeOutputMaterial', 'Output', 'OUTPUT_MATERIAL', is_active_output=True)
        out_node.inputs = {'Surface': surf_sock}
        src_nodes = [weave_node, mask_node, out_node]
        src_mat = types.SimpleNamespace(name='Src', node_tree=_FakeTree(src_nodes))
        dst_tree = _FakeTree()
        dst_tree.nodes = types.SimpleNamespace(
            _items=[],
            new=lambda bl_idname: _attach(dst_tree.nodes._items, _FakeNode(bl_idname)),
        )

        def _attach(items, nd):
            items.append(nd)
            return nd

        # 动态补齐可写属性
        orig_new = dst_tree.nodes.new
        def _new_with_props(bl_idname):
            nd = orig_new(bl_idname)
            if bl_idname == 'ShaderNodeTexVoronoi':
                nd.feature = 'F1'
                nd.voronoi_dimensions = '3D'
                nd.distance = 'EUCLIDEAN'
            elif bl_idname == 'ShaderNodeMapRange':
                nd.interpolation_type = 'LINEAR'
                nd.data_type = 'FLOAT'
                nd.clamp = False
            return nd
        dst_tree.nodes.new = _new_with_props
        dst_tree.links = types.SimpleNamespace(new=lambda a, b: None)

        game_bridge._copy_graph(src_mat, 'owner', destination=dst_tree)
        cloned = {n.name: n for n in dst_tree.nodes._items}
        self.assertEqual(cloned['Weave'].feature, 'DISTANCE_TO_EDGE')
        self.assertEqual(cloned['Weave'].voronoi_dimensions, '2D')
        self.assertEqual(cloned['Mask'].interpolation_type, 'SMOOTHSTEP')
        self.assertTrue(cloned['Mask'].clamp)

    def test_b09_b10_backface_local_slot_and_uv_area(self):
        uv0 = np.array([[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]], dtype=np.float32)
        full = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
        flat = np.full((4, 2), 0.5, dtype=np.float32)
        zero = np.zeros((4, 2), dtype=np.float32)

        self.assertEqual(special_surfaces._validate_uv_array(full, uv0, poly_sizes=[4]), (True, 'ok'))
        self.assertEqual(special_surfaces._validate_uv_array(flat, uv0, poly_sizes=[4])[0], False)
        self.assertEqual(special_surfaces._validate_uv_array(zero, uv0, poly_sizes=[4]), (False, 'corner-degenerate'))

        # 模拟拆分后局部槽为 0，而原始槽号为 12
        class _UVData:
            def __init__(self, arr):
                self._arr = np.asarray(arr, dtype=np.float32).ravel()

            def foreach_get(self, _prop, out):
                out[:] = self._arr

        class _UVLayer:
            def __init__(self, name, arr):
                self.name = name
                self.data = _UVData(arr)

        class _UVLayers(dict):
            def __init__(self, items):
                super().__init__({it.name: it for it in items})
                self._items = list(items)

            def __iter__(self):
                return iter(self._items)

            def __getitem__(self, key):
                return self._items[key] if isinstance(key, int) else super().__getitem__(key)

        mat = object()
        poly = types.SimpleNamespace(material_index=0, loop_indices=(0, 1, 2, 3))
        mesh = types.SimpleNamespace(
            materials=[mat],
            loops=[0, 1, 2, 3],
            polygons=[poly],
            uv_layers=_UVLayers([_UVLayer('UV0', uv0), _UVLayer('UV3', full)]),
            get=lambda k, d=None: 'UV3' if k == 'zzz_texcoord3_uv' else d,
        )
        ob = types.SimpleNamespace(data=mesh)
        self.assertEqual(special_surfaces.resolve_backface_uv([ob], 12, material=mat), ('UV3', 'ok'))
        self.assertEqual(special_surfaces.resolve_backface_uv([ob], 12), ('UV3', 'ok'))

    def test_supported_run_versions_includes_093(self):
        self.assertIn('0.9.3', characters.SUPPORTED_RUN_VERSIONS)
        self.assertIn('0.9.4', characters.SUPPORTED_RUN_VERSIONS)


if __name__ == '__main__':
    unittest.main()
