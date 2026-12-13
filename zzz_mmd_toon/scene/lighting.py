# SPDX-License-Identifier: GPL-3.0-or-later
"""主光绑定与切换管理：重定位 `ZZZ_LightHead` 引用的日光对象与颜色/能量驱动器。"""
import json
import logging
import re
import bpy

from ..core import characters
from ..core.constants import (
    LIGHT_CHANNELS as CHANNELS,
    LIGHT_DEFAULT_KEY as DEFAULT_KEY,
    LIGHT_FACE_KEY as FACE_KEY,
    LIGHT_KEY as KEY,
)
from ..core.queries import _valid_sun, current_face_light as current_face, current_light as current
from . import light_rig

_log = logging.getLogger(__name__)
_GROUP_CACHE = {}


def clear_cache():
    _GROUP_CACHE.clear()


def _is_light_head(tree, scene_owner, scene):
    if tree is None:
        return False
    owner = tree.get('zzz_owner')
    if not owner or not tree.name.startswith('ZZZ_LightHead'):
        return False
    if tree.name != 'ZZZ_LightHead' and re.sub(r'\.\d{3}$', '', tree.name) != 'ZZZ_LightHead':
        return False
    if scene_owner:
        return owner == scene_owner
    return bool(scene is not None and scene.name.endswith(owner[:8]))


def group_for(scene, owner=None):
    """The owned 'ZZZ_LightHead' group of this ZZZ scene, or None for any other scene."""
    if scene is None:
        return None
    scene_owner = characters.active_owner(scene) if owner is None else owner
    if not scene_owner:
        scene_owner = scene.get('zzz_owner')
    if not scene_owner and scene.get('zzz_run'):
        try:
            scene_owner = json.loads(scene['zzz_run']).get('owner')
        except (ValueError, TypeError):
            scene_owner = None
    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    cache_key = (scene_ptr, scene_owner or '')
    cached_name = _GROUP_CACHE.get(cache_key)
    node_groups = getattr(getattr(bpy, 'data', None), 'node_groups', None)
    if cached_name and node_groups is not None:
        tree = node_groups.get(cached_name)
        if _is_light_head(tree, scene_owner, scene):
            return tree
        _GROUP_CACHE.pop(cache_key, None)
    if node_groups is None:
        return None
    for tree in node_groups:
        if _is_light_head(tree, scene_owner, scene):
            _GROUP_CACHE[cache_key] = tree.name
            return tree
    return None


# _valid_sun, current, current_face re-exported from ..core.queries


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
    if _valid_sun(gn.get(DEFAULT_KEY)) is None:
        sockets = [s for s in _objects(gn) if _valid_sun(s.default_value) is not None]
        gn[DEFAULT_KEY] = sockets[0].default_value if sockets else None
    light = _valid_sun(light) if light is not None else _valid_sun(gn.get(DEFAULT_KEY))
    if light is None:
        raise ValueError('主光必须是日光 (SUN) 灯')
    previous = _valid_sun(gn.get(KEY)) or _valid_sun(gn.get(DEFAULT_KEY))
    main_node = gn.nodes.get('MainSunObj') if hasattr(gn, 'nodes') else None
    face_node = gn.nodes.get('FaceSunObj') if hasattr(gn, 'nodes') else None
    for sock in _objects(gn):
        if face_node is not None and sock.node == face_node and _valid_sun(gn.get(FACE_KEY)) is not None:
            continue
        if (main_node is not None and sock.node == main_node) or (previous is not None and sock.default_value == previous):
            sock.default_value = light
    if main_node is not None and 'Object' in main_node.inputs:
        main_node.inputs['Object'].default_value = light
    if face_node is not None and _valid_sun(gn.get(FACE_KEY)) is None:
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
        owner = gn.get('zzz_owner')
        for sc in bpy.data.scenes:
            if not owner or sc.get('zzz_owner') == owner or characters.active_owner(sc) == owner:
                light_rig.sync_shadow_sun_target(sc, light, previous_sun=previous)
    except Exception:
        # 阴影太阳同步失败不应阻止换主光，但必须留痕，否则阴影方向与主光不一致时无从排查
        _log.warning('阴影太阳未能同步到新主光 %s', getattr(light, 'name', light), exc_info=True)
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
