# SPDX-License-Identifier: GPL-3.0-or-later
"""加法叠层（名字带 '+' 的 MMD 材质，如 髮+）必须走 Additive Mode，不能当不透明表面。

耀嘉音在 5.3 下的「头发整体偏黑 + 发箍耳饰缺失」就是 髮+ 被当成普通 hair 表面画上去。
"""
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

from zzz_mmd_toon.shader import toon_surface


class AdditiveOverlayName(unittest.TestCase):
    def test_plus_suffix_is_additive(self):
        for name in ('髮+', '发+', 'Body+', '髮+ ', '  Hair+'):
            self.assertTrue(toon_surface.is_additive_overlay(name), name)

    def test_plain_names_are_not_additive(self):
        for name in ('髮', 'hair', '体2', 'a+b', '', None):
            self.assertFalse(toon_surface.is_additive_overlay(name), repr(name))


class AdditiveWiring(unittest.TestCase):
    def test_json_path_marks_additive_overlay(self):
        source = (ROOT / 'zzz_mmd_toon/shader/materials.py').read_text(encoding='utf-8')
        self.assertIn('toon_surface.is_additive_overlay(overlay_name)', source)
        self.assertIn('Additive overlay slot', source)
        self.assertIn('shadow_method = "NONE"', source)
        app_src = (ROOT / 'zzz_mmd_toon/application.py').read_text(encoding='utf-8')
        self.assertIn("source_name=row.get('name')", app_src)
        self.assertIn("sparse_alpha=bool(row.get('sparse_alpha_blend'))", app_src)

    def test_pmx_path_marks_additive_overlay(self):
        source = (ROOT / 'zzz_mmd_toon/shader/pmx_materials.py').read_text(encoding='utf-8')
        self.assertIn("toon_surface.is_additive_overlay(row.get('name', ''))", source)
        self.assertIn("{'body', 'wing', 'hair'}", source)
        self.assertIn("        elif is_additive_slot:\n            blend_mode = 'BLEND'", source)
        self.assertIn("core.inputs['Additive Mode'].default_value = 1.0", source)


if __name__ == '__main__':
    unittest.main()
