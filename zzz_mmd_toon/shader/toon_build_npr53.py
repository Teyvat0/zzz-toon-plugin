# SPDX-License-Identifier: MIT
"""为 Blender 5.3 原生 EEVEE NPR 管线构建模块化 ZZZ_Toon_Core 节点组。

采用「基底层 (Emission) + 逐灯三段明暗/投影增量 (LightAccumulation)」双路合成：
- 暗部底色、脸部 SDF/3D 椭球、眼睛与 HDR 自发光走基底层，多灯舞台不重复叠加；
- 身体/头发实时受光、VSM 阴影与高光增量走 ShaderNodeLightAccumulation。
"""
import bpy
from .toon_lib import G, layout_group
from .toon_core import NAME, NPR_EXTENSION_INPUTS, make_interface
from .hair_shadow import shade_fringe

SPEC_HAIR_INPUTS = [entry for entry in NPR_EXTENSION_INPUTS
                    if entry[0] == "Hair Controls" and not entry[1].startswith("Eye ")
                    and entry[1] not in ("Hair Shadow Tint", "Hair Light Tint", "Hair Color Curve")]

WHITE = (1, 1, 1, 1)
F, C, V = 'NodeSocketFloat', 'NodeSocketColor', 'NodeSocketVector'

NPR53_REQUIRED_NODES = (
    'ShaderNodeLightInfo',
    'ShaderNodeLightAccumulation',
    'ShaderNodeLightEvaluation',
    'ShaderNodeShadowRaycast',
)

STAGE_COLORS = {
    'stage1': (0.14, 0.20, 0.28),
    'stage2': (0.28, 0.21, 0.13),
    'stage3': (0.13, 0.24, 0.21),
    'stage4': (0.22, 0.16, 0.27),
}


# 镀铬金色（审计 D4）：0.49/1.45/0.87 曾写死在 _build_matcap_chrome 里。
# 插件在构建材质前按面板滑块覆盖此值；与着色器仓逐字节同步，改这里要同步 toon_build.py。
CHROME_HSV = (0.49, 1.45, 0.87)


def ensure_npr53_nodes(bpy_module=None):
    """校验当前 Blender 是否具备 5.3 原生 NPR 节点类型。"""
    types_obj = getattr(bpy_module, 'types', None) if bpy_module is not None else bpy.types
    missing = [t for t in NPR53_REQUIRED_NODES if types_obj is None or not hasattr(types_obj, t)]
    if missing:
        raise RuntimeError('ZZZ_Toon_Core (5.3 NPR) 缺少原生节点类型: ' + ', '.join(missing))


def _ensure_tree(name, reuse_existing):
    if reuse_existing:
        ng = bpy.data.node_groups.get(name)
        if ng is not None:
            ng.nodes.clear()
            return ng
    return bpy.data.node_groups.new(name, 'ShaderNodeTree')


def _sub_tree(base_name, suffix, reuse_existing, inputs, outputs):
    """创建或重置带固定端口的模块化辅助子组。"""
    target_name = base_name + suffix
    if reuse_existing:
        ng = bpy.data.node_groups.get(target_name)
        if ng is not None:
            ng.nodes.clear()
        else:
            ng = bpy.data.node_groups.new(target_name, 'ShaderNodeTree')
    else:
        ng = bpy.data.node_groups.new(target_name, 'ShaderNodeTree')
    ng.interface.clear()
    for sname, st, dv in inputs:
        s = ng.interface.new_socket(sname, in_out='INPUT', socket_type=st)
        if dv is not None:
            s.default_value = dv
    for sname, st in outputs:
        ng.interface.new_socket(sname, in_out='OUTPUT', socket_type=st)
    return ng


def _finalize_sub(ng, frame_order=None):
    layout_group(ng, frame_order=frame_order)
    return ng


# ---------------------------------------------------------------------------
# Stage 1: Entry Normalization, Albedo Prep, AO Contact Shadow, Normal Blend
# ---------------------------------------------------------------------------

def _build_entry(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_01_Entry', suffix, reuse_existing,
        inputs=[
            ('Model Scale', F, 1.0),
            ('Light Dir', V, (0.3, -0.6, 0.7)),
            ('Face Light Dir', V, (0.0, 0.0, 0.0)),
            ('Head Forward', V, (0.0, -1.0, 0.0)),
            ('Head Right', V, (-1.0, 0.0, 0.0)),
            ('Domain', F, 3.0),
        ],
        outputs=[
            ('Safe Scale', F),
            ('Light Dir', V),
            ('Face Light Dir', V),
            ('Head Forward', V),
            ('Head Right', V),
            ('Is Face', F),
            ('Is Eye', F),
            ('Not Eye', F),
        ],
    )
    g = G(ng)
    gi = g.sub_input(label='Entry Inputs')
    go = g.n('NodeGroupOutput')
    i, o = gi.outputs, go.inputs

    safe_scale = g.math('MAXIMUM', i['Model Scale'], 1e-4, label='Safe Scale >= 1e-4')
    light_dir = g.vmath('NORMALIZE', i['Light Dir'], label='Unit Light Dir').outputs[0]
    has_face_l = g.math('GREATER_THAN', g.vmath('LENGTH', i['Face Light Dir']).outputs['Value'], 0.5, label='Has Face Light')
    face_l_unit = g.vmath('NORMALIZE', i['Face Light Dir'], label='Unit Face Light').outputs[0]
    face_light_dir = g.vmath('NORMALIZE', g.mix(has_face_l, light_dir, face_l_unit, kind='VECTOR', label='Face Light Fallback')).outputs[0]
    head_fwd = g.vmath('NORMALIZE', i['Head Forward'], label='Unit Head Forward').outputs[0]
    head_right = g.vmath('NORMALIZE', i['Head Right'], label='Unit Head Right').outputs[0]
    face = g.math('COMPARE', i['Domain'], 1.0, 0.1, label='Is Face (Domain==1)')
    eye = g.math('COMPARE', i['Domain'], 2.0, 0.1, label='Is Eye (Domain==2)')
    noteye = g.math('SUBTRACT', 1.0, eye, label='Not Eye')

    g.L(safe_scale, o['Safe Scale'])
    g.L(light_dir, o['Light Dir'])
    g.L(face_light_dir, o['Face Light Dir'])
    g.L(head_fwd, o['Head Forward'])
    g.L(head_right, o['Head Right'])
    g.L(face, o['Is Face'])
    g.L(eye, o['Is Eye'])
    g.L(noteye, o['Not Eye'])
    return _finalize_sub(ng)


def _build_albedo_prep(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_02_AlbedoPrep', suffix, reuse_existing,
        inputs=[
            ('Base Color', C, WHITE),
            ('Head Forward', V, (0.0, -1.0, 0.0)),
            ('Head Right', V, (-1.0, 0.0, 0.0)),
            ('Is Face', F, 0.0),
            ('Not Eye', F, 1.0),
            ('Nose Line', F, 1.0),
            ('Nose Alpha', F, 1.0),
            ('Nose Front', F, 0.92),
            ('Nose Down', F, 0.62),
            ('Nose Color', C, (0.22, 0.08, 0.07, 1.0)),
            ('Albedo Purify', F, 0.0),
            ('Skin Mask', F, 0.0),
            ('Stocking Amount', F, 0.0),
            ('Stocking Density', F, 0.65),
            ('Stocking Skin Color', C, (0.85, 0.64, 0.56, 1.0)),
            ('Stocking Power', F, 2.2),
            ('Hair Color Curve', F, 1.),
            ('Cheek Fill', F, 0.),
        ],
        outputs=[('Base Color', C)],
    )
    g = G(ng)
    fr_nose = g.frame('01 · Nose Tip Line Gate', color=(0.18, 0.22, 0.28))
    fr_pur = g.frame('02 · Non-Skin Albedo Purify', color=(0.20, 0.24, 0.18))
    fr_stock = g.frame('03 · Stocking Fresnel Sheer', color=(0.24, 0.18, 0.24))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_nose
    gi_n = g.sub_input(label='Nose Inputs')
    gv = g.n('ShaderNodeNewGeometry', label='Incoming')
    up = g.vmath('NORMALIZE', g.vmath('CROSS_PRODUCT', gi_n.outputs['Head Right'], gi_n.outputs['Head Forward']).outputs[0], label='Head Up').outputs[0]
    d_f = g.vmath('DOT_PRODUCT', gv.outputs['Incoming'], gi_n.outputs['Head Forward'], label='View · Forward').outputs['Value']
    d_u = g.vmath('DOT_PRODUCT', gv.outputs['Incoming'], up, label='View · Up').outputs['Value']
    pitch_mix = g.smooth(g.math('SUBTRACT', 0.85, d_u, clamp=True), 0.0, 0.75, label='Pitch Weight')
    thr = g.mix(pitch_mix, gi_n.outputs['Nose Down'], gi_n.outputs['Nose Front'], kind='FLOAT', label='Nose View Threshold')
    seen = g.smooth(g.math('SUBTRACT', d_f, thr), 0.0, 0.02, label='Front Facing')
    nose = g.math('MULTIPLY', g.math('SUBTRACT', seen, gi_n.outputs['Nose Alpha'], clamp=True),
                  g.math('MULTIPLY', gi_n.outputs['Nose Line'], gi_n.outputs['Is Face']), label='Nose Line Mask')
    # 鼻线基于肤色 HSV 自适应染色（PS261 nose_hsv 公式 + 与 Nose Color 温和校准混合，避免不同肤色偏红或发灰）
    sep_hsv = g.n('ShaderNodeSeparateColor', label='Base HSV')
    sep_hsv.mode = 'HSV'
    g.L(gi_n.outputs['Base Color'], sep_hsv.inputs['Color'])
    v_term = g.math('SUBTRACT', 0.8, g.math('MULTIPLY', 0.2, g.math('SUBTRACT', g.math('ADD', 1.0, sep_hsv.outputs[2]), sep_hsv.outputs[1])), clamp=True)
    v_dark = g.math('MULTIPLY', sep_hsv.outputs[2], v_term, clamp=True, label='Nose V Dark')
    comb_hsv = g.n('ShaderNodeCombineColor', label='Adaptive Nose Base')
    comb_hsv.mode = 'HSV'
    g.L(sep_hsv.outputs[0], comb_hsv.inputs[0])
    g.L(sep_hsv.outputs[1], comb_hsv.inputs[1])
    g.L(v_dark, comb_hsv.inputs[2])
    nose_tint = g.mix(0.55, gi_n.outputs['Nose Color'], comb_hsv.outputs['Color'], label='Adaptive Nose Tint')
    base_nose = g.mix(nose, gi_n.outputs['Base Color'], nose_tint, label='Mix Nose Line')

    g.parent_frame = fr_pur
    gi_p = g.sub_input(label='Purify Inputs')
    base_lum = g.vmath('DOT_PRODUCT', base_nose, (0.2126, 0.7152, 0.0722), label='Luma').outputs['Value']
    purify_pow = g.math('MULTIPLY_ADD', base_lum, 0.2875, 1.4375, label='1.4375 + 0.2875*L')
    purify_gm = g.n('ShaderNodeGamma', label='Albedo Purify Gamma')
    g.L(base_nose, purify_gm.inputs['Color'])
    g.L(purify_pow, purify_gm.inputs['Gamma'])
    purify_fac = g.math('MULTIPLY', g.math('MULTIPLY', gi_p.outputs['Albedo Purify'],
                                           g.math('SUBTRACT', 1.0, gi_p.outputs['Skin Mask'], clamp=True)),
                        gi_p.outputs['Not Eye'], label='Non-Skin Purify Weight')
    out_pur = g.mix(purify_fac, base_nose, purify_gm.outputs[0], label='Purified Base Color')

    g.parent_frame = fr_stock
    gi_s = g.sub_input(label='Stocking Inputs')
    gv_s = g.n('ShaderNodeNewGeometry', label='View Normal & Incoming')
    ndotv = g.math('ABSOLUTE', g.vmath('DOT_PRODUCT', gv_s.outputs['Normal'], gv_s.outputs['Incoming']).outputs['Value'],
                   clamp=True, label='|N·V|')
    sheer_curve = g.math('POWER', g.math('MAXIMUM', ndotv, 1e-4), gi_s.outputs['Stocking Power'], label='Sheer Power')
    skin_bleed = g.math('MULTIPLY', g.math('SUBTRACT', 1.0, gi_s.outputs['Stocking Density'], clamp=True),
                        sheer_curve, clamp=True, label='Skin Bleed')
    edge_factor = g.math('MULTIPLY_ADD', sheer_curve, 0.35, 0.65, label='Edge Darken Factor')
    fabric_col = g.vmath('SCALE', out_pur, edge_factor, label='Darkened Fabric').outputs[0]
    skin_lit = g.vmath('SCALE', gi_s.outputs['Stocking Skin Color'],
                       g.math('MULTIPLY_ADD', sheer_curve, 0.15, 0.85), label='Lit Skin Underlay').outputs[0]
    sheen = g.math('MULTIPLY',
                   g.math('POWER', g.math('SUBTRACT', 1.0, ndotv, clamp=True), 3.0),
                   g.math('MULTIPLY', 0.12, g.math('MULTIPLY_ADD', gi_s.outputs['Stocking Density'], -0.4, 1.0)),
                   label='Fabric Sheen')
    stocking_blend = g.mix(skin_bleed, fabric_col, skin_lit, label='Fabric / Skin Blend')
    stocking_col = g.vmath('ADD', stocking_blend, g.vmath('SCALE', (1.0, 1.0, 1.0), sheen).outputs[0], label='Stocking + Sheen').outputs[0]
    stocking_amt = g.math('MULTIPLY', gi_s.outputs['Stocking Amount'], gi_s.outputs['Not Eye'], clamp=True, label='Stocking Gate')
    out_col = g.mix(stocking_amt, out_pur, stocking_col, label='Final Base Color')
    g.parent_frame = None

    gamma = g.n('ShaderNodeGamma', label='Hair Albedo Curve')
    g.L(out_col, gamma.inputs['Color'])
    protect = g.math('MULTIPLY', g.smooth(base_lum, .005, .06),
                     g.math('SUBTRACT', 1., g.smooth(base_lum, .50, .95)))
    g.L(g.mix(protect, 1., gi_s.outputs['Hair Color Curve'], kind='FLOAT'), gamma.inputs['Gamma'])
    cheek = g.math('MULTIPLY', gi_n.outputs['Cheek Fill'], gi_n.outputs['Is Face'])
    cheek = g.math('MULTIPLY', cheek, g.smooth(d_f, .35, 1.))
    filled = g.mix(cheek, gamma.outputs['Color'], g.vmath('MINIMUM', (1., 1., 1.),
                   g.vmath('SCALE', gamma.outputs['Color'], 1.22).outputs[0]).outputs[0])
    g.L(filled, go.inputs['Base Color'])
    return _finalize_sub(ng, frame_order=[fr_nose, fr_pur, fr_stock])


def _build_contact_shadow(suffix, reuse_existing):
    """近场 AmbientOcclusion 接触阴影（替代 Goo 的屏幕深度差方案）。"""
    ng = _sub_tree(
        '_ZZZ53_03_ContactShadow', suffix, reuse_existing,
        inputs=[('Model Scale', F, 1.0), ('Contact Strength', F, 1.0)],
        outputs=[('Contact Shadow', F)],
    )
    g = G(ng)
    gi = g.sub_input(label='Contact Shadow Inputs')
    go = g.n('NodeGroupOutput')

    ao = g.n('ShaderNodeAmbientOcclusion', label='Near-field AO')
    ao.inside = False
    ao.only_local = True
    ao.samples = 8
    dist = g.math('MAXIMUM', g.math('MULTIPLY', gi.outputs['Model Scale'], 0.02, label='AO Reach (0.02 x Model Scale)'),
                  1e-4, label='AO Distance')
    g.L(dist, ao.inputs['Distance'])
    occ = g.math('SUBTRACT', 1.0, ao.outputs['AO'], clamp=True, label='1 - AO')
    contact = g.math('MULTIPLY', occ, gi.outputs['Contact Strength'], clamp=True, label='Contact Shadow')
    g.L(contact, go.inputs['Contact Shadow'])
    return _finalize_sub(ng)


def _build_normal_blend(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_04_NormalBlend', suffix, reuse_existing,
        inputs=[('Normal', V, (0.0, 0.0, 0.0)), ('Normal Blend', F, 1.0)],
        outputs=[('Normal', V), ('Has Normal', F)],
    )
    g = G(ng)
    gi = g.sub_input(label='Normal Inputs')
    go = g.n('NodeGroupOutput')

    geo = g.n('ShaderNodeNewGeometry', label='Mesh Normal')
    has = g.math('GREATER_THAN', g.vmath('LENGTH', gi.outputs['Normal']).outputs['Value'], 0.5, label='Has Baked Normal')
    nb = g.math('MULTIPLY', has, gi.outputs['Normal Blend'], label='Effective Blend')
    nrm = g.vmath('NORMALIZE', g.mix(nb, geo.outputs['Normal'], gi.outputs['Normal'], kind='VECTOR', label='Blended Normal')).outputs[0]
    g.L(nrm, go.inputs['Normal'])
    g.L(has, go.inputs['Has Normal'])
    return _finalize_sub(ng)


# ---------------------------------------------------------------------------
# Stage 2: 5.3 Native Per-Light Evaluation, Face SDF, Shade Palette, Toon Bands
# ---------------------------------------------------------------------------

def _build_body_lighting(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_05_BodyLighting', suffix, reuse_existing,
        inputs=[
            ('Normal', V, (0.0, 0.0, 1.0)),
            ('Has Normal', F, 0.0),
            ('Light Dir', V, (0.3, -0.6, 0.7)),
            ('Base Color', C, WHITE),
            ('Contact Shadow', F, 0.0),
            ('Receive Shadow', F, 1.0),
            ('Shade Bias', F, 0.0),
            ('Shadow Softness', F, 2.0),
            ('Detail Dark', F, 0.15),
            ('Is Eye', F, 0.0),
            ('Skin Mask', F, 0.0),
        ],
        outputs=[
            ('T Body', F),
            ('T Preview', F),
            ('T Base', F),
            ('Base Color', C),
            ('Light Tint', C),
        ],
    )
    g = G(ng)
    fr_lit = g.frame('01 · 5.3 Per-Light Half-Lambert & Shadows', color=(0.24, 0.20, 0.14))
    fr_det = g.frame('02 · Static Preview & Normal Detail Darken', color=(0.24, 0.16, 0.14))
    go = g.n('NodeGroupOutput')

    # 逐灯支路：仅服务于 LightAccumulation（禁止流入非逐灯 Base/AOV）
    g.parent_frame = fr_lit
    gi_l = g.sub_input(label='Per-Light Inputs')
    le = g.n('ShaderNodeLightEvaluation', label='LightEval (Diffuse)')
    le.mode = 'DIFFUSE'
    g.L(gi_l.outputs['Normal'], le.inputs['Normal'])
    sr = g.n('ShaderNodeShadowRaycast', label='ShadowRaycast')
    g.L(gi_l.outputs['Shadow Softness'], sr.inputs['Softness'])
    li = g.n('ShaderNodeLightInfo', label='LightInfo')

    ndotl = g.vmath('DOT_PRODUCT', gi_l.outputs['Normal'], le.outputs['Direction'], label='Per-Light N·L').outputs['Value']
    hl = g.math('MULTIPLY_ADD', ndotl, 0.5, 0.5, label='Per-Light Half-Lambert')
    sep_sr = g.n('ShaderNodeSeparateColor', label='Shadow R')
    g.L(sr.outputs['Color'], sep_sr.inputs['Color'])
    sr_soft = g.mix(0.0, 1.0, sep_sr.outputs['Red'], kind='FLOAT', label='Cast Shadow Weight (0.0 Clean NPR)')
    lit = g.math('MULTIPLY', sr_soft, g.math('SUBTRACT', 1.0, gi_l.outputs['Contact Shadow']), label='Cast x Contact')
    recv = g.mix(gi_l.outputs['Receive Shadow'], 1.0, lit, kind='FLOAT', label='Receive Shadow Gate')
    # 双面布料背面温和压暗（仅作用于非皮肤、非眼部且受光的背面，使裙摆/袖口内衬自然落入浅阴影而不发黑）
    geo_l = g.n('ShaderNodeNewGeometry', label='Per-Light Backfacing')
    cloth_back_l = g.math(
        'MULTIPLY',
        g.math('MULTIPLY', geo_l.outputs['Backfacing'], g.math('SUBTRACT', 1.0, gi_l.outputs['Skin Mask'], clamp=True)),
        g.math('MULTIPLY', g.math('SUBTRACT', 1.0, gi_l.outputs['Is Eye'], clamp=True), g.math('MAXIMUM', gi_l.outputs['Receive Shadow'], 0.0, clamp=True)),
        label='Cloth Backface Gate',
    )
    eff_bias_l = g.math('MULTIPLY_ADD', cloth_back_l, -0.22, gi_l.outputs['Shade Bias'], label='Bias + Backface Darken')
    x = g.math('ADD', g.math('MULTIPLY', hl, recv), eff_bias_l, label='Body Term + Bias')
    t_body = g.mix(gi_l.outputs['Is Eye'], x, 2.0, kind='FLOAT', label='Eyes Force Lit (2.0)')

    mask_clamp = g.math('MINIMUM', le.outputs['Mask'], 1.0, clamp=True, label='Clamp Light Mask')
    light_tint = g.vmath('SCALE', li.outputs['Color'], mask_clamp, label='Light Color x Mask').outputs[0]

    # 静态支路：不依赖逐灯节点，供 Base 层、Detail Darken、AOV Rim 与 Color 输出端口使用
    g.parent_frame = fr_det
    gi_d = g.sub_input(label='Static Detail Inputs')
    geo = g.n('ShaderNodeNewGeometry', label='Mesh Normal')
    hl_map_s = g.math('MULTIPLY_ADD', g.vmath('DOT_PRODUCT', gi_d.outputs['Normal'], gi_d.outputs['Light Dir']).outputs['Value'], 0.5, 0.5, label='Static Map HL')
    hl_mesh_s = g.math('MULTIPLY_ADD', g.vmath('DOT_PRODUCT', geo.outputs['Normal'], gi_d.outputs['Light Dir']).outputs['Value'], 0.5, 0.5, label='Static Mesh HL')
    d_raw = g.math('SUBTRACT', hl_mesh_s, hl_map_s, label='Mesh - Map HL')
    dd = g.math('MULTIPLY', g.math('MULTIPLY', d_raw, 6.0, clamp=True),
                g.math('MULTIPLY', gi_d.outputs['Has Normal'], gi_d.outputs['Detail Dark']), label='Detail Weight')
    gm = g.n('ShaderNodeGamma', label='Detail Darken Gamma')
    g.L(gi_d.outputs['Base Color'], gm.inputs['Color'])
    g.L(g.math('MULTIPLY_ADD', dd, 1.5, 1.0), gm.inputs['Gamma'])

    lit_s = g.math('SUBTRACT', 1.0, gi_d.outputs['Contact Shadow'], label='Static Contact')
    recv_s = g.mix(gi_d.outputs['Receive Shadow'], 1.0, lit_s, kind='FLOAT', label='Static Receive Gate')
    cloth_back_s = g.math(
        'MULTIPLY',
        g.math('MULTIPLY', geo.outputs['Backfacing'], g.math('SUBTRACT', 1.0, gi_d.outputs['Skin Mask'], clamp=True)),
        g.math('MULTIPLY', g.math('SUBTRACT', 1.0, gi_d.outputs['Is Eye'], clamp=True), g.math('MAXIMUM', gi_d.outputs['Receive Shadow'], 0.0, clamp=True)),
        label='Static Backface Gate',
    )
    eff_bias_s = g.math('MULTIPLY_ADD', cloth_back_s, -0.22, gi_d.outputs['Shade Bias'], label='Static Bias + Backface')
    t_prev_raw = g.math('ADD', g.math('MULTIPLY', hl_map_s, recv_s), eff_bias_s, label='Static Preview Term')
    t_preview = g.mix(gi_d.outputs['Is Eye'], t_prev_raw, 2.0, kind='FLOAT', label='Preview Eyes Lit (2.0)')
    # 无光基底层：Receive Shadow=1 时阴影部分从纯暗部(0 + ShadeBias)起步，Receive Shadow=0 时保留常量亮部(1 + ShadeBias)
    t_base_body = g.math('ADD', g.math('SUBTRACT', 1.0, gi_d.outputs['Receive Shadow']), gi_d.outputs['Shade Bias'], label='Base Unlit Term')
    t_base = g.mix(gi_d.outputs['Is Eye'], t_base_body, 2.0, kind='FLOAT', label='Base Eyes Lit (2.0)')
    g.parent_frame = None

    g.L(t_body, go.inputs['T Body'])
    g.L(t_preview, go.inputs['T Preview'])
    g.L(t_base, go.inputs['T Base'])
    g.L(gm.outputs[0], go.inputs['Base Color'])
    g.L(light_tint, go.inputs['Light Tint'])
    return _finalize_sub(ng, frame_order=[fr_lit, fr_det])


def _build_face_sdf(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_06_FaceSDF', suffix, reuse_existing,
        inputs=[
            ('Face Light Dir', V, (0.3, -0.6, 0.7)),
            ('Head Forward', V, (0.0, -1.0, 0.0)),
            ('Head Right', V, (-1.0, 0.0, 0.0)),
            ('Head Center', V, (0.0, 0.0, 1.4)),
            ('Normal', V, (0.0, 0.0, 1.0)),
            ('Safe Scale', F, 1.0),
            ('Face SDF', F, 0.5),
            ('Face SDF Mirror', F, 0.5),
            ('Face Edge', F, 0.0),
            ('Face Edge Mirror', F, 0.0),
            ('Face Soft', F, 0.05),
            ('Nose Shade', F, 1.0),
            ('Face Bias', F, 0.0),
            ('Face Shadow', F, 1.0),
            ('Light Edge', F, 0.665),
            ('Contact Shadow', F, 0.0),
            ('Receive Shadow', F, 1.0),
            ('Is Face', F, 0.0),
            ('Face Mask', F, 1.0),
            ('Face Normal Mix', F, 0.0),
            ('Face Ellipsoid Blend', F, 0.88),
        ],
        outputs=[('T Face', F), ('Face Soft Out', F), ('Face Region', F)],
    )
    g = G(ng)
    fr_ang = g.frame('01 · Head-Space Light Angle', color=(0.24, 0.19, 0.14))
    fr_nose = g.frame('02 · Mirror SDF & Nose Edge Sharp', color=(0.26, 0.16, 0.15))
    fr_3d = g.frame('03 · 3D Head-Ellipsoid Fallback (No SDF)', color=(0.20, 0.18, 0.24))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_ang
    gi_a = g.sub_input(label='Angle Inputs')
    dR = g.vmath('DOT_PRODUCT', gi_a.outputs['Face Light Dir'], gi_a.outputs['Head Right'], label='Light · Right').outputs['Value']
    dF = g.math('MULTIPLY', g.vmath('DOT_PRODUCT', gi_a.outputs['Face Light Dir'], gi_a.outputs['Head Forward']).outputs['Value'], -1.0, label='Light · (-Fwd)')
    ang = g.math('DIVIDE', g.math('ARCTAN2', dR, dF), 3.14159265, label='Norm Azimuth')
    side = g.math('GREATER_THAN', dR, 0.0, label='Light Side (>0)')
    thr_a = g.math('MULTIPLY', g.math('SUBTRACT', 1.0, g.math('ABSOLUTE', ang)), gi_a.outputs['Face Shadow'], label='Angle Threshold')

    g.parent_frame = fr_nose
    gi_n = g.sub_input(label='SDF Inputs')
    sdf = g.mix(side, gi_n.outputs['Face SDF'], gi_n.outputs['Face SDF Mirror'], kind='FLOAT', label='Mirrored SDF')
    gsel = g.mix(side, gi_n.outputs['Face Edge'], gi_n.outputs['Face Edge Mirror'], kind='FLOAT', label='Mirrored Face Edge')
    kk = g.math('MULTIPLY', g.math('SUBTRACT', gsel, 0.5), 2.5, clamp=True, label='Nose/Lip Mask')
    s_k = g.mix(kk, gi_n.outputs['Face Soft'], 0.025, kind='FLOAT', label='Sharp Nose Softness')
    inv_k = g.math('DIVIDE', 1.0, g.math('MULTIPLY_ADD', s_k, 4.0, 1.0))
    inv_0 = g.math('DIVIDE', 1.0, g.math('MULTIPLY_ADD', gi_n.outputs['Face Soft'], 4.0, 1.0))
    r_c = g.math('SUBTRACT', g.math('MULTIPLY', sdf, 1.2), 0.6)
    inv = g.mix(gi_n.outputs['Nose Shade'], inv_0, inv_k, kind='FLOAT', label='Nose Shade Blend')
    thr = g.math('ADD', g.math('MULTIPLY', r_c, inv), 0.6, label='Painted SDF Threshold')
    d = g.math('SUBTRACT', g.math('ADD', thr, gi_n.outputs['Face Bias']), thr_a)
    tface = g.math('ADD', d, gi_n.outputs['Light Edge'], label='T Face Raw')
    tf_sdf = g.math('SUBTRACT', tface, g.math('MULTIPLY', gi_n.outputs['Contact Shadow'],
                                              g.math('MULTIPLY', gi_n.outputs['Receive Shadow'], 0.5)), label='T Face SDF')
    soft_sdf = g.mix(kk, gi_n.outputs['Face Soft'], 0.03, kind='FLOAT', label='Face Soft SDF')
    fmask = g.math('MULTIPLY', gi_n.outputs['Is Face'], gi_n.outputs['Face Mask'], label='Face Region Mask')

    g.parent_frame = fr_3d
    gi_e = g.sub_input(label='3D Face Inputs')
    geo = g.n('ShaderNodeNewGeometry', label='Face Pos')
    head_up = g.vmath('NORMALIZE', g.vmath('CROSS_PRODUCT', gi_e.outputs['Head Right'], gi_e.outputs['Head Forward']).outputs[0], label='Head Up').outputs[0]
    rel = g.vmath('SUBTRACT', geo.outputs['Position'], gi_e.outputs['Head Center'], label='Rel to HeadCenter').outputs[0]
    dx = g.vmath('DOT_PRODUCT', rel, gi_e.outputs['Head Right'], label='Rel · Right').outputs['Value']
    dy = g.vmath('DOT_PRODUCT', rel, gi_e.outputs['Head Forward'], label='Rel · Fwd').outputs['Value']
    dz = g.vmath('DOT_PRODUCT', rel, head_up, label='Rel · Up').outputs['Value']
    dy_pos = g.math('MULTIPLY_ADD', g.math('MAXIMUM', dy, 0.0), 0.78, g.math('MULTIPLY', gi_e.outputs['Safe Scale'], 0.03), label='Ellipsoid Front Bias')
    vec_r = g.vmath('SCALE', gi_e.outputs['Head Right'], dx).outputs[0]
    vec_f = g.vmath('SCALE', gi_e.outputs['Head Forward'], dy_pos).outputs[0]
    vec_u = g.vmath('SCALE', head_up, g.math('MULTIPLY', dz, 0.35)).outputs[0]
    n_ellip = g.vmath('NORMALIZE', g.vmath('ADD', g.vmath('ADD', vec_r, vec_f).outputs[0], vec_u).outputs[0], label='Head Ellipsoid Normal').outputs[0]
    n_face = g.vmath('NORMALIZE', g.mix(gi_e.outputs['Face Ellipsoid Blend'], gi_e.outputs['Normal'], n_ellip, kind='VECTOR', label='Blended Face Normal')).outputs[0]
    lu = g.vmath('DOT_PRODUCT', gi_e.outputs['Face Light Dir'], head_up, label='Light · Up').outputs['Value']
    l_flat = g.vmath('NORMALIZE', g.vmath('SUBTRACT', gi_e.outputs['Face Light Dir'],
                                          g.vmath('SCALE', head_up, g.math('MULTIPLY', lu, 0.70)).outputs[0]).outputs[0], label='Flattened Face Light').outputs[0]
    hl_3d = g.math('MULTIPLY_ADD', g.vmath('DOT_PRODUCT', n_face, l_flat, label='Face 3D N·L').outputs['Value'], 0.5, 0.5, label='3D Half-Lambert')
    t3d_raw = g.math('ADD', g.mix(gi_e.outputs['Face Shadow'], 1.0, hl_3d, kind='FLOAT', label='Face Shadow Gate'), gi_e.outputs['Face Bias'], label='T Face 3D Raw')
    tf_3d = g.math('SUBTRACT', t3d_raw, g.math('MULTIPLY', gi_e.outputs['Contact Shadow'],
                                               g.math('MULTIPLY', gi_e.outputs['Receive Shadow'], 0.5)), label='T Face 3D - Contact')
    tf = g.mix(gi_e.outputs['Face Normal Mix'], tf_sdf, tf_3d, kind='FLOAT', label='Select SDF vs 3D Face')
    soft_f = g.mix(gi_e.outputs['Face Normal Mix'], soft_sdf, gi_e.outputs['Face Soft'], kind='FLOAT', label='Select Face Soft')
    g.parent_frame = None

    g.L(tf, go.inputs['T Face'])
    g.L(soft_f, go.inputs['Face Soft Out'])
    g.L(fmask, go.inputs['Face Region'])
    return _finalize_sub(ng, frame_order=[fr_ang, fr_nose, fr_3d])


def _build_shade_palette(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_07_ShadePalette', suffix, reuse_existing,
        inputs=[
            ('Safe Scale', F, 1.0),
            ('Shallow Tint', C, (0.78, 0.66, 0.72, 1.0)),
            ('Deep Tint', C, (0.52, 0.42, 0.55, 1.0)),
            ('Shade Gain', F, 1.0),
            ('Lit Bleed', F, 0.0),
        ],
        outputs=[('Shallow', C), ('Deep', C), ('Lit Base', C)],
    )
    g = G(ng)
    gi = g.sub_input(label='Palette Inputs')
    go = g.n('NodeGroupOutput')
    i, o = gi.outputs, go.inputs

    cd = g.n('ShaderNodeCameraData', label='Camera View Z')
    far_k = g.math('MULTIPLY', g.math('DIVIDE', cd.outputs['View Z Depth'], i['Safe Scale']), 0.437, clamp=True, label='Distance Factor')

    def hue_only(col, tag):
        avg = g.vmath('DOT_PRODUCT', col, (1 / 3, 1 / 3, 1 / 3), label=f'{tag} Avg').outputs['Value']
        inv = g.math('DIVIDE', 1.0, g.math('MAXIMUM', avg, 0.05))
        return g.vmath('SCALE', col, inv, label=f'{tag} Pure Hue').outputs[0]

    shc = g.mix(far_k, hue_only(i['Shallow Tint'], 'Shallow'), i['Shallow Tint'], label='Shallow Distance Mix')
    dpc = g.mix(far_k, hue_only(i['Deep Tint'], 'Deep'), i['Deep Tint'], label='Deep Distance Mix')
    sh = g.vmath('SCALE', shc, g.math('MULTIPLY', i['Shade Gain'], 0.791), label='Shallow x 0.791').outputs[0]
    dp = g.vmath('SCALE', dpc, g.math('MULTIPLY', i['Shade Gain'], 0.61), label='Deep x 0.61').outputs[0]
    lit_base = g.mix(i['Lit Bleed'], WHITE, sh, label='Lit Bleed Base')

    g.L(sh, o['Shallow'])
    g.L(dp, o['Deep'])
    g.L(lit_base, o['Lit Base'])
    return _finalize_sub(ng)


def _build_toon_bands(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_08_ToonBands', suffix, reuse_existing,
        inputs=[
            ('T', F, 1.0),
            ('Base Color', C, WHITE),
            ('Contact Shadow', F, 0.0),
            ('Softness', F, 0.03),
            ('Light Edge', F, 0.665),
            ('Shadow Depth', F, 0.33),
            ('Shallow', C, (0.6, 0.5, 0.55, 1.0)),
            ('Deep', C, (0.3, 0.25, 0.33, 1.0)),
            ('Lit Base', C, WHITE),
            ('Glow Amount', F, 1.0),
            ('Terminator Glow', C, (1.0, 0.88, 0.8, 1.0)),
            ('Is Face', F, 0.0),
            ('Hair Shadow Tint', C, WHITE),
            ('Hair Light Tint', C, WHITE),
            ('Additional Band', F, 0.),
            ('Skin Protection', F, 0.),
            ('Skin Mask', F, 0.),
        ],
        outputs=[('Lit', C), ('S2', F)],
    )
    g = G(ng)
    fr_step = g.frame('01 · Lit / Shallow / Deep Transitions', color=(0.24, 0.19, 0.13))
    fr_glow = g.frame('02 · Terminator Glow & Albedo Mul', color=(0.26, 0.17, 0.13))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_step
    gi_s = g.sub_input(label='Band Inputs')
    e, s = gi_s.outputs['Light Edge'], gi_s.outputs['Softness']
    lo = g.math('SUBTRACT', e, s)
    hi = g.math('ADD', e, s)
    s1 = g.smooth(gi_s.outputs['T'], lo, hi, label='Lit Mask (S1)')
    e2 = g.math('SUBTRACT', e, gi_s.outputs['Shadow Depth'], label='Deep Edge')
    s2_raw = g.smooth(gi_s.outputs['T'], g.math('SUBTRACT', e2, s), g.math('ADD', e2, s), label='Shallow Mask (S2 Raw)')
    s2_face = g.math('MAXIMUM', s2_raw, g.math('SUBTRACT', 1.0, gi_s.outputs['Contact Shadow']), label='Face Contact Deep')
    s2 = g.mix(gi_s.outputs['Is Face'], s2_raw, s2_face, kind='FLOAT', label='Effective S2')

    g.parent_frame = fr_glow
    gi_g = g.sub_input(label='Glow & Tint Inputs')
    tint = g.mix(s2, gi_g.outputs['Deep'], gi_g.outputs['Shallow'], label='Shallow/Deep Blend')
    far2 = g.smooth(gi_g.outputs['T'], hi, g.math('ADD', hi, g.math('MULTIPLY', s, 2.0)), label='Lit Inner Mask')
    sss = g.math('MULTIPLY', g.math('MULTIPLY', s1, g.math('SUBTRACT', 1.0, far2)), gi_g.outputs['Glow Amount'], label='Terminator Band')
    litc = g.mix(sss, gi_g.outputs['Lit Base'], gi_g.outputs['Terminator Glow'], label='Lit + Warm Glow')
    tint = g.vmath('MULTIPLY', tint, gi_g.outputs['Hair Shadow Tint']).outputs[0]
    litc = g.vmath('MULTIPLY', litc, gi_g.outputs['Hair Light Tint']).outputs[0]
    tint = g.mix(s1, tint, litc, label='Final Shade Tint')
    inner = g.smooth(gi_g.outputs['T'], g.math('ADD', hi, .025), g.math('ADD', hi, .16))
    amount = g.math('MULTIPLY', gi_g.outputs['Additional Band'], g.math('MULTIPLY', inner, .20))
    tint = g.mix(amount, tint, WHITE, label='Additional Highlight Band')
    protect = g.math('MULTIPLY', gi_g.outputs['Skin Protection'],
                     g.math('MAXIMUM', gi_g.outputs['Skin Mask'], gi_g.outputs['Is Face']))
    tint = g.mix(protect, tint, g.vmath('MAXIMUM', tint, (.36, .30, .29)).outputs[0])
    lit = g.vmath('MULTIPLY', gi_g.outputs['Base Color'], tint, label='Albedo x Shade Tint').outputs[0]
    g.parent_frame = None

    g.L(lit, go.inputs['Lit'])
    g.L(s2, go.inputs['S2'])
    return _finalize_sub(ng, frame_order=[fr_step, fr_glow])


# ---------------------------------------------------------------------------
# Stage 3: Specular & Hair Strands, Fresnel Silhouette Rim, MatCap & Chrome
# ---------------------------------------------------------------------------

def _build_specular(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_09_Specular', suffix, reuse_existing,
        inputs=[
            ('Normal', V, (0.0, 0.0, 1.0)),
            ('Base Color', C, WHITE),
            ('Not Eye', F, 1.0),
            ('Light Dir', V, (0.3, -0.6, 0.7)),
            ('Face Light Dir', V, (0.3, -0.6, 0.7)),
            ('Safe Scale', F, 1.0),
            ('Head Center', V, (0.0, 0.0, 1.4)),
            ('Head Sphere', F, 0.28),
            ('Hair Spec', F, 0.0),
            ('Hair Soft', F, 0.5),
            ('Glossiness', F, 0.5),
            ('Spec Size', F, 0.6),
            ('Spec Soft', F, 0.1),
            ('Spec Mask', F, 0.0),
            ('Metal', F, 0.0),
            ('Spec Color', C, WHITE),
            ('Face Spec Mask', F, 0.0),
            ('Face Spec Strength', F, 0.06),
            ('Face Region', F, 0.0),
            ('Head Forward', V, (0, -1, 0)),
            ('Head Right', V, (-1, 0, 0)),
            ('Material Anisotropy', F, 0.),
        ] + [(name, kind, default) for _, name, kind, default, _, _ in SPEC_HAIR_INPUTS],
        outputs=[('Body Spec', C), ('Face Spec', C), ('Hair Debug Color', C), ('Hair Debug On', F)],
    )
    g = G(ng)
    fr_sph = g.frame('01 · Head Sphere Hair Normal', color=(0.14, 0.22, 0.20))
    fr_glo = g.frame('02 · Glossy Body / Metal Lobe', color=(0.14, 0.24, 0.22))
    fr_har = g.frame('03 · Hair Strands & Face Specular', color=(0.15, 0.24, 0.18))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_sph
    gi_s = g.sub_input(label='Sphere Normal Inputs')
    geo = g.n('ShaderNodeNewGeometry')
    head = gi_s.outputs
    right, forward = head['Head Right'], head['Head Forward']
    up = g.vmath('CROSS_PRODUCT', right, forward).outputs[0]
    delta = g.vmath('SUBTRACT', geo.outputs['Position'], head['Head Center']).outputs[0]
    coordinates = g.n('ShaderNodeCombineXYZ', label='Head-local Position')
    for index, axis in enumerate((right, forward, up)):
        g.L(g.vmath('DOT_PRODUCT', delta, axis).outputs['Value'], coordinates.inputs[index])
    offset = g.vmath('SCALE', head['Hair Offset'], head['Safe Scale']).outputs[0]
    local = g.vmath('SUBTRACT', coordinates.outputs[0], offset).outputs[0]
    axes = g.vmath('MAXIMUM', head['Hair Ellipsoid'], (.1, .1, .1)).outputs[0]
    ellipsoid = g.vmath('DIVIDE', local, axes).outputs[0]
    dist = g.vmath('LENGTH', ellipsoid).outputs['Value']
    gradient = g.vmath('DIVIDE', ellipsoid, axes).outputs[0]
    xyz = g.n('ShaderNodeSeparateXYZ')
    g.L(gradient, xyz.inputs[0])
    radial = [g.vmath('SCALE', axis, xyz.outputs[index]).outputs[0]
              for index, axis in enumerate((right, forward, up))]
    dhn = g.vmath('NORMALIZE', g.vmath('ADD', radial[0],
                  g.vmath('ADD', radial[1], radial[2]).outputs[0]).outputs[0],
                  label='Head Ellipsoid Normal').outputs[0]
    rng = g.math('MULTIPLY', gi_s.outputs['Head Sphere'], gi_s.outputs['Safe Scale'])
    fade = g.math('MAXIMUM', g.math('MULTIPLY', gi_s.outputs['Safe Scale'], 0.05), 1e-4)
    sphere = g.math('SUBTRACT', 1.0, g.math('DIVIDE', g.math('SUBTRACT', dist, rng), fade), clamp=True)
    sphere_on = g.math('GREATER_THAN', gi_s.outputs['Head Sphere'], 1e-4)
    hair_on = g.math('GREATER_THAN', gi_s.outputs['Hair Spec'], 0.001, label='Hair Model Active')
    # 只保留约 58% 发丝细节法线（_LightTex），使丝带高光沿发束产生自然锯齿而非光滑塑料条
    sphere_fac = g.math('MULTIPLY', g.math('MULTIPLY', sphere, sphere_on), g.math('MULTIPLY', hair_on, 0.42), label='Head Sphere Weight')
    ns = g.vmath('NORMALIZE', g.mix(sphere_fac, gi_s.outputs['Normal'], dhn, kind='VECTOR', label='Spec Normal')).outputs[0]

    g.parent_frame = fr_glo
    gi_g = g.sub_input(label='Glossy Lobe Inputs')
    gl = g.n('ShaderNodeBsdfGlossy', label='Glossy Lobe')
    rough_raw = g.math('MULTIPLY_ADD', gi_g.outputs['Glossiness'], -0.85, 1.0)
    rough = g.math('MAXIMUM', g.math('MINIMUM', rough_raw, 0.95), 0.08, label='Roughness [0.08..0.95]')
    g.L(rough, gl.inputs['Roughness'])
    g.L(gi_g.outputs['Material Anisotropy'], gl.inputs['Anisotropy'])
    g.L(ns, gl.inputs['Normal'])
    rgb = g.n('ShaderNodeShaderToRGB')
    g.L(gl.outputs[0], rgb.inputs[0])
    v = g.n('ShaderNodeRGBToBW')
    g.L(rgb.outputs[0], v.inputs[0])
    thr = g.math('SUBTRACT', 1.2, g.math('MULTIPLY', gi_g.outputs['Spec Size'], 1.1))
    sp_b = g.smooth(v.outputs[0], thr, g.math('ADD', thr, gi_g.outputs['Spec Soft']), label='Body/Metal Spec Step')
    sp_b = g.math('MULTIPLY', sp_b, gi_g.outputs['Spec Mask'])

    g.parent_frame = fr_har
    gi_h = g.sub_input(label='Hair & Face Inputs')
    H = g.vmath('NORMALIZE', g.vmath('ADD', gi_h.outputs['Light Dir'], geo.outputs['Incoming']).outputs[0], label='Half Vector').outputs[0]
    nl = g.vmath('DOT_PRODUCT', ns, gi_h.outputs['Light Dir']).outputs['Value']
    nh = g.vmath('DOT_PRODUCT', ns, H).outputs['Value']
    # Kajiya-Kay 头发丝带高光（天使环）：沿头垂方向构造发丝切线，叠加 Spec Mask 微扰。
    # 深发安全：切线退化点做极点衰减，高光色只由发色乘性提亮，绝不混入白色底光。
    up_dot_n = g.vmath('DOT_PRODUCT', (0.0, 0.0, 1.0), ns, label='Up · N').outputs['Value']
    t_proj = g.vmath('SUBTRACT', (0.0, 0.0, 1.0), g.vmath('SCALE', ns, up_dot_n).outputs[0], label='Hair Tangent Raw').outputs[0]
    t_safe = g.vmath('ADD', t_proj, (0.0, 0.001, 0.0)).outputs[0]
    t_unit = g.vmath('NORMALIZE', t_safe, label='Hair Tangent Unit').outputs[0]
    t_shift = g.math('MULTIPLY_ADD', gi_h.outputs['Spec Mask'], 0.14, -0.34, label='Ribbon Tangent Shift')
    t_bent = g.vmath('NORMALIZE', g.vmath('ADD', t_unit, g.vmath('SCALE', ns, t_shift).outputs[0]).outputs[0], label='Shifted Hair Tangent').outputs[0]
    tdh = g.vmath('DOT_PRODUCT', t_bent, H, label='T · H').outputs['Value']
    sin_th = g.math('SQRT', g.math('MAXIMUM', g.math('SUBTRACT', 1.0, g.math('MULTIPLY', tdh, tdh)), 0.0), label='sin(T, H)')
    # 主窄丝带：指数 36→56、下限 0.32→0.45，让天使环收成一道干净的弧而不是大片半透明灰
    band_sharp = g.smooth(
        g.math('POWER', sin_th, g.math('DIVIDE', 56.0, gi_h.outputs['Hair Width']), label='Ribbon Core Power'),
        0.45,
        g.math('MULTIPLY_ADD', gi_h.outputs['Hair Soft'], 0.30, 0.62),
        label='Hair Ribbon Band',
    )
    # 次级丝绸光晕：系数 0.10→0.02、指数 10→28，只留一丝过渡，杜绝雾白糊面
    band_soft = g.math('MULTIPLY', g.math('POWER', sin_th, 28.0), 0.02, label='Hair Silk Sheen')
    # 头顶极点衰减：法线朝上（俯视头顶、狐耳顶面）时切线退化，按 |Up·N| 直接淡出，只在侧面发束弧面留环
    pole_fade = g.math(
        'SUBTRACT', 1.0,
        g.smooth(g.math('ABSOLUTE', up_dot_n, label='|Up · N|'), 0.62, 0.90),
        label='Hair Top Pole Fade',
    )
    lit_gate = g.smooth(nl, 0.0, 0.38, label='Hair Lit Gate')
    nh_gate = g.smooth(nh, 0.35, 0.75, label='Hair Front-Facing Gate')
    mask_boost = g.math('MULTIPLY_ADD', gi_h.outputs['Spec Mask'], 0.35, 1.0, label='Strand Detail Boost')
    # 分缕切分：沿副切线方向做低频起伏，把连续长条打碎成有锯齿、有分缕感的发束高光
    hair_binorm = g.vmath('CROSS_PRODUCT', ns, t_bent, label='Hair Binormal').outputs[0]
    strand_coord = g.vmath('DOT_PRODUCT', geo.outputs['Position'], hair_binorm, label='Strand Coord').outputs['Value']
    strand_freq = g.math('MULTIPLY_ADD', gi_h.outputs['Spec Mask'], 18.0, 26.0, label='Strand Frequency')
    strand_wave = g.math('SINE', g.math('MULTIPLY', strand_coord, strand_freq), label='Strand Wave')
    strand_gain = g.math('MULTIPLY_ADD', strand_wave, 0.18, 0.82, label='Strand Gain')
    hs = g.math(
        'MULTIPLY',
        g.math('MULTIPLY', g.math('ADD', band_sharp, band_soft), g.math('MULTIPLY', lit_gate, nh_gate)),
        g.math('MULTIPLY', g.math('MULTIPLY', mask_boost, pole_fade),
               g.math('MULTIPLY', strand_gain, gi_h.outputs['Hair Spec'])),
        label='Hair Ribbon Strength',
    )
    hair = gi_h.outputs
    mode = hair['Hair Mode']
    automatic = g.math('LESS_THAN', mode, .5)
    forced_sphere = g.math('COMPARE', mode, 1.0, .1)
    painted = g.math('MULTIPLY', hair['Painted Hair'], g.math('MAXIMUM', automatic, forced_sphere))
    use_sphere = g.math('MAXIMUM', forced_sphere, g.math('GREATER_THAN', hair['Sphere Shape'], .5))
    radius = g.math('MULTIPLY', rng, hair['Hair Segment Radius'])
    reach = g.smooth(dist, radius, g.math('ADD', radius, fade))
    range_mask = g.math('MULTIPLY', g.math('SUBTRACT', 1.0, reach), sphere_on)
    radial_half = g.vmath('DOT_PRODUCT', dhn, H).outputs['Value']
    alignment = g.math('MULTIPLY_ADD', radial_half, .5, .5)
    width = g.math('MULTIPLY', hair['Hair Range'], hair['Hair Width'], clamp=True)
    shaped = g.math('MULTIPLY', alignment, g.math('MULTIPLY', range_mask, width))
    cut = g.math('SUBTRACT', g.math('ADD', hair['Spec Mask'], shaped), 1.0)
    shape_mask = g.smooth(cut, 0., hair['Hair Segment Softness'], label='Painted Sphere Cut')
    threshold = g.math('SUBTRACT', 1.0, width)
    rough_nh = g.math('POWER', g.math('MAXIMUM', nh, 0.),
                      g.math('MULTIPLY_ADD', hair['Glossiness'], 12., 1.))
    toon_mask = g.math('MULTIPLY', hair['Spec Mask'], g.smooth(rough_nh, threshold,
                       g.math('ADD', threshold, hair['Hair Segment Softness'])))
    game_mask = g.mix(use_sphere, toon_mask, shape_mask, kind='FLOAT')
    game_spec = g.math('MULTIPLY', game_mask, g.math('MULTIPLY', lit_gate, hair['Hair Spec']))
    game_spec = g.math('MULTIPLY', game_spec, g.mix(use_sphere, hair['Hair Game Strength'],
                       hair['Hair Sphere Strength'], kind='FLOAT'))
    final_hair = g.math('MULTIPLY', g.mix(painted, hs, game_spec, kind='FLOAT'),
                        g.math('LESS_THAN', mode, 2.5))
    sp = g.math('MULTIPLY', g.mix(hair_on, sp_b, final_hair, kind='FLOAT', label='Select Body/Hair Spec'), hair['Not Eye'])
    debug = 0.0
    for index, value in enumerate((hair['Hair Material ID'], hair['Spec Mask'], range_mask,
                                   game_mask, final_hair), start=1):
        debug = g.mix(g.math('COMPARE', hair['Hair Debug'], index, .1), debug, value, kind='FLOAT')
    g.L(debug, go.inputs['Hair Debug Color'])
    g.L(g.math('MULTIPLY', hair_on, g.math('GREATER_THAN', hair['Hair Debug'], .5)), go.inputs['Hair Debug On'])
    # 非头发走介电/金属高光色；头发只用发色乘性提亮（上限约 1.9x+0.05），Spec Color 只贡献 12% 轻微色相
    body_col = g.mix(gi_h.outputs['Metal'], gi_h.outputs['Spec Color'], gi_h.outputs['Base Color'], label='Dielectric vs Metal Tint')
    hair_lift = g.vmath('ADD', g.vmath('SCALE', gi_h.outputs['Base Color'], 1.35).outputs[0],
                        (0.02, 0.02, 0.02), label='Hair Base Lift').outputs[0]
    hair_cap = g.vmath('ADD', g.vmath('SCALE', gi_h.outputs['Base Color'], 1.90).outputs[0],
                       (0.05, 0.05, 0.05), label='Hair Lift Cap').outputs[0]
    hair_capped = g.vmath('MINIMUM', hair_lift, hair_cap, label='Hair Base Lifted').outputs[0]
    hair_base_col = g.vmath('MINIMUM', hair_capped, (0.95, 0.95, 0.95), label='Hair Lifted Clamp').outputs[0]
    hair_spec_tint = g.vmath('SCALE', gi_h.outputs['Spec Color'], 0.45, label='Hair Spec Tint Safe').outputs[0]
    hair_col = g.mix(0.12, hair_base_col, hair_spec_tint, label='Hair Adaptive Ribbon Tint')
    game_tint = g.vmath('MULTIPLY', hair_base_col,
                        g.mix(hair['Hair Tint'], WHITE, hair['Spec Color'])).outputs[0]
    hair_col = g.mix(painted, hair_col, game_tint, label='Painted Highlight Tint')
    col = g.mix(hair_on, body_col, hair_col, label='Final Spec Tint')
    spec_main = g.vmath('SCALE', g.vmath('MULTIPLY', col, sp).outputs[0],
                        g.math('MULTIPLY_ADD', gi_h.outputs['Metal'], 4.0, 1.0), label='Metal HDR Boost (x5)').outputs[0]
    h_face = g.vmath('NORMALIZE', g.vmath('ADD', gi_h.outputs['Face Light Dir'], geo.outputs['Incoming']).outputs[0]).outputs[0]
    nh_face = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', gi_h.outputs['Normal'], h_face).outputs['Value'], 0.0)
    face_hi = g.math('POWER', nh_face, 10.0, label='Face (N·H)^10')
    face_hi_w = g.math('MULTIPLY', g.math('MULTIPLY', face_hi, gi_h.outputs['Face Spec Mask']),
                       g.math('MULTIPLY', gi_h.outputs['Face Spec Strength'], gi_h.outputs['Face Region']))
    spec_face = g.vmath('SCALE', gi_h.outputs['Spec Color'], face_hi_w, label='Face Specular').outputs[0]
    spec_total = g.vmath('ADD', spec_main, spec_face, label='Body + Face Spec').outputs[0]
    g.parent_frame = None

    g.L(spec_total, go.inputs['Body Spec'])
    g.L(spec_face, go.inputs['Face Spec'])
    return _finalize_sub(ng, frame_order=[fr_sph, fr_glo, fr_har])


def _build_fresnel_rim(suffix, reuse_existing):
    """使用视角菲涅尔剪影替代 Goo 屏幕深度差 Rim，与合成器 ZZZ_ScreenSpaceRim 互补。"""
    ng = _sub_tree(
        '_ZZZ53_10_FresnelRim', suffix, reuse_existing,
        inputs=[
            ('Lit', C, WHITE),
            ('Spec', C, (0.0, 0.0, 0.0, 1.0)),
            ('Base Color', C, WHITE),
            ('Normal', V, (0.0, 0.0, 1.0)),
            ('S2', F, 1.0),
            ('Not Eye', F, 1.0),
            ('Metal', F, 0.0),
            ('Metal Diffuse Darken', F, 0.96),
            ('MatCap Alpha', F, 1.0),
            ('Rim Strength', F, 0.18),
            ('Rim Width', F, 0.6),
            ('Rim Color', C, WHITE),
            ('Rim Pure', F, 0.0),
        ],
        outputs=[('Shaded', C), ('Rim Tint', C)],
    )
    g = G(ng)
    fr_rim = g.frame('01 · View Fresnel Silhouette Rim', color=(0.13, 0.24, 0.21))
    fr_mix = g.frame('02 · Metal Darken & Safe Screen', color=(0.15, 0.22, 0.25))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_rim
    gi_r = g.sub_input(label='Rim Inputs')
    geo = g.n('ShaderNodeNewGeometry')
    ndotv = g.math('ABSOLUTE', g.vmath('DOT_PRODUCT', gi_r.outputs['Normal'], geo.outputs['Incoming']).outputs['Value'], label='|N·V|')
    rim_edge = g.math('SUBTRACT', 1.0, ndotv, clamp=True, label='1 - |N·V|')
    edge_lo = g.math('MAXIMUM', g.math('MINIMUM', g.math('MULTIPLY_ADD', gi_r.outputs['Rim Width'], -0.14, 0.88), 0.88), 0.15, label='Rim Edge Start')
    r = g.smooth(rim_edge, edge_lo, 0.96, label='Fresnel Rim Step')
    rim_mask = g.math('MULTIPLY', r, g.math('MULTIPLY', gi_r.outputs['S2'], gi_r.outputs['Not Eye']), label='Lit-Band Rim Mask')

    g.parent_frame = fr_mix
    gi_m = g.sub_input(label='Composite Inputs')
    rim_mul = g.vmath('MULTIPLY', gi_m.outputs['Rim Color'], gi_m.outputs['Base Color'], label='Rim Tint = Rim x Albedo').outputs[0]
    rimt = g.mix(gi_m.outputs['Rim Pure'], rim_mul, gi_m.outputs['Rim Color'], label='Rim Pure (hair fresnel)')
    rimc = g.vmath('MULTIPLY', rimt, g.math('MULTIPLY', rim_mask, gi_m.outputs['Rim Strength'])).outputs[0]
    has_mc = g.math('MULTIPLY', gi_m.outputs['MatCap Alpha'], 3.0, clamp=True, label='Has MatCap')
    darken_scale = g.math('MULTIPLY_ADD', has_mc, 0.65, 0.35, label='Metal Darken Scale')
    eff_darken = g.math('MULTIPLY', gi_m.outputs['Metal Diffuse Darken'], darken_scale, label='Effective Metal Darken')
    diff = g.vmath('SCALE', gi_m.outputs['Lit'], g.math('SUBTRACT', 1.0, g.math('MULTIPLY', gi_m.outputs['Metal'], eff_darken)),
                   label='Metal Diffuse Darken')
    pre = g.vmath('ADD', diff.outputs[0], gi_m.outputs['Spec'], label='Diffuse + Specular').outputs[0]
    rimc_clamped = g.vmath('MINIMUM', g.vmath('MAXIMUM', rimc, (0.0, 0.0, 0.0)).outputs[0], (1.0, 1.0, 1.0)).outputs[0]
    one_minus_pre = g.vmath('MAXIMUM', g.vmath('SUBTRACT', (1.0, 1.0, 1.0), pre).outputs[0], (0.0, 0.0, 0.0)).outputs[0]
    shaded = g.vmath('MULTIPLY_ADD', rimc_clamped, one_minus_pre, pre, label='HDR-Safe Rim Screen').outputs[0]
    g.parent_frame = None

    g.L(shaded, go.inputs['Shaded'])
    g.L(rimt, go.inputs['Rim Tint'])
    return _finalize_sub(ng, frame_order=[fr_rim, fr_mix])


def _build_matcap_chrome(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_11_MatCapChrome', suffix, reuse_existing,
        inputs=[
            ('Shaded', C, WHITE),
            ('Base Color', C, WHITE),
            ('S2', F, 1.0),
            ('Not Eye', F, 1.0),
            ('MatCap', C, (0.0, 0.0, 0.0, 1.0)),
            ('MatCap Alpha', F, 0.0),
            ('MatCap Mode', F, 2.0),
            ('Metal', F, 0.0),
            ('Chrome', F, 1.0),
            ('Chrome Tint', F, 1.0),
        ],
        outputs=[('Color', C)],
    )
    g = G(ng)
    fr_mc = g.frame('01 · MatCap Blend (Lerp / Add / Overlay)', color=(0.13, 0.24, 0.21))
    fr_chr = g.frame('02 · Metallic Chrome & Gold Hue Gate', color=(0.18, 0.22, 0.16))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_mc
    gi_m = g.sub_input(label='MatCap Inputs')
    tot = gi_m.outputs['Shaded']
    mc = gi_m.outputs['MatCap']
    amt = g.math('MULTIPLY', gi_m.outputs['MatCap Alpha'], gi_m.outputs['Not Eye'], clamp=True, label='MatCap Amount')
    lerp = g.mix(amt, tot, mc, label='Mode 0: Lerp')
    add = g.vmath('MULTIPLY_ADD', mc, amt, tot, label='Mode 1: Add').outputs[0]
    half = g.mix(amt, (0.5, 0.5, 0.5, 1.0), mc)
    ov = g.n('ShaderNodeMix', data_type='RGBA', blend_type='OVERLAY', label='Mode 2: Overlay')
    ov.inputs[0].default_value = 1.0
    g.L(tot, ov.inputs[6])
    g.L(half, ov.inputs[7])
    m0 = g.math('LESS_THAN', gi_m.outputs['MatCap Mode'], 0.5)
    m1 = g.math('LESS_THAN', gi_m.outputs['MatCap Mode'], 1.5)
    r = g.mix(m1, ov.outputs[2], add)
    res = g.mix(m0, r, lerp)
    tot_mc = g.vmath('MAXIMUM', res, g.vmath('SCALE', tot, 0.6).outputs[0], label='Floor >= 0.6x').outputs[0]

    g.parent_frame = fr_chr
    gi_c = g.sub_input(label='Chrome Inputs')
    sepb = g.n('ShaderNodeSeparateColor', label='Albedo RGB Max/Min')
    g.L(gi_c.outputs['Base Color'], sepb.inputs[0])
    mxc = g.math('MAXIMUM', g.math('MAXIMUM', sepb.outputs[0], sepb.outputs[1]), sepb.outputs[2])
    invm = g.math('DIVIDE', 1.0, g.math('MAXIMUM', mxc, 0.05))
    mnc = g.math('MINIMUM', g.math('MINIMUM', sepb.outputs[0], sepb.outputs[1]), sepb.outputs[2])
    sat = g.math('MULTIPLY', g.math('SUBTRACT', mxc, mnc), invm, label='Albedo Saturation')
    gate = g.math('MULTIPLY', g.smooth(sat, 0.3, 0.65), gi_c.outputs['Chrome Tint'], label='Colored Metal Gate')
    bright = g.mix(0.6, 1.0, mxc, kind='FLOAT')
    kh = g.n('ShaderNodeHueSaturation', label='Gold Deepen (H=%.2f S=%.2f V=%.2f)' % CHROME_HSV)
    kh.inputs['Saturation'].default_value = CHROME_HSV[1]
    kh.inputs['Value'].default_value = CHROME_HSV[2]
    kh.inputs['Hue'].default_value = CHROME_HSV[0]
    g.L(gi_c.outputs['Base Color'], kh.inputs['Color'])
    tint_c = g.vmath('SCALE', g.mix(gate, WHITE, kh.outputs[0]), bright).outputs[0]
    shade = g.mix(gi_c.outputs['S2'], (0.65, 0.65, 0.65, 1.0), WHITE)
    refl = g.vmath('MULTIPLY', g.vmath('MULTIPLY', gi_c.outputs['MatCap'], tint_c).outputs[0],
                   g.vmath('SCALE', shade, 1.3).outputs[0], label='Chrome Reflection').outputs[0]
    cw = g.math('MULTIPLY',
                g.math('MULTIPLY', g.smooth(gi_c.outputs['Metal'], 0.6, 0.9, label='Real Metal >= 0.6'),
                       g.math('MINIMUM', g.math('MULTIPLY', gi_c.outputs['MatCap Alpha'], 3.0), 1.0)),
                g.math('MULTIPLY', gi_c.outputs['Chrome'], gi_c.outputs['Not Eye']),
                clamp=True, label='Chrome Weight')
    refl = g.vmath('MAXIMUM', refl, g.vmath('SCALE', tot_mc, 0.8).outputs[0], label='Floor >= 0.8x').outputs[0]
    out_col = g.mix(cw, tot_mc, refl, label='Final Shaded + Chrome')
    g.parent_frame = None

    g.L(out_col, go.inputs['Color'])
    return _finalize_sub(ng, frame_order=[fr_mc, fr_chr])


# ---------------------------------------------------------------------------
# Stage 4: ACES Tone Grade, Saturation & Emission, 5.3 LightAccumulation Output
# ---------------------------------------------------------------------------

def _build_grade_emission(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_12_GradeEmission', suffix, reuse_existing,
        inputs=[
            ('Color', C, WHITE),
            ('Is Eye', F, 0.0),
            ('Skin Mask', F, 0.0),
            ('Exposure', F, 0.93),
            ('Tone Curve', F, 0.15),
            ('Saturation', F, 1.0),
            ('Eye Saturation', F, 1.0),
            ('Emission Color', C, (0.0, 0.0, 0.0, 1.0)),
            ('Emission Strength', F, 0.0),
        ],
        outputs=[('Out Color', C), ('NoEmit Color', C)],
    )
    g = G(ng)
    fr_aces = g.frame('01 · Exposure & ACES Filmic Curve', color=(0.22, 0.16, 0.27))
    fr_sat = g.frame('02 · Skin/Eye Sat & HDR Emission', color=(0.24, 0.16, 0.22))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_aces
    gi_a = g.sub_input(label='ACES Inputs')
    safe_col = g.vmath('MAXIMUM', gi_a.outputs['Color'], (0.0, 0.0, 0.0), label='Clamp >= 0').outputs[0]
    col_exp = g.vmath('SCALE', safe_col, None, label='Apply Exposure')
    g.L(gi_a.outputs['Exposure'], col_exp.inputs[3])
    x = col_exp.outputs[0]
    a = g.vmath('MULTIPLY_ADD', x, (2.51, 2.51, 2.51), (0.03, 0.03, 0.03)).outputs[0]
    num = g.vmath('MULTIPLY', x, a).outputs[0]
    b = g.vmath('MULTIPLY_ADD', x, (2.43, 2.43, 2.43), (0.59, 0.59, 0.59)).outputs[0]
    den = g.vmath('MULTIPLY_ADD', x, b, (0.14, 0.14, 0.14)).outputs[0]
    aces = g.vmath('DIVIDE', num, den, label='ACES RRT+ODT').outputs[0]
    col_tc = g.mix(gi_a.outputs['Tone Curve'], x, aces, label='Tone Curve Blend')
    hs = g.n('ShaderNodeHueSaturation', label='Global Saturation')
    g.L(gi_a.outputs['Saturation'], hs.inputs['Saturation'])
    g.L(col_tc, hs.inputs['Color'])

    g.parent_frame = fr_sat
    gi_s = g.sub_input(label='Skin/Eye/Emission Inputs')
    skh = g.n('ShaderNodeHueSaturation', label='Skin Sat +0.09')
    g.L(g.math('ADD', g.math('MULTIPLY', gi_s.outputs['Skin Mask'], 0.09), 1.0), skh.inputs['Saturation'])
    g.L(hs.outputs[0], skh.inputs['Color'])
    eyec = g.n('ShaderNodeHueSaturation', label='Eye Saturation')
    g.L(gi_s.outputs['Eye Saturation'], eyec.inputs['Saturation'])
    g.L(gi_s.outputs['Color'], eyec.inputs['Color'])
    out_noemit = g.mix(gi_s.outputs['Is Eye'], skh.outputs[0], eyec.outputs[0], label='Eye Keeps Ungraded Hue')
    em_add = g.vmath('SCALE', gi_s.outputs['Emission Color'], gi_s.outputs['Emission Strength'], label='Emission Burst').outputs[0]
    out_final = g.vmath('ADD', out_noemit, em_add, label='Add Emission').outputs[0]
    g.parent_frame = None

    g.L(out_final, go.inputs['Out Color'])
    g.L(out_noemit, go.inputs['NoEmit Color'])
    return _finalize_sub(ng, frame_order=[fr_aces, fr_sat])


def _build_output_aov(suffix, reuse_existing):
    ng = _sub_tree(
        '_ZZZ53_13_OutputAOV', suffix, reuse_existing,
        inputs=[
            ('Base Out Color', C, WHITE),
            ('Base NoEmit', C, WHITE),
            ('Lit NoEmit', C, WHITE),
            ('Light Tint', C, WHITE),
            ('Face Region', F, 0.0),
            ('Not Eye', F, 1.0),
            ('Preview Color', C, WHITE),
            ('Alpha', F, 1.0),
            ('Multiply Mode', F, 0.0),
            ('Additive Mode', F, 0.0),
            ('Light Dir', V, (0.3, -0.6, 0.7)),
            ('Head Center', V, (0.0, 0.0, 1.4)),
            ('Head Forward', V, (0.0, -1.0, 0.0)),
            ('Safe Scale', F, 1.0),
            ('S2 Preview', F, 1.0),
            ('Rim Tint', C, WHITE),
            ('Rim AOV Strength', F, 0.18),
            ('Head Right', V, (-1, 0, 0)),
            ('Eye Front Min', F, .30),
            ('Eye Look Up', F, 1.),
            ('Eye Look Down', F, 1.),
        ],
        outputs=[
            ('Shader', 'NodeSocketShader'),
            ('Color', C),
            ('Avatar', F),
            ('AOV Normal', C),
            ('AOV Rim', C),
            ('Hair Front', F),
        ],
    )
    g = G(ng)
    fr_sh = g.frame('01 · Base Emission + Per-Light Accumulation BSDF', color=(0.22, 0.16, 0.27))
    fr_aov = g.frame('02 · AOV Payloads & Hair Front Mask', color=(0.18, 0.18, 0.26))
    go = g.n('NodeGroupOutput')

    g.parent_frame = fr_sh
    gi_s = g.sub_input(label='Shader Output Inputs')
    # 逐灯增量：max(0, LitNoEmit - BaseNoEmit) * LightTint * (1 - FaceRegion) * NotEye
    delta_raw = g.vmath('MAXIMUM', g.vmath('SUBTRACT', gi_s.outputs['Lit NoEmit'], gi_s.outputs['Base NoEmit']).outputs[0],
                        (0.0, 0.0, 0.0), label='Positive Light Delta').outputs[0]
    body_gate = g.math('MULTIPLY', g.math('SUBTRACT', 1.0, gi_s.outputs['Face Region'], clamp=True),
                       gi_s.outputs['Not Eye'], label='Body Per-Light Gate')
    delta_tinted = g.vmath('MULTIPLY', delta_raw, gi_s.outputs['Light Tint'], label='Delta x Light Tint').outputs[0]
    delta_final = g.vmath('SCALE', delta_tinted, body_gate, label='Gated Light Delta').outputs[0]
    sep_d = g.n('ShaderNodeSeparateXYZ', label='Split Delta RGB')
    g.L(delta_final, sep_d.inputs[0])
    comb_d = g.n('ShaderNodeCombineColor', label='Delta RGBA')
    g.L(sep_d.outputs[0], comb_d.inputs['Red'])
    g.L(sep_d.outputs[1], comb_d.inputs['Green'])
    g.L(sep_d.outputs[2], comb_d.inputs['Blue'])

    la = g.n('ShaderNodeLightAccumulation', label='5.3 LightAccumulation')
    la.inputs['Diffuse Color'].default_value = WHITE
    g.L(comb_d.outputs['Color'], la.inputs['Diffuse Light'])

    em = g.n('ShaderNodeEmission', label='Base + Emission')
    g.L(gi_s.outputs['Base Out Color'], em.inputs['Color'])
    add_sh = g.n('ShaderNodeAddShader', label='Base + Per-Light')
    g.L(em.outputs[0], add_sh.inputs[0])
    g.L(la.outputs['Shader'], add_sh.inputs[1])

    tr = g.n('ShaderNodeBsdfTransparent')
    ms = g.n('ShaderNodeMixShader', label='Alpha Cutout / Blend')
    g.L(gi_s.outputs['Alpha'], ms.inputs[0])
    g.L(tr.outputs[0], ms.inputs[1])
    g.L(add_sh.outputs[0], ms.inputs[2])
    mt = g.n('ShaderNodeBsdfTransparent', label='Multiply Overlay BSDF')
    g.L(g.mix(gi_s.outputs['Alpha'], WHITE, gi_s.outputs['Base Out Color']), mt.inputs['Color'])
    mm = g.n('ShaderNodeMixShader', label='Multiply Mode Switch')
    g.L(gi_s.outputs['Multiply Mode'], mm.inputs[0])
    g.L(ms.outputs[0], mm.inputs[1])
    g.L(mt.outputs[0], mm.inputs[2])
    add_em = g.n('ShaderNodeEmission', label='Additive FX Emission')
    g.L(gi_s.outputs['Base Out Color'], add_em.inputs['Color'])
    g.L(gi_s.outputs['Alpha'], add_em.inputs['Strength'])
    add_tr = g.n('ShaderNodeBsdfTransparent', label='Additive Transparent')
    add_fx = g.n('ShaderNodeAddShader', label='Additive FX Shader')
    g.L(add_tr.outputs[0], add_fx.inputs[0])
    g.L(add_em.outputs[0], add_fx.inputs[1])
    am_fx = g.n('ShaderNodeMixShader', label='Additive Mode Switch')
    g.L(gi_s.outputs['Additive Mode'], am_fx.inputs[0])
    g.L(mm.outputs[0], am_fx.inputs[1])
    g.L(add_fx.outputs[0], am_fx.inputs[2])

    g.parent_frame = fr_aov
    gi_a = g.sub_input(label='AOV Inputs')
    geo = g.n('ShaderNodeNewGeometry')
    one = g.n('ShaderNodeValue', label='Avatar Mask (1.0)')
    one.outputs[0].default_value = 1.0
    vt = g.n('ShaderNodeVectorTransform', vector_type='VECTOR', convert_from='WORLD', convert_to='CAMERA', label='Camera Normal AOV')
    g.L(geo.outputs['Normal'], vt.inputs['Vector'])
    toward = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', geo.outputs['Normal'], gi_a.outputs['Light Dir']).outputs['Value'], 0.0)
    toward = g.math('POWER', toward, 2.0, label='Lit Facing ^2')
    not_add = g.math('SUBTRACT', 1.0, gi_a.outputs['Additive Mode'], clamp=True, label='Not Additive FX')
    gate_l = g.math('MULTIPLY', g.math('MULTIPLY', g.math('MULTIPLY', g.math('MULTIPLY', gi_a.outputs['S2 Preview'], gi_a.outputs['Not Eye']), toward), not_add),
                    gi_a.outputs['Rim AOV Strength'], label='Rim AOV Gate')
    aov_rim = g.vmath('SCALE', gi_a.outputs['Rim Tint'], gate_l, label='AOV Rim').outputs[0]
    rel_hf = g.vmath('SUBTRACT', geo.outputs['Position'], gi_a.outputs['Head Center']).outputs[0]
    proj_hf = g.math('DIVIDE', g.vmath('DOT_PRODUCT', rel_hf, gi_a.outputs['Head Forward']).outputs['Value'], gi_a.outputs['Safe Scale'])
    hair_front_pos = g.smooth(proj_hf, -0.02, 0.06, label='Hair Front Pos Mask')
    # 动态头骨视角衰减：正对面部(dot≈1)完整保留眼透，转向侧脸(dot<=0.3)平滑归 0 防侧鬓透眼
    view_dot = g.vmath('DOT_PRODUCT', geo.outputs['Incoming'], gi_a.outputs['Head Forward'], label='View · HeadFwd').outputs['Value']
    eye_up = g.vmath('CROSS_PRODUCT', gi_a.outputs['Head Right'], gi_a.outputs['Head Forward']).outputs[0]
    eye_pitch = g.vmath('DOT_PRODUCT', geo.outputs['Incoming'], eye_up).outputs['Value']
    angle_mask = g.smooth(view_dot, gi_a.outputs['Eye Front Min'], .98, label='Eye-Through View Fade')
    for direction, name in ((1., 'Eye Look Down'), (-1., 'Eye Look Up')):
        steep = g.smooth(g.math('MULTIPLY', eye_pitch, direction), .15, .8)
        angle_mask = g.math('MULTIPLY', angle_mask, g.mix(steep, 1., gi_a.outputs[name], kind='FLOAT'))
    hair_front = g.math('MULTIPLY', hair_front_pos, angle_mask, label='Hair Front Eye-Through Mask')
    g.parent_frame = None

    g.L(am_fx.outputs[0], go.inputs['Shader'])
    g.L(gi_a.outputs['Preview Color'], go.inputs['Color'])
    g.L(one.outputs[0], go.inputs['Avatar'])
    g.L(vt.outputs[0], go.inputs['AOV Normal'])
    g.L(aov_rim, go.inputs['AOV Rim'])
    g.L(hair_front, go.inputs['Hair Front'])
    return _finalize_sub(ng, frame_order=[fr_sh, fr_aov])


# ---------------------------------------------------------------------------
# Top-Level Modular Pipeline Assembly
# ---------------------------------------------------------------------------

def build(name=NAME, reuse_existing=True):
    """在 Blender 5.3 原生 EEVEE 下构建 4 阶段模块化 ZZZ_Toon_Core 节点组。"""
    ensure_npr53_nodes()
    ng = _ensure_tree(name, reuse_existing)
    make_interface(ng, npr=True)

    suffix = ng.name[len(NAME):] if ng.name.startswith(NAME) else f'.{ng.name}'
    subs = {
        'entry': _build_entry(suffix, reuse_existing),
        'albedo': _build_albedo_prep(suffix, reuse_existing),
        'contact': _build_contact_shadow(suffix, reuse_existing),
        'normal': _build_normal_blend(suffix, reuse_existing),
        'body_lit': _build_body_lighting(suffix, reuse_existing),
        'face_sdf': _build_face_sdf(suffix, reuse_existing),
        'palette': _build_shade_palette(suffix, reuse_existing),
        'bands': _build_toon_bands(suffix, reuse_existing),
        'specular': _build_specular(suffix, reuse_existing),
        'rim': _build_fresnel_rim(suffix, reuse_existing),
        'matcap': _build_matcap_chrome(suffix, reuse_existing),
        'grade': _build_grade_emission(suffix, reuse_existing),
        'output': _build_output_aov(suffix, reuse_existing),
    }

    g = G(ng)
    fr1 = g.frame('01 · Entry & Surface Prep', color=STAGE_COLORS['stage1'])
    fr2 = g.frame('02 · 5.3 Per-Light & Toon Bands', color=STAGE_COLORS['stage2'])
    fr3 = g.frame('03 · Specular, Fresnel Rim & Reflection', color=STAGE_COLORS['stage3'])
    fr4 = g.frame('04 · Grade, Emission & LightAccumulation', color=STAGE_COLORS['stage4'])
    go = g.n('NodeGroupOutput')

    def grp(key, label, parent):
        return g.n('ShaderNodeGroup', label=label, parent=parent, node_tree=subs[key], width=240)

    def wire_from_map(src_outputs, dst_node, names):
        for sock_name in names:
            g.L(src_outputs[sock_name], dst_node.inputs[sock_name])

    # ---- Stage 1 ----
    g.parent_frame = fr1
    gi1 = g.sub_input(label='Inputs · Stage 1 (Surface)')
    n_entry = grp('entry', '01 · Entry Normalize', fr1)
    wire_from_map(gi1.outputs, n_entry, ('Model Scale', 'Light Dir', 'Face Light Dir', 'Head Forward', 'Head Right', 'Domain'))

    n_albedo = grp('albedo', '02 · Nose Line & Albedo Purify', fr1)
    wire_from_map(gi1.outputs, n_albedo, ('Base Color', 'Nose Line', 'Nose Alpha', 'Nose Front', 'Nose Down', 'Nose Color', 'Albedo Purify', 'Skin Mask', 'Stocking Amount', 'Stocking Density', 'Stocking Skin Color', 'Stocking Power', 'Hair Color Curve', 'Cheek Fill'))
    wire_from_map(n_entry.outputs, n_albedo, ('Head Forward', 'Head Right', 'Is Face', 'Not Eye'))

    n_contact = grp('contact', '03 · AO Contact Shadow', fr1)
    g.L(n_entry.outputs['Safe Scale'], n_contact.inputs['Model Scale'])
    g.L(gi1.outputs['Contact Strength'], n_contact.inputs['Contact Strength'])

    n_normal = grp('normal', '04 · Normal Blend', fr1)
    wire_from_map(gi1.outputs, n_normal, ('Normal', 'Normal Blend'))

    # ---- Stage 2 ----
    g.parent_frame = fr2
    gi2 = g.sub_input(label='Inputs · Stage 2 (Lighting)')
    n_body_lit = grp('body_lit', '05 · 5.3 Body Lighting & Detail Dark', fr2)
    g.L(n_normal.outputs['Normal'], n_body_lit.inputs['Normal'])
    g.L(n_normal.outputs['Has Normal'], n_body_lit.inputs['Has Normal'])
    g.L(n_entry.outputs['Light Dir'], n_body_lit.inputs['Light Dir'])
    g.L(n_albedo.outputs['Base Color'], n_body_lit.inputs['Base Color'])
    g.L(n_contact.outputs['Contact Shadow'], n_body_lit.inputs['Contact Shadow'])
    wire_from_map(gi2.outputs, n_body_lit, ('Receive Shadow', 'Shade Bias', 'Shadow Softness', 'Detail Dark', 'Skin Mask'))
    g.L(n_entry.outputs['Is Eye'], n_body_lit.inputs['Is Eye'])

    n_face_sdf = grp('face_sdf', '06 · Face SDF Threshold', fr2)
    wire_from_map(n_entry.outputs, n_face_sdf, ('Face Light Dir', 'Head Forward', 'Head Right', 'Safe Scale', 'Is Face'))
    g.L(n_normal.outputs['Normal'], n_face_sdf.inputs['Normal'])
    wire_from_map(gi2.outputs, n_face_sdf, ('Head Center', 'Face SDF', 'Face SDF Mirror', 'Face Edge', 'Face Edge Mirror',
                                             'Face Soft', 'Nose Shade', 'Face Bias', 'Face Shadow', 'Light Edge',
                                             'Receive Shadow', 'Face Mask', 'Face Normal Mix', 'Face Ellipsoid Blend'))
    g.L(n_contact.outputs['Contact Shadow'], n_face_sdf.inputs['Contact Shadow'])

    n_palette = grp('palette', '07 · Shade Tints Palette', fr2)
    g.L(n_entry.outputs['Safe Scale'], n_palette.inputs['Safe Scale'])
    wire_from_map(gi2.outputs, n_palette, ('Shallow Tint', 'Deep Tint', 'Shade Gain', 'Lit Bleed'))

    def _wire_band(label, t_sock, softness_sock, is_face_val):
        nb = grp('bands', label, fr2)
        g.L(t_sock, nb.inputs['T'])
        g.L(n_body_lit.outputs['Base Color'], nb.inputs['Base Color'])
        g.L(n_contact.outputs['Contact Shadow'], nb.inputs['Contact Shadow'])
        g.L(softness_sock, nb.inputs['Softness'])
        wire_from_map(gi2.outputs, nb, ('Light Edge', 'Shadow Depth', 'Glow Amount', 'Terminator Glow', 'Hair Shadow Tint', 'Hair Light Tint',
                                     'Additional Band', 'Skin Protection', 'Skin Mask'))
        wire_from_map(n_palette.outputs, nb, ('Shallow', 'Deep', 'Lit Base'))
        nb.inputs['Is Face'].default_value = is_face_val
        return nb

    n_bands_lit = _wire_band('08a · Per-Light Body Bands', n_body_lit.outputs['T Body'], gi2.outputs['Softness'], 0.0)
    n_bands_base = _wire_band('08b · Base Unlit Body Bands', n_body_lit.outputs['T Base'], gi2.outputs['Softness'], 0.0)
    n_bands_prev = _wire_band('08c · Static Preview Bands', n_body_lit.outputs['T Preview'], gi2.outputs['Softness'], 0.0)
    n_bands_face = _wire_band('08d · Face Toon Bands', n_face_sdf.outputs['T Face'], n_face_sdf.outputs['Face Soft Out'], 1.0)

    fringe = shade_fringe(g, gi2.outputs, n_entry.outputs)
    face_lit = n_bands_face.outputs['Lit']
    fringe_tint = g.vmath('MULTIPLY', face_lit, gi2.outputs['Fringe Color']).outputs[0]
    face_lit = g.mix(g.math('MULTIPLY', fringe, gi2.outputs['Fringe Strength']), face_lit, fringe_tint)
    face_lit = g.mix(gi2.outputs['Fringe Debug'], face_lit, fringe)
    lit_base_mixed = g.mix(n_face_sdf.outputs['Face Region'], n_bands_base.outputs['Lit'], face_lit, label='Base Body / Face Lit')
    s2_base_mixed = g.mix(n_face_sdf.outputs['Face Region'], n_bands_base.outputs['S2'], n_bands_face.outputs['S2'], kind='FLOAT', label='Base Body / Face S2')
    prev_mixed = g.mix(n_face_sdf.outputs['Face Region'], n_bands_prev.outputs['Lit'], face_lit, label='Preview Color')
    s2_prev_mixed = g.mix(n_face_sdf.outputs['Face Region'], n_bands_prev.outputs['S2'], n_bands_face.outputs['S2'], kind='FLOAT', label='Preview S2')

    # ---- Stage 3 ----
    g.parent_frame = fr3
    gi3 = g.sub_input(label='Inputs · Stage 3 (Spec & Rim)')
    n_spec = grp('specular', '09 · Specular & Hair Strands', fr3)
    g.L(n_normal.outputs['Normal'], n_spec.inputs['Normal'])
    g.L(n_body_lit.outputs['Base Color'], n_spec.inputs['Base Color'])
    wire_from_map(n_entry.outputs, n_spec, ('Not Eye', 'Light Dir', 'Face Light Dir', 'Safe Scale'))
    wire_from_map(gi3.outputs, n_spec, ('Head Center', 'Head Sphere', 'Hair Spec', 'Hair Soft',
                                        'Glossiness', 'Spec Size', 'Spec Soft', 'Spec Mask',
                                        'Metal', 'Spec Color', 'Face Spec Mask', 'Face Spec Strength', 'Material Anisotropy'))
    g.L(n_face_sdf.outputs['Face Region'], n_spec.inputs['Face Region'])
    wire_from_map(n_entry.outputs, n_spec, ('Head Forward', 'Head Right'))
    wire_from_map(gi3.outputs, n_spec, [name for _, name, _, _, _, _ in SPEC_HAIR_INPUTS])

    n_rim_lit = grp('rim', '10a · Per-Light Fresnel Rim', fr3)
    g.L(n_bands_lit.outputs['Lit'], n_rim_lit.inputs['Lit'])
    g.L(n_spec.outputs['Body Spec'], n_rim_lit.inputs['Spec'])
    g.L(n_body_lit.outputs['Base Color'], n_rim_lit.inputs['Base Color'])
    g.L(n_normal.outputs['Normal'], n_rim_lit.inputs['Normal'])
    g.L(n_bands_lit.outputs['S2'], n_rim_lit.inputs['S2'])
    g.L(n_entry.outputs['Not Eye'], n_rim_lit.inputs['Not Eye'])
    wire_from_map(gi3.outputs, n_rim_lit, ('Metal', 'Metal Diffuse Darken', 'MatCap Alpha', 'Rim Strength', 'Rim Width', 'Rim Color', 'Rim Pure'))

    n_rim_base = grp('rim', '10b · Base Unlit Screen', fr3)
    g.L(lit_base_mixed, n_rim_base.inputs['Lit'])
    g.L(n_spec.outputs['Face Spec'], n_rim_base.inputs['Spec'])
    g.L(n_body_lit.outputs['Base Color'], n_rim_base.inputs['Base Color'])
    g.L(n_normal.outputs['Normal'], n_rim_base.inputs['Normal'])
    g.L(s2_base_mixed, n_rim_base.inputs['S2'])
    g.L(n_entry.outputs['Not Eye'], n_rim_base.inputs['Not Eye'])
    wire_from_map(gi3.outputs, n_rim_base, ('Metal', 'Metal Diffuse Darken', 'MatCap Alpha', 'Rim Width', 'Rim Color', 'Rim Pure'))
    n_rim_base.inputs['Rim Strength'].default_value = 0.0

    n_matcap_lit = grp('matcap', '11a · Per-Light MatCap & Chrome', fr3)
    g.L(n_rim_lit.outputs['Shaded'], n_matcap_lit.inputs['Shaded'])
    g.L(n_body_lit.outputs['Base Color'], n_matcap_lit.inputs['Base Color'])
    g.L(n_bands_lit.outputs['S2'], n_matcap_lit.inputs['S2'])
    g.L(n_entry.outputs['Not Eye'], n_matcap_lit.inputs['Not Eye'])
    wire_from_map(gi3.outputs, n_matcap_lit, ('MatCap Alpha', 'MatCap Mode', 'Metal', 'Chrome', 'Chrome Tint'))
    g.L(g.vmath('MULTIPLY', gi3.outputs['MatCap'], gi3.outputs['Reflection Tint']).outputs[0],
        n_matcap_lit.inputs['MatCap'])

    n_matcap_base = grp('matcap', '11b · Base MatCap & Chrome', fr3)
    g.L(n_rim_base.outputs['Shaded'], n_matcap_base.inputs['Shaded'])
    g.L(n_body_lit.outputs['Base Color'], n_matcap_base.inputs['Base Color'])
    g.L(s2_base_mixed, n_matcap_base.inputs['S2'])
    g.L(n_entry.outputs['Not Eye'], n_matcap_base.inputs['Not Eye'])
    wire_from_map(gi3.outputs, n_matcap_base, ('MatCap Alpha', 'MatCap Mode', 'Metal', 'Chrome', 'Chrome Tint'))
    g.L(g.vmath('MULTIPLY', gi3.outputs['MatCap'], gi3.outputs['Reflection Tint']).outputs[0],
        n_matcap_base.inputs['MatCap'])

    # ---- Stage 4 ----
    g.parent_frame = fr4
    gi4 = g.sub_input(label='Inputs · Stage 4 (Grade & Out)')
    n_grade_lit = grp('grade', '12a · Per-Light ACES Grade', fr4)
    g.L(n_matcap_lit.outputs['Color'], n_grade_lit.inputs['Color'])
    g.L(n_entry.outputs['Is Eye'], n_grade_lit.inputs['Is Eye'])
    wire_from_map(gi4.outputs, n_grade_lit, ('Skin Mask', 'Exposure', 'Tone Curve', 'Saturation',
                                             'Eye Saturation', 'Emission Color', 'Emission Strength'))

    n_grade_base = grp('grade', '12b · Base ACES Grade & Emission', fr4)
    g.L(n_matcap_base.outputs['Color'], n_grade_base.inputs['Color'])
    g.L(n_entry.outputs['Is Eye'], n_grade_base.inputs['Is Eye'])
    wire_from_map(gi4.outputs, n_grade_base, ('Skin Mask', 'Exposure', 'Tone Curve', 'Saturation',
                                              'Eye Saturation', 'Emission Color', 'Emission Strength'))

    n_output = grp('output', '13 · 5.3 LightAccumulation & AOV', fr4)
    g.L(n_grade_base.outputs['Out Color'], n_output.inputs['Base Out Color'])
    g.L(n_grade_base.outputs['NoEmit Color'], n_output.inputs['Base NoEmit'])
    g.L(n_grade_lit.outputs['NoEmit Color'], n_output.inputs['Lit NoEmit'])
    g.L(n_body_lit.outputs['Light Tint'], n_output.inputs['Light Tint'])
    g.L(n_face_sdf.outputs['Face Region'], n_output.inputs['Face Region'])
    g.L(n_entry.outputs['Not Eye'], n_output.inputs['Not Eye'])
    g.L(prev_mixed, n_output.inputs['Preview Color'])
    wire_from_map(gi4.outputs, n_output, ('Alpha', 'Multiply Mode', 'Additive Mode', 'Head Center', 'Rim AOV Strength'))
    wire_from_map(n_entry.outputs, n_output, ('Light Dir', 'Head Forward', 'Head Right', 'Safe Scale'))
    wire_from_map(gi4.outputs, n_output, ('Eye Front Min', 'Eye Look Up', 'Eye Look Down'))
    g.L(s2_prev_mixed, n_output.inputs['S2 Preview'])
    g.L(n_rim_lit.outputs['Rim Tint'], n_output.inputs['Rim Tint'])
    g.parent_frame = None

    for out_name in ('Color', 'Avatar', 'AOV Normal', 'AOV Rim', 'Hair Front'):
        g.L(n_output.outputs[out_name], go.inputs[out_name])
    debug_shader = g.n('ShaderNodeEmission', label='Hair Diagnostic')
    g.L(n_spec.outputs['Hair Debug Color'], debug_shader.inputs['Color'])
    shader = g.n('ShaderNodeMixShader', label='Surface / Hair Diagnostic')
    g.L(n_spec.outputs['Hair Debug On'], shader.inputs[0])
    g.L(n_output.outputs['Shader'], shader.inputs[1])
    g.L(debug_shader.outputs[0], shader.inputs[2])
    g.L(shader.outputs[0], go.inputs['Shader'])

    layout_group(ng, frame_order=[fr1, fr2, fr3, fr4], x_gap=130.0, y_pad=64.0, frame_gap=190.0)
    return ng


if __name__ == '__main__':
    ng = build()
    print('BUILT_NPR53', len(ng.nodes), 'nodes', len(ng.interface.items_tree), 'iface items')
