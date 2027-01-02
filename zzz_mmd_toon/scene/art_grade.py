# SPDX-License-Identifier: GPL-3.0-or-later
"""Editable 5.3 finish applied to the separately masked character and background."""
import json

import bpy

from ..core import node_layout
from . import compositor_post as post

GROUP = 'ZZZ_ArtGrade'
VERSION = '3'
CONTROLS = {
    'Highlights': (1., .25, 2.),
    'Midtones': (1., .25, 2.),
    'Shadows': (1., .25, 2.),
    'Compression': (0., 0., 2.),
    'Skin Protection': (.5, 0., 1.),
    'Background': (1., .25, 2.),
    'Vignette': (0., 0., 1.),
    'Chromatic': (0., 0., 1.),
    'Sharpen': (0., 0., 1.),
    'Compare': (1., 0., 1.),
}

COLOR_CONTROLS = ('Highlight Tint', 'Midtone Tint', 'Shadow Tint')

# Bloom strength and LUT strength are part of each look.
PRESETS = {
    '游戏标准': (1., 1.02, 1.00, .14, 1., .04, .08, .72, 1.),
    '绝区零实机': (1.08, 1.05, .92, .22, .84, .12, .12, .88, .95),
    '角色展示': (1.06, 1.07, .94, .25, .73, .13, .12, .76, .83),
    '室外晴天': (1.14, 1.09, 1.02, .30, 1.13, 0., .06, .58, .79),
    '夜间霓虹': (1.15, .9, .78, .12, .65, .18, .11, .96, .9),
    '舞台演出': (1.18, 1.04, .88, .22, .85, .18, .14, .84, .85),
    '柔光摄影': (1.01, 1.12, 1.09, .34, .89, .09, 0., .64, .60),
}

PRESET_EXTRAS = {
    '绝区零实机': {'Chromatic': .18, 'SoftGlow': 1.25},
    '角色展示': {'Chromatic': .12, 'SoftGlow': 1.15},
}

TINTS = {
    '游戏标准': ((1., .99, .96, 1.), (1., 1., 1., 1.), (.92, .97, 1., 1.)),
    '绝区零实机': ((1., .98, .94, 1.), (1., 1., 1., 1.), (.89, .94, 1., 1.)),
    '角色展示': ((1., .97, .92, 1.), (1., .99, 1., 1.), (.91, .92, 1., 1.)),
    '室外晴天': ((1., .98, .91, 1.), (1., 1., .98, 1.), (.93, .97, 1., 1.)),
    '夜间霓虹': ((.91, .94, 1., 1.), (.97, .89, 1., 1.), (.80, .88, 1., 1.)),
    '舞台演出': ((1., .94, .90, 1.), (.96, .93, 1., 1.), (.86, .88, 1., 1.)),
    '柔光摄影': ((1., .99, .96, 1.), (1., .98, .97, 1.), (.98, .97, 1., 1.)),
}


def build(owner):
    tree = next((group for group in bpy.data.node_groups if group.bl_idname == 'CompositorNodeTree'
                 and group.get('zzz_role') == GROUP and group.get('zzz_owner') == owner
                 and group.get('zzz_version') == VERSION), None)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(GROUP, 'CompositorNodeTree')
    tree['zzz_role'] = GROUP
    tree['zzz_version'] = VERSION
    if owner:
        tree['zzz_owner'] = owner
    editable = {name: {'type': 'FLOAT', 'min': lo, 'max': hi} for name, (_, lo, hi) in CONTROLS.items()}
    editable.update((name, {'type': 'RGBA', 'min': 0., 'max': 1.}) for name in COLOR_CONTROLS)
    tree['zzz_editable_inputs'] = json.dumps(editable, sort_keys=True)
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    for name in ('Avatar Image', 'Background Image', 'Original Image'):
        tree.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketColor')
    tree.interface.new_socket(name='Avatar Mask', in_out='INPUT', socket_type='NodeSocketFloat')
    for name, (default, lo, hi) in CONTROLS.items():
        item = tree.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketFloat')
        item.default_value, item.min_value, item.max_value = default, lo, hi

    white = (1., 1., 1., 1.)
    for name in COLOR_CONTROLS:
        item = tree.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketColor')
        item.default_value = white

    nodes, links = tree.nodes, tree.links

    def _parent_new(before, frame):
        for node in nodes:
            if node not in before and node is not frame and node.bl_idname not in ('NodeFrame', 'NodeGroupOutput'):
                node.parent = frame

    f1 = node_layout.make_frame(tree, '1. 亮度分区与高光压缩', (0.20, 0.30, 0.42))
    before = set(nodes)
    inputs = nodes.new('NodeGroupInput').outputs
    output = nodes.new('NodeGroupOutput').inputs

    def m(op, a, b, clamp=False):
        return post.math_node(tree, op, a, b, clamp=clamp)

    def mix(op, amount, a, b):
        return post.mix_rgb_node(tree, op, amount, a, b)

    avatar = inputs['Avatar Image']
    split = post.separate_xyz_node(tree)
    links.new(avatar, split.inputs[0])
    red, green, blue = split.outputs[:3]
    lum = m('ADD', m('MULTIPLY', red, .2126), m('ADD', m('MULTIPLY', green, .7152), m('MULTIPLY', blue, .0722)))
    high = m('MULTIPLY', m('SUBTRACT', lum, .48), 1.92, True)
    low = m('MULTIPLY', m('SUBTRACT', .40, lum), 2.5, True)
    mid = m('SUBTRACT', 1., m('ADD', high, low), True)
    grade = m('ADD', m('MULTIPLY', high, inputs['Highlights']),
              m('ADD', m('MULTIPLY', mid, inputs['Midtones']), m('MULTIPLY', low, inputs['Shadows'])))
    hdr = m('MAXIMUM', m('SUBTRACT', lum, 1.), 0.)
    gain = m('DIVIDE', grade, m('ADD', 1., m('MULTIPLY', hdr, inputs['Compression'])))
    graded = mix('MULTIPLY', 1., avatar, gain)
    _parent_new(before, f1)

    f2 = node_layout.make_frame(tree, '2. 三段染色与肤色保护', (0.28, 0.36, 0.24))
    before = set(nodes)
    for mask, name in zip((high, mid, low), COLOR_CONTROLS):
        graded = mix('MULTIPLY', mask, graded, inputs[name])
    warmth = m('MULTIPLY', m('SUBTRACT', red, blue), 2., True)
    graded = mix('MIX', m('MULTIPLY', warmth, inputs['Skin Protection']), graded, avatar)
    bg = mix('MULTIPLY', 1., inputs['Background Image'], inputs['Background'])
    frame = mix('MIX', inputs['Avatar Mask'], bg, graded)
    _parent_new(before, f2)

    f3 = node_layout.make_frame(tree, '3. 暗角与镜头色散', (0.36, 0.26, 0.42))
    before = set(nodes)
    # 暗角模糊降 1/8 分辨率（模糊量降 64 倍，肉眼零差）并在 Vignette=0 时惰性短路
    matte = nodes.new('CompositorNodeEllipseMask')
    matte.width, matte.height = .99, .99
    matte_low = post.scale_relative_node(tree, matte.outputs[0], 0.125)
    falloff_low = post.blur_relative_node(tree, matte_low, 24.)
    falloff = post.scale_relative_node(tree, falloff_low, 8.0)
    dark = m('MULTIPLY', m('SUBTRACT', 1., falloff, True), inputs['Vignette'])
    vig_frame = mix('MULTIPLY', dark, frame, (.65, .65, .65, 1.))
    frame = post.switch_color_node(tree, m('GREATER_THAN', inputs['Vignette'], 1e-4), frame, vig_frame, label='关闭暗角时短路')

    # 镜头色散：Chromatic == 0 时通过 Switch 真惰性短路原帧，确保零糊化零开销并保留 Alpha
    dist = nodes.new('CompositorNodeLensdist')
    if 'Type' in dist.inputs:
        dist.inputs['Type'].default_value = 'Radial'
    dist.inputs['Distortion'].default_value = 0.0
    dist.inputs['Jitter'].default_value = False
    dist.inputs['Fit'].default_value = False
    links.new(frame, dist.inputs['Image'])
    links.new(m('MULTIPLY', inputs['Chromatic'], .025, clamp=True), dist.inputs['Dispersion'])
    chroma_on = m('GREATER_THAN', inputs['Chromatic'], 1e-4)
    frame = post.switch_color_node(tree, chroma_on, frame, dist.outputs['Image'], label='关闭色散时短路')
    _parent_new(before, f3)

    f4 = node_layout.make_frame(tree, '4. 局部锐化与前后对比', (0.42, 0.30, 0.22))
    before = set(nodes)
    blurred = post.blur_relative_node(tree, frame, .12)
    detail = mix('SUBTRACT', 1., frame, blurred)
    sharp_frame = mix('ADD', inputs['Sharpen'], frame, detail)
    frame = post.switch_color_node(tree, m('GREATER_THAN', inputs['Sharpen'], 1e-4), frame, sharp_frame, label='关闭锐化时短路')
    links.new(mix('MIX', inputs['Compare'], inputs['Original Image'], frame), output['Image'])
    _parent_new(before, f4)
    node_layout.layout_tree(tree, frame_order=[f1, f2, f3, f4], x_gap=110., y_pad=64.)
    return tree


def apply_preset(scene, name):
    from ..core.queries import scene_compositor_tree

    tree = scene_compositor_tree(scene)
    grade = tree.nodes.get(GROUP) if tree else None
    if grade is None:
        raise ValueError('当前场景没有新版后期组')
    values = PRESETS[name]
    for socket, value in zip(('Highlights', 'Midtones', 'Shadows', 'Compression',
                              'Background', 'Vignette', 'Sharpen'), values[:7]):
        grade.inputs[socket].default_value = value
    extras = PRESET_EXTRAS.get(name, {})
    if 'Chromatic' in grade.inputs:
        grade.inputs['Chromatic'].default_value = extras.get('Chromatic', 0.0)
    for socket, color in zip(COLOR_CONTROLS, TINTS[name]):
        grade.inputs[socket].default_value = color
    bloom_node = tree.nodes.get(post.BLOOM_GROUP)
    if bloom_node is not None and 'Intensity' in bloom_node.inputs:
        bloom_node.inputs['Intensity'].default_value = values[7]
    if bloom_node is not None and 'SoftGlow' in bloom_node.inputs:
        bloom_node.inputs['SoftGlow'].default_value = extras.get('SoftGlow', 1.0)
    lut_node = tree.nodes.get(post.LUT_GROUP)
    if lut_node is not None and 'Strength' in lut_node.inputs:
        lut_node.inputs['Strength'].default_value = values[8]
