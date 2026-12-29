# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in surface layers on the copied per-material graph."""
from .toon_lib import G

from ..core.constants import SPECIAL_SURFACE_OPTIONS as OPTIONS


def _validate_uv_array(uv, uv0=None):
    """校验单槽 UV 数组是否为有效的 [0, 1] 纹理坐标（排除 NaN、全 0/角落退化、法线编码和主 UV 重复）。"""
    import numpy as np

    if uv is None or len(uv) == 0:
        return False, 'empty'
    arr = np.asarray(uv, dtype=np.float32).reshape(-1, 2)
    if not np.isfinite(arr).all():
        return False, 'non-finite'
    in01 = float(((arr >= -0.02) & (arr <= 1.02)).all(axis=1).mean())
    if in01 < 0.98:
        return False, 'out-of-range'
    at_corner = float((
        ((np.abs(arr[:, 0]) < 1e-3) | (np.abs(arr[:, 0] - 1.0) < 1e-3))
        & ((np.abs(arr[:, 1]) < 1e-3) | (np.abs(arr[:, 1] - 1.0) < 1e-3))
    ).mean())
    if at_corner > 0.15:
        return False, 'corner-degenerate'
    if uv0 is not None:
        base = np.asarray(uv0, dtype=np.float32).reshape(-1, 2)
        if base.shape == arr.shape and np.allclose(arr, base, atol=1e-4, rtol=0.0):
            return False, 'same-as-uv0'
    return True, 'ok'


def _extract_slot_uv(mesh, slot_idx, layer_name):
    import numpy as np

    ul = mesh.uv_layers.get(layer_name)
    if ul is None or len(mesh.loops) == 0 or len(mesh.polygons) == 0:
        return None
    loop_ids = [li for p in mesh.polygons if p.material_index == slot_idx for li in p.loop_indices]
    if not loop_ids:
        return None
    buf = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    ul.data.foreach_get('uv', buf)
    return buf.reshape(-1, 2)[np.asarray(loop_ids, dtype=np.int32)]


def resolve_backface_uv(mesh_parts, slot_idx):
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
        uv0_name = mesh.uv_layers[0].name
        if 'UV0' in mesh.uv_layers:
            uv0_name = 'UV0'
        uv0 = _extract_slot_uv(mesh, slot_idx, uv0_name)
        if uv0 is None:
            return '', '无法提取主 UV 数据'

        declared = str(mesh.get('zzz_texcoord3_uv', 'UV3') or 'UV3')
        found = ''
        if declared in mesh.uv_layers and declared != uv0_name:
            cand = _extract_slot_uv(mesh, slot_idx, declared)
            ok, _ = _validate_uv_array(cand, uv0)
            if ok:
                found = declared
        if not found and 'UV1' in mesh.uv_layers and 'UV2' in mesh.uv_layers and uv0_name not in ('UV1', 'UV2'):
            uv1 = _extract_slot_uv(mesh, slot_idx, 'UV1')
            uv2 = _extract_slot_uv(mesh, slot_idx, 'UV2')
            ok1, _ = _validate_uv_array(uv1, uv0)
            ok2, _ = _validate_uv_array(uv2, None)
            if ok1 and ok2:
                found = 'UV1'
        if not found:
            for ul in mesh.uv_layers:
                if ul.name == uv0_name:
                    continue
                cand = _extract_slot_uv(mesh, slot_idx, ul.name)
                ok, _ = _validate_uv_array(cand, uv0)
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
