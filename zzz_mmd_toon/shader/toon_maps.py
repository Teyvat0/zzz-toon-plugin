# SPDX-License-Identifier: MIT
"""ZZZ_Toon_Maps: decodes the game's data textures into plain floats/vectors
for ZZZ_Toon_Core. (LightTex RG=tangent normal xy, B=shade bias;
OtherData R=material id, G=metal, B=spec mask; OtherData2 R=AO, G=smooth.)
"""
import bpy
from .toon_lib import G, layout_group

NAME = 'ZZZ_Toon_Maps'
C, F, V = 'NodeSocketColor', 'NodeSocketFloat', 'NodeSocketVector'
INS = [('Light Tex', C, (0.5, 0.5, 0.5, 1)), ('Other Data', C, (0, 0, 0, 1)),
       ('Other Data 2', C, (1, 1, 1, 1)), ('Bump Scale', F, 1.0)]
OUTS = [('Normal', V), ('Shade Bias', F), ('AO', F), ('Metal', F),
        ('Spec Mask', F), ('Smooth', F), ('ID', F), ('MatCap Mask', F), ('MatCap UV', V),
        ('Emission Mask', F)]


def build(name=NAME, reuse_existing=True):
    if reuse_existing:
        ng = bpy.data.node_groups.get(name) or bpy.data.node_groups.new(name, 'ShaderNodeTree')
        ng.nodes.clear()
    else:
        ng = bpy.data.node_groups.new(name, 'ShaderNodeTree')
    ng.interface.clear()
    for n, t, d in INS:
        s = ng.interface.new_socket(n, in_out='INPUT', socket_type=t)
        s.default_value = d
        if n == 'Bump Scale':
            s.min_value = 0.0
    for n, t in OUTS:
        ng.interface.new_socket(n, in_out='OUTPUT', socket_type=t)

    g = G(ng)
    fr_split = g.frame('01 · Texture Channel Split', color=(0.15, 0.21, 0.27))
    fr_nrm = g.frame('02 · Tangent Normal & MatCap UV', color=(0.14, 0.24, 0.20))
    fr_bias = g.frame('03 · Shade Bias & Direct Channels', color=(0.24, 0.19, 0.14))
    go = g.n('NodeGroupOutput')
    o = go.inputs

    g.parent_frame = fr_split
    gi_s = g.sub_input(label='Texture Inputs')

    def sep(sock, lbl):
        s = g.n('ShaderNodeSeparateColor', label=lbl)
        g.L(sock, s.inputs[0])
        return s.outputs

    L = sep(gi_s.outputs['Light Tex'], 'Split Light Tex (RG=Nrm, B=Bias)')
    M = sep(gi_s.outputs['Other Data'], 'Split OtherData (R=ID, G=Metal, B=Spec)')
    A = sep(gi_s.outputs['Other Data 2'], 'Split OtherData2 (R=AO, G=Smooth, B=MatCap)')

    g.parent_frame = fr_nrm
    gi_n = g.sub_input(label='Normal Inputs')
    x = g.math('SUBTRACT', g.math('MULTIPLY', L[0], 2.0), 1.0, label='Tangent X')
    y = g.math('SUBTRACT', g.math('MULTIPLY', L[1], 2.0), 1.0, label='Tangent Y')
    r2 = g.math('ADD', g.math('MULTIPLY', x, x), g.math('MULTIPLY', y, y), label='X^2 + Y^2')
    z = g.math('SQRT', g.math('SUBTRACT', 1.0, r2, clamp=True), label='Tangent Z')
    comb = g.n('ShaderNodeCombineColor', label='Pack Tangent Normal')
    g.L(L[0], comb.inputs[0])
    g.L(L[1], comb.inputs[1])
    g.L(g.math('MULTIPLY_ADD', z, 0.5, 0.5), comb.inputs[2])
    nm = g.n('ShaderNodeNormalMap', label='Tangent -> World Normal')
    g.L(comb.outputs[0], nm.inputs['Color'])
    g.L(gi_n.outputs['Bump Scale'], nm.inputs['Strength'])
    vn = g.n('ShaderNodeVectorTransform', vector_type='NORMAL',
             convert_from='WORLD', convert_to='CAMERA', label='View Space Normal')
    g.L(nm.outputs[0], vn.inputs['Vector'])
    # matcap lookup coordinate (radius .46: silhouette normals stay inside the image disc, no black edge ring)
    uv = g.vmath('MULTIPLY_ADD', vn.outputs[0], (0.46, 0.46, 0.0), (0.5, 0.5, 0.0), label='MatCap UV (r=0.46)')

    g.parent_frame = fr_bias
    shade_bias = g.math('MULTIPLY', g.math('SUBTRACT', L[2], 0.5), 4.0, label='Shade Bias (2B-1)*2')
    g.parent_frame = None

    g.L(nm.outputs[0], o['Normal'])
    g.L(uv.outputs[0], o['MatCap UV'])
    g.L(A[2], o['MatCap Mask'])
    g.L(A[2], o['Emission Mask'])
    g.L(shade_bias, o['Shade Bias'])
    for name_out, src in (('AO', A[0]), ('Smooth', A[1]), ('ID', M[0]),
                          ('Metal', M[1]), ('Spec Mask', M[2])):
        g.L(src, o[name_out])

    layout_group(ng, frame_order=[fr_split, fr_nrm, fr_bias], x_gap=110.0, y_pad=56.0, frame_gap=150.0)
    return ng


if __name__ == '__main__':
    print('MAPS', len(build().nodes))
