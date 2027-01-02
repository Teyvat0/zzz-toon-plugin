# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.6 15° 程序化滚动背景、物理闭环算子后端、NLA 合并与特殊舞蹈骨骼诊断单元测试。"""
from __future__ import annotations

import math
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = bpy_stub

if 'bmesh' not in sys.modules:
    sys.modules['bmesh'] = types.ModuleType('bmesh')

if 'mathutils' not in sys.modules:
    class _FakeVec(tuple):
        def __new__(cls, seq):
            return super().__new__(cls, (float(seq[0]), float(seq[1]), float(seq[2])))

        @property
        def x(self):
            return self[0]

        @property
        def y(self):
            return self[1]

        @property
        def z(self):
            return self[2]

    sys.modules['mathutils'] = types.SimpleNamespace(Vector=_FakeVec, Matrix=object)

if 'bpy_extras' not in sys.modules:
    _obj_utils = types.SimpleNamespace(world_to_camera_view=lambda *a, **k: (0.5, 0.5, 1.0))
    sys.modules['bpy_extras'] = types.SimpleNamespace(object_utils=_obj_utils)
    sys.modules['bpy_extras.object_utils'] = _obj_utils

from zzz_mmd_toon.mmd import mmd_adapter, motion_60fps  # noqa: E402
from zzz_mmd_toon.scene import stage, stage_presets  # noqa: E402


class _FakeSocket:
    def __init__(self, name, default_value=None, node=None):
        self.name = name
        self.default_value = default_value
        self.node = node
        self.bl_idname = 'NodeSocketFloat'
        self.enabled = True
        self.hide = False
        self.links = []
        self.drivers = []

    @property
    def is_linked(self):
        return bool(self.links)

    def driver_add(self, path):
        drv = types.SimpleNamespace(type='', expression='', variables=_FakeVarList())
        fcurve = types.SimpleNamespace(data_path=path, driver=drv)
        self.drivers.append(fcurve)
        return fcurve


class _FakeLink:
    def __init__(self, src, dst):
        self.from_socket = src
        self.to_socket = dst
        self.from_node = src.node
        self.to_node = dst.node
        self.is_valid = True


class _FakeVarList(list):
    def new(self):
        var = types.SimpleNamespace(
            name='',
            type='',
            targets=[types.SimpleNamespace(id_type='', id=None, data_path='')],
        )
        self.append(var)
        return var


class _FakeLoc(tuple):
    def __new__(cls, seq):
        return super().__new__(cls, (float(seq[0]), float(seq[1])))

    @property
    def x(self):
        return self[0]

    @property
    def y(self):
        return self[1]


class _FakeNode:
    def __init__(self, bl_idname, name=None):
        self.bl_idname = bl_idname
        self.name = name or bl_idname
        self.label = ''
        self._location = _FakeLoc((0.0, 0.0))
        self.parent = None
        self.shrink = False
        self.use_custom_color = False
        self.color = (0.0, 0.0, 0.0)
        self.width = 140.0
        self.rotation_type = ''
        self.operation = ''
        self.data_type = ''
        self.blend_type = ''
        self.clamp = False
        self.clamp_factor = False
        self.clamp_result = False
        self.wave_type = ''
        self.bands_direction = ''
        self.wave_profile = ''
        self.inputs = _FakeSocketMap([
            'Vector', 'Center', 'Angle', 'Scale', 'Distortion', 'Detail',
            'From Min', 'From Max', 'To Min', 'To Max', 'Value', 'X', 'Y', 'Z',
        ], node=self)
        self.outputs = _FakeSocketMap(['Window', 'Vector', 'X', 'Y', 'Factor', 'Result', 'Color', 'Value'], node=self)

    @property
    def location(self):
        return self._location

    @location.setter
    def location(self, value):
        self._location = _FakeLoc(value)


class _FakeSocketMap:
    def __init__(self, names, node=None):
        self._by_idx = [_FakeSocket(str(i), 0.0, node=node) for i in range(10)]
        self._by_name = {name: _FakeSocket(name, 0.0, node=node) for name in names}

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._by_idx[key]
        return self._by_name[key]

    def get(self, name, default=None):
        return self._by_name.get(name, default)

    def __contains__(self, name):
        return name in self._by_name

    def __iter__(self):
        return iter(self._by_name.values())


class _FakeNodeCollection(dict):
    def new(self, bl_idname):
        node = _FakeNode(bl_idname, f'{bl_idname}_{len(self)}')
        self[node.name] = node
        return node

    def __setitem__(self, key, value):
        super().__setitem__(key, value)

    def get(self, name, default=None):
        for nd in self.values():
            if nd.name == name:
                return nd
        return default

    def __iter__(self):
        return iter(self.values())


class _FakeLinks(list):
    def new(self, src, dst):
        link = _FakeLink(src, dst)
        self.append(link)
        src.links.append(link)
        dst.links.append(link)
        return link


class _FakeDrivers(list):
    def remove(self, fc):
        if fc in self:
            super().remove(fc)


class _FakeNodeTree:
    def __init__(self):
        self.nodes = _FakeNodeCollection()
        self.links = _FakeLinks()
        self.animation_data = types.SimpleNamespace(drivers=_FakeDrivers())
        self.updated = 0

    def update_tag(self):
        self.updated += 1


class _FakeWorld(dict):
    def __init__(self, users=1):
        super().__init__()
        self.users = users
        self.use_nodes = True
        self.node_tree = _FakeNodeTree()
        self.copied = False

    def copy(self):
        clone = _FakeWorld(users=1)
        clone.copied = True
        clone.update(self)
        return clone


class TestScrollingBgPresetAndWorld(unittest.TestCase):
    def test_preset_definition_and_order(self):
        self.assertIn('ZZZ_SCROLLING_BG', stage_presets.STAGE_PRESETS)
        preset = stage_presets.STAGE_PRESETS['ZZZ_SCROLLING_BG']
        self.assertEqual(preset['label'], '绝区零动态斜纹')
        self.assertFalse(preset['film_transparent'])
        self.assertEqual(preset['world_color'], (0.032, 0.035, 0.044))
        self.assertEqual(preset['world_strength'], 1.0)
        self.assertEqual(preset['stage_color'], (0.045, 0.050, 0.064))
        self.assertEqual(preset['accent_color'], (0.82, 1.0, 0.12))
        self.assertEqual(preset['shadow_strength'], 0.0)
        self.assertFalse(preset['needs_shadow_sun'])
        idx_ped = stage_presets.STAGE_PRESET_ORDER.index('ZZZ_PEDESTAL')
        idx_scr = stage_presets.STAGE_PRESET_ORDER.index('ZZZ_SCROLLING_BG')
        self.assertEqual(idx_scr, idx_ped + 1)

    def test_build_hot_update_and_reset_scrolling_world(self):
        shared_world = _FakeWorld(users=2)
        scene = {
            'zzz_owner': 'owner123',
        }
        scene_ns = types.SimpleNamespace(
            world=shared_world,
            render=types.SimpleNamespace(resolution_x=1080, resolution_y=1920),
            collection=types.SimpleNamespace(children=[]),
            objects=[],
            get=scene.get,
        )
        orig_data = getattr(sys.modules['bpy'], 'data', None)
        sys.modules['bpy'].data = types.SimpleNamespace(scenes=[scene_ns])
        try:
            world = stage._build_scrolling_world(
                scene_ns, 'owner123', (0.045, 0.050, 0.064), (0.82, 1.0, 0.12)
            )
            # 共享世界先 copy，不污染原 world
            self.assertIsNot(world, shared_world)
            self.assertTrue(world.copied)
            self.assertEqual(world['zzz_stage_world_mode'], 'ZZZ_SCROLLING_BG')
            self.assertEqual(world['zzz_stage_owner'], 'owner123')

            nodes = world.node_tree.nodes
            rot = nodes.get('ZZZ_ScrollRotate15')
            self.assertIsNotNone(rot)
            self.assertEqual(rot.rotation_type, 'Z_AXIS')
            self.assertAlmostEqual(rot.inputs['Angle'].default_value, math.radians(15.0), places=6)

            aspect = nodes.get('ZZZ_ScrollAspectRatio')
            self.assertEqual(aspect.outputs[0].drivers[0].driver.expression, 'w / max(h, 1)')
            self.assertAlmostEqual(aspect.outputs[0].default_value, 1080.0 / 1920.0, places=6)

            fwd = nodes.get('ZZZ_ScrollOffsetFwd')
            rev = nodes.get('ZZZ_ScrollOffsetRev')
            self.assertEqual(fwd.outputs[0].drivers[0].driver.expression, 'frame * 0.0045')
            self.assertEqual(rev.outputs[0].drivers[0].driver.expression, 'frame * -0.0025')

            acc_strength = nodes.get('ZZZ_ScrollAccentStrength')
            self.assertLessEqual(acc_strength.inputs[1].default_value, 0.35)

            # update_stage_look 支持热改 base / accent 颜色
            stage.update_stage_look(scene_ns, stage_color=(0.1, 0.2, 0.3), accent_color=(0.4, 0.5, 0.6))
            self.assertEqual(nodes.get('ZZZ_ScrollBgBase').outputs[0].default_value, (0.1, 0.2, 0.3, 1.0))
            self.assertEqual(nodes.get('ZZZ_ScrollBgAccent').outputs[0].default_value, (0.4, 0.5, 0.6, 1.0))

            # 切回单色时清理驱动器、节点与 world mode 标记
            world.node_tree.animation_data.drivers.append(fwd.outputs[0].drivers[0])
            stage._reset_world_to_solid(scene_ns, (0.05, 0.05, 0.05), 1.0)
            self.assertNotIn('zzz_stage_world_mode', world)
            self.assertEqual(len(world.node_tree.animation_data.drivers), 0)
            self.assertEqual(len(world.node_tree.nodes), 2)
            bg_types = {nd.bl_idname for nd in world.node_tree.nodes}
            self.assertEqual(bg_types, {'ShaderNodeBackground', 'ShaderNodeOutputWorld'})
        finally:
            if orig_data is None and hasattr(sys.modules['bpy'], 'data'):
                delattr(sys.modules['bpy'], 'data')
            elif orig_data is not None:
                sys.modules['bpy'].data = orig_data


class _FakeRoot(dict):
    def __init__(self, name, is_built=False, rigids=(), joints=()):
        super().__init__()
        self.name = name
        self.mmd_type = 'ROOT'
        self.mmd_root = types.SimpleNamespace(is_built=is_built)
        self._rigids = list(rigids)
        self._joints = list(joints)
        self.parent = None
        self.children = []

    def hide_set(self, _flag):
        pass

    def select_set(self, _flag):
        pass


class _FakeRig:
    def __init__(self, root):
        self.root = root

    def rigidBodies(self):
        return self.root._rigids

    def joints(self):
        return self.root._joints

    def armature(self):
        return None


class _FakeScene(dict):
    def __init__(self, objects, frame_start=1, frame_end=120, rbw=None):
        super().__init__()
        self.objects = list(objects)
        self.camera = None
        self.frame_start = frame_start
        self.frame_end = frame_end
        self.frame_current = frame_start
        self.frame_subframe = 0.0
        self.render = types.SimpleNamespace(fps=30, fps_base=1.0)
        self.rigidbody_world = rbw

    def frame_set(self, frame, subframe=0.0):
        self.frame_current = frame
        self.frame_subframe = subframe


class _FakeCtx:
    def __init__(self, scene):
        self.scene = scene
        self.view_layer = types.SimpleNamespace(objects=types.SimpleNamespace(active=None))
        self.overrides = []

    @contextmanager
    def temp_override(self, **kwargs):
        self.overrides.append(kwargs)
        yield


class TestPhysicsClosedLoopOps(unittest.TestCase):
    def setUp(self):
        self._orig_native = mmd_adapter.native
        self._orig_ops = getattr(sys.modules['bpy'], 'ops', None)
        self._orig_select = mmd_adapter.select_root
        self._orig_isolate = mmd_adapter._isolate_rig_build_view
        mmd_adapter.native = lambda: (types.SimpleNamespace(), _FakeRig)
        mmd_adapter.select_root = lambda ctx, root: None

        @contextmanager
        def _noop_iso(*a, **k):
            yield

        mmd_adapter._isolate_rig_build_view = _noop_iso

    def tearDown(self):
        mmd_adapter.native = self._orig_native
        mmd_adapter.select_root = self._orig_select
        mmd_adapter._isolate_rig_build_view = self._orig_isolate
        if self._orig_ops is None and hasattr(sys.modules['bpy'], 'ops'):
            delattr(sys.modules['bpy'], 'ops')
        elif self._orig_ops is not None:
            sys.modules['bpy'].ops = self._orig_ops

    def test_inspect_free_bake_clean_lifecycle(self):
        cache = types.SimpleNamespace(is_baked=True, frame_start=1, frame_end=50)
        rbw = types.SimpleNamespace(enabled=False, point_cache=cache)
        r1 = _FakeRoot('CharA', is_built=True, rigids=[1, 2, 3], joints=[10, 20])
        r2 = _FakeRoot('CharB', is_built=False, rigids=[4], joints=[30])
        scene = _FakeScene([r1, r2], frame_start=10, frame_end=240, rbw=rbw)
        ctx = _FakeCtx(scene)
        calls = []

        def _free_bake():
            calls.append('free_bake')
            cache.is_baked = False
            return {'FINISHED'}

        def _bake(bake=True):
            calls.append(('bake', bake, cache.frame_start, cache.frame_end, rbw.enabled))
            cache.is_baked = True
            return {'FINISHED'}

        def _clean_rig():
            calls.append('clean_rig')
            r1.mmd_root.is_built = False
            return {'FINISHED'}

        sys.modules['bpy'].ops = types.SimpleNamespace(
            ptcache=types.SimpleNamespace(free_bake=_free_bake, bake=_bake),
            mmd_tools=types.SimpleNamespace(clean_rig=_clean_rig),
        )

        st = mmd_adapter.inspect_physics_status(scene)
        self.assertEqual(st['roles'], 2)
        self.assertEqual(st['built_roles'], 1)
        self.assertEqual(st['total_rigids'], 4)
        self.assertEqual(st['total_joints'], 3)
        self.assertTrue(st['is_baked'])
        self.assertFalse(st['world_enabled'])
        self.assertEqual((st['cache_start'], st['cache_end']), (1, 50))

        # bake 自动先 free 再同步帧范围并启用世界
        bake_res = mmd_adapter.bake_scene_physics(ctx)
        self.assertEqual(bake_res['status'], 'baked')
        self.assertTrue(bake_res['is_baked'])
        self.assertEqual((bake_res['frame_start'], bake_res['frame_end']), (10, 240))
        self.assertEqual(calls, ['free_bake', ('bake', True, 10, 240, True)])

        # clean 自动先 free 再调 clean_rig
        clean_res = mmd_adapter.clean_scene_physics(ctx)
        self.assertEqual(clean_res['status'], 'cleaned')
        self.assertEqual(clean_res['cleaned_roles'], 1)
        self.assertEqual(calls[-2:], ['free_bake', 'clean_rig'])
        self.assertFalse(cache.is_baked)

        # 全未构建时 bake 应报错
        with self.assertRaises(RuntimeError):
            mmd_adapter.bake_scene_physics(ctx)

        # 无刚体世界时 free_bake 安全返回 no_world
        no_world_ctx = _FakeCtx(_FakeScene([r2], rbw=None))
        self.assertEqual(mmd_adapter.free_scene_physics_bake(no_world_ctx)['status'], 'no_world')


class _FakeTrackList(list):
    def remove(self, item):
        super().remove(item)


class _FakeFCurve:
    def __init__(self, data_path, array_index=0, pts=((1.0, 0.0),)):
        self.data_path = data_path
        self.array_index = array_index
        self.keyframe_points = [types.SimpleNamespace(co=[x, y], interpolation='BEZIER') for x, y in pts]

    def update(self):
        pass


class _FakeAction(dict):
    def __init__(self, name, fcurves):
        super().__init__()
        self.name = name
        self.fcurves = list(fcurves)

    def as_pointer(self):
        return id(self)


class _FakeArmature(dict):
    def __init__(self, name, bone_names, ad):
        super().__init__()
        self.name = name
        self.type = 'ARMATURE'
        self.mmd_type = None
        self.parent = None
        self.children = []
        self.pose = types.SimpleNamespace(
            bones=[types.SimpleNamespace(name=bn, mmd_bone=types.SimpleNamespace(name_j=bn)) for bn in bone_names]
        )
        self.animation_data = ad

    def as_pointer(self):
        return id(self)


class TestNlaMergeAndSpecialDanceBones(unittest.TestCase):
    def setUp(self):
        self._orig_ops = getattr(sys.modules['bpy'], 'ops', None)
        self._orig_data = getattr(sys.modules['bpy'], 'data', None)

    def tearDown(self):
        if self._orig_ops is None and hasattr(sys.modules['bpy'], 'ops'):
            delattr(sys.modules['bpy'], 'ops')
        elif self._orig_ops is not None:
            sys.modules['bpy'].ops = self._orig_ops
        if self._orig_data is None and hasattr(sys.modules['bpy'], 'data'):
            delattr(sys.modules['bpy'], 'data')
        elif self._orig_data is not None:
            sys.modules['bpy'].data = self._orig_data

    def test_no_nla_and_baked_guard(self):
        scene = _FakeScene([])
        ctx = _FakeCtx(scene)
        res = motion_60fps.merge_nla_to_actions(ctx)
        self.assertEqual(res['status'], 'no_nla')
        self.assertEqual(res['merged_holders'], 0)

        baked_scene = _FakeScene([], rbw=types.SimpleNamespace(point_cache=types.SimpleNamespace(is_baked=True)))
        with self.assertRaises(RuntimeError):
            motion_60fps.merge_nla_to_actions(_FakeCtx(baked_scene))

    def test_lossless_single_strip_promotion_and_backup(self):
        act = _FakeAction('Dance', [_FakeFCurve('pose.bones["センター"].location', 0, [(1, 0), (30, 1)])])
        strip = types.SimpleNamespace(
            action=act,
            action_slot=None,
            mute=False,
            scale=1.0,
            repeat=1.0,
            use_reverse=False,
            frame_start=1.0,
            action_frame_start=1.0,
            frame_end=30.0,
            action_frame_end=30.0,
        )
        track = types.SimpleNamespace(strips=[strip])
        ad = types.SimpleNamespace(action=None, nla_tracks=_FakeTrackList([track]))
        arm = _FakeArmature('Arm', ['センター'], ad)
        root = _FakeRoot('Hero')
        arm.parent = root
        root.children.append(arm)
        scene = _FakeScene([root, arm])
        saved_calls = []

        sys.modules['bpy'].data = types.SimpleNamespace(filepath='D:/tmp/demo.blend', actions=[act])
        sys.modules['bpy'].ops = types.SimpleNamespace(
            wm=types.SimpleNamespace(
                save_as_mainfile=lambda filepath, copy=True: saved_calls.append((filepath, copy))
            )
        )

        res = motion_60fps.merge_nla_to_actions(_FakeCtx(scene))
        self.assertEqual(res['status'], 'merged')
        self.assertEqual(res['promoted'], 1)
        self.assertEqual(res['baked'], 0)
        self.assertIs(ad.action, act)
        self.assertEqual(len(ad.nla_tracks), 0)
        self.assertEqual(len(saved_calls), 1)
        self.assertTrue(saved_calls[0][1])
        self.assertIn('ZZZ_NLA合并前_', saved_calls[0][0])

    def test_special_dance_bone_diagnostics(self):
        act = _FakeAction('DanceWarn', [
            _FakeFCurve('pose.bones["上半身1"].rotation_quaternion', 0),
            _FakeFCurve('pose.bones["上半身2"].rotation_quaternion', 0),
            _FakeFCurve('pose.bones["グルーブ"].location', 1),
            _FakeFCurve('pose.bones["全ての親"].location', 2),
        ])
        ad = types.SimpleNamespace(action=act, nla_tracks=[])
        arm = _FakeArmature('MikuArm', ['上半身1', '上半身2', '腰'], ad)
        root = _FakeRoot('Miku')
        arm.parent = root
        root.children.append(arm)
        scene = _FakeScene([root, arm])

        warns = motion_60fps.inspect_special_dance_tracks(scene, [root])
        joined = '\n'.join(warns)
        self.assertIn('グルーブ', joined)
        self.assertIn('全ての親', joined)
        self.assertIn('上半身1', joined)
        self.assertIn('上半身2', joined)

        # inspect_motion_status 包含 special_bone_warnings 且不破坏缓存结构
        motion_60fps.clear_inspect_cache()
        status = motion_60fps.inspect_motion_status(_FakeCtx(scene), include_camera=False)
        self.assertEqual(status['special_bone_warnings'], warns)


if __name__ == '__main__':
    unittest.main()
