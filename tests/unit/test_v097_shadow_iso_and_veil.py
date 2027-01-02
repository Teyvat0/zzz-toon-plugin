# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.7 多人角色不互投阴影与轻眼透（零 ViewLayer 肤色析出）单测。"""
import ast
import json
import types
import unittest
from pathlib import Path
from unittest import mock

from zzz_mmd_toon.core import characters, constants, validation
from zzz_mmd_toon.scene import lighting

ROOT = Path(__file__).resolve().parents[2]


class _FakeMat4:
    def __init__(self, values):
        self.values = list(values)
        self.identity_called = False

    def identity(self):
        self.identity_called = True
        self.values = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]

    def inverted(self):
        return _FakeMat4([-x for x in self.values])


class _FakeCollection:
    def __init__(self, name):
        self.name = name
        self.objects = _FakeObjectCollection()
        self.children = _FakeChildCollection()
        self.collection_children = []
        self._props = {}

    def __setitem__(self, k, v):
        self._props[k] = v

    def __getitem__(self, k):
        return self._props[k]

    def get(self, k, default=None):
        return self._props.get(k, default)


class _FakeObjectCollection:
    def __init__(self):
        self._items = []

    def __iter__(self):
        return iter(self._items)

    def link(self, ob):
        if ob not in self._items:
            self._items.append(ob)

    def unlink(self, ob):
        self._items.remove(ob)


class _FakeChildCollection:
    def __init__(self):
        self._items = {}

    def get(self, name):
        return self._items.get(name)

    def link(self, col):
        self._items[col.name] = col

    def unlink(self, col):
        self._items.pop(col.name, None)

    def __iter__(self):
        return iter(self._items.values())


class _FakeObj(dict):
    def __init__(self, name, obj_type='LIGHT', data=None):
        super().__init__()
        self.name = name
        self.type = obj_type
        self.data = data
        self.parent = None
        self.location = (0, 0, 0)
        self.rotation_euler = (0, 0, 0)
        self.hide_select = False
        self.hide_render = False
        self.matrix_world = _FakeMat4([2] * 16)
        self.matrix_parent_inverse = _FakeMat4([3] * 16)
        self.light_linking = types.SimpleNamespace(receiver_collection=None, blocker_collection=None)

    def as_pointer(self):
        return id(self)

    def __hash__(self):
        return id(self)


class _FakeSocket:
    def __init__(self, name, node, default_value=0.0, is_output=False):
        self.name = name
        self.identifier = name
        self.node = node
        self.default_value = default_value
        self.is_output = is_output
        self.links = []

    @property
    def is_linked(self):
        return bool(self.links)

    def as_pointer(self):
        return id(self)

    def __hash__(self):
        return id(self)


class _FakeNode:
    def __init__(self, name, bl_idname, node_type, tree, *, node_tree=None, is_active_output=True):
        self.name = name
        self.bl_idname = bl_idname
        self.type = node_type
        self.id_data = tree
        self.node_tree = node_tree
        self.is_active_output = is_active_output
        self.inputs = _SocketMap()
        self.outputs = _SocketMap()


class _SocketMap(list):
    def get(self, name, default=None):
        return next((s for s in self if s.name == name), default)

    def __getitem__(self, key):
        if isinstance(key, str):
            res = self.get(key)
            if res is None:
                raise KeyError(key)
            return res
        return super().__getitem__(key)


class _FakeTree(dict):
    def __init__(self, nodes=None):
        super().__init__()
        self.nodes = _NodeMap(nodes or [])
        self.links = []

    def link(self, from_sock, to_sock):
        lk = types.SimpleNamespace(from_node=from_sock.node, from_socket=from_sock, to_node=to_sock.node, to_socket=to_sock)
        self.links.append(lk)
        from_sock.links.append(lk)
        to_sock.links.append(lk)
        return lk

    def as_pointer(self):
        return id(self)

    def __hash__(self):
        return id(self)


class _NodeMap(list):
    def get(self, name, default=None):
        return next((n for n in self if n.name == name), default)


class TestV097ShadowIsoAndVeil(unittest.TestCase):
    def test_version_supports_097(self):
        self.assertIn('0.9.7', characters._RUN_VERSIONS)
        from zzz_mmd_toon import bl_info
        self.assertGreaterEqual(bl_info['version'], (0, 9, 7))

    def test_character_shadow_isolation_api_and_custom_ll_guard(self):
        src = (ROOT / 'zzz_mmd_toon' / 'scene' / 'lighting.py').read_text(encoding='utf-8')
        self.assertIn('def sync_character_shadow_isolation(', src)
        self.assertIn('def character_shadow_isolation_status(', src)
        self.assertIn('skipped_custom_ll', src)
        self.assertIn('char_env_projector', src)
        self.assertIn('blocker_collection', src)
        ast.parse(src)

    def test_character_shadow_isolation_sets_identity_parent_inverse(self):
        key_data = types.SimpleNamespace(type='SUN', energy=3.0)
        key = _FakeObj('KeySun', 'LIGHT', data=key_data)
        char_mesh = _FakeObj('HeroBody', 'MESH')
        char_mesh['zzz_owner'] = 'a' * 32
        proj = _FakeObj('ZZZ_环境投影太阳_aaaaaaaa', 'LIGHT', data=key_data)
        cols = {}

        class _FakeCols(dict):
            def new(self, name):
                c = _FakeCollection(name)
                self[name] = c
                return c

        class _FakeScene(dict):
            def __init__(self, objects, collection):
                super().__init__(zzz_owner='a' * 32)
                self.objects = objects
                self.collection = collection

        scene_col = _FakeCollection('Scene Collection')
        scene = _FakeScene([key, char_mesh, proj], scene_col)
        fake_bpy = types.SimpleNamespace(
            data=types.SimpleNamespace(
                collections=_FakeCols(cols),
                objects={'ZZZ_环境投影太阳_aaaaaaaa': proj},
            )
        )
        with mock.patch.object(lighting, 'bpy', fake_bpy), \
                mock.patch.object(lighting, 'group_for', return_value={'default_key': key}), \
                mock.patch.object(lighting, 'current', return_value=key):
            res = lighting.sync_character_shadow_isolation(scene, True)
        self.assertEqual(res['status'], 'enabled')
        self.assertTrue(proj.matrix_parent_inverse.identity_called)
        self.assertEqual(proj.parent, key)

    def test_managed_light_veil_validation_folds_cleanly_and_fails_closed(self):
        owner = 'b' * 32
        tree = _FakeTree()
        wrapper_tree = _FakeTree()
        wrapper_tree['zzz_editable_inputs'] = '{}'
        wrapper = _FakeNode('ZZZ_GameEnhancement', 'ShaderNodeGroup', 'GROUP', tree, node_tree=wrapper_tree)
        wrapper.outputs.append(_FakeSocket('Shader', wrapper, is_output=True))
        out = _FakeNode('Material Output', 'ShaderNodeOutputMaterial', 'OUTPUT_MATERIAL', tree, is_active_output=True)
        out.inputs.append(_FakeSocket('Surface', out))
        tree.nodes.extend([wrapper, out])
        tree.link(wrapper.outputs['Shader'], out.inputs['Surface'])

        veil_tree = _FakeTree()
        veil_tree['zzz_toon_role'] = 'ZZZ_LightVeil'
        veil_tree['zzz_owner'] = owner
        veil_tree['zzz_version'] = '2'
        veil = _FakeNode(constants.LIGHT_VEIL_NODE, 'ShaderNodeGroup', 'GROUP', tree, node_tree=veil_tree)
        veil.inputs.append(_FakeSocket('Shader', veil))
        veil.inputs.append(_FakeSocket('Base Color', veil))
        veil.inputs.append(_FakeSocket('Strength', veil, default_value=0.45))
        veil.outputs.append(_FakeSocket('Shader', veil, is_output=True))

        mat = {
            'preview_role': 'hair',
            'zzz_owner': owner,
            'zzz_veil_prev_state': json.dumps({
                'surface_render_method': 'DITHERED',
                'use_backface_culling': False,
            }),
        }
        mat_obj = types.SimpleNamespace(
            node_tree=tree,
            surface_render_method='BLENDED',
            use_backface_culling=False,
            get=mat.get,
        )

        # 未挂接时直接返回 None
        self.assertIsNone(validation._managed_light_veil(mat_obj))

        # 合法挂接后能识别并还原原混合模式/直连关系
        tree.links.clear()
        wrapper.outputs['Shader'].links.clear()
        out.inputs['Surface'].links.clear()
        tree.nodes.append(veil)
        tree.link(wrapper.outputs['Shader'], veil.inputs['Shader'])
        tree.link(veil.outputs['Shader'], out.inputs['Surface'])
        info = validation._managed_light_veil(mat_obj)
        self.assertIsNotNone(info)
        self.assertEqual(info[1], wrapper)
        self.assertEqual(info[3], out)
        self.assertEqual(info[5], 'DITHERED')
        self.assertEqual(info[6], False)

        # 篡改 owner 或 Strength 越界时必须 fail-closed 返回 None
        veil_tree['zzz_owner'] = 'c' * 32
        self.assertIsNone(validation._managed_light_veil(mat_obj))
        veil_tree['zzz_owner'] = owner
        veil.inputs['Strength'].default_value = 1.5
        self.assertIsNone(validation._managed_light_veil(mat_obj))
        veil.inputs['Strength'].default_value = 0.45
        del mat['zzz_veil_prev_state']
        self.assertIsNone(validation._managed_light_veil(mat_obj))

    def test_hair_veil_module_contracts(self):
        self.assertEqual(constants.LIGHT_VEIL_NODE, 'ZZZ_LightVeil')
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'hair_veil.py').read_text(encoding='utf-8')
        self.assertIn('def apply_light_veil(', src)
        self.assertIn('def set_light_veil_strength(', src)
        self.assertIn('zzz_veil_prev_state', src)
        self.assertIn('transparency_overlap=False', src)
        self.assertNotIn("'ShaderNodeShaderToRGB'", src)  # 严禁依赖 ShaderToRGB 节点导致覆盖率异常
        ast.parse(src)

    def test_eye_through_mode_ui_options(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'state.py').read_text(encoding='utf-8')
        for token in ('HIGH_PRECISION', 'LIGHTWEIGHT', 'OFF', 'prevent_inter_char_shadow', 'carry_slot_tweaks'):
            self.assertIn(token, src)


if __name__ == '__main__':
    unittest.main()
