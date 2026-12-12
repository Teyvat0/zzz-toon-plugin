# SPDX-License-Identifier: GPL-3.0-or-later
"""P1 磁盘清理、P2 共享摘要、P3 bincount、P5 路径缓存、P6 可达贴图缓存。"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / 'zzz_mmd_toon'
sys.path.insert(0, str(ROOT))
if 'zzz_mmd_toon' not in sys.modules:
    _pkg = types.ModuleType('zzz_mmd_toon')
    _pkg.__path__ = [str(PKG)]
    sys.modules['zzz_mmd_toon'] = _pkg
if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0', tempdir=None)
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.core import dependencies, transaction  # noqa: E402


class PruneRunTests(unittest.TestCase):
    def _make(self, root, names):
        for name in names:
            (root / name).mkdir()
            (root / name / 'x.blend').write_bytes(b'x')

    def test_keeps_newest_and_protects_live_checkpoint(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ['仿ZZZ渲染_20261209_%06d_%08x' % (i, i) for i in (1, 2, 3, 4)]
            self._make(root, names + ['not_ours'])
            protected = [str(root / names[1] / 'x.blend')]
            removed = transaction.prune_runs(root, 2, protected + [str(root / names[3])])
            self.assertEqual(sorted(Path(p).name for p in removed), [names[0]])
            self.assertTrue((root / names[1]).is_dir())        # protected
            self.assertTrue((root / names[2]).is_dir())
            self.assertTrue((root / names[3]).is_dir())        # protected
            self.assertTrue((root / 'not_ours').is_dir())

    def test_keep_zero_and_missing_root_are_noops(self):
        self.assertEqual(transaction.prune_runs('definitely/missing', 3), [])
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make(root, ['仿ZZZ渲染_20261209_000001_00000001'])
            self.assertEqual(transaction.prune_runs(root, 0), [])
            self.assertTrue((root / '仿ZZZ渲染_20261209_000001_00000001').is_dir())


class GraphCacheTests(unittest.TestCase):
    def test_same_tree_is_digested_once(self):
        from zzz_mmd_toon.core import validation
        tree = types.SimpleNamespace(as_pointer=lambda: 7)
        cache, contents = {}, {}
        with patch.object(validation, 'graph_state', return_value={'nodes': []}) as called:
            first = validation._graph_cached(tree, cache, contents)
            second = validation._graph_cached(tree, cache, contents)
        self.assertEqual(called.call_count, 1)
        self.assertIs(first, second)
        self.assertIsNone(validation._graph_cached(None, cache, contents))


class BincountTests(unittest.TestCase):
    def test_bincount_matches_ufunc_add(self):
        arr = np.array([0, 1, 1, 3], dtype='<i4')
        expected = np.zeros(5, dtype=np.int32)
        np.add.at(expected, arr, 1)
        actual = np.bincount(arr, minlength=5).astype(np.int32)
        self.assertTrue(np.array_equal(expected, actual))


class ResolveCacheTests(unittest.TestCase):
    def test_path_resolution_is_cached(self):
        from zzz_mmd_toon.mapping import common
        common._RESOLVE_CACHE.clear()
        with patch.object(common.Path, 'resolve', autospec=True, return_value=Path('/x')) as res:
            first = common._resolve_path('/some/raw')
            second = common._resolve_path('/some/raw')
        self.assertEqual(first, second)
        self.assertEqual(res.call_count, 1)
        common._RESOLVE_CACHE.clear()


class ImageCacheTests(unittest.TestCase):
    def test_active_images_cached_until_invalidated(self):
        parts = {0: types.SimpleNamespace(as_pointer=lambda: 11)}
        dependencies.invalidate_image_cache()
        with patch.object(dependencies, '_active_images', return_value=['img']) as walk:
            self.assertEqual(dependencies.active_images(parts), ['img'])
            self.assertEqual(dependencies.active_images(parts), ['img'])
            self.assertEqual(walk.call_count, 1)
            dependencies.invalidate_image_cache()
            dependencies.active_images(parts)
        self.assertEqual(walk.call_count, 2)
        dependencies.invalidate_image_cache()


if __name__ == '__main__':
    unittest.main()
