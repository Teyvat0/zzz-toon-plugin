# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-built compositor: eye-through, screen-space rim group and two-layer chain."""
import json
import math
import bpy
from . import compositor_post

GROUP = 'ZZZ_ScreenSpaceRim'
EYE_THROUGH_GROUP = 'ZZZ_EyeThrough'
DEFAULT_EYE_OPACITY = 0.30
DEFAULT_BROW_OPACITY = 0.20
RIM_WIDTH, RIM_FADEOUT = 6.0, 1.5   # soft ~3 px inner band
VERSION = '2'


def _math(tree, op, a=None, b=None, clamp=False):
    node = tree.nodes.new('CompositorNodeMath'); node.operation = op; node.use_clamp = clamp
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            node.inputs[i].default_value = v
        else:
            tree.links.new(v, node.inputs[i])
    return node.outputs[0]


def rim_group(owner=None):
    """Depth-edge mask: displaces depth along the normal's screen direction and compares it."""
    tree = None
    for ng in bpy.data.node_groups:
        if ng.bl_idname == 'CompositorNodeTree' and ng.get('zzz_role') == GROUP and (owner is None or ng.get('zzz_owner') == owner):
            tree = ng
            break
    if tree is None:
        cand = bpy.data.node_groups.get(GROUP)
        if cand is not None and (owner is None or cand.get('zzz_owner') in (None, owner)):
            tree = cand
    if tree is not None and tree.get('zzz_version') == VERSION and (owner is None or tree.get('zzz_owner') == owner):
        return tree
    if tree is None:
        tree = bpy.data.node_groups.new(GROUP, 'CompositorNodeTree')
    else:
        tree.nodes.clear()
        tree.interface.clear()
    tree['zzz_version'] = VERSION
    tree['zzz_role'] = GROUP
    tree['zzz_editable_inputs'] = json.dumps({
        'Brightness': {'type': 'FLOAT', 'min': 0.0, 'max': 10.0}
    }, sort_keys=True)
    if owner is not None:
        tree['zzz_owner'] = owner
    spec = (('Normal', 'NodeSocketVector', 0, -10000, 10000), ('Width', 'NodeSocketFloat', 1, 0, 10),
            ('Threshold', 'NodeSocketFloat', .01, 0, 1), ('Fadeout', 'NodeSocketFloat', .2, 0, 10),
            ('Brightness', 'NodeSocketFloat', 1, 0, 10), ('Depth', 'NodeSocketFloat', 0, -3.4e38, 3.4e38))
    tree.interface.new_socket(name='Value', in_out='OUTPUT', socket_type='NodeSocketFloat')
    for name, kind, default, low, high in spec:
        item = tree.interface.new_socket(name=name, in_out='INPUT', socket_type=kind)
        item.min_value, item.max_value = low, high
        if kind == 'NodeSocketFloat':
            item.default_value = default
    nodes, links = tree.nodes, tree.links
    gin, gout = nodes.new('NodeGroupInput'), nodes.new('NodeGroupOutput')
    I = gin.outputs
    M = lambda op, a=None, b=None, c=False: _math(tree, op, a, b, c)
    sep = nodes.new('CompositorNodeSeparateXYZ'); links.new(I['Normal'], sep.inputs[0])
    x, y = sep.outputs[0], sep.outputs[1]
    length = M('SQRT', M('MAXIMUM', M('ADD', M('MULTIPLY', x, x), M('MULTIPLY', y, y)), 0.0))
    dx = M('DIVIDE', M('MULTIPLY', M('DIVIDE', x, length), I['Width']), I['Depth'])
    dy = M('DIVIDE', M('MULTIPLY', M('DIVIDE', y, length), I['Width']), I['Depth'])
    vec = nodes.new('CompositorNodeCombineXYZ'); vec.inputs[2].default_value = 0.
    links.new(dx, vec.inputs[0]); links.new(dy, vec.inputs[1])
    disp = nodes.new('CompositorNodeDisplace'); disp.inputs[2].default_value = -1.; disp.inputs[3].default_value = -1.
    links.new(I['Depth'], disp.inputs[0]); links.new(vec.outputs[0], disp.inputs[1])
    dot = nodes.new('CompositorNodeNormal'); dot.outputs[0].default_value = (-1., -1., -1.)
    links.new(disp.outputs[0], dot.inputs[0])
    lit = M('MULTIPLY', dot.outputs[1], 0.57735)
    edge = M('SUBTRACT', lit, M('ADD', I['Threshold'], I['Depth']))
    value = M('DIVIDE', M('MULTIPLY', edge, 10.), I['Fadeout'])
    links.new(M('MULTIPLY', M('MAXIMUM', M('MINIMUM', value, 1.), 0.), I['Brightness']), gout.inputs[0])
    return tree


def eye_through_group(owner=None):
    """眼/眉分离前刘海透眼混合组，暴露 EyeOpacity 与 BrowOpacity 白名单输入。"""
    tree = None
    for ng in bpy.data.node_groups:
        if ng.bl_idname == 'CompositorNodeTree' and ng.get('zzz_role') == EYE_THROUGH_GROUP and (owner is None or ng.get('zzz_owner') == owner):
            tree = ng
            break
    if tree is None:
        cand = bpy.data.node_groups.get(EYE_THROUGH_GROUP)
        if cand is not None and (owner is None or cand.get('zzz_owner') in (None, owner)):
            tree = cand
    if tree is not None and tree.get('zzz_version') == VERSION and (owner is None or tree.get('zzz_owner') == owner):
        return tree
    if tree is None:
        tree = bpy.data.node_groups.new(EYE_THROUGH_GROUP, 'CompositorNodeTree')
    else:
        tree.nodes.clear()
        tree.interface.clear()
    tree['zzz_version'] = VERSION
    tree['zzz_role'] = EYE_THROUGH_GROUP
    tree['zzz_editable_inputs'] = json.dumps({
        'EyeOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
        'BrowOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    }, sort_keys=True)
    if owner is not None:
        tree['zzz_owner'] = owner
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    for name, kind, default, lo, hi in (
        ('BodyImage', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('EyeImage', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('HairMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('EyeMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('BrowMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('EyeOpacity', 'NodeSocketFloat', DEFAULT_EYE_OPACITY, 0.0, 1.0),
        ('BrowOpacity', 'NodeSocketFloat', DEFAULT_BROW_OPACITY, 0.0, 1.0),
    ):
        item = tree.interface.new_socket(name=name, in_out='INPUT', socket_type=kind)
        item.default_value = default
        if lo is not None:
            item.min_value, item.max_value = lo, hi
    nodes, links = tree.nodes, tree.links
    gin, gout = nodes.new('NodeGroupInput'), nodes.new('NodeGroupOutput')
    I = gin.outputs
    clip = lambda s: _math(tree, 'MAXIMUM', _math(tree, 'MINIMUM', s, 1.0), 0.0)
    h = clip(I['HairMask'])
    e = _math(tree, 'MULTIPLY', clip(I['EyeMask']), I['EyeOpacity'], True)
    b = _math(tree, 'MULTIPLY', clip(I['BrowMask']), I['BrowOpacity'], True)
    mask = _math(tree, 'MULTIPLY', h, _math(tree, 'MAXIMUM', e, b, True), True)
    mix = nodes.new('CompositorNodeMixRGB')
    mix.blend_type = 'MIX'
    links.new(mask, mix.inputs[0])
    links.new(I['BodyImage'], mix.inputs[1])
    links.new(I['EyeImage'], mix.inputs[2])
    links.new(mix.outputs[0], gout.inputs['Image'])
    return tree


def chain(scene, eye_opacity=None, brow_opacity=None):
    """Body + eye/brow + rim -> linear HDR Bloom -> 3D LUT -> Avatar mask + outer Bloom Glow."""
    eye_val = DEFAULT_EYE_OPACITY if eye_opacity is None else float(eye_opacity)
    brow_val = DEFAULT_BROW_OPACITY if brow_opacity is None else float(brow_opacity)
    if not (math.isfinite(eye_val) and 0.0 <= eye_val <= 1.0 and math.isfinite(brow_val) and 0.0 <= brow_val <= 1.0):
        raise RuntimeError('眼透/眉透参数超出 0..1 安全范围')
    scene.use_nodes = True
    tree = scene.node_tree
    tree.nodes.clear()
    N, L = tree.nodes, tree.links
    def rl(name):
        node = N.new('CompositorNodeRLayers'); node.scene = scene; node.layer = name
        return node
    body, eye = rl('ViewLayer'), rl('Eye')
    owner = scene.get('zzz_owner')
    et = N.new('CompositorNodeGroup'); et.node_tree = eye_through_group(owner); et.name = EYE_THROUGH_GROUP
    et.inputs['EyeOpacity'].default_value = eye_val
    et.inputs['BrowOpacity'].default_value = brow_val
    L.new(body.outputs['Image'], et.inputs['BodyImage'])
    L.new(eye.outputs['Image'], et.inputs['EyeImage'])
    L.new(body.outputs['Hair'], et.inputs['HairMask'])
    L.new(eye.outputs['Eye'], et.inputs['EyeMask'])
    L.new(eye.outputs['Eyebrow'], et.inputs['BrowMask'])

    group = N.new('CompositorNodeGroup'); group.node_tree = rim_group(owner); group.name = 'Group'
    group.inputs['Width'].default_value, group.inputs['Fadeout'].default_value = RIM_WIDTH, RIM_FADEOUT
    group.inputs['Threshold'].default_value, group.inputs['Brightness'].default_value = .01, 1.
    L.new(body.outputs['Normal'], group.inputs['Normal']); L.new(body.outputs['Depth'], group.inputs['Depth'])
    def mix(blend, fac, a, b):
        node = N.new('CompositorNodeMixRGB'); node.blend_type = blend; node.inputs[0].default_value = 1.
        if fac is not None:
            L.new(fac, node.inputs[0])
        L.new(a, node.inputs[1]); L.new(b, node.inputs[2])
        return node.outputs[0]
    rim = mix('MULTIPLY', None, group.outputs[0], body.outputs['Rim'])
    # 先在线性 HDR 空间合并角色与屏幕边缘光，提取未被 LUT 压缩的自发光/高光辉光
    hdr_avatar = mix('ADD', None, et.outputs['Image'], rim)
    pre_bloom = mix('MIX', body.outputs['Avatar'], body.outputs['Image'], hdr_avatar)

    bloom = N.new('CompositorNodeGroup'); bloom.node_tree = compositor_post.build_bloom_group(owner)
    bloom.name = compositor_post.BLOOM_GROUP
    bloom.inputs['Enabled'].default_value = 1.0
    bloom.inputs['Threshold'].default_value = 1.0
    bloom.inputs['Intensity'].default_value = 0.28
    L.new(pre_bloom, bloom.inputs['Image'])

    lut = N.new('CompositorNodeGroup'); lut.node_tree = compositor_post.build_lut_group(owner)
    lut.name = compositor_post.LUT_GROUP
    lut.inputs['Strength'].default_value = 1.0
    lut.inputs['Exposure'].default_value = 1.0
    lut.inputs['Mode'].default_value = 1.0
    L.new(hdr_avatar, lut.inputs['Image'])

    base_comp = mix('MIX', body.outputs['Avatar'], body.outputs['Image'], lut.outputs['Image'])
    final = mix('ADD', None, base_comp, bloom.outputs['Glow'])
    set_alpha = N.new('CompositorNodeSetAlpha')
    set_alpha.name = 'ZZZ_PreserveAlpha'
    set_alpha.mode = 'REPLACE_ALPHA'
    L.new(final, set_alpha.inputs['Image'])
    L.new(body.outputs['Alpha'], set_alpha.inputs['Alpha'])
    out, view = N.new('CompositorNodeComposite'), N.new('CompositorNodeViewer')
    out.use_alpha = view.use_alpha = True
    L.new(set_alpha.outputs['Image'], out.inputs['Image'])
    L.new(set_alpha.outputs['Image'], view.inputs['Image'])
    return tree
