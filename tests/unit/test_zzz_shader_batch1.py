# SPDX-License-Identifier: GPL-3.0-or-later
"""借鉴 ZZZ-SHADER 第一批（P0-1 / P0-2 / P0-3）单元测试。"""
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
    _bpy.types = types.SimpleNamespace(
        Operator=type('Operator', (), {}),
        Panel=type('Panel', (), {}),
        UIList=type('UIList', (), {}),
        PropertyGroup=type('PropertyGroup', (), {}),
        AddonPreferences=type('AddonPreferences', (), {}),
    )
    sys.modules['bpy'] = _bpy
if 'bpy.props' not in sys.modules:
    _props = types.ModuleType('bpy.props')
    for _fn in ('BoolProperty', 'StringProperty', 'FloatProperty', 'IntProperty',
                'EnumProperty', 'FloatVectorProperty', 'PointerProperty', 'CollectionProperty'):
        setattr(_props, _fn, lambda *a, **kw: None)
    sys.modules['bpy.props'] = _props

from zzz_mmd_toon.scene import compositor_post, renderer_rim


class Batch1Tests(unittest.TestCase):
    def test_bloom_soft_compress_math_continuity(self):
        # 验证绝区零实机 Bloom 立方根软压在 x=0.3 处 C0 连续且高 HDR 被柔和压缩
        def soft_compress(x):
            x = max(x, 0.0)
            if x < 0.300000012:
                return x
            return 1.49380159 * (x ** (1.0 / 3.0)) - 0.699999988

        self.assertAlmostEqual(soft_compress(0.0), 0.0, places=6)
        self.assertAlmostEqual(soft_compress(0.299999), 0.299999, places=5)
        self.assertAlmostEqual(soft_compress(0.300001), 0.300001, places=4)
        self.assertLess(soft_compress(2.0), 1.25)
        self.assertGreater(soft_compress(2.0), 1.10)
        self.assertLess(soft_compress(5.0), 1.95)

    def test_p0_1_viewport_compositor_toggle_operator(self):
        op_src = (ROOT / 'zzz_mmd_toon/ui/operators_main.py').read_text(encoding='utf-8')
        init_src = (ROOT / 'zzz_mmd_toon/ui/__init__.py').read_text(encoding='utf-8')
        panel_src = (ROOT / 'zzz_mmd_toon/ui/panels_mapping.py').read_text(encoding='utf-8')

        self.assertIn("bl_idname = 'zzz_toon.toggle_viewport_compositor'", op_src)
        self.assertIn('ZZZ_OT_toggle_viewport_compositor', init_src)
        self.assertIn("zzz_toon.toggle_viewport_compositor", panel_src)

        # 直接对 execute 逻辑做状态翻转单元测试
        class _DummyOp:
            def __init__(self):
                self.reports = []

            def report(self, kind, msg):
                self.reports.append((kind, msg))

        from zzz_mmd_toon.ui.operators_main import ZZZ_OT_toggle_viewport_compositor
        shading = types.SimpleNamespace(use_compositor='DISABLED', type='SOLID')
        ctx = types.SimpleNamespace(space_data=types.SimpleNamespace(type='VIEW_3D', shading=shading))
        op = _DummyOp()
        res = ZZZ_OT_toggle_viewport_compositor.execute(op, ctx)
        self.assertEqual(res, {'FINISHED'})
        self.assertEqual(shading.use_compositor, 'ALWAYS')
        self.assertTrue(any('Rendered' in m for _, m in op.reports))

        res2 = ZZZ_OT_toggle_viewport_compositor.execute(op, ctx)
        self.assertEqual(res2, {'FINISHED'})
        self.assertEqual(shading.use_compositor, 'DISABLED')

        bad_ctx = types.SimpleNamespace(space_data=types.SimpleNamespace(type='PROPERTIES'))
        self.assertEqual(ZZZ_OT_toggle_viewport_compositor.execute(op, bad_ctx), {'CANCELLED'})

    def test_p0_2_compositor_bloom_soft_compress_and_alpha_chain(self):
        self.assertGreaterEqual(int(compositor_post.VERSION), 5)
        self.assertGreaterEqual(int(renderer_rim.VERSION), 4)
        cp_src = (ROOT / 'zzz_mmd_toon/scene/compositor_post.py').read_text(encoding='utf-8')
        self.assertIn('1.49380159', cp_src)
        self.assertIn('0.300000012', cp_src)
        rr_src = (ROOT / 'zzz_mmd_toon/scene/renderer_rim.py').read_text(encoding='utf-8')
        self.assertIn("bloom.outputs['Glow']", rr_src)
        self.assertIn("set_alpha_replace_node(tree, final, out_alpha, name='ZZZ_PreserveAlpha')", rr_src)

    def test_p0_3_eye_through_dynamic_view_fade_in_npr53(self):
        tb_src = (ROOT / 'zzz_mmd_toon/shader/toon_build_npr53.py').read_text(encoding='utf-8')
        self.assertIn("geo.outputs['Incoming'], gi_a.outputs['Head Forward']", tb_src)
        self.assertIn("Eye-Through View Fade", tb_src)


if __name__ == '__main__':
    unittest.main()
