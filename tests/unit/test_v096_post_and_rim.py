# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.6 屏幕空间边缘光 v5、镜头色散与「绝区零实机」预设单元测试。"""
from __future__ import annotations

import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.scene import art_grade, compositor_post, renderer_rim  # noqa: E402


class _FakeSocket:
    def __init__(self, node, name, sock_type='VALUE', default_value=None):
        self.node = node
        self.name = name
        self.identifier = name
        self.type = sock_type
        self.default_value = default_value
        self.min_value = None
        self.max_value = None
        self.links = []

    @property
    def is_linked(self):
        return bool(self.links)


class _FakeSocketMap(list):
    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return super().__getitem__(key)
        for s in self:
            if s.name == key:
                return s
        raise KeyError(key)

    def __contains__(self, key):
        if isinstance(key, str):
            return any(s.name == key for s in self)
        return super().__contains__(key)

    def get(self, key, default=None):
        for s in self:
            if s.name == key:
                return s
        return default


class _FakeLink:
    def __init__(self, from_socket, to_socket):
        self.from_socket = from_socket
        self.to_socket = to_socket


class _FakeLinks(list):
    def new(self, from_socket, to_socket):
        link = _FakeLink(from_socket, to_socket)
        self.append(link)
        from_socket.links.append(link)
        to_socket.links.append(link)
        return link


class _FakeNode:
    def __init__(self, bl_idname, idx):
        self.bl_idname = bl_idname
        self.name = f'{bl_idname}_{idx}'
        self.type = bl_idname
        self.label = ''
        self.location = types.SimpleNamespace(x=0.0, y=0.0)
        self.operation = ''
        self.use_clamp = False
        self.data_type = ''
        self.blend_type = ''
        self.reference_dimension = ''
        self.width = 0.0
        self.height = 0.0
        self.inputs = _FakeSocketMap()
        self.outputs = _FakeSocketMap()
        self._init_sockets()

    def _init_sockets(self):
        b = self.bl_idname
        if b == 'ShaderNodeMath':
            for i in range(3):
                self.inputs.append(_FakeSocket(self, f'Value_{i}', 'VALUE', 0.0))
            self.outputs.append(_FakeSocket(self, 'Value', 'VALUE', 0.0))
        elif b == 'CompositorNodeMath':
            for i in range(2):
                self.inputs.append(_FakeSocket(self, f'Value_{i}', 'VALUE', 0.0))
            self.outputs.append(_FakeSocket(self, 'Value', 'VALUE', 0.0))
        elif b == 'ShaderNodeMix':
            self.inputs.append(_FakeSocket(self, 'Factor', 'VALUE', 0.5))
            for i in range(1, 6):
                self.inputs.append(_FakeSocket(self, f'Pad_{i}', 'VALUE', 0.0))
            self.inputs.append(_FakeSocket(self, 'A', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'B', 'RGBA', (0., 0., 0., 1.)))
            self.outputs.append(_FakeSocket(self, 'Result_F', 'VALUE', 0.0))
            self.outputs.append(_FakeSocket(self, 'Result_V', 'VECTOR', (0., 0., 0.)))
            self.outputs.append(_FakeSocket(self, 'Result', 'RGBA', (0., 0., 0., 1.)))
        elif b in ('ShaderNodeSeparateXYZ', 'CompositorNodeSeparateXYZ'):
            self.inputs.append(_FakeSocket(self, 'Vector', 'VECTOR', (0., 0., 0.)))
            for ch in ('X', 'Y', 'Z'):
                self.outputs.append(_FakeSocket(self, ch, 'VALUE', 0.0))
        elif b in ('ShaderNodeCombineXYZ', 'CompositorNodeCombineXYZ'):
            for ch in ('X', 'Y', 'Z'):
                self.inputs.append(_FakeSocket(self, ch, 'VALUE', 0.0))
            self.outputs.append(_FakeSocket(self, 'Vector', 'VECTOR', (0., 0., 0.)))
        elif b == 'ShaderNodeVectorMath':
            self.inputs.append(_FakeSocket(self, 'Vector', 'VECTOR', (0., 0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Vector_1', 'VECTOR', (0., 0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Vector_2', 'VECTOR', (0., 0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Scale', 'VALUE', 1.0))
            self.outputs.append(_FakeSocket(self, 'Vector', 'VECTOR', (0., 0., 0.)))
            self.outputs.append(_FakeSocket(self, 'Value', 'VALUE', 0.0))
        elif b == 'CompositorNodeImageInfo':
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.outputs.append(_FakeSocket(self, 'Dimensions', 'INT_VECTOR', (0, 0)))
            self.outputs.append(_FakeSocket(self, 'Resolution', 'INT_VECTOR', (0, 0)))
        elif b == 'CompositorNodeDisplace':
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'Displacement', 'VECTOR', (0., 0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Interpolation', 'MENU', 'Bilinear'))
            self.inputs.append(_FakeSocket(self, 'Extension X', 'MENU', 'Clip'))
            self.inputs.append(_FakeSocket(self, 'Extension Y', 'MENU', 'Clip'))
            self.outputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
        elif b == 'CompositorNodeNormal':
            self.inputs.append(_FakeSocket(self, 'Normal', 'VECTOR', (0., 0., 0.)))
            self.outputs.append(_FakeSocket(self, 'Normal', 'VECTOR', (0., 0., 0.)))
            self.outputs.append(_FakeSocket(self, 'Dot', 'VALUE', 0.0))
        elif b == 'CompositorNodeLensdist':
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'Type', 'MENU', 'Radial'))
            self.inputs.append(_FakeSocket(self, 'Distortion', 'VALUE', 0.0))
            self.inputs.append(_FakeSocket(self, 'Dispersion', 'VALUE', 0.0))
            self.inputs.append(_FakeSocket(self, 'Jitter', 'BOOLEAN', False))
            self.inputs.append(_FakeSocket(self, 'Fit', 'BOOLEAN', False))
            self.outputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
        elif b == 'CompositorNodeEllipseMask':
            self.outputs.append(_FakeSocket(self, 'Mask', 'VALUE', 0.0))
        elif b == 'CompositorNodeScale':
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'Type', 'MENU', 'Relative'))
            self.inputs.append(_FakeSocket(self, 'X', 'VALUE', 1.0))
            self.inputs.append(_FakeSocket(self, 'Y', 'VALUE', 1.0))
            self.outputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
        elif b == 'CompositorNodeSwitch':
            self.inputs.append(_FakeSocket(self, 'Switch', 'BOOLEAN', False))
            self.inputs.append(_FakeSocket(self, 'Off', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'On', 'RGBA', (0., 0., 0., 1.)))
            self.outputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
        elif b == 'CompositorNodeBlur':
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.inputs.append(_FakeSocket(self, 'Size', 'VECTOR', (0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Type', 'MENU', 'Fast Gaussian'))
            self.outputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
        elif b == 'CompositorNodeRelativeToPixel':
            self.inputs.append(_FakeSocket(self, 'Value', 'VECTOR', (0., 0.)))
            self.inputs.append(_FakeSocket(self, 'Pad', 'VALUE', 0.0))
            self.inputs.append(_FakeSocket(self, 'Image', 'RGBA', (0., 0., 0., 1.)))
            self.outputs.append(_FakeSocket(self, 'Float', 'VALUE', 0.0))
            self.outputs.append(_FakeSocket(self, 'Vector', 'VECTOR', (0., 0.)))


class _FakeNodeList(list):
    def new(self, bl_idname):
        node = _FakeNode(bl_idname, len(self))
        self.append(node)
        return node

    def get(self, name, default=None):
        for n in self:
            if n.name == name:
                return n
        return default


class _FakeInterface:
    def __init__(self, tree):
        self.tree = tree
        self.items_tree = []

    def new_socket(self, *, name, in_out, socket_type):
        item = _FakeSocket(None, name, socket_type)
        item.in_out = in_out
        item.socket_type = socket_type
        self.items_tree.append(item)
        return item


class _FakeTree(dict):
    def __init__(self, name, bl_idname='CompositorNodeTree'):
        super().__init__()
        self.name = name
        self.bl_idname = bl_idname
        self.nodes = _FakeNodeList()
        self.links = _FakeLinks()
        self.interface = _FakeInterface(self)

    def _populate_group_io(self):
        # 在创建 NodeGroupInput / NodeGroupOutput 时同步 interface sockets
        for node in self.nodes:
            if node.bl_idname == 'NodeGroupInput' and not node.outputs:
                for item in self.interface.items_tree:
                    if item.in_out == 'INPUT':
                        node.outputs.append(_FakeSocket(node, item.name, item.socket_type, item.default_value))
            elif node.bl_idname == 'NodeGroupOutput' and not node.inputs:
                for item in self.interface.items_tree:
                    if item.in_out == 'OUTPUT':
                        node.inputs.append(_FakeSocket(node, item.name, item.socket_type, item.default_value))


class _FakeNodeListSynced(_FakeNodeList):
    def __init__(self, tree):
        super().__init__()
        self.tree = tree

    def new(self, bl_idname):
        node = super().new(bl_idname)
        if bl_idname == 'NodeGroupInput':
            for item in self.tree.interface.items_tree:
                if item.in_out == 'INPUT':
                    node.outputs.append(_FakeSocket(node, item.name, item.socket_type, item.default_value))
        elif bl_idname == 'NodeGroupOutput':
            for item in self.tree.interface.items_tree:
                if item.in_out == 'OUTPUT':
                    node.inputs.append(_FakeSocket(node, item.name, item.socket_type, item.default_value))
        return node


class _FakeGroupRegistry(list):
    def new(self, name, bl_idname):
        t = _FakeTree(name, bl_idname)
        t.nodes = _FakeNodeListSynced(t)
        self.append(t)
        return t


def _make_fake_bpy(v5=True):
    ns_types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    if not v5:
        ns_types.CompositorNodeMath = type('CompositorNodeMath', (), {})
    return types.SimpleNamespace(
        app=types.SimpleNamespace(version=(5, 3, 1) if v5 else (4, 5, 0)),
        types=ns_types,
        data=types.SimpleNamespace(node_groups=_FakeGroupRegistry()),
    )


class TestV096PostAndRim(unittest.TestCase):
    def test_rim_group_v5_structure_and_editable_whitelist(self):
        self.assertEqual(renderer_rim.VERSION, '5')
        fake_bpy = _make_fake_bpy(v5=True)
        with patch.object(compositor_post, 'bpy', fake_bpy), \
             patch.object(renderer_rim, 'bpy', fake_bpy), \
             patch.object(renderer_rim.node_layout, 'layout_tree', lambda *a, **k: None):
            tree = renderer_rim.rim_group('owner_a')
            cached = renderer_rim.rim_group('owner_a')
            self.assertIs(tree, cached)

        self.assertEqual(tree['zzz_version'], '5')
        editable = json.loads(tree['zzz_editable_inputs'])
        self.assertEqual(editable['Brightness'], {'type': 'FLOAT', 'min': 0.0, 'max': 10.0})
        self.assertEqual(editable['Width'], {'type': 'FLOAT', 'min': 0.0, 'max': 12.0})

        width_sock = next(s for s in tree.interface.items_tree if s.in_out == 'INPUT' and s.name == 'Width')
        self.assertEqual(width_sock.max_value, 12.0)

        # 应包含 ImageInfo（读 Depth 高度归一化）、6 个 Displace（3 切向 tap × 近/远 2 采样）与 6 个 DOT_PRODUCT
        infos = [n for n in tree.nodes if n.bl_idname == 'CompositorNodeImageInfo']
        self.assertEqual(len(infos), 1)
        gin = next(n for n in tree.nodes if n.bl_idname == 'NodeGroupInput')
        self.assertIs(infos[0].inputs['Image'].links[0].from_socket, gin.outputs['Depth'])
        dim_links = infos[0].outputs['Dimensions'].links
        self.assertEqual(len(dim_links), 1)
        self.assertEqual(dim_links[0].to_socket.node.bl_idname, 'ShaderNodeSeparateXYZ')

        disps = [n for n in tree.nodes if n.bl_idname == 'CompositorNodeDisplace']
        self.assertEqual(len(disps), 6)
        for d in disps:
            self.assertEqual(d.inputs['Extension X'].default_value, 'Extend')
            self.assertEqual(d.inputs['Extension Y'].default_value, 'Extend')
            self.assertIs(d.inputs[0].links[0].from_socket, gin.outputs['Depth'])

        dots = [n for n in tree.nodes if n.bl_idname == 'ShaderNodeVectorMath' and n.operation == 'DOT_PRODUCT']
        self.assertEqual(len(dots), 6)
        for dot in dots:
            self.assertAlmostEqual(sum(dot.inputs[1].default_value), 1.0, places=6)

        # 验证存在高度缩放 /1080、防除零保护以及 0.0005 描边壳触发阈值
        consts = set()
        ops = set()
        for n in tree.nodes:
            if n.bl_idname == 'ShaderNodeMath':
                ops.add(n.operation)
                for s in n.inputs:
                    if not s.is_linked and isinstance(s.default_value, (int, float)):
                        consts.add(round(float(s.default_value), 6))
        for expected in (1080.0, 1e-5, 1e-4, 0.0005, 0.6, -0.6, 1.5, -2.0, 3.0, 10.0):
            self.assertIn(expected, consts, f'缺少关键常数 {expected}')
        for expected_op in ('GREATER_THAN', 'LESS_THAN', 'MAXIMUM', 'SQRT', 'DIVIDE'):
            self.assertIn(expected_op, ops)

        gout = next(n for n in tree.nodes if n.bl_idname == 'NodeGroupOutput')
        self.assertTrue(gout.inputs[0].is_linked)

    def test_rim_group_legacy_branch_preserved(self):
        fake_bpy = _make_fake_bpy(v5=False)
        with patch.object(compositor_post, 'bpy', fake_bpy), \
             patch.object(renderer_rim, 'bpy', fake_bpy), \
             patch.object(renderer_rim.node_layout, 'layout_tree', lambda *a, **k: None):
            tree = renderer_rim.rim_group('owner_legacy')
        disps = [n for n in tree.nodes if n.bl_idname == 'CompositorNodeDisplace']
        self.assertEqual(len(disps), 1)
        normals = [n for n in tree.nodes if n.bl_idname == 'CompositorNodeNormal']
        self.assertEqual(len(normals), 1)
        self.assertEqual(len([n for n in tree.nodes if n.bl_idname == 'CompositorNodeImageInfo']), 0)

    def test_art_grade_v2_chromatic_zero_bypass_and_versioning(self):
        self.assertEqual(art_grade.VERSION, '3')
        keys = list(art_grade.CONTROLS.keys())
        self.assertEqual(keys.index('Chromatic'), keys.index('Vignette') + 1)
        self.assertEqual(keys.index('Sharpen'), keys.index('Chromatic') + 1)
        self.assertEqual(art_grade.CONTROLS['Chromatic'], (0., 0., 1.))

        fake_bpy = _make_fake_bpy(v5=True)
        # 放入一个无 zzz_version 的旧组，build() 必须不复用、不原地改写它，而是新建 v2 组
        legacy = fake_bpy.data.node_groups.new(art_grade.GROUP, 'CompositorNodeTree')
        legacy['zzz_role'] = art_grade.GROUP
        legacy['zzz_owner'] = 'owner_g'

        with patch.object(compositor_post, 'bpy', fake_bpy), \
             patch.object(art_grade, 'bpy', fake_bpy), \
             patch.object(art_grade.node_layout, 'layout_tree', lambda *a, **k: None):
            tree = art_grade.build('owner_g')
            reused = art_grade.build('owner_g')

        self.assertIsNot(tree, legacy)
        self.assertNotIn('zzz_version', legacy)
        self.assertIs(tree, reused)
        self.assertEqual(tree['zzz_version'], '3')

        editable = json.loads(tree['zzz_editable_inputs'])
        self.assertEqual(editable['Chromatic'], {'type': 'FLOAT', 'min': 0.0, 'max': 1.0})

        chroma_sock = next(s for s in tree.interface.items_tree if s.in_out == 'INPUT' and s.name == 'Chromatic')
        self.assertEqual((chroma_sock.default_value, chroma_sock.min_value, chroma_sock.max_value), (0.0, 0.0, 1.0))

        # 验证 Lensdist 参数及零色散硬短路
        dists = [n for n in tree.nodes if n.bl_idname == 'CompositorNodeLensdist']
        self.assertEqual(len(dists), 1)
        dist = dists[0]
        self.assertEqual(dist.inputs['Type'].default_value, 'Radial')
        self.assertEqual(dist.inputs['Distortion'].default_value, 0.0)
        self.assertFalse(dist.inputs['Jitter'].default_value)
        self.assertFalse(dist.inputs['Fit'].default_value)

        disp_src = dist.inputs['Dispersion'].links[0].from_socket.node
        self.assertEqual(disp_src.bl_idname, 'ShaderNodeMath')
        self.assertEqual(disp_src.operation, 'MULTIPLY')
        self.assertTrue(disp_src.use_clamp)
        self.assertAlmostEqual(disp_src.inputs[1].default_value, 0.025, places=6)

        # dist 输出必须经由 MIX 节点受 greater_than(Chromatic, 1e-4) 控制
        out_mix = dist.outputs['Image'].links[0].to_socket.node
        self.assertEqual(out_mix.bl_idname, 'ShaderNodeMix')
        self.assertEqual(out_mix.blend_type, 'MIX')
        fac_node = out_mix.inputs[0].links[0].from_socket.node
        self.assertEqual(fac_node.bl_idname, 'ShaderNodeMath')
        self.assertEqual(fac_node.operation, 'GREATER_THAN')
        self.assertAlmostEqual(fac_node.inputs[1].default_value, 1e-4, places=7)

    def test_art_grade_presets_zzz_live_and_legacy_apply_compat(self):
        preset_keys = list(art_grade.PRESETS.keys())
        self.assertEqual(preset_keys.index('绝区零实机'), preset_keys.index('游戏标准') + 1)
        for name, vals in art_grade.PRESETS.items():
            self.assertEqual(len(vals), 9, f'{name} 必须保持 9 元组格式')
            self.assertIn(name, art_grade.TINTS)
            self.assertEqual(len(art_grade.TINTS[name]), 3)

        self.assertEqual(art_grade.PRESETS['绝区零实机'], (1.08, 1.05, 0.92, 0.22, 0.84, 0.12, 0.12, 0.88, 0.95))
        self.assertEqual(art_grade.PRESET_EXTRAS['绝区零实机'], {'Chromatic': 0.18, 'SoftGlow': 1.25})
        self.assertEqual(art_grade.PRESET_EXTRAS['角色展示'], {'Chromatic': 0.12, 'SoftGlow': 1.15})
        self.assertEqual(
            art_grade.TINTS['绝区零实机'],
            ((1.0, 0.98, 0.94, 1.0), (1.0, 1.0, 1.0, 1.0), (0.89, 0.94, 1.0, 1.0)),
        )

        # 新版场景应用「绝区零实机」-> 写入 Chromatic 与 SoftGlow；切回「游戏标准」-> 恢复 0.0 / 1.0
        def _make_scene_tree(*, include_chromatic=True, include_soft_glow=True):
            grade_inputs = _FakeSocketMap([
                _FakeSocket(None, name, 'VALUE', 0.0)
                for name in ('Highlights', 'Midtones', 'Shadows', 'Compression',
                             'Background', 'Vignette', 'Sharpen')
                + (('Chromatic',) if include_chromatic else ())
                + art_grade.COLOR_CONTROLS
            ])
            bloom_inputs = _FakeSocketMap(
                [_FakeSocket(None, 'Intensity', 'VALUE', 0.0)]
                + ([_FakeSocket(None, 'SoftGlow', 'VALUE', 0.0)] if include_soft_glow else [])
            )
            lut_inputs = _FakeSocketMap([_FakeSocket(None, 'Strength', 'VALUE', 0.0)])
            grade = types.SimpleNamespace(name=art_grade.GROUP, inputs=grade_inputs)
            bloom = types.SimpleNamespace(name=compositor_post.BLOOM_GROUP, inputs=bloom_inputs)
            lut = types.SimpleNamespace(name=compositor_post.LUT_GROUP, inputs=lut_inputs)
            nodes = types.SimpleNamespace(
                get=lambda k: {art_grade.GROUP: grade, compositor_post.BLOOM_GROUP: bloom, compositor_post.LUT_GROUP: lut}.get(k)
            )
            return types.SimpleNamespace(nodes=nodes), grade, bloom, lut

        comp_tree, grade, bloom, lut = _make_scene_tree(include_chromatic=True, include_soft_glow=True)
        with patch('zzz_mmd_toon.core.queries.scene_compositor_tree', return_value=comp_tree):
            art_grade.apply_preset(object(), '绝区零实机')
            self.assertAlmostEqual(grade.inputs['Chromatic'].default_value, 0.18, places=6)
            self.assertAlmostEqual(bloom.inputs['SoftGlow'].default_value, 1.25, places=6)
            self.assertAlmostEqual(bloom.inputs['Intensity'].default_value, 0.88, places=6)
            self.assertAlmostEqual(lut.inputs['Strength'].default_value, 0.95, places=6)
            self.assertEqual(grade.inputs['Shadow Tint'].default_value, (0.89, 0.94, 1.0, 1.0))

            art_grade.apply_preset(object(), '角色展示')
            self.assertAlmostEqual(grade.inputs['Chromatic'].default_value, 0.12, places=6)
            self.assertAlmostEqual(bloom.inputs['SoftGlow'].default_value, 1.15, places=6)

            art_grade.apply_preset(object(), '游戏标准')
            self.assertAlmostEqual(grade.inputs['Chromatic'].default_value, 0.0, places=6)
            self.assertAlmostEqual(bloom.inputs['SoftGlow'].default_value, 1.0, places=6)

        # 旧 v0.9.5 工程缺少 Chromatic / SoftGlow 端口时必须不报错
        legacy_tree, l_grade, l_bloom, l_lut = _make_scene_tree(include_chromatic=False, include_soft_glow=False)
        with patch('zzz_mmd_toon.core.queries.scene_compositor_tree', return_value=legacy_tree):
            art_grade.apply_preset(object(), '绝区零实机')
        self.assertAlmostEqual(l_grade.inputs['Highlights'].default_value, 1.08, places=6)
        self.assertAlmostEqual(l_bloom.inputs['Intensity'].default_value, 0.88, places=6)
        self.assertAlmostEqual(l_lut.inputs['Strength'].default_value, 0.95, places=6)


if __name__ == '__main__':
    unittest.main()
