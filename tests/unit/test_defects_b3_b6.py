# SPDX-License-Identifier: GPL-3.0-or-later
"""B3 静默吞异常、B4 E2E 的 + 判定、B5 release 不再 add -A、B6 法线朝内槽不再算待映射。"""
import ast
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


def _handlers_that_only_pass(path, funcs=None):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    hits = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if funcs and fn.name not in funcs:
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                hits.append((fn.name, node.lineno))
    return hits


class SilentExceptionTests(unittest.TestCase):
    def test_flagged_handlers_log_instead_of_pass(self):
        cases = {
            PKG / 'scene' / 'lighting.py': {'set_main_light'},
            PKG / 'ui' / 'live_tune.py': {'_runner'},
            PKG / 'core' / 'capabilities.py': {'_material_has_property'},
        }
        for path, funcs in cases.items():
            with self.subTest(file=path.name):
                self.assertEqual(_handlers_that_only_pass(path, funcs), [])
                self.assertIn('_log.warning', path.read_text(encoding='utf-8'))


class ReleaseScriptTests(unittest.TestCase):
    def test_publish_never_stages_everything(self):
        src = (ROOT / 'release.py').read_text(encoding='utf-8')
        self.assertNotIn("'add', '-A'", src)
        self.assertIn("'add', '--'", src)


class E2EAdditiveRuleTests(unittest.TestCase):
    def test_e2e_uses_shared_additive_rule(self):
        src = (ROOT / 'tests' / 'blender' / 'blender_53_e2e.py').read_text(encoding='utf-8')
        self.assertNotIn("endswith('+')", src)
        self.assertIn('is_additive_overlay', src)


class ReversedNormalPendingTests(unittest.TestCase):
    def test_reversed_normal_slot_is_not_pending(self):
        # ui.state 依赖 bpy 属性类型，这里只取 pending 函数体单独执行
        src = (PKG / 'ui' / 'state.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'pending')
        ns = {'is_additive_overlay': __import__('zzz_mmd_toon.core.constants', fromlist=['x']).is_additive_overlay}
        exec(compile(ast.Module([fn], []), 'pending', 'exec'), ns)
        pending = ns['pending']
        row = types.SimpleNamespace
        self.assertTrue(pending(row(source_name='衣内', keep_original=True, user_selected=False, reversed_normals=False)))
        self.assertFalse(pending(row(source_name='衣内', keep_original=True, user_selected=False, reversed_normals=True)))
        self.assertFalse(pending(row(source_name='髮+', keep_original=True, user_selected=False, reversed_normals=False)))
        self.assertFalse(pending(row(source_name='x', keep_original=False, user_selected=False, reversed_normals=False)))


if __name__ == '__main__':
    unittest.main()
