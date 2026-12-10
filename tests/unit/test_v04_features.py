# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.4.0 新增能力纯 Python 单元测试（不依赖 Goo / Blender 运行环境）。"""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = bpy_stub

from zzz_mmd_toon.core import validation  # noqa: E402
from zzz_mmd_toon.mapping import auto_mapping, resources  # noqa: E402
from zzz_mmd_toon.scene import compositor_post, renderer_rim  # noqa: E402


class _EditableSocket:
    def __init__(self, ident, name, val, *, linked=False, sock_type='VALUE'):
        self.identifier = ident
        self.name = name
        self.is_output = False
        self.is_linked = linked
        self.default_value = val
        self.type = sock_type
        self.node = None

    def path_from_id(self, attr):
        return f'nodes["{self.node.name}"].inputs[0].{attr}'


class _EditableNode:
    def __init__(self, name, bl_idname, node_tree=None, inputs=()):
        self.name = name
        self.bl_idname = bl_idname
        self.type = 'GROUP' if node_tree is not None else 'OTHER'
        self.node_tree = node_tree
        self.inputs = list(inputs)
        self.outputs = []
        for s in self.inputs:
            s.node = self


class _EditableTree(dict):
    def __init__(self, name, nodes, bl_idname='CompositorNodeTree', **attrs):
        super().__init__(attrs)
        self.name = name
        self.bl_idname = bl_idname
        self.nodes = nodes
        self.links = []
        self.animation_data = None

    def as_pointer(self):
        return id(self)


class Phase3EditableWhitelistTests(unittest.TestCase):
    def _build_parent(self, brightness=1.0, extra_val=0.01, *, linked=False, spec_override=None):
        spec = spec_override if spec_override is not None else json.dumps({'Brightness': {'type': 'FLOAT', 'min': 0.0, 'max': 10.0}}, sort_keys=True)
        child = _EditableTree('ZZZ_ScreenSpaceRim', [], zzz_editable_inputs=spec)
        s_bright = _EditableSocket('Brightness', 'Brightness', brightness, linked=linked)
        s_thr = _EditableSocket('Threshold', 'Threshold', extra_val, linked=False)
        grp = _EditableNode('Group', 'CompositorNodeGroup', node_tree=child, inputs=[s_bright, s_thr])
        return _EditableTree('Compositor', [grp])

    def test_editable_input_allows_in_range_and_blocks_tamper_or_oob(self):
        t1 = self._build_parent(brightness=1.0)
        t2 = self._build_parent(brightness=2.5)
        self.assertEqual(validation.digest(validation.graph_state(t1)), validation.digest(validation.graph_state(t2)))

        # 修改非白名单端口 Threshold 必须导致哈希变化
        t_non = self._build_parent(brightness=1.0, extra_val=0.05)
        self.assertNotEqual(validation.digest(validation.graph_state(t1)), validation.digest(validation.graph_state(t_non)))

        # 私自扩充 zzz_editable_inputs 白名单本身必须导致哈希变化
        t_tamper_spec = self._build_parent(
            brightness=1.0,
            spec_override=json.dumps({'Brightness': {'type': 'FLOAT', 'min': 0.0, 'max': 10.0}, 'Threshold': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0}}, sort_keys=True),
        )
        self.assertNotEqual(validation.digest(validation.graph_state(t1)), validation.digest(validation.graph_state(t_tamper_spec)))

        # 若白名单端口被外部连线，不再走默认值热调，而是阻断（状态哈希改变）
        t_linked = self._build_parent(brightness=1.0, linked=True)
        self.assertNotEqual(validation.digest(validation.graph_state(t1)), validation.digest(validation.graph_state(t_linked)))

        # 越界 / NaN 必须立即报错
        with self.assertRaises(RuntimeError):
            validation.graph_state(self._build_parent(brightness=15.0))
        with self.assertRaises(RuntimeError):
            validation.graph_state(self._build_parent(brightness=float('nan')))

    def test_eye_through_editable_inputs_whitelist_and_bounds(self):
        spec = json.dumps({
            'EyeOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
            'BrowOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
        }, sort_keys=True)

        def make_tree(eye_val, brow_val):
            child = _EditableTree('ZZZ_EyeThrough', [], zzz_editable_inputs=spec)
            grp = _EditableNode(
                'ZZZ_EyeThrough',
                'CompositorNodeGroup',
                node_tree=child,
                inputs=[
                    _EditableSocket('EyeOpacity', 'EyeOpacity', eye_val),
                    _EditableSocket('BrowOpacity', 'BrowOpacity', brow_val),
                ],
            )
            return _EditableTree('Compositor', [grp])

        t1 = make_tree(renderer_rim.DEFAULT_EYE_OPACITY, renderer_rim.DEFAULT_BROW_OPACITY)
        t2 = make_tree(0.85, 0.10)
        self.assertEqual(validation.digest(validation.graph_state(t1)), validation.digest(validation.graph_state(t2)))

        for bad_eye, bad_brow in ((1.2, 0.5), (-0.1, 0.5), (0.5, 1.5), (0.5, float('nan'))):
            with self.assertRaises(RuntimeError):
                validation.graph_state(make_tree(bad_eye, bad_brow))

    def test_renderer_rim_chain_rejects_oob_eye_opacity(self):
        self.assertEqual(renderer_rim.DEFAULT_EYE_OPACITY, 0.30)
        self.assertEqual(renderer_rim.DEFAULT_BROW_OPACITY, 0.20)
        fake_scene = types.SimpleNamespace(use_nodes=False, node_tree=None)
        for kwargs in (
            {'eye_opacity': -0.01},
            {'eye_opacity': 1.01},
            {'brow_opacity': float('nan')},
            {'brow_opacity': 2.0},
        ):
            with self.assertRaises(RuntimeError):
                renderer_rim.chain(fake_scene, **kwargs)


class Phase4LutDdsAndCwdTests(unittest.TestCase):
    def test_builtin_lut_rgba_properties(self):
        arr = compositor_post.builtin_lut_rgba(32)
        self.assertEqual(arr.shape, (32, 1024, 4))
        self.assertEqual(arr.dtype, np.float32)
        self.assertTrue(np.isfinite(arr).all())
        self.assertTrue((arr >= 0.0).all())
        # 纯黑零锚定
        self.assertTrue(np.allclose(arr[0, 0, :3], 0.0, atol=1e-6))
        # Alpha 通道全 1
        self.assertTrue(np.allclose(arr[..., 3], 1.0, atol=1e-6))
        # 最大格点 (u=1 -> 2^4.5) 保持 HDR > 1.0，使后续 MultiBloom 仍能捕获自发光
        self.assertGreater(float(arr[31, 31 * 32 + 31, 0]), 1.1)

    def test_read_dds_rgba_dx10_half_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'lut.dds'
            w, h = 1024, 32
            # 128 字节 DDS 头 + 20 字节 DX10 头 (DXGI_FORMAT_R16G16B16A16_FLOAT = 10)
            hdr = bytearray(128)
            hdr[0:4] = b'DDS '
            struct.pack_into('<4I', hdr, 4, 124, 0x100F, h, w)
            struct.pack_into('<I4sI', hdr, 80, 0x4, b'DX10', 0)
            dx10 = struct.pack('<5I', 10, 3, 0, 1, 0)
            pixels = np.zeros((h, w, 4), dtype='<f2')
            # DirectX/Unity 3D LUT DDS 第 0 行对应 Green=0.0，与 Blender v=0 直接对齐，不做 Y 轴翻转
            pixels[0, 0] = np.array([0.25, 0.5, 0.75, 1.0], dtype='<f2')
            pixels[h - 1, 10] = np.array([1.5, 0.1, 0.2, 1.0], dtype='<f2')
            p.write_bytes(bytes(hdr) + dx10 + pixels.tobytes())

            decoded = compositor_post.read_dds_rgba(p)
            self.assertEqual(decoded.shape, (h, w, 4))
            self.assertTrue(np.allclose(decoded[0, 0], [0.25, 0.5, 0.75, 1.0], atol=1e-3))
            self.assertTrue(np.allclose(decoded[h - 1, 10], [1.5, 0.1, 0.2, 1.0], atol=1e-3))

            # 错误尺寸或压缩格式应报错
            bad_size = Path(td) / 'bad_size.dds'
            hdr_bad = bytearray(hdr)
            struct.pack_into('<4I', hdr_bad, 4, 124, 0x100F, 16, 256)
            bad_size.write_bytes(bytes(hdr_bad) + dx10 + b'\x00' * 16)
            with self.assertRaises(ValueError):
                compositor_post.read_dds_rgba(bad_size)

            bad_bc7 = Path(td) / 'bad_bc7.dds'
            bad_bc7.write_bytes(bytes(hdr) + struct.pack('<5I', 98, 3, 0, 1, 0))
            with self.assertRaises(ValueError):
                compositor_post.read_dds_rgba(bad_bc7)

    def test_generated_image_hash_independent_of_cwd(self):
        fake_im = types.SimpleNamespace(
            name='ZZZ_Builtin_LUT_abcd',
            filepath='',
            library=None,
            colorspace_settings=types.SimpleNamespace(name='Non-Color'),
            alpha_mode='CHANNEL_PACKED',
        )
        node = types.SimpleNamespace(
            name='ZZZ_BuiltinLUT',
            bl_idname='CompositorNodeImage',
            type='IMAGE',
            image=fake_im,
            node_tree=None,
            inputs=[],
            outputs=[],
        )
        tree = _EditableTree('ZZZ_ToneLUT', [node])
        fake_bpy = types.SimpleNamespace(path=types.SimpleNamespace(abspath=lambda raw, **kw: raw))
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            old_cwd = os.getcwd()
            try:
                with patch.dict(sys.modules, {'bpy': fake_bpy}):
                    os.chdir(td1)
                    h1 = validation.digest(validation.graph_state(tree))
                    os.chdir(td2)
                    h2 = validation.digest(validation.graph_state(tree))
            finally:
                os.chdir(old_cwd)
        self.assertEqual(h1, h2)


def _unity_json(stem, textures, floats=None, colors=None):
    return {
        'm_Name': stem,
        'm_Shader': {'Name': 'Toon'},
        'm_SavedProperties': {
            'm_Floats': floats or {},
            'm_Colors': colors or {},
            'm_TexEnvs': {
                k: {'m_Texture': {'m_FileID': 3, 'm_PathID': 100 + i, 'IsNull': False, 'Name': v}}
                for i, (k, v) in enumerate(textures.items())
            },
        },
    }


class Phase1DiagnosticAndHashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_tier0_sha256_unique_match_and_tie_guard(self):
        tex_dir = self.root / 'Textures'
        mat_dir = self.root / 'Materials'
        pmx_dir = self.root / 'PMX'
        tex_dir.mkdir()
        mat_dir.mkdir()
        pmx_dir.mkdir()

        payload_a = b'EXACT_ATLAS_BYTES_A_' * 64
        payload_b = b'OTHER_ATLAS_BYTES_B_' * 64
        (tex_dir / 'Char_Body_D.png').write_bytes(payload_a)
        (tex_dir / 'Char_Body_N.png').write_bytes(b'N_MAP')
        (tex_dir / 'Char_Body_M.png').write_bytes(b'M_MAP')
        (tex_dir / 'Char_Body_A.png').write_bytes(b'A_MAP')
        renamed_pmx_tex = pmx_dir / 'MyCustomRenamedBodyTex.png'
        renamed_pmx_tex.write_bytes(payload_a)

        doc = _unity_json(
            'MAT_Char_Body',
            {
                '_MainTex': 'Char_Body_D.png',
                '_LightTex': 'Char_Body_N.png',
                '_OtherDataTex': 'Char_Body_M.png',
                '_OtherDataTex2': 'Char_Body_A.png',
            },
            floats={'_Emission': 1.0, '_UseMatCapMask': 1.0, '_UseOverlayTex': 1.0},
        )
        (mat_dir / 'MAT_Char_Body.json').write_text(json.dumps(doc), encoding='utf-8')

        fake_img = types.SimpleNamespace(
            filepath=str(renamed_pmx_tex),
            library=None,
            source='FILE',
            size=(1024, 1024),
            as_pointer=lambda: 111,
            copy=lambda: (_ for _ in ()).throw(OSError('no copy in tie mock')),
        )
        fake_mat = types.SimpleNamespace(
            name='身体',
            use_backface_culling=False,
            mmd_material=types.SimpleNamespace(
                name_j='身体', name_e='Body', alpha=1.0,
                is_double_sided=False, enabled_toon_edge=True,
            ),
            node_tree=types.SimpleNamespace(
                nodes={'mmd_base_tex': types.SimpleNamespace(image=fake_img)}
            ),
            as_pointer=lambda: 222,
        )
        fake_arm = types.SimpleNamespace(data=types.SimpleNamespace(bones=[None, None]))
        fake_bpy = types.SimpleNamespace(
            data=types.SimpleNamespace(
                images=types.SimpleNamespace(
                    load=lambda *a, **k: (_ for _ in ()).throw(OSError('should not decode thumbnail on unique Tier-0')),
                    get=lambda *a, **k: None,
                    remove=lambda *a, **k: None,
                )
            ),
            path=types.SimpleNamespace(abspath=lambda raw, **kw: raw),
        )
        with patch.dict(sys.modules, {'bpy': fake_bpy}):
            res = auto_mapping.plan([fake_mat], [], fake_arm, str(self.root))
        self.assertEqual(res['errors'], [])
        row = res['rows'][0]
        self.assertEqual(row['stem'], 'MAT_Char_Body')
        self.assertIn('exact-sha256-atlas', row['evidence'])
        self.assertTrue(row['switches']['emission'])
        self.assertTrue(row['switches']['use_matcap_mask'])
        self.assertTrue(row['switches']['overlay'])

        # 零误差并列测试：增加第二份完全同字节图集，必须严格拒绝偷选
        (tex_dir / 'Char_Body2_D.png').write_bytes(payload_a)
        doc2 = _unity_json(
            'MAT_Char_Body2',
            {
                '_MainTex': 'Char_Body2_D.png',
                '_LightTex': 'Char_Body_N.png',
                '_OtherDataTex': 'Char_Body_M.png',
                '_OtherDataTex2': 'Char_Body_A.png',
            },
        )
        (mat_dir / 'MAT_Char_Body2.json').write_text(json.dumps(doc2), encoding='utf-8')
        with patch.dict(sys.modules, {'bpy': fake_bpy}):
            res_tie = auto_mapping.plan([fake_mat], [], fake_arm, str(self.root))
        self.assertEqual(res_tie['rows'][0]['stem'], '')
        self.assertTrue(any('SHA256' in w for w in res_tie['rows'][0]['warnings']))
        self.assertNotEqual(payload_a, payload_b)

    def test_three_state_unresolved_diagnostics_and_multi_prefix_warning(self):
        tex_dir = self.root / 'Textures'
        mat_dir = self.root / 'Materials'
        (tex_dir / 'A').mkdir(parents=True)
        (tex_dir / 'B').mkdir(parents=True)
        mat_dir.mkdir(parents=True)

        (tex_dir / 'A' / 'Dup.png').write_bytes(b'1')
        (tex_dir / 'B' / 'Dup.png').write_bytes(b'2')
        (tex_dir / 'Ok_D.png').write_bytes(b'3')

        doc = _unity_json(
            'MAT_Alpha_Body',
            {
                '_MainTex': 'Ok_D.png',
                '_LightTex': 'Dup.png',
                '_OtherDataTex': '../External/Out.png',
                '_OtherDataTex2': 'Missing_A.png',
            },
        )
        (mat_dir / 'MAT_Alpha_Body.json').write_text(json.dumps(doc), encoding='utf-8')
        cat = resources.resolve_catalog(self.root)
        md = cat['materials'][0]
        self.assertEqual(md.unresolved['_LightTex']['state'], 'ambiguous')
        self.assertEqual(md.unresolved['_OtherDataTex']['state'], 'outside')
        self.assertEqual(md.unresolved['_OtherDataTex2']['state'], 'missing')

        entries = [
            types.SimpleNamespace(stem='MAT_StyleA_Body'),
            types.SimpleNamespace(stem='MAT_StyleA_Face'),
            types.SimpleNamespace(stem='MAT_StyleB_Body'),
            types.SimpleNamespace(stem='MAT_StyleB_Hair'),
        ]
        warns = auto_mapping._appearance_prefix_warnings(entries)
        self.assertEqual(len(warns), 1)
        self.assertIn('多套主要外观', warns[0])

    def test_classify_name_recognizes_generic_expression_as_face(self):
        self.assertEqual(auto_mapping.classify_name('表情'), 'face')
        self.assertEqual(auto_mapping.classify_name('眉'), 'eyebrow')
        self.assertEqual(auto_mapping.classify_name('目'), 'eye')
        self.assertEqual(auto_mapping.classify_name('口'), 'mouth')
        self.assertEqual(auto_mapping.classify_name('发带'), 'body')


if __name__ == '__main__':
    unittest.main()
