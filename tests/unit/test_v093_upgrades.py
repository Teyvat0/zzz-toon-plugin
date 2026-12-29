# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.3 升级回归测试：四层高度归一化辉光、背面 UV 校验、透明排序、发影加速与去 Goo 4.4。"""
from __future__ import annotations

import json
import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.scene import compositor_post  # noqa: E402
from zzz_mmd_toon.shader import backend, fringe_depth, special_surfaces  # noqa: E402


class _FakeUVData:
    def __init__(self, arr):
        self._arr = np.asarray(arr, dtype=np.float32).ravel()

    def foreach_get(self, attr, buf):
        buf[:] = self._arr


class _FakeUVLayer:
    def __init__(self, name, arr):
        self.name = name
        self.data = _FakeUVData(arr)


class _FakeUVLayers(list):
    def get(self, name, default=None):
        for item in self:
            if item.name == name:
                return item
        return default

    def __contains__(self, name):
        return self.get(name) is not None


class _FakePoly:
    def __init__(self, slot_idx, loop_indices):
        self.material_index = slot_idx
        self.loop_indices = loop_indices


class _FakeMesh:
    def __init__(self, uv_dict, polys, props=None):
        self.uv_layers = _FakeUVLayers(_FakeUVLayer(k, v) for k, v in uv_dict.items())
        self.polygons = polys
        self.loops = [None] * (max((i for p in polys for i in p.loop_indices), default=-1) + 1)
        self._props = props or {}

    def get(self, key, default=None):
        return self._props.get(key, default)


class _FakeObj:
    def __init__(self, mesh):
        self.data = mesh


class TestV093Upgrades(unittest.TestCase):
    def test_goo44_removed_and_only_npr53_remains(self):
        self.assertEqual(list(backend.list_backends().keys()), ['npr53'])
        self.assertFalse((ROOT / 'zzz_mmd_toon/shader/backend_goo44.py').exists())
        self.assertFalse((ROOT / 'zzz_mmd_toon/shader/toon_build.py').exists())

    def test_transparency_overlap_applied_on_blended_npr53(self):
        mat = types.SimpleNamespace(
            surface_render_method='DITHERED',
            use_backface_culling=False,
            use_transparency_overlap=True,
        )
        applied = backend.apply_surface_render_state(mat, 'BLEND', False, transparency_overlap=False)
        self.assertEqual(applied, 'BLENDED')
        self.assertFalse(mat.use_transparency_overlap)

    def test_bloom_editable_spec_has_new_nap_controls(self):
        spec = json.loads(compositor_post._EDITABLE_BLOOM)
        for key in ('Enabled', 'Mode', 'Threshold', 'Intensity', 'Radius', 'SoftGlow', 'Tint'):
            self.assertIn(key, spec)
        self.assertEqual(spec['Tint']['type'], 'RGBA')
        self.assertGreaterEqual(int(compositor_post.VERSION), 7)

    def test_backface_uv_validation_rules(self):
        uv0 = np.array([[0.15, 0.25], [0.45, 0.35], [0.65, 0.75], [0.25, 0.85]], dtype=np.float32)
        uv_valid = np.array([[0.20, 0.30], [0.55, 0.40], [0.75, 0.65], [0.35, 0.70]], dtype=np.float32)
        uv_zero = np.zeros_like(uv0)
        uv_normal = np.array([[-0.5, 0.2], [0.8, -0.3], [0.1, 0.9], [-0.2, -0.7]], dtype=np.float32)
        uv_nan = uv_valid.copy()
        uv_nan[0, 0] = np.nan

        self.assertEqual(special_surfaces._validate_uv_array(uv_valid, uv0), (True, 'ok'))
        self.assertEqual(special_surfaces._validate_uv_array(uv_zero, uv0), (False, 'corner-degenerate'))
        self.assertEqual(special_surfaces._validate_uv_array(uv_normal, uv0), (False, 'out-of-range'))
        self.assertEqual(special_surfaces._validate_uv_array(uv_nan, uv0), (False, 'non-finite'))
        self.assertEqual(special_surfaces._validate_uv_array(uv0.copy(), uv0), (False, 'same-as-uv0'))

        polys = [_FakePoly(2, (0, 1, 2, 3))]
        # 优先选择合法 UV3
        mesh_uv3 = _FakeMesh({'UV0': uv0, 'UV1': uv_zero, 'UV3': uv_valid}, polys)
        self.assertEqual(special_surfaces.resolve_backface_uv([_FakeObj(mesh_uv3)], 2), ('UV3', 'ok'))
        # 缺 UV3 时，UV1 + UV2 均合法则自动认 UV1
        uv2 = uv_valid * 0.8 + 0.1
        mesh_pmx = _FakeMesh({'UV0': uv0, 'UV1': uv_valid, 'UV2': uv2}, polys)
        self.assertEqual(special_surfaces.resolve_backface_uv([_FakeObj(mesh_pmx)], 2), ('UV1', 'ok'))
        # 非法 AddUV 回退为空
        mesh_bad = _FakeMesh({'UV0': uv0, 'AddUV1': uv_normal, 'AddUV2': uv_zero}, polys)
        name, reason = special_surfaces.resolve_backface_uv([_FakeObj(mesh_bad)], 2)
        self.assertEqual(name, '')
        self.assertTrue(reason)

    def test_fringe_depth_clip_vector_raster_matches_legacy(self):
        rng = np.random.default_rng(42)
        size = 64
        verts = rng.uniform(-15.0, size + 15.0, size=(300, 3)).astype(np.float32)
        # 混入一批故意小于 1 像素的三角形以覆盖向量化单像素路径
        tiny_base = rng.uniform(5.0, size - 5.0, size=(120, 3)).astype(np.float32)
        t1 = tiny_base + np.array([0.4, 0.0, 0.2], dtype=np.float32)
        t2 = tiny_base + np.array([0.0, 0.4, 0.3], dtype=np.float32)
        verts = np.vstack([verts, tiny_base, t1, t2])
        tris = np.vstack([
            rng.integers(0, 300, size=(200, 3), dtype=np.int32),
            np.column_stack([
                np.arange(300, 420, dtype=np.int32),
                np.arange(420, 540, dtype=np.int32),
                np.arange(540, 660, dtype=np.int32),
            ]),
        ])

        def legacy_raster(depth, v, t):
            a, b, c = v[t].transpose(1, 0, 2)
            lower = np.maximum(np.ceil(np.minimum(np.minimum(a[:, :2], b[:, :2]), c[:, :2])), 0)
            upper = np.minimum(np.floor(np.maximum(np.maximum(a[:, :2], b[:, :2]), c[:, :2])), size - 1)
            ab, ac = b - a, c - a
            areas = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
            visible = np.flatnonzero(np.all(upper >= lower, axis=1) & (np.abs(areas) >= 1e-8))
            lower, upper = lower[visible].astype(int), upper[visible].astype(int)
            coords = np.arange(size)
            for i, (x0, y0), (x1, y1) in zip(visible, lower, upper):
                origin, ab_i, ac_i, area = a[i], ab[i], ac[i], areas[i]
                px = coords[None, x0:x1 + 1] - origin[0]
                py = coords[y0:y1 + 1, None] - origin[1]
                w = (px * ac_i[1] - py * ac_i[0]) / area
                vv = (ab_i[0] * py - ab_i[1] * px) / area
                z = origin[2] + w * ab_i[2] + vv * ac_i[2]
                blk = depth[y0:y1 + 1, x0:x1 + 1]
                np.maximum(blk, z, out=blk, where=(w >= 0.) & (vv >= 0.) & (w + vv <= 1.))

        ref = np.full((size, size), -np.inf, dtype=np.float32)
        legacy_raster(ref, verts, tris)

        clipped = fringe_depth._clip_projected_triangles(verts, tris, size)
        self.assertLess(len(clipped), len(tris))
        got = np.full((size, size), -np.inf, dtype=np.float32)
        fringe_depth._raster(got, verts, clipped)
        np.testing.assert_allclose(got, ref, rtol=1e-5, atol=1e-4, equal_nan=True)

    def test_fringe_depth_preview_size_cap_and_quantized_cache(self):
        sc_norm = types.SimpleNamespace(
            render=types.SimpleNamespace(resolution_x=3840, resolution_y=2160, resolution_percentage=100),
            zzz_toon=types.SimpleNamespace(fast_preview=False),
        )
        sc_fast = types.SimpleNamespace(
            render=types.SimpleNamespace(resolution_x=3840, resolution_y=2160, resolution_percentage=100),
            zzz_toon=types.SimpleNamespace(fast_preview=True),
        )
        self.assertEqual(fringe_depth._target_size(sc_norm, preview=False), 960)
        self.assertEqual(fringe_depth._target_size(sc_norm, preview=True), 256)
        self.assertEqual(fringe_depth._target_size(sc_fast, preview=True), 192)

        a = np.array([1.00001, 2.00002, 3.00003], dtype=np.float32)
        b = np.array([1.00002, 2.00001, 3.00004], dtype=np.float32)
        self.assertEqual(fringe_depth._quantized_bytes(a), fringe_depth._quantized_bytes(b))


if __name__ == '__main__':
    unittest.main()
