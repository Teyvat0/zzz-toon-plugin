# SPDX-License-Identifier: GPL-3.0-or-later
"""自建合成器管线：前刘海眼/眉透出、屏幕空间深度边缘光、多级 Bloom 与 3D LUT 串联。"""
import json
import math
import bpy
from ..core import node_layout
from . import compositor_post

GROUP = 'ZZZ_ScreenSpaceRim'
EYE_THROUGH_GROUP = 'ZZZ_EyeThrough'
DEFAULT_EYE_OPACITY = 0.30
DEFAULT_BROW_OPACITY = 0.20
RIM_WIDTH, RIM_FADEOUT = 6.0, 1.5   # soft ~3 px inner band
VERSION = '4'


def _math(tree, op, a=None, b=None, clamp=False):
    return compositor_post.math_node(tree, op, a=a, b=b, clamp=clamp)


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
    sep = compositor_post.separate_xyz_node(tree); links.new(I['Normal'], sep.inputs[0])
    x, y = sep.outputs[0], sep.outputs[1]
    length = M('SQRT', M('MAXIMUM', M('ADD', M('MULTIPLY', x, x), M('MULTIPLY', y, y)), 0.0))
    dx = M('DIVIDE', M('MULTIPLY', M('DIVIDE', x, length), I['Width']), I['Depth'])
    dy = M('DIVIDE', M('MULTIPLY', M('DIVIDE', y, length), I['Width']), I['Depth'])
    vec = compositor_post.combine_xyz_node(tree); vec.inputs[2].default_value = 0.
    is_v5 = compositor_post.is_comp_v5()
    if is_v5:
        links.new(M('MULTIPLY', dx, -1.0), vec.inputs[0])
        links.new(M('MULTIPLY', dy, -1.0), vec.inputs[1])
    else:
        links.new(dx, vec.inputs[0]); links.new(dy, vec.inputs[1])
    disp = nodes.new('CompositorNodeDisplace')
    if not is_v5:
        disp.inputs[2].default_value = -1.; disp.inputs[3].default_value = -1.
    links.new(I['Depth'], disp.inputs[0]); links.new(vec.outputs[0], disp.inputs[1])
    if is_v5:
        dot = nodes.new('ShaderNodeVectorMath')
        dot.operation = 'DOT_PRODUCT'
        dot.inputs[1].default_value = (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
        links.new(disp.outputs[0], dot.inputs[0])
        lit = dot.outputs['Value']
    else:
        dot = nodes.new('CompositorNodeNormal'); dot.outputs[0].default_value = (-1., -1., -1.)
        links.new(disp.outputs[0], dot.inputs[0])
        lit = M('MULTIPLY', dot.outputs[1], 0.57735)
    edge = M('SUBTRACT', lit, M('ADD', I['Threshold'], I['Depth']))
    value = M('DIVIDE', M('MULTIPLY', edge, 10.), I['Fadeout'])
    links.new(M('MULTIPLY', M('MAXIMUM', M('MINIMUM', value, 1.), 0.), I['Brightness']), gout.inputs[0])
    node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)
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
    links.new(compositor_post.mix_rgb_node(tree, 'MIX', mask, I['BodyImage'], I['EyeImage']), gout.inputs['Image'])
    node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)
    return tree


def chain(scene, eye_opacity=None, brow_opacity=None):
    """Body + eye/brow + rim -> linear HDR Bloom -> 3D LUT -> Avatar mask + outer Bloom Glow."""
    eye_val = DEFAULT_EYE_OPACITY if eye_opacity is None else float(eye_opacity)
    brow_val = DEFAULT_BROW_OPACITY if brow_opacity is None else float(brow_opacity)
    if not (math.isfinite(eye_val) and 0.0 <= eye_val <= 1.0 and math.isfinite(brow_val) and 0.0 <= brow_val <= 1.0):
        raise RuntimeError('眼透/眉透参数超出 0..1 安全范围')
    owner = scene.get('zzz_owner')
    is_v5 = compositor_post.is_comp_v5()
    if is_v5 and hasattr(scene, 'compositing_node_group'):
        comp_name = f'ZZZ_Compositor_{owner[:8]}' if owner else 'ZZZ_Compositor'
        tree = getattr(scene, 'compositing_node_group', None)
        if tree is None or tree.bl_idname != 'CompositorNodeTree' or (owner and tree.get('zzz_owner') not in (None, owner)):
            tree = next(
                (ng for ng in bpy.data.node_groups
                 if ng.bl_idname == 'CompositorNodeTree' and ng.get('zzz_role') == 'ZZZ_Compositor'
                 and (owner is None or ng.get('zzz_owner') == owner)),
                None,
            )
        if tree is None:
            tree = bpy.data.node_groups.new(comp_name, 'CompositorNodeTree')
        tree.nodes.clear()
        tree.interface.clear()
        tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
        tree['zzz_role'] = 'ZZZ_Compositor'
        if owner is not None:
            tree['zzz_owner'] = owner
        tree.use_fake_user = True
        scene.compositing_node_group = tree
    else:
        scene.use_nodes = True
        tree = scene.node_tree
        tree.nodes.clear()
    N, L = tree.nodes, tree.links
    def rl(name):
        node = N.new('CompositorNodeRLayers'); node.scene = scene; node.layer = name
        return node
    body, eye = rl('ViewLayer'), rl('Eye')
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
        return compositor_post.mix_rgb_node(tree, blend, 1.0 if fac is None else fac, a, b)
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
    lut.inputs['Contrast'].default_value = 1.12
    lut.inputs['Mode'].default_value = 1.0
    L.new(hdr_avatar, lut.inputs['Image'])

    base_comp = mix('MIX', body.outputs['Avatar'], body.outputs['Image'], lut.outputs['Image'])
    final = mix('ADD', None, base_comp, bloom.outputs['Glow'])
    # 透明底渲染时保留角色剪影外溢的 Bloom 光晕 Alpha；关闭 Bloom 或不透明背景时退化为原 body.Alpha
    glow_sep = compositor_post.separate_xyz_node(tree)
    L.new(bloom.outputs['Glow'], glow_sep.inputs[0])
    glow_sum = _math(tree, 'ADD', glow_sep.outputs[0], _math(tree, 'ADD', glow_sep.outputs[1], glow_sep.outputs[2]))
    bloom_alpha = _math(tree, 'MULTIPLY', glow_sum, 1.0 / 3.0)
    out_alpha = _math(tree, 'ADD', body.outputs['Alpha'], bloom_alpha, clamp=True)
    set_alpha = compositor_post.set_alpha_replace_node(tree, final, out_alpha, name='ZZZ_PreserveAlpha')
    if is_v5:
        out, view = N.new('NodeGroupOutput'), N.new('CompositorNodeViewer')
    else:
        out, view = N.new('CompositorNodeComposite'), N.new('CompositorNodeViewer')
        out.use_alpha = view.use_alpha = True
    L.new(set_alpha.outputs['Image'], out.inputs['Image'])
    L.new(set_alpha.outputs['Image'], view.inputs['Image'])
    body.label = '主视图层（角色本体与 AOV）'
    eye.label = '眼部视图层（眼/眉遮罩）'
    et.label = '眼/眉透刘海合成'
    group.label = '屏幕空间深度边缘光'
    set_alpha.label = '保留人物与 Bloom 外溢 Alpha'
    out.label = '最终合成输出'
    view.label = '实时查看器'
    node_layout.layout_tree(tree, x_gap=130.0, y_pad=72.0)
    return tree
