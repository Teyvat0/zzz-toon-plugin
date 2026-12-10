# SPDX-License-Identifier: GPL-3.0-or-later
"""参考 FBX → PMX 空间投射工具单元测试。"""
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

from zzz_mmd_toon.mmd import fbx_transfer
from zzz_mmd_toon.shader import outline_geometry


class TestFBXTransfer(unittest.TestCase):
    def test_ref_name_exclusion_filter(self):
        self.assertTrue(fbx_transfer._is_excluded_ref_name('Char_HairShadow_Mesh'))
        self.assertTrue(fbx_transfer._is_excluded_ref_name('Weapon_Sword_01'))
        self.assertTrue(fbx_transfer._is_excluded_ref_name('Prop_Phone'))
        self.assertFalse(fbx_transfer._is_excluded_ref_name('Avatar_Body'))
        self.assertFalse(fbx_transfer._is_excluded_ref_name('Avatar_Hair'))

    def test_rejects_already_configured_model(self):
        class _ConfiguredRoot(dict):
            mmd_type = 'ROOT'

        root = _ConfiguredRoot(zzz_run='{"owner":"x"}')
        with self.assertRaisesRegex(RuntimeError, '已经配置过'):
            fbx_transfer.transfer_from_fbx(None, root, 'dummy.fbx')

    def test_outline_geometry_reads_projected_attributes_conditionally(self):
        src = Path(outline_geometry.__file__).read_text(encoding='utf-8')
        for token in (
            '_capture_rebuilt_smooth_normal',
            'GeometryNodeFaceOfCorner',
            'GeometryNodeCornersOfFace',
            'GeometryNodeVertexOfCorner',
            'GeometryNodeFieldAtIndex',
            'FBX_SMOOTH_NORMAL_LOCAL_ATTR',
            'FBX_OUTLINE_WIDTH_MASK_ATTR',
            'FBX_OUTLINE_ZOFFSET_MASK_ATTR',
        ):
            self.assertIn(token, src)


if __name__ == '__main__':
    unittest.main()
