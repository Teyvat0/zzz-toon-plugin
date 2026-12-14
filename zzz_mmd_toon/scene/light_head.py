# SPDX-License-Identifier: GPL-3.0-or-later
"""几何节点属性写入器：将主光/面部光方向、颜色与头部坐标系实时写入点属性。

`ZZZ_Toon_Core` 着色器直接读取这些属性，转动主光或头部动画时每帧实时跟随，无硬编码常量。
"""
import bpy
from ..core import node_layout

NAME = 'ZZZ_LightHead'
CHANNELS = ('color.r', 'color.g', 'color.b', 'energy')


def _store(tree, geometry, name, kind, value):
    node = tree.nodes.new('GeometryNodeStoreNamedAttribute')
    node.data_type, node.domain = kind, 'POINT'
    node.inputs['Name'].default_value = name
    tree.links.new(geometry, node.inputs['Geometry']); tree.links.new(value, node.inputs['Value'])
    return node.outputs['Geometry']


def _object(tree, ob):
    node = tree.nodes.new('GeometryNodeObjectInfo'); node.transform_space = 'ORIGINAL'
    node.inputs['Object'].default_value = ob
    return node


def build(owner, sun, head_center, head_forward, head_right):
    tree = bpy.data.node_groups.new(NAME, 'GeometryNodeTree')
    tree['zzz_owner'] = owner
    tree['zzz_role'] = 'light_head'
    if sun is not None:
        tree['zzz_main_light'] = sun
        tree['zzz_default_light'] = sun
    tree.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    N, L = tree.nodes, tree.links
    gin, gout = N.new('NodeGroupInput'), N.new('NodeGroupOutput')
    main_obj = _object(tree, sun); main_obj.name = 'MainSunObj'
    rot = N.new('FunctionNodeRotateVector'); rot.inputs['Vector'].default_value = (0., 0., 1.)
    L.new(main_obj.outputs['Rotation'], rot.inputs['Rotation'])
    unit = N.new('ShaderNodeVectorMath'); unit.operation = 'NORMALIZE'; L.new(rot.outputs[0], unit.inputs[0])
    face_obj = _object(tree, sun); face_obj.name = 'FaceSunObj'
    face_rot = N.new('FunctionNodeRotateVector'); face_rot.inputs['Vector'].default_value = (0., 0., 1.)
    L.new(face_obj.outputs['Rotation'], face_rot.inputs['Rotation'])
    face_unit = N.new('ShaderNodeVectorMath'); face_unit.operation = 'NORMALIZE'; L.new(face_rot.outputs[0], face_unit.inputs[0])
    rgb = N.new('FunctionNodeCombineColor'); rgb.name = 'Combine Color'
    energy = N.new('ShaderNodeValue'); energy.name = 'Value'
    mul = N.new('ShaderNodeMix'); mul.data_type = 'RGBA'; mul.blend_type = 'MULTIPLY'
    mul.inputs['Factor'].default_value = 1.
    L.new(rgb.outputs[0], mul.inputs['A']); L.new(energy.outputs[0], mul.inputs['B'])
    geo = gin.outputs['Geometry']
    geo = _store(tree, geo, 'LightDirectionWS', 'FLOAT_VECTOR', unit.outputs[0])
    geo = _store(tree, geo, 'FaceLightDirectionWS', 'FLOAT_VECTOR', face_unit.outputs[0])
    geo = _store(tree, geo, 'LightColor', 'FLOAT_COLOR', mul.outputs['Result'])
    for key, ob in (('HeadCenter', head_center), ('HeadForward', head_forward), ('HeadRight', head_right)):
        geo = _store(tree, geo, key, 'FLOAT_VECTOR', _object(tree, ob).outputs['Location'])
    L.new(geo, gout.inputs['Geometry'])
    for channel, path in zip(CHANNELS, ('nodes["Combine Color"].inputs[0].default_value',
                                        'nodes["Combine Color"].inputs[1].default_value',
                                        'nodes["Combine Color"].inputs[2].default_value',
                                        'nodes["Value"].outputs[0].default_value')):
        driver = tree.driver_add(path).driver
        driver.type = 'AVERAGE'
        var = driver.variables.new(); var.name, var.type = 'v', 'SINGLE_PROP'
        target = var.targets[0]
        target.id_type, target.id, target.data_path = 'LIGHT', sun.data, channel
    tree.use_fake_user = True
    node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)
    return tree
