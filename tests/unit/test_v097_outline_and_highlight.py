# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.7 描边防穿帮（Shadow Ray / 绕序过滤 / ZZZ_OutlineDir）与透视高亮纯单测。"""
import ast
import unittest
from pathlib import Path

from zzz_mmd_toon.ui import slot_highlight

ROOT = Path(__file__).resolve().parents[2]


class TestV097OutlineAndHighlight(unittest.TestCase):
    def test_toon_outline_version_and_anti_intersection_nodes(self):
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'toon_outline.py').read_text(encoding='utf-8')
        self.assertIn("VERSION = '8'", src)
        self.assertIn("('Is Hair', F, 0.0)", src)
        self.assertIn('ShaderNodeLightPath', src)
        self.assertIn('Is Shadow Ray', src)
        self.assertIn('ZZZ_OutlineDir', src)
        self.assertIn('ShaderNodeBsdfTransparent', src)
        self.assertIn('04 · 阴影门控与发片防穿插', src)
        self.assertIn('SPDX-License-Identifier: MIT', src)

    def test_outline_geometry_captures_pre_weld_normal_and_stores_dir_only_in_gn(self):
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'outline_geometry.py').read_text(encoding='utf-8')
        self.assertIn("OUTLINE_DIR_ATTRIBUTE = 'ZZZ_OutlineDir'", src)
        self.assertIn("pre_weld_normal", src)
        self.assertIn("GeometryNodeStoreNamedAttribute", src)
        # 绝不向源网格 ob.data.attributes 写入新属性
        self.assertNotIn("attributes.new", src)

    def test_materials_and_pmx_set_is_hair_on_outline(self):
        for rel in ('shader/materials.py', 'shader/pmx_materials.py'):
            src = (ROOT / 'zzz_mmd_toon' / rel).read_text(encoding='utf-8')
            self.assertIn('Is Hair', src)

    def test_slot_highlight_corner_brackets_geometry(self):
        pts = slot_highlight.compute_corner_bracket_lines(100, 200, 200, 320, pad=8.0)
        self.assertEqual(len(pts), 16)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertAlmostEqual(min(xs), 92.0)
        self.assertAlmostEqual(max(xs), 208.0)
        self.assertAlmostEqual(min(ys), 192.0)
        self.assertAlmostEqual(max(ys), 328.0)

    def test_slot_highlight_has_xray_and_pixel_handlers(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'slot_highlight.py').read_text(encoding='utf-8')
        self.assertIn("'POST_VIEW'", src)
        self.assertIn("'POST_PIXEL'", src)
        self.assertIn("depth_test_set('NONE')", src)
        self.assertIn("depth_test_set('LESS_EQUAL')", src)
        self.assertIn("is_job_running('RENDER')", src)
        ast.parse(src)


if __name__ == '__main__':
    unittest.main()
