"""纯代码构建渲染场景：相机、主光、头部空物体、双视图层、世界环境与合成器。"""
import re
import bpy
from ..core import capabilities, queries
from ..shader import backend as shader_backend
from . import light_head, renderer_rim

KEEP = ('Camera', 'Sun', 'HeadCenter', 'HeadForward', 'HeadRight')
_IDS = ('scenes', 'objects', 'collections', 'node_groups', 'lights', 'cameras', 'worlds', 'images')
HEADS = {'HeadCenter': (0., 0., 1.4), 'HeadForward': (0., -.05, 1.4), 'HeadRight': (-.05, 0., 1.4)}


def base(name):
    return re.sub(r'\.\d{3}$', '', name)


def preflight():
    caps = capabilities.require_render_backend()
    return {
        'version': caps['version_string'],
        'backend': caps['active_backend'],
        'capabilities': caps,
    }


def _settings(scene):
    r, e = scene.render, scene.eevee
    r.resolution_x, r.resolution_y, r.resolution_percentage, r.fps = 1280, 960, 100, 30
    r.use_sequencer, r.use_compositing, r.film_transparent = False, True, False
    if hasattr(r, 'compositor_device'):
        r.compositor_device = 'GPU'
    queries.set_image_format(r.image_settings, 'PNG', 'RGBA')
    scene.view_settings.view_transform = 'Standard'
    shader_backend.configure_eevee(scene, init_defaults=True)
    world = bpy.data.worlds.new('World'); world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.bl_idname == 'ShaderNodeBackground')
    bg.inputs[0].default_value = (0.050876, 0.050876, 0.050876, 1.); bg.inputs[1].default_value = 1.
    scene.world = world


def _objects(scene, controls):
    cam_data = bpy.data.cameras.new('Camera'); cam_data.clip_end = 100.
    sun_data = bpy.data.lights.new('Sun', 'SUN')
    is_npr53 = capabilities.probe().get('active_backend') == 'npr53'
    sun_data.energy, sun_data.angle = 1., .00918
    sun_data.use_shadow = bool(is_npr53)
    sun_data.diffuse_factor = 1.0 if is_npr53 else 0.0
    sun_data.specular_factor = sun_data.transmission_factor = 0.
    if is_npr53:
        from ..shader import backend_npr53
        backend_npr53.NPR53Backend.configure_sun_shadow(sun_data, angle=0.055)
    keep = {'Camera': bpy.data.objects.new('Camera', cam_data), 'Sun': bpy.data.objects.new('Sun', sun_data)}
    keep['Camera'].location, keep['Camera'].rotation_euler = (0., -1.8, 1.33), (1.5708, 0., 0.)
    keep['Sun'].rotation_euler = (-0.0873, 0.9774, -0.7854)
    for name, loc in HEADS.items():
        ob = bpy.data.objects.new(name, None)
        ob.empty_display_type, ob.location, ob.hide_render = 'PLAIN_AXES', loc, True
        keep[name] = ob
    for ob in keep.values():
        controls.objects.link(ob)
    scene.camera = keep['Camera']
    return keep


def build(context, owner, eye_opacity=None, brow_opacity=None):
    """Create the whole renderer scene. On failure only IDs created here are removed."""
    before = {key: set(getattr(bpy.data, key)) for key in _IDS}
    old_scene = context.scene
    try:
        return _build(context, owner, eye_opacity=eye_opacity, brow_opacity=brow_opacity)
    except Exception:
        if context.window:
            context.window.scene = old_scene
        transient = set().union(*(set(getattr(bpy.data, key)) - before[key] for key in _IDS))
        if transient:
            bpy.data.batch_remove(ids=transient)
        raise


def _build(context, owner, eye_opacity=None, brow_opacity=None):
    scene = bpy.data.scenes.new('仿ZZZ渲染_' + owner[:8])
    scene['zzz_owner'], scene['zzz_renderer'] = owner, '仿ZZZ渲染'
    if context.window:
        context.window.scene = scene
    _settings(scene)
    main = scene.view_layers[0]; main.name = 'ViewLayer'
    eye = scene.view_layers.new('Eye')
    for layer, aovs in ((main, (('Normal', 'COLOR'), ('Rim', 'COLOR'), ('Hair', 'VALUE'), ('Avatar', 'VALUE'))),
                        (eye, (('Eye', 'VALUE'), ('Eyebrow', 'VALUE')))):
        layer.use_pass_z = True
        for name, kind in aovs:
            aov = layer.aovs.add(); aov.name, aov.type = name, kind
    cols = {}
    for key in ('Collection', 'Eye', 'Hair'):
        cols[key] = bpy.data.collections.new(key)
        scene.collection.children.link(cols[key])
    eye_by_id = {c.collection.as_pointer(): c for c in eye.layer_collection.children}
    eye_by_id[cols['Collection'].as_pointer()].holdout = True
    eye_by_id[cols['Hair'].as_pointer()].exclude = True
    controls = bpy.data.collections.new('ZZZ_控制与灯光_' + owner[:8])
    scene.collection.children.link(controls)
    keep = _objects(scene, controls)
    for ob in keep.values():
        ob['zzz_owner'] = owner
    tree = light_head.build(owner, keep['Sun'], keep['HeadCenter'], keep['HeadForward'], keep['HeadRight'])
    renderer_rim.chain(scene, eye_opacity=eye_opacity, brow_opacity=brow_opacity)
    return scene, {'LightHead': tree}, keep, cols, controls

def build_member(scene, owner, sun):
    """Create only the private collections and head controls in an existing scene."""
    container = bpy.data.collections.new('ZZZ_角色_' + owner[:8])
    container['zzz_owner'] = owner
    container['zzz_collection_role'] = 'member'
    scene.collection.children.link(container)
    cols = {}
    for role in ('Collection', 'Eye', 'Hair'):
        col = bpy.data.collections.new(f'ZZZ_{role}_{owner[:8]}')
        col['zzz_owner'], col['zzz_collection_role'] = owner, role
        container.children.link(col)
        cols[role] = col
    controls = bpy.data.collections.new('ZZZ_控制_' + owner[:8])
    container.children.link(controls)
    keep = {'Camera': scene.camera, 'Sun': sun}
    for name, location in HEADS.items():
        ob = bpy.data.objects.new(name, None)
        ob.empty_display_type, ob.location, ob.hide_render = 'PLAIN_AXES', location, True
        ob['zzz_owner'] = owner
        controls.objects.link(ob)
        keep[name] = ob
    layer = member_eye_layer(scene, cols, container, 'ZZZ_Eye_' + owner)
    tree = light_head.build(owner, sun, *(keep[name] for name in HEADS))
    return {'LightHead': tree}, keep, cols, controls, container, layer


def member_eye_layer(scene, cols, container, name):
    layer = scene.view_layers.new(name)
    layer.use_pass_z = True
    owner = container.get('zzz_owner')
    for child in layer.layer_collection.children:
        col = child.collection
        if col == container:
            continue
        col_owner = col.get('zzz_owner')
        if col.get('zzz_stage_collection') or col.name == 'ZZZ_舞台环境':
            child.exclude = True
        elif col_owner and owner and col_owner != owner:
            child.exclude = True
    branch = layer.layer_collection.children[container.name]
    branch.children[cols['Collection'].name].holdout = True
    branch.children[cols['Hair'].name].exclude = True
    for item in branch.children:
        if item.collection.get('zzz_collection_role') == 'unproven_overlay':
            item.exclude = True
    for label in ('Eye', 'Eyebrow'):
        item = layer.aovs.add()
        item.name, item.type = label, 'VALUE'
    return layer
