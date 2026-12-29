# SPDX-License-Identifier: GPL-3.0-or-later
"""外部场景灯光 Light Linking 隔离与恢复单元测试（无 bpy 依赖）。"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _FakeProps(dict):
    pass


class _FakeLLState:
    def __init__(self):
        self.link_state = 'INCLUDE'


class _FakeChildEntry:
    def __init__(self):
        self.light_linking = _FakeLLState()


class _FakeChildren(list):
    def __init__(self, entries):
        super().__init__()
        self._entries = entries

    def link(self, col):
        self.append(col)
        self._entries.append(_FakeChildEntry())

    def unlink(self, col):
        idx = self.index(col)
        self.pop(idx)
        self._entries.pop(idx)


class _FakeObjects(list):
    def link(self, ob):
        self.append(ob)

    def unlink(self, ob):
        self.remove(ob)


class _FakeCollection(_FakeProps):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.objects = _FakeObjects()
        self.collection_children = []
        self.children = _FakeChildren(self.collection_children)
        self.users = 0


class _FakeCollections(dict):
    def __iter__(self):
        return iter(self.values())

    def new(self, name):
        col = _FakeCollection(name)
        self[name] = col
        return col

    def remove(self, col):
        self.pop(col.name, None)


class _FakeObj(_FakeProps):
    __hash__ = object.__hash__
    __eq__ = object.__eq__

    def __init__(self, name, ob_type, *, data=None, rigid_body=None, receiver=None, **props):
        super().__init__(props)
        self.name = name
        self.type = ob_type
        self.data = data
        self.rigid_body = rigid_body
        self.light_linking = types.SimpleNamespace(receiver_collection=receiver) if ob_type == 'LIGHT' else None


class _FakeLayerCollection:
    def __init__(self, collection, exclude=False, children=()):
        self.collection = collection
        self.exclude = exclude
        self.children = list(children)


class _FakeViewLayer:
    def __init__(self, name, layer_collections):
        self.name = name
        self.layer_collection = types.SimpleNamespace(children=list(layer_collections))


class _FakeScene(_FakeProps):
    def __init__(self, objects, owner='102ab1f4abcd', view_layers=()):
        super().__init__(zzz_owner=owner)
        self.objects = objects
        self.view_layers = list(view_layers)


class SceneLightIsolationTests(unittest.TestCase):
    def setUp(self):
        self._orig_bpy = sys.modules.get('bpy')
        self.cols = _FakeCollections()
        self.sun = _FakeObj('Sun', 'LIGHT', data=types.SimpleNamespace(type='SUN'), zzz_owner='102ab1f4abcd')
        self.ext1 = _FakeObj('RoomSpot1', 'LIGHT', data=types.SimpleNamespace(type='SPOT'))
        self.user_col = self.cols.new('UserCustomRecv')
        self.ext2 = _FakeObj('RoomSpot2', 'LIGHT', data=types.SimpleNamespace(type='POINT'), receiver=self.user_col)
        self.char_mesh = _FakeObj('CharBody', 'MESH', zzz_owner='102ab1f4abcd')
        self.stage_mesh = _FakeObj('StageFloor', 'MESH', zzz_owner='102ab1f4abcd', zzz_stage=True)
        self.rb_mesh = _FakeObj('RigidBody', 'MESH', zzz_owner='102ab1f4abcd', rigid_body=object())

        self.scene = _FakeScene([self.sun, self.ext1, self.ext2, self.char_mesh, self.stage_mesh, self.rb_mesh])
        lh = _FakeProps(zzz_main_light=self.sun)
        lh.name = 'ZZZ_LightHead'

        fake_bpy = types.ModuleType('bpy')
        fake_bpy.data = types.SimpleNamespace(
            collections=self.cols,
            node_groups=[lh],
            objects={o.name: o for o in self.scene.objects},
        )
        sys.modules['bpy'] = fake_bpy

        import importlib
        sys.modules.pop('zzz_mmd_toon.scene.lighting', None)
        lighting = importlib.import_module('zzz_mmd_toon.scene.lighting')
        self.lighting = lighting
        # 确保即便包级引用已存在也能使用当前用例的 fake_bpy
        self._orig_lighting_bpy = lighting.bpy
        lighting.bpy = fake_bpy

    def tearDown(self):
        self.lighting.bpy = self._orig_lighting_bpy
        if self._orig_bpy is None:
            sys.modules.pop('bpy', None)
        else:
            sys.modules['bpy'] = self._orig_bpy
        sys.modules.pop('zzz_mmd_toon.scene.lighting', None)

    def test_inspect_isolate_and_restore_preserves_plugin_sun_and_user_receiver(self):
        info0 = self.lighting.inspect_scene_lights(self.scene)
        self.assertEqual(
            info0,
            {
                'external_total': 2,
                'isolated': 0,
                'character_meshes': 1,
                'eye_external_total': 0,
                'eye_external_excluded': 0,
            },
        )

        iso = self.lighting.isolate_scene_lights(self.scene)
        self.assertEqual(iso['isolated'], 2)
        self.assertEqual(iso['character_meshes'], 1)
        self.assertEqual(iso['eye_excluded'], 0)
        # 插件主光不受影响
        self.assertIsNone(self.sun.light_linking.receiver_collection)
        # 无原接收集合的灯使用托管排除集合
        ex_col = self.cols[iso['exclude_collection']]
        char_col = self.cols[iso['char_collection']]
        self.assertIs(self.ext1.light_linking.receiver_collection, ex_col)
        self.assertEqual(list(char_col.objects), [self.char_mesh])
        self.assertEqual(ex_col.collection_children[0].light_linking.link_state, 'EXCLUDE')
        # 已有自定义接收集合的灯仅追加 EXCLUDE 子集合，不覆盖原集合
        self.assertIs(self.ext2.light_linking.receiver_collection, self.user_col)
        self.assertIn(char_col, list(self.user_col.children))
        self.assertEqual(self.user_col.collection_children[0].light_linking.link_state, 'EXCLUDE')

        info1 = self.lighting.inspect_scene_lights(self.scene)
        self.assertEqual(info1['isolated'], 2)

        res = self.lighting.restore_scene_lights(self.scene)
        self.assertEqual(res['restored'], 2)
        self.assertEqual(res['eye_restored'], 0)
        self.assertIsNone(self.ext1.light_linking.receiver_collection)
        self.assertIs(self.ext2.light_linking.receiver_collection, self.user_col)
        self.assertEqual(list(self.user_col.children), [])
        self.assertEqual(self.lighting.inspect_scene_lights(self.scene)['isolated'], 0)

    def test_eye_view_layers_exclude_only_external_collections_and_restore_safely(self):
        # 插件自有集合（含自定义名称但内含角色对象/插件主光的集合）
        col_builtin_col = self.cols.new('Collection')
        col_eye = self.cols.new('Eye')
        col_hair = self.cols.new('Hair')
        col_ctrl = self.cols.new('ZZZ_控制与灯光_102ab1f4')
        col_custom_char = self.cols.new('自定义角色组')
        col_custom_char.objects.link(self.char_mesh)
        col_custom_sun = self.cols.new('自定义灯光组')
        col_custom_sun_sub = self.cols.new('子灯光组')
        col_custom_sun_sub.objects.link(self.sun)
        col_custom_sun.children.link(col_custom_sun_sub)

        # 纯外部场景集合（含一个用户原本就已排除的草稿集合）
        col_room = self.cols.new('模型')
        col_fog = self.cols.new('体积雾')
        col_draft = self.cols.new('已关闭草稿')

        def make_lcs(draft_excluded=True, hair_excluded=True):
            return [
                _FakeLayerCollection(col_builtin_col, exclude=False),
                _FakeLayerCollection(col_eye, exclude=False),
                _FakeLayerCollection(col_hair, exclude=hair_excluded),
                _FakeLayerCollection(col_ctrl, exclude=False),
                _FakeLayerCollection(col_custom_char, exclude=False),
                _FakeLayerCollection(col_custom_sun, exclude=False),
                _FakeLayerCollection(col_room, exclude=False),
                _FakeLayerCollection(col_fog, exclude=False),
                _FakeLayerCollection(col_draft, exclude=draft_excluded),
            ]

        eye_lcs = make_lcs(draft_excluded=True, hair_excluded=True)
        member_eye_lcs = make_lcs(draft_excluded=True, hair_excluded=True)
        main_lcs = make_lcs(draft_excluded=False, hair_excluded=False)
        self.scene.view_layers = [
            _FakeViewLayer('ViewLayer', main_lcs),
            _FakeViewLayer('Eye', eye_lcs),
            _FakeViewLayer('ZZZ_Eye_member2', member_eye_lcs),
        ]

        info0 = self.lighting.inspect_scene_lights(self.scene)
        self.assertEqual(info0['eye_external_total'], 3)
        self.assertEqual(info0['eye_external_excluded'], 1)

        iso = self.lighting.isolate_scene_lights(self.scene)
        self.assertEqual(iso['eye_excluded'], 3)

        info1 = self.lighting.inspect_scene_lights(self.scene)
        self.assertEqual(info1['eye_external_total'], 3)
        self.assertEqual(info1['eye_external_excluded'], 3)

        # ViewLayer 主视图层完全不受影响
        for lc in main_lcs:
            self.assertFalse(lc.exclude)

        # 两个 Eye 视图层里仅纯外部集合被排除，插件与含角色/主光的自定义集合全部保留
        for lcs in (eye_lcs, member_eye_lcs):
            by_name = {lc.collection.name: lc.exclude for lc in lcs}
            self.assertFalse(by_name['Collection'])
            self.assertFalse(by_name['Eye'])
            self.assertTrue(by_name['Hair'])  # 原有状态不动
            self.assertFalse(by_name['ZZZ_控制与灯光_102ab1f4'])
            self.assertFalse(by_name['自定义角色组'])
            self.assertFalse(by_name['自定义灯光组'])
            self.assertTrue(by_name['模型'])
            self.assertTrue(by_name['体积雾'])
            self.assertTrue(by_name['已关闭草稿'])

        res = self.lighting.restore_scene_lights(self.scene)
        self.assertEqual(res['eye_restored'], 2)
        self.assertNotIn('zzz_eye_excluded_cols', self.scene)

        # 仅恢复插件排除的集合，用户原本排除的草稿集合保持排除
        for lcs in (eye_lcs, member_eye_lcs):
            by_name = {lc.collection.name: lc.exclude for lc in lcs}
            self.assertFalse(by_name['模型'])
            self.assertFalse(by_name['体积雾'])
            self.assertTrue(by_name['已关闭草稿'])
            self.assertTrue(by_name['Hair'])


if __name__ == '__main__':
    unittest.main()
