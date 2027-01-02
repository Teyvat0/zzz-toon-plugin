# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.7 纯 PMX 头发高光带检测、共享图集金属岛拆分与目录指纹记忆单测。"""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from zzz_mmd_toon.mapping import dir_memory, pmx_surface_detect


class TestV097PmxDetectAndMemory(unittest.TestCase):
    def test_hair_painted_band_detects_parabolic_bright_ridge(self):
        grid = np.full((pmx_surface_detect.GRID_ROWS, pmx_surface_detect.GRID_COLS), 0.35, dtype=np.float32)
        for c in range(pmx_surface_detect.GRID_COLS):
            r = int(round(26.0 + 0.0075 * ((c - 39.0) ** 2)))
            for dr in (-1, 0, 1):
                if 0 <= r + dr < pmx_surface_detect.GRID_ROWS:
                    grid[r + dr, c] = 0.78
        self.assertTrue(pmx_surface_detect.detect_hair_painted_band_from_grid(grid))

    def test_hair_painted_band_rejects_flat_texture(self):
        grid = np.full((pmx_surface_detect.GRID_ROWS, pmx_surface_detect.GRID_COLS), 0.40, dtype=np.float32)
        self.assertFalse(pmx_surface_detect.detect_hair_painted_band_from_grid(grid))

    def test_hair_painted_band_rejects_insufficient_samples(self):
        grid = np.full((pmx_surface_detect.GRID_ROWS, pmx_surface_detect.GRID_COLS), np.nan, dtype=np.float32)
        grid[:4, :4] = 0.9
        self.assertFalse(pmx_surface_detect.detect_hair_painted_band_from_grid(grid))

    def _make_grid_island(self, v_offset, x0, y0, size, cols=3, rows=2):
        verts = []
        uvs = []
        tris = []
        for iy in range(rows + 1):
            for ix in range(cols + 1):
                verts.append((x0 + ix * size, y0 + iy * size, 0.0))
        for iy in range(rows):
            for ix in range(cols):
                a = v_offset + iy * (cols + 1) + ix
                b = a + 1
                c = a + (cols + 1)
                d = c + 1
                tris.append((a, b, d))
                tris.append((a, d, c))
                uvs.append(((0.1, 0.1), (0.2, 0.1), (0.2, 0.2)))
                uvs.append(((0.1, 0.1), (0.2, 0.2), (0.1, 0.2)))
        return verts, tris, uvs

    def test_metal_islands_splits_gold_button_without_marking_cloth(self):
        cloth_v, cloth_t, _ = self._make_grid_island(0, 0.0, 0.0, 1.0, cols=4, rows=4)
        cloth_uv = [((0.7, 0.7), (0.8, 0.7), (0.8, 0.8)) for _ in cloth_t]
        btn_v, btn_t, _ = self._make_grid_island(len(cloth_v), 0.1, 0.1, 0.04, cols=2, rows=2)
        # 按钮 UV 覆盖 [0.0..0.4, 0.0..0.4] 金色渐变闪烁区域
        btn_uv = []
        for i in range(len(btn_t)):
            u0 = 0.05 + (i % 4) * 0.07
            btn_uv.append(((u0, 0.05), (u0 + 0.06, 0.05), (u0 + 0.06, 0.25)))

        img = np.ones((64, 64, 4), dtype=np.float32)
        # 布料区域：低亮度灰蓝布
        img[32:, 32:, :3] = (0.08, 0.10, 0.16)
        # 按钮区域：金色明暗变化 + 高光闪烁（满足 gold_main 阈值与 std/sparkle 条件）
        for x in range(32):
            v = 0.62 + 0.34 * ((x % 4) / 3.0)
            img[:32, x, 0] = min(1.0, v) ** 2.2
            img[:32, x, 1] = min(1.0, v * 0.78) ** 2.2
            img[:32, x, 2] = min(1.0, v * 0.30) ** 2.2

        mask, stats = pmx_surface_detect.detect_metal_islands_numpy(
            np.asarray(cloth_v + btn_v, dtype=np.float32),
            np.asarray(cloth_t + btn_t, dtype=np.int32),
            np.asarray(cloth_uv + btn_uv, dtype=np.float32),
            img,
            mask_size=128,
        )
        self.assertIsNotNone(mask, msg=str(stats))
        self.assertEqual(stats['selected_islands'], 1)
        self.assertGreater(float(mask.max()), 0.5)
        self.assertLess(float(mask[100:, 100:].max()), 0.01)

    def test_dir_memory_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            res_dir = tmp_path / 'char_res'
            res_dir.mkdir()
            store = tmp_path / 'memory.json'

            class _FakeData:
                vertices = [0] * 120
                polygons = [0] * 60

            class _FakeMesh:
                data = _FakeData()

            fp = dir_memory.model_fingerprint([_FakeMesh()], ['脸', '头发'])
            self.assertEqual(len(fp), 64)
            self.assertTrue(dir_memory.remember(fp, str(res_dir), store_path=store))
            self.assertEqual(dir_memory.recall(fp, store_path=store), str(res_dir))
            self.assertEqual(dir_memory.recall('0' * 64, store_path=store), '')

    def test_slot_tweaks_memory_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'slot_tweaks.json'
            fp = 'a' * 64
            sample = {'头发': {'core': {'Hair Spec': 0.42}, 'outline': {}}}
            self.assertFalse(dir_memory.remember_slot_tweaks(fp, {}, store_path=store))
            self.assertTrue(dir_memory.remember_slot_tweaks(fp, sample, store_path=store))
            self.assertEqual(dir_memory.recall_slot_tweaks(fp, store_path=store), sample)
            self.assertEqual(dir_memory.recall_slot_tweaks('b' * 64, store_path=store), {})

    def test_pmx_mapping_forwards_hair_spec_and_auto_metal_options(self):
        from test_v096_ui_and_version import _ui_import_env
        import importlib
        with _ui_import_env():
            wf_helpers = importlib.import_module('zzz_mmd_toon.workflow_helpers')
            plan = {
                'mode': 'PMX_STYLIZED',
                'material_names': ['头发', '上衣'],
                'rows': [
                    {'slot': 0, 'name': '头发', 'role': 'hair', 'pmx_preset': 'hair', 'alpha': 1.0},
                    {'slot': 1, 'name': '上衣', 'role': 'body', 'pmx_preset': 'cloth', 'alpha': 1.0},
                ],
            }
            overrides = [
                {'slot': 0, 'pmx_hair_spec_mode': 'TEXTURE'},
                {'slot': 1, 'pmx_auto_metal_parts': False},
            ]
            out = wf_helpers._mapping(plan, overrides)
            self.assertEqual(out[0]['pmx_hair_spec_mode'], 'TEXTURE')
            self.assertFalse(out[1]['pmx_auto_metal_parts'])
            self.assertNotEqual(wf_helpers._mapping_digest(plan['rows']), wf_helpers._mapping_digest(out))
            with self.assertRaises(RuntimeError):
                wf_helpers._mapping(plan, [{'slot': 0, 'pmx_hair_spec_mode': 'INVALID'}])


if __name__ == '__main__':
    unittest.main()
