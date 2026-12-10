# SPDX-License-Identifier: GPL-3.0-or-later
"""头发丝带高光（Kajiya-Kay 天使环 + 发色自适应染色）单元测试。"""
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

from zzz_mmd_toon.shader import pmx_materials, toon_build_npr53, toon_surface


class TestHairRibbonHighlight(unittest.TestCase):
    def test_kajiya_kay_ribbon_nodes_and_adaptive_tint(self):
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        for token in (
            'Hair Tangent Unit',
            'Ribbon Tangent Shift',
            'Shifted Hair Tangent',
            'sin(T, H)',
            'Hair Ribbon Band',
            'Hair Silk Sheen',
            'Hair Front-Facing Gate',
            'Hair Adaptive Ribbon Tint',
        ):
            self.assertIn(token, src)

    def test_specular_color_registered_and_hair_spec_calibrated(self):
        self.assertIn('SpecularColor', toon_surface.DEFAULTS)
        self.assertIn('SpecularColor', toon_surface.COLORS)
        self.assertGreaterEqual(toon_surface.HAIR_SPEC, 0.10)
        self.assertLessEqual(toon_surface.HAIR_SPEC, 0.30)
        surf_src = Path(toon_surface.__file__).read_text(encoding='utf-8')
        self.assertIn("p.get('SpecularColor')", surf_src)

        pmx_src = Path(pmx_materials.__file__).read_text(encoding='utf-8')
        self.assertIn("preset.get('HairSpec', 0.16)", pmx_src)


if __name__ == '__main__':
    unittest.main()
