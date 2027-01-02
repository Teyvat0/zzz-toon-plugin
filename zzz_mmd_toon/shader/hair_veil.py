# SPDX-License-Identifier: GPL-3.0-or-later
"""零 ViewLayer 的「轻眼透（肤色析出柔透刘海）」性能档实现。

仅借鉴工程机制（头空间前发眼周遮罩 + 明度加权肤色析出代偿 + 头发本体与描边壳同步 BLENDED
防黑板 + 联动休眠 Eye 视图层），不改动绝区零主画风、不向源网格写入任何属性。
"""
import json
import math
import bpy

from ..core import characters, node_layout, queries
from ..core.constants import LIGHT_VEIL_NODE, LIGHT_VEIL_OWNERS_PROP
from . import backend

VERSION = '2'
GROUP_ROLE = 'ZZZ_LightVeil'
DEFAULT_STRENGTH = 0.45
DEFAULT_REF_SKIN = (0.76, 0.62, 0.56, 1.0)


def _load_owners(scene):
    raw = scene.get(LIGHT_VEIL_OWNERS_PROP) if scene is not None else None
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _save_owners(scene, data):
    if scene is None:
        return
    if data:
        scene[LIGHT_VEIL_OWNERS_PROP] = json.dumps(data, ensure_ascii=False)
    elif LIGHT_VEIL_OWNERS_PROP in scene:
        del scene[LIGHT_VEIL_OWNERS_PROP]


def is_enabled(scene, owner=None):
    """查询指定角色是否启用了轻眼透性能档。"""
    if scene is None:
        return False
    owner = characters.active_owner(scene) if owner is None else owner
    if not owner:
        return False
    return str(owner) in _load_owners(scene)


def _build_veil_group(owner):
    """构建共享 ZZZ_LightVeil 节点组（含中文 NodeFrame 分区框）。"""
    for ng in bpy.data.node_groups:
        if (ng.bl_idname == 'ShaderNodeTree' and ng.get('zzz_toon_role') == GROUP_ROLE
                and ng.get('zzz_owner') == owner and ng.get('zzz_version') == VERSION):
            return ng
    ng = bpy.data.node_groups.new(GROUP_ROLE, 'ShaderNodeTree')
    ng.interface.new_socket('Shader', in_out='INPUT', socket_type='NodeSocketShader')
    ng.interface.new_socket('Base Color', in_out='INPUT', socket_type='NodeSocketColor').default_value = (0.5, 0.5, 0.5, 1.0)
    s_str = ng.interface.new_socket('Strength', in_out='INPUT', socket_type='NodeSocketFloat')
    s_str.default_value, s_str.min_value, s_str.max_value = DEFAULT_STRENGTH, 0.0, 1.0
    ng.interface.new_socket('Ref Skin', in_out='INPUT', socket_type='NodeSocketColor').default_value = DEFAULT_REF_SKIN
    ng.interface.new_socket('Shader', in_out='OUTPUT', socket_type='NodeSocketShader')

    nodes, links = ng.nodes, ng.links
    gi = nodes.new('NodeGroupInput'); gi.label = '轻眼透输入'
    go = nodes.new('NodeGroupOutput'); go.label = '柔透头发输出'

    def _frame(label, color):
        fr = nodes.new('NodeFrame')
        fr.label = label
        fr.use_custom_color = True
        fr.color = color
        fr.shrink = True
        return fr

    def _attr(name):
        a = nodes.new('ShaderNodeAttribute')
        a.attribute_type = 'GEOMETRY'
        a.attribute_name = name
        a.label = name
        return a

    def _math(op, a=None, b=None, clamp=False, label=''):
        m = nodes.new('ShaderNodeMath')
        m.operation = op
        m.use_clamp = clamp
        if label:
            m.label = label
        if a is not None:
            if hasattr(a, 'is_output'):
                links.new(a, m.inputs[0])
            else:
                m.inputs[0].default_value = float(a)
        if b is not None:
            if hasattr(b, 'is_output'):
                links.new(b, m.inputs[1])
            else:
                m.inputs[1].default_value = float(b)
        return m.outputs['Value']

    def _vmath(op, a, b=None, label=''):
        v = nodes.new('ShaderNodeVectorMath')
        v.operation = op
        if label:
            v.label = label
        if hasattr(a, 'is_output'):
            links.new(a, v.inputs[0])
        else:
            v.inputs[0].default_value = a
        if b is not None:
            if op == 'SCALE':
                if hasattr(b, 'is_output'):
                    links.new(b, v.inputs['Scale'])
                else:
                    v.inputs['Scale'].default_value = float(b)
            elif hasattr(b, 'is_output'):
                links.new(b, v.inputs[1])
            else:
                v.inputs[1].default_value = b
        return v

    # 1. 头空间眼周前发遮罩 + 正面视角渐隐
    fr_mask = _frame('1. 头空间眼周前发遮罩与侧脸渐隐', (0.18, 0.24, 0.34))
    geo = nodes.new('ShaderNodeNewGeometry')
    hc = _attr('HeadCenter').outputs['Vector']
    hf_raw = _vmath('SUBTRACT', _attr('HeadForward').outputs['Vector'], hc).outputs['Vector']
    hr_raw = _vmath('SUBTRACT', _attr('HeadRight').outputs['Vector'], hc).outputs['Vector']
    hf = _vmath('NORMALIZE', hf_raw, label='头部前向').outputs['Vector']
    hr = _vmath('NORMALIZE', hr_raw, label='头部右向').outputs['Vector']
    # 右手系：cross(hr, hf) 指向头顶 +Z（cross(hf, hr) 会指向下巴 -Z）
    hu = _vmath('NORMALIZE', _vmath('CROSS_PRODUCT', hr, hf).outputs['Vector'], label='头部上向').outputs['Vector']
    rel = _vmath('SUBTRACT', geo.outputs['Position'], hc, label='相对头心偏移').outputs['Vector']
    head_len = _vmath('LENGTH', hf_raw).outputs['Value']
    has_head = _math('GREATER_THAN', head_len, 1e-4, label='有效头坐标')
    head_unit = _math('MAXIMUM', head_len, 1e-4, label='头部标尺')

    dx_n = _math('DIVIDE', _vmath('DOT_PRODUCT', rel, hr).outputs['Value'], head_unit)
    dy_n = _math('DIVIDE', _vmath('DOT_PRODUCT', rel, hu).outputs['Value'], head_unit)
    dz_n = _math('DIVIDE', _vmath('DOT_PRODUCT', rel, hf).outputs['Value'], head_unit)

    # 眼周对称软椭圆（以 head_unit = length(HeadForward - HeadCenter) 归一化，适配任意缩放）
    eye_x = _math('DIVIDE', _math('SUBTRACT', _math('ABSOLUTE', dx_n), 0.72), 0.85)
    eye_y = _math('DIVIDE', _math('SUBTRACT', dy_n, 2.10), 0.80)
    dist2 = _math('ADD', _math('MULTIPLY', eye_x, eye_x), _math('MULTIPLY', eye_y, eye_y), label='眼周椭圆半径²')
    mr_eye = nodes.new('ShaderNodeMapRange'); mr_eye.interpolation_type = 'SMOOTHSTEP'; mr_eye.clamp = True
    mr_eye.inputs['From Min'].default_value = 0.25
    mr_eye.inputs['From Max'].default_value = 1.65
    mr_eye.inputs['To Min'].default_value = 1.0
    mr_eye.inputs['To Max'].default_value = 0.0
    links.new(dist2, mr_eye.inputs['Value'])

    # 前发深度切片（仅位于头心前方的前刘海参与透眼，后脑勺不透）
    mr_front = nodes.new('ShaderNodeMapRange'); mr_front.interpolation_type = 'SMOOTHSTEP'; mr_front.clamp = True
    mr_front.inputs['From Min'].default_value = 0.60
    mr_front.inputs['From Max'].default_value = 1.50
    mr_front.inputs['To Min'].default_value = 0.0
    mr_front.inputs['To Max'].default_value = 1.0
    links.new(dz_n, mr_front.inputs['Value'])

    # 侧视渐隐（转侧脸时自然消失不穿帮）
    view_dot = _vmath('DOT_PRODUCT', geo.outputs['Incoming'], hf).outputs['Value']
    mr_view = nodes.new('ShaderNodeMapRange'); mr_view.interpolation_type = 'SMOOTHSTEP'; mr_view.clamp = True
    mr_view.inputs['From Min'].default_value = 0.35
    mr_view.inputs['From Max'].default_value = 0.92
    mr_view.inputs['To Min'].default_value = 0.0
    mr_view.inputs['To Max'].default_value = 1.0
    links.new(view_dot, mr_view.inputs['Value'])

    mask = _math('MULTIPLY', _math('MULTIPLY', mr_eye.outputs['Result'], mr_front.outputs['Result']),
                 _math('MULTIPLY', mr_view.outputs['Result'], has_head), clamp=True, label='前刘海透眼遮罩')
    for n in list(nodes):
        if n not in (gi, go, fr_mask) and n.bl_idname != 'NodeFrame':
            n.parent = fr_mask

    # 2. 明度加权肤色析出代偿（基于原始底色明度，不依赖 ShaderToRGB）
    fr_comp = _frame('2. 明度加权肤色析出与透明混合', (0.24, 0.20, 0.30))
    luma_dot = _vmath('DOT_PRODUCT', gi.outputs['Base Color'], (0.2126, 0.7152, 0.0722), label='底色明度').outputs['Value']
    mr_w = nodes.new('ShaderNodeMapRange'); mr_w.interpolation_type = 'LINEAR'; mr_w.clamp = True
    mr_w.inputs['From Min'].default_value = 0.0
    mr_w.inputs['From Max'].default_value = 0.75
    mr_w.inputs['To Min'].default_value = 0.25
    mr_w.inputs['To Max'].default_value = 0.72
    links.new(luma_dot, mr_w.inputs['Value'])

    alpha = _math('MULTIPLY', _math('MULTIPLY', mask, gi.outputs['Strength']), mr_w.outputs['Result'], clamp=True, label='有效透明度 a')
    denom = _math('MAXIMUM', _math('SUBTRACT', 1.0, alpha), 0.08)
    comp_k = _math('MINIMUM', _math('DIVIDE', alpha, denom), 1.5, clamp=True, label='肤色析出补偿系数')
    diff_rgb = _vmath('SUBTRACT', gi.outputs['Base Color'], gi.outputs['Ref Skin'], label='发色-肤色差').outputs['Vector']
    comp_delta = _vmath('SCALE', diff_rgb, comp_k).outputs['Vector']
    comp_em = nodes.new('ShaderNodeEmission'); comp_em.label = '肤色析出微量补偿'
    links.new(comp_delta, comp_em.inputs['Color'])
    comp_em.inputs['Strength'].default_value = 0.35

    add_sh = nodes.new('ShaderNodeAddShader'); add_sh.label = '原头发 + 肤色析出'
    links.new(gi.outputs['Shader'], add_sh.inputs[0])
    links.new(comp_em.outputs['Emission'], add_sh.inputs[1])

    transp = nodes.new('ShaderNodeBsdfTransparent'); transp.label = '透出底层眼眉'
    mix_sh = nodes.new('ShaderNodeMixShader'); mix_sh.label = '轻眼透混合'
    links.new(alpha, mix_sh.inputs['Fac'])
    links.new(add_sh.outputs['Shader'], mix_sh.inputs[1])
    links.new(transp.outputs['BSDF'], mix_sh.inputs[2])
    links.new(mix_sh.outputs['Shader'], go.inputs['Shader'])

    for n in list(nodes):
        if n not in (gi, go, fr_mask, fr_comp) and n.parent is None and n.bl_idname != 'NodeFrame':
            n.parent = fr_comp

    node_layout.layout_tree(ng, frame_order=[fr_mask, fr_comp], x_gap=100.0, y_pad=56.0)
    ng['zzz_toon_role'] = GROUP_ROLE
    ng['zzz_owner'] = owner
    ng['zzz_version'] = VERSION
    ng.use_fake_user = True
    return ng


def _owner_hair_materials(scene, owner):
    """收集指定角色的全部头发本体材质及其对应的描边壳材质。"""
    surfaces = []
    outlines = []
    seen_s, seen_o = set(), set()
    for ob in getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) != 'MESH' or ob.get('zzz_owner') != owner:
            continue
        for mat in getattr(getattr(ob, 'data', None), 'materials', ()):
            if mat is None or mat.get('zzz_owner') != owner or mat.get('preview_role') != 'hair':
                continue
            if mat.name.endswith('::Outline'):
                if mat.name not in seen_o:
                    seen_o.add(mat.name)
                    outlines.append(mat)
            elif mat.name not in seen_s:
                seen_s.add(mat.name)
                surfaces.append(mat)
                pair = bpy.data.materials.get(mat.name + '::Outline')
                if pair is not None and pair.name not in seen_o:
                    seen_o.add(pair.name)
                    outlines.append(pair)
    return surfaces, outlines


def _save_prev_state(mat):
    if 'zzz_veil_prev_state' in mat:
        return
    state = {
        'surface_render_method': getattr(mat, 'surface_render_method', None),
        'blend_method': getattr(mat, 'blend_method', None),
        'use_transparency_overlap': getattr(mat, 'use_transparency_overlap', None),
        'use_backface_culling': bool(getattr(mat, 'use_backface_culling', False)),
    }
    mat['zzz_veil_prev_state'] = json.dumps(state, ensure_ascii=False)


def _restore_prev_state(mat):
    raw = mat.get('zzz_veil_prev_state')
    if not raw:
        return
    try:
        state = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        state = {}
    if state.get('surface_render_method') is not None and hasattr(mat, 'surface_render_method'):
        mat.surface_render_method = state['surface_render_method']
    elif state.get('blend_method') is not None and hasattr(mat, 'blend_method'):
        mat.blend_method = state['blend_method']
    if state.get('use_transparency_overlap') is not None and hasattr(mat, 'use_transparency_overlap'):
        mat.use_transparency_overlap = bool(state['use_transparency_overlap'])
    if 'use_backface_culling' in state and hasattr(mat, 'use_backface_culling'):
        mat.use_backface_culling = bool(state['use_backface_culling'])
    del mat['zzz_veil_prev_state']


def _attach_veil_to_material(mat, veil_tree, strength):
    tree = getattr(mat, 'node_tree', None)
    if tree is None:
        return False
    out = next((n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL' and getattr(n, 'is_active_output', True)), None)
    if out is None:
        out = next((n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL'), None)
    if out is None or not out.inputs['Surface'].is_linked:
        return False
    existing = tree.nodes.get(LIGHT_VEIL_NODE)
    if existing is not None:
        existing.inputs['Strength'].default_value = float(strength)
        return True
    orig_link = out.inputs['Surface'].links[0]
    from_sock = orig_link.from_socket
    node = tree.nodes.new('ShaderNodeGroup')
    node.name = LIGHT_VEIL_NODE
    node.label = '轻眼透（肤色析出）'
    node.node_tree = veil_tree
    node.location = (float(out.location.x) - 220.0, float(out.location.y))
    node.inputs['Strength'].default_value = float(strength)
    # 尝试从 ZZZ_Toon Base Color 源连接底色，绝不依赖 ShaderToRGB
    core = tree.nodes.get('ZZZ_Toon')
    if core is None:
        wrapper = tree.nodes.get('ZZZ_GameEnhancement')
        if wrapper is not None and getattr(wrapper, 'node_tree', None) is not None:
            core = wrapper.node_tree.nodes.get('ZZZ_Toon')
    if core is not None and 'Base Color' in core.inputs:
        bc_sock = core.inputs['Base Color']
        if bc_sock.is_linked and bc_sock.id_data == tree:
            tree.links.new(bc_sock.links[0].from_socket, node.inputs['Base Color'])
        elif bc_sock.id_data != tree:
            # game_bridge 合并材质：核心位于 ZZZ_GameEnhancement 内部，从外层原生节点取发色
            native = tree.nodes.get('mmd_shader')
            base_tex = tree.nodes.get('mmd_base_tex')
            if native is not None and 'ZZZ_BaseColor' in getattr(native, 'outputs', ()):
                tree.links.new(native.outputs['ZZZ_BaseColor'], node.inputs['Base Color'])
            elif base_tex is not None and 'Color' in getattr(base_tex, 'outputs', ()):
                tree.links.new(base_tex.outputs['Color'], node.inputs['Base Color'])
            elif not bc_sock.is_linked:
                node.inputs['Base Color'].default_value = tuple(bc_sock.default_value)
        elif not bc_sock.is_linked:
            node.inputs['Base Color'].default_value = tuple(bc_sock.default_value)
    tree.links.remove(orig_link)
    tree.links.new(from_sock, node.inputs['Shader'])
    tree.links.new(node.outputs['Shader'], out.inputs['Surface'])
    return True


def _detach_veil_from_material(mat):
    tree = getattr(mat, 'node_tree', None)
    if tree is None:
        return False
    node = tree.nodes.get(LIGHT_VEIL_NODE)
    if node is None:
        return False
    out = next((n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL' and n.inputs['Surface'].is_linked
                and n.inputs['Surface'].links[0].from_node == node), None)
    if out is not None and node.inputs['Shader'].is_linked:
        src_sock = node.inputs['Shader'].links[0].from_socket
        for lk in list(out.inputs['Surface'].links):
            tree.links.remove(lk)
        tree.links.new(src_sock, out.inputs['Surface'])
    tree.nodes.remove(node)
    return True


def _stash_and_zero_eye_node(scene, owner, zero):
    """开启轻眼透时暂存并归零对应 ZZZ_EyeThrough 节点权重，配合 Eye 视图层自动休眠。"""
    comp = queries.scene_compositor_tree(scene)
    if comp is None:
        return
    node_name = characters.eye_node_name(scene, owner)
    node = comp.nodes.get(node_name)
    if node is None:
        return
    stash_key = f'zzz_veil_saved_eye_{owner[:8]}'
    if zero:
        if stash_key not in node:
            saved = {}
            for sname in ('EyeOpacity', 'BrowOpacity'):
                sock = node.inputs.get(sname)
                if sock is not None and not sock.is_linked:
                    saved[sname] = float(sock.default_value)
            node[stash_key] = json.dumps(saved)
        for sname in ('EyeOpacity', 'BrowOpacity'):
            sock = node.inputs.get(sname)
            if sock is not None and not sock.is_linked:
                sock.default_value = 0.0
    elif stash_key in node:
        try:
            saved = json.loads(node[stash_key])
        except (ValueError, TypeError):
            saved = {}
        for sname, val in saved.items():
            sock = node.inputs.get(sname)
            if sock is not None and not sock.is_linked:
                sock.default_value = float(val)
        del node[stash_key]
    comp.update_tag()


def apply_light_veil(scene, owner, enabled, *, strength=DEFAULT_STRENGTH):
    """为指定角色开启或关闭零 ViewLayer 轻眼透性能档。"""
    if scene is None or not owner:
        return {'enabled': False, 'surfaces': 0, 'outlines': 0}
    strength = max(0.0, min(1.0, float(strength)))
    surfaces, outlines = _owner_hair_materials(scene, owner)
    owners_data = _load_owners(scene)

    if enabled:
        veil_tree = _build_veil_group(owner)
        s_count = 0
        for mat in surfaces:
            _save_prev_state(mat)
            if _attach_veil_to_material(mat, veil_tree, strength):
                s_count += 1
            backend.apply_surface_render_state(
                mat, 'BLEND', bool(getattr(mat, 'use_backface_culling', False)),
                screen_refraction=False, transparency_overlap=False,
            )
        o_count = 0
        for omat in outlines:
            _save_prev_state(omat)
            # 关键防黑板：描边壳必须同步切为 BLENDED 且关透明重叠，否则写深度成黑板
            backend.apply_surface_render_state(
                omat, 'BLEND', bool(getattr(omat, 'use_backface_culling', True)),
                screen_refraction=False, transparency_overlap=False,
            )
            o_count += 1
        owners_data[str(owner)] = {'strength': strength}
        _save_owners(scene, owners_data)
        _stash_and_zero_eye_node(scene, owner, True)
        return {'enabled': True, 'surfaces': s_count, 'outlines': o_count}

    # 关闭：完整拆除节点并严格还原材质渲染状态与眼透权重
    s_count = sum(1 for mat in surfaces if _detach_veil_from_material(mat))
    for mat in surfaces:
        _restore_prev_state(mat)
    for omat in outlines:
        _restore_prev_state(omat)
    owners_data.pop(str(owner), None)
    _save_owners(scene, owners_data)
    _stash_and_zero_eye_node(scene, owner, False)
    return {'enabled': False, 'surfaces': s_count, 'outlines': len(outlines)}


def set_light_veil_strength(scene, owner, strength):
    """实时调整轻眼透强度（仅在已开启轻眼透时更新节点与场景记录）。"""
    if scene is None or not owner or not is_enabled(scene, owner):
        return 0
    val = max(0.0, min(1.0, float(strength)))
    surfaces, _ = _owner_hair_materials(scene, owner)
    updated = 0
    for mat in surfaces:
        tree = getattr(mat, 'node_tree', None)
        node = tree.nodes.get(LIGHT_VEIL_NODE) if tree is not None else None
        if node is not None and 'Strength' in node.inputs:
            node.inputs['Strength'].default_value = val
            updated += 1
    owners_data = _load_owners(scene)
    if str(owner) in owners_data:
        owners_data[str(owner)]['strength'] = val
        _save_owners(scene, owners_data)
    return updated


def get_light_veil_strength(scene, owner, default=DEFAULT_STRENGTH):
    data = _load_owners(scene)
    entry = data.get(str(owner))
    if isinstance(entry, dict) and 'strength' in entry:
        try:
            v = float(entry['strength'])
            if math.isfinite(v):
                return max(0.0, min(1.0, v))
        except (TypeError, ValueError):
            pass
    return float(default)
