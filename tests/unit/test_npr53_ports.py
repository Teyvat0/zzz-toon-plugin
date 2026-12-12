# SPDX-License-Identifier: GPL-3.0-or-later
"""NPR 5.3 节点端口契约：子组端口数与 Core 输入面板锁死，防止改动后文档/资产漂移。"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / 'zzz_mmd_toon' / 'shader' / 'toon_build_npr53.py'
CORE = ROOT / 'zzz_mmd_toon' / 'shader' / 'toon_core.py'

EXPECTED = {
    '_ZZZ53_01_Entry': (6, 8),
    '_ZZZ53_02_AlbedoPrep': (18, 1),
    '_ZZZ53_03_ContactShadow': (2, 1),
    '_ZZZ53_04_NormalBlend': (2, 2),
    '_ZZZ53_05_BodyLighting': (11, 5),
    '_ZZZ53_06_FaceSDF': (21, 3),
    '_ZZZ53_07_ShadePalette': (5, 3),
    '_ZZZ53_08_ToonBands': (17, 2),
    '_ZZZ53_09_Specular': (36, 4),
    '_ZZZ53_10_FresnelRim': (13, 2),
    '_ZZZ53_12_GradeEmission': (9, 2),
    '_ZZZ53_13_OutputAOV': (21, 6),
}
EXPECTED['_ZZZ53_11_MatCapChrome'] = (10, 1)


def _ports():
    tree = ast.parse(BUILDER.read_text(encoding='utf-8'))
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == '_sub_tree':
            kw = {k.arg: k.value for k in node.keywords}
            inputs = kw['inputs']
            if isinstance(inputs, ast.BinOp):
                extra = re.search(r'NPR_EXTENSION_INPUTS = \[(.*?)\n\]', CORE.read_text(encoding='utf-8'), re.S).group(1)
                names = re.findall(r"\('Hair Controls', '([^']+)'", extra)
                hair = [name for name in names if not name.startswith('Eye ')
                        and name not in ('Hair Shadow Tint', 'Hair Light Tint', 'Hair Color Curve')]
                count = len(inputs.left.elts) + len(hair)
            else:
                count = len(inputs.elts)
            found[node.args[0].value] = (count, len(kw['outputs'].elts))
    return found


def _core_inputs():
    text = CORE.read_text(encoding='utf-8')
    body = re.search(r'INPUTS = \[(.*?)\n\]', text, re.S).group(1)
    return re.findall(r"\('([^']+)', '([^']+)'", body)


class PortContract(unittest.TestCase):
    def test_subgroup_ports_match_contract(self):
        self.assertEqual(_ports(), EXPECTED)

    def test_core_input_count_and_new_knobs(self):
        rows = _core_inputs()
        self.assertEqual(len(rows), 78)
        names = [name for _, name in rows]
        for knob in ('Contact Strength', 'Shadow Softness'):
            self.assertIn(knob, names)

    def test_contact_shadow_uses_ambient_occlusion(self):
        source = BUILDER.read_text(encoding='utf-8')
        start = source.index('def _build_contact_shadow')
        end = source.index('def _build_normal_blend')
        block = source[start:end]
        self.assertIn('ShaderNodeAmbientOcclusion', block)
        self.assertIn("('Contact Strength', F, 1.0)", block)
        self.assertNotIn('Clean NPR Contact', block)
        self.assertNotIn("('Model Scale', F, 1.0)]", block)

    def test_shadow_softness_is_an_input(self):
        source = BUILDER.read_text(encoding='utf-8')
        self.assertIn("('Shadow Softness', F, 2.0)", source)
        self.assertIn("gi_l.outputs['Shadow Softness']", source)
        self.assertNotIn("sr.inputs['Softness'].default_value = 2.0", source)


if __name__ == '__main__':
    unittest.main()
