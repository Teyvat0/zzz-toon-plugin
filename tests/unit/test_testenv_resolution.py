# SPDX-License-Identifier: GPL-3.0-or-later
"""tests/testenv 的 MMD Tools 目录解析：优先运行中的 Blender 版本，而不是固定 4.4。"""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / 'tests'
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
import testenv


def _touch(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / '__init__.py').write_text('', encoding='utf-8')
    return path


class MmdParentResolution(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix='zzz-testenv-'))
        self.appdata = self.tmp / 'appdata'
        self.home = self.tmp / 'home'
        self.home.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(os.environ, {'APPDATA': str(self.appdata)}, clear=False)
        self._env.start()
        os.environ.pop('ZZZ_MMD_TOOLS_PARENT', None)
        self._home = mock.patch.object(Path, 'home', staticmethod(lambda: self.home))
        self._home.start()

    def tearDown(self):
        self._home.stop()
        self._env.stop()

    def _install(self, version, repo='user_default', base=None):
        ext = (base or (self.appdata / 'Blender Foundation' / 'Blender')) / version / 'extensions' / repo
        return _touch(ext / 'mmd_tools')

    def _with_bpy(self, version):
        stub = types.ModuleType('bpy')
        stub.app = types.SimpleNamespace(version=version, version_string='%d.%d.0' % version[:2])
        return mock.patch.dict(sys.modules, {'bpy': stub})

    def test_prefers_running_blender_version(self):
        self._install('4.4')
        self._install('5.3')
        with self._with_bpy((5, 3, 0)):
            found = testenv.mmd_parent()
        self.assertEqual(found.name, 'user_default')
        self.assertEqual(found.parents[1].name, '5.3')

    def test_falls_back_when_no_bpy(self):
        self._install('5.3')
        modules = dict(sys.modules)
        modules.pop('bpy', None)
        with mock.patch.dict(sys.modules, modules, clear=True):
            found = testenv.mmd_parent()
        self.assertEqual(found.parents[1].name, '5.3')

    def test_env_override_wins(self):
        override = _touch(self.tmp / 'custom' / 'mmd_tools')
        with mock.patch.dict(os.environ, {'ZZZ_MMD_TOOLS_PARENT': str(override.parent)}):
            found = testenv.mmd_parent()
        self.assertEqual(found, override.parent)
        self.assertTrue((found / 'mmd_tools').is_dir())

    def test_asset_discovery_and_explicit_override(self):
        base = self.tmp / 'ZZZ-Characters'
        base.mkdir()
        data = {'sample': ('example.pmx', str(base / 'character' / 'skin'))}
        with mock.patch.object(testenv, 'fixtures', return_value=data), mock.patch.dict(
                os.environ, {'ZZZ_FIXTURES': 'local.json', 'ZZZ_ASSETS_DIR': ''}):
            self.assertEqual(testenv.assets_dir(), base)
            os.environ['ZZZ_ASSETS_DIR'] = str(self.tmp)
            self.assertEqual(testenv.assets_dir(), self.tmp)

    def test_missing_raises(self):
        with self._with_bpy((5, 3, 0)):
            with self.assertRaises(RuntimeError):
                testenv.mmd_parent()


if __name__ == '__main__':
    unittest.main()
