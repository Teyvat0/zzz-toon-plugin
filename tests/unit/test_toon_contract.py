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

from zzz_mmd_toon import toon_core, toon_outline, toon_surface  # noqa: E402


class ToonContractTests(unittest.TestCase):
    def test_core_sockets_and_ranges(self):
        inputs_by_name = {name: (panel, st, dv, lo, hi) for panel, name, st, dv, lo, hi in toon_core.INPUTS}
        required_inputs = (
            'Base Color', 'Alpha', 'Domain', 'Model Scale', 'Multiply Mode',
            'Normal', 'Normal Blend', 'Light Dir', 'Shade Bias', 'AO',
            'Receive Shadow', 'Light Edge', 'Softness', 'Shadow Depth',
            'Hair Spec', 'Hair Soft', 'Head Center', 'Head Sphere',
            'Rim Strength', 'Rim Width', 'Rim Color', 'Rim AOV Strength',
            'Face SDF', 'Face SDF Mirror', 'Nose Shade', 'Nose Line',
            'Nose Alpha', 'Nose Front', 'Nose Down', 'Nose Color',
            'MatCap', 'MatCap Alpha', 'MatCap Mode',
        )
        for name in required_inputs:
            self.assertIn(name, inputs_by_name)

        self.assertEqual(inputs_by_name['Shade Bias'][3:], (-2, 2))
        self.assertEqual(inputs_by_name['Hair Soft'][4], 1.0)
        self.assertEqual(inputs_by_name['Head Sphere'][4], 2.0)
        self.assertEqual(inputs_by_name['Nose Shade'][3:], (0, 1))
        self.assertEqual(inputs_by_name['Head Center'][0], 'Specular')
        self.assertEqual(inputs_by_name['Light Dir'][0], 'Surface')

        outputs = dict(toon_core.OUTPUTS)
        self.assertEqual(outputs.get('Shader'), 'NodeSocketShader')
        self.assertEqual(outputs.get('AOV Normal'), 'NodeSocketColor')
        self.assertEqual(outputs.get('AOV Rim'), 'NodeSocketColor')

    def test_surface_and_outline_contracts(self):
        self.assertEqual(toon_surface.CORE_NODE, 'ZZZ_Toon')
        self.assertEqual(toon_surface.MAPS_NODE, 'ZZZ_Toon_Maps')
        self.assertEqual(toon_surface.BASE_TINT, 'ZZZ_BaseTint')
        self.assertEqual(toon_surface.ALPHA_MUL, 'ZZZ_AlphaMul')
        self.assertEqual(toon_surface.STOPS, (0.0, 0.2, 0.4, 0.6, 0.8))
        self.assertIn('transparent', inspect.signature(toon_surface.wire).parameters)
        self.assertEqual(toon_outline.SHADER, 'ZZZ_Toon_Outline')

    def test_upstream_shader_mirror_exact_sync(self):
        upstream = ROOT.parents[1] / '8_新着色器' / 'ZZZ_Toon' / 'zzz_toon'
        if not upstream.is_dir():
            self.skipTest('Upstream zzz-toon-shader checkout not present next to plugin repo')
        local = ROOT / 'zzz_mmd_toon'
        # toon_lib/core/build/maps/outline match upstream byte-for-byte; toon_surface.py extends wire() with transparent=False.
        for name in ('toon_lib.py', 'toon_core.py', 'toon_build.py', 'toon_maps.py', 'toon_outline.py'):
            self.assertEqual(
                (local / name).read_bytes(),
                (upstream / name).read_bytes(),
                f'{name} is out of sync with upstream zzz-toon-shader',
            )


if __name__ == '__main__':
    unittest.main()
