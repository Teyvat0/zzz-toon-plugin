# SPDX-License-Identifier: GPL-3.0-or-later
"""R3 节点树防重叠自动排版与中文语义标签单元测试。"""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zzz_mmd_toon.core import node_layout


class _Loc:
    def __init__(self, x=0.0, y=0.0):
        self.x = float(x)
        self.y = float(y)


class _Sock:
    def __init__(self, name='', hide=False, enabled=True, linked=False, bl_idname='NodeSocketFloat'):
        self.name = name
        self.hide = hide
        self.enabled = enabled
        self.is_linked = linked
        self.bl_idname = bl_idname


class _Node:
    def __init__(self, name, bl_idname, *, operation='', blend_type='MIX', label='',
                 inputs=None, outputs=None, loc=(0.0, 0.0), parent=None):
        self.name = name
        self.bl_idname = bl_idname
        self.operation = operation
        self.blend_type = blend_type
        self.use_clamp = False
        self.label = label
        self.width = 140.0
        self.inputs = inputs or [_Sock('A'), _Sock('B')]
        self.outputs = outputs or [_Sock('Out')]
        self._loc = _Loc(*loc)
        self.parent = parent

    @property
    def location(self):
        return self._loc

    @location.setter
    def location(self, val):
        self._loc = _Loc(val[0], val[1])


class _Link:
    def __init__(self, fn, tn):
        self.from_node = fn
        self.to_node = tn


class TestNodeLayoutR3(unittest.TestCase):
    def test_auto_label_and_non_overlapping_dag_layout(self):
        n_in = _Node('In', 'NodeGroupInput', inputs=[], outputs=[_Sock('A', linked=True), _Sock('Unused', linked=False)])
        n_m1 = _Node('M1', 'ShaderNodeMath', operation='MULTIPLY')
        n_m2 = _Node('M2', 'ShaderNodeVectorMath', operation='DOT_PRODUCT')
        n_mix = _Node('Mix', 'ShaderNodeMix', blend_type='SCREEN')
        n_custom = _Node('Keep', 'ShaderNodeMath', operation='ADD', label='自定义标签')
        n_out = _Node('Out', 'NodeGroupOutput', inputs=[_Sock('Res')], outputs=[])

        tree = types.SimpleNamespace(
            nodes=[n_in, n_m1, n_m2, n_mix, n_custom, n_out],
            links=[
                _Link(n_in, n_m1),
                _Link(n_in, n_m2),
                _Link(n_m1, n_mix),
                _Link(n_m2, n_mix),
                _Link(n_mix, n_custom),
                _Link(n_custom, n_out),
            ],
        )

        node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)

        # 中文标签自动补全且不覆盖已有自定义标签，且绝不改 node.name
        self.assertEqual(n_m1.label, '相乘')
        self.assertEqual(n_m2.label, '点积')
        self.assertEqual(n_mix.label, '滤色叠加')
        self.assertEqual(n_custom.label, '自定义标签')
        self.assertEqual(n_m1.name, 'M1')
        # 未连接输入插座已隐藏
        self.assertTrue(n_in.outputs[1].hide)
        self.assertFalse(n_in.outputs[0].hide)

        # 验证拓扑从左到右排列且所有节点包围盒两两严格零重叠
        self.assertLess(n_in.location.x, n_m1.location.x)
        self.assertLess(n_m1.location.x, n_mix.location.x)
        self.assertLess(n_mix.location.x, n_custom.location.x)
        self.assertLess(n_custom.location.x, n_out.location.x)

        boxes = []
        for n in tree.nodes:
            w, h = node_layout.estimate_node_size(n)
            boxes.append((n.name, n.location.x, n.location.y - h, n.location.x + w, n.location.y))
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                _, ax0, ay0, ax1, ay1 = boxes[i]
                _, bx0, by0, bx1, by1 = boxes[j]
                overlap = (ax0 < bx1 and ax1 > bx0 and ay0 < by1 and ay1 > by0)
                self.assertFalse(overlap, f'节点重叠: {boxes[i]} vs {boxes[j]}')

    def test_skip_nodes_preserves_native_positions_and_labels(self):
        native = _Node('mmd_shader', 'ShaderNodeGroup', loc=(-300.0, 200.0), label='')
        bridge = _Node('ZZZ_Bridge', 'ShaderNodeMath', operation='ADD', loc=(0.0, 0.0))
        tree = types.SimpleNamespace(nodes=[native, bridge], links=[_Link(native, bridge)])

        node_layout.layout_tree(tree, skip_nodes=[native], origin_x=-300.0, origin_y=-400.0, hide_unused_inputs=False)
        self.assertEqual((native.location.x, native.location.y), (-300.0, 200.0))
        self.assertEqual(native.label, '')
        self.assertEqual(bridge.label, '相加')
        self.assertEqual(bridge.location.x, -300.0)


if __name__ == '__main__':
    unittest.main()
