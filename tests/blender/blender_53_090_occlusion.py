# SPDX-License-Identifier: GPL-3.0-or-later
"""W0 proxy test of owner-specific AOVs and depth using the real eye-through group."""
import os
from pathlib import Path
import sys

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT))
from zzz_mmd_toon.scene import renderer_rim


def make_material(name, color, marker=None, alpha=1.):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    emission = tree.nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value = (*color, 1.)
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(emission.outputs[0], output.inputs['Surface'])
    if marker is not None:
        flag = tree.nodes.new('ShaderNodeOutputAOV')
        flag.aov_name = marker
        flag.inputs['Value'].default_value = 1.
    return mat


def card(scene, collection, name, x, z, material):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x + dx, dy, z) for dx, dy in ((-.35, -.35), (.35, -.35), (.35, .35), (-.35, .35))],
                     [], [(0, 1, 2, 3)])
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def socket_link(tree, out_node, out_name, in_node, in_name):
    tree.links.new(out_node.outputs[out_name], in_node.inputs[in_name])


def render(scene, path):
    scene.render.filepath = str(path)
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    return bpy.data.images.load(str(path), check_existing=False)


def sample(image, x):
    w, h = image.size
    data = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(data)
    col = round(w * (.5 + x / 6))
    return data.reshape(h, w, 4)[h//2-3:h//2+4, col-3:col+4, :3]


def main(directory):
    output = Path(directory).resolve()
    output.mkdir(parents=True, exist_ok=False)
    scene = bpy.context.scene
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 6.
    camera.location.z = 3.
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 480, 120, 100
    scene.view_settings.view_transform = 'Standard'
    scene.eevee.taa_render_samples = 4
    base = scene.view_layers[0]
    base.name = 'ViewLayer'
    eye = scene.view_layers.new('Eye A')
    for layer, markers in ((base, ('Hair_A',)), (eye, ('Eye_A',))):
        layer.use_pass_z = True
        for marker in markers:
            flag = layer.aovs.add()
            flag.name, flag.type = marker, 'VALUE'

    hair = bpy.data.collections.new('Own hair')
    scene.collection.children.link(hair)
    eye.layer_collection.children[hair.name].exclude = True
    ha = make_material('A hair', (.08, .65, .10), 'Hair_A')
    hb = make_material('B hair', (.03, .08, .80))
    ea = make_material('A eye', (.90, .04, .04), 'Eye_A')
    eb = make_material('B eye', (.80, .8, .04))
    hand = make_material('Hand or prop', (.6, .4, .3))
    for n, x in enumerate((-2., -1., 0., 1., 2.)):
        card(scene, scene.collection, f'A eyes {n}', x, -.1, ea)
        if n != 1:
            card(scene, hair, f'A hair {n}', x, 0., ha)
        if n == 1:
            card(scene, scene.collection, 'Foreign hair', x, 0., hb)
        if n == 2:
            card(scene, scene.collection, 'Foreign hand between own hair and eye', x, -.04, hand)
        if n == 3:
            card(scene, scene.collection, 'Foreign eye between own hair and eye', x, -.04, eb)
        if n == 4:
            card(scene, scene.collection, 'Foreground prop in front of own hair', x, .10, hand)
    tree = bpy.data.node_groups.new('W0 eye ownership', 'CompositorNodeTree')
    scene.compositing_node_group = tree
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    image = tree.nodes.new('NodeGroupOutput')
    source = tree.nodes.new('CompositorNodeRLayers')
    source.scene, source.layer = scene, base.name
    reveal = tree.nodes.new('CompositorNodeRLayers')
    reveal.scene, reveal.layer = scene, eye.name
    composite = tree.nodes.new('CompositorNodeGroup')
    composite.node_tree = renderer_rim.eye_through_group('ownership-proxy', depth=True)
    composite.inputs['BrowOpacity'].default_value = 0.
    for node, name, target in ((source, 'Image', 'BodyImage'), (source, 'Depth', 'BodyDepth'),
                               (source, 'Hair_A', 'HairMask'), (reveal, 'Image', 'EyeImage'),
                               (reveal, 'Depth', 'EyeDepth'), (reveal, 'Eye_A', 'EyeMask')):
        socket_link(tree, node, name, composite, target)
    socket_link(tree, composite, 'Image', image, 'Image')
    composite.inputs['EyeOpacity'].default_value = 0.
    disabled = render(scene, output / 'off.png')
    composite.inputs['EyeOpacity'].default_value = 1.
    enabled = render(scene, output / 'on.png')
    delta = [float(np.abs(sample(disabled, x) - sample(enabled, x)).max()) for x in (-2., -1., 0., 1., 2.)]
    print('W0_OCCLUSION own hair, foreign hair, hand, foreign eye, foreground prop', delta, flush=True)
    assert delta[0] > .25, delta
    assert max(delta[1:]) <= 1/255, delta


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1])
