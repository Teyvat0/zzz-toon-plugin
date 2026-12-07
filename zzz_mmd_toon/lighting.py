# SPDX-License-Identifier: GPL-3.0-or-later
"""User-selected main light for the plugin's own geometry light writer.

The ZZZ_LightHead group reads ONE sun object (direction) and four drivers
(colour r/g/b and strength). set_main_light retargets those to another sun light.
"""
import json
import re
import bpy

KEY, DEFAULT_KEY, FACE_KEY = 'zzz_main_light', 'zzz_default_light', 'zzz_face_light'
CHANNELS = {'color.r', 'color.g', 'color.b', 'energy'}


def group_for(scene):
    """The owned 'ZZZ_LightHead' group of this ZZZ scene, or None for any other scene."""
    scene_owner = scene.get('zzz_owner')
    if not scene_owner and scene.get('zzz_run'):
        try:
            scene_owner = json.loads(scene['zzz_run']).get('owner')
        except (ValueError, TypeError):
            scene_owner = None
    for tree in bpy.data.node_groups:
        owner = tree.get('zzz_owner')
        if not owner or re.sub(r'\.\d{3}$', '', tree.name) != 'ZZZ_LightHead':
            continue
        if scene_owner:
            if owner == scene_owner:
                return tree
        elif scene.name.endswith(owner[:8]):
            return tree
    return None


def _valid_sun(ob):
    if ob is None:
        return None
    try:
        if ob.type == 'LIGHT' and getattr(ob, 'data', None) is not None and ob.data.type == 'SUN':
            if not hasattr(bpy, 'data') or ob.name in bpy.data.objects:
                return ob
    except ReferenceError:
        return None
    return None


def current(gn, fallback):
    return _valid_sun(gn.get(KEY)) or _valid_sun(fallback) or fallback


def current_face(gn, fallback):
    return _valid_sun(gn.get(FACE_KEY)) or current(gn, fallback)


def _objects(tree, seen=None):
    seen = set() if seen is None else seen
    if tree.as_pointer() in seen:
        return
    seen.add(tree.as_pointer())
    for node in tree.nodes:
        for sock in node.inputs:
            if getattr(sock, 'type', '') == 'OBJECT':
                yield sock
        if getattr(node, 'node_tree', None):
            yield from _objects(node.node_tree, seen)


def set_main_light(gn, light):
    """light: a SUN light object, or None to return to the scene's own sun."""
    if gn.get(DEFAULT_KEY) is None:
        sockets = [s for s in _objects(gn) if s.default_value and s.default_value.type == 'LIGHT']
        gn[DEFAULT_KEY] = sockets[0].default_value if sockets else None
    light = light or gn.get(DEFAULT_KEY)
    if light is None or light.type != 'LIGHT' or light.data.type != 'SUN':
        raise ValueError('主光必须是日光 (SUN) 灯')
    previous = gn.get(KEY) or gn.get(DEFAULT_KEY)
    face_node = gn.nodes.get('FaceSunObj') if hasattr(gn, 'nodes') else None
    for sock in _objects(gn):
        if face_node is not None and sock.node == face_node and gn.get(FACE_KEY) is not None:
            continue
        if sock.default_value == previous:
            sock.default_value = light
    if face_node is not None and gn.get(FACE_KEY) is None:
        face_node.inputs['Object'].default_value = light
    drivers = list(gn.animation_data.drivers) if gn.animation_data else []
    for fcurve in drivers:
        for var in fcurve.driver.variables:
            for target in var.targets:
                if target.data_path in CHANNELS:
                    target.id = light.data
    gn[KEY] = light
    gn.update_tag()
    try:
        from . import stage
        owner = gn.get('zzz_owner')
        for sc in bpy.data.scenes:
            if not owner or sc.get('zzz_owner') == owner:
                stage.sync_shadow_sun_target(sc, light)
    except Exception:
        pass
    return light


def set_face_light(gn, light):
    """独立面部主光（SUN 灯），传入 None 则回到当前主光。"""
    if light is None:
        if FACE_KEY in gn:
            del gn[FACE_KEY]
        target = current(gn, gn.get(DEFAULT_KEY))
    else:
        if light.type != 'LIGHT' or light.data.type != 'SUN':
            raise ValueError('面部主光必须是日光 (SUN) 灯')
        gn[FACE_KEY] = light
        target = light
    face_node = gn.nodes.get('FaceSunObj') if hasattr(gn, 'nodes') else None
    if face_node is not None and target is not None:
        face_node.inputs['Object'].default_value = target
    gn.update_tag()
    return target
