# SPDX-License-Identifier: GPL-3.0-or-later
"""Head-local and light-space fringe shadow controls."""
import json

from ..core import queries
from . import fringe_depth


def shade_fringe(g, inputs, entry):
    geometry = g.n('ShaderNodeNewGeometry').outputs
    local = g.vmath('SUBTRACT', geometry['Position'], inputs['Head Center']).outputs[0]
    up = g.vmath('CROSS_PRODUCT', entry['Head Right'], entry['Head Forward']).outputs[0]
    height = g.math('DIVIDE', g.vmath('DOT_PRODUCT', local, up).outputs['Value'], entry['Safe Scale'])
    sun = g.vmath('DOT_PRODUCT', entry['Face Light Dir'], up).outputs['Value']
    edge = g.math('MULTIPLY_ADD', sun, -.10, inputs['Fringe Offset'])
    softness = inputs['Fringe Softness']
    band = g.smooth(height, g.math('SUBTRACT', edge, softness), g.math('ADD', edge, softness))
    front = g.vmath('DOT_PRODUCT', entry['Face Light Dir'], entry['Head Forward']).outputs['Value']
    quick = g.math('MULTIPLY', band, g.smooth(front, -.18, .5))
    gap = inputs['Fringe Raster Distance']
    bias = g.math('MULTIPLY_ADD', inputs['Fringe Offset'], .08, .008)
    blocker = g.smooth(gap, bias, g.math('ADD', bias, softness))
    close = g.math('SUBTRACT', 1., g.smooth(gap, .28, .48))
    exact = g.math('MULTIPLY', inputs['Fringe Raster Coverage'], g.math('MULTIPLY', blocker, close))
    valid = g.math('GREATER_THAN', inputs['Fringe Raster Active'], .5)
    use_exact = g.math('MULTIPLY', valid, g.math('GREATER_THAN', inputs['Fringe Mode'], 1.5))
    return g.math('MULTIPLY', g.mix(use_exact, quick, exact, kind='FLOAT'),
                  g.math('GREATER_THAN', inputs['Fringe Mode'], .5))


def configure(faces, hair, keep, owner, scene, scale, *, holder=None):
    """Use per-slot selection on the evaluated character without changing author geometry."""
    if not faces or not hair:
        return {'sources': [], 'fallback': 'No eligible face or opaque hair slots'}
    import bpy
    from mathutils import Vector

    origin = keep['HeadCenter'].matrix_world.translation
    forward = (keep['HeadForward'].matrix_world.translation - origin).normalized()
    selected, labels = {}, {}
    for obj in hair:
        slot = obj['zzz_source_slot']
        in_front = max((obj.matrix_world @ Vector(corner) - origin).dot(forward)
                       for corner in obj.bound_box) > .025 * scale
        selected[slot] = in_front or selected.get(slot, False)
        labels[slot] = obj.get('zzz_source_name', obj.name)
    face_cores = []
    for face in faces:
        material = next((mat for mat in face.data.materials if mat and mat.use_nodes), None)
        wrapper = material.node_tree.nodes.get('ZZZ_GameEnhancement') if material else None
        core = wrapper.node_tree.nodes.get('ZZZ_Toon') if wrapper and wrapper.node_tree else None
        if core is None or 'Fringe Mode' not in core.inputs:
            continue
        face_cores.append((face, core))
    if not face_cores:
        return {'sources': [], 'fallback': 'No face toon core found'}
    group = bpy.data.node_groups.new('ZZZ_FringeShadow', 'GeometryNodeTree')
    group['zzz_owner'] = owner
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
    editable = {}
    for slot, enabled in sorted(selected.items()):
        name = f'Hair slot {slot}'
        socket = group.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketFloat')
        socket.default_value, socket.min_value, socket.max_value = float(enabled), 0., 1.
        socket.description = labels[slot]
        editable[name] = {'type': 'FLOAT', 'min': 0., 'max': 1.}
    group['zzz_editable_inputs'] = json.dumps(editable, sort_keys=True)
    incoming = group.nodes.new('NodeGroupInput')
    outgoing = group.nodes.new('NodeGroupOutput')
    group.links.new(incoming.outputs['Geometry'], outgoing.inputs['Geometry'])
    outgoing.location.x = 240.
    cores = set()
    for face, core in face_cores:
        cores.add(core)
        modifier = face.modifiers.new('ZZZ Fringe Shadow', 'NODES')
        modifier.node_group = group
        for socket in group.interface.items_tree:
            if socket.name in editable:
                queries.gn_mod_set_input(modifier, socket.identifier, socket.default_value)
    fringe_depth.create(scene, sorted(cores, key=lambda core: core.id_data.name), owner, keep, scale, holder=holder)
    return {'sources': [labels[slot] for slot, enabled in selected.items() if enabled],
            'fallback': None if any(selected.values()) else 'No front hair slot found'}
