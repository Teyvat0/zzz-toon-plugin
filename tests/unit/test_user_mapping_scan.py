# SPDX-License-Identifier: GPL-3.0-or-later
"""P5：资源扫描跳过用户映射文件 zzz_mapping.json，不再报 not a Unity material JSON。"""
import json
import sys
import tempfile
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

from zzz_mmd_toon.mapping import resources, user_mapping


class UserMappingNotScannedTests(unittest.TestCase):
    def test_constant_matches_user_mapping_file(self):
        self.assertEqual(resources.USER_MAPPING_FILE, user_mapping.FILE)

    def test_catalog_ignores_user_mapping_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / user_mapping.FILE).write_text(json.dumps({'version': 1, 'rows': []}), encoding='utf-8')
            (Path(tmp) / 'other.json').write_text('{}', encoding='utf-8')
            names = [p.name for p in resources._material_json_files(Path(tmp))]
            self.assertEqual(names, ['other.json'])
            catalog = resources.resolve_catalog(tmp)
            self.assertFalse(any(user_mapping.FILE in e for e in catalog['errors']), catalog['errors'])


if __name__ == '__main__':
    unittest.main()