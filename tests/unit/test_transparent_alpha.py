# SPDX-License-Identifier: GPL-3.0-or-later
"""透明贴图自动探测、Alpha 通路连线与 BLEND 混合状态回归单测。"""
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

from zzz_mmd_toon.mapping import common


class _FakeUVItem:
    def __init__(self, u, v):
        self.uv = (u, v)


class _FakePoly:
    def __init__(self, material_index, loop_indices):
        self.material_index = material_index
        self.loop_indices = loop_indices


class _FakeMat:
    def __init__(self, ptr):
        self._ptr = ptr

    def as_pointer(self):
        return self._ptr


class _FakeImage:
    def __init__(self, w, h, alpha_grid, ptr=1):
        self.size = (w, h)
        self.channels = 4
        self._ptr = ptr
        buf = []
        for a in alpha_grid:
            buf.extend([0.0, 0.0, 0.0, float(a)])
        self.pixels = buf

    def as_pointer(self):
        return self._ptr


def _make_mesh_obj(mat, uvs):
    uv_data = [_FakeUVItem(u, v) for u, v in uvs]
    polys = [_FakePoly(0, [i]) for i in range(len(uvs))]
    uv_layer = types.SimpleNamespace(data=uv_data)
    uv_layers = types.SimpleNamespace(active=uv_layer)
    mesh = types.SimpleNamespace(polygons=polys, uv_layers=uv_layers, materials=[mat])
    return types.SimpleNamespace(data=mesh)


class TransparentAlphaDetectionTests(unittest.TestCase):
    def test_cutout_transparent_slot_triggers_has_cutout_alpha(self):
        # 模拟维琳娜 皮肤2.png：95% 区域 alpha=0，5% 区域 alpha=1
        w, h = 10, 10
        alphas = [0.0] * 95 + [1.0] * 5
        img = _FakeImage(w, h, alphas, ptr=101)
        mat = _FakeMat(201)
        uvs = [((i % w + 0.5) / w, (i // w + 0.5) / h) for i in range(100)]
        ob = _make_mesh_obj(mat, uvs)

        stats = common.slot_uv_alpha_stats([ob], mat.as_pointer(), img)
        self.assertIsNotNone(stats)
        self.assertTrue(stats['has_cutout_alpha'])
        self.assertTrue(stats['is_sparse_alpha'])
        self.assertFalse(stats['all_empty'])
        self.assertGreater(stats['frac_cutout'], 0.90)

    def test_low_non_cutout_game_alpha_does_not_false_trigger(self):
        # 模拟星见雅 Unagi_Body_Map1_D.png（min=0.125）或爱丽丝主发（min=0.655）：
        # 绝不能被误判为透明抠图，确保正常不透明角色逐像素不变。
        w, h = 10, 10
        alphas = [0.15] * 2 + [0.70] * 8 + [1.0] * 90
        img = _FakeImage(w, h, alphas, ptr=102)
        mat = _FakeMat(202)
        uvs = [((i % w + 0.5) / w, (i // w + 0.5) / h) for i in range(100)]
        ob = _make_mesh_obj(mat, uvs)

        stats = common.slot_uv_alpha_stats([ob], mat.as_pointer(), img)
        self.assertIsNotNone(stats)
        self.assertFalse(stats['has_cutout_alpha'])
        self.assertFalse(stats['is_sparse_alpha'])
        self.assertFalse(stats['all_empty'])
        self.assertEqual(stats['frac_cutout'], 0.0)

    def test_all_empty_overlay_triggers_all_empty(self):
        w, h = 4, 4
        img = _FakeImage(w, h, [0.0] * 16, ptr=103)
        mat = _FakeMat(203)
        uvs = [(0.25, 0.25), (0.75, 0.75)]
        ob = _make_mesh_obj(mat, uvs)

        stats = common.slot_uv_alpha_stats([ob], mat.as_pointer(), img)
        self.assertIsNotNone(stats)
        self.assertTrue(stats['all_empty'])
        self.assertTrue(stats['has_cutout_alpha'])

    def test_wiring_and_bridge_contracts(self):
        surf_src = (ROOT / 'zzz_mmd_toon/shader/toon_surface.py').read_text(encoding='utf-8')
        self.assertIn("elif (transparent or additive) and tex.get('main'):", surf_src)

        mat_src = (ROOT / 'zzz_mmd_toon/shader/materials.py').read_text(encoding='utf-8')
        self.assertNotIn('role != "hair"', mat_src)
        self.assertIn('source_name: str | None = None', mat_src)

        bridge_src = (ROOT / 'zzz_mmd_toon/mmd/game_bridge.py').read_text(encoding='utf-8')
        self.assertIn("blend_mode='HASHED'", bridge_src)
        self.assertIn("target_blend = 'BLEND' if blend_mode in ('BLEND', 'BLENDED') else 'HASHED'", bridge_src)


if __name__ == '__main__':
    unittest.main()
