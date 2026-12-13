# SPDX-License-Identifier: GPL-3.0-or-later
"""自建合成器管线：前刘海眼/眉透出、屏幕空间深度边缘光、多级 Bloom 与 3D LUT 串联。"""
import json
import math
import bpy
from ..core import node_layout, queries
from . import art_grade, compositor_post

GROUP = 'ZZZ_ScreenSpaceRim'
EYE_THROUGH_GROUP = 'ZZZ_EyeThrough'
DEFAULT_EYE_OPACITY = 0.30
DEFAULT_BROW_OPACITY = 0.20
RIM_WIDTH, RIM_FADEOUT = 6.0, 1.5   # soft ~3 px inner band
VERSION = '4'
EYE_VERSION = '5'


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


def eye_through_group(owner=None, *, depth=False):
    """眼/眉分离前刘海透眼混合组，暴露 EyeOpacity 与 BrowOpacity 白名单输入。"""
    version = EYE_VERSION if depth else VERSION
    tree = None
    for ng in bpy.data.node_groups:
        if ng.bl_idname == 'CompositorNodeTree' and ng.get('zzz_role') == EYE_THROUGH_GROUP and (owner is None or ng.get('zzz_owner') == owner):
            tree = ng
            break
    if tree is None:
        cand = bpy.data.node_groups.get(EYE_THROUGH_GROUP)
        if cand is not None and (owner is None or cand.get('zzz_owner') in (None, owner)):
            tree = cand
    if tree is not None and tree.get('zzz_version') == version and (owner is None or tree.get('zzz_owner') == owner):
        return tree
    tree = bpy.data.node_groups.new(EYE_THROUGH_GROUP, 'CompositorNodeTree')
    tree['zzz_version'] = version
    tree['zzz_role'] = EYE_THROUGH_GROUP
    editable = {
        'EyeOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
        'BrowOpacity': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    }
    if depth:
        editable.update(EyeDistance={'type': 'FLOAT', 'min': .005, 'max': 5.0},
                        EyeWhiteProtection={'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
                        EyeFalloff={'type': 'FLOAT', 'min': .25, 'max': 4.},
                        BrowFalloff={'type': 'FLOAT', 'min': .25, 'max': 4.})
    tree['zzz_editable_inputs'] = json.dumps(editable, sort_keys=True)
    if owner is not None:
        tree['zzz_owner'] = owner
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    sockets = (
        ('BodyImage', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('EyeImage', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('HairMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('EyeMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('BrowMask', 'NodeSocketFloat', 0.0, 0.0, 1.0),
        ('EyeOpacity', 'NodeSocketFloat', DEFAULT_EYE_OPACITY, 0.0, 1.0),
        ('BrowOpacity', 'NodeSocketFloat', DEFAULT_BROW_OPACITY, 0.0, 1.0),
    )
    if depth:
        sockets += (
            ('BodyDepth', 'NodeSocketFloat', 0.0, None, None),
            ('EyeDepth', 'NodeSocketFloat', 0.0, None, None),
            ('EyeDistance', 'NodeSocketFloat', .20, .005, 5.0),
            ('EyeWhiteProtection', 'NodeSocketFloat', .35, 0.0, 1.0),
            ('EyeFalloff', 'NodeSocketFloat', 1., .25, 4.),
            ('BrowFalloff', 'NodeSocketFloat', 1., .25, 4.),
        )
    for name, kind, default, lo, hi in sockets:
        item = tree.interface.new_socket(name=name, in_out='INPUT', socket_type=kind)
        item.default_value = default
        if lo is not None:
            item.min_value, item.max_value = lo, hi
    nodes, links = tree.nodes, tree.links
    gin, gout = nodes.new('NodeGroupInput'), nodes.new('NodeGroupOutput')
    I = gin.outputs
    clip = lambda s: _math(tree, 'MAXIMUM', _math(tree, 'MINIMUM', s, 1.0), 0.0)
    def m(op, a, b):
        return _math(tree, op, a, b)

    h = clip(I['HairMask'])
    e = _math(tree, 'MULTIPLY', clip(I['EyeMask']), I['EyeOpacity'], True)
    if depth:
        delta = m('SUBTRACT', I['EyeDepth'], I['BodyDepth'])
        ordered = m('MULTIPLY', m('GREATER_THAN', delta, .0001), m('GREATER_THAN', I['BodyDepth'], 0.))
        fade = clip(m('MULTIPLY', m('SUBTRACT', 1., m('DIVIDE', delta, I['EyeDistance'])), 4.))
        h = m('MULTIPLY', h, m('MULTIPLY', ordered, fade))
        components = compositor_post.separate_xyz_node(tree)
        links.new(I['EyeImage'], components.inputs[0])
        white = m('MINIMUM', components.outputs[0], m('MINIMUM', components.outputs[1], components.outputs[2]))
        white = clip(m('MULTIPLY', m('SUBTRACT', white, .55), 2.22))
        protection = m('SUBTRACT', 1., m('MULTIPLY', white, I['EyeWhiteProtection']))
        e = m('MULTIPLY', e, protection)
    b = _math(tree, 'MULTIPLY', clip(I['BrowMask']), I['BrowOpacity'], True)
    if depth:
        eye_weight = m('MULTIPLY', e, m('POWER', h, I['EyeFalloff']))
        brow_weight = m('MULTIPLY', b, m('POWER', h, I['BrowFalloff']))
        mask = m('MAXIMUM', eye_weight, brow_weight)
    else:
        mask = _math(tree, 'MULTIPLY', h, _math(tree, 'MAXIMUM', e, b, True), True)
    links.new(compositor_post.mix_rgb_node(tree, 'MIX', mask, I['BodyImage'], I['EyeImage']), gout.inputs['Image'])
    node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)
    return tree


def rim_style_group(owner):
    name = 'ZZZ_RimStyle'
    tree = next((group for group in bpy.data.node_groups if group.get('zzz_role') == name
                 and group.get('zzz_owner') == owner), None)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(name, 'CompositorNodeTree')
    tree['zzz_role'] = name
    if owner:
        tree['zzz_owner'] = owner
    tree['zzz_editable_inputs'] = json.dumps({
        'Mode': {'type': 'FLOAT', 'min': 0., 'max': 4.},
        'Left Color': {'type': 'RGBA', 'min': 0., 'max': 1.},
        'Right Color': {'type': 'RGBA', 'min': 0., 'max': 1.},
    })
    tree.interface.new_socket(name='Color', in_out='OUTPUT', socket_type='NodeSocketColor')
    for label, kind, default in (
        ('Mode', 'Float', 3.), ('Normal', 'Vector', (0., 0., 0.)),
        ('LitRim', 'Color', (0., 0., 0., 1.)), ('Edge', 'Float', 0.),
        ('Left Color', 'Color', (.38, .54, 1., 1.)), ('Right Color', 'Color', (1., .4, .24, 1.)),
    ):
        socket = tree.interface.new_socket(name=label, in_out='INPUT', socket_type='NodeSocket' + kind)
        socket.default_value = default
        if label == 'Mode':
            socket.min_value, socket.max_value = 0., 4.
    inputs = tree.nodes.new('NodeGroupInput').outputs
    normal = compositor_post.separate_xyz_node(tree)
    tree.links.new(inputs['Normal'], normal.inputs[0])
    sides = _math(tree, 'ADD', normal.outputs[0], .5, True)
    black = (0., 0., 0., 1.)

    def mix(op, fac, a, b):
        return compositor_post.mix_rgb_node(tree, op, fac, a, b)

    edge = inputs['Edge']
    soft = mix('MIX', _math(tree, 'MULTIPLY', edge, .16, True), black, (1., 1., 1., 1.))
    hard = mix('MIX', _math(tree, 'MULTIPLY', _math(tree, 'GREATER_THAN', edge, .55), .24),
               black, (1., 1., 1., 1.))
    lit = mix('MULTIPLY', 1., edge, inputs['LitRim'])
    color = mix('MIX', sides, inputs['Left Color'], inputs['Right Color'])
    dual = mix('MIX', _math(tree, 'MULTIPLY', edge, .3, True), black, color)
    selected = black
    for index, look in enumerate((soft, hard, lit, dual), 1):
        active = _math(tree, 'LESS_THAN', _math(tree, 'ABSOLUTE', _math(tree, 'SUBTRACT', inputs['Mode'], index)), .49)
        selected = mix('MIX', active, selected, look)
    tree.links.new(selected, tree.nodes.new('NodeGroupOutput').inputs['Color'])
    node_layout.layout_tree(tree)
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
    et = N.new('CompositorNodeGroup')
    et.node_tree = eye_through_group(owner, depth=is_v5)
    et.name = EYE_THROUGH_GROUP
    et.inputs['EyeOpacity'].default_value = eye_val
    et.inputs['BrowOpacity'].default_value = brow_val
    L.new(body.outputs['Image'], et.inputs['BodyImage'])
    L.new(eye.outputs['Image'], et.inputs['EyeImage'])
    L.new(body.outputs['Hair'], et.inputs['HairMask'])
    L.new(eye.outputs['Eye'], et.inputs['EyeMask'])
    L.new(eye.outputs['Eyebrow'], et.inputs['BrowMask'])
    if is_v5:
        L.new(body.outputs['Depth'], et.inputs['BodyDepth'])
        L.new(eye.outputs['Depth'], et.inputs['EyeDepth'])

    group = N.new('CompositorNodeGroup'); group.node_tree = rim_group(owner); group.name = 'Group'
    group.inputs['Width'].default_value, group.inputs['Fadeout'].default_value = RIM_WIDTH, RIM_FADEOUT
    group.inputs['Threshold'].default_value, group.inputs['Brightness'].default_value = .01, 1.
    L.new(body.outputs['Normal'], group.inputs['Normal']); L.new(body.outputs['Depth'], group.inputs['Depth'])
    def mix(blend, fac, a, b):
        return compositor_post.mix_rgb_node(tree, blend, 1.0 if fac is None else fac, a, b)
    rim = mix('MULTIPLY', None, group.outputs[0], body.outputs['Rim'])
    grade = None
    if is_v5:
        grade = N.new('CompositorNodeGroup')
        grade.node_tree, grade.name = art_grade.build(owner), art_grade.GROUP
        # The mode socket lives on its own group instance so the grade can read
        # the rimmed image without introducing a compositor dependency cycle.
        mode_group = N.new('CompositorNodeGroup')
        mode_group.node_tree, mode_group.name = rim_style_group(owner), 'ZZZ_RimStyle'
        L.new(body.outputs['Normal'], mode_group.inputs['Normal'])
        L.new(body.outputs['Rim'], mode_group.inputs['LitRim'])
        L.new(group.outputs[0], mode_group.inputs['Edge'])
        rim = mode_group.outputs[0]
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
    if grade is not None:
        for target, src in (('Avatar Image', lut.outputs['Image']), ('Background Image', body.outputs['Image']),
                            ('Original Image', pre_bloom), ('Avatar Mask', body.outputs['Avatar'])):
            L.new(src, grade.inputs[target])
        base_comp = grade.outputs['Image']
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

def member_aov(owner, channel):
    return f'ZZZ_{channel}_{owner}'


def install_member_aovs(parts, owner):
    """Copy the already shell-masked payload to explicitly owned AOVs."""
    seen = set()
    for obj in parts.values():
        for material in obj.data.materials:
            if not material or not material.node_tree or material.get('zzz_owner') != owner:
                continue
            wrapper = material.node_tree.nodes.get('ZZZ_GameEnhancement')
            tree = wrapper.node_tree if wrapper is not None and wrapper.type == 'GROUP' else material.node_tree
            if tree.as_pointer() in seen:
                continue
            seen.add(tree.as_pointer())
            for original in tuple(tree.nodes):
                if original.type != 'OUTPUT_AOV' or original.aov_name not in {'Hair', 'Eye', 'Eyebrow'}:
                    continue
                name = member_aov(owner, original.aov_name)
                if tree.nodes.get(name) is not None:
                    continue
                aov = tree.nodes.new('ShaderNodeOutputAOV')
                aov.name = aov.aov_name = name
                aov.location = original.location.x + 220, original.location.y
                source = original.inputs['Value']
                if source.is_linked:
                    tree.links.new(source.links[0].from_socket, aov.inputs['Value'])
                else:
                    aov.inputs['Value'].default_value = source.default_value


def _ensure_aov(layer, name):
    if not any(aov.name == name for aov in layer.aovs):
        aov = layer.aovs.add()
        aov.name, aov.type = name, 'VALUE'


def bind_member_eye(scene, owner, layer, *, previous_owner=None, eye_opacity=None, brow_opacity=None):
    """Connect this role only, then feed the shared post chain once."""
    tree = queries.scene_compositor_tree(scene)
    main = scene.view_layers['ViewLayer']
    names = {channel: member_aov(owner, channel) for channel in ('Hair', 'Eye', 'Eyebrow')}
    _ensure_aov(main, names['Hair'])
    for channel in ('Eye', 'Eyebrow'):
        _ensure_aov(layer, names[channel])
    main.update_render_passes()
    layer.update_render_passes()
    body = next(node for node in tree.nodes if node.type == 'R_LAYERS' and node.layer == main.name)
    if previous_owner is None:
        node = tree.nodes[EYE_THROUGH_GROUP]
        eye = next(node for node in tree.nodes if node.type == 'R_LAYERS' and node.layer == layer.name)
    else:
        old_name = EYE_THROUGH_GROUP if previous_owner == scene.get('zzz_owner') else f'ZZZ_EyeThrough_{previous_owner}'
        previous = tree.nodes[old_name]
        old_output = previous.outputs['Image']
        consumers = [link.to_socket for link in old_output.links]
        eye = tree.nodes.new('CompositorNodeRLayers')
        eye.scene, eye.layer = scene, layer.name
        node = tree.nodes.new('CompositorNodeGroup')
        node.node_tree = eye_through_group(owner, depth=True)
        node.name = EYE_THROUGH_GROUP if owner == scene.get('zzz_owner') else f'ZZZ_EyeThrough_{owner}'
        node.inputs['EyeOpacity'].default_value = DEFAULT_EYE_OPACITY if eye_opacity is None else eye_opacity
        node.inputs['BrowOpacity'].default_value = DEFAULT_BROW_OPACITY if brow_opacity is None else brow_opacity
        tree.links.new(old_output, node.inputs['BodyImage'])
        tree.links.new(body.outputs['Depth'], node.inputs['BodyDepth'])
        tree.links.new(eye.outputs['Depth'], node.inputs['EyeDepth'])
        tree.links.new(eye.outputs['Image'], node.inputs['EyeImage'])
        for consumer in consumers:
            tree.links.new(node.outputs['Image'], consumer)
    for source, channel, socket in ((body, 'Hair', 'HairMask'), (eye, 'Eye', 'EyeMask'), (eye, 'Eyebrow', 'BrowMask')):
        tree.links.new(source.outputs[names[channel]], node.inputs[socket])
    return node

def unbind_member_eye(scene, owner, eye_layer):
    """Remove one joined compositor branch and reconnect its predecessor."""
    tree = queries.scene_compositor_tree(scene)
    node_name = EYE_THROUGH_GROUP if owner == scene.get('zzz_owner') else f'ZZZ_EyeThrough_{owner}'
    node = tree.nodes.get(node_name)
    eye = next((n for n in tree.nodes if n.type == 'R_LAYERS' and n.layer == eye_layer.name), None)
    if node is None or eye is None or len(node.inputs['BodyImage'].links) != 1:
        raise RuntimeError('角色眼层结构无法确认')
    previous = node.inputs['BodyImage'].links[0].from_socket
    for target in [link.to_socket for link in node.outputs['Image'].links]:
        tree.links.new(previous, target)
    node_tree = node.node_tree
    tree.nodes.remove(node)
    tree.nodes.remove(eye)
    if node_tree is not None and node_tree.users == 0 and node_tree.name.startswith(EYE_THROUGH_GROUP):
        try:
            bpy.data.node_groups.remove(node_tree)
        except (RuntimeError, ReferenceError):
            pass
    main = scene.view_layers['ViewLayer']
    hair = next((aov for aov in main.aovs if aov.name == member_aov(owner, 'Hair')), None)
    if hair is not None:
        main.aovs.remove(hair)
    scene.view_layers.remove(eye_layer)
    main.update_render_passes()
