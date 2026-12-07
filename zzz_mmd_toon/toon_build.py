# SPDX-License-Identifier: MIT
"""Builds the ZZZ_Toon_Core node group for Goo Engine 4.4."""
import bpy
from .toon_lib import G
from .toon_core import NAME, make_interface

WHITE = (1, 1, 1, 1)


def ensure_goo_nodes():
    """Verify Goo Engine shader node types required by ZZZ_Toon_Core exist."""
    missing = [t for t in ('ShaderNodeShaderInfo', 'ShaderNodeScreenspaceInfo') if not hasattr(bpy.types, t)]
    if missing:
        raise RuntimeError('ZZZ_Toon_Core 需要 Goo Engine 4.4，当前 Blender 缺少节点类型: ' + ', '.join(missing))


def _ensure_tree(name, reuse_existing):
    if reuse_existing:
        ng = bpy.data.node_groups.get(name)
        if ng is not None:
            ng.nodes.clear()
            return ng
    return bpy.data.node_groups.new(name, 'ShaderNodeTree')


def view_pos(g):
    """Camera-space position and depth of the shaded point (created once per group)."""
    if not hasattr(g, '_vp'):
        pos = g.n('ShaderNodeNewGeometry', -1700, -700)
        vp = g.n('ShaderNodeVectorTransform', -1550, -700, vector_type='POINT',
                 convert_from='WORLD', convert_to='CAMERA')
        g.L(pos.outputs['Position'], vp.inputs[0])
        cd = g.n('ShaderNodeCameraData', -1550, -820)
        g._vp = (vp.outputs[0], cd.outputs['View Z Depth'])
    return g._vp


def screen_shadow(g, i, light_dir):
    """1 where something nearer the camera sits towards the light on screen."""
    fr = g.frame('Screen Contact Shadow', -1450, -860)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        vp, z = view_pos(g)
        lv = g.n('ShaderNodeVectorTransform', -1400, -900, vector_type='VECTOR',
                 convert_from='WORLD', convert_to='CAMERA')
        g.L(light_dir, lv.inputs[0])
        sep = g.n('ShaderNodeSeparateXYZ', -1250, -900)
        g.L(lv.outputs[0], sep.inputs[0])
        flat = g.n('ShaderNodeCombineXYZ', -1120, -900)
        g.L(sep.outputs[0], flat.inputs[0])
        g.L(sep.outputs[1], flat.inputs[1])
        k = g.math('MULTIPLY', i['Model Scale'], 0.01, x=-1250, y=-1000)   # ~1 cm in view space
        off = g.vmath('MULTIPLY_ADD', flat.outputs[0], k, vp, x=-980, y=-900).outputs[0]
        ss = g.n('ShaderNodeScreenspaceInfo', -840, -900)
        g.L(off, ss.inputs['View Position'])
        gap = g.math('SUBTRACT', z, ss.outputs['Scene Depth'], x=-700, y=-900)
        return g.smooth(gap, g.math('MULTIPLY', i['Model Scale'], 0.011, x=-640, y=-960),
                        g.math('MULTIPLY', i['Model Scale'], 0.015, x=-640, y=-1000), x=-560, y=-900, label='contact shadow')
    finally:
        g.parent_frame = prev


def lighting(g, i, nrm, occ):
    """Scalar light term t (body): half-lambert x cast shadow x screen shadow."""
    fr = g.frame('Body Lighting', -1350, 460)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        si = g.n('ShaderNodeShaderInfo', -1300, 300, label='Light')
        g.L(nrm, si.inputs['Normal'])
        lit = g.math('MULTIPLY', si.outputs['Cast Shadows'],
                     g.math('SUBTRACT', 1.0, occ, x=-1250, y=420), x=-1150, y=380)
        recv = g.mix(i['Receive Shadow'], 1.0, lit, kind='FLOAT', x=-1100, y=300)
        x = g.math('MULTIPLY', si.outputs['Half-lambert factor'], recv, x=-950, y=300)
        x = g.math('ADD', x, i['Shade Bias'], x=-800, y=300)
        return x, si.outputs['Half-lambert factor']   # shade term = half-lambert + lightmap bias (AO socket reserved)
    finally:
        g.parent_frame = prev


def face_term(g, i, light_dir, head_fwd, head_right):
    """Face SDF threshold in the same space as the body term."""
    fr = g.frame('Face SDF Threshold', -1350, -100)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        dR = g.vmath('DOT_PRODUCT', light_dir, head_right, x=-1150, y=-100).outputs['Value']
        dF = g.math('MULTIPLY', g.vmath('DOT_PRODUCT', light_dir, head_fwd, x=-1150, y=-250).outputs['Value'], -1.0, x=-1100, y=-250)   # game: dot(light, -HeadForward)
        ang = g.math('ARCTAN2', dR, dF, x=-1000, y=-150)
        ang = g.math('DIVIDE', ang, 3.14159265, x=-900, y=-150)
        side = g.math('GREATER_THAN', dR, 0.0, x=-1000, y=-350)
        sdf = g.mix(side, i['Face SDF'], i['Face SDF Mirror'], kind='FLOAT',
                    x=-780, y=-350)
        gsel = g.mix(side, i['Face Edge'], i['Face Edge Mirror'], kind='FLOAT', x=-780, y=-450)
        # nose/lip shadow: where the SDF green channel is high the edge softness drops to 0.025,
        # which shortens the divisor (4*soft+1) that compresses the painted threshold (R*1.2-0.6)
        kk = g.math('MULTIPLY', g.math('SUBTRACT', gsel, 0.5, x=-700, y=-450), 2.5, x=-640, y=-450, clamp=True)
        s_k = g.mix(kk, i['Face Soft'], 0.025, kind='FLOAT', x=-580, y=-450)
        inv_k = g.math('DIVIDE', 1.0, g.math('MULTIPLY_ADD', s_k, 4.0, 1.0, x=-520, y=-450), x=-460, y=-450)
        inv_0 = g.math('DIVIDE', 1.0, g.math('MULTIPLY_ADD', i['Face Soft'], 4.0, 1.0, x=-520, y=-500), x=-460, y=-500)
        r_c = g.math('SUBTRACT', g.math('MULTIPLY', sdf, 1.2, x=-700, y=-550), 0.6, x=-640, y=-550)
        inv = g.mix(i['Nose Shade'], inv_0, inv_k, kind='FLOAT', x=-400, y=-475)       # Nose Shade 0..1 fades between plain and nose-sharpened mapping
        thr = g.math('ADD', g.math('MULTIPLY', r_c, inv, x=-340, y=-500), 0.6, x=-280, y=-500, label='painted threshold')   # game: (R*1.2-0.6)/(4*soft+1)+0.6
        d = g.math('ADD', thr, i['Face Bias'], x=-640, y=-300)
        # game AngleThreshold = 1-|ang| (light straight ahead -> threshold 0, light from the side -> 1); Face Shadow scales it
        thr_a = g.math('MULTIPLY', g.math('SUBTRACT', 1.0, g.math('ABSOLUTE', ang, x=-900, y=-250), x=-860, y=-250), i['Face Shadow'], x=-800, y=-250)
        d = g.math('SUBTRACT', d, thr_a, x=-580, y=-250)
        return g.math('ADD', d, i['Light Edge'], x=-520, y=-250, label='t face'), gsel
    finally:
        g.parent_frame = prev


def _band_palette(g, i, safe_scale):
    """Shared shallow/deep shade colours and lit-bleed base, computed once for body & face."""
    fr = g.frame('Shared Shade Tints', -600, 220)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        _, z = view_pos(g)
        z_scaled = g.math('DIVIDE', z, safe_scale, x=-480, y=120)
        far_k = g.math('MULTIPLY', z_scaled, 0.437, x=-420, y=120, clamp=True, label='distance')

        def hue_only(col, y):
            avg = g.vmath('DOT_PRODUCT', col, (1 / 3, 1 / 3, 1 / 3), x=-560, y=y).outputs['Value']
            inv = g.math('DIVIDE', 1.0, g.math('MAXIMUM', avg, 0.05, x=-500, y=y), x=-440, y=y)
            return g.vmath('SCALE', col, inv, x=-380, y=y).outputs[0]

        shc = g.mix(far_k, hue_only(i['Shallow Tint'], 60), i['Shallow Tint'], x=-300, y=100)
        dpc = g.mix(far_k, hue_only(i['Deep Tint'], -20), i['Deep Tint'], x=-300, y=40)
        sh = g.vmath('SCALE', shc, g.math('MULTIPLY', i['Shade Gain'], 0.791, x=-350, y=200),
                     x=-300, y=200).outputs[0]
        dp = g.vmath('SCALE', dpc, g.math('MULTIPLY', i['Shade Gain'], 0.61, x=-350, y=150),
                     x=-300, y=150).outputs[0]
        lit_base = g.mix(i['Lit Bleed'], WHITE, sh, x=-200, y=200)
        return sh, dp, lit_base
    finally:
        g.parent_frame = prev


def bands(g, i, t, base, occ, soft, palette, is_face=False, y_offset=0):
    """3-band toon colour (lit / shallow / deep) plus a warm terminator glow."""
    fr = g.frame('Face Bands' if is_face else 'Body Bands', -540, 520 + y_offset)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        sh, dp, lit_base = palette
        e, s = i['Light Edge'], soft
        lo = g.math('SUBTRACT', e, s, x=-500, y=500 + y_offset)
        hi = g.math('ADD', e, s, x=-500, y=440 + y_offset)
        s1 = g.smooth(t, lo, hi, x=-350, y=500 + y_offset, label='lit')
        e2 = g.math('SUBTRACT', e, i['Shadow Depth'], x=-500, y=360 + y_offset)
        s2 = g.smooth(t, g.math('SUBTRACT', e2, s, x=-380, y=360 + y_offset),
                      g.math('ADD', e2, s, x=-380, y=320 + y_offset), x=-250, y=360 + y_offset,
                      label='shallow')
        if is_face:
            s2 = g.math('MAXIMUM', s2, g.math('SUBTRACT', 1.0, occ, x=-300, y=420 + y_offset),
                        x=-200, y=380 + y_offset, label='face: two tones, deep only under contact shadow')
        tint = g.mix(s2, dp, sh, x=-200, y=300 + y_offset)
        # thin warm line on the lit side of the terminator (sub-surface band)
        far2 = g.smooth(t, hi, g.math('ADD', hi, g.math('MULTIPLY', s, 2.0, x=-380, y=250 + y_offset),
                                      x=-330, y=250 + y_offset), x=-250, y=250 + y_offset)
        sss = g.math('MULTIPLY', s1, g.math('SUBTRACT', 1.0, far2, x=-120, y=250 + y_offset), x=0, y=250 + y_offset)
        sss = g.math('MULTIPLY', sss, i['Glow Amount'], x=100, y=250 + y_offset)
        litc = g.mix(sss, lit_base, i['Terminator Glow'], x=150, y=200 + y_offset)
        tint = g.mix(s1, tint, litc, x=200, y=300 + y_offset)
        lit = g.vmath('MULTIPLY', base, tint, x=300, y=300 + y_offset).outputs[0]
        return lit, s2
    finally:
        g.parent_frame = prev


def specular(g, i, nrm, base, mask_off, light_dir, safe_scale):
    """Two highlight models picked by Hair Spec: a thresholded glossy lobe for body/metal,
    and a hair model where the painted mask (Spec Mask) is ADDED to the geometric
    half-vector term before thresholding, so painted strands light up one by one."""
    fr = g.frame('Specular & Hair Strands', -20, -280)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        pos = g.n('ShaderNodeNewGeometry', 0, -520)
        dh = g.vmath('SUBTRACT', pos.outputs['Position'], i['Head Center'], x=100, y=-520)
        dist = g.vmath('LENGTH', dh.outputs[0], x=200, y=-560).outputs['Value']
        dhn = g.vmath('NORMALIZE', dh.outputs[0], x=200, y=-520).outputs[0]
        rng = g.math('MULTIPLY', i['Head Sphere'], safe_scale, x=200, y=-600)
        fade = g.math('MAXIMUM', g.math('MULTIPLY', safe_scale, 0.05, x=200, y=-660), 1e-4, x=260, y=-660)
        sphere = g.math('SUBTRACT', 1.0, g.math('DIVIDE', g.math('SUBTRACT', dist, rng, x=300, y=-600), fade, x=350, y=-600), x=400, y=-600, clamp=True)
        sphere_on = g.math('GREATER_THAN', i['Head Sphere'], 1e-4, x=340, y=-680)
        hair_on = g.math('GREATER_THAN', i['Hair Spec'], 0.001, x=380, y=-640)
        sphere_fac = g.math('MULTIPLY', g.math('MULTIPLY', sphere, sphere_on, x=430, y=-650), hair_on, x=470, y=-620)
        ns = g.vmath('NORMALIZE', g.mix(sphere_fac, nrm, dhn, kind='VECTOR', x=520, y=-520), x=600, y=-520).outputs[0]
        # glossy lobe (body / metal)
        gl = g.n('ShaderNodeBsdfGlossy', 100, -300, label='Gloss lobe')
        rough_raw = g.math('MULTIPLY_ADD', i['Glossiness'], -0.85, 1.0, x=0, y=-360)
        rough = g.math('MAXIMUM', g.math('MINIMUM', rough_raw, 0.95, x=45, y=-360), 0.08, x=80, y=-360)
        g.L(rough, gl.inputs['Roughness'])
        g.L(ns, gl.inputs['Normal'])
        rgb = g.n('ShaderNodeShaderToRGB', 250, -300)
        g.L(gl.outputs[0], rgb.inputs[0])
        v = g.n('ShaderNodeRGBToBW', 400, -300)
        g.L(rgb.outputs[0], v.inputs[0])
        thr = g.math('SUBTRACT', 1.2, g.math('MULTIPLY', i['Spec Size'], 1.1, x=250, y=-420), x=400, y=-420)
        sp = g.smooth(v.outputs[0], thr, g.math('ADD', thr, i['Spec Soft'], x=500, y=-420), x=600, y=-320)
        sp = g.math('MULTIPLY', sp, i['Spec Mask'], x=700, y=-320)
        # hair strands
        inc = g.n('ShaderNodeNewGeometry', 300, -820)
        H = g.vmath('NORMALIZE', g.vmath('ADD', light_dir, inc.outputs['Incoming'], x=400, y=-780).outputs[0], x=500, y=-780).outputs[0]
        hl = g.math('MULTIPLY_ADD', g.vmath('DOT_PRODUCT', ns, H, x=600, y=-760).outputs['Value'], 0.5, 0.5, x=700, y=-760)
        nl = g.vmath('DOT_PRODUCT', ns, light_dir, x=600, y=-840).outputs['Value']
        att = g.math('SQRT', g.math('MULTIPLY_ADD', nl, 0.5, 0.5, x=700, y=-840, clamp=True), x=780, y=-840)
        face = g.math('MULTIPLY_ADD', nl, 0.75, 0.25, x=780, y=-900, clamp=True)
        e0 = g.math('ADD', g.math('MULTIPLY', hl, att, x=850, y=-760), i['Spec Mask'], x=920, y=-760)
        st = g.smooth(e0, 1.0, g.math('ADD', 1.0, i['Hair Soft'], x=920, y=-820), x=1000, y=-760, label='painted strands')
        hs = g.math('MULTIPLY', g.math('MULTIPLY', st, face, x=1080, y=-780), i['Hair Spec'], x=1150, y=-780)
        sp = g.mix(hair_on, sp, hs, kind='FLOAT', x=1250, y=-600)
        sp = g.math('MULTIPLY', sp, mask_off, x=1350, y=-600)
        col = g.mix(i['Metal'], i['Spec Color'], base, x=700, y=-420)
        return col, sp
    finally:
        g.parent_frame = prev


def rim(g, i, nrm, mask, safe_scale):
    """Screen-space rim: compare scene depth a little outside the silhouette."""
    fr = g.frame('Screen Rim', 230, -680)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        vpo, own = view_pos(g)
        vn = g.n('ShaderNodeVectorTransform', 250, -700, vector_type='NORMAL',
                 convert_from='WORLD', convert_to='CAMERA')
        g.L(nrm, vn.inputs[0])
        sep = g.n('ShaderNodeSeparateXYZ', 400, -700)
        g.L(vn.outputs[0], sep.inputs[0])
        flat = g.n('ShaderNodeCombineXYZ', 520, -700)
        g.L(sep.outputs[0], flat.inputs[0])
        g.L(sep.outputs[1], flat.inputs[1])
        d = g.vmath('NORMALIZE', flat.outputs[0], x=640, y=-700).outputs[0]
        w = g.math('MULTIPLY', i['Rim Width'], g.math('MULTIPLY', safe_scale, 0.009, x=560, y=-800), x=640, y=-800)
        off = g.vmath('MULTIPLY_ADD', d, w, vpo, x=780, y=-700).outputs[0]
        ss = g.n('ShaderNodeScreenspaceInfo', 920, -700)
        g.L(off, ss.inputs['View Position'])
        diff = g.math('SUBTRACT', ss.outputs['Scene Depth'], own, x=1060, y=-700)
        d_lo = g.math('MULTIPLY', safe_scale, 0.12, x=1060, y=-780)
        d_hi = g.math('MULTIPLY', safe_scale, 0.30, x=1060, y=-830)
        r = g.smooth(diff, d_lo, d_hi, x=1200, y=-700, label='depth edge')
        return g.math('MULTIPLY', r, mask, x=1330, y=-700)
    finally:
        g.parent_frame = prev


def matcap(g, i, tot, noteye):
    """Blend a matcap colour onto the shaded colour: lerp / add / overlay (soft sheen)."""
    fr = g.frame('MatCap Blend', 1380, -100)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        amt = g.math('MULTIPLY', i['MatCap Alpha'], noteye, x=1450, y=-120, clamp=True, label='matcap amount')
        mc = i['MatCap']
        lerp = g.mix(amt, tot, mc, x=1550, y=-200)
        add = g.vmath('MULTIPLY_ADD', mc, amt, tot, x=1550, y=-300).outputs[0]
        half = g.mix(amt, (0.5, 0.5, 0.5, 1), mc, x=1550, y=-400)
        ov = g.n('ShaderNodeMix', 1700, -400, data_type='RGBA', blend_type='OVERLAY')
        ov.inputs[0].default_value = 1.0
        g.L(tot, ov.inputs[6])
        g.L(half, ov.inputs[7])
        m0 = g.math('LESS_THAN', i['MatCap Mode'], 0.5, x=1650, y=-120)
        m1 = g.math('LESS_THAN', i['MatCap Mode'], 1.5, x=1650, y=-170)
        r = g.mix(m1, ov.outputs[2], add, x=1850, y=-300)
        res = g.mix(m0, r, lerp, x=1950, y=-250)
        return g.vmath('MAXIMUM', res, g.vmath('SCALE', tot, 0.6, x=1950, y=-330).outputs[0], x=2000, y=-250).outputs[0]   # a dark matcap rim never blacks out the surface
    finally:
        g.parent_frame = prev


def grade(g, i, col):
    fr = g.frame('Tone Grade', 1420, 120)
    prev = g.parent_frame
    g.parent_frame = fr
    try:
        safe_col = g.vmath('MAXIMUM', col, (0.0, 0.0, 0.0), x=1440, y=0, label='clamp >= 0').outputs[0]
        col = g.vmath('SCALE', safe_col, None, x=1520, y=0)
        g.L(i['Exposure'], col.inputs[3])
        x = col.outputs[0]
        a = g.vmath('MULTIPLY_ADD', x, (2.51, 2.51, 2.51), (0.03, 0.03, 0.03), x=1600, y=100).outputs[0]
        num = g.vmath('MULTIPLY', x, a, x=1700, y=100).outputs[0]
        b = g.vmath('MULTIPLY_ADD', x, (2.43, 2.43, 2.43), (0.59, 0.59, 0.59), x=1600, y=0).outputs[0]
        den = g.vmath('MULTIPLY_ADD', x, b, (0.14, 0.14, 0.14), x=1700, y=0).outputs[0]
        aces = g.vmath('DIVIDE', num, den, x=1800, y=50).outputs[0]
        col = g.mix(i['Tone Curve'], x, aces, x=1900, y=50)
        hs = g.n('ShaderNodeHueSaturation', 2000, 50)
        g.L(i['Saturation'], hs.inputs['Saturation'])
        g.L(col, hs.inputs['Color'])
        return hs.outputs[0]
    finally:
        g.parent_frame = prev


def build(name=NAME, reuse_existing=True):
    """Build ZZZ_Toon_Core node group inside Goo Engine 4.4."""
    ensure_goo_nodes()
    ng = _ensure_tree(name, reuse_existing)
    make_interface(ng)
    g = G(ng)
    gi = g.n('NodeGroupInput', -1900, 0)
    go = g.n('NodeGroupOutput', 2650, 0)
    i = gi.outputs

    # Normalize direction vectors and guard Model Scale at entry
    in_fr = g.frame('Entry Normalization', -1700, 300)
    g.parent_frame = in_fr
    safe_scale = g.math('MAXIMUM', i['Model Scale'], 1e-4, x=-1620, y=40, label='safe scale')
    light_dir = g.vmath('NORMALIZE', i['Light Dir'], x=-1620, y=140, label='unit light').outputs[0]
    has_face_light = g.math('GREATER_THAN', g.vmath('LENGTH', i['Face Light Dir'], x=-1620, y=195).outputs['Value'], 0.5, x=-1540, y=195)
    face_light_unit = g.vmath('NORMALIZE', i['Face Light Dir'], x=-1500, y=195).outputs[0]
    face_light_dir = g.vmath('NORMALIZE', g.mix(has_face_light, light_dir, face_light_unit, kind='VECTOR', x=-1430, y=195), x=-1360, y=195).outputs[0]
    head_fwd = g.vmath('NORMALIZE', i['Head Forward'], x=-1620, y=240, label='unit head fwd').outputs[0]
    head_right = g.vmath('NORMALIZE', i['Head Right'], x=-1620, y=340, label='unit head right').outputs[0]
    face = g.math('COMPARE', i['Domain'], 1.0, 0.1, x=-1500, y=200)
    eye = g.math('COMPARE', i['Domain'], 2.0, 0.1, x=-1500, y=100)
    noteye = g.math('SUBTRACT', 1.0, eye, x=-1350, y=100)
    g.parent_frame = None

    base = i['Base Color']
    # nose-tip line: painted into the face texture alpha, revealed only while looking front-on;
    # Incoming points from surface toward camera -> looking down gives dot(Incoming, up) > 0, so subtract d_u.
    nose_fr = g.frame('Nose Tip Line', -1520, -920)
    g.parent_frame = nose_fr
    gv = g.n('ShaderNodeNewGeometry', -1500, -950)
    inc = gv.outputs['Incoming']
    up = g.vmath('NORMALIZE', g.vmath('CROSS_PRODUCT', head_right, head_fwd, x=-1400, y=-1000).outputs[0], x=-1330, y=-1000).outputs[0]
    d_f = g.vmath('DOT_PRODUCT', inc, head_fwd, x=-1250, y=-950).outputs['Value']
    d_u = g.vmath('DOT_PRODUCT', inc, up, x=-1250, y=-1050).outputs['Value']
    pitch_mix = g.smooth(g.math('SUBTRACT', 0.85, d_u, x=-1150, y=-1050, clamp=True), 0.0, 0.75, x=-1050, y=-1050)
    thr = g.mix(pitch_mix, i['Nose Down'], i['Nose Front'], kind='FLOAT', x=-950, y=-1000)
    seen = g.smooth(g.math('SUBTRACT', d_f, thr, x=-860, y=-950), 0.0, 0.02, x=-760, y=-950)
    nose = g.math('MULTIPLY', g.math('SUBTRACT', seen, i['Nose Alpha'], x=-680, y=-950, clamp=True),
                  g.math('MULTIPLY', i['Nose Line'], face, x=-680, y=-1010), x=-580, y=-950, label='nose line')
    base = g.mix(nose, base, i['Nose Color'], x=-480, y=-950)
    # 非皮肤反照率色彩提纯曲线：power = 1.4375 + lum * 0.2875
    base_lum = g.vmath('DOT_PRODUCT', base, (0.2126, 0.7152, 0.0722), x=-420, y=-820).outputs['Value']
    purify_pow = g.math('MULTIPLY_ADD', base_lum, 0.2875, 1.4375, x=-340, y=-820)
    purify_gm = g.n('ShaderNodeGamma', -260, -820, label='albedo purify')
    g.L(base, purify_gm.inputs['Color'])
    g.L(purify_pow, purify_gm.inputs['Gamma'])
    purify_fac = g.math('MULTIPLY', g.math('MULTIPLY', i['Albedo Purify'], g.math('SUBTRACT', 1.0, i['Skin Mask'], x=-340, y=-760, clamp=True), x=-260, y=-760), noteye, x=-180, y=-760)
    base = g.mix(purify_fac, base, purify_gm.outputs[0], x=-100, y=-820)
    g.parent_frame = None

    # Normal preparation + painted shade detail
    nrm_fr = g.frame('Normal & Detail Darken', -1520, 620)
    g.parent_frame = nrm_fr
    geo = g.n('ShaderNodeNewGeometry', -1500, -300)
    has = g.math('GREATER_THAN', g.vmath('LENGTH', i['Normal'], x=-1500, y=-450).outputs['Value'], 0.5, x=-1350, y=-450)
    nb = g.math('MULTIPLY', has, i['Normal Blend'], x=-1250, y=-520)
    nrm = g.vmath('NORMALIZE', g.mix(nb, geo.outputs['Normal'], i['Normal'], kind='VECTOR',
                                     x=-1200, y=-400), x=-1100, y=-400).outputs[0]
    g.parent_frame = None

    occ = screen_shadow(g, i, light_dir)
    t, hl_pix = lighting(g, i, nrm, occ)

    g.parent_frame = nrm_fr
    sg = g.n('ShaderNodeShaderInfo', -1300, 560, label='Light (mesh normal)')
    d_raw = g.math('SUBTRACT', sg.outputs['Half-lambert factor'], hl_pix, x=-1150, y=560)
    dd = g.math('MULTIPLY', g.math('MULTIPLY', d_raw, 6.0, x=-1050, y=560, clamp=True), g.math('MULTIPLY', has, i['Detail Dark'], x=-1050, y=520), x=-950, y=540)
    gm = g.n('ShaderNodeGamma', -850, 540, label='detail darken')
    g.L(base, gm.inputs['Color'])
    g.L(g.math('MULTIPLY_ADD', dd, 1.5, 1.0, x=-950, y=500), gm.inputs['Gamma'])
    base = gm.outputs[0]
    g.parent_frame = None

    tface, gsel = face_term(g, i, face_light_dir, head_fwd, head_right)
    tf = g.math('SUBTRACT', tface, g.math(
        'MULTIPLY', occ, g.math('MULTIPLY', i['Receive Shadow'], 0.5, x=-560, y=-120),
        x=-460, y=-120), x=-420, y=-250, label='t face - screen shadow')
    fmask = g.math('MULTIPLY', face, i['Face Mask'], x=-450, y=150, label='face region')
    t = g.mix(eye, t, 2.0, kind='FLOAT', x=-300, y=100)

    palette = _band_palette(g, i, safe_scale)
    lit_b, s2_b = bands(g, i, t, base, occ, i['Softness'], palette, is_face=False, y_offset=0)
    soft_f = g.mix(g.math('MULTIPLY', g.math('SUBTRACT', gsel, 0.5, x=-300, y=-1100), 2.5, x=-200, y=-1100, clamp=True),
                   i['Face Soft'], 0.03, kind='FLOAT', x=-100, y=-1100)
    lit_f, s2_f = bands(g, i, tf, base, occ, soft_f, palette, is_face=True, y_offset=-1400)

    lit = g.mix(fmask, lit_b, lit_f, x=1000, y=400)
    s2 = g.mix(fmask, s2_b, s2_f, kind='FLOAT', x=1000, y=300)

    sc, sp = specular(g, i, nrm, base, noteye, light_dir, safe_scale)
    spec = g.vmath('SCALE', g.vmath('MULTIPLY', sc, sp, x=1000, y=-300).outputs[0],
                   g.math('MULTIPLY_ADD', i['Metal'], 4.0, 1.0, x=1050, y=-380), x=1100, y=-300).outputs[0]   # metal: highlights run far above 1
    # 面部中心柔和双线/鼻颊高光（face_high）：基于面部主光半角向量 (N·H)^10
    h_face = g.vmath('NORMALIZE', g.vmath('ADD', face_light_dir, geo.outputs['Incoming'], x=860, y=-480).outputs[0], x=940, y=-480).outputs[0]
    nh_face = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', nrm, h_face, x=1000, y=-480).outputs['Value'], 0.0, x=1060, y=-480)
    face_hi = g.math('POWER', nh_face, 10.0, x=1120, y=-480)
    face_hi_w = g.math('MULTIPLY', g.math('MULTIPLY', face_hi, i['Face Spec Mask'], x=1180, y=-480),
                       g.math('MULTIPLY', i['Face Spec Strength'], fmask, x=1180, y=-540), x=1240, y=-480)
    spec = g.vmath('ADD', spec, g.vmath('SCALE', i['Spec Color'], face_hi_w, x=1260, y=-420).outputs[0], x=1280, y=-340).outputs[0]
    r = rim(g, i, nrm, g.math('MULTIPLY', s2, noteye, x=1300, y=-600), safe_scale)
    rimt = g.vmath('MULTIPLY', i['Rim Color'], base, x=1400, y=-780).outputs[0]   # tinted by albedo
    rimc = g.vmath('MULTIPLY', rimt, g.math('MULTIPLY', r, i['Rim Strength'], x=1400, y=-700), x=1500, y=-700).outputs[0]
    diff = g.vmath('SCALE', lit, g.math('SUBTRACT', 1.0, g.math('MULTIPLY', i['Metal'], i['Metal Diffuse Darken'], x=1000, y=-100), x=1100, y=-100), x=1200, y=0)
    pre = g.vmath('ADD', diff.outputs[0], spec, x=1300, y=0).outputs[0]
    # Safe clamped screen blend: pre + clamp(rimc, 0, 1) * max(1 - pre, 0) (never darkens HDR metal > 1)
    rimc_clamped = g.vmath('MINIMUM', g.vmath('MAXIMUM', rimc, (0.0, 0.0, 0.0), x=1330, y=-100).outputs[0], (1.0, 1.0, 1.0), x=1380, y=-100).outputs[0]
    one_minus_pre = g.vmath('MAXIMUM', g.vmath('SUBTRACT', (1.0, 1.0, 1.0), pre, x=1330, y=-180).outputs[0], (0.0, 0.0, 0.0), x=1380, y=-180).outputs[0]
    tot = g.vmath('MULTIPLY_ADD', rimc_clamped, one_minus_pre, pre, x=1450, y=-50, label='safe rim screen').outputs[0]

    tot = matcap(g, i, tot, noteye)

    # Chrome metallic reflection
    chr_fr = g.frame('Chrome Reflection', 1680, -860)
    g.parent_frame = chr_fr
    sepb = g.n('ShaderNodeSeparateColor', 1700, -640, label='albedo max')
    g.L(base, sepb.inputs[0])
    mxc = g.math('MAXIMUM', g.math('MAXIMUM', sepb.outputs[0], sepb.outputs[1], x=1760, y=-640), sepb.outputs[2], x=1820, y=-640)
    invm = g.math('DIVIDE', 1.0, g.math('MAXIMUM', mxc, 0.05, x=1860, y=-660), x=1900, y=-660)
    mnc = g.math('MINIMUM', g.math('MINIMUM', sepb.outputs[0], sepb.outputs[1], x=1760, y=-700), sepb.outputs[2], x=1820, y=-700)
    sat = g.math('MULTIPLY', g.math('SUBTRACT', mxc, mnc, x=1900, y=-700), invm, x=1960, y=-700, label='albedo saturation')
    gate = g.math('MULTIPLY', g.smooth(sat, 0.3, 0.65, x=2020, y=-700), i['Chrome Tint'], x=2080, y=-700)   # only clearly coloured metal (gold) takes a hue
    bright = g.mix(0.6, 1.0, mxc, kind='FLOAT', x=2080, y=-760)                                           # dark metal reflects less
    kh = g.n('ShaderNodeHueSaturation', 2100, -820, label='gold deepen')       # coloured metal: richer and darker than its plain albedo
    kh.inputs['Saturation'].default_value = 1.45
    kh.inputs['Value'].default_value = 0.87
    kh.inputs['Hue'].default_value = 0.49   # a touch warmer: pure gold, not green-gold
    g.L(base, kh.inputs['Color'])
    keep = kh.outputs[0]
    tint_c = g.vmath('SCALE', g.mix(gate, WHITE, keep, x=2140, y=-660), bright, x=2200, y=-660).outputs[0]
    shade = g.mix(s2, (0.65, 0.65, 0.65, 1), WHITE, x=1950, y=-500)
    refl = g.vmath('MULTIPLY', g.vmath('MULTIPLY', i['MatCap'], tint_c,
                                       x=1900, y=-520).outputs[0], g.vmath('SCALE', shade, 1.3, x=1960, y=-480).outputs[0], x=2000, y=-520).outputs[0]
    cw = g.math('MULTIPLY', g.math('MULTIPLY', g.smooth(i['Metal'], 0.6, 0.9, x=1850, y=-540, label='real metal only'), g.math('MINIMUM', g.math('MULTIPLY', i['MatCap Alpha'], 3.0, x=1800, y=-560), 1.0, x=1850, y=-560), x=1900, y=-560),
                g.math('MULTIPLY', i['Chrome'], noteye, x=1900, y=-600), x=1950, y=-600, clamp=True, label='chrome amount')
    refl = g.vmath('MAXIMUM', refl, g.vmath('SCALE', tot, 0.8, x=2050, y=-560).outputs[0], x=2100, y=-520).outputs[0]   # matcap rims never go darker than the plain shading
    tot = g.mix(cw, tot, refl, x=2050, y=-300)
    g.parent_frame = None

    eyec = g.n('ShaderNodeHueSaturation', 2050, 150, label='eye saturation')
    g.L(i['Eye Saturation'], eyec.inputs['Saturation'])
    g.L(tot, eyec.inputs['Color'])
    skh = g.n('ShaderNodeHueSaturation', 2050, 300, label='skin saturation')   # skin reads a little less pink than the game's -> small saturation lift on skin only
    g.L(g.math('ADD', g.math('MULTIPLY', i['Skin Mask'], 0.09, x=1950, y=300), 1.0, x=2000, y=300), skh.inputs['Saturation'])
    g.L(grade(g, i, tot), skh.inputs['Color'])
    out = g.mix(eye, skh.outputs[0], eyec.outputs[0], x=2100, y=0)   # eyes keep their painted colours
    em_add = g.vmath('SCALE', i['Emission Color'], i['Emission Strength'], x=2120, y=130).outputs[0]
    out = g.vmath('ADD', out, em_add, x=2150, y=60).outputs[0]

    out_fr = g.frame('Output & AOV', 2180, 480)
    g.parent_frame = out_fr
    em = g.n('ShaderNodeEmission', 2200, 100)
    g.L(out, em.inputs['Color'])
    tr = g.n('ShaderNodeBsdfTransparent', 2200, -50)
    ms = g.n('ShaderNodeMixShader', 2400, 50)
    g.L(i['Alpha'], ms.inputs[0])
    g.L(tr.outputs[0], ms.inputs[1])
    g.L(em.outputs[0], ms.inputs[2])
    # multiply mode (eye shadow / tint overlays): transparent BSDF colour darkens what is behind
    mt = g.n('ShaderNodeBsdfTransparent', 2200, -150, label='multiply overlay')
    g.L(g.mix(i['Alpha'], WHITE, out, x=2100, y=-150), mt.inputs['Color'])
    mm = g.n('ShaderNodeMixShader', 2550, 50)
    g.L(i['Multiply Mode'], mm.inputs[0])
    g.L(ms.outputs[0], mm.inputs[1])
    g.L(mt.outputs[0], mm.inputs[2])
    g.L(mm.outputs[0], go.inputs['Shader'])
    g.L(out, go.inputs['Color'])
    # AOV payloads are Core outputs; the wrapper group writes (and masks) the real AOV nodes per material
    one = g.n('ShaderNodeValue', 2400, 300, label='Avatar mask')
    one.outputs[0].default_value = 1.0
    g.L(one.outputs[0], go.inputs['Avatar'])
    vt = g.n('ShaderNodeVectorTransform', 2400, 450, vector_type='VECTOR', convert_from='WORLD', convert_to='CAMERA', label='Normal AOV')
    g.L(geo.outputs['Normal'], vt.inputs[0])
    g.L(vt.outputs[0], go.inputs['AOV Normal'])
    toward = g.math('MAXIMUM', g.vmath('DOT_PRODUCT', geo.outputs['Normal'], light_dir, x=2000, y=-900).outputs['Value'], 0.0, x=2100, y=-900)
    toward = g.math('POWER', toward, 2.0, x=2200, y=-900)   # the rim only appears where the surface faces the light
    gate_l = g.math('MULTIPLY', g.math('MULTIPLY', g.math('MULTIPLY', s2, noteye, x=2300, y=-850), toward, x=2300, y=-900), i['Rim AOV Strength'], x=2350, y=-850)   # lit side only
    g.L(g.vmath('SCALE', rimt, gate_l, x=2400, y=-800).outputs[0], go.inputs['AOV Rim'])
    # 前刘海定向眼透遮罩：位于头部中心前方为 1，后脑勺/马尾自动归 0
    rel_hf = g.vmath('SUBTRACT', geo.outputs['Position'], i['Head Center'], x=2240, y=-560).outputs[0]
    proj_hf = g.math('DIVIDE', g.vmath('DOT_PRODUCT', rel_hf, head_fwd, x=2320, y=-560).outputs['Value'], safe_scale, x=2400, y=-560)
    hair_front = g.smooth(proj_hf, -0.02, 0.06, x=2480, y=-560, label='hair front mask')
    g.L(hair_front, go.inputs['Hair Front'])
    g.parent_frame = None
    return ng


if __name__ == '__main__':
    ng = build()
    print('BUILT', len(ng.nodes), 'nodes', len(ng.interface.items_tree), 'iface items')
