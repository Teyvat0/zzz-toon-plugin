# SPDX-License-Identifier: GPL-3.0-or-later
"""借鉴 ZZZ-SHADER 第二批（P1-1 / P1-2 / P1-3）单元测试。"""
import math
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

from zzz_mmd_toon.scene import compositor_post
from zzz_mmd_toon.shader import toon_outline


class Batch2Tests(unittest.TestCase):
    def test_p1_1_ps26_log_encoding_math_and_source(self):
        # 校验绝区零 PS26 Log 编码关键锚点（0.0 ≈ 0.064, 0.18 ≈ 0.391）
        def ps26(x):
            v = 0.0734997839 * math.log2(max(1e-30, x * 5.55555582 + 0.0479959995)) + 0.386036009
            return max(0.0, min(1.0, v))

        self.assertAlmostEqual(ps26(0.0), 0.0640, places=3)
        self.assertAlmostEqual(ps26(0.18), 0.3910, places=3)
        self.assertGreater(ps26(1.0), 0.55)
        self.assertLessEqual(ps26(100.0), 1.0)

        self.assertGreaterEqual(int(compositor_post.VERSION), 6)
        src = (ROOT / 'zzz_mmd_toon/scene/compositor_post.py').read_text(encoding='utf-8')
        self.assertIn('0.0734997839', src)
        self.assertIn('5.55555582', src)
        self.assertIn('0.0479959995', src)
        self.assertIn('0.386036009', src)

    def test_p1_2_outline_view_plane_and_hair_z_offset(self):
        self.assertGreater(toon_outline.VIEW_PLANE_FACTOR, 0.0)
        self.assertLessEqual(toon_outline.VIEW_PLANE_FACTOR, 1.0)
        self.assertGreater(toon_outline.HAIR_Z_OFFSET, 0.0)
        self.assertLess(toon_outline.HAIR_Z_OFFSET, 0.02)

        og_src = (ROOT / 'zzz_mmd_toon/shader/outline_geometry.py').read_text(encoding='utf-8')
        self.assertIn('FunctionNodeRotateVector', og_src)
        self.assertIn('VIEW_PLANE_FACTOR', og_src)
        self.assertIn('HAIR_Z_OFFSET', og_src)

    def test_p1_3_nose_hsv_and_cloth_backface_darken(self):
        tb_src = (ROOT / 'zzz_mmd_toon/shader/toon_build_npr53.py').read_text(encoding='utf-8')
        self.assertIn("sep_hsv.mode = 'HSV'", tb_src)
        self.assertIn("comb_hsv.mode = 'HSV'", tb_src)
        self.assertIn("Adaptive Nose Tint", tb_src)
        self.assertIn("Cloth Backface Gate", tb_src)
        self.assertIn("Bias + Backface Darken", tb_src)


if __name__ == '__main__':
    unittest.main()
