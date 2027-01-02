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


def _obj_ptr(obj):
    if obj is None:
        return None
    return obj.as_pointer() if hasattr(obj, 'as_pointer') else id(obj)


def _plugin_light_ptrs(scene, lights=None):
    """收集当前场景内全部插件自有灯光（带标记或被 ZZZ_LightHead* 引用）。"""
    ptrs = set()
    for ob in lights if lights is not None else getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) == 'LIGHT' and (ob.get('zzz_owner') or ob.get('zzz_stage')):
            ptrs.add(_obj_ptr(ob))
    node_groups = getattr(getattr(bpy, 'data', None), 'node_groups', ())
    for tree in node_groups:
        if not getattr(tree, 'name', '').startswith('ZZZ_LightHead'):
            continue
        for key in (KEY, DEFAULT_KEY, FACE_KEY):
            sun = _valid_sun(tree.get(key))
            if sun is not None:
                ptrs.add(_obj_ptr(sun))
    return ptrs


def _is_character_mesh(ob):
    return (getattr(ob, 'type', None) == 'MESH' and bool(ob.get('zzz_owner'))
            and not ob.get('zzz_stage') and not ob.get('zzz_collider')
            and getattr(ob, 'rigid_body', None) is None)


def _character_meshes(scene):
    """收集当前场景中属于仿ZZZ角色的渲染网格（排除舞台、碰撞体与刚体）。"""
    return [ob for ob in getattr(scene, 'objects', ()) if _is_character_mesh(ob)]


def _external_lights(scene):
    """返回当前场景中所有非插件自有的外部灯光对象。"""
    plugin_ptrs = _plugin_light_ptrs(scene)
    return [
        ob for ob in getattr(scene, 'objects', ())
        if getattr(ob, 'type', None) == 'LIGHT' and _obj_ptr(ob) not in plugin_ptrs
    ]


def _ensure_collection(name, owner):
    cols = bpy.data.collections
    col = cols.get(name)
    if col is None:
        col = cols.new(name)
    col['zzz_owner'] = owner
    col['zzz_light_link'] = True
    return col


def _set_child_exclude(parent_col, child_col):
    """将 child_col 链接为 parent_col 子集合并设 Light Linking 为 EXCLUDE。"""
    existing = list(parent_col.children)
    if child_col not in existing:
        parent_col.children.link(child_col)
    for child, entry in zip(parent_col.children, parent_col.collection_children):
        if child == child_col:
            entry.light_linking.link_state = 'EXCLUDE'
            return True
    return False


_EYE_EXCLUDED_PROP = 'zzz_eye_excluded_cols'


def _eye_view_layers(scene):
    """返回当前场景中全部眼透视图层（单人 `Eye` 与多人 `ZZZ_Eye_*`）。"""
    return [
        vl for vl in getattr(scene, 'view_layers', ())
        if getattr(vl, 'name', '') == 'Eye' or getattr(vl, 'name', '').startswith('ZZZ_Eye_')
    ]


def _iter_collection_objects(col):
    """递归遍历集合及其子集合内的全部对象（带环路保护）。"""
    visited = set()
    stack = [col]
    while stack:
        cur = stack.pop()
        if cur is None:
            continue
        cid = _obj_ptr(cur)
        if cid in visited:
            continue
        visited.add(cid)
        for ob in getattr(cur, 'objects', ()):
            yield ob
        for child in getattr(cur, 'children', ()):
            stack.append(child)


def _is_external_scene_collection(col, plugin_ptrs):
    """判定顶层集合是否为可安全在 Eye 视图层排除的纯外部场景集合。"""
    if col is None:
        return False
    if col.get('zzz_owner') or col.get('zzz_light_link') or col.get('zzz_collection_role'):
        return False
    name = getattr(col, 'name', '')
    if name in ('Collection', 'Eye', 'Hair') or name.startswith('ZZZ_'):
        return False
    for ob in _iter_collection_objects(col):
        if bool(ob.get('zzz_owner')) or _obj_ptr(ob) in plugin_ptrs:
            return False
    return True


def _load_eye_excluded_record(scene):
    """读取并解析插件记录的 Eye 视图层排除映射（vl_name -> [col_name, ...]）。"""
    raw = scene.get(_EYE_EXCLUDED_PROP) if scene is not None else None
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    result = {}
    for vl_name, cols in data.items():
        if isinstance(vl_name, str) and isinstance(cols, list):
            result[vl_name] = [str(c) for c in cols if isinstance(c, str)]
    return result


def _inspect_eye_external_collections(scene, plugin_ptrs):
    """统计 Eye 视图层中可排除的外部场景集合总数与已全部排除数。"""
    seen_counts = {}
    excluded_counts = {}
    for vl in _eye_view_layers(scene):
        root_lc = getattr(vl, 'layer_collection', None)
        for lc in getattr(root_lc, 'children', ()):
            col = getattr(lc, 'collection', None)
            if not _is_external_scene_collection(col, plugin_ptrs):
                continue
            name = getattr(col, 'name', '')
            seen_counts[name] = seen_counts.get(name, 0) + 1
            if bool(getattr(lc, 'exclude', False)):
                excluded_counts[name] = excluded_counts.get(name, 0) + 1
    total = len(seen_counts)
    fully_excluded = sum(
        1 for name, count in seen_counts.items()
        if excluded_counts.get(name, 0) == count
    )
    return total, fully_excluded


def _exclude_external_in_eye_layers(scene):
    """在全部 Eye 眼透视图层排除纯外部场景集合，避免双倍渲染场景。"""
    plugin_ptrs = _plugin_light_ptrs(scene)
    recorded = _load_eye_excluded_record(scene)
    excluded_names = set()
    for vl in _eye_view_layers(scene):
        vl_name = getattr(vl, 'name', '')
        root_lc = getattr(vl, 'layer_collection', None)
        for lc in getattr(root_lc, 'children', ()):
            col = getattr(lc, 'collection', None)
            if not _is_external_scene_collection(col, plugin_ptrs):
                continue
            col_name = getattr(col, 'name', '')
            excluded_names.add(col_name)
            if not bool(getattr(lc, 'exclude', False)):
                lc.exclude = True
                bucket = recorded.setdefault(vl_name, [])
                if col_name not in bucket:
                    bucket.append(col_name)
    if recorded:
        scene[_EYE_EXCLUDED_PROP] = json.dumps(recorded, ensure_ascii=False)
    return len(excluded_names)


def _restore_external_in_eye_layers(scene):
    """仅恢复插件记录过的 Eye 视图层外部场景集合排除状态。"""
    recorded = _load_eye_excluded_record(scene)
    restored_names = set()
    vl_map = {getattr(vl, 'name', ''): vl for vl in getattr(scene, 'view_layers', ())}
    for vl_name, col_names in recorded.items():
        vl = vl_map.get(vl_name)
        if vl is None:
            continue
        root_lc = getattr(vl, 'layer_collection', None)
        lc_map = {
            getattr(getattr(lc, 'collection', None), 'name', ''): lc
            for lc in getattr(root_lc, 'children', ())
        }
        for col_name in col_names:
            lc = lc_map.get(col_name)
            if lc is not None and bool(getattr(lc, 'exclude', False)):
                lc.exclude = False
                restored_names.add(col_name)
    if _EYE_EXCLUDED_PROP in scene:
        del scene[_EYE_EXCLUDED_PROP]
    return len(restored_names)


def inspect_scene_lights(scene):
    """只读统计当前场景外部灯光总数、已隔离数量、角色网格数及 Eye 视图层外部集合状态。"""
    if scene is None:
        return {
            'external_total': 0,
            'isolated': 0,
            'character_meshes': 0,
            'eye_external_total': 0,
            'eye_external_excluded': 0,
        }
    lights = []
    mesh_count = 0
    for ob in getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) == 'LIGHT':
            lights.append(ob)
        elif _is_character_mesh(ob):
            mesh_count += 1
    plugin_ptrs = _plugin_light_ptrs(scene, lights)
    ext = [ob for ob in lights if _obj_ptr(ob) not in plugin_ptrs]
    isolated = sum(
        1 for ob in ext
        if ob.get('zzz_ll_managed') or ob.get('zzz_ll_appended')
    )
    eye_total, eye_excluded = _inspect_eye_external_collections(scene, plugin_ptrs)
    return {
        'external_total': len(ext),
        'isolated': isolated,
        'character_meshes': mesh_count,
        'eye_external_total': eye_total,
        'eye_external_excluded': eye_excluded,
    }


def isolate_scene_lights(scene):
    """使用 Light Linking 隔离外部场景灯光，并在 Eye 视图层排除外部场景集合。"""
    if scene is None:
        raise ValueError('当前没有活动场景')
    owner = str(scene.get('zzz_owner') or 'scene')
    tag = owner[:8]
    chars = _character_meshes(scene)
    if not chars:
        raise ValueError('当前场景未找到仿ZZZ角色网格')
    ext_lights = _external_lights(scene)

    char_col = _ensure_collection(f'ZZZ_LL_Chars_{tag}', owner)
    char_set = set(chars)
    for ob in list(char_col.objects):
        if ob not in char_set:
            char_col.objects.unlink(ob)
    existing_objs = set(char_col.objects)
    for ob in chars:
        if ob not in existing_objs:
            char_col.objects.link(ob)

    exclude_col = _ensure_collection(f'ZZZ_LL_Exclude_{tag}', owner)
    _set_child_exclude(exclude_col, char_col)

    for ob in ext_lights:
        ll = getattr(ob, 'light_linking', None)
        if ll is None:
            continue
        cur = ll.receiver_collection
        if cur is None or cur == exclude_col:
            ll.receiver_collection = exclude_col
            ob['zzz_ll_managed'] = owner
            if 'zzz_ll_appended' in ob:
                del ob['zzz_ll_appended']
        else:
            _set_child_exclude(cur, char_col)
            ob['zzz_ll_appended'] = char_col.name

    eye_excluded = _exclude_external_in_eye_layers(scene)

    return {
        'isolated': len(ext_lights),
        'character_meshes': len(chars),
        'char_collection': char_col.name,
        'exclude_collection': exclude_col.name,
        'eye_excluded': eye_excluded,
    }


def restore_scene_lights(scene):
    """撤销插件对外部场景灯光添加的 Light Linking 排除关联、Eye 视图层集合排除并清理托管集合。"""
    if scene is None:
        return {'restored': 0, 'eye_restored': 0}
    cols = bpy.data.collections
    restored = 0
    for ob in getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) != 'LIGHT':
            continue
        ll = getattr(ob, 'light_linking', None)
        if ob.get('zzz_ll_managed'):
            if ll is not None:
                ll.receiver_collection = None
            del ob['zzz_ll_managed']
            restored += 1
        elif ob.get('zzz_ll_appended'):
            appended_name = str(ob.get('zzz_ll_appended') or '')
            cur = ll.receiver_collection if ll is not None else None
            char_col = cols.get(appended_name) if appended_name else None
            if cur is not None and char_col is not None and char_col in list(cur.children):
                cur.children.unlink(char_col)
            del ob['zzz_ll_appended']
            restored += 1

    # 清理不再被引用的插件 Light Linking 托管集合
    for name in [c.name for c in list(cols) if c.get('zzz_light_link') and getattr(c, 'name', '').startswith('ZZZ_LL_Exclude_')]:
        col = cols.get(name)
        if col is not None and getattr(col, 'users', 0) == 0:
            cols.remove(col)
    for name in [c.name for c in list(cols) if c.get('zzz_light_link') and getattr(c, 'name', '').startswith('ZZZ_LL_Chars_')]:
        col = cols.get(name)
        if col is not None and getattr(col, 'users', 0) == 0:
            cols.remove(col)

    eye_restored = _restore_external_in_eye_layers(scene)

    return {'restored': restored, 'eye_restored': eye_restored}


_CHAR_SHADOW_ISO_PROP = 'zzz_char_shadow_iso'
_CHAR_ENV_PROJ_ROLE = 'char_env_projector'


def _has_active_stage_shadow_sun(scene):
    for ob in getattr(scene, 'objects', ()):
        if getattr(ob, 'type', None) == 'LIGHT' and ob.get('zzz_stage_role') == 'shadow_sun':
            if not getattr(ob, 'hide_render', False) and float(getattr(getattr(ob, 'data', None), 'energy', 0.0)) > 0.001:
                return True
    return False


def _remove_env_projector(scene, owner):
    removed = 0
    for ob in list(getattr(scene, 'objects', ())):
        if ob.get('zzz_stage_role') == _CHAR_ENV_PROJ_ROLE and (not owner or ob.get(_CHAR_SHADOW_ISO_PROP) == owner):
            bpy.data.objects.remove(ob, do_unlink=True)
            removed += 1
    return removed


def _cleanup_char_shadow_collections(owner):
    cols = bpy.data.collections
    for prefix in ('ZZZ_LL_CharExcl_', 'ZZZ_LL_CharRecv_'):
        for name in [c.name for c in list(cols)
                     if c.get(_CHAR_SHADOW_ISO_PROP) == owner and getattr(c, 'name', '').startswith(prefix)]:
            col = cols.get(name)
            if col is not None and getattr(col, 'users', 0) == 0:
                cols.remove(col)


def character_shadow_isolation_status(scene):
    """查询当前场景多人角色分离投影状态。"""
    if scene is None:
        return {'enabled': False, 'status': 'no_scene', 'has_projector': False, 'custom_ll': False}
    gn = group_for(scene)
    key = current(gn, gn.get(DEFAULT_KEY)) if gn is not None else None
    if key is None:
        return {'enabled': False, 'status': 'no_main_light', 'has_projector': False, 'custom_ll': False}
    ll = getattr(key, 'light_linking', None)
    if ll is None:
        return {'enabled': False, 'status': 'unsupported', 'has_projector': False, 'custom_ll': False}
    recv = getattr(ll, 'receiver_collection', None)
    blk = getattr(ll, 'blocker_collection', None)
    custom = (
        (recv is not None and not recv.get(_CHAR_SHADOW_ISO_PROP))
        or (blk is not None and not blk.get(_CHAR_SHADOW_ISO_PROP))
    )
    enabled = bool(
        (recv is not None and recv.get(_CHAR_SHADOW_ISO_PROP))
        or (blk is not None and blk.get(_CHAR_SHADOW_ISO_PROP))
    )
    has_proj = any(ob.get('zzz_stage_role') == _CHAR_ENV_PROJ_ROLE for ob in getattr(scene, 'objects', ()))
    return {
        'enabled': enabled,
        'status': 'custom_ll' if custom else ('active' if enabled else 'off'),
        'has_projector': has_proj,
        'custom_ll': custom,
    }


def release_managed_char_shadow_isolation_on_light(light):
    """切换主光前释放旧主光上的受管角色分离投影 Light Linking 引用。"""
    if light is None:
        return
    ll = getattr(light, 'light_linking', None)
    if ll is None:
        return
    recv = getattr(ll, 'receiver_collection', None)
    if recv is not None and recv.get(_CHAR_SHADOW_ISO_PROP):
        ll.receiver_collection = None
    blk = getattr(ll, 'blocker_collection', None)
    if blk is not None and blk.get(_CHAR_SHADOW_ISO_PROP):
        ll.blocker_collection = None


def sync_character_shadow_isolation(scene, enabled):
    """利用 Light Linking 实现多人角色间互不投脏影，同时保留角色向舞台/环境的真投影。

    安全守卫：若主光已配置用户自定义 light_linking（无托管标记），立即放弃接管。
    """
    if scene is None:
        return {'status': 'no_scene'}
    owner = str(scene.get('zzz_owner') or 'scene')
    tag = owner[:8]
    gn = group_for(scene)
    key = current(gn, gn.get(DEFAULT_KEY)) if gn is not None else None
    if key is None:
        return {'status': 'no_main_light'}
    ll = getattr(key, 'light_linking', None)
    if ll is None:
        return {'status': 'unsupported'}

    recv = getattr(ll, 'receiver_collection', None)
    blk = getattr(ll, 'blocker_collection', None)
    if (recv is not None and not recv.get(_CHAR_SHADOW_ISO_PROP)) or (blk is not None and not blk.get(_CHAR_SHADOW_ISO_PROP)):
        return {'status': 'skipped_custom_ll'}

    if not enabled:
        if recv is not None and recv.get(_CHAR_SHADOW_ISO_PROP):
            ll.receiver_collection = None
        if blk is not None and blk.get(_CHAR_SHADOW_ISO_PROP):
            ll.blocker_collection = None
        removed = _remove_env_projector(scene, owner)
        _cleanup_char_shadow_collections(owner)
        if _CHAR_SHADOW_ISO_PROP in scene:
            del scene[_CHAR_SHADOW_ISO_PROP]
        return {'status': 'disabled', 'removed_projector': removed}

    chars = _character_meshes(scene)
    if not chars:
        return {'status': 'no_characters'}

    recv_col = _ensure_collection(f'ZZZ_LL_CharRecv_{tag}', owner)
    recv_col[_CHAR_SHADOW_ISO_PROP] = owner
    char_set = set(chars)
    for ob in list(recv_col.objects):
        if ob not in char_set:
            recv_col.objects.unlink(ob)
    existing_objs = set(recv_col.objects)
    for ob in chars:
        if ob not in existing_objs:
            recv_col.objects.link(ob)

    excl_col = _ensure_collection(f'ZZZ_LL_CharExcl_{tag}', owner)
    excl_col[_CHAR_SHADOW_ISO_PROP] = owner
    _set_child_exclude(excl_col, recv_col)

    ll.receiver_collection = recv_col
    ll.blocker_collection = excl_col

    projector_name = ''
    if _has_active_stage_shadow_sun(scene):
        _remove_env_projector(scene, owner)
    else:
        proj_name = f'ZZZ_环境投影太阳_{tag}'
        proj = bpy.data.objects.get(proj_name)
        if proj is None or getattr(proj, 'type', None) != 'LIGHT':
            proj = bpy.data.objects.new(proj_name, key.data)
            scene.collection.objects.link(proj)
        elif proj.name not in scene.objects:
            scene.collection.objects.link(proj)
        proj.data = key.data
        proj.parent = key
        # 单位矩阵让环境投影太阳与父级主光的世界位置和朝向严格重合（M_world = key.matrix_world）。
        if hasattr(proj, 'matrix_parent_inverse') and hasattr(proj.matrix_parent_inverse, 'identity'):
            proj.matrix_parent_inverse.identity()
        proj.location = (0.0, 0.0, 0.0)
        proj.rotation_euler = (0.0, 0.0, 0.0)
        proj.hide_select = True
        proj['zzz_owner'] = owner
        proj['zzz_stage'] = True
        proj['zzz_stage_role'] = _CHAR_ENV_PROJ_ROLE
        proj[_CHAR_SHADOW_ISO_PROP] = owner
        proj_ll = getattr(proj, 'light_linking', None)
        if proj_ll is not None:
            proj_ll.receiver_collection = excl_col
        projector_name = proj.name

    scene[_CHAR_SHADOW_ISO_PROP] = True
    return {
        'status': 'enabled',
        'character_meshes': len(chars),
        'recv_collection': recv_col.name,
        'excl_collection': excl_col.name,
        'projector': projector_name,
    }
