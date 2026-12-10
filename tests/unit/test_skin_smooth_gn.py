# SPDX-License-Identifier: GPL-3.0-or-later
"""近景皮肤轮廓平滑（Phong Tessellation GN）单元测试。"""
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0')
    _bpy.types = types.SimpleNamespace()
    sys.modules['bpy'] = _bpy
_bpy_mod = sys.modules['bpy']
if not hasattr(_bpy_mod, 'types'):
    _bpy_mod.types = types.SimpleNamespace()
for _cls_name in ('Operator', 'Panel', 'UIList', 'PropertyGroup', 'AddonPreferences'):
    if not hasattr(_bpy_mod.types, _cls_name):
        setattr(_bpy_mod.types, _cls_name, type(_cls_name, (), {}))
if 'bpy.props' not in sys.modules:
    _props = types.ModuleType('bpy.props')
    for _fn in ('BoolProperty', 'StringProperty', 'FloatProperty', 'IntProperty',
                'EnumProperty', 'FloatVectorProperty', 'CollectionProperty', 'PointerProperty'):
        setattr(_props, _fn, lambda **kw: kw)
    sys.modules['bpy.props'] = _props
if 'mathutils' not in sys.modules:
    _mu = types.ModuleType('mathutils')
    _mu.Vector = lambda v=(0, 0, 0): tuple(v)
    _mu.Matrix = type('Matrix', (), {})
    _mu.Euler = lambda v=(0, 0, 0): tuple(v)
    sys.modules['mathutils'] = _mu
if 'bmesh' not in sys.modules:
    sys.modules['bmesh'] = types.ModuleType('bmesh')
if 'bpy_extras' not in sys.modules:
    _be = types.ModuleType('bpy_extras')
    _be_obj = types.ModuleType('bpy_extras.object_utils')
    _be_obj.world_to_camera_view = lambda *a, **k: (0.5, 0.5, 1.0)
    _be.object_utils = _be_obj
    sys.modules['bpy_extras'] = _be
    sys.modules['bpy_extras.object_utils'] = _be_obj

from zzz_mmd_toon import application, workflow
from zzz_mmd_toon.shader import skin_smooth_gn


class TestSkinSmoothGN(unittest.TestCase):
    def test_module_and_pipeline_wiring_contract(self):
        src = Path(skin_smooth_gn.__file__).read_text(encoding='utf-8')
        # 确认核心 Phong Tessellation + 原法线保真回写 + 零开销开关直通
        for token in (
            'GeometryNodeMergeByDistance',
            'GeometryNodeSampleNearest',
            'GeometryNodeSampleIndex',
            'GeometryNodeCaptureAttribute',
            'GeometryNodeSubdivideMesh',
            'GeometryNodeSetPosition',
            'GeometryNodeSetMeshNormal',
            "set_nrm.mode = 'FREE'",
            "set_nrm.domain = 'CORNER'",
            'GeometryNodeSwitch',
            'zzz_editable_inputs',
        ):
            self.assertIn(token, src)

        app_src = Path(application.__file__).read_text(encoding='utf-8')
        # 确认皮肤平滑修改器挂接在描边修改器之前
        self.assertLess(
            app_src.index('skin_smooth_gn.attach('),
            app_src.index('outline_geometry.attach('),
        )

        wf_src = Path(workflow.__file__).read_text(encoding='utf-8')
        self.assertIn('skin_smooth=_skin_smooth', wf_src)
        self.assertIn('skin_smooth_strength=_skin_smooth_strength', wf_src)

    def test_read_and_set_scene_state(self):
        class _Socket:
            def __init__(self, name, identifier):
                self.in_out = 'INPUT'
                self.name = name
                self.identifier = identifier

        class _Tree(dict):
            def __init__(self, owner):
                super().__init__(zzz_owner=owner, zzz_role='skin_smooth')
                self.interface = types.SimpleNamespace(
                    items_tree=[
                        _Socket(skin_smooth_gn.ENABLE_SOCKET, 'Socket_2'),
                        _Socket(skin_smooth_gn.STRENGTH_SOCKET, 'Socket_3'),
                    ]
                )

        class _Mod(dict):
            def __init__(self, tree):
                super().__init__(Socket_2=0, Socket_3=0.65)
                self.type = 'NODES'
                self.node_group = tree

        tree = _Tree('owner1')
        mod = _Mod(tree)
        tagged = []
        ob = types.SimpleNamespace(type='MESH', modifiers=[mod], update_tag=lambda: tagged.append(True))
        scene = types.SimpleNamespace(get=lambda k, d=None: 'owner1' if k == 'zzz_owner' else d, objects=[ob])

        self.assertEqual(skin_smooth_gn.read_scene_state(scene), {'enabled': False, 'strength': 0.65})
        ok = skin_smooth_gn.set_scene_state(scene, enabled=True, strength=0.8)
        self.assertTrue(ok)
        self.assertEqual(skin_smooth_gn.read_scene_state(scene), {'enabled': True, 'strength': 0.8})
        self.assertTrue(tagged)


if __name__ == '__main__':
    unittest.main()
