# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in surface layers on the copied per-material graph."""
from .toon_lib import G

from ..core.constants import SPECIAL_SURFACE_OPTIONS as OPTIONS


def _polygon_uv_areas(arr, poly_sizes):
    import numpy as np

    areas = []
    pos = 0
    for count in poly_sizes:
        if count < 3 or pos + count > len(arr):
            pos += max(0, count)
            continue
        poly = arr[pos:pos + count]
        pos += count
        p0 = poly[0]
        total = 0.0
        for k in range(1, count - 1):
            e1 = poly[k] - p0
            e2 = poly[k + 1] - p0
            total += 0.5 * abs(float(e1[0] * e2[1] - e1[1] * e2[0]))
        areas.append(total)
    return areas


def _validate_uv_array(uv, uv0=None, poly_sizes=None):
    """校验单槽 UV 数组是否为有效的 [0, 1] 纹理坐标（排除 NaN、零面积/单点折叠、法线编码和主 UV 重复）。"""
    import numpy as np

    if uv is None or len(uv) == 0:
        return False, 'empty'
    arr = np.asarray(uv, dtype=np.float32).reshape(-1, 2)
    if not np.isfinite(arr).all():
        return False, 'non-finite'
    in01 = float(((arr >= -0.02) & (arr <= 1.02)).all(axis=1).mean())
    if in01 < 0.98:
        return False, 'out-of-range'
    span = np.ptp(arr, axis=0)
    if float(span[0]) < 1e-4 or float(span[1]) < 1e-4:
        at_corner = float((
            ((np.abs(arr[:, 0]) < 1e-3) | (np.abs(arr[:, 0] - 1.0) < 1e-3))
            & ((np.abs(arr[:, 1]) < 1e-3) | (np.abs(arr[:, 1] - 1.0) < 1e-3))
        ).mean())
        return False, ('corner-degenerate' if at_corner > 0.85 else 'zero-area')
    if poly_sizes:
        areas = _polygon_uv_areas(arr, poly_sizes)
        if not areas:
            return False, 'empty'
        valid_ratio = sum(1 for a in areas if a > 1e-7) / float(len(areas))
        if sum(areas) < 1e-5 or valid_ratio < 0.5:
            return False, 'zero-area'
    elif float(span[0]) * float(span[1]) < 1e-5:
        return False, 'zero-area'
    if uv0 is not None:
        base = np.asarray(uv0, dtype=np.float32).reshape(-1, 2)
        if base.shape == arr.shape and np.allclose(arr, base, atol=1e-4, rtol=0.0):
            return False, 'same-as-uv0'
    return True, 'ok'


def _resolve_local_slot_indices(mesh, slot_idx, material=None):
    """解析材质在当前网格（含按材质拆分后的单槽分部）中的真实局部槽索引。"""
    mats = list(getattr(mesh, 'materials', ()) or ())
    if material is not None and mats:
        mat_ptr = material.as_pointer() if hasattr(material, 'as_pointer') else None
        matched = {
            idx for idx, m in enumerate(mats)
            if m is not None and (m is material or (mat_ptr is not None and hasattr(m, 'as_pointer') and m.as_pointer() == mat_ptr))
        }
        if matched:
            return matched
    if getattr(mesh, 'polygons', None):
        used = {int(p.material_index) for p in mesh.polygons}
        if int(slot_idx) in used:
            return {int(slot_idx)}
        if len(used) == 1 and len(mats) == 1:
            return used
    return {int(slot_idx)}


def _extract_slot_uv_with_polys(mesh, slot_indices, layer_name):
    import numpy as np

    ul = mesh.uv_layers.get(layer_name)
    if ul is None or len(mesh.loops) == 0 or len(mesh.polygons) == 0:
        return None, None
    targets = {slot_indices} if isinstance(slot_indices, int) else set(slot_indices)
    loop_ids = []
    poly_sizes = []
    for p in mesh.polygons:
        if p.material_index in targets:
            ids = list(p.loop_indices)
            loop_ids.extend(ids)
            poly_sizes.append(len(ids))
    if not loop_ids:
        return None, None
    buf = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    ul.data.foreach_get('uv', buf)
    return buf.reshape(-1, 2)[np.asarray(loop_ids, dtype=np.int32)], poly_sizes


def _extract_slot_uv(mesh, slot_idx, layer_name):
    uv, _ = _extract_slot_uv_with_polys(mesh, slot_idx, layer_name)
    return uv


def resolve_backface_uv(mesh_parts, slot_idx, *, material=None):
    """逐槽统计校验织物背面 UV 层名（防采样空 UV / AddUV / 法线编码变成灰白脏块）。

    返回 `(layer_name, reason)`；验证失败时返回 `('', reason)` 供调用方安全回退主 UV。
    """
    if not mesh_parts:
        return '', '没有关联的网格分部'
    chosen = set()
    for ob in mesh_parts:
        mesh = ob.data
        if len(mesh.uv_layers) < 2:
            return '', '织物背面第二 UV 缺失'
        local_slots = _resolve_local_slot_indices(mesh, slot_idx, material=material)
        uv0_name = mesh.uv_layers[0].name
        if 'UV0' in mesh.uv_layers:
            uv0_name = 'UV0'
        uv0, _ = _extract_slot_uv_with_polys(mesh, local_slots, uv0_name)
        if uv0 is None:
            return '', '无法提取主 UV 数据'

        declared = str(mesh.get('zzz_texcoord3_uv', 'UV3') or 'UV3')
        found = ''
        if declared in mesh.uv_layers and declared != uv0_name:
            cand, poly_sizes = _extract_slot_uv_with_polys(mesh, local_slots, declared)
            ok, _ = _validate_uv_array(cand, uv0, poly_sizes=poly_sizes)
            if ok:
                found = declared
        if not found and 'UV1' in mesh.uv_layers and 'UV2' in mesh.uv_layers and uv0_name not in ('UV1', 'UV2'):
            uv1, ps1 = _extract_slot_uv_with_polys(mesh, local_slots, 'UV1')
            uv2, ps2 = _extract_slot_uv_with_polys(mesh, local_slots, 'UV2')
            ok1, _ = _validate_uv_array(uv1, uv0, poly_sizes=ps1)
            ok2, _ = _validate_uv_array(uv2, None, poly_sizes=ps2)
            if ok1 and ok2:
                found = 'UV1'
        if not found:
            for ul in mesh.uv_layers:
                if ul.name == uv0_name:
                    continue
                cand, poly_sizes = _extract_slot_uv_with_polys(mesh, local_slots, ul.name)
                ok, _ = _validate_uv_array(cand, uv0, poly_sizes=poly_sizes)
                if ok:
                    found = ul.name
                    break
        if not found:
            return '', '候选背面 UV 未通过有效性校验（越界、退化或与主 UV 相同）'
        chosen.add(found)
    if len(chosen) != 1:
        return '', '各分部背面 UV 层名不一致'
    return chosen.pop(), 'ok'


def apply(group, core, base_tint, shader, option, *, second_uv='', source_image=None, alpha=None):
    g = G(group)
    if 'Additional Band' not in core.inputs or option == 'NONE':
        return shader
    if option == 'CLOTH_BACK' and second_uv and source_image is not None:
        uv = g.n('ShaderNodeUVMap', uv_map=second_uv, label='Backside UV')
        back = g.n('ShaderNodeTexImage', image=source_image, label='Backside Albedo')
        g.L(uv.outputs['UV'], back.inputs['Vector'])
        front = base_tint.inputs[1]
        original = front.links[0].from_socket if front.is_linked else tuple(front.default_value)
        backface = g.n('ShaderNodeNewGeometry').outputs['Backfacing']
        g.L(g.mix(backface, original, back.outputs['Color'], label='Fabric Two-Sided UV'), front)
        core.inputs['Additional Band'].default_value = .38
    elif option == 'LEATHER':
        core.inputs['Material Anisotropy'].default_value = .65
        for name, value in (('Glossiness', .72), ('Spec Soft', .07), ('Spec Size', .45), ('Spec Mask', .55)):
            if not core.inputs[name].is_linked:
                core.inputs[name].default_value = value
    elif option == 'GLASS' and alpha is not None:
        glass = g.n('ShaderNodeBsdfGlass', label='Raytraced Glass')
        glass.inputs['Roughness'].default_value = .10
        glass.inputs['IOR'].default_value = 1.45
        color = g.mix(.16, (1., 1., 1., 1.), base_tint.outputs[0], label='Glass Tint')
        g.L(color, glass.inputs['Color'])
        opacity = core.inputs['Alpha'].links[0].from_node.inputs[1]
        texture_alpha = opacity.links[0].from_socket if opacity.is_linked else opacity.default_value
        visible = g.math('MULTIPLY', alpha, texture_alpha, clamp=True)
        mix = g.n('ShaderNodeMixShader', label='Live Alpha Glass Mix')
        g.L(visible, mix.inputs[0])
        g.L(shader, mix.inputs[1])
        g.L(glass.outputs[0], mix.inputs[2])
        return mix.outputs[0]
    elif option in {'FLOW', 'MATCAP_ROLL'}:
        textures = [node for node in group.nodes if node.type == 'TEX_IMAGE' and
                    (node.name.startswith('_MatCapTex') or node.name in {'PMX_NativeSphere', 'PMX_StudioMatCap'})]
        if option == 'MATCAP_ROLL' and not textures:
            return shader
        clock = g.n('ShaderNodeValue', label='Frame Time').outputs[0]
        driver = clock.driver_add('default_value').driver
        driver.type, driver.expression = 'SCRIPTED', 'frame * 0.025'
        if option == 'FLOW':
            uv = g.n('ShaderNodeTexCoord').outputs['UV']
            axes = g.n('ShaderNodeSeparateXYZ')
            g.L(uv, axes.inputs[0])
            phase = g.math('ADD', clock, g.math('MULTIPLY', axes.outputs['X'], 15.))
            mask = g.smooth(g.math('SINE', phase), .74, .99)
            g.L(g.math('MULTIPLY', mask, 1.3), core.inputs['Emission Strength'])
            g.L(base_tint.outputs[0], core.inputs['Emission Color'])
        else:
            shift = g.n('ShaderNodeCombineXYZ', label='MatCap Shift')
            g.L(g.math('FRACT', clock), shift.inputs['X'])
            for texture in textures:
                vector = texture.inputs['Vector']
                if vector.is_linked:
                    moved = g.vmath('ADD', vector.links[0].from_socket, shift.outputs[0]).outputs[0]
                    g.L(g.vmath('FRACTION', moved).outputs[0], vector)
    return shader
