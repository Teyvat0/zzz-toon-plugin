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

    def test_project_normals_to_local_frame_matches_scalar_reference(self):
        import numpy as np

        v_co = np.array([
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 1.0, 0.0],
            [2.0, 0.0, 0.0],
        ], dtype=np.float32)
        # 面 0：三角形；面 1：四边形；面 2：零法线退化面；面 3：零长边退化面
        lv = np.array([0, 1, 2, 0, 1, 4, 2, 0, 1, 3, 0, 0, 5], dtype=np.int32)
        ls = np.array([0, 3, 7, 10], dtype=np.int32)
        lt = np.array([3, 4, 3, 3], dtype=np.int32)
        f_nrm = np.array([
            [0.0, 0.0, 1.0],
            [0.1, -0.2, 0.97],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
        ], dtype=np.float32)
        rng = np.random.default_rng(7)
        ref_nrm = rng.normal(size=(len(lv), 3)).astype(np.float32)
        ref_nrm[4] = 0.0  # 单条零法线 loop 兜底 (0, 0, 1)

        # 标量参考实现（与旧循环等价）
        expected = np.zeros((len(lv), 3), dtype=np.float32)
        expected[:, 2] = 1.0
        for pi in range(len(ls)):
            start, tot = int(ls[pi]), int(lt[pi])
            if tot < 3:
                continue
            e1 = v_co[lv[start + 1]] - v_co[lv[start]]
            e1_len = float(np.linalg.norm(e1))
            nf = f_nrm[pi]
            nf_len = float(np.linalg.norm(nf))
            if e1_len < 1e-7 or nf_len < 1e-7:
                continue
            e1 = e1 / e1_len
            nf = nf / nf_len
            e2 = np.cross(nf, e1)
            e2_len = float(np.linalg.norm(e2))
            if e2_len < 1e-7:
                continue
            e2 = e2 / e2_len
            e1 = np.cross(e2, nf)
            seg = ref_nrm[start:start + tot]
            norms = np.linalg.norm(seg, axis=1, keepdims=True)
            valid = (norms[:, 0] > 1e-6) & np.isfinite(norms[:, 0])
            if not np.any(valid):
                continue
            unit = np.where(valid[:, None], seg / np.where(norms > 1e-6, norms, 1.0), nf[None, :])
            expected[start:start + tot, 0] = unit @ e1
            expected[start:start + tot, 1] = unit @ e2
            expected[start:start + tot, 2] = unit @ nf

        got = fbx_transfer._project_normals_to_local_frame(v_co, lv, ls, lt, f_nrm, ref_nrm)
        np.testing.assert_allclose(got, expected, atol=1e-6)
        # 退化面 2、3 和零法线 loop 4 必须是 (0, 0, 1)
        np.testing.assert_allclose(got[4], [0.0, 0.0, 1.0], atol=1e-6)
        np.testing.assert_allclose(got[7:13], np.tile([0.0, 0.0, 1.0], (6, 1)), atol=1e-6)

    def test_decode_outline_vertex_colors_handles_neutral_and_all_one_g(self):
        import numpy as np

        # 全 G=1.0 常量默认层 -> ZOffsetMask 全归零；R=0.5 -> 1.0x
        all_one = np.array([[0.5, 1.0, 0.0, 1.0], [0.25, 1.0, 0.0, 1.0]], dtype=np.float32)
        w1, z1 = fbx_transfer._decode_outline_vertex_colors(all_one)
        np.testing.assert_allclose(w1, [1.0, 0.5], atol=1e-6)
        np.testing.assert_allclose(z1, [0.0, 0.0], atol=1e-6)

        # 局部 G 渐变：0.5 中性基准归零，0.75 -> 0.5，1.0 -> 1.0
        grad = np.array([[0.0, 0.5, 0.0, 1.0], [0.5, 0.75, 0.0, 1.0], [1.0, 1.0, 0.0, 1.0]], dtype=np.float32)
        w2, z2 = fbx_transfer._decode_outline_vertex_colors(grad)
        np.testing.assert_allclose(w2, [0.0, 1.0, 2.0], atol=1e-6)
        np.testing.assert_allclose(z2, [0.0, 0.5, 1.0], atol=1e-6)


if __name__ == '__main__':
    unittest.main()
