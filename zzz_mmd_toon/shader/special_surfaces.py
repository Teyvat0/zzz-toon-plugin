# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in surface layers on the copied per-material graph."""
from .toon_lib import G

from ..core.constants import SPECIAL_SURFACE_OPTIONS as OPTIONS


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
