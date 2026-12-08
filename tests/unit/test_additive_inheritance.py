# SPDX-License-Identifier: GPL-3.0-or-later
"""'+' 加法叠层的绑定继承：同对象同角色、同名去 + 的底槽，且不覆盖已解析槽。"""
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
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.mapping import auto_mapping


def row(name, role, stem=None, **extra):
    data = {'slot': extra.pop('slot', 0), 'name': name, 'role': role,
            'stem': stem, 'evidence': [], 'warnings': []}
    if stem is None:
        data['unresolved_reason'] = '无法唯一关联材质JSON/atlas/state'
    data.update(extra)
    return data


class AdditiveInheritanceTests(unittest.TestCase):
    def test_inherits_from_same_named_base(self):
        base = row('袜-金属', 'stocking', 'MAT_Claret_Body_2_UI', slot=36,
                   json_path='C:/res/Body_2.json', texture_overrides={'A': 1}, confidence=0.9)
        overlay = row('袜-金属+', 'stocking', None, slot=41)
        rows = auto_mapping._inherit_additive_overlay([base, overlay])
        resolved = rows[1]
        self.assertEqual(resolved['stem'], 'MAT_Claret_Body_2_UI')
        self.assertEqual(resolved['json_path'], 'C:/res/Body_2.json')
        self.assertTrue(resolved['preserve_source_texture'])
        self.assertNotIn('unresolved_reason', resolved)
        self.assertEqual(resolved['texture_overrides'], {'A': 1})
        self.assertEqual(resolved['binding_evidence']['schema'], 'additive-overlay-name-inheritance.v1')
        self.assertEqual(resolved['binding_evidence']['donor_slot'], 36)
        self.assertFalse(resolved.get('keep_original'))
        self.assertTrue(any('同名底槽' in text for text in resolved['evidence']))
        self.assertTrue(any('Additive Mode' in text for text in resolved['warnings']))

    def test_overrides_are_copied_not_shared(self):
        base = row('发', 'hair', 'MAT_Hair', texture_overrides={'A': 1})
        overlay = row('发+', 'hair')
        rows = auto_mapping._inherit_additive_overlay([base, overlay])
        rows[1]['texture_overrides']['A'] = 2
        self.assertEqual(base['texture_overrides'], {'A': 1})

    def test_role_mismatch_is_not_inherited(self):
        base = row('发', 'body', 'MAT_Hair')
        overlay = row('发+', 'hair')
        rows = auto_mapping._inherit_additive_overlay([base, overlay])
        self.assertIsNone(rows[1]['stem'])
        self.assertIn('unresolved_reason', rows[1])

    def test_missing_base_is_not_inherited(self):
        overlay = row('袜-金属+', 'stocking')
        rows = auto_mapping._inherit_additive_overlay([overlay])
        self.assertIsNone(rows[0]['stem'])

    def test_resolved_overlay_is_untouched(self):
        base = row('发', 'hair', 'MAT_A')
        overlay = row('发+', 'hair', 'MAT_B')
        rows = auto_mapping._inherit_additive_overlay([base, overlay])
        self.assertEqual(rows[1]['stem'], 'MAT_B')
        self.assertFalse(rows[1].get('preserve_source_texture'))


if __name__ == '__main__':
    unittest.main()
