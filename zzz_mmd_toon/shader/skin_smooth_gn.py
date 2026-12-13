# SPDX-License-Identifier: GPL-3.0-or-later
"""近景皮肤轮廓平滑（Phong Tessellation 几何节点修改器）。

仅在皮肤区域执行 1 级细分与切平面圆弧投影，并将细分前捕获的原始自定义法线
写回 CORNER 域，确保 85mm 特写下肩部/手臂/腿部剪影圆润、同时明暗交界线无锯齿、
衣服硬边不收缩变形。默认关闭（Enable=0），关闭时 Switch 短路直通原网格，零开销。
"""
import json
import bpy
from . import viewport_preview

from ..core.queries import gn_mod_get_input, gn_mod_has_input, gn_mod_set_input

MODIFIER_NAME = '仿ZZZ渲染_皮肤剪影平滑'
ENABLE_SOCKET = 'Enable'
STRENGTH_SOCKET = 'Strength'
DEFAULT_STRENGTH = 0.65
WELD_DISTANCE = 1e-5


def _place(node, x, y, *, label=None, parent=None):
    node.location = (float(x), float(y))
    if label:
        node.label = label
    if parent is not None:
        node.parent = parent
    return node


def _frame(nodes, label, color=(0.14, 0.21, 0.24)):
    fr = nodes.new('NodeFrame')
    fr.label = label
    fr.use_custom_color = True
    fr.color = color
    return fr


def _build_skin_mask(nodes, links, skin_image, skin_id, uv_name, fr):
    """生成皮肤权重场（0..1）：有 _OtherDataTex 时按 SkinMatId 精确圈区，否则整块为 1。"""
    if skin_image is None or skin_id is None or not (0 <= int(skin_id) <= 4):
        val = _place(nodes.new('ShaderNodeValue'), -900, -260, label='纯皮肤权重 1.0', parent=fr)
        val.outputs[0].default_value = 1.0
        return val.outputs[0]

    uv_attr = _place(
        nodes.new('GeometryNodeInputNamedAttribute'), -1280, -260,
        label='读取 UV 坐标', parent=fr,
    )
    uv_attr.data_type = 'FLOAT_VECTOR'
    uv_attr.inputs['Name'].default_value = uv_name or 'UVMap'

    tex = _place(
        nodes.new('GeometryNodeImageTexture'), -1040, -260,
        label='采样材质 ID 图 (_M)', parent=fr,
    )
    tex.interpolation = 'Closest'
    tex.extension = 'REPEAT'
    tex.inputs['Image'].default_value = skin_image
    links.new(uv_attr.outputs['Attribute'], tex.inputs['Vector'])

    sep = _place(
        nodes.new('FunctionNodeSeparateColor'), -780, -260,
        label='提取 ID 通道 (R)', parent=fr,
    )
    links.new(tex.outputs['Color'], sep.inputs['Color'])

    mul5 = _place(nodes.new('ShaderNodeMath'), -580, -260, label='ID × 5', parent=fr)
    mul5.operation = 'MULTIPLY'
    links.new(sep.outputs['Red'], mul5.inputs[0])
    mul5.inputs[1].default_value = 5.0

    flr = _place(nodes.new('ShaderNodeMath'), -400, -260, label='分段取整', parent=fr)
    flr.operation = 'FLOOR'
    links.new(mul5.outputs[0], flr.inputs[0])

    lo = _place(nodes.new('ShaderNodeMath'), -220, -260, label='下限 0', parent=fr)
    lo.operation = 'MAXIMUM'
    links.new(flr.outputs[0], lo.inputs[0])
    lo.inputs[1].default_value = 0.0

    hi = _place(nodes.new('ShaderNodeMath'), -40, -260, label='上限 4', parent=fr)
    hi.operation = 'MINIMUM'
    links.new(lo.outputs[0], hi.inputs[0])
    hi.inputs[1].default_value = 4.0

    cmp_n = _place(
        nodes.new('ShaderNodeMath'), 140, -260,
        label=f'匹配皮肤段 (ID={int(skin_id)})', parent=fr,
    )
    cmp_n.operation = 'COMPARE'
    links.new(hi.outputs[0], cmp_n.inputs[0])
    cmp_n.inputs[1].default_value = float(4 - int(skin_id))
    cmp_n.inputs[2].default_value = 0.1
    return cmp_n.outputs[0]


def _build_tree(name, owner, *, skin_image=None, skin_id=None, uv_name='UVMap', scene=None):
    """构建单部件的 Phong Tessellation 皮肤剪影平滑几何节点树。"""
    tree = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    tree['zzz_owner'] = owner
    tree['zzz_role'] = 'skin_smooth'

    tree.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')

    en = tree.interface.new_socket(name=ENABLE_SOCKET, in_out='INPUT', socket_type='NodeSocketInt')
    en.default_value, en.min_value, en.max_value = 0, 0, 1

    st = tree.interface.new_socket(name=STRENGTH_SOCKET, in_out='INPUT', socket_type='NodeSocketFloat')
    st.default_value, st.min_value, st.max_value = DEFAULT_STRENGTH, 0.0, 1.0

    tree['zzz_editable_inputs'] = json.dumps({
        ENABLE_SOCKET: {'type': 'INT', 'min': 0, 'max': 1},
        STRENGTH_SOCKET: {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    }, sort_keys=True)

    nodes, links = tree.nodes, tree.links
    fr1 = _frame(nodes, '01 · 无缝平滑法线与皮肤遮罩', color=(0.14, 0.22, 0.24))
    fr2 = _frame(nodes, '02 · 细分前捕获 Phong 切平面与原法线', color=(0.18, 0.21, 0.15))
    fr3 = _frame(nodes, '03 · 1 级细分与 Phong 圆弧投影', color=(0.22, 0.18, 0.15))
    fr4 = _frame(nodes, '04 · 原始自定义法线回写与开关直通', color=(0.16, 0.17, 0.24))

    src = _place(nodes.new('NodeGroupInput'), -1560, 120, label='组输入')
    out = _place(nodes.new('NodeGroupOutput'), 3060, 120, label='组输出')

    # --- 01 · 无缝平滑法线（按极小距离焊缝采样，避免 UV 接缝处开裂） ---
    weld = _place(nodes.new('GeometryNodeMergeByDistance'), -1240, 260, label='临时焊缝消接缝', parent=fr1)
    weld.inputs['Distance'].default_value = WELD_DISTANCE
    links.new(src.outputs['Geometry'], weld.inputs['Geometry'])

    nearest = _place(nodes.new('GeometryNodeSampleNearest'), -980, 260, label='最近焊点索引', parent=fr1)
    nearest.domain = 'POINT'
    links.new(weld.outputs['Geometry'], nearest.inputs['Geometry'])

    nrm_src = _place(nodes.new('GeometryNodeInputNormal'), -980, 80, label='焊缝平滑法线源', parent=fr1)

    sample_n = _place(nodes.new('GeometryNodeSampleIndex'), -720, 220, label='采样无缝法线', parent=fr1)
    sample_n.domain = 'POINT'
    sample_n.data_type = 'FLOAT_VECTOR'
    links.new(weld.outputs['Geometry'], sample_n.inputs['Geometry'])
    links.new(nrm_src.outputs['Normal'], sample_n.inputs['Value'])
    links.new(nearest.outputs['Index'], sample_n.inputs['Index'])

    n_unit = _place(nodes.new('ShaderNodeVectorMath'), -460, 220, label='归一化无缝法线 N', parent=fr1)
    n_unit.operation = 'NORMALIZE'
    links.new(sample_n.outputs['Value'], n_unit.inputs[0])

    skin_mask = _build_skin_mask(nodes, links, skin_image, skin_id, uv_name, fr1)
    alpha_w = _place(nodes.new('ShaderNodeMath'), 340, -180, label='有效平滑权重 a', parent=fr1)
    alpha_w.operation = 'MULTIPLY'
    alpha_w.use_clamp = True
    links.new(skin_mask, alpha_w.inputs[0])
    links.new(src.outputs[STRENGTH_SOCKET], alpha_w.inputs[1])

    # --- 02 · 构造切平面投影矩阵行 r0/r1/r2 与 v=(P·N)N，并捕获原始 CORNER 法线 ---
    sep_n = _place(nodes.new('ShaderNodeSeparateXYZ'), 580, 280, label='拆解法线分量 (nx,ny,nz)', parent=fr2)
    links.new(n_unit.outputs['Vector'], sep_n.inputs['Vector'])

    r_outs = []
    for idx, (axis, y_off) in enumerate((('X', 420), ('Y', 240), ('Z', 60))):
        sc = _place(nodes.new('ShaderNodeVectorMath'), 820, y_off, label=f'矩阵行 r{idx} = n{axis.lower()}·N', parent=fr2)
        sc.operation = 'SCALE'
        links.new(n_unit.outputs['Vector'], sc.inputs[0])
        links.new(sep_n.outputs[axis], sc.inputs['Scale'])
        r_outs.append(sc.outputs['Vector'])

    pos_in = _place(nodes.new('GeometryNodeInputPosition'), 580, -140, label='细分前顶点位置 P', parent=fr2)
    p_dot_n = _place(nodes.new('ShaderNodeVectorMath'), 820, -140, label='P · N', parent=fr2)
    p_dot_n.operation = 'DOT_PRODUCT'
    links.new(pos_in.outputs['Position'], p_dot_n.inputs[0])
    links.new(n_unit.outputs['Vector'], p_dot_n.inputs[1])

    v_vec = _place(nodes.new('ShaderNodeVectorMath'), 1040, -140, label='v = (P·N)·N', parent=fr2)
    v_vec.operation = 'SCALE'
    links.new(n_unit.outputs['Vector'], v_vec.inputs[0])
    links.new(p_dot_n.outputs['Value'], v_vec.inputs['Scale'])

    cap_pt = _place(nodes.new('GeometryNodeCaptureAttribute'), 1280, 120, label='捕获切平面参数 (POINT)', parent=fr2)
    cap_pt.domain = 'POINT'
    for item_type, item_name, sock in (
        ('VECTOR', 'r0', r_outs[0]),
        ('VECTOR', 'r1', r_outs[1]),
        ('VECTOR', 'r2', r_outs[2]),
        ('VECTOR', 'v', v_vec.outputs['Vector']),
        ('FLOAT', 'a', alpha_w.outputs[0]),
    ):
        cap_pt.capture_items.new(item_type, item_name)
        links.new(sock, cap_pt.inputs[item_name])
    links.new(src.outputs['Geometry'], cap_pt.inputs['Geometry'])

    orig_n = _place(nodes.new('GeometryNodeInputNormal'), 1280, -200, label='原始自定义法线', parent=fr2)
    if hasattr(orig_n, 'legacy_corner_normals'):
        orig_n.legacy_corner_normals = False

    cap_cn = _place(nodes.new('GeometryNodeCaptureAttribute'), 1540, 120, label='捕获原始法线 (CORNER)', parent=fr2)
    cap_cn.domain = 'CORNER'
    cap_cn.capture_items.new('VECTOR', 'orig_normal')
    links.new(cap_pt.outputs['Geometry'], cap_cn.inputs['Geometry'])
    links.new(orig_n.outputs['Normal'], cap_cn.inputs['orig_normal'])

    # --- 03 · 1 级细分 + Phong 切平面投影偏移 p' = p + a * (v - T*p) ---
    sub = _place(nodes.new('GeometryNodeSubdivideMesh'), 1820, 280, label='皮肤 1 级细分', parent=fr3)
    sub.inputs['Level'].default_value = 1
    links.new(cap_cn.outputs['Geometry'], sub.inputs['Mesh'])

    pos_sub = _place(nodes.new('GeometryNodeInputPosition'), 1820, -140, label='细分后位置 p', parent=fr3)
    tp_dots = []
    for idx, y_off in enumerate((40, -100, -240)):
        dp = _place(nodes.new('ShaderNodeVectorMath'), 2040, y_off, label=f'Tp.{("x", "y", "z")[idx]} = r{idx}·p', parent=fr3)
        dp.operation = 'DOT_PRODUCT'
        links.new(cap_pt.outputs[f'r{idx}'], dp.inputs[0])
        links.new(pos_sub.outputs['Position'], dp.inputs[1])
        tp_dots.append(dp.outputs['Value'])

    tp_comb = _place(nodes.new('ShaderNodeCombineXYZ'), 2240, -100, label='合成向量 T·p', parent=fr3)
    links.new(tp_dots[0], tp_comb.inputs['X'])
    links.new(tp_dots[1], tp_comb.inputs['Y'])
    links.new(tp_dots[2], tp_comb.inputs['Z'])

    delta = _place(nodes.new('ShaderNodeVectorMath'), 2240, 120, label='v - T·p', parent=fr3)
    delta.operation = 'SUBTRACT'
    links.new(cap_pt.outputs['v'], delta.inputs[0])
    links.new(tp_comb.outputs['Vector'], delta.inputs[1])

    offset = _place(nodes.new('ShaderNodeVectorMath'), 2240, 280, label='偏移 a·(v - T·p)', parent=fr3)
    offset.operation = 'SCALE'
    links.new(delta.outputs['Vector'], offset.inputs[0])
    links.new(cap_pt.outputs['a'], offset.inputs['Scale'])

    set_pos = _place(nodes.new('GeometryNodeSetPosition'), 2440, 260, label='应用 Phong 圆弧偏移', parent=fr3)
    links.new(sub.outputs['Mesh'], set_pos.inputs['Geometry'])
    links.new(offset.outputs['Vector'], set_pos.inputs['Offset'])

    # --- 04 · 写回原始自定义法线 + 开关直通 ---
    n_renorm = _place(nodes.new('ShaderNodeVectorMath'), 2680, -80, label='归一化原始法线', parent=fr4)
    n_renorm.operation = 'NORMALIZE'
    links.new(cap_cn.outputs['orig_normal'], n_renorm.inputs[0])

    set_nrm = _place(nodes.new('GeometryNodeSetMeshNormal'), 2680, 260, label='回写原始自定义法线', parent=fr4)
    set_nrm.mode = 'FREE'
    set_nrm.domain = 'CORNER'
    links.new(set_pos.outputs['Geometry'], set_nrm.inputs['Mesh'])
    links.new(n_renorm.outputs['Vector'], set_nrm.inputs['Custom Normal'])

    en_bool = _place(nodes.new('ShaderNodeMath'), 2680, 460, label='启用开关 (Enable > 0.5)', parent=fr4)
    en_bool.operation = 'GREATER_THAN'
    links.new(src.outputs[ENABLE_SOCKET], en_bool.inputs[0])
    en_bool.inputs[1].default_value = 0.5

    sw = _place(nodes.new('GeometryNodeSwitch'), 2880, 120, label='开关直通（关时零细分）', parent=fr4)
    sw.input_type = 'GEOMETRY'
    smooth_enabled = en_bool.outputs[0]
    if scene is not None:
        viewport = _place(nodes.new('GeometryNodeIsViewport'), 2180, -420, label='视口求值', parent=fr4)
        playing = viewport_preview.driven_toggle(tree, scene, ('fast_preview', 'preview_playing'))
        _place(playing.node, 2180, -600, parent=fr4)
        only_viewport = _place(nodes.new('FunctionNodeBooleanMath'), 2420, -420, label='视口快速播放', parent=fr4)
        only_viewport.operation = 'AND'
        links.new(viewport.outputs[0], only_viewport.inputs[0])
        links.new(playing, only_viewport.inputs[1])
        disable = _place(nodes.new('FunctionNodeBooleanMath'), 2640, -420, label='播放时绕过平滑', parent=fr4)
        disable.operation = 'NOT'
        links.new(only_viewport.outputs[0], disable.inputs[0])
        combine = _place(nodes.new('FunctionNodeBooleanMath'), 2640, -200, label='启用细分条件', parent=fr4)
        combine.operation = 'AND'
        links.new(disable.outputs[0], combine.inputs[0])
        links.new(smooth_enabled, combine.inputs[1])
        smooth_enabled = combine.outputs[0]
    links.new(smooth_enabled, sw.inputs['Switch'])
    links.new(src.outputs['Geometry'], sw.inputs['False'])
    links.new(set_nrm.outputs['Mesh'], sw.inputs['True'])

    links.new(sw.outputs['Output'], out.inputs['Geometry'])
    return tree


def _socket_ident(tree, name):
    if tree is None or not hasattr(tree, 'interface'):
        return None
    for item in tree.interface.items_tree:
        if getattr(item, 'in_out', '') == 'INPUT' and item.name == name:
            return item.identifier
    return None


def attach(ob, owner, *, skin_image=None, skin_id=None, enabled=False, strength=DEFAULT_STRENGTH, scene=None):
    """在描边修改器之前为皮肤相关分部挂接 Phong 平滑修改器（默认关闭）。"""
    uv_layers = getattr(ob.data, 'uv_layers', None)
    active_uv = getattr(uv_layers, 'active', None) if uv_layers else None
    uv_name = getattr(active_uv, 'name', '') or (uv_layers[0].name if uv_layers else 'UVMap')

    tree = _build_tree(
        'ZZZ_SkinSmooth_' + ob.name,
        owner,
        skin_image=skin_image,
        skin_id=skin_id,
        uv_name=uv_name,
        scene=scene,
    )
    mod = ob.modifiers.new(MODIFIER_NAME, 'NODES')
    mod.node_group = tree

    en_id = _socket_ident(tree, ENABLE_SOCKET)
    st_id = _socket_ident(tree, STRENGTH_SOCKET)
    if en_id is not None:
        gn_mod_set_input(mod, en_id, 1 if enabled else 0)
    if st_id is not None:
        gn_mod_set_input(mod, st_id, max(0.0, min(1.0, float(strength))))

    return {
        'modifier': mod.name,
        'node_group': tree.name,
        'skin_id': skin_id,
        'has_mask_image': skin_image is not None,
        'enabled': bool(enabled),
        'strength': float(strength),
    }


def _iter_scene_skin_modifiers(scene):
    if scene is None:
        return
    from ..core import characters

    owner = characters.active_owner(scene) or scene.get('zzz_owner')
    if not owner:
        return
    for ob in getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) != 'MESH':
            continue
        for mod in getattr(ob, 'modifiers', ()):
            ng = getattr(mod, 'node_group', None)
            if (
                mod.type == 'NODES'
                and ng is not None
                and ng.get('zzz_owner') == owner
                and ng.get('zzz_role') == 'skin_smooth'
            ):
                yield ob, mod, ng


def read_scene_state(scene):
    """读取当前场景皮肤平滑开关与强度，未挂接时返回 None。"""
    for _, mod, ng in _iter_scene_skin_modifiers(scene):
        en_id = _socket_ident(ng, ENABLE_SOCKET)
        st_id = _socket_ident(ng, STRENGTH_SOCKET)
        en = bool(gn_mod_get_input(mod, en_id)) if (en_id and gn_mod_has_input(mod, en_id)) else False
        st = float(gn_mod_get_input(mod, st_id)) if (st_id and gn_mod_has_input(mod, st_id)) else DEFAULT_STRENGTH
        return {'enabled': en, 'strength': st}
    return None


def set_scene_state(scene, *, enabled=None, strength=None):
    """实时更新当前场景所有皮肤平滑修改器的开关与强度，无需重配工程。"""
    changed = False
    for ob, mod, ng in _iter_scene_skin_modifiers(scene):
        if enabled is not None:
            en_id = _socket_ident(ng, ENABLE_SOCKET)
            if en_id is not None:
                gn_mod_set_input(mod, en_id, 1 if enabled else 0)
                changed = True
        if strength is not None:
            st_id = _socket_ident(ng, STRENGTH_SOCKET)
            if st_id is not None:
                gn_mod_set_input(mod, st_id, max(0.0, min(1.0, float(strength))))
                changed = True
        if changed and hasattr(ob, 'update_tag'):
            ob.update_tag()
    return changed
