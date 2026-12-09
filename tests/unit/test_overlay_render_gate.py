# SPDX-License-Identifier: GPL-3.0-or-later
"""加法叠层（+）是否丢弃，取决于它有没有绑上底槽 JSON（D44）。

伊芙琳的 外套+ 是红色内衬：它由 _inherit_additive_overlay 绑到外套的 JSON 上，
必须按 Additive Mode 渲染；只有继承失败（髮+ 之类）的才是无意义叠层，才丢弃。
"""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / 'zzz_mmd_toon'
sys.path.insert(0, str(ROOT))
if 'zzz_mmd_toon' not in sys.modules:
    _pkg = types.ModuleType('zzz_mmd_toon')
    _pkg.__path__ = [str(PKG)]
    sys.modules['zzz_mmd_toon'] = _pkg


class OverlayRenderGate(unittest.TestCase):
    def test_renderer_only_drops_unbound_overlays(self):
        src = (PKG / 'scene' / 'renderer.py').read_text(encoding='utf-8')
        self.assertIn("duplicate=overlay and bool(row.get('additive_duplicate'))", src)
        self.assertIn("unproven=overlay and not duplicate and bool(row.get('additive_unproven'))", src)
        self.assertIn("elif unproven:", src)
        self.assertIn('ZZZ_加法叠层_未证明_', src)

    def test_unbound_plus_layer_renders_not_dropped(self):
        src = (PKG / 'mapping' / 'auto_mapping.py').read_text(encoding='utf-8')
        self.assertIn("row['additive_unproven'] = True", src)
        self.assertNotIn("'additive_overlay_skipped'] = True\n                row['warnings'].append('加法叠层", src)

    def test_duplicate_evidence_marks_repeat_layers(self):
        src = (PKG / 'mapping' / 'auto_mapping.py').read_text(encoding='utf-8')
        self.assertIn('def _mark_additive_duplicates', src)
        self.assertIn("polys_ratio >= 0.85 and area_ratio >= 0.70", src)
        self.assertIn("row['additive_duplicate'] = duplicate", src)

    def test_inheritance_keeps_source_albedo_for_bound_overlays(self):
        src = (PKG / 'mapping' / 'auto_mapping.py').read_text(encoding='utf-8')
        block = src[src.index('def _inherit_additive_overlay'):]
        block = block[:block.index('def ', block.index('return rows'))]
        self.assertIn("row['preserve_source_texture'] = True", block)
        self.assertIn("row['keep_original'] = False", block)


if __name__ == '__main__':
    unittest.main()
