# SPDX-License-Identifier: MIT
"""自研描边外壳着色器（五段色板自发光）与几何节点描边常数定义。

描边宽度按画幅占比计算，在不同相机距离与焦距下保持稳定屏幕线宽；颜色为线性最终值。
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
VERSION = '8'
C, I, F = 'NodeSocketColor', 'NodeSocketInt', 'NodeSocketFloat'
INS = [('Domain', I, 3), ('OtherDataTex', C, (1, 0, 0, 1))] + [
    ('OutlineColor' + (str(k) if k > 1 else ''), C, (0.05, 0.05, 0.05, 1)) for k in range(1, 6)]
INS_EXTRA = [('Base Color', C, (1, 1, 1, 1)), ('Is Hair', F, 0.0)]


def _find_owned_outline(owner):
    if not owner:
        return None
    for ng in bpy.data.node_groups:
        if (ng.bl_idname == 'ShaderNodeTree' and ng.get('zzz_toon_role') == SHADER
                and ng.get('zzz_owner') == owner and ng.get('zzz_toon_version') == VERSION):
            return ng
    return None


def shader_group(owner, name=SHADER):
    """Hull colour = palette entry of the material id. Domain 3 (body) picks the entry from
    OtherData.R (same id decode as ZZZ_Toon_Maps), every other domain uses OutlineColor."""
    ng = _find_owned_outline(owner)
    if ng is not None:
        return ng
    ng = bpy.data.node_groups.new(name, 'ShaderNodeTree')
    ng.interface.new_socket('Shader', in_out='OUTPUT', socket_type='NodeSocketShader')
    for sname, kind, default in INS + INS_EXTRA:
        sock = ng.interface.new_socket(sname, in_out='INPUT', socket_type=kind)
        sock.default_value = default
        if kind == I:
            sock.min_value, sock.max_value = 1, 3
        elif sname == 'Is Hair':
            sock.min_value, sock.max_value = 0.0, 1.0

    g = G(ng)
    fr_pal = g.frame('01 · Material ID Palette (5 Slots)', color=(0.24, 0.18, 0.14))
    fr_dark = g.frame('02 · Dark Surface Luma Clamp', color=(0.16, 0.20, 0.26))
    fr_lit = g.frame('03 · Lit-Side Dynamic Factor', color=(0.18, 0.24, 0.18))
    fr_gate = g.frame('04 · 阴影门控与发片防穿插', color=(0.26, 0.18, 0.22))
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
    # 绝区零实机描边色曲线：pow(0.5 * OutlineColor, 1.5)，避免高饱和/浅色 OutlineColor 线框发白
    half_col = g.vmath('MAXIMUM', g.vmath('SCALE', picked, 0.5, label='0.5 x OutlineColor').outputs[0],
                       (0.0, 0.0, 0.0), label='Clamp >= 0').outputs[0]
    shaped_gm = g.n('ShaderNodeGamma', label='pow(0.5 * OutlineColor, 1.5)')
    shaped_gm.inputs['Gamma'].default_value = 1.5
    g.L(half_col, shaped_gm.inputs['Color'])
    shaped = shaped_gm.outputs[0]
    # 暗面亮度上限保护：表面暗于描边时按 DARK_K 等比收敛，防止深色衣物描边泛亮
    luma = (0.2126, 0.7152, 0.0722)
    base_l = g.math('MULTIPLY', g.vmath('DOT_PRODUCT', gi_d.outputs['Base Color'], luma).outputs['Value'], DARK_K, label='Surface Luma x 0.35')
    pal_l = g.math('ADD', g.vmath('DOT_PRODUCT', shaped, luma).outputs['Value'], 1e-4, label='Shaped Outline Luma')
    ratio = g.math('MINIMUM', g.math('DIVIDE', base_l, pal_l), 1.0, clamp=True, label='Dark Clamp Ratio')

    g.parent_frame = fr_lit
    # 受光动态描边因子：迎光略亮、背光收敛（近似实机 lerp(0.01, 1, 0.5 + 0.5*sat(N·L))，无属性时退化为 1.0）
    l_attr = g.n('ShaderNodeAttribute', attribute_type='GEOMETRY', attribute_name='LightDirectionWS', label='LightDirectionWS')
    o_geo = g.n('ShaderNodeNewGeometry')
    has_l = g.math('GREATER_THAN', g.vmath('LENGTH', l_attr.outputs['Vector']).outputs['Value'], 0.5, label='Has Light Attr')
    l_unit = g.vmath('NORMALIZE', l_attr.outputs['Vector']).outputs[0]
    # 描边壳面法线朝内翻转，取反还原表面外法线
    surf_n = g.vmath('SCALE', o_geo.outputs['Normal'], -1.0, label='Outward Surface Normal').outputs[0]
    ndotl = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', surf_n, l_unit).outputs['Value'], 0.0, clamp=True, label='sat(N·L)')
    lit_k = g.mix(has_l, 1.0, g.math('MULTIPLY_ADD', ndotl, 0.45, 0.55), kind='FLOAT', label='Lit Dynamic Scale [0.55..1.0]')
    outline_rgb = g.vmath('SCALE', shaped, g.math('MULTIPLY', ratio, lit_k), label='Final Outline Color').outputs[0]

    g.parent_frame = fr_gate
    gi_g = g.sub_input(label='Hair Gate Inputs')
    g_geo = g.n('ShaderNodeNewGeometry', label='TrueNormal / Incoming')
    # 发片穿插柔和渐隐：仅在头发外壳且存在 ZZZ_OutlineDir 求值属性时生效
    dir_attr = g.n('ShaderNodeAttribute', attribute_type='GEOMETRY', attribute_name='ZZZ_OutlineDir', label='ZZZ_OutlineDir')
    has_dir = g.math('GREATER_THAN', g.vmath('LENGTH', dir_attr.outputs['Vector']).outputs['Value'], 0.01, label='Has OutlineDir')
    vt = g.n('ShaderNodeVectorTransform', label='OutlineDir OBJ→WORLD')
    vt.vector_type = 'NORMAL'
    vt.convert_from = 'OBJECT'
    vt.convert_to = 'WORLD'
    g.L(dir_attr.outputs['Vector'], vt.inputs['Vector'])
    dir_ws = g.vmath('NORMALIZE', vt.outputs['Vector']).outputs[0]
    dir_dot = g.vmath('DOT_PRODUCT', dir_ws, g_geo.outputs['Incoming']).outputs['Value']
    tn_abs = g.math('ABSOLUTE', g.vmath('DOT_PRODUCT', g_geo.outputs['True Normal'], g_geo.outputs['Incoming']).outputs['Value'])
    risk = g.math('MULTIPLY', dir_dot, tn_abs, label='发片穿插风险值')
    mr = g.n('ShaderNodeMapRange', label='穿插渐隐 [0.43..0.84]')
    mr.interpolation_type = 'SMOOTHSTEP'
    mr.clamp = True
    mr.inputs['From Min'].default_value = 0.43
    mr.inputs['From Max'].default_value = 0.84
    mr.inputs['To Min'].default_value = 0.0
    mr.inputs['To Max'].default_value = 0.85
    g.L(risk, mr.inputs['Value'])
    hair_active = g.math('MULTIPLY', g.math('GREATER_THAN', gi_g.outputs['Is Hair'], 0.5), has_dir, label='Hair & Dir Active')
    fade_fac = g.math('MULTIPLY', mr.outputs['Result'], hair_active, clamp=True, label='Fade To Base')
    # 渐隐区间先把描边混回头发底色，超过 0.84 才切透明，避免硬切黑条/闪烁
    faded_rgb = g.mix(fade_fac, outline_rgb, gi_g.outputs['Base Color'], label='Hair Faded Outline')
    hair_hide = g.math('MULTIPLY', g.math('GREATER_THAN', risk, 0.84), hair_active, label='Hide Front Intersect')

    em = g.n('ShaderNodeEmission', label='Outline Emission')
    g.L(faded_rgb, em.inputs['Color'])
    lp = g.n('ShaderNodeLightPath', label='Light Path')
    hide_fac = g.math('MAXIMUM', lp.outputs['Is Shadow Ray'], hair_hide, clamp=True, label='Shadow Or Hair Hide')
    transp = g.n('ShaderNodeBsdfTransparent', label='Shadow Transparent')
    mix_sh = g.n('ShaderNodeMixShader', label='Shadow / Hair Gate')
    g.L(hide_fac, mix_sh.inputs['Fac'])
    g.L(em.outputs[0], mix_sh.inputs[1])
    g.L(transp.outputs[0], mix_sh.inputs[2])
    g.parent_frame = None

    g.L(mix_sh.outputs[0], go.inputs['Shader'])
    layout_group(ng, frame_order=[fr_pal, fr_dark, fr_lit, fr_gate], x_gap=110.0, y_pad=56.0, frame_gap=150.0)

    ng['zzz_toon_role'] = SHADER
    ng['zzz_toon_version'] = VERSION
    if owner:
        ng['zzz_owner'] = owner
    ng.use_fake_user = True
    return ng
