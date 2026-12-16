# SPDX-License-Identifier: GPL-3.0-or-later
"""Light-space depth raster for the explicitly selected fringe hair slots."""
import hashlib
import json
import logging
import math
from time import perf_counter

from ..core import queries
from .toon_lib import G

CONFIG = 'zzz_fringe_raster'
EXTENT = .72
_last = {}
_last_seconds = {}
_refreshing = set()


def connect(core, image):
    """Sample the raster in the same orthographic light space used by the CPU."""
    g = G(core.id_data)
    center = core.inputs['Head Center'].links[0].from_socket
    face_light_in = core.inputs.get('Face Light Dir')
    light = (face_light_in.links[0].from_socket
             if face_light_in is not None and face_light_in.links
             else core.inputs['Light Dir'].links[0].from_socket)
    delta = g.vmath('SUBTRACT', g.n('ShaderNodeNewGeometry').outputs['Position'], center).outputs[0]
    vertical = g.math('GREATER_THAN', g.math('ABSOLUTE',
                      g.vmath('DOT_PRODUCT', light, (0., 0., 1.)).outputs['Value']), .95)
    axis = g.mix(vertical, (0., 0., 1.), (1., 0., 0.), kind='VECTOR')
    right = g.vmath('NORMALIZE', g.vmath('CROSS_PRODUCT', axis, light).outputs[0]).outputs[0]
    up = g.vmath('CROSS_PRODUCT', light, right).outputs[0]
    scale = core.inputs['Model Scale'].default_value
    uv = g.n('ShaderNodeCombineXYZ', label='Fringe Projection')
    for index, axis in enumerate((right, up)):
        coordinate = g.vmath('DOT_PRODUCT', delta, axis).outputs['Value']
        g.L(g.math('MULTIPLY_ADD', coordinate, 1. / (scale * EXTENT), .5), uv.inputs[index])
    depth = g.math('MULTIPLY_ADD', g.vmath('DOT_PRODUCT', delta, light).outputs['Value'], 1. / scale, .5)
    tex = g.n('ShaderNodeTexImage', name='ZZZ_FringeDepth', image=image, extension='CLIP', interpolation='Linear')
    g.L(uv.outputs[0], tex.inputs['Vector'])
    rgb = g.n('ShaderNodeSeparateColor')
    g.L(tex.outputs['Color'], rgb.inputs[0])
    cover = rgb.outputs[1]
    nearest = g.math('DIVIDE', rgb.outputs[0], g.math('MAXIMUM', cover, 1e-5))
    g.L(g.math('SUBTRACT', nearest, depth), core.inputs['Fringe Raster Distance'])
    g.L(cover, core.inputs['Fringe Raster Coverage'])
    g.L(rgb.outputs[2], core.inputs['Fringe Raster Active'])


def create(scene, cores, owner, keep, scale, *, holder=None):
    if not cores:
        return
    import bpy

    image = bpy.data.images.new('ZZZ Fringe Depth ' + owner[:8], 192, 192, alpha=False,
                                float_buffer=True, is_data=True)
    image['zzz_owner'] = owner
    image['zzz_dynamic_fringe_depth'] = True
    image.generated_color = (0., 0., 0., 1.)
    for core in cores:
        connect(core, image)
    destination = scene if holder is None else holder
    destination[CONFIG] = json.dumps({'image': image.name, 'center': keep['HeadCenter'].name,
                               'sun': keep['Sun'].name, 'scale': scale,
                               'materials': [core.id_data.name for core in cores]})


def _triangles(obj, depsgraph):
    import numpy as np

    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.data
    mesh.calc_loop_triangles()
    if not len(mesh.loop_triangles):
        return None
    indices = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    polygons = np.empty(len(mesh.loop_triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get('vertices', indices)
    mesh.loop_triangles.foreach_get('polygon_index', polygons)
    indices = indices.reshape(-1, 3)
    shells = mesh.attributes.get('ZZZ_OutlineShell')
    if shells is not None:
        mask = np.empty(len(shells.data), dtype=bool)
        shells.data.foreach_get('value', mask)
        indices = indices[~mask[polygons]]
    vertices = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get('co', vertices)
    world = np.asarray(evaluated.matrix_world, dtype=np.float32)
    vertices = vertices.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    return vertices, indices


def _raster(depth, vertices, triangles):
    import numpy as np

    size = depth.shape[0]
    a, b, c = vertices[triangles].transpose(1, 0, 2)
    lower = np.maximum(np.ceil(np.minimum(np.minimum(a[:, :2], b[:, :2]), c[:, :2])), 0)
    upper = np.minimum(np.floor(np.maximum(np.maximum(a[:, :2], b[:, :2]), c[:, :2])), size - 1)
    ab, ac = b - a, c - a
    areas = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    visible = np.flatnonzero(np.all(upper >= lower, axis=1) & (np.abs(areas) >= 1e-8))
    lower, upper = lower[visible].astype(int), upper[visible].astype(int)
    coordinates = np.arange(size)
    for i, (x0, y0), (x1, y1) in zip(visible, lower, upper):
        origin, ab_i, ac_i, area = a[i], ab[i], ac[i], areas[i]
        px = coordinates[None, x0:x1 + 1] - origin[0]
        py = coordinates[y0:y1 + 1, None] - origin[1]
        w = (px * ac_i[1] - py * ac_i[0]) / area
        v = (ab_i[0] * py - ab_i[1] * px) / area
        z = origin[2] + w * ab_i[2] + v * ac_i[2]
        block = depth[y0:y1 + 1, x0:x1 + 1]
        np.maximum(block, z, out=block, where=(w >= 0.) & (v >= 0.) & (w + v <= 1.))


def _sources(scene, owner=None):
    owner = scene.get('zzz_owner') if owner is None else owner
    slots = set()
    for obj in scene.objects:
        if obj.type != 'MESH' or obj.get('zzz_owner') != owner:
            continue
        for modifier in obj.modifiers:
            if modifier.type != 'NODES' or not modifier.node_group or not modifier.name.startswith('ZZZ Fringe Shadow'):
                continue
            for socket in modifier.node_group.interface.items_tree:
                if socket.name.startswith('Hair slot ') and queries.gn_mod_has_input(modifier, socket.identifier):
                    if queries.gn_mod_get_input(modifier, socket.identifier) > .5:
                        slots.add(int(socket.name.rsplit(' ', 1)[-1]))
    return (obj for obj in scene.objects if obj.get('zzz_source_slot') in slots and not obj.hide_render
            and obj.type == 'MESH' and obj.get('zzz_owner') == owner)


def refresh(scene, depsgraph, *, member=None):
    holder = scene if member is None else member.root
    key = scene.as_pointer() if member is None else (scene.as_pointer(), member.char_id)
    raw = holder.get(CONFIG)
    if not raw or key in _refreshing:
        return
    import bpy
    import numpy as np
    from mathutils import Vector

    data = json.loads(raw)
    if (not isinstance(data, dict)
            or any(not isinstance(data.get(field), str) or not data[field] for field in ('image', 'center', 'sun'))
            or not isinstance(data.get('materials'), list) or not data['materials']
            or any(not isinstance(name, str) or not name for name in data['materials'])
            or type(data.get('scale')) not in (int, float) or not 0 < data['scale'] or not math.isfinite(data['scale'])):
        raise ValueError('光栅刘海配置字段无效')
    owner = scene.get('zzz_owner') if member is None else member.owner
    if not owner:
        raise ValueError('无法确认光栅刘海的所属角色')
    mode = []
    for name in data['materials']:
        tree = bpy.data.node_groups.get(name)
        core = tree.nodes.get('ZZZ_Toon') if tree and tree.get('zzz_owner') == owner else None
        socket = core.inputs.get('Fringe Mode') if core else None
        if socket is None:
            raise ValueError('角色光栅刘海材质已丢失或不属于当前角色')
        mode.append(socket.default_value)
    if not any(value == 2 for value in mode):
        return
    image = bpy.data.images.get(data['image'])
    center_obj = scene.objects.get(data['center'])
    default_sun = scene.objects.get(data['sun'])
    run = json.loads(holder.get('zzz_run', '{}'))
    light_tree = bpy.data.node_groups.get(run.get('groups', {}).get('LightHead', ''))
    if center_obj is None and light_tree is not None:
        for node in light_tree.nodes:
            if node.bl_idname == 'GeometryNodeStoreNamedAttribute' and node.inputs['Name'].default_value == 'HeadCenter':
                val_in = node.inputs.get('Value')
                if val_in and val_in.is_linked:
                    src = val_in.links[0].from_node
                    if src.bl_idname == 'GeometryNodeObjectInfo':
                        cand = src.inputs['Object'].default_value
                        if cand is not None and cand.name in scene.objects:
                            center_obj = cand
                            break
    sun = queries.current_face_light(light_tree, default_sun) if light_tree is not None else queries._valid_sun(default_sun)
    if (image is None or image.get('zzz_owner') != owner or not image.get('zzz_dynamic_fringe_depth')
            or center_obj is None or center_obj.type != 'EMPTY' or center_obj.get('zzz_owner') != owner
            or sun is None or sun.name not in scene.objects):
        raise ValueError('角色光栅刘海图像、头部控制器或主光绑定无法确认')
    if depsgraph is None:
        return
    direction = sun.evaluated_get(depsgraph).matrix_world.to_quaternion() @ Vector((0, 0, 1))
    reference = Vector((1, 0, 0)) if abs(direction.z) > .95 else Vector((0, 0, 1))
    right = reference.cross(direction).normalized()
    up = direction.cross(right)
    axes = np.asarray((right, up, direction), dtype=np.float32)
    center = np.asarray(center_obj.evaluated_get(depsgraph).matrix_world.translation, dtype=np.float32)
    render = scene.render
    size = max(192, min(1024, round(max(render.resolution_x, render.resolution_y) * render.resolution_percentage / 400)))
    geometry = []
    signature = hashlib.sha256()
    signature.update(axes)
    signature.update(center)
    signature.update(f'{size}:{data["scale"]}:{image.as_pointer()}:{getattr(image, "session_uid", "")}'.encode())
    _refreshing.add(key)
    try:
        for obj in (_sources(scene) if member is None else _sources(scene, owner)):
            item = _triangles(obj, depsgraph)
            if item is None:
                continue
            vertices, triangles = item
            signature.update(f'{len(vertices)}:{len(triangles)}:'.encode())
            signature.update(vertices)
            signature.update(triangles)
            geometry.append((vertices, triangles))
        token = signature.digest()
        if _last.get(key) == token and image.has_data and tuple(image.size) == (size, size):
            return
        start = perf_counter()
        depth = np.full((size, size), -np.inf, dtype=np.float32)
        for vertices, triangles in geometry:
            vertices = (vertices - center) @ axes.T / data['scale']
            vertices[:, :2] = (vertices[:, :2] / EXTENT + .5) * size - .5
            vertices[:, 2] += .5
            _raster(depth, vertices, triangles)
        valid = np.isfinite(depth)
        channels = np.ones((size, size, 4), dtype=np.float32)
        channels[:, :, 0] = np.where(valid, depth, 0.)
        channels[:, :, 1] = valid
        channels[:, :, 2] = bool(valid.any())
        if tuple(image.size) != (size, size):
            image.scale(size, size)
        image.pixels.foreach_set(channels.ravel())
        image.update()
        _last[key] = token
        _last_seconds[key] = perf_counter() - start
    finally:
        _refreshing.discard(key)


def has_config(scene):
    """快速判断场景或其注册角色是否包含动态光栅刘海配置，避免无配置场景触碰依赖图。"""
    if scene is None:
        return False
    if scene.get(CONFIG):
        return True
    from ..core.characters import REGISTRY, list_characters
    if REGISTRY not in scene:
        return False
    try:
        return any(not m.error and m.root.get(CONFIG) for m in list_characters(scene))
    except (ValueError, RuntimeError, ReferenceError):
        return False


def update(scene, depsgraph=None):
    if scene is None or not has_config(scene):
        return
    if depsgraph is not None:
        view_layers = getattr(scene, 'view_layers', None)
        has_main = view_layers is not None and view_layers.get('ViewLayer') is not None
        dg_vl = getattr(depsgraph, 'view_layer', None)
        dg_vl_name = getattr(dg_vl, 'name', None)
        if has_main and dg_vl_name and dg_vl_name != 'ViewLayer':
            return
    from ..core.characters import REGISTRY, list_characters

    if REGISTRY in scene:
        try:
            members = list_characters(scene)
        except (ValueError, RuntimeError, ReferenceError):
            return
        scene_owner = scene.get('zzz_owner')
        if scene.get(CONFIG):
            owner_member = next((m for m in members if m.owner == scene_owner), None)
            if owner_member is not None and not owner_member.error:
                _update_one(scene, depsgraph)
        for member in members:
            if not member.error and member.root.get(CONFIG):
                _update_one(scene, depsgraph, member=member)
    elif scene.get(CONFIG):
        _update_one(scene, depsgraph)


def _update_one(scene, depsgraph, *, member=None):
    key = scene.as_pointer() if member is None else (scene.as_pointer(), member.char_id)
    if key in _refreshing:
        return
    try:
        refresh(scene, depsgraph, member=member)
    except (RuntimeError, ValueError, ReferenceError, AttributeError, KeyError, TypeError, OverflowError) as exc:
        if _last.get(key) == 'failed':
            return
        _last[key] = 'failed'
        _refreshing.add(key)
        try:
            import bpy
            import numpy as np

            owner = scene.get('zzz_owner') if member is None else member.owner
            if owner and not any(s != scene and s.get('zzz_owner') == owner for s in bpy.data.scenes):
                for image in bpy.data.images:
                    if image.get('zzz_owner') == owner and image.get('zzz_dynamic_fringe_depth') and len(image.pixels):
                        image.pixels.foreach_set(np.zeros(len(image.pixels), dtype=np.float32))
                        image.update()
            logging.getLogger(__name__).warning('场景 %s 的光栅刘海已回退为快速发影：%s', scene.name, exc)
        finally:
            _refreshing.discard(key)


def clear(_unused=None):
    _last.clear()
    _refreshing.clear()
