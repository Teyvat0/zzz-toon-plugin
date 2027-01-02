# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.8 阶段 1 单元测试：Blender 5.3 原生 NPR 后端、节点禁令与构建器契约。"""
import ast
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy_stub = types.ModuleType('bpy')
    _bpy_stub.app = types.SimpleNamespace(version=(4, 4, 0), version_string='4.4.0')
    _bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy_stub

from unittest import mock
from zzz_mmd_toon.core import capabilities, constants, queries
from zzz_mmd_toon.mapping import auto_mapping, pmx_classify, resources
from zzz_mmd_toon.mapping import auto_mapping
from zzz_mmd_toon.mmd import native_split
from zzz_mmd_toon.scene import compositor_post
from zzz_mmd_toon.shader import backend as shader_backend
from zzz_mmd_toon.shader import backend_npr53, toon_build_npr53, toon_core, toon_lib


class _FakeSocket:
    def __init__(self, name='', default_value=0.0):
        self.name = name
        self.default_value = default_value


class _FakeNode:
    def __init__(self, bl_idname):
        self.bl_idname = bl_idname
        self.operation = ''
        self.use_clamp = False
        self.data_type = ''
        self.blend_type = ''
        self.reference_dimension = ''
        self.filter_type = ''
        self.space = ''
        self.use_relative = False
        self.factor_x = 0.0
        self.factor_y = 0.0
        self.mode = ''
        self.name = ''
        if bl_idname == 'CompositorNodeRelativeToPixel':
            self.inputs = [_FakeSocket('Value', (0.0, 0.0)), _FakeSocket('Value', 0.0), _FakeSocket('Image', (0, 0, 0, 1))]
            self.outputs = [_FakeSocket('Value'), _FakeSocket('Value')]
        elif bl_idname == 'CompositorNodeBlur':
            self.inputs = {0: _FakeSocket('Image'), 'Image': _FakeSocket('Image'), 'Size': _FakeSocket('Size', (0.0, 0.0)), 'Type': _FakeSocket('Type', 'Gaussian')}
            self.outputs = [_FakeSocket('Image')]
        elif bl_idname == 'CompositorNodeMapUV':
            self.inputs = {'Image': _FakeSocket('Image'), 'UV': _FakeSocket('UV'), 'Interpolation': _FakeSocket('Interpolation', 'Bilinear')}
            self.outputs = [_FakeSocket('Image')]
        elif bl_idname == 'CompositorNodeScale':
            self.inputs = {0: _FakeSocket('Image'), 'Type': _FakeSocket('Type', 'Relative'), 'X': _FakeSocket('X', 1.0), 'Y': _FakeSocket('Y', 1.0)}
            self.outputs = [_FakeSocket('Image')]
        elif bl_idname == 'CompositorNodeSetAlpha':
            self.inputs = {'Image': _FakeSocket('Image'), 'Alpha': _FakeSocket('Alpha', 1.0), 'Type': _FakeSocket('Type', 'Apply Mask')}
            self.outputs = [_FakeSocket('Image')]
        elif bl_idname == 'ShaderNodeMix':
            self.inputs = [_FakeSocket(str(i), 0.0) for i in range(10)]
            self.outputs = [_FakeSocket(str(i)) for i in range(4)]
        else:
            self.inputs = [_FakeSocket(str(i), 0.0) for i in range(4)]
            self.outputs = [_FakeSocket(str(i)) for i in range(2)]


class _FakeTree:
    def __init__(self):
        self.created = []
        self.links_made = []
        self.nodes = types.SimpleNamespace(new=self._new)
        self.links = types.SimpleNamespace(new=self._link)

    def _new(self, kind):
        n = _FakeNode(kind)
        self.created.append(n)
        return n

    def _link(self, a, b):
        self.links_made.append((a, b))


class NPR53BackendUnitTests(unittest.TestCase):
    def test_npr53_required_nodes_match_capabilities(self):
        self.assertEqual(
            capabilities.NPR53_REQUIRED_NODES,
            toon_build_npr53.NPR53_REQUIRED_NODES,
        )
        self.assertIn('ShaderNodeShadowRaycast', capabilities.NPR53_REQUIRED_NODES)
        self.assertNotIn('ShaderNodeShaderInfo', capabilities.NPR53_REQUIRED_NODES)
        self.assertNotIn('ShaderNodeScreenspaceInfo', capabilities.NPR53_REQUIRED_NODES)

    def test_toon_build_npr53_has_no_goo_nodes_in_ast(self):
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'toon_build_npr53.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        string_literals = {
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        self.assertNotIn('ShaderNodeShaderInfo', string_literals)
        self.assertNotIn('ShaderNodeScreenspaceInfo', string_literals)
        self.assertIn('ShaderNodeLightEvaluation', string_literals)
        self.assertIn('ShaderNodeLightAccumulation', string_literals)
        self.assertIn('ShaderNodeShadowRaycast', string_literals)

    def test_tall_nodes_cover_npr53_nodes(self):
        for node_id in (
            'ShaderNodeLightEvaluation',
            'ShaderNodeLightInfo',
            'ShaderNodeShadowRaycast',
            'ShaderNodeLightAccumulation',
            'ShaderNodeAmbientOcclusion',
            'ShaderNodeLayerWeight',
        ):
            self.assertIn(node_id, toon_lib._TALL_NODES)

    def test_npr53_backend_surface_and_eevee_compat(self):
        b = backend_npr53.NPR53Backend()
        self.assertTrue(b.implemented)
        self.assertEqual(b.name, 'npr53')
        self.assertTrue(b.is_available({'has_npr_nodes_53': True}))
        self.assertFalse(b.is_available({'has_npr_nodes_53': False}))

        mat = types.SimpleNamespace(
            surface_render_method='DITHERED',
            blend_method='OPAQUE',
            use_backface_culling=False,
        )
        mode = b.apply_surface_render_state(mat, 'BLEND', True)
        self.assertEqual(mode, 'BLENDED')
        self.assertEqual(mat.surface_render_method, 'BLENDED')
        self.assertEqual(b.get_surface_blend_mode(mat), 'BLENDED')

        scene = types.SimpleNamespace(eevee=types.SimpleNamespace(use_fast_gi=True, use_shadows=False, use_raytracing=True))
        b.configure_eevee(scene, init_defaults=True)
        self.assertFalse(scene.eevee.use_fast_gi)
        self.assertTrue(scene.eevee.use_shadows)
        self.assertFalse(scene.eevee.use_raytracing)
        b.configure_eevee(scene, init_defaults=True, enable_raytracing=True)
        self.assertTrue(scene.eevee.use_fast_gi)
        self.assertTrue(scene.eevee.use_raytracing)

    def test_backend_facade_lists_implemented_npr53(self):
        backends = shader_backend.list_backends()
        self.assertIn('npr53', backends)
        self.assertTrue(backends['npr53'].implemented)

    def test_compositor_post_v4_vs_v5_routing(self):
        with mock.patch.object(compositor_post.bpy, 'types', types.SimpleNamespace(CompositorNodeMath=object)):
            self.assertFalse(compositor_post.is_comp_v5())
            t4 = _FakeTree()
            compositor_post.math_node(t4, 'ADD', 1.0, 2.0)
            self.assertEqual(t4.created[0].bl_idname, 'CompositorNodeMath')
            compositor_post.mix_rgb_node(t4, 'MULTIPLY', 1.0, _FakeSocket('a'), _FakeSocket('b'))
            self.assertEqual(t4.created[-1].bl_idname, 'CompositorNodeMixRGB')

        with mock.patch.object(compositor_post.bpy, 'types', types.SimpleNamespace()):
            self.assertTrue(compositor_post.is_comp_v5())
            t5 = _FakeTree()
            out_mix = compositor_post.mix_rgb_node(t5, 'ADD', 0.5, _FakeSocket('a'), _FakeSocket('b'))
            mix_node = t5.created[-1]
            self.assertEqual(mix_node.bl_idname, 'ShaderNodeMix')
            self.assertEqual(mix_node.data_type, 'RGBA')
            self.assertIs(out_mix, mix_node.outputs[2])
            compositor_post.blur_relative_node(t5, _FakeSocket('img'), 2.0)
            rtp = next(n for n in t5.created if n.bl_idname == 'CompositorNodeRelativeToPixel')
            self.assertEqual(rtp.inputs[0].default_value, (0.02, 0.02))
            compositor_post.map_uv_node(t5, _FakeSocket('img'), _FakeSocket('uv'))
            self.assertEqual(t5.created[-1].inputs['Interpolation'].default_value, 'Nearest')
            compositor_post.scale_relative_node(t5, _FakeSocket('img'), 0.5)
            self.assertEqual(t5.created[-1].inputs['Type'].default_value, 'Relative')
            sa = compositor_post.set_alpha_replace_node(t5, _FakeSocket('img'), _FakeSocket('alp'))
            self.assertEqual(sa.inputs['Type'].default_value, 'Replace Alpha')

    def test_stocking_weapon_fx_classification_and_switches(self):
        self.assertEqual(auto_mapping.classify_name('Black_Stocking'), 'stocking')
        self.assertEqual(auto_mapping.classify_name('MAT_Weapon_Sword'), 'weapon')
        self.assertEqual(auto_mapping.classify_name('Particle_FX_Glow'), 'fx')
        md_weap = types.SimpleNamespace(stem='MAT_Character_Weapon_01', textures={'_MainTex': 'a'}, references={'_MainTex': {}}, floats={'_DstBlend': 0.0}, get=lambda k, d=None: None)
        md_fx = types.SimpleNamespace(stem='MAT_Character_FX_01', textures={'_MainTex': 'a'}, references={'_MainTex': {}}, floats={'_DstBlend': 1.0}, get=lambda k, d=None: 1.0 if k == '_DstBlend' else d)
        md_stock = types.SimpleNamespace(stem='MAT_Character_Stocking', textures={'_MainTex': 'a'}, references={'_MainTex': {}}, floats={}, get=lambda k, d=None: d)
        self.assertEqual(auto_mapping._json_role(md_weap), 'weapon')
        self.assertEqual(auto_mapping._json_role(md_fx), 'fx')
        self.assertEqual(auto_mapping._json_role(md_stock), 'stocking')
        self.assertEqual(auto_mapping._required('weapon', md_weap), {'_MainTex'})
        self.assertEqual(auto_mapping._required('fx', md_fx), {'_MainTex'})
        sw = resources.summarize_switches(md_fx)
        self.assertTrue(sw['additive'])
        self.assertFalse(sw['alpha_blend'])
        self.assertFalse(resources.preview_backface_culling(md_fx, 'fx'))

    def test_toon_core_exposes_stocking_and_additive_defaults(self):
        by_name = {name: (panel, st, dv) for panel, name, st, dv, *_ in toon_core.INPUTS}
        self.assertEqual(by_name['Additive Mode'][2], 0.0)
        self.assertEqual(by_name['Stocking Amount'][2], 0.0)
        self.assertIn('Stocking Density', by_name)
        self.assertIn('Stocking Skin Color', by_name)
        self.assertIn('Stocking Power', by_name)

    def test_v08_version_and_policy_constants(self):
        self.assertEqual(constants.RENDER_POLICY, 'mmd-npr53.v1')
        init_tree = ast.parse((ROOT / 'zzz_mmd_toon' / '__init__.py').read_text(encoding='utf-8'))
        bl_info = next(
            ast.literal_eval(n.value) for n in init_tree.body
            if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'bl_info' for t in n.targets)
        )
        self.assertEqual(bl_info['version'], (0, 9, 7, 1))
        wf_tree = ast.parse((ROOT / 'zzz_mmd_toon' / 'workflow.py').read_text(encoding='utf-8'))
        wf_ver = next(
            ast.literal_eval(n.value) for n in wf_tree.body
            if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'VERSION' for t in n.targets)
        )
        self.assertEqual(wf_ver, '0.9.7.1')

    def test_additive_overlay_names_are_dropped_not_blocking(self):
        # Trailing '+' is an additive duplicate pass (髮+). It has no game
        # counterpart, so the mapping must mark it as dropped instead of leaving the
        # slot unresolved (an opaque overlay paints the hair behind it black).
        for name in ('髮+', '衣 +', '袜-金属+'):
            self.assertTrue(auto_mapping._additive_overlay(name), name)
        for name in ('髮', '衣', '袜-金属', '颜'):
            self.assertFalse(auto_mapping._additive_overlay(name), name)

    def test_custom_normal_reencode_tolerance(self):
        # Bytes of the INT16_2D store are never stable across Blender's own separate;
        # the decoded corner normal is what the guard judges, in degrees.
        import numpy as np
        old_v = np.array([[0.0, 0.0, 1.0], [0.57735, 0.57735, 0.57735]], dtype=np.float32)
        small_err_v = np.array([[0.0005, 0.0, 1.0], [0.5770, 0.5778, 0.57735]], dtype=np.float32)
        ok, stats = native_split._custom_normal_reencode_ok(small_err_v, old_v)
        self.assertTrue(ok)
        self.assertLessEqual(stats['max_angle_deg'], 0.05)

        # Measured on 蕾米埃尔-黑 (v0.8.16): octant-boundary stores re-encode 0.393 deg off.
        old_oct = np.array([[-0.035969, 0.781432, 0.622953]], dtype=np.float32)
        reenc_oct = np.array([[-0.029278, 0.780642, 0.624293]], dtype=np.float32)
        ok_oct, stats_oct = native_split._custom_normal_reencode_ok(reenc_oct, old_oct)
        self.assertTrue(ok_oct)
        self.assertLess(abs(stats_oct['max_angle_deg'] - 0.393), 0.01)

        bad_v = np.array([[0.0, 0.0, -1.0], [0.57735, 0.57735, 0.57735]], dtype=np.float32)
        ok_bad, stats_bad = native_split._custom_normal_reencode_ok(bad_v, old_v)
        self.assertFalse(ok_bad)
        self.assertGreater(stats_bad['max_angle_deg'], 90.0)

        nan_v = np.array([[float('nan'), 0.0, 1.0], [0.57735, 0.57735, 0.57735]], dtype=np.float32)
        ok_nan, stats_nan = native_split._custom_normal_reencode_ok(nan_v, old_v)
        self.assertFalse(ok_nan)
        self.assertEqual(stats_nan['reason'], 'non-finite')

        # 拆分后新出现的零长度法线 = 损坏，仍然拒绝。
        zero_v = np.zeros((1, 3), dtype=np.float32)
        ok_zero, stats_zero = native_split._custom_normal_reencode_ok(zero_v, old_oct)
        self.assertFalse(ok_zero)
        self.assertEqual(stats_zero['reason'], 'zero-length')

        # 原作者数据本身就是零长度（退化面，如 3.0 绳匠 哲 的 7 个角）：这些角没有方向
        # 可比，跳过而不是判损坏，并在 stats 里记账。
        old_zero = np.zeros((1, 3), dtype=np.float32)
        part_valid = np.array([[0.0, 0.0, 1.0]], dtype=np.float32)
        ok_degen, stats_degen = native_split._custom_normal_reencode_ok(part_valid, old_zero)
        self.assertTrue(ok_degen)
        self.assertEqual(stats_degen['degenerate_loops_skipped'], 1)

    def test_action_fcurves_cross_version(self):
        self.assertEqual(queries.action_fcurves(None), [])
        act_v4 = types.SimpleNamespace(fcurves=['fc1', 'fc2'])
        self.assertEqual(queries.action_fcurves(act_v4), ['fc1', 'fc2'])
        bag1 = types.SimpleNamespace(fcurves=['b1_c1'])
        bag2 = types.SimpleNamespace(fcurves=['b2_c1', 'b2_c2'])
        act_v5 = types.SimpleNamespace(layers=[
            types.SimpleNamespace(strips=[types.SimpleNamespace(channelbags=[bag1, bag2])]),
        ])
        self.assertEqual(queries.action_fcurves(act_v5), ['b1_c1', 'b2_c1', 'b2_c2'])

    def test_image_format_media_type_switch_and_restore(self):
        class _StrictImageSettings:
            def __init__(self):
                self._media_type = 'IMAGE'
                self._file_format = 'PNG'
                self._color_mode = 'RGBA'

            @property
            def media_type(self):
                return self._media_type

            @media_type.setter
            def media_type(self, val):
                if val not in {'IMAGE', 'MULTI_LAYER_IMAGE', 'VIDEO'}:
                    raise TypeError('invalid media_type')
                self._media_type = val
                self._file_format = 'FFMPEG' if val == 'VIDEO' else ('OPEN_EXR_MULTILAYER' if val == 'MULTI_LAYER_IMAGE' else 'PNG')

            @property
            def file_format(self):
                return self._file_format

            @file_format.setter
            def file_format(self, val):
                allowed = {'FFMPEG'} if self._media_type == 'VIDEO' else (
                    {'OPEN_EXR_MULTILAYER'} if self._media_type == 'MULTI_LAYER_IMAGE' else {'PNG', 'OPEN_EXR'}
                )
                if val not in allowed:
                    raise TypeError(f'enum "{val}" not found in {allowed}')
                self._file_format = val

            @property
            def color_mode(self):
                return self._color_mode

            @color_mode.setter
            def color_mode(self, val):
                if self._media_type == 'VIDEO':
                    raise TypeError('color_mode unsupported in VIDEO')
                self._color_mode = val

        im = _StrictImageSettings()
        queries.set_image_format(im, 'FFMPEG')
        self.assertEqual((im.media_type, im.file_format), ('VIDEO', 'FFMPEG'))
        saved = queries.get_image_format_state(im)
        queries.set_image_format(im, 'PNG', 'RGBA')
        self.assertEqual((im.media_type, im.file_format, im.color_mode), ('IMAGE', 'PNG', 'RGBA'))
        queries.restore_image_format_state(im, saved)
        self.assertEqual((im.media_type, im.file_format), ('VIDEO', 'FFMPEG'))

    def test_vector_transform_uses_named_vector_input(self):
        shader_dir = ROOT / 'zzz_mmd_toon' / 'shader'
        for name in ('toon_maps.py', 'toon_build_npr53.py'):
            src = (shader_dir / name).read_text(encoding='utf-8')
            self.assertNotIn('.inputs[0]', '\n'.join(
                line for line in src.splitlines()
                if any(tok in line for tok in ('vt.inputs', 'vn.inputs', 'vp.inputs', 'lv.inputs', 'vpo.inputs'))
            ), msg=f'{name} still passes VectorTransform inputs[0] instead of inputs["Vector"]')

    def test_npr53_shadow_antialiasing_defaults(self):
        eevee = types.SimpleNamespace(
            use_fast_gi=False, use_shadows=False, use_raytracing=False, use_volume_custom_range=False,
            fast_gi_quality=1.0, shadow_pool_size='512', shadow_ray_count=1, shadow_step_count=6,
            shadow_resolution_scale=0.5, use_shadow_jitter_viewport=False,
        )
        sc = types.SimpleNamespace(eevee=eevee)
        b = backend_npr53.NPR53Backend()
        b.configure_eevee(sc, init_defaults=True)
        self.assertEqual(eevee.shadow_pool_size, '1024')
        self.assertEqual(eevee.shadow_ray_count, 1)
        self.assertEqual(eevee.shadow_step_count, 8)
        self.assertEqual(eevee.shadow_resolution_scale, 1.0)
        self.assertFalse(eevee.use_shadow_jitter_viewport)

        b.configure_eevee(sc, fast_mode=True)
        self.assertEqual((eevee.shadow_ray_count, eevee.shadow_step_count), (1, 6))
        b.configure_eevee(sc, fast_mode=False)
        self.assertEqual((eevee.shadow_ray_count, eevee.shadow_step_count), (1, 8))

        sun = types.SimpleNamespace(
            angle=0.009, shadow_filter_radius=1.0, shadow_maximum_resolution=0.001,
            use_shadow_jitter=False, shadow_jitter_overblur=10.0,
        )
        b.configure_sun_shadow(sun, angle=0.055)
        self.assertAlmostEqual(sun.angle, 0.055)
        self.assertEqual(sun.shadow_filter_radius, 2.5)
        self.assertEqual(sun.shadow_maximum_resolution, 0.0005)
        self.assertTrue(sun.use_shadow_jitter)
        self.assertEqual(sun.shadow_jitter_overblur, 25.0)

    def test_contrast_lut_and_outline_width_defaults(self):
        import json
        from zzz_mmd_toon.shader import toon_outline
        self.assertEqual(toon_outline.WIDTH_K, 0.0011)
        editable = json.loads(compositor_post._EDITABLE_LUT)
        self.assertIn('Contrast', editable)
        self.assertEqual(editable['Contrast'], {'type': 'FLOAT', 'min': 0.5, 'max': 2.0})


if __name__ == '__main__':
    unittest.main()
