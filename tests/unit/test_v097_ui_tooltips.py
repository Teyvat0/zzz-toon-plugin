# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.7 全 UI 术语悬停括号白话解释自动化校验。"""
import ast
import unittest
from pathlib import Path

UI_DIR = Path(__file__).resolve().parents[2] / 'zzz_mmd_toon' / 'ui'

JARGON_TOKENS = (
    'LUT', 'Bloom', 'SDF', 'JSON', 'PMX', 'FBX', 'VMD', 'NLA', 'Action',
    'ShapeKey', 'Light Linking', 'EEVEE', 'Bullet', '非碰撞约束', '刚体',
    'Global Scale', 'UV2', 'Phong', '景深', '色散', '屏幕边缘光',
    '光栅发影', '回退点', '中灰枢轴', '色温', '眼透层',
)


class TestV097UITooltips(unittest.TestCase):
    def test_jargon_tooltips_include_plain_language_summary(self):
        missing = []
        bad_parens = []
        for path in sorted(UI_DIR.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            for node in ast.walk(tree):
                text = None
                if isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name) and tgt.id == 'bl_description':
                            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                                text = node.value.value
                elif isinstance(node, ast.keyword) and node.arg == 'description':
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        text = node.value.value
                if not text:
                    continue
                if text.count('（') != text.count('）'):
                    bad_parens.append(f'{path.name}:{node.lineno}: {text}')
                if any(tok in text for tok in JARGON_TOKENS):
                    if '（简单说：' not in text:
                        missing.append(f'{path.name}:{node.lineno}: {text}')
        self.assertEqual(bad_parens, [], '中文括号不匹配:\n' + '\n'.join(bad_parens))
        self.assertEqual(missing, [], '以下含术语的悬停提示缺少「（简单说：...）」:\n' + '\n'.join(missing))


if __name__ == '__main__':
    unittest.main()
