# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.4 包 1：ZZZ_Toon_Core 着色器原版观感对齐单元测试。"""
from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.scene import compositor_post  # noqa: E402
from zzz_mmd_toon.shader import toon_build_npr53, toon_core, toon_outline, toon_surface  # noqa: E402


def _seven_band_weights(s: np.ndarray, a: float):
    a_safe = min(max(a, 1e-4), 0.55)
    den = 2.0 - 3.0 * a_safe
    q = (3.0 + 3.0 * s) / den
    u = (1.0 + 3.0 * s - 1.5 * a_safe) / den
    v = (3.0 * s - 1.0 - 4.5 * a_safe) / den
    t = (s + 0.3333) / a_safe + 0.5
    m = (s - 0.3333) / a_safe + 0.5
    n = m - 1.0
    sat = lambda x: np.clip(x, 0.0, 1.0)
    w_sfade = sat(1.0 - q)
    w_shad = sat(np.minimum(1.0 - t, q))
    w_shfade = sat(np.minimum(t, 1.0 - u))
    w_shal = sat(np.minimum(1.0 - m, u))
    w_sss = sat(np.minimum(1.0 - n, m))
    w_front = sat(np.minimum(n, 1.0 - v))
    w_lit = sat(v)
    return w_sfade, w_shad, w_shfade, w_shal, w_sss, w_front, w_lit


class TestV094ShaderParity(unittest.TestCase):
    def test_seven_band_weights_partition_unity_and_no_hard_darken(self):
        s = np.linspace(-1.5, 1.5, 1201, dtype=np.float64)
        for a in (0.005, 0.03, 0.08, 0.25, 0.50):
            ws = _seven_band_weights(s, a)
            total = sum(ws)
            np.testing.assert_allclose(total, 1.0, atol=1e-3, err_msg=f'a={a} 权重和偏离 1.0')
            for w in ws:
                self.assertTrue((w >= 0.0).all() and (w <= 1.0).all())

        # 验证皮肤与非皮肤两套全局色温表完整且分离
        expected_keys = {'shadow_fade', 'shadow', 'shallow_fade', 'shallow', 'sss', 'front'}
        self.assertEqual(set(toon_build_npr53.POST_TINTS.keys()), expected_keys)
        self.assertEqual(set(toon_build_npr53.SKIN_TINTS.keys()), expected_keys)
        # 皮肤阴影应比非皮肤更明亮偏暖粉，非皮肤阴影更冷
        self.assertGreater(toon_build_npr53.SKIN_TINTS['shadow'][0], toon_build_npr53.POST_TINTS['shadow'][0])

        # 通过 AST 验证 _build_shade_palette 已去除 0.791 与 0.61 硬压暗常数（忽略注释）
        import ast
        tree = ast.parse(Path(toon_build_npr53.__file__).read_text(encoding='utf-8'))
        pal_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_build_shade_palette')
        pal_nums = {
            round(node.value, 4) for node in ast.walk(pal_fn)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
        }
        self.assertNotIn(0.791, pal_nums)
        self.assertNotIn(0.61, pal_nums)
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        pal_block = src[src.index('def _build_shade_palette'):src.index('def _build_toon_bands')]
        self.assertIn('Shallow x Shade Gain', pal_block)
        self.assertIn('Deep x Shade Gain', pal_block)

    def test_shadow_progressive_albedo_purify_and_defaults(self):
        by_name = {name: dv for _, name, _, dv, _, _ in toon_core.INPUTS}
        # 默认开启非皮肤暗部提纯，同时解除双重 ToneMapping 压暗
        self.assertEqual(by_name['Albedo Purify'], 1.0)
        self.assertEqual(by_name['Exposure'], 1.0)
        self.assertEqual(by_name['Tone Curve'], 0.0)

        surf_src = Path(toon_surface.__file__).read_text(encoding='utf-8')
        self.assertIn("core.inputs['Albedo Purify'].default_value = 1.0", surf_src)
        self.assertGreaterEqual(int(toon_surface.NPR_VERSION), 18)

        # 通过 AST 验证提纯曲线常数已从 _build_albedo_prep 迁至 _build_toon_bands（忽略注释）
        import ast
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        tree = ast.parse(src)
        albedo_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_build_albedo_prep')
        bands_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_build_toon_bands')
        albedo_nums = {
            round(node.value, 4) for node in ast.walk(albedo_fn)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
        }
        bands_nums = {
            round(node.value, 4) for node in ast.walk(bands_fn)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
        }
        self.assertNotIn(1.4375, albedo_nums)
        self.assertIn(1.4375, bands_nums)
        self.assertIn(0.2875, bands_nums)
        bands_block = src[src.index('def _build_toon_bands'):src.index('def _build_specular')]
        self.assertIn('Shadow-Progressive Power', bands_block)
        self.assertIn('Dark Cloth Anti-Crush', bands_block)

        # 数值校验：受光面 w_lit+w_front=1 -> power=1.0；深阴影 -> 1.4375+0.2875*L；黑丝(L=0.01) -> protect=0
        def smoothstep(x, lo, hi):
            t = max(0.0, min(1.0, (x - lo) / (hi - lo)))
            return t * t * (3.0 - 2.0 * t)

        def effective_gamma(lum, yn, skin=0.0, purify=1.0):
            p_dark = 1.4375 + 0.2875 * lum
            eff = p_dark + yn * (1.0 - p_dark)
            dark_prot = smoothstep(lum, 0.03, 0.14)
            w = purify * (1.0 - skin) * dark_prot
            return 1.0 + w * (eff - 1.0)

        self.assertAlmostEqual(effective_gamma(0.5, yn=1.0), 1.0, places=6)
        self.assertAlmostEqual(effective_gamma(0.5, yn=0.0), 1.4375 + 0.2875 * 0.5, places=6)
        self.assertAlmostEqual(effective_gamma(0.5, yn=0.0, skin=1.0), 1.0, places=6)
        self.assertAlmostEqual(effective_gamma(0.01, yn=0.0), 1.0, places=6)

    def test_builtin_lut_calibration_whitepoint_and_neutral_axis(self):
        arr = compositor_post.builtin_lut_rgba(32)
        self.assertEqual(arr.shape, (32, 1024, 4))
        self.assertEqual(arr.dtype, np.float32)
        self.assertGreaterEqual(int(compositor_post.VERSION), 8)
        # 严格检查中性灰轴（r == g == b）完全无色偏
        grid = arr.reshape(32, 32, 32, 4)
        for idx in range(32):
            rgb = grid[idx, idx, idx, :3]
            self.assertAlmostEqual(float(rgb[0]), float(rgb[1]), places=5)
            self.assertAlmostEqual(float(rgb[1]), float(rgb[2]), places=5)
        # 验证最大格点保持 HDR > 1.3 供 4 层 Bloom 捕获，纯黑为 0
        self.assertTrue(np.allclose(grid[0, 0, 0, :3], 0.0, atol=1e-6))
        self.assertGreater(float(grid[31, 31, 31, 0]), 1.3)
        # 验证 Standard + 默认 Contrast=1.12 下亮肤色(0.85)与纯白漫反射(1.0)留出 Bloom 裕量不硬裁切死白
        def _eval_lut_gray(x):
            u = max(0.0, min(1.0, (math.log2(max(x, 2.0 ** compositor_post.LOG_MIN)) - compositor_post.LOG_MIN)
                                  / (compositor_post.LOG_MAX - compositor_post.LOG_MIN)))
            pos = u * 31.0
            i0 = int(math.floor(pos))
            i1 = min(31, i0 + 1)
            frac = pos - i0
            return float(grid[i0, i0, i0, 0] * (1.0 - frac) + grid[i1, i1, i1, 0] * frac)

        def _with_c112(y):
            return 0.18 * ((max(y, 1e-5) / 0.18) ** 1.12)

        self.assertLess(_with_c112(_eval_lut_gray(0.85)), 0.90)
        self.assertLess(_with_c112(_eval_lut_gray(1.00)), 0.985)
        self.assertGreater(_with_c112(_eval_lut_gray(1.00)), 0.92)
        self.assertGreater(_with_c112(_eval_lut_gray(2.00)), 1.25)

    def test_toon_ggx_overlay_matcap_rim_and_outline_contracts(self):
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        spec_block = src[src.index('def _build_specular'):src.index('def _build_fresnel_rim')]
        self.assertIn('ShaderNodeLightEvaluation', spec_block)
        self.assertIn('Toon-GGX Cut', spec_block)
        self.assertIn('HDR Bloom Tail', spec_block)
        self.assertIn('Matte Gloss Restrain', spec_block)
        self.assertIn('F0 Dielectric vs Metal', spec_block)

        rim_block = src[src.index('def _build_fresnel_rim'):src.index('def _build_matcap_chrome')]
        self.assertIn('Rim Camera Distance', rim_block)
        self.assertIn('Vertical Attenuation', rim_block)
        self.assertIn('Far Distance Fade', rim_block)
        self.assertIn('Dielectric Albedo-Dir Rim', rim_block)
        self.assertIn('Metallic F0 Rim', rim_block)

        mc_block = src[src.index('def _build_matcap_chrome'):src.index('def _build_grade_emission')]
        self.assertIn('(T - 0.5) * ColorBurst', mc_block)
        self.assertIn('sat(Overlay MatCap)', mc_block)
        self.assertIn('MatCap Color Burst', mc_block)

        # Overlay MatCap 中灰轴数值校验：T=0.5 恒为 0.5，暗部 T=0.2 在 ColorBurst=1.0 压至 0.0 而非提灰
        def overlay_matcap(t, burst):
            return max(0.0, min(1.0, t + (t - 0.5) * burst))

        self.assertAlmostEqual(overlay_matcap(0.5, 1.5), 0.5, places=6)
        self.assertAlmostEqual(overlay_matcap(0.2, 1.0), 0.0, places=6)
        self.assertAlmostEqual(overlay_matcap(0.8, 1.0), 1.0, places=6)

        # 描边色 pow(0.5 * OutlineColor, 1.5) 曲线与版本校验
        self.assertGreaterEqual(int(toon_outline.VERSION), 7)
        ol_src = Path(toon_outline.__file__).read_text(encoding='utf-8')
        self.assertIn('pow(0.5 * OutlineColor, 1.5)', ol_src)
        self.assertIn("shaped_gm.inputs['Gamma'].default_value = 1.5", ol_src)
        self.assertAlmostEqual((0.5 * 1.0) ** 1.5, 0.353553, places=5)
        self.assertLess((0.5 * 0.4) ** 1.5, 0.10)

    def test_shadow_floor_bloom_defaults_and_stocking_velvet_model(self):
        # 1. 阴影防死黑托底与非皮肤微提亮
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        pal_block = src[src.index('def _build_shade_palette'):src.index('def _build_toon_bands')]
        self.assertIn('Deep Anti-Crush Floor', pal_block)
        self.assertIn('0.62', pal_block)
        lit_block = src[src.index('def _build_body_lighting'):src.index('def _build_face_sdf')]
        self.assertIn('-0.14', lit_block)
        self.assertNotIn('-0.22', lit_block)
        self.assertGreaterEqual(toon_build_npr53.POST_TINTS['shadow'][0], 0.90)

        # 2. 默认 Bloom 温和拉大（0.58 / 0.72）且版本递增
        self.assertGreaterEqual(int(compositor_post.VERSION), 10)
        comp_src = Path(compositor_post.__file__).read_text(encoding='utf-8')
        self.assertIn("('Threshold', 'NodeSocketFloat', 0.58,", comp_src)
        self.assertIn("('Intensity', 'NodeSocketFloat', 0.72,", comp_src)
        from zzz_mmd_toon.scene import art_grade, renderer_rim, stage_presets
        self.assertAlmostEqual(art_grade.PRESETS['游戏标准'][2], 1.00, places=6)
        self.assertAlmostEqual(art_grade.PRESETS['游戏标准'][7], 0.72, places=6)
        self.assertAlmostEqual(stage_presets.LIGHT_PRESETS['STUDIO_SOFT']['bloom_threshold'], 0.58, places=6)
        self.assertAlmostEqual(stage_presets.LIGHT_PRESETS['STUDIO_SOFT']['bloom_intensity'], 0.72, places=6)
        rim_src = Path(renderer_rim.__file__).read_text(encoding='utf-8')
        self.assertIn("bloom.inputs['Threshold'].default_value = 0.58", rim_src)
        self.assertIn("bloom.inputs['Intensity'].default_value = 0.72", rim_src)

        # 3. 丝袜光学曲线：黑丝边缘压暗 0.34+0.66*sheer，白丝柔边 0.82+0.18*sheer + 中段丝绒峰值 |N·V|≈0.43
        albedo_block = src[src.index('def _build_albedo_prep'):src.index('def _build_contact_shadow')]
        self.assertIn('Fabric Velvet Sheen', albedo_block)
        self.assertIn('0.66, 0.34', albedo_block)
        self.assertIn('Light Stocking Mask', albedo_block)
        self.assertIn('Adaptive Edge Darken', albedo_block)
        self.assertIn('0.18, 0.82', albedo_block)
        ndv = np.linspace(0.01, 0.99, 981)
        velvet = np.clip((ndv ** 1.2) * ((1.0 - ndv) ** 1.6) * 6.5, 0.0, 1.0)
        peak_ndv = float(ndv[int(np.argmax(velvet))])
        self.assertGreater(peak_ndv, 0.35)
        self.assertLess(peak_ndv, 0.50)

        # 4. 游戏模式 _stocking_opaque_look 区分原图/PMX重绘黑丝与白丝亮度自适应；PMX 预设与金属排除分类
        self.assertGreaterEqual(int(toon_surface.NPR_VERSION), 21)
        mat_src = Path(ROOT / 'zzz_mmd_toon' / 'shader' / 'materials.py').read_text(encoding='utf-8')
        stock_fn = mat_src[mat_src.index('def _stocking_opaque_look'):mat_src.index('def _core_params')]
        self.assertIn("('Stocking Amount', 0.90)", stock_fn)
        self.assertIn("('Softness', 0.14)", stock_fn)
        self.assertIn('0.84, (0.58, 0.40, 0.35, 1.0), 0.94, 1.05', stock_fn)
        self.assertIn('0.96, (0.38, 0.28, 0.26, 1.0), 0.78, 0.88', stock_fn)
        self.assertIn('0.18', stock_fn)
        self.assertIn('0.45', stock_fn)
        self.assertIn('(0.78, 0.79, 0.88, 1.0)', stock_fn)
        self.assertNotIn("('Stocking Amount', 0.0)", stock_fn)
        self.assertIn('def _apply_body_socks_id_look', mat_src)
        self.assertIn('Body Socks Albedo Grade', mat_src)
        self.assertIn('Body Dark Socks Mask', mat_src)
        self.assertIn('ZZZ_Toon.BodySocksSlots', mat_src)
        pmx_src = Path(ROOT / 'zzz_mmd_toon' / 'shader' / 'pmx_materials.py').read_text(encoding='utf-8')
        self.assertIn("'StockingAmount': 0.90", pmx_src)
        from zzz_mmd_toon.mapping import pmx_classify
        self.assertEqual(pmx_classify.classify_slot_name('袜-alpha'), 'stocking')
        self.assertEqual(pmx_classify.classify_slot_name('袜金属'), 'body')
        self.assertEqual(pmx_classify.classify_slot_name('袜金属+'), 'body')


if __name__ == '__main__':
    unittest.main()
