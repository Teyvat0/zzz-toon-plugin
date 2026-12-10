# SPDX-License-Identifier: MIT
"""脚本化构建清晰分层着色器节点组的轻量工具集（复用 `core.node_layout` 防重叠排版）。"""
import bpy
from ..core import node_layout

# 无头模式下 node.dimensions 恒为 0，这里按节点类型与实际启用插座数估算像素尺寸。
_TALL_NODES = {
    'ShaderNodeMix',
    'ShaderNodeMixRGB',
    'ShaderNodeMapRange',
    'ShaderNodeBsdfGlossy',
    'ShaderNodeHueSaturation',
    'ShaderNodeValToRGB',
    'ShaderNodeShaderInfo',
    'ShaderNodeScreenspaceInfo',
    'ShaderNodeLightEvaluation',
    'ShaderNodeLightInfo',
    'ShaderNodeShadowRaycast',
    'ShaderNodeLightAccumulation',
    'ShaderNodeAmbientOcclusion',
    'ShaderNodeLayerWeight',
    'ShaderNodeNormalMap',
    'ShaderNodeVectorTransform',
}


def estimate_node_size(node):
    """估算节点在编辑器中的像素宽高 (width, height)，避免无头模式重叠。"""
    return node_layout.estimate_node_size(node)


def hide_unused_group_inputs(nt):
    """隐藏所有 NodeGroupInput 上未连线的冗余插座。"""
    node_layout.hide_unused_group_inputs(nt)


def layout_group(nt, *, frame_order=None, x_gap=110.0, y_pad=64.0, frame_gap=160.0,
                 origin_x=0.0, origin_y=0.0):
    """确定性 DAG 分列防重叠排版，并自动为未标注节点补充清晰中文意图标签。"""
    node_layout.layout_tree(
        nt,
        frame_order=frame_order,
        x_gap=max(float(x_gap), 110.0),
        y_pad=max(float(y_pad), 64.0),
        frame_gap=max(float(frame_gap), 160.0),
        origin_x=origin_x,
        origin_y=origin_y,
        auto_label=True,
    )


class G:
    """Thin wrapper over a node tree: add nodes, frames, local inputs, and link by socket or value."""

    def __init__(self, nt):
        self.nt = nt
        self.x = 0
        self.parent_frame = None
        self._group_inputs = []

    def frame(self, label, x=0, y=0, color=None, label_size=22):
        """Create a NodeFrame at (0, 0) so child locations stay exact world coordinates."""
        fr = self.nt.nodes.new('NodeFrame')
        fr.label = label
        fr.location = (0, 0)
        fr.shrink = True
        fr.label_size = label_size
        if color is not None:
            fr.use_custom_color = True
            fr.color = color
        return fr

    def sub_input(self, x=0, y=0, label='Inputs', parent=None, width=175):
        """Create a localized NodeGroupInput copy whose unused sockets can be hidden later."""
        gi = self.n('NodeGroupInput', x, y, label=label, parent=parent, width=width)
        self._group_inputs.append(gi)
        return gi

    def hide_unused_inputs(self):
        """Hide all unlinked sockets on NodeGroupInput nodes inside this tree."""
        hide_unused_group_inputs(self.nt)

    def reroute(self, sock, x=0, y=0, label=None, parent=None):
        """Insert a NodeReroute fed by `sock` and return its output socket."""
        rr = self.n('NodeReroute', x, y, label=label, parent=parent)
        self.L(sock, rr.inputs[0])
        return rr.outputs[0]

    def n(self, idname, x=0, y=0, label=None, parent=None, **props):
        node = self.nt.nodes.new(idname)
        node.location = (x, y)
        if label:
            node.label = label
        frame = parent if parent is not None else self.parent_frame
        if frame is not None and idname != 'NodeFrame':
            node.parent = frame
        for k, v in props.items():
            setattr(node, k, v)
        return node

    def L(self, a, b):
        """Link output socket `a` to input socket `b`."""
        self.nt.links.new(a, b)

    def set(self, sock, v):
        """Set a socket constant or link a socket."""
        if isinstance(v, bpy.types.NodeSocket):
            self.nt.links.new(v, sock)
        else:
            sock.default_value = v

    def math(self, op, a, b=None, c=None, x=0, y=0, clamp=False, label=None):
        m = self.n('ShaderNodeMath', x, y, label=label, operation=op,
                   use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.set(m.inputs[i], v)
        return m.outputs[0]

    def vmath(self, op, a, b=None, c=None, x=0, y=0, label=None):
        m = self.n('ShaderNodeVectorMath', x, y, label=label, operation=op)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.set(m.inputs[3 if (op == 'SCALE' and i == 1) else i], v)
        return m

    def mix(self, fac, a, b, x=0, y=0, kind='RGBA', clamp_factor=True, label=None):
        m = self.n('ShaderNodeMix', x, y, label=label, data_type=kind, clamp_factor=clamp_factor)
        i = {'RGBA': (6, 7, 2), 'FLOAT': (2, 3, 0), 'VECTOR': (4, 5, 1)}[kind]
        self.set(m.inputs[0], fac)
        self.set(m.inputs[i[0]], a)
        self.set(m.inputs[i[1]], b)
        return m.outputs[i[2]]

    def smooth(self, v, lo, hi, x=0, y=0, label=None):
        """smoothstep(lo, hi, v) via Map Range (float)."""
        m = self.n('ShaderNodeMapRange', x, y, label=label,
                   interpolation_type='SMOOTHSTEP', data_type='FLOAT',
                   clamp=True)
        self.set(m.inputs[0], v)
        self.set(m.inputs[1], lo)
        self.set(m.inputs[2], hi)
        return m.outputs[0]
