"""逐面几何节点描边外壳：共享源材质并实时继承原生 Morph Alpha。

不额外拆分对象、不改源网格属性、不插入或替换材质槽；通过求值 FACE 属性区分本体与描边壳。
"""
import json
import bpy
from ..core import node_layout
from ..core.constants import (
    FBX_OUTLINE_WIDTH_MASK_ATTR,
    FBX_OUTLINE_ZOFFSET_MASK_ATTR,
    FBX_SMOOTH_NORMAL_LOCAL_ATTR,
)
from ..core.queries import gn_mod_input_data_path, gn_mod_set_input
from .toon_lib import G
from .toon_outline import WIDTH_K, WELD, SMALL_ISLAND, VIEW_PLANE_FACTOR, HAIR_Z_OFFSET
from . import viewport_preview

SHELL_ATTRIBUTE = 'ZZZ_OutlineShell'
OUTLINE_DIR_ATTRIBUTE = 'ZZZ_OutlineDir'
GLOBAL_SCALE_SOCKET = 'Global Scale'
OUTLINE_CONTROLS = {
    GLOBAL_SCALE_SOCKET: (1., .05, 5.),
    'Pixel Width': (0., 0., 24.),
    'Strict View Plane': (0., 0., 1.),
    'Part Width': (1., 0., 4.),
}
FBX_Z_OFFSET_SCALE = 0.0020


def _capture_rebuilt_smooth_normal(nodes, links, geometry, pos_out):
    """在翻面/焊缝之前按每面局部正交标架重建参考 FBX 平滑描边法线（随骨骼/Morph 实时变形）。"""
    foc = nodes.new('GeometryNodeFaceOfCorner')
    cof0 = nodes.new('GeometryNodeCornersOfFace')
    cof0.inputs['Sort Index'].default_value = 0
    links.new(foc.outputs['Face Index'], cof0.inputs['Face Index'])

    cof1 = nodes.new('GeometryNodeCornersOfFace')
    cof1.inputs['Sort Index'].default_value = 1
    links.new(foc.outputs['Face Index'], cof1.inputs['Face Index'])

    voc0 = nodes.new('GeometryNodeVertexOfCorner')
    links.new(cof0.outputs['Corner Index'], voc0.inputs['Corner Index'])
    voc1 = nodes.new('GeometryNodeVertexOfCorner')
    links.new(cof1.outputs['Corner Index'], voc1.inputs['Corner Index'])

    p0 = nodes.new('GeometryNodeFieldAtIndex')
    p0.domain = 'POINT'; p0.data_type = 'FLOAT_VECTOR'
    links.new(pos_out, p0.inputs['Value'])
    links.new(voc0.outputs['Vertex Index'], p0.inputs['Index'])

    p1 = nodes.new('GeometryNodeFieldAtIndex')
    p1.domain = 'POINT'; p1.data_type = 'FLOAT_VECTOR'
    links.new(pos_out, p1.inputs['Value'])
    links.new(voc1.outputs['Vertex Index'], p1.inputs['Index'])

    edge = nodes.new('ShaderNodeVectorMath'); edge.operation = 'SUBTRACT'
    links.new(p1.outputs['Value'], edge.inputs[0])
    links.new(p0.outputs['Value'], edge.inputs[1])
    e1_raw = nodes.new('ShaderNodeVectorMath'); e1_raw.operation = 'NORMALIZE'
    links.new(edge.outputs['Vector'], e1_raw.inputs[0])

    n_in = nodes.new('GeometryNodeInputNormal')
    nf = nodes.new('GeometryNodeFieldAtIndex')
    nf.domain = 'FACE'; nf.data_type = 'FLOAT_VECTOR'
    links.new(n_in.outputs['True Normal'], nf.inputs['Value'])
    links.new(foc.outputs['Face Index'], nf.inputs['Index'])

    e2_raw = nodes.new('ShaderNodeVectorMath'); e2_raw.operation = 'CROSS_PRODUCT'
    links.new(nf.outputs['Value'], e2_raw.inputs[0])
    links.new(e1_raw.outputs['Vector'], e2_raw.inputs[1])
    e2 = nodes.new('ShaderNodeVectorMath'); e2.operation = 'NORMALIZE'
    links.new(e2_raw.outputs['Vector'], e2.inputs[0])

    e1 = nodes.new('ShaderNodeVectorMath'); e1.operation = 'CROSS_PRODUCT'
    links.new(e2.outputs['Vector'], e1.inputs[0])
    links.new(nf.outputs['Value'], e1.inputs[1])

    loc_attr = nodes.new('GeometryNodeInputNamedAttribute')
    loc_attr.data_type = 'FLOAT_VECTOR'
    loc_attr.inputs['Name'].default_value = FBX_SMOOTH_NORMAL_LOCAL_ATTR
    sep = nodes.new('ShaderNodeSeparateXYZ')
    links.new(loc_attr.outputs['Attribute'], sep.inputs['Vector'])

    t1 = nodes.new('ShaderNodeVectorMath'); t1.operation = 'SCALE'
    links.new(e1.outputs['Vector'], t1.inputs[0]); links.new(sep.outputs['X'], t1.inputs['Scale'])
    t2 = nodes.new('ShaderNodeVectorMath'); t2.operation = 'SCALE'
    links.new(e2.outputs['Vector'], t2.inputs[0]); links.new(sep.outputs['Y'], t2.inputs['Scale'])
    t3 = nodes.new('ShaderNodeVectorMath'); t3.operation = 'SCALE'
    links.new(nf.outputs['Value'], t3.inputs[0]); links.new(sep.outputs['Z'], t3.inputs['Scale'])

    s12 = nodes.new('ShaderNodeVectorMath'); s12.operation = 'ADD'
    links.new(t1.outputs['Vector'], s12.inputs[0]); links.new(t2.outputs['Vector'], s12.inputs[1])
    s123 = nodes.new('ShaderNodeVectorMath'); s123.operation = 'ADD'
    links.new(s12.outputs['Vector'], s123.inputs[0]); links.new(t3.outputs['Vector'], s123.inputs[1])
    n_reb = nodes.new('ShaderNodeVectorMath'); n_reb.operation = 'NORMALIZE'
    links.new(s123.outputs['Vector'], n_reb.inputs[0])

    cap = nodes.new('GeometryNodeCaptureAttribute')
    cap.domain = 'CORNER'
    cap.capture_items.new('VECTOR', 'ref_smooth_n')
    links.new(geometry, cap.inputs['Geometry'])
    links.new(n_reb.outputs['Vector'], cap.inputs['ref_smooth_n'])
    return cap.outputs['Geometry'], cap.outputs['ref_smooth_n']


def _drive(ob, mod, tree, scene):
    """Frame Scale = sensor_width / lens (long frame side per unit distance), live from the camera."""
    ident = next(s.identifier for s in tree.interface.items_tree
                 if getattr(s, 'in_out', '') == 'INPUT' and s.name == 'Frame Scale')
    gn_mod_set_input(mod, ident, 0.72)
    scale_ident = next((s.identifier for s in tree.interface.items_tree
                        if getattr(s, 'in_out', '') == 'INPUT' and s.name == GLOBAL_SCALE_SOCKET), None)
    if scale_ident is not None:
        gn_mod_set_input(mod, scale_ident, 1.0)
    driver = ob.driver_add(gn_mod_input_data_path(mod, ident)).driver
    driver.type, driver.expression = 'SCRIPTED', 's / l'
    for name, path in (('s', 'sensor_width'), ('l', 'lens')):
        var = driver.variables.new()
        var.name, var.type = name, 'SINGLE_PROP'
        var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = 'SCENE', scene, 'camera.data.' + path

    # Camera pixel dimensions are explicit driver inputs, so resolution changes
    # and animated lens values are evaluated with the shell on every frame.
    for socket, expression, variables in (
        ('Pixel Frame', '100 * (h / l if f == 2 else s / l) / max(p * (y if f == 2 or (f == 0 and y*b > x*a) else x), 1)',
         (('h', 'CAMERA', 'sensor_height'), ('s', 'CAMERA', 'sensor_width'), ('l', 'CAMERA', 'lens'),
          ('f', 'CAMERA', 'sensor_fit'), ('x', 'SCENE', 'render.resolution_x'),
          ('y', 'SCENE', 'render.resolution_y'), ('p', 'SCENE', 'render.resolution_percentage'),
          ('a', 'SCENE', 'render.pixel_aspect_x'), ('b', 'SCENE', 'render.pixel_aspect_y'))),
        ('Ortho Pixels', '100 * o / max(p * (y if f == 2 or (f == 0 and y*b > x*a) else x), 1)',
         (('o', 'CAMERA', 'ortho_scale'), ('f', 'CAMERA', 'sensor_fit'), ('x', 'SCENE', 'render.resolution_x'),
          ('y', 'SCENE', 'render.resolution_y'), ('p', 'SCENE', 'render.resolution_percentage'),
          ('a', 'SCENE', 'render.pixel_aspect_x'), ('b', 'SCENE', 'render.pixel_aspect_y'))),
        ('Orthographic', 't == 1', (('t', 'CAMERA', 'type'),)),
        ('Ortho Size', 'o', (('o', 'CAMERA', 'ortho_scale'),)),
    ):
        identifier = next(item.identifier for item in tree.interface.items_tree
                          if getattr(item, 'in_out', '') == 'INPUT' and item.name == socket)
        gn_mod_set_input(mod, identifier, 0.)
        curve = ob.driver_add(gn_mod_input_data_path(mod, identifier)).driver
        curve.type, curve.expression = 'SCRIPTED', expression
        for name, kind, path in variables:
            variable = curve.variables.new()
            variable.name, variable.type = name, 'SINGLE_PROP'
            target = variable.targets[0]
            target.id_type, target.id = 'SCENE', scene
            target.data_path = 'camera.data.' + path if kind == 'CAMERA' else path


def _small_islands(nodes, links, frame):
    """Face field: True on faces of a connected piece whose total area is below (SMALL_ISLAND x frame)^2."""
    island = nodes.new('GeometryNodeInputMeshIsland')
    area = nodes.new('GeometryNodeInputMeshFaceArea')
    acc = nodes.new('GeometryNodeAccumulateField'); acc.data_type = 'FLOAT'; acc.domain = 'FACE'
    links.new(area.outputs['Area'], acc.inputs['Value'])
    links.new(island.outputs['Island Index'], acc.inputs['Group Index'])
    side = nodes.new('ShaderNodeMath'); side.operation = 'MULTIPLY'
    links.new(frame, side.inputs[0]); side.inputs[1].default_value = SMALL_ISLAND
    limit = nodes.new('ShaderNodeMath'); limit.operation = 'POWER'
    links.new(side.outputs[0], limit.inputs[0]); limit.inputs[1].default_value = 2.
    small = nodes.new('ShaderNodeMath'); small.operation = 'LESS_THAN'
    links.new(acc.outputs['Total'], small.inputs[0]); links.new(limit.outputs[0], small.inputs[1])
    return small.outputs[0]


def _frame(tree, label, color):
    """创建带统一配色的中文 NodeFrame 分区框（不改动任何计算逻辑）。"""
    fr = tree.nodes.new('NodeFrame')
    fr.label = label
    fr.location = (0.0, 0.0)
    fr.shrink = True
    fr.use_custom_color = True
    fr.color = color
    return fr


def attach(ob, slot_specs, light_group, owner, camera=None, *, scene=None):
    tree = bpy.data.node_groups.new('ZZZ_PerFace_' + ob.name, 'GeometryNodeTree')
    tree['zzz_owner'] = owner
    tree['zzz_outline_policy'] = 'per original face material index; same material/live Morph alpha'
    tree.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name='Frame Scale', in_out='INPUT', socket_type='NodeSocketFloat').default_value = .72
    tree['zzz_editable_inputs'] = json.dumps({
        name: {'type': 'FLOAT', 'min': lo, 'max': hi} for name, (_, lo, hi) in OUTLINE_CONTROLS.items()
    }, sort_keys=True)
    for name, (default, lo, hi) in OUTLINE_CONTROLS.items():
        socket = tree.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketFloat')
        socket.default_value, socket.min_value, socket.max_value = default, lo, hi
    for name in ('Pixel Frame', 'Ortho Pixels', 'Orthographic', 'Ortho Size'):
        tree.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketFloat')
    nodes, links = tree.nodes, tree.links
    src = nodes.new('NodeGroupInput'); out = nodes.new('NodeGroupOutput')
    base = nodes.new('GeometryNodeGroup'); base.node_tree = light_group   # writes light / head attributes
    links.new(src.outputs['Geometry'], base.inputs['Geometry'])

    def mark(geometry, value):
        store = nodes.new('GeometryNodeStoreNamedAttribute')
        store.data_type = 'BOOLEAN'; store.domain = 'FACE'
        store.inputs['Name'].default_value = SHELL_ATTRIBUTE
        store.inputs['Value'].default_value = bool(value)
        links.new(geometry, store.inputs['Geometry'])
        return store.outputs['Geometry']

    original = mark(base.outputs['Geometry'], False)
    join = nodes.new('GeometryNodeJoinGeometry'); links.new(original, join.inputs['Geometry'])
    material_index = nodes.new('GeometryNodeInputMaterialIndex')
    pos = nodes.new('GeometryNodeInputPosition')
    cam_obj = camera or getattr(bpy.context.scene, 'camera', None)
    if scene is not None:
        target_scene = scene
    elif cam_obj is not None and getattr(cam_obj, 'data', None) is not None:
        target_scene = next((s for s in cam_obj.users_scene if s.get('zzz_owner') == owner), bpy.context.scene)
    else:
        target_scene = None
    camera_node = nodes.new('GeometryNodeObjectInfo'); camera_node.transform_space = 'RELATIVE'
    if cam_obj is not None:
        if hasattr(bpy.types, 'GeometryNodeInputActiveCamera'):
            active = nodes.new('GeometryNodeInputActiveCamera')
            links.new(active.outputs['Active Camera'], camera_node.inputs['Object'])
        else:
            camera_node.inputs['Object'].default_value = cam_obj
    distance = nodes.new('ShaderNodeVectorMath'); distance.operation = 'DISTANCE'
    links.new(pos.outputs['Position'], distance.inputs[0]); links.new(camera_node.outputs['Location'], distance.inputs[1])
    frame = nodes.new('ShaderNodeMath'); frame.operation = 'MULTIPLY'   # world size of the whole frame at this vertex
    links.new(distance.outputs['Value'], frame.inputs[0]); links.new(src.outputs['Frame Scale'], frame.inputs[1])
    scaled_frame = nodes.new('ShaderNodeMath'); scaled_frame.operation = 'MULTIPLY'
    links.new(frame.outputs[0], scaled_frame.inputs[0]); links.new(src.outputs[GLOBAL_SCALE_SOCKET], scaled_frame.inputs[1])
    cam_fwd_out = None
    view_ray_out = None
    if cam_obj is not None and hasattr(bpy.types, 'FunctionNodeRotateVector'):
        rot_fwd = nodes.new('FunctionNodeRotateVector')
        rot_fwd.inputs['Vector'].default_value = (0.0, 0.0, -1.0)
        links.new(camera_node.outputs['Rotation'], rot_fwd.inputs['Rotation'])
        cam_fwd_out = rot_fwd.outputs['Vector']
    if cam_obj is not None:
        v_delta = nodes.new('ShaderNodeVectorMath'); v_delta.operation = 'SUBTRACT'
        links.new(pos.outputs['Position'], v_delta.inputs[0])
        links.new(camera_node.outputs['Location'], v_delta.inputs[1])
        v_unit = nodes.new('ShaderNodeVectorMath'); v_unit.operation = 'NORMALIZE'
        links.new(v_delta.outputs['Vector'], v_unit.inputs[0])
        view_ray_out = v_unit.outputs['Vector']
    g = G(tree)
    settings = src.outputs
    ratio_frame = g.mix(settings['Orthographic'], frame.outputs[0], settings['Ortho Size'], kind='FLOAT')
    links.new(ratio_frame, scaled_frame.inputs[0])
    pixel_on = g.math('GREATER_THAN', settings['Pixel Width'], 0.)
    per_pixel = None
    if cam_fwd_out is not None:
        to_vertex = g.vmath('SUBTRACT', pos.outputs[0], camera_node.outputs['Location']).outputs[0]
        depth = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', to_vertex, cam_fwd_out).outputs['Value'], 1e-5)
        per_pixel = g.mix(settings['Orthographic'], g.math('MULTIPLY', depth, settings['Pixel Frame']),
                          settings['Ortho Pixels'], kind='FLOAT')
    attrs = getattr(getattr(ob, 'data', None), 'attributes', None)
    has_ref_smooth = bool(attrs is not None and attrs.get(FBX_SMOOTH_NORMAL_LOCAL_ATTR) is not None)
    has_width_mask = bool(attrs is not None and attrs.get(FBX_OUTLINE_WIDTH_MASK_ATTR) is not None)
    has_zoff_mask = bool(attrs is not None and attrs.get(FBX_OUTLINE_ZOFFSET_MASK_ATTR) is not None)

    has_active_slots = any(spec['enabled'] and spec['width'] > 0 for spec in slot_specs.values())
    fast_bypass_out = None
    if (has_active_slots
            and target_scene is not None
            and hasattr(bpy.types, 'GeometryNodeIsViewport')
            and hasattr(bpy.types, 'GeometryNodeSwitch')):
        playing_out = viewport_preview.driven_toggle(tree, target_scene, ('fast_preview', 'preview_playing'))
        is_vp = g.n('GeometryNodeIsViewport', label='仅视口求值').outputs[0]
        fast_bypass_out = g.math('GREATER_THAN', g.math('MULTIPLY', is_vp, playing_out), 0.5)

    fr_common = _frame(tree, '1. 光照属性与相机画幅缩放', (0.18, 0.24, 0.34))
    frame_order = [fr_common]
    for node in nodes:
        if node.bl_idname != 'NodeFrame' and node not in (out, join):
            node.parent = fr_common

    slot_colors = ((0.20, 0.26, 0.28), (0.26, 0.22, 0.30), (0.24, 0.26, 0.20), (0.28, 0.22, 0.24))
    emitted = []
    for slot, spec in sorted(slot_specs.items()):
        # Generate shells even when initial native alpha is zero: a later native
        # MaterialMorph can reveal the surface, and its outline must then exist.
        if not spec['enabled'] or spec['width'] <= 0:
            continue
        slot_before = set(nodes)
        is_single_slot = (len(getattr(getattr(ob, 'data', None), 'materials', ())) == 1 and int(slot) == 0)
        if is_single_slot:
            # 单材质槽分部跳过整网材质索引筛选拷贝，100% 数学等价
            shell_geo = original
        else:
            choose = nodes.new('FunctionNodeCompare'); choose.data_type = 'INT'; choose.operation = 'EQUAL'
            in_a = next((s for s in choose.inputs if s.name == 'A' and s.enabled), choose.inputs[0])
            in_b = next((s for s in choose.inputs if s.name == 'B' and s.enabled), choose.inputs[1])
            links.new(material_index.outputs['Material Index'], in_a); in_b.default_value = int(slot)
            separate = nodes.new('GeometryNodeSeparateGeometry'); separate.domain = 'FACE'
            links.new(original, separate.inputs['Geometry']); links.new(choose.outputs['Result'], separate.inputs['Selection'])
            shell_geo = separate.outputs['Selection']
        ref_n_out = None
        if has_ref_smooth:
            shell_geo, ref_n_out = _capture_rebuilt_smooth_normal(nodes, links, shell_geo, pos.outputs['Position'])
        # 在合并焊缝与删面之前捕获形变后平滑顶点法线，剔除反转内衬错面（不碰源网格）
        cap_smooth = nodes.new('GeometryNodeCaptureAttribute')
        cap_smooth.domain = 'POINT'
        cap_smooth.capture_items.new('VECTOR', 'pre_weld_normal')
        n_pre = nodes.new('GeometryNodeInputNormal')
        links.new(shell_geo, cap_smooth.inputs['Geometry'])
        links.new(n_pre.outputs['Normal'], cap_smooth.inputs['pre_weld_normal'])
        shell_geo = cap_smooth.outputs['Geometry']
        true_n_pre = nodes.new('GeometryNodeInputNormal')
        n_dot_true = nodes.new('ShaderNodeVectorMath'); n_dot_true.operation = 'DOT_PRODUCT'
        links.new(cap_smooth.outputs['pre_weld_normal'], n_dot_true.inputs[0])
        links.new(true_n_pre.outputs['True Normal'], n_dot_true.inputs[1])
        inverted_face = nodes.new('ShaderNodeMath'); inverted_face.operation = 'LESS_THAN'
        inverted_face.inputs[1].default_value = -0.15
        links.new(n_dot_true.outputs['Value'], inverted_face.inputs[0])
        weld = nodes.new('GeometryNodeMergeByDistance'); weld.inputs['Distance'].default_value = WELD
        links.new(shell_geo, weld.inputs['Geometry'])
        smooth_shell = nodes.new('GeometryNodeSetShadeSmooth')
        smooth_shell.inputs['Shade Smooth'].default_value = True
        links.new(weld.outputs['Geometry'], smooth_shell.inputs[0])
        drop_sel = nodes.new('ShaderNodeMath'); drop_sel.operation = 'MAXIMUM'
        links.new(_small_islands(nodes, links, ratio_frame), drop_sel.inputs[0])
        links.new(inverted_face.outputs[0], drop_sel.inputs[1])
        drop = nodes.new('GeometryNodeDeleteGeometry'); drop.domain = 'FACE'; drop.mode = 'ALL'
        links.new(smooth_shell.outputs[0], drop.inputs['Geometry'])
        links.new(drop_sel.outputs[0], drop.inputs['Selection'])
        flip = nodes.new('GeometryNodeFlipFaces')
        if fast_bypass_out is not None:
            # 视口快速播放时跳过逐帧焊缝与碎面剔除，静止帧与 F12 渲染仍走完整焊接路径
            fast_smooth = nodes.new('GeometryNodeSetShadeSmooth')
            fast_smooth.inputs['Shade Smooth'].default_value = True
            links.new(shell_geo, fast_smooth.inputs[0])
            bypass_sw = nodes.new('GeometryNodeSwitch')
            bypass_sw.input_type = 'GEOMETRY'
            bypass_sw.label = '播放跳过焊缝'
            links.new(fast_bypass_out, bypass_sw.inputs['Switch'])
            links.new(drop.outputs['Geometry'], bypass_sw.inputs['False'])
            links.new(fast_smooth.outputs[0], bypass_sw.inputs['True'])
            links.new(bypass_sw.outputs['Output'], flip.inputs['Mesh'])
        else:
            links.new(drop.outputs['Geometry'], flip.inputs['Mesh'])
        normal = nodes.new('GeometryNodeInputNormal')
        extrude_dir = normal.outputs['Normal']
        if ref_n_out is not None:
            # 翻转后的几何法线指向内部（随后乘 -width 向外推挤），故对重建的参考外法线取反保持符号一致
            ref_neg = nodes.new('ShaderNodeVectorMath'); ref_neg.operation = 'SCALE'
            links.new(ref_n_out, ref_neg.inputs[0]); ref_neg.inputs['Scale'].default_value = -1.0
            ref_len = nodes.new('ShaderNodeVectorMath'); ref_len.operation = 'LENGTH'
            links.new(ref_neg.outputs['Vector'], ref_len.inputs[0])
            ref_ok = nodes.new('ShaderNodeMath'); ref_ok.operation = 'GREATER_THAN'
            links.new(ref_len.outputs['Value'], ref_ok.inputs[0]); ref_ok.inputs[1].default_value = 1e-4
            ref_u = nodes.new('ShaderNodeVectorMath'); ref_u.operation = 'NORMALIZE'
            links.new(ref_neg.outputs['Vector'], ref_u.inputs[0])
            ref_mix = nodes.new('ShaderNodeMix'); ref_mix.data_type = 'VECTOR'; ref_mix.clamp_factor = True
            links.new(ref_ok.outputs[0], ref_mix.inputs[0])
            links.new(extrude_dir, ref_mix.inputs[4])
            links.new(ref_u.outputs['Vector'], ref_mix.inputs[5])
            extrude_dir = ref_mix.outputs[1]
        if cam_fwd_out is not None and VIEW_PLANE_FACTOR > 0.0:
            # 将挤出法线向相机视平面压平（带零向量退化保护），保证斜角轮廓宽度更均匀
            ndf = nodes.new('ShaderNodeVectorMath'); ndf.operation = 'DOT_PRODUCT'
            links.new(extrude_dir, ndf.inputs[0]); links.new(cam_fwd_out, ndf.inputs[1])
            proj = nodes.new('ShaderNodeVectorMath'); proj.operation = 'SCALE'
            links.new(cam_fwd_out, proj.inputs[0]); links.new(ndf.outputs['Value'], proj.inputs['Scale'])
            n_flat = nodes.new('ShaderNodeVectorMath'); n_flat.operation = 'SUBTRACT'
            links.new(extrude_dir, n_flat.inputs[0]); links.new(proj.outputs['Vector'], n_flat.inputs[1])
            n_len = nodes.new('ShaderNodeVectorMath'); n_len.operation = 'LENGTH'
            links.new(n_flat.outputs['Vector'], n_len.inputs[0])
            n_ok = nodes.new('ShaderNodeMath'); n_ok.operation = 'GREATER_THAN'
            links.new(n_len.outputs['Value'], n_ok.inputs[0]); n_ok.inputs[1].default_value = 1e-4
            vp_w = nodes.new('ShaderNodeMath'); vp_w.operation = 'MULTIPLY'
            links.new(n_ok.outputs[0], vp_w.inputs[0])
            strict = g.math('MAXIMUM', settings['Strict View Plane'], pixel_on)
            links.new(g.mix(strict, float(VIEW_PLANE_FACTOR), 1., kind='FLOAT'), vp_w.inputs[1])
            n_flat_u = nodes.new('ShaderNodeVectorMath'); n_flat_u.operation = 'NORMALIZE'
            links.new(n_flat.outputs['Vector'], n_flat_u.inputs[0])
            n_mix = nodes.new('ShaderNodeMix'); n_mix.data_type = 'VECTOR'; n_mix.clamp_factor = True
            links.new(vp_w.outputs[0], n_mix.inputs[0])
            links.new(extrude_dir, n_mix.inputs[4])
            links.new(n_flat_u.outputs['Vector'], n_mix.inputs[5])
            n_out = nodes.new('ShaderNodeVectorMath'); n_out.operation = 'NORMALIZE'
            links.new(n_mix.outputs[1], n_out.inputs[0])
            extrude_dir = n_out.outputs['Vector']
        width = nodes.new('ShaderNodeMath'); width.operation = 'MULTIPLY'
        links.new(scaled_frame.outputs[0], width.inputs[0]); width.inputs[1].default_value = -float(spec['width']) * WIDTH_K
        width_out = width.outputs[0]
        if per_pixel is not None:
            pixels = g.math('MULTIPLY', -1., g.math('MULTIPLY', settings['Pixel Width'], per_pixel))
            width_out = g.mix(pixel_on, width_out, pixels, kind='FLOAT')
        width_out = g.math('MULTIPLY', width_out, settings['Part Width'])
        if has_width_mask:
            w_attr = nodes.new('GeometryNodeInputNamedAttribute')
            w_attr.data_type = 'FLOAT'
            w_attr.inputs['Name'].default_value = FBX_OUTLINE_WIDTH_MASK_ATTR
            w_mul = nodes.new('ShaderNodeMath'); w_mul.operation = 'MULTIPLY'
            links.new(width_out, w_mul.inputs[0]); links.new(w_attr.outputs['Attribute'], w_mul.inputs[1])
            width_out = w_mul.outputs[0]
        offset = nodes.new('ShaderNodeVectorMath'); offset.operation = 'SCALE'
        links.new(extrude_dir, offset.inputs[0]); links.new(width_out, offset.inputs['Scale'])
        final_offset = offset.outputs['Vector']
        z_off = float(spec.get('z_offset', HAIR_Z_OFFSET if spec.get('role') == 'hair' else 0.0))
        if view_ray_out is not None and (z_off > 0.0 or has_zoff_mask):
            # 头发描边壳与参考 FBX 逐顶点深度偏移沿视线方向微后推，减少穿插黑糊
            if has_zoff_mask:
                z_attr = nodes.new('GeometryNodeInputNamedAttribute')
                z_attr.data_type = 'FLOAT'
                z_attr.inputs['Name'].default_value = FBX_OUTLINE_ZOFFSET_MASK_ATTR
                z_total = nodes.new('ShaderNodeMath'); z_total.operation = 'MULTIPLY_ADD'
                links.new(z_attr.outputs['Attribute'], z_total.inputs[0])
                z_total.inputs[1].default_value = FBX_Z_OFFSET_SCALE
                z_total.inputs[2].default_value = z_off
                z_mag = nodes.new('ShaderNodeMath'); z_mag.operation = 'MULTIPLY'
                links.new(scaled_frame.outputs[0], z_mag.inputs[0]); links.new(z_total.outputs[0], z_mag.inputs[1])
            else:
                z_mag = nodes.new('ShaderNodeMath'); z_mag.operation = 'MULTIPLY'
                links.new(scaled_frame.outputs[0], z_mag.inputs[0]); z_mag.inputs[1].default_value = z_off
            z_push = nodes.new('ShaderNodeVectorMath'); z_push.operation = 'SCALE'
            links.new(view_ray_out, z_push.inputs[0]); links.new(z_mag.outputs[0], z_push.inputs['Scale'])
            add_off = nodes.new('ShaderNodeVectorMath'); add_off.operation = 'ADD'
            links.new(final_offset, add_off.inputs[0]); links.new(z_push.outputs['Vector'], add_off.inputs[1])
            final_offset = add_off.outputs['Vector']
        # 将局部外扩方向写入求值期描边壳顶点属性（不改源网格），供着色器做发片穿插渐隐
        out_dir_neg = nodes.new('ShaderNodeVectorMath'); out_dir_neg.operation = 'SCALE'
        out_dir_neg.inputs['Scale'].default_value = -1.0
        links.new(extrude_dir, out_dir_neg.inputs[0])
        out_dir_u = nodes.new('ShaderNodeVectorMath'); out_dir_u.operation = 'NORMALIZE'
        links.new(out_dir_neg.outputs['Vector'], out_dir_u.inputs[0])
        store_dir = nodes.new('GeometryNodeStoreNamedAttribute')
        store_dir.data_type = 'FLOAT_VECTOR'; store_dir.domain = 'POINT'
        store_dir.inputs['Name'].default_value = OUTLINE_DIR_ATTRIBUTE
        links.new(flip.outputs['Mesh'], store_dir.inputs['Geometry'])
        links.new(out_dir_u.outputs['Vector'], store_dir.inputs['Value'])
        setpos = nodes.new('GeometryNodeSetPosition')
        links.new(store_dir.outputs['Geometry'], setpos.inputs['Geometry']); links.new(final_offset, setpos.inputs['Offset'])
        # Retain the selected faces' ORIGINAL material index and SAME material ID.
        links.new(mark(setpos.outputs['Geometry'], True), join.inputs['Geometry'])
        fr_slot = _frame(
            tree,
            f'描边壳 · 槽 {int(slot)}（含播放快切）',
            slot_colors[len(emitted) % len(slot_colors)],
        )
        for node in nodes:
            if node not in slot_before and node.bl_idname != 'NodeFrame':
                node.parent = fr_slot
        frame_order.append(fr_slot)
        emitted.append({'slot': int(slot), 'material': spec['material'].name,
                        'width': float(spec['width']), 'role': spec['role'], 'live_alpha': True})
    links.new(join.outputs['Geometry'], out.inputs['Geometry'])
    src.label = '网格与相机缩放输入'
    out.label = '本体 + 描边壳输出'
    base.label = '写入灯光与头部坐标系属性'
    join.label = '合并本体与描边外壳'
    camera_node.label = '读取当前相机变换'
    node_layout.layout_tree(tree, frame_order=frame_order, x_gap=110.0, y_pad=64.0)
    mod = ob.modifiers.new('仿ZZZ渲染_逐面描边与灯光', 'NODES'); mod.node_group = tree
    if cam_obj is not None and getattr(cam_obj, 'data', None) is not None and target_scene is not None:
        _drive(ob, mod, tree, target_scene)
    ob['zzz_outline'] = bool(emitted)
    return {'source_mesh_unchanged': True, 'source_material_slots_unchanged': True,
            'shell_attribute': SHELL_ATTRIBUTE, 'slots': emitted,
            'limit': 'width is a fixed fraction of the frame (camera distance and focal length compensated); hull welded at 1e-5'}


def sync_scene_camera(scene):
    """将当前活动相机同步到场景内所有仿ZZZ描边几何节点，并重绑场景驱动器、纠偏异常全 1 ZOffsetMask。"""
    import numpy as np

    if scene is None or getattr(scene, 'camera', None) is None:
        raise ValueError('当前场景没有活动相机，请先选择或创建一台相机')
    cam = scene.camera
    has_active_node = hasattr(bpy.types, 'GeometryNodeInputActiveCamera')
    synced = 0
    drivers_rebound = 0
    zoffset_fixed = 0

    for ob in scene.objects:
        if getattr(ob, 'type', None) != 'MESH':
            continue
        outline_mods = [
            mod for mod in getattr(ob, 'modifiers', ())
            if getattr(mod, 'type', None) == 'NODES'
            and getattr(mod, 'node_group', None) is not None
            and (
                bool(mod.node_group.get('zzz_outline_policy'))
                or '仿ZZZ渲染_逐面描边' in getattr(mod, 'name', '')
            )
        ]
        if not outline_mods:
            continue

        mod_names = set()
        for mod in outline_mods:
            mod_names.add(mod.name)
            tree = mod.node_group
            nodes, links = tree.nodes, tree.links
            cam_nodes = [
                n for n in nodes
                if n.bl_idname == 'GeometryNodeObjectInfo'
                and (
                    n.label == '读取当前相机变换'
                    or (not n.label and any(l.to_node.bl_idname in ('ShaderNodeVectorMath', 'FunctionNodeRotateVector')
                                            for o in n.outputs for l in o.links))
                )
            ]
            for cn in cam_nodes:
                sock = cn.inputs.get('Object')
                if sock is None:
                    continue
                if has_active_node:
                    already = any(l.from_node.bl_idname == 'GeometryNodeInputActiveCamera' for l in sock.links)
                    if not already:
                        active_node = next((n for n in nodes if n.bl_idname == 'GeometryNodeInputActiveCamera'), None)
                        if active_node is None:
                            active_node = nodes.new('GeometryNodeInputActiveCamera')
                            active_node.location = (float(cn.location.x) - 220.0, float(cn.location.y))
                        for link in list(sock.links):
                            links.remove(link)
                        links.new(active_node.outputs['Active Camera'], sock)
                else:
                    for link in list(sock.links):
                        links.remove(link)
                    sock.default_value = cam
            tree.update_tag()

        anim = getattr(ob, 'animation_data', None)
        for fcurve in (anim.drivers if anim else ()):
            dp = getattr(fcurve, 'data_path', '')
            if not any(f'modifiers["{nm}"]' in dp for nm in mod_names):
                continue
            changed = False
            for var in fcurve.driver.variables:
                for target in var.targets:
                    if target.id_type == 'SCENE' and target.id != scene:
                        target.id = scene
                        changed = True
            if changed:
                drivers_rebound += 1

        # 纠偏全 1 退化 ZOffsetMask（未归零的默认全白顶点色 G 通道会把整套描边向后推没）
        mesh = getattr(ob, 'data', None)
        z_attr = mesh.attributes.get(FBX_OUTLINE_ZOFFSET_MASK_ATTR) if mesh and getattr(mesh, 'attributes', None) else None
        if z_attr is not None and z_attr.data_type == 'FLOAT' and len(z_attr.data) > 0:
            buf = np.empty(len(z_attr.data), dtype=np.float32)
            z_attr.data.foreach_get('value', buf)
            if np.isfinite(buf).all() and float(buf.min()) > 0.95:
                z_attr.data.foreach_set('value', np.zeros(len(buf), dtype=np.float32))
                mesh.update()
                zoffset_fixed += 1

        ob.update_tag()
        synced += 1

    return {
        'camera': cam.name,
        'synced_objects': synced,
        'drivers_rebound': drivers_rebound,
        'zoffset_fixed': zoffset_fixed,
    }
