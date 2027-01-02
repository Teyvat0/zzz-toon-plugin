# SPDX-License-Identifier: GPL-3.0-or-later
"""仅视口使用的眼透近似与播放状态控制。"""
import threading
import bpy
from ..core import node_layout
from .toon_lib import G

EYE_ENABLED = 'ZZZ_ViewportEyeEnabled'
EYE_CENTER = 'ZZZ_ViewportEyeCenter'
EYE_RADIUS = 'ZZZ_ViewportEyeRadius'
EYE_GROUP_NAME = 'ZZZ_ViewportEye'
EYE_NODE_LABEL = '写入视口眼区'


def refresh_settings(settings, _context):
    settings.id_data.update_tag()


def _safe_preview_fringe_refresh(scene, depsgraph=None):
    """主线程安全触发一次光栅刘海预览更新；渲染线程与无配置场景直接跳过。"""
    if scene is None or threading.current_thread() is not threading.main_thread():
        return False
    try:
        from . import fringe_depth
        if not fringe_depth.has_config(scene):
            return False
        dg = depsgraph
        if dg is None:
            ctx = getattr(bpy, 'context', None)
            if ctx is None or not hasattr(ctx, 'evaluated_depsgraph_get'):
                return False
            ctx_scene = getattr(ctx, 'scene', None)
            if ctx_scene is not None and ctx_scene != scene:
                return False
            dg = ctx.evaluated_depsgraph_get()
        if dg is None:
            return False
        fringe_depth.update_preview(scene, dg)
        return True
    except (AttributeError, RuntimeError, ValueError, ReferenceError):
        return False


def refresh_fringe_mode(settings, _context):
    scene = settings.id_data
    scene.update_tag()
    _safe_preview_fringe_refresh(scene)


def driven_toggle(tree, scene, properties):
    """从场景属性读开关。驱动值可实时变化，节点拓扑保持固定。"""
    node = tree.nodes.new('ShaderNodeValue')
    node.label = '读取视口预览状态'
    driver = node.outputs[0].driver_add('default_value').driver
    driver.type = 'SCRIPTED'
    driver.expression = ' * '.join(properties)
    for name in properties:
        var = driver.variables.new()
        var.name = name
        var.type = 'SINGLE_PROP'
        target = var.targets[0]
        target.id_type = 'SCENE'
        target.id = scene
        target.data_path = 'zzz_toon.' + name
    return node.outputs[0]


_PLAYBACK_CACHE = {}


def _playback_graph_ok(scene):
    from ..core.validation import configured_graph_matches
    from ..core import characters

    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    comp = scene.get('zzz_compositor_digest', '')
    reg = scene.get(characters.REGISTRY, '')
    sig = (scene_ptr, len(scene.objects), len(scene.view_layers), comp, reg)
    cached = _PLAYBACK_CACHE.get(scene_ptr)
    if cached is not None and cached[0] == sig:
        return cached[1]
    ok = bool(configured_graph_matches(scene))
    if len(_PLAYBACK_CACHE) > 8:
        _PLAYBACK_CACHE.clear()
    _PLAYBACK_CACHE[scene_ptr] = (sig, ok)
    return ok


def playback_begin(scene, _depsgraph=None):
    settings = getattr(scene, 'zzz_toon', None)
    if settings is not None:
        settings.preview_playing = bool(settings.fast_preview and _playback_graph_ok(scene))
        scene.update_tag()


def playback_end(scene, _depsgraph=None):
    settings = getattr(scene, 'zzz_toon', None)
    if settings is not None:
        was_fast = bool(getattr(settings, 'fast_preview', False))
        settings.preview_playing = False
        scene.update_tag()
        if was_fast:
            _safe_preview_fringe_refresh(scene, _depsgraph)


def reset_playback(_):
    _PLAYBACK_CACHE.clear()
    for scene in bpy.data.scenes:
        settings = getattr(scene, 'zzz_toon', None)
        if settings is not None and settings.preview_playing:
            playback_end(scene)


def _eye_coordinates(keep, eye_parts):
    """在配置姿势中测眼部范围，遮罩在动画中跟随头骨坐标系。"""
    from mathutils import Vector
    origin = keep['HeadCenter'].matrix_world.translation
    forward = (keep['HeadForward'].matrix_world.translation - origin).normalized()
    right = (keep['HeadRight'].matrix_world.translation - origin).normalized()
    up = right.cross(forward).normalized()
    if min(forward.length, right.length, up.length) < .9:
        return None
    projected = []
    for ob in eye_parts:
        for coordinate in ob.bound_box:
            delta = ob.matrix_world @ Vector(coordinate) - origin
            projected.append((delta.dot(right), delta.dot(up), delta.dot(forward)))
    if not projected:
        return None
    low = tuple(min(values) for values in zip(*projected))
    high = tuple(max(values) for values in zip(*projected))
    width, height = high[0] - low[0], high[1] - low[1]
    if width <= 1e-5 or height <= 1e-5 or height > width:
        return None
    center = ((high[0] + low[0]) * .5, (high[1] + low[1]) * .5, low[2])
    radius = (width * .57, height * .65, width * .08)
    return center, radius


def _drop_previous(tree):
    """移除上一次插入的视口眼区写入器，并恢复它原来的输出连线。"""
    output = next((node for node in tree.nodes if node.type == 'GROUP_OUTPUT'), None)
    if output is None:
        return False
    socket = output.inputs['Geometry']
    for link in list(socket.links):
        node = link.from_node
        if node.type != 'GROUP' or node.label != EYE_NODE_LABEL:
            continue
        group = node.node_tree
        inputs = node.inputs['Geometry'].links
        source = inputs[0].from_socket if inputs else None
        tree.links.remove(link)
        tree.nodes.remove(node)
        if group is not None and group.users == 0 and group.name.startswith(EYE_GROUP_NAME):
            bpy.data.node_groups.remove(group)
        if source is not None:
            tree.links.new(source, socket)
        return True
    return False


def configure_eye_attributes(tree, scene, keep, eye_parts):
    """写入视口眼区属性；重复调用原地替换，不叠加节点或节点组。"""
    _drop_previous(tree)
    bounds = _eye_coordinates(keep, eye_parts)
    if bounds is None:
        if 'zzz_viewport_eye' in tree:
            del tree['zzz_viewport_eye']
        return False
    output = next((node for node in tree.nodes if node.type == 'GROUP_OUTPUT'), None)
    if output is None or not output.inputs['Geometry'].links:
        return False
    attrs = bpy.data.node_groups.new(EYE_GROUP_NAME, 'GeometryNodeTree')
    attrs['zzz_owner'] = tree['zzz_owner']
    attrs.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    attrs.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    g = G(attrs)
    flag = g.n('GeometryNodeIsViewport', label='只在视口求值').outputs[0]
    enabled = g.math('MULTIPLY', flag, driven_toggle(attrs, scene, ('viewport_eye_preview',)))
    geometry = g.n('NodeGroupInput').outputs['Geometry']
    for name, kind, value in ((EYE_ENABLED, 'FLOAT', enabled),
                              (EYE_CENTER, 'FLOAT_VECTOR', bounds[0]),
                              (EYE_RADIUS, 'FLOAT_VECTOR', bounds[1])):
        store = g.n('GeometryNodeStoreNamedAttribute', data_type=kind, domain='POINT', label=name)
        store.inputs['Name'].default_value = name
        g.L(geometry, store.inputs['Geometry'])
        g.set(store.inputs['Value'], value)
        geometry = store.outputs['Geometry']
    g.L(geometry, g.n('NodeGroupOutput').inputs['Geometry'])
    node_layout.layout_tree(attrs, x_gap=110.0, y_pad=64.0)
    tail = output.inputs['Geometry']
    instance = tree.nodes.new('GeometryNodeGroup')
    instance.node_tree = attrs
    instance.label = EYE_NODE_LABEL
    tree.links.new(tail.links[0].from_socket, instance.inputs['Geometry'])
    tree.links.new(instance.outputs['Geometry'], tail)
    tree['zzz_viewport_eye'] = True
    node_layout.layout_tree(tree, x_gap=110.0, y_pad=64.0)
    return True


def hair_surface(tree, surface):
    """前发眼区的浅透近似。遮罩来自实际眼部范围和当前头朝向。"""
    g = G(tree)

    def attr(name):
        return g.n('ShaderNodeAttribute', attribute_name=name).outputs

    geo = g.n('ShaderNodeNewGeometry')
    origin = attr('HeadCenter')['Vector']
    local = g.vmath('SUBTRACT', geo.outputs['Position'], origin).outputs['Vector']

    def unit_axis(name):
        span = g.vmath('SUBTRACT', attr(name)['Vector'], origin).outputs['Vector']
        return g.vmath('NORMALIZE', span).outputs['Vector']

    forward, right = unit_axis('HeadForward'), unit_axis('HeadRight')
    up = g.vmath('CROSS_PRODUCT', right, forward).outputs['Vector']
    center = g.n('ShaderNodeSeparateXYZ')
    radius = g.n('ShaderNodeSeparateXYZ')
    g.L(attr(EYE_CENTER)['Vector'], center.inputs[0])
    g.L(attr(EYE_RADIUS)['Vector'], radius.inputs[0])

    def fade_at_axis(axis, channel):
        coord = g.vmath('DOT_PRODUCT', local, axis).outputs['Value']
        delta = g.math('ABSOLUTE', g.math('SUBTRACT', coord, center.outputs[channel]))
        safe_radius = g.math('MAXIMUM', radius.outputs[channel], 1e-5)
        return g.math('SUBTRACT', 1.0, g.smooth(g.math('DIVIDE', delta, safe_radius), .64, 1.0))

    depth = g.vmath('DOT_PRODUCT', local, forward).outputs['Value']
    near = g.math('SUBTRACT', center.outputs['Z'], radius.outputs['Z'])
    starts_in_front = g.smooth(depth, near, center.outputs['Z'])
    view_angle = g.vmath('DOT_PRODUCT', geo.outputs['Incoming'], forward).outputs['Value']
    visible = g.smooth(view_angle, .32, .92)
    band = g.math('MULTIPLY', fade_at_axis(right, 'X'), fade_at_axis(up, 'Y'))
    front_band = g.math('MULTIPLY', band, starts_in_front)
    front_band = g.math('MULTIPLY', front_band, visible)
    camera = g.n('ShaderNodeLightPath').outputs['Is Camera Ray']
    mask = g.math('MULTIPLY', attr(EYE_ENABLED)['Fac'], camera)
    amount = g.math('MULTIPLY', g.math('MULTIPLY', front_band, mask), .30)
    transparent = g.n('ShaderNodeBsdfTransparent')
    mix = g.n('ShaderNodeMixShader', label='视口前发眼透（近似）')
    g.L(amount, mix.inputs[0])
    g.L(surface, mix.inputs[1])
    g.L(transparent.outputs[0], mix.inputs[2])
    return mix.outputs[0]

