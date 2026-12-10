# SPDX-License-Identifier: MIT
"""Own outline: hull shader (palette colour as emission) and geometry-nodes hull constants.

The hull width is a fraction of the frame, so the line keeps its screen width for any
camera distance or focal length. Colours are final linear values (no hidden gain).
"""
import bpy
from .toon_lib import G, layout_group

SHADER = 'ZZZ_Toon_Outline'
SHELL_ATTRIBUTE = 'ZZZ_OutlineShell'   # face bool, True on hull faces (read by the bridge's shell mask)
WIDTH_K = 0.0011    # frame fraction per addon width unit: 0.34 -> 0.0015 of the long frame side
WELD = 1e-5          # hull vertices closer than this are welded so the hull does not tear at split normals
SMALL_ISLAND = 0.0055 # connected pieces smaller than (this x frame size)^2 get no hull (stitches, tiny buttons)
DARK_K = 0.35        # the line is never brighter than DARK_K x the surface brightness (dark cloth keeps a darker line)
VIEW_PLANE_FACTOR = 0.75  # 描边挤出法线向相机视平面压平的权重（缓解斜角变细/断裂）
HAIR_Z_OFFSET = 0.0020    # 头发描边壳沿视线微后推系数（乘以画面尺度，减少额前碎发描边黑糊）
VERSION = '6'
C, I = 'NodeSocketColor', 'NodeSocketInt'
INS = [('Domain', I, 3), ('OtherDataTex', C, (1, 0, 0, 1))] + [
    ('OutlineColor' + (str(k) if k > 1 else ''), C, (0.05, 0.05, 0.05, 1)) for k in range(1, 6)]
INS_EXTRA = [('Base Color', C, (1, 1, 1, 1))]


def _find_owned_outline(owner):
    for ng in bpy.data.node_groups:
        if ng.bl_idname == 'ShaderNodeTree' and ng.get('zzz_toon_role') == SHADER and ng.get('zzz_owner') == owner:
            return ng
    cand = bpy.data.node_groups.get(SHADER)
    if cand is not None and cand.get('zzz_owner') in (None, owner):
        return cand
    return None


def shader_group(owner, name=SHADER):
    """Hull colour = palette entry of the material id. Domain 3 (body) picks the entry from
    OtherData.R (same id decode as ZZZ_Toon_Maps), every other domain uses OutlineColor."""
    ng = _find_owned_outline(owner)
    if ng is not None and ng.get('zzz_toon_version') == VERSION and ng.get('zzz_owner') == owner:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(name, 'ShaderNodeTree')
    ng.nodes.clear()
    ng.interface.clear()
    ng.interface.new_socket('Shader', in_out='OUTPUT', socket_type='NodeSocketShader')
    for sname, kind, default in INS + INS_EXTRA:
        sock = ng.interface.new_socket(sname, in_out='INPUT', socket_type=kind)
        sock.default_value = default
        if kind == I:
            sock.min_value, sock.max_value = 1, 3

    g = G(ng)
    fr_pal = g.frame('01 · Material ID Palette (5 Slots)', color=(0.24, 0.18, 0.14))
    fr_dark = g.frame('02 · Dark Surface Luma Clamp', color=(0.16, 0.20, 0.26))
    fr_lit = g.frame('03 · Lit-Side Dynamic Factor', color=(0.18, 0.24, 0.18))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_pal
    gi_p = g.sub_input(label='Palette Inputs')
    sp = g.n('ShaderNodeSeparateColor', label='Split OtherData.R')
    g.L(gi_p.outputs['OtherDataTex'], sp.inputs[0])
    f = g.math('MINIMUM', g.math('MAXIMUM', g.math('FLOOR', g.math('MULTIPLY', sp.outputs[0], 5.0)), 0.0), 4.0, label='ID Bucket (0..4)')
    palette = None
    for k, (sname, _, _) in enumerate(INS[2:]):
        w = g.math('COMPARE', f, float(5 - (k + 1)), 0.1, label=f'Match Slot {k + 1}')
        part = g.vmath('SCALE', gi_p.outputs[sname], w).outputs[0]
        palette = part if palette is None else g.vmath('ADD', palette, part).outputs[0]
    body = g.math('COMPARE', gi_p.outputs['Domain'], 3.0, 0.1, label='Is Body (Domain==3)')
    picked = g.mix(body, gi_p.outputs['OutlineColor'], palette, label='Picked Outline Color')

    g.parent_frame = fr_dark
    gi_d = g.sub_input(label='Base Color Input')
    # Keep the palette hue; only scale it down when the surface is darker than DARK_K x palette brightness.
    luma = (0.2126, 0.7152, 0.0722)
    base_l = g.math('MULTIPLY', g.vmath('DOT_PRODUCT', gi_d.outputs['Base Color'], luma).outputs['Value'], DARK_K, label='Surface Luma x 0.35')
    pal_l = g.math('ADD', g.vmath('DOT_PRODUCT', picked, luma).outputs['Value'], 1e-4, label='Palette Luma')
    ratio = g.math('MINIMUM', g.math('DIVIDE', base_l, pal_l), 1.0, clamp=True, label='Dark Clamp Ratio')

    g.parent_frame = fr_lit
    # 受光动态描边因子：迎光略亮、背光保留暗部收敛（若无 LightDirectionWS 属性则退化为 1.0）
    l_attr = g.n('ShaderNodeAttribute', attribute_type='GEOMETRY', attribute_name='LightDirectionWS', label='LightDirectionWS')
    o_geo = g.n('ShaderNodeNewGeometry')
    has_l = g.math('GREATER_THAN', g.vmath('LENGTH', l_attr.outputs['Vector']).outputs['Value'], 0.5, label='Has Light Attr')
    l_unit = g.vmath('NORMALIZE', l_attr.outputs['Vector']).outputs[0]
    ndotl = g.vmath('DOT_PRODUCT', o_geo.outputs['Normal'], l_unit).outputs['Value']
    hl = g.math('MULTIPLY_ADD', ndotl, 0.5, 0.5, clamp=True, label='Half-Lambert')
    lit_k = g.mix(has_l, 1.0, g.math('MULTIPLY_ADD', hl, 0.22, 0.78), kind='FLOAT', label='Lit Dynamic Scale [0.78..1.0]')
    em = g.n('ShaderNodeEmission', label='Outline Emission')
    g.L(g.vmath('SCALE', picked, g.math('MULTIPLY', ratio, lit_k), label='Final Outline Color').outputs[0], em.inputs['Color'])
    g.parent_frame = None

    g.L(em.outputs[0], go.inputs['Shader'])
    layout_group(ng, frame_order=[fr_pal, fr_dark, fr_lit], x_gap=110.0, y_pad=56.0, frame_gap=150.0)

    ng['zzz_toon_role'] = SHADER
    ng['zzz_toon_version'], ng['zzz_owner'] = VERSION, owner
    ng.use_fake_user = True
    return ng
