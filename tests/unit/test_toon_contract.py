# SPDX-License-Identifier: GPL-3.0-or-later
import inspect
import sys
import types
import unittest
from pathlib import Path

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

from zzz_mmd_toon.shader import toon_core, toon_maps, toon_outline, toon_surface  # noqa: E402


class ToonContractTests(unittest.TestCase):
    def test_core_sockets_and_ranges(self):
        inputs_by_name = {name: (panel, st, dv, lo, hi) for panel, name, st, dv, lo, hi in toon_core.INPUTS}
        required_inputs = (
            'Base Color', 'Alpha', 'Domain', 'Model Scale', 'Multiply Mode',
            'Normal', 'Normal Blend', 'Light Dir', 'Albedo Purify', 'Shade Bias', 'AO',
            'Receive Shadow', 'Light Edge', 'Softness', 'Shadow Depth',
            'Spec Size', 'Spec Soft', 'Glossiness', 'Metal Diffuse Darken',
            'Hair Spec', 'Hair Soft', 'Head Center', 'Head Sphere',
            'Rim Strength', 'Rim Width', 'Rim Color', 'Rim AOV Strength',
            'Face SDF', 'Face SDF Mirror', 'Nose Shade', 'Face Light Dir',
            'Face Spec Mask', 'Face Spec Strength', 'Nose Line',
            'Nose Alpha', 'Nose Front', 'Nose Down', 'Nose Color',
            'MatCap', 'MatCap Alpha', 'MatCap Mode',
            'Emission Color', 'Emission Strength',
        )
        for name in required_inputs:
            self.assertIn(name, inputs_by_name)

        self.assertEqual(inputs_by_name['Shade Bias'][3:], (-2, 2))
        self.assertEqual(inputs_by_name['Hair Soft'][4], 1.0)
        self.assertEqual(inputs_by_name['Head Sphere'][4], 2.0)
        self.assertEqual(inputs_by_name['Nose Shade'][3:], (0, 1))
        self.assertEqual(inputs_by_name['Head Center'][0], 'Specular')
        self.assertEqual(inputs_by_name['Light Dir'][0], 'Surface')
        self.assertEqual(inputs_by_name['Emission Color'][0], 'Emission')

        outputs = dict(toon_core.OUTPUTS)
        self.assertEqual(outputs.get('Shader'), 'NodeSocketShader')
        self.assertEqual(outputs.get('AOV Normal'), 'NodeSocketColor')
        self.assertEqual(outputs.get('AOV Rim'), 'NodeSocketColor')
        self.assertEqual(outputs.get('Hair Front'), 'NodeSocketFloat')

    def test_surface_and_outline_contracts(self):
        self.assertEqual(toon_surface.CORE_NODE, 'ZZZ_Toon')
        self.assertEqual(toon_surface.MAPS_NODE, 'ZZZ_Toon_Maps')
        self.assertEqual(toon_surface.BASE_TINT, 'ZZZ_BaseTint')
        self.assertEqual(toon_surface.ALPHA_MUL, 'ZZZ_AlphaMul')
        self.assertEqual(toon_surface.STOPS, (0.0, 0.2, 0.4, 0.6, 0.8))
        self.assertIn('transparent', inspect.signature(toon_surface.wire).parameters)
        self.assertIn('Emission', toon_surface.DEFAULTS)
        self.assertIn('EmissionColor', toon_surface.COLORS)
        self.assertIn('Emission Mask', dict(toon_maps.OUTS))
        self.assertEqual(toon_outline.SHADER, 'ZZZ_Toon_Outline')

    def test_toon_runtime_modules_independent_self_check(self):
        # v0.4.0 起着色节点完全在插件内部独立演进，校验必需模块契约符号与版本号有效。
        self.assertTrue(int(toon_surface.VERSION) >= 6)
        self.assertTrue(int(toon_outline.VERSION) >= 5)
        for mod_name in ('toon_lib.py', 'toon_core.py', 'toon_build_npr53.py', 'toon_maps.py', 'toon_outline.py', 'toon_surface.py'):
            src = (ROOT / 'zzz_mmd_toon' / 'shader' / mod_name).read_text(encoding='utf-8')
            compile(src, mod_name, 'exec')

    def test_materials_hair_aov_connects_hair_front_without_alpha_inversion(self):
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'materials.py').read_text(encoding='utf-8')
        self.assertNotIn('Hair visibility = 1 - D.alpha', src)
        self.assertNotIn('Hair Front * (1 - D.alpha)', src)
        self.assertIn('_aov(tree, "Hair", source=core.outputs["Hair Front"]', src)


if __name__ == '__main__':
    unittest.main()
