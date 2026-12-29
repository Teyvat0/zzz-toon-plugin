# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.4 纯 NumPy 3D 几何 JFA 16-bit 双通道脸部 SDF 烘焙内核单元测试。"""
from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = bpy_stub

from zzz_mmd_toon.shader import face_sdf_baker, pmx_materials  # noqa: E402


def _build_synthetic_anime_face(
    nx: int = 36,
    ny: int = 36,
    *,
    uv_box: tuple[float, float, float, float] = (0.55, 0.95, 0.55, 0.95),
    asymmetric_uv: bool = True,
    yaw_deg: float = 0.0,
) -> tuple[face_sdf_baker.FaceGeometry, dict]:
    """合成标准 3D 动漫脸网格（面朝 -Y，头顶 +Z，含隆起鼻尖、左右眼窝凹陷、唇缝凹槽与下巴）。

    默认将 UV 故意偏心放置到右上角大合图区间 [0.55, 0.95] 且做非对称拉伸。
    """
    u_min, u_max, v_min, v_max = uv_box
    xs_n = np.linspace(-1.0, 1.0, nx, dtype=np.float64)
    ys_n = np.linspace(-1.0, 1.0, ny, dtype=np.float64)
    gx, gy = np.meshgrid(xs_n, ys_n)  # (ny, nx)

    # 基础脸型：宽度 ~0.18m，高度 ~0.22m，下颌向底部收窄
    jaw_taper = 1.0 - 0.34 * (np.maximum(-0.2 - gy, 0.0) / 0.8) ** 1.6
    wx = gx * 0.090 * jaw_taper
    wz = gy * 0.110

    # 前凸椭球基底（面朝 -Y，所以更靠前 = y 更小）
    r2 = np.clip((gx * 0.95) ** 2 + (gy * 0.92) ** 2, 0.0, 1.35)
    depth_front = 0.070 * np.sqrt(np.maximum(1.0 - 0.72 * r2, 0.04))

    # 隆起鼻梁与鼻尖：归一化 y ≈ 0.36 -> gy = 2*0.36 - 1 = -0.28
    nose_gy = -0.28
    nose_tip = 0.028 * np.exp(-((gx / 0.12) ** 2 + ((gy - nose_gy) / 0.11) ** 2))
    nose_bridge = 0.014 * np.exp(-((gx / 0.10) ** 2 + ((gy - (nose_gy + 0.16)) / 0.22) ** 2))

    # 左右对称眼窝凹陷：归一化 y ≈ 0.50 -> gy = 0.00，x ≈ ±0.42
    eye_gy = 0.02
    eye_gx = 0.42
    eye_l = 0.017 * np.exp(-(((gx + eye_gx) / 0.17) ** 2 + ((gy - eye_gy) / 0.13) ** 2))
    eye_r = 0.017 * np.exp(-(((gx - eye_gx) / 0.17) ** 2 + ((gy - eye_gy) / 0.13) ** 2))

    # 嘴唇微凹缝：归一化 y ≈ 0.22 -> gy = -0.56
    mouth_gy = -0.56
    mouth_dip = 0.008 * np.exp(-((gx / 0.22) ** 2 + ((gy - mouth_gy) / 0.055) ** 2))

    # 面朝 -Y（越大越凸向 -Y）
    wy = -(depth_front + nose_tip + nose_bridge - eye_l - eye_r - mouth_dip)

    verts = np.stack([wx.ravel(), wy.ravel(), wz.ravel()], axis=1)

    if abs(yaw_deg) > 1e-6:
        rad = math.radians(yaw_deg)
        c, s = math.cos(rad), math.sin(rad)
        rot_z = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        verts = verts @ rot_z.T

    # 网格 UV：故意偏心大合图 + 可选非对称水平拉伸（u_warp != linear）
    u_lin = 0.5 * (gx + 1.0)
    v_lin = 0.5 * (gy + 1.0)
    if asymmetric_uv:
        # 非对称弯曲：左半与右半在 UV 中占宽不同，传统 1-u 镜像必定完全错位
        u_warped = np.power(np.clip(u_lin, 0.0, 1.0), 0.78)
        v_warped = np.power(np.clip(v_lin, 0.0, 1.0), 1.08)
    else:
        u_warped = u_lin
        v_warped = v_lin
    uv_u = u_min + u_warped * (u_max - u_min)
    uv_v = v_min + v_warped * (v_max - v_min)
    uv_grid = np.stack([uv_u.ravel(), uv_v.ravel()], axis=1)

    tris = []
    for j in range(ny - 1):
        row0 = j * nx
        row1 = (j + 1) * nx
        for i in range(nx - 1):
            a = row0 + i
            b = row0 + i + 1
            c_idx = row1 + i + 1
            d = row1 + i
            tris.append((a, b, c_idx))
            tris.append((a, c_idx, d))
    tris_arr = np.asarray(tris, dtype=np.int32)
    uvs_arr = uv_grid[tris_arr]  # (T, 3, 2)

    truth = {
        'nose_y_norm': 0.5 * (nose_gy + 1.0),   # 0.36
        'eye_y_norm': 0.5 * (eye_gy + 1.0),     # 0.51
        'mouth_y_norm': 0.5 * (mouth_gy + 1.0), # 0.22
        'uv_box': uv_box,
    }
    geom = face_sdf_baker.FaceGeometry(
        verts_world=verts,
        triangles=tris_arr,
        uvs=uvs_arr,
    )
    return geom, truth


class _FakeSocket:
    def __init__(self, name, default=0.0):
        self.name = name
        self.default_value = default
        self.links = []

    @property
    def is_linked(self):
        return bool(self.links)


class _FakeNode:
    def __init__(self, bl_idname):
        self.bl_idname = bl_idname
        self.name = bl_idname
        self.label = bl_idname
        self._location = types.SimpleNamespace(x=0.0, y=0.0)
        self.width = 140.0
        self.image = None
        self.extension = 'REPEAT'
        self.uv_map = ''
        self.blend_type = 'MIX'
        self.operation = 'ADD'
        self.clamp = False
        self.aov_name = ''
        self.node_tree = None
        self._inputs = {}
        self._outputs = {}
        self._init_sockets(bl_idname)

    def _init_sockets(self, bl_idname):
        if bl_idname == 'ShaderNodeTexImage':
            self._inputs = {'Vector': _FakeSocket('Vector')}
            self._outputs = {'Color': _FakeSocket('Color'), 'Alpha': _FakeSocket('Alpha')}
        elif bl_idname == 'ShaderNodeSeparateColor':
            self._inputs = {0: _FakeSocket('Color'), 'Color': _FakeSocket('Color')}
            self._outputs = {
                0: _FakeSocket('Red'),
                1: _FakeSocket('Green'),
                2: _FakeSocket('Blue'),
                'Red': _FakeSocket('Red'),
                'Green': _FakeSocket('Green'),
                'Blue': _FakeSocket('Blue'),
            }
        elif bl_idname == 'ShaderNodeUVMap':
            self._outputs = {'UV': _FakeSocket('UV')}
        elif bl_idname == 'ShaderNodeVectorMath':
            self._inputs = {0: _FakeSocket('V0'), 1: _FakeSocket('V1'), 2: _FakeSocket('V2')}
            self._outputs = {'Vector': _FakeSocket('Vector'), 0: _FakeSocket('Vector')}
        elif bl_idname == 'ShaderNodeMixRGB':
            self._inputs = {0: _FakeSocket('Fac', 0.5), 1: _FakeSocket('C1'), 2: _FakeSocket('C2')}
            self._outputs = {0: _FakeSocket('Color'), 'Color': _FakeSocket('Color')}
        elif bl_idname == 'ShaderNodeMath':
            self._inputs = {0: _FakeSocket('V0', 1.0), 1: _FakeSocket('V1', 1.0)}
            self._outputs = {0: _FakeSocket('Value'), 'Value': _FakeSocket('Value')}
        elif bl_idname == 'ShaderNodeOutputMaterial':
            self._inputs = {'Surface': _FakeSocket('Surface')}
        elif bl_idname == 'ShaderNodeGroup':
            # 为 Outline / Core 预置所有可能访问的输入端口
            names = [
                'Domain', 'Model Scale', 'Base Color', 'Alpha',
                'Shallow Tint', 'Deep Tint', 'Skin Mask', 'Albedo Purify', 'Softness',
                'Light Edge', 'Shadow Depth', 'Glow Amount', 'Terminator Glow',
                'Spec Mask', 'Glossiness', 'Spec Size', 'Spec Soft', 'Metal', 'Chrome',
                'Chrome Tint', 'Metal Diffuse Darken', 'Saturation', 'Stocking Amount',
                'Stocking Density', 'Stocking Skin Color', 'Stocking Power',
                'Additive Mode', 'Rim Strength', 'Rim AOV Strength', 'Tone Curve',
                'Emission Strength', 'Nose Line', 'Face Spec Mask', 'Face Mask',
                'Face Edge', 'Face Edge Mirror', 'Face SDF', 'Face SDF Mirror',
                'Face Normal Mix', 'Face Ellipsoid Blend', 'Face Soft', 'Nose Shade',
                'Receive Shadow', 'OtherDataTex', 'OutlineColor', 'OutlineColor2',
                'OutlineColor3', 'OutlineColor4', 'OutlineColor5',
            ]
            self._inputs = {n: _FakeSocket(n, 0.0) for n in names}
            self._outputs = {'Shader': _FakeSocket('Shader')}

    @property
    def location(self):
        return self._location

    @location.setter
    def location(self, val):
        if isinstance(val, (tuple, list)) and len(val) >= 2:
            self._location = types.SimpleNamespace(x=float(val[0]), y=float(val[1]))
        else:
            self._location = val

    @property
    def inputs(self):
        return self._inputs

    @property
    def outputs(self):
        return self._outputs


class _FakeNodes(list):
    def new(self, bl_idname):
        n = _FakeNode(bl_idname)
        self.append(n)
        return n

    def clear(self):
        super().clear()

    def get(self, name):
        for n in self:
            if n.name == name:
                return n
        return None


class _FakeLinks(list):
    def new(self, src, dst):
        link = types.SimpleNamespace(from_socket=src, to_socket=dst)
        self.append(link)
        dst.links.append(link)
        return link


class _FakeImage(dict):
    def __init__(self, name, width, height, alpha=True, float_buffer=False, is_data=False):
        super().__init__()
        self.name = name
        self.size = (width, height)
        self.channels = 4
        self.float_buffer = bool(float_buffer)
        self.is_data = bool(is_data)
        self.colorspace_settings = types.SimpleNamespace(name='sRGB')
        self.alpha_mode = 'STRAIGHT'
        self._buf = np.zeros(width * height * 4, dtype=np.float32)
        self.pixels = self
        self.packed_files = []
        self.users = 1

    def foreach_set(self, seq):
        self._buf = np.asarray(seq, dtype=np.float32).copy()

    def foreach_get(self, out):
        out[:] = self._buf

    def __len__(self):
        return len(self._buf)

    def update(self):
        pass

    def pack(self):
        self.packed_files = [True]


class _FakeCollection(list):
    def get(self, name):
        for item in self:
            if getattr(item, 'name', None) == name:
                return item
        return None

    def new(self, name, **kwargs):
        if 'width' in kwargs:
            obj = _FakeImage(name, **kwargs)
        else:
            obj = _FakeMaterial(name)
        self.append(obj)
        return obj

    def remove(self, item, do_unlink=False):
        if item in self:
            super().remove(item)


class _FakeMaterial(dict):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.use_nodes = True
        self.node_tree = types.SimpleNamespace(nodes=_FakeNodes(), links=_FakeLinks())
        self.mmd_material = types.SimpleNamespace(
            is_double_sided=False,
            sphere_texture_type='0',
            enabled_toon_edge=True,
        )

    def as_pointer(self):
        return id(self)


def _geom_to_fake_mesh_obj(geom: face_sdf_baker.FaceGeometry, mat):
    """把 FaceGeometry 包装成最小 Duck-Typed Blender Mesh Object，供 pmx_materials 集成测试。"""
    verts = [types.SimpleNamespace(co=tuple(v.tolist())) for v in geom.verts_world]
    polys = []
    uv_data = []
    loop_cursor = 0
    for ti, tri in enumerate(geom.triangles):
        l_idxs = (loop_cursor, loop_cursor + 1, loop_cursor + 2)
        loop_cursor += 3
        for k in range(3):
            uv_data.append(types.SimpleNamespace(uv=tuple(geom.uvs[ti, k].tolist())))
        polys.append(
            types.SimpleNamespace(
                material_index=0,
                vertices=tuple(int(x) for x in tri),
                loop_indices=l_idxs,
                normal=None,
            )
        )
    uv_layer = types.SimpleNamespace(name='UVMap', data=uv_data)
    uv_layers = types.SimpleNamespace(active=uv_layer)
    mesh = types.SimpleNamespace(
        vertices=verts,
        polygons=polys,
        uv_layers=uv_layers,
        materials=[mat],
    )
    return types.SimpleNamespace(type='MESH', data=mesh, matrix_world=None, parent=None)


class FaceSdfBakerCoreTests(unittest.TestCase):
    def setUp(self):
        face_sdf_baker.clear_cache()

    def test_landmarks_jfa_features_and_monotonicity(self):
        """验证五官地标精度、JFA 距离场左右单调性、眼角倒三角与水滴鼻影特征。"""
        geom, truth = _build_synthetic_anime_face(nx=36, ny=36, asymmetric_uv=True)
        aligned = face_sdf_baker.align_face_geometry(geom)
        self.assertIsNotNone(aligned)

        lm = face_sdf_baker.detect_face_landmarks(aligned)
        self.assertAlmostEqual(lm['ny'], truth['nose_y_norm'], delta=0.045)
        self.assertGreater(lm['eye_bot_y'], lm['ny'] + 0.02)
        self.assertLess(lm['mouth_y'], lm['ny'] - 0.04)
        self.assertLess(lm['chin_y'], lm['mouth_y'])
        self.assertIn('eye_concavity', lm['eye_src'])

        ltr_frames, rtl_frames, sweep_meta = face_sdf_baker.build_sweep_keyframes(aligned, lm)
        self.assertEqual(len(ltr_frames), 13)
        self.assertEqual(len(rtl_frames), 13)

        size = 256
        thr_ltr = face_sdf_baker.compile_sweep_threshold(ltr_frames, face_sdf_baker.LTR, size)
        self.assertEqual(thr_ltr.shape, (size, size))
        self.assertTrue(np.isfinite(thr_ltr).all())
        self.assertTrue((thr_ltr >= 0.0).all() and (thr_ltr <= 1.0).all())

        # 左右主趋势单调性：右半脸均值显著大于左半脸，且沿中颊水平行整体递增
        mid_row = int(round((lm['ny'] + 0.02) * (size - 1)))
        self.assertGreater(float(thr_ltr[:, size // 2:].mean()), float(thr_ltr[:, :size // 2].mean()) + 0.35)
        xs_sample = [int(f * (size - 1)) for f in (0.12, 0.28, 0.50, 0.72, 0.88)]
        vals = [float(thr_ltr[mid_row, x]) for x in xs_sample]
        self.assertTrue(all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)), f'非单调: {vals}')

        # 眼角倒三角特征（REMOVE 亮块）：倒三角锚点处阈值应显著高于其紧邻外侧暗带
        tx, ty = sweep_meta['tri_anchor']
        tri_r = int(np.clip(round(ty * (size - 1)), 0, size - 1))
        tri_c = int(np.clip(round(tx * (size - 1)), 0, size - 1))
        outer_c = max(0, tri_c - int(0.14 * size))
        self.assertGreater(float(thr_ltr[tri_r, tri_c]), float(thr_ltr[tri_r, outer_c]) + 0.12)

        # 水滴鼻影特征（ADD 暗块）：鼻影中心应早于其正上方（鼻梁同 x）进入阴影，阈值更低
        nx_c, ny_c = sweep_meta['nose_shadow_center']
        ns_r = int(np.clip(round(ny_c * (size - 1)), 0, size - 1))
        ns_c = int(np.clip(round(nx_c * (size - 1)), 0, size - 1))
        above_r = min(size - 1, ns_r + int(0.10 * size))
        self.assertLess(float(thr_ltr[ns_r, ns_c]), float(thr_ltr[above_r, ns_c]) - 0.05)

    def test_dual_channel_polarity_and_asymmetric_offcenter_uv(self):
        """验证偏心大合图非对称 UV [0.55, 0.95] 的双通道 R/G 极性、覆盖率、B/A 通道与零 NaN/Inf。"""
        geom, _ = _build_synthetic_anime_face(
            nx=36,
            ny=36,
            uv_box=(0.55, 0.95, 0.55, 0.95),
            asymmetric_uv=True,
        )
        orig_uv_snapshot = geom.uvs.copy()

        res = face_sdf_baker.bake_face_sdf_from_geometry(geom, resolution=512, use_cache=False)
        self.assertIsNotNone(res)
        rgba, meta = res

        # 绝不修改原始 UV
        self.assertTrue(np.array_equal(geom.uvs, orig_uv_snapshot))

        self.assertEqual(rgba.shape, (512, 512, 4))
        self.assertEqual(rgba.dtype, np.float32)
        self.assertTrue(np.isfinite(rgba).all())
        self.assertTrue((rgba >= 0.0).all() and (rgba <= 1.0).all())

        # 偏心 UV 盒 [0.55, 0.95] 覆盖率高，而左下空白区 [0.0, 0.45] Alpha 严格为 0
        lo = int(0.57 * 511)
        hi = int(0.93 * 511)
        box_alpha = rgba[lo:hi, lo:hi, 3]
        self.assertGreater(float((box_alpha > 0.95).mean()), 0.85)
        blank_hi = int(0.45 * 511)
        self.assertEqual(float(rgba[:blank_hi, :blank_hi, 3].max()), 0.0)

        # 边缘膨胀平滑衰减：存在 0.05 < A < 0.95 的平滑过渡像素
        fade_band = (rgba[..., 3] > 0.05) & (rgba[..., 3] < 0.95)
        self.assertGreater(int(fade_band.sum()), 100)

        # 双通道极性校验：
        # 偏心盒右半（对应 3D 右半脸）：R > 0.5（LTR 亮），G < 0.5（RTL 暗）
        # 偏心盒左半（对应 3D 左半脸）：R < 0.5（LTR 暗），G > 0.5（RTL 亮）
        mid_box = int(0.75 * 511)
        right_slice = rgba[lo:hi, mid_box + 20:hi, :]
        left_slice = rgba[lo:hi, lo:mid_box - 20, :]
        self.assertGreater(float(right_slice[..., 0].mean()), 0.62)
        self.assertLess(float(right_slice[..., 1].mean()), 0.38)
        self.assertLess(float(left_slice[..., 0].mean()), 0.38)
        self.assertGreater(float(left_slice[..., 1].mean()), 0.62)

        # 有效区内 R 与 G 强负相关，且被 pmx_materials 准确识别为双通道
        self.assertTrue(pmx_materials.is_dual_channel_sdf_array(rgba))

        # B 通道鼻梁/双颊微高光遮罩：中心脸颊区有平滑非零峰值，空白背景区为 0
        self.assertGreater(float(rgba[lo:hi, lo:hi, 2].max()), 0.45)
        self.assertEqual(float(rgba[:blank_hi, :blank_hi, 2].max()), 0.0)

        # 打印并校验 512px 单次烘焙耗时 <= 2000 ms
        print(f'\n[v0.9.4 FaceSDFBaker] 512px ({meta["triangles"]} tris) bake elapsed: {meta["elapsed_ms"]:.2f} ms')
        self.assertLess(float(meta['elapsed_ms']), 2000.0)

    def test_symmetric_uv_exact_mirror_consistency(self):
        """对称 UV 网格上验证 G(u, v) == R(1 - u, v) 镜像对称无反转。"""
        geom, _ = _build_synthetic_anime_face(
            nx=32,
            ny=32,
            uv_box=(0.10, 0.90, 0.10, 0.90),
            asymmetric_uv=False,
        )
        res = face_sdf_baker.bake_face_sdf_from_geometry(geom, resolution=256, use_cache=False)
        self.assertIsNotNone(res)
        rgba, _ = res
        valid = rgba[..., 3] > 0.99
        r_mirror = rgba[:, ::-1, 0]
        g = rgba[..., 1]
        mae = float(np.abs(g[valid] - r_mirror[valid]).mean())
        self.assertLess(mae, 0.015)

    def test_arbitrary_orientation_invariance(self):
        """验证任意导入角度（旋转 47° 与 180°）自动正交对齐，烘焙结果与标准 -Y 朝向一致。"""
        base_geom, _ = _build_synthetic_anime_face(nx=28, ny=28, asymmetric_uv=True, yaw_deg=0.0)
        base_rgba, _ = face_sdf_baker.bake_face_sdf_from_geometry(base_geom, resolution=256, use_cache=False)

        for yaw in (47.0, 180.0):
            rot_geom, _ = _build_synthetic_anime_face(nx=28, ny=28, asymmetric_uv=True, yaw_deg=yaw)
            rot_rgba, rot_meta = face_sdf_baker.bake_face_sdf_from_geometry(rot_geom, resolution=256, use_cache=False)
            valid = (base_rgba[..., 3] > 0.99) & (rot_rgba[..., 3] > 0.99)
            self.assertGreater(int(valid.sum()), 5000)
            diff_r = float(np.abs(base_rgba[valid, 0] - rot_rgba[valid, 0]).mean())
            diff_g = float(np.abs(base_rgba[valid, 1] - rot_rgba[valid, 1]).mean())
            self.assertLess(diff_r, 0.02, f'yaw={yaw} R diff={diff_r}, align={rot_meta["alignment"]}')
            self.assertLess(diff_g, 0.02, f'yaw={yaw} G diff={diff_g}')

    def test_memory_cache_hit(self):
        """验证相同几何/UV 摘要命中内存缓存避免重复烘焙。"""
        geom, _ = _build_synthetic_anime_face(nx=24, ny=24, asymmetric_uv=True)
        res1 = face_sdf_baker.bake_face_sdf_from_geometry(geom, resolution=256, use_cache=True)
        res2 = face_sdf_baker.bake_face_sdf_from_geometry(geom, resolution=256, use_cache=True)
        self.assertIsNotNone(res1)
        self.assertIsNotNone(res2)
        self.assertFalse(res1[1]['cache_hit'])
        self.assertTrue(res2[1]['cache_hit'])
        self.assertTrue(np.array_equal(res1[0], res2[0]))
        # 同一套坐标改名时，缓存的像素仍可复用，材质必须绑定当前层名。
        geom.uv_layer_name = 'FaceUV.002'
        _, meta = face_sdf_baker.bake_face_sdf_from_geometry(geom, resolution=256, use_cache=True)
        self.assertTrue(meta['cache_hit'])
        self.assertEqual(meta['uv_layer_name'], 'FaceUV.002')

    def test_degenerate_meshes_safe_fallback_none(self):
        """验证退化网格（点数过少/共线/常量 UV/含 NaN/None）均安全返回 None。"""
        self.assertIsNone(face_sdf_baker.bake_face_sdf_from_geometry(None))
        self.assertIsNone(face_sdf_baker.bake_face_sdf_from_meshes([]))

        # 点数过少
        tiny = face_sdf_baker.FaceGeometry(
            verts_world=np.zeros((5, 3), dtype=np.float64),
            triangles=np.array([[0, 1, 2], [1, 2, 3]], dtype=np.int32),
            uvs=np.zeros((2, 3, 2), dtype=np.float64),
        )
        self.assertIsNone(face_sdf_baker.bake_face_sdf_from_geometry(tiny))

        # 有效顶点但全部退化 UV（常数 0.5）
        geom, _ = _build_synthetic_anime_face(nx=16, ny=16)
        bad_uv_geom = face_sdf_baker.FaceGeometry(
            verts_world=geom.verts_world,
            triangles=geom.triangles,
            uvs=np.full_like(geom.uvs, 0.5),
        )
        self.assertIsNone(face_sdf_baker.bake_face_sdf_from_geometry(bad_uv_geom))

        # 含 NaN 顶点
        nan_verts = geom.verts_world.copy()
        nan_verts[0, 0] = float('nan')
        nan_geom = face_sdf_baker.FaceGeometry(
            verts_world=nan_verts,
            triangles=geom.triangles,
            uvs=geom.uvs,
        )
        self.assertIsNone(face_sdf_baker.bake_face_sdf_from_geometry(nan_geom))


class PmxMaterialsDualChannelWiringTests(unittest.TestCase):
    def setUp(self):
        face_sdf_baker.clear_cache()
        pmx_materials._MATCAP_CACHE.clear()
        pmx_materials._FACE_SDF_CACHE.clear()
        pmx_materials._BAKED_FACE_SDF_CACHE.clear()

    def test_dual_vs_single_channel_detector(self):
        """验证单通道数学 SDF 与纯灰度 SDF 不会被误判为双通道。"""
        math_sdf = pmx_materials.generate_face_sdf_rgba(size=128)
        self.assertFalse(pmx_materials.is_dual_channel_sdf_array(math_sdf))

        gray = np.empty((128, 128, 4), dtype=np.float32)
        grad = np.linspace(0.05, 0.95, 128, dtype=np.float32)[None, :]
        gray[..., 0] = grad
        gray[..., 1] = grad
        gray[..., 2] = grad
        gray[..., 3] = 1.0
        self.assertFalse(pmx_materials.is_dual_channel_sdf_array(gray))

    def test_build_material_wires_dual_baked_sdf_without_g_to_face_edge(self):
        """验证 pmx_materials.build_material 在 SDF_AUTO 下写入 16-bit 浮点图并正确连线（严禁 G->Face Edge）。"""
        fake_data = types.SimpleNamespace(
            materials=_FakeCollection(),
            images=_FakeCollection(),
            objects=[],
        )
        fake_bpy = types.SimpleNamespace(
            data=fake_data,
            path=types.SimpleNamespace(abspath=lambda p: p),
        )
        source_mat = _FakeMaterial('Face')
        geom, _ = _build_synthetic_anime_face(nx=24, ny=24, uv_box=(0.55, 0.95, 0.55, 0.95), asymmetric_uv=True)
        face_obj = _geom_to_fake_mesh_obj(geom, source_mat)
        fake_data.objects.append(face_obj)

        def _fake_nodes(tree, owner, output, x, y):
            core = tree.nodes.new('ShaderNodeGroup')
            core.name = 'ZZZ_Toon'
            maps = tree.nodes.new('ShaderNodeGroup')
            maps.name = 'ZZZ_Toon_Maps'
            return core, maps

        row = {
            'slot': 0,
            'name': 'Face',
            'role': 'face',
            'pmx_preset': 'skin',
            'face_shade_mode': 'SDF_AUTO',
        }

        with mock.patch.object(pmx_materials, 'bpy', fake_bpy), \
             mock.patch.object(pmx_materials.toon_surface, 'nodes', side_effect=_fake_nodes), \
             mock.patch.object(pmx_materials.toon_surface, 'live_vectors', lambda tree, core: None), \
             mock.patch.object(pmx_materials.toon_outline, 'shader_group', lambda owner: None), \
             mock.patch.object(pmx_materials.backend, 'apply_surface_render_state', lambda *a, **k: None), \
             mock.patch.object(pmx_materials.node_layout, 'layout_tree', lambda *a, **k: None):
            surface, outline, diag = pmx_materials.build_material(
                source_mat,
                row,
                'owner1234',
                face_mesh_parts=[face_obj],
                face_sdf_resolution=256,
            )

        self.assertEqual(diag['face_shade_mode'], 'SDF_AUTO')
        self.assertEqual(diag['face_sdf_channel_mode'], 'DUAL_BAKED')
        self.assertIn('face_sdf_bake_ms', diag)

        tree = surface.node_tree
        core = tree.nodes.get('ZZZ_Toon')
        n_sdf = tree.nodes.get('PMX_FaceSDF')
        sp = tree.nodes.get('PMX_FaceSDF_Split')
        self.assertIsNotNone(n_sdf)
        self.assertIsNotNone(sp)
        # 无 1-u 镜像节点
        self.assertIsNone(tree.nodes.get('PMX_FaceSDF_Mirror'))
        # 16-bit 浮点精度图像（float_buffer=True）
        self.assertTrue(n_sdf.image.float_buffer)
        self.assertTrue(n_sdf.image.get('zzz_sdf_dual_channel'))

        # 精确连线校验：R -> Face SDF, G -> Face SDF Mirror, B -> Face Spec Mask, A -> Face Mask
        self.assertEqual(core.inputs['Face SDF'].links[0].from_socket, sp.outputs[0])
        self.assertEqual(core.inputs['Face SDF Mirror'].links[0].from_socket, sp.outputs[1])
        self.assertEqual(core.inputs['Face Spec Mask'].links[0].from_socket, sp.outputs[2])
        self.assertEqual(core.inputs['Face Mask'].links[0].from_socket, n_sdf.outputs['Alpha'])
        # 严禁将 G 通道连给 Face Edge / Face Edge Mirror
        self.assertFalse(core.inputs['Face Edge'].is_linked)
        self.assertFalse(core.inputs['Face Edge Mirror'].is_linked)
        self.assertEqual(core.inputs['Face Edge'].default_value, 0.0)
        self.assertEqual(core.inputs['Face Edge Mirror'].default_value, 0.0)

        # 无几何信息时回退原 generate_face_sdf_rgba（SINGLE_MATH）
        fake_data.objects.clear()
        with mock.patch.object(pmx_materials, 'bpy', fake_bpy), \
             mock.patch.object(pmx_materials.toon_surface, 'nodes', side_effect=_fake_nodes), \
             mock.patch.object(pmx_materials.toon_surface, 'live_vectors', lambda tree, core: None), \
             mock.patch.object(pmx_materials.toon_outline, 'shader_group', lambda owner: None), \
             mock.patch.object(pmx_materials.backend, 'apply_surface_render_state', lambda *a, **k: None), \
             mock.patch.object(pmx_materials.node_layout, 'layout_tree', lambda *a, **k: None):
            surface_fb, _, diag_fb = pmx_materials.build_material(
                source_mat,
                row,
                'owner5678',
                face_uv_anchor={'symmetric': True, 'mid_u': 0.5, 'nose_v': 0.5},
            )
        self.assertEqual(diag_fb['face_shade_mode'], 'SDF_AUTO')
        self.assertEqual(diag_fb['face_sdf_channel_mode'], 'SINGLE_MATH')
        self.assertIsNotNone(surface_fb.node_tree.nodes.get('PMX_FaceSDF_Mirror'))


if __name__ == '__main__':
    unittest.main()
