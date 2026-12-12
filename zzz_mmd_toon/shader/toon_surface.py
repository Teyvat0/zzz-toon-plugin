# SPDX-License-Identifier: MIT
"""`ZZZ_Toon_Core` 表面连线模块：将贴图与 JSON 材质参数接入核心着色器与数据解码组。

`materials.build_material` 负责创建节点与图像；本模块管理共享核心/解码组、参数默认值与连线规则。
"""
import sys
import json

import bpy
from .toon_lib import G
from .toon_core import INPUTS, NPR_EXTENSION_INPUTS, F, C, I, V
from . import toon_build, toon_build_npr53, toon_maps

from ..core.constants import ADDITIVE_OVERLAY_MARK, is_additive_overlay  # noqa: F401  (re-exported)

VERSION = '16'
NPR_VERSION = '17'
_LIVE_CORE = {
    'Hair Spec', 'Hair Soft', 'Head Sphere', 'Hair Mode', 'Hair Width', 'Hair Tint',
    'Hair Offset', 'Hair Ellipsoid', 'Hair Debug', 'Hair Shadow Tint', 'Hair Light Tint',
    'Hair Color Curve', 'Light Edge', 'Softness', 'Face Bias', 'Face Soft', 'Face Spec Strength',
    'Cheek Fill', 'Shallow Tint', 'Deep Tint', 'Eye Front Min', 'Eye Look Up', 'Eye Look Down',
    'Fringe Mode', 'Fringe Strength', 'Fringe Offset', 'Fringe Softness', 'Fringe Color', 'Fringe Debug',
    'Additional Band', 'Skin Protection', 'Reflection Tint', 'Material Anisotropy', 'Shadow Depth', 'Glossiness',
    'Spec Size', 'Spec Soft', 'Spec Color', 'MatCap Alpha', 'Chrome', 'Stocking Amount',
    'Stocking Density', 'Stocking Power', 'Emission Strength', 'Emission Color', 'Rim Strength', 'Rim Color',
}
CORE_NODE, MAPS_NODE = 'ZZZ_Toon', 'ZZZ_Toon_Maps'
BASE_TINT, ALPHA_MUL = 'ZZZ_BaseTint', 'ZZZ_AlphaMul'   # nodes game_bridge rewires for live morphs
HAIR_SPEC, HAIR_SATURATION = 0.24, 1.00
FACE_GLOW, FACE_TERMINATOR = 0.3, (1.0, 0.78, 0.70, 1.0)
STOPS = (0.0, 0.2, 0.4, 0.6, 0.8)   # floor(clamp(R*5, 0, 4)) = 0..4 -> id = 4 - f

# JSON-driven parameters (name = JSON key without the leading underscore) and their defaults
DEFAULTS = {
    'Color': (1.0, 1.0, 1.0, 1.0),
    'NoseLineHoriDisp': 0.92,
    'NoseLineLkDnDisp': 0.62,
    'AlbedoSmoothness': 0.03,
    'Glossiness': 0.5,
    'SpecIntensity': 0.1,
    'Emission': 0.0,
    'SkinMatId': 5,
    'SpecularColor': (1.0, 1.0, 1.0, 1.0),
    'UseMatCapMask': 0.0,
    'EmissionIntensity': 1.0,
    'EyeColorIntensity': 1.0,
}
COLORS = {'Color', 'SpecularColor'}
for _k in range(1, 6):
    _s = '' if _k == 1 else str(_k)
    DEFAULTS.update({
        'ShallowColor' + _s: (0.610494, 0.610494, 0.610494, 1.0),
        'ShadowColor' + _s: (0.323142, 0.323142, 0.323142, 1.0),
        'OutlineColor' + _s: (1.0, 1.0, 1.0, 1.0),
        'EmissionColor' + _s: (0.0, 0.0, 0.0, 1.0),
        'MatCapColorTint' + _s: (1.0, 1.0, 1.0, 1.0),
        'MatCapColorBurst' + _s: 1.0, 'MatCapAlphaBurst' + _s: 1.0, 'MatCapBlendMode' + _s: 0,
        'HighlightShape' + _s: 0.0,
        'SpecularColor' + _s: (1.0, 1.0, 1.0, 1.0),
        'SpecularRange' + _s: 0.35,
        'ToonSpecular' + _s: 1.0,
        'ModelSize' + _s: 5.0,
        'ShapeSoftness' + _s: 0.1,
    })
    COLORS.add('SpecularColor' + _s)
    COLORS.update(('ShallowColor' + _s, 'ShadowColor' + _s, 'OutlineColor' + _s, 'EmissionColor' + _s, 'MatCapColorTint' + _s))


def suffix(index):
    return str(index) if index > 1 else ''


def _default_core_builder():
    if hasattr(bpy.types, 'ShaderNodeShaderInfo'):
        return toon_build, 'goo44'
    if all(hasattr(bpy.types, t) for t in toon_build_npr53.NPR53_REQUIRED_NODES):
        return toon_build_npr53, 'npr53'
    missing = [t for t in toon_build_npr53.NPR53_REQUIRED_NODES if not hasattr(bpy.types, t)]
    raise RuntimeError('需要 Goo Engine 4.4 的 ShaderInfo 节点，或 Blender 5.3 原生 NPR 节点；当前缺少: ' + ', '.join(missing))


def core_groups(owner, *, core_builder=None, backend_tag=None):
    """Build (or reuse) the shared ZZZ_Toon_Core / ZZZ_Toon_Maps groups for this owner without overwriting others."""
    pair = []
    default_mod, default_tag = _default_core_builder()
    active_tag = backend_tag or default_tag
    core_fn = core_builder or default_mod.build
    for role_name, build_fn, tag in (
        (toon_build.NAME, core_fn, active_tag),
        (toon_maps.NAME, toon_maps.build, None),
    ):
        version = NPR_VERSION if tag == 'npr53' else VERSION
        tree = next((group for group in bpy.data.node_groups
                     if group.bl_idname == 'ShaderNodeTree'
                     and group.get('zzz_toon_role') == role_name
                     and group.get('zzz_owner') == owner
                     and group.get('zzz_toon_version') == version
                     and group.get('zzz_toon_backend') == tag), None)
        if tree is None:
            tree = build_fn(name=role_name, reuse_existing=False)
            tree['zzz_toon_role'] = role_name
            tree['zzz_toon_version'], tree['zzz_owner'] = version, owner
            if tag is not None:
                tree['zzz_toon_backend'] = tag
            if tag == 'npr53':
                types = {F: 'FLOAT', C: 'RGBA', I: 'INT', V: 'VECTOR'}
                tree['zzz_editable_inputs'] = json.dumps({
                    name: {'type': types[kind], 'min': lo, 'max': hi}
                    for _, name, kind, _, lo, hi in INPUTS + NPR_EXTENSION_INPUTS if name in _LIVE_CORE
                }, sort_keys=True)
            tree.use_fake_user = True
        pair.append(tree)
    return pair


def nodes(tree, owner, output, x=200, y=200):
    """Create the core + maps group nodes and connect the core to the material output."""
    core_tree, maps_tree = core_groups(owner)
    g = G(tree)
    core = g.n('ShaderNodeGroup', x, y, label='ZZZ_Toon', name=CORE_NODE, node_tree=core_tree, width=250)
    maps = g.n('ShaderNodeGroup', x - 300, y, label='Maps', name=MAPS_NODE, node_tree=maps_tree)
    g.L(core.outputs['Shader'], output.inputs['Surface'])
    return core, maps


def ramp(g, fac, p, base, x, y, *, discrete=False):
    """Per-material-id colour via a ColorRamp (id k <-> suffix k+1).

    LINEAR 让 id 落在两槽之间时平滑混合；CONSTANT 会把整片面（裙褶）硬切到某个槽的
    色相上，出现整片偏黄。"""
    r = g.n('ShaderNodeValToRGB', x, y)
    # id 落在两槽之间时 CONSTANT 会把整片面（裙褶）硬切到某个槽色相；改 LINEAR 平滑混合。
    r.color_ramp.interpolation = 'CONSTANT' if discrete else 'LINEAR'
    el = r.color_ramp.elements
    el[1].position = STOPS[-1]
    for stop in STOPS[1:-1]:
        el.new(stop)
    for f, e in enumerate(el):
        e.color = p[base + suffix(4 - f + 1)]
    g.set(r.inputs[0], fac)
    return r.outputs[0]


def _scalar_ramp(g, fac, p, base, x, y, *, lo=0.0, hi=10.0):
    """Per-material-id scalar via constant ColorRamp + Red channel extract."""
    r = g.n('ShaderNodeValToRGB', x, y)
    r.color_ramp.interpolation = 'CONSTANT'
    el = r.color_ramp.elements
    el[1].position = STOPS[-1]
    for stop in STOPS[1:-1]:
        el.new(stop)
    for f, e in enumerate(el):
        val = max(lo, min(hi, float(p[base + suffix(4 - f + 1)])))
        e.color = (val, val, val, 1.0)
    g.set(r.inputs[0], fac)
    sp = g.n('ShaderNodeSeparateColor', x + 180, y)
    g.L(r.outputs[0], sp.inputs[0])
    return sp.outputs[0]


def live_vectors(tree, core):
    """Light and head frame come from the ZZZ_LightHead geometry attributes, so a moved Sun
    or an animated head bone reaches the shader every frame (no baked constants)."""
    g = G(tree)
    x, y = core.location.x - 900, core.location.y + 1000

    def attr(name, dy):
        a = g.n('ShaderNodeAttribute', x, y + dy, label=name, attribute_type='GEOMETRY', attribute_name=name)
        return a.outputs['Vector']
    center = attr('HeadCenter', 0)
    unit = lambda v, dy: g.vmath('NORMALIZE', v, x=x + 250, y=y + dy).outputs['Vector']
    g.L(center, core.inputs['Head Center'])
    g.L(unit(attr('LightDirectionWS', -200), -200), core.inputs['Light Dir'])
    g.L(unit(attr('FaceLightDirectionWS', -300), -300), core.inputs['Face Light Dir'])
    for name, socket, dy in (('HeadForward', 'Head Forward', -450), ('HeadRight', 'Head Right', -650)):
        delta = g.vmath('SUBTRACT', attr(name, dy), center, x=x + 100, y=y + dy)
        g.L(unit(delta.outputs['Vector'], dy), core.inputs[socket])


def wire_caps(tree, c, mp, caps):
    """One image per id (already UV-mapped by Maps), picked by the id decoded from OtherData.
    caps: [(suffix_index 1..5, image node, tint rgb, alpha amount, blend mode)]"""
    if not (c and mp and caps):
        return
    g = G(tree)
    x0, y0 = c.location.x, c.location.y
    # id 1.0 would land in segment 5 and 8-bit dither flips it to 4: clamp to [0, 4]
    f = g.math('MINIMUM', g.math('MAXIMUM', g.math('FLOOR', g.math('MULTIPLY', mp.outputs['ID'], 5.0, x=x0 - 500, y=y0 - 600), x=x0 - 400, y=y0 - 600), 0.0, x=x0 - 380, y=y0 - 600), 4.0, x=x0 - 350, y=y0 - 600)
    col = alp = mod = None
    for k, (suf, t, tint, a, mode) in enumerate(caps):
        y = y0 - 700 - 200 * k
        t.extension = 'EXTEND'
        sel = g.math('COMPARE', f, float(5 - suf), 0.1, x=x0 - 150, y=y)
        tc = g.vmath('MULTIPLY', t.outputs[0], (tint[0], tint[1], tint[2]), x=x0 - 100, y=y)
        cc = g.vmath('SCALE', tc.outputs[0], sel, x=x0 - 50, y=y).outputs[0]
        aa = g.math('MULTIPLY', sel, a, x=x0 - 50, y=y - 60)
        mm = g.math('MULTIPLY', sel, float(mode), x=x0 - 50, y=y - 100)
        col = cc if col is None else g.vmath('ADD', col, cc, x=x0 + 50, y=y).outputs[0]
        alp = aa if alp is None else g.math('ADD', alp, aa, x=x0 + 50, y=y - 60)
        mod = mm if mod is None else g.math('ADD', mod, mm, x=x0 + 50, y=y - 100)
    g.L(col, c.inputs['MatCap'])
    g.L(g.math('MULTIPLY', alp, mp.outputs['MatCap Mask'], x=x0 + 100, y=y0 - 800), c.inputs['MatCap Alpha'])
    g.L(mod, c.inputs['MatCap Mode'])


def _tints(g, core, maps, p, tex, dom, x, y):
    """Per-material-id shade colours (body) or the skin pair (face)."""
    has_id = dom == 3 and tex.get('data')
    core.inputs['Shallow Tint'].default_value = p['ShallowColor5']
    core.inputs['Deep Tint'].default_value = p['ShadowColor5']
    if has_id:
        idf = maps.outputs['ID']
        skin_id = int(round(float(p.get('SkinMatId', 5))))
        if 0 <= skin_id <= 4:
            # M.R 5 段对应 suffix 5..1：id=k 落在 segment (4 - k)
            seg_f = g.math('MINIMUM', g.math('MAXIMUM', g.math('FLOOR', g.math('MULTIPLY', idf, 5.0, x=x - 320, y=y + 700), x=x - 260, y=y + 700), 0.0, x=x - 210, y=y + 700), 4.0, x=x - 160, y=y + 700)
            g.L(g.math('COMPARE', seg_f, float(4 - skin_id), 0.1, x=x - 100, y=y + 700), core.inputs['Skin Mask'])
        else:
            core.inputs['Skin Mask'].default_value = 0.0
        g.L(ramp(g, idf, p, 'ShallowColor', x - 150, y + 300), core.inputs['Shallow Tint'])
        g.L(ramp(g, idf, p, 'ShadowColor', x - 150, y + 500), core.inputs['Deep Tint'])
    elif dom == 1:
        core.inputs['Skin Mask'].default_value = 1.0
        core.inputs['Shallow Tint'].default_value = p['ShallowColor']
        core.inputs['Deep Tint'].default_value = p['ShadowColor']


def _face(g, core, p, tex, x, y):
    if tex.get('main'):
        g.L(tex['main'].outputs['Alpha'], core.inputs['Nose Alpha'])
    core.inputs['Nose Front'].default_value = p['NoseLineHoriDisp']
    core.inputs['Nose Down'].default_value = p['NoseLineLkDnDisp']
    if tex.get('light'):
        g.L(tex['light'].outputs['Alpha'], core.inputs['Face Mask'])
    for key, sdf_name, edge_name, dy in (
        ('light', 'Face SDF', 'Face Edge', -300),
        ('data', 'Face SDF Mirror', 'Face Edge Mirror', -450),
    ):
        node = tex.get(key)
        if node is None:
            continue
        sp = g.n('ShaderNodeSeparateColor', x - 300, y + dy)
        g.L(node.outputs['Color'], sp.inputs[0])
        g.L(sp.outputs[0], core.inputs[sdf_name])
        g.L(sp.outputs[1], core.inputs[edge_name])
        if key == 'light':
            g.L(sp.outputs[1], core.inputs['Face Spec Mask'])
    core.inputs['Glow Amount'].default_value = FACE_GLOW   # warmer terminator: cheeks/jaw fade pink, not grey-beige
    core.inputs['Terminator Glow'].default_value = FACE_TERMINATOR


CHROME_NODE_PREFIX = '_ZZZ53_11'


def apply_chrome_hsv(hue, saturation, value):
    """把镀铬金色 HSV 写进已构建的核心组（D4 可调性）。

    核心组可能被复用（reuse_existing），只设模块常量不生效，所以构建后还要就地改节点。
    返回是否找到并改写了节点。
    """
    bpy = sys.modules.get('bpy')
    if bpy is None:
        return False
    changed = False
    for tree in getattr(bpy.data, 'node_groups', ()):
        if not str(tree.name).startswith(CHROME_NODE_PREFIX):
            continue
        node = next((n for n in tree.nodes
                     if n.bl_idname == 'ShaderNodeHueSaturation'
                     and str(getattr(n, 'label', '')).startswith('Gold Deepen')), None)
        if node is None:
            continue
        node.inputs['Hue'].default_value = float(hue)
        node.inputs['Saturation'].default_value = float(saturation)
        node.inputs['Value'].default_value = float(value)
        node.label = 'Gold Deepen (H=%.2f S=%.2f V=%.2f)' % (float(hue), float(saturation), float(value))
        changed = True
    return changed


def wire(tree, core, maps, role, tex, p, color, alpha, caps, transparent=False, additive=False):
    """tex: image nodes by purpose (main/light/data/data2, None when absent); p: parameters;
    color: linear RGBA; alpha: float; caps: see wire_caps. Domain must already be set on core.
    transparent: glass/sheer slots (e.g. spectacle lenses) take their opacity from the
    painted D.alpha. Other body slots never do: their D.alpha carries other data."""
    g = G(tree)
    x, y = core.location.x, core.location.y
    dom = core.inputs['Domain'].default_value
    tint = g.n('ShaderNodeMixRGB', x - 450, y - 200, blend_type='MULTIPLY', name=BASE_TINT, label=BASE_TINT)
    tint.inputs[0].default_value = 1.0
    tint.inputs[1].default_value = (1.0, 1.0, 1.0, 1.0)
    tint.inputs[2].default_value = color
    if tex.get('main') and tex.get('eye_color'):
        eye_mix = g.n('ShaderNodeMixRGB', x - 620, y - 200, blend_type='MULTIPLY', name='ZZZ_EyeColorMul', label='EyeColor Multiply')
        eye_mix.inputs[0].default_value = max(0.0, min(1.0, float(p.get('EyeColorIntensity', 1.0))))
        g.L(tex['main'].outputs['Color'], eye_mix.inputs[1])
        g.L(tex['eye_color'].outputs['Color'], eye_mix.inputs[2])
        g.L(eye_mix.outputs[0], tint.inputs[1])
    elif tex.get('main'):
        g.L(tex['main'].outputs['Color'], tint.inputs[1])
    g.L(tint.outputs[0], core.inputs['Base Color'])
    am = g.n('ShaderNodeMath', x - 300, y - 700, operation='MULTIPLY', name=ALPHA_MUL, label=ALPHA_MUL)
    am.inputs[0].default_value = alpha
    am.inputs[1].default_value = 1.0
    if dom == 2 and role != 'eye_shadow' and tex.get('main'):   # eyes: live alpha x painted alpha
        g.L(tex['main'].outputs['Alpha'], am.inputs[1])
    elif (transparent or additive) and tex.get('main'):   # transparent / additive: live alpha x painted alpha
        g.L(tex['main'].outputs['Alpha'], am.inputs[1])
    g.L(am.outputs[0], core.inputs['Alpha'])
    # Only Domain 3 (body/hair/wing) feeds tangent-space lightmap & data into Maps
    if dom == 3:
        for key, dst in (('light', 'Light Tex'), ('data', 'Other Data'), ('data2', 'Other Data 2')):
            if tex.get(key):
                g.L(tex[key].outputs['Color'], maps.inputs[dst])
        for name in ('Normal', 'Shade Bias', 'AO', 'Metal', 'Spec Mask'):
            g.L(maps.outputs[name], core.inputs[name])
        # AlbedoSmoothness / Glossiness / HighlightShape / ShapeSoftness / Albedo Purify
        core.inputs['Albedo Purify'].default_value = 0.35
        core.inputs['Softness'].default_value = max(0.005, min(0.35, float(p.get('AlbedoSmoothness', 0.03))))
        gloss = max(0.0, min(1.0, float(p.get('Glossiness', 0.5))))
        if tex.get('data2'):
            g.L(g.math('MULTIPLY', maps.outputs['Smooth'], gloss, x=x - 150, y=y - 250, clamp=True), core.inputs['Glossiness'])
        else:
            core.inputs['Glossiness'].default_value = gloss
        has_id = bool(tex.get('data'))
        # _HighlightShape 在游戏 JSON 中仅为 0/1 造型开关而非高光尺寸，固定保留默认 Spec Size=0.6 以免熄灭高光
        core.inputs['Spec Size'].default_value = 0.6
        if has_id and any(abs(float(p['ShapeSoftness' + suffix(k)]) - 0.1) > 1e-6 for k in range(1, 6)):
            g.L(_scalar_ramp(g, maps.outputs['ID'], p, 'ShapeSoftness', x - 180, y - 90, lo=0.01, hi=1.0), core.inputs['Spec Soft'])
        else:
            core.inputs['Spec Soft'].default_value = max(0.01, min(1.0, float(p.get('ShapeSoftness', 0.1))))
    else:
        if tex.get('data2'):
            g.L(tex['data2'].outputs['Color'], maps.inputs['Other Data 2'])
        g.L(maps.outputs['AO'], core.inputs['AO'])
    # 自发光通道（_Emission = 1 时生效；_UseMatCapMask = 1 时复用 OtherDataTex2.b 分段区域）
    if float(p.get('Emission', 0.0)) > 0.5:
        if dom == 3 and tex.get('data'):
            g.L(ramp(g, maps.outputs['ID'], p, 'EmissionColor', x - 150, y + 660), core.inputs['Emission Color'])
        else:
            core.inputs['Emission Color'].default_value = p['EmissionColor']
        em_int = max(0.0, min(20.0, float(p.get('EmissionIntensity', 1.0))))
        if dom == 3 and tex.get('data2'):
            if float(p.get('UseMatCapMask', 0.0)) > 0.5:
                sub = g.math('SUBTRACT', maps.outputs['Emission Mask'], 0.2, x=x - 220, y=y - 450)
                mask_val = g.math('MULTIPLY', sub, 1.25, x=x - 140, y=y - 450, clamp=True)
            else:
                mask_val = maps.outputs['Emission Mask']
            g.L(g.math('MULTIPLY', mask_val, em_int, x=x - 70, y=y - 450), core.inputs['Emission Strength'])
        else:
            core.inputs['Emission Strength'].default_value = em_int
    _tints(g, core, maps, p, tex, dom, x, y)
    if dom == 1:
        _face(g, core, p, tex, x, y)
    live_vectors(tree, core)
    if role == 'hair' and dom == 3:
        core.inputs['Hair Spec'].default_value = HAIR_SPEC
        core.inputs['Saturation'].default_value = HAIR_SATURATION
        spec_col = p.get('SpecularColor')
        if spec_col is not None and 'Spec Color' in core.inputs:
            core.inputs['Spec Color'].default_value = tuple(spec_col[:3]) + (1.0,)
        if 'Hair Mode' in core.inputs and tex.get('data'):
            # Only fields supplied by the resource can enable the painted branch.
            fields = p.get('_provided', ())
            if any('HighlightShape' + suffix(i) in fields for i in range(1, 6)):
                provided = {
                    'Painted' + suffix(i): float('HighlightShape' + suffix(i) in fields)
                    for i in range(1, 6)
                }
                g.L(_scalar_ramp(g, maps.outputs['ID'], provided, 'Painted', x - 650, y - 2200, hi=1.),
                    core.inputs['Painted Hair'])
                keys = ('HighlightShape', 'SpecularRange', 'ShapeSoftness', 'ModelSize', 'ToonSpecular')
                sockets = ('Sphere Shape', 'Hair Range', 'Hair Segment Softness',
                           'Hair Segment Radius', 'Hair Game Strength')
                ranges = ((0, 1), (.01, 1), (.01, 1), (.1, 8), (0, 4))
                intensity = max(0.0, min(4.0, p['SpecIntensity'] * 10.0))
                core.inputs['Hair Sphere Strength'].default_value = intensity
                material_id = maps.outputs['ID']
                g.L(material_id, core.inputs['Hair Material ID'])
                for i, (key, socket, (lo, hi)) in enumerate(zip(keys, sockets, ranges)):
                    selected = _scalar_ramp(g, material_id, p, key, x - 640, y - 820 - i * 190,
                                            lo=lo, hi=hi)
                    if key == 'ToonSpecular':
                        selected = g.math('MULTIPLY', selected, intensity)
                    if key == 'ModelSize':
                        selected = g.math('MULTIPLY', selected, .2)
                    g.L(selected, core.inputs[socket])
                g.L(ramp(g, material_id, p, 'SpecularColor', x - 640, y - 1830, discrete=True),
                    core.inputs['Spec Color'])
    if role == 'stocking' and dom == 3:
        # 游戏丝袜是不透肉深色织物：默认关闭菲涅尔透肉；纯 PMX 预设自行开启。
        if 'Stocking Amount' in core.inputs:
            core.inputs['Stocking Amount'].default_value = 0.0
            core.inputs['Stocking Density'].default_value = 0.85
            core.inputs['Stocking Power'].default_value = 2.2
    elif role == 'weapon' and dom == 3:
        core.inputs['Chrome'].default_value = 1.15
        core.inputs['Metal Diffuse Darken'].default_value = 0.94
        if not tex.get('data'):
            # 无 _OtherDataTex 时必须先断开上面默认连入的 Maps 输出，否则 default_value 会被连线 0.0 覆盖
            for sock_name, val in (('Metal', 0.85), ('Spec Mask', 0.85), ('Spec Soft', 0.06)):
                sock = core.inputs[sock_name]
                for lnk in list(sock.links):
                    tree.links.remove(lnk)
                sock.default_value = val
            if not tex.get('data2'):
                core.inputs['Glossiness'].default_value = 0.80
    elif role == 'fx':
        if tex.get('main') and not am.inputs[1].is_linked:
            g.L(tex['main'].outputs['Alpha'], am.inputs[1])
        core.inputs['Rim Strength'].default_value = 0.0
        core.inputs['Rim AOV Strength'].default_value = 0.0
        core.inputs['Tone Curve'].default_value = 0.0
        if float(p.get('Emission', 0.0)) <= 0.5:
            g.L(tint.outputs[0], core.inputs['Emission Color'])
            core.inputs['Emission Strength'].default_value = 1.35 if additive else 0.85
    if additive:
        # Additive overlay: fx slots and '+'-named MMD layers such as 髮+ add light instead of covering.
        core.inputs['Additive Mode'].default_value = 1.0
        core.inputs['Rim Strength'].default_value = 0.0
        core.inputs['Rim AOV Strength'].default_value = 0.0
    if dom == 3:
        wire_caps(tree, core, maps, caps)
        if 'Additional Band' in core.inputs and role in ('body', 'weapon') and tex.get('data'):
            g.L(ramp(g, maps.outputs['ID'], p, 'SpecularColor', x - 420, y - 1900, discrete=True),
                core.inputs['Spec Color'])
            if any('SpecularRange' + suffix(i) in p.get('_provided', ()) for i in range(1, 6)):
                g.L(_scalar_ramp(g, maps.outputs['ID'], p, 'SpecularRange', x - 650, y - 2050, lo=.01, hi=1.),
                    core.inputs['Spec Size'])
