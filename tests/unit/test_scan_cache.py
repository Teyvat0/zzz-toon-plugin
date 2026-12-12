# SPDX-License-Identifier: GPL-3.0-or-later
"""ScanCache：扫描计划复用必须按签名失效、按 TTL 过期，并且返回隔离副本。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zzz_mmd_toon.core import scan_cache


class ScanCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = scan_cache.ScanCache(ttl=60.0)
        self.plan = {'rows': [{'slot': 0, 'name': '髮+', 'nested': {'x': [1, 2]}}], 'errors': []}

    def test_roundtrip_returns_equal_plan(self):
        self.cache.put('sig', self.plan, now=100.0)
        self.assertEqual(self.cache.get('sig', now=101.0), self.plan)

    def test_missing_signature_never_hits(self):
        self.cache.put(None, self.plan, now=100.0)
        self.assertIsNone(self.cache.get(None, now=101.0))
        self.assertIsNone(self.cache.get('sig', now=101.0))

    def test_signature_change_misses(self):
        self.cache.put('sig-a', self.plan, now=100.0)
        self.assertIsNone(self.cache.get('sig-b', now=101.0))

    def test_ttl_expiry_and_clock_skew(self):
        self.cache.put('sig', self.plan, now=100.0)
        self.assertIsNone(self.cache.get('sig', now=100.0 + 61.0))
        self.assertIsNotNone(self.cache.get('sig', now=100.0 + 59.0))
        self.assertIsNone(self.cache.get('sig', now=50.0))   # clock went backwards

    def test_returns_isolated_copy(self):
        self.cache.put('sig', self.plan, now=100.0)
        first = self.cache.get('sig', now=101.0)
        first['rows'][0]['name'] = 'mutated'
        second = self.cache.get('sig', now=102.0)
        self.assertEqual(second['rows'][0]['name'], '髮+')

    def test_put_copies_source_plan(self):
        self.cache.put('sig', self.plan, now=100.0)
        self.plan['rows'][0]['nested']['x'].append(3)
        self.assertEqual(self.cache.get('sig', now=101.0)['rows'][0]['nested']['x'], [1, 2])

    def test_material_edits_invalidate_unchanged_slot_names(self):
        mmd = SimpleNamespace(name_j='镜片', alpha=1., enabled_toon_edge=False)
        mat = SimpleNamespace(name='Material', mmd_material=mmd)
        for key, value in [('alpha', .30), ('name_j', '发夹'), ('enabled_toon_edge', True)]:
            self.cache.put(scan_cache.material_signature(mat), self.plan)
            self.assertEqual(self.cache.get(scan_cache.material_signature(mat)), self.plan)
            setattr(mmd, key, value)
            self.assertIsNone(self.cache.get(scan_cache.material_signature(mat)))
        self.assertIsNone(scan_cache.material_signature(None))

    def test_clear(self):
        self.cache.put('sig', self.plan, now=100.0)
        self.cache.clear()
        self.assertIsNone(self.cache.get('sig', now=101.0))


if __name__ == '__main__':
    unittest.main()
