# SPDX-License-Identifier: GPL-3.0-or-later
"""渲染场景装配模块：角色模型挂接、头部参考坐标系绑定、眼透层同步与自动取景。"""
import json
import math
import re
import bpy
from mathutils import Matrix, Vector
from bpy_extras.object_utils import world_to_camera_view

from ..core import characters, queries
from ..core.constants import (
    EYE_AUTO_EXCLUDED_PROP,
    EYE_LAYER_MAX_SAMPLES,
    EYE_SLEEP_EPSILON,
    MANAGED_EYE_SAMPLES_PROP,
    PAUSED_EYE_PROP,
    is_additive_overlay,
)

UNPROVEN_OVERLAY_COLLECTION = 'ZZZ_加法叠层_未证明_'
from ..core.queries import head_bone
from . import stage_presets
from .renderer_scene import build, build_member, member_eye_layer, preflight, base  # noqa: F401  (public entry points)
from .renderer_scene import KEEP  # noqa: F401


def _is_scene_overlay(scene, collection, owner=None):
    owner = scene.get('zzz_owner') if owner is None else owner
    if not owner:
        return False
    if collection.get('zzz_collection_role') is not None:
        return (collection.get('zzz_collection_role') == 'unproven_overlay'
                and collection.get('zzz_owner') == owner)
    return collection.name == UNPROVEN_OVERLAY_COLLECTION + owner[:8]


def set_overlay_visibility(scene, visible):
    shared = False
    owner = characters.active_owner(scene)
    if owner is None:
        return False
    for collection in scene.collection.children_recursive:
        if not _is_scene_overlay(scene, collection, owner):
            continue
        if any(other != scene and collection in list(other.collection.children_recursive)
               for other in bpy.data.scenes):
            shared = True
            continue
        if not visible and not collection.hide_render:
            collection['zzz_hidden_by_overlay_switch'] = True
            collection.hide_render = True
        elif visible and collection.get('zzz_hidden_by_overlay_switch'):
            collection.hide_render = False
            del collection['zzz_hidden_by_overlay_switch']
    return shared


def _outgoing_links(comp_tree, node):
    links = getattr(comp_tree, 'links', None)
    if links is not None:
        return [lk for lk in links if lk.from_node == node]
    out = []
    for socket in getattr(node, 'outputs', ()):
        out.extend(getattr(socket, 'links', ()))
    return out


def _can_sleep_eye_layer(scene, comp_tree, layer_name, expected_node_name):
    """判定指定眼部视图层是否满足自动休眠条件。"""
    if comp_tree is None or comp_tree.get('zzz_role') != 'ZZZ_Compositor':
        return False
    if getattr(getattr(getattr(scene, 'render', None), 'image_settings', None), 'file_format', '') == 'OPEN_EXR_MULTILAYER':
        return False
    matched = [
        n for n in comp_tree.nodes
        if n.type == 'R_LAYERS' and n.scene == scene and n.layer == layer_name
    ]
    if len(matched) != 1:
        return False
    out_links = _outgoing_links(comp_tree, matched[0])
    if not out_links:
        return False
    target_node = None
    for lk in out_links:
        to_node = getattr(lk, 'to_node', None)
        if to_node is None or getattr(to_node, 'type', None) != 'GROUP' or to_node.name != expected_node_name:
            return False
        target_node = to_node
    if target_node is None:
        return False
    inputs = getattr(target_node, 'inputs', None)
    if inputs is None:
        return False
    for socket_name in ('EyeOpacity', 'BrowOpacity'):
        sock = inputs.get(socket_name)
        if sock is None or getattr(sock, 'is_linked', False):
            return False
        try:
            value = float(sock.default_value)
        except (TypeError, ValueError, AttributeError):
            return False
        if not math.isfinite(value) or value > EYE_SLEEP_EPSILON:
            return False
    return True


def sync_eye_layer_sleep(scene):
    """按眼透权重自动休眠/唤醒受管眼部视图层，不越权修改用户手工关闭的层。"""
    result = {'paused': [], 'resumed': []}
    if scene is None or getattr(scene, 'view_layers', None) is None:
        return result
    pairs = []
    if characters.REGISTRY in scene:
        try:
            for member in characters.list_characters(scene):
                if member.error:
                    continue
                try:
                    layer_name = json.loads(member.root['zzz_run']).get('eye_layer', 'Eye')
                except (ValueError, KeyError, TypeError):
                    layer_name = 'Eye'
                node_name = 'ZZZ_EyeThrough' if member.owner == scene.get('zzz_owner') else f'ZZZ_EyeThrough_{member.owner}'
                pairs.append((layer_name, node_name))
        except (ValueError, RuntimeError, ReferenceError):
            pass
    elif characters.REGISTRY not in scene:
        pairs.append(('Eye', 'ZZZ_EyeThrough'))
    comp_tree = queries.scene_compositor_tree(scene)
    for layer_name, node_name in pairs:
        layer = scene.view_layers.get(layer_name)
        if layer is None:
            continue
        if _can_sleep_eye_layer(scene, comp_tree, layer_name, node_name):
            if layer.use:
                layer.use = False
                layer[PAUSED_EYE_PROP] = True
                result['paused'].append(layer_name)
        elif bool(layer.get(PAUSED_EYE_PROP)):
            layer.use = True
            del layer[PAUSED_EYE_PROP]
            result['resumed'].append(layer_name)
    return result


def _plugin_sun_ptrs():
    ptrs = set()
    node_groups = getattr(getattr(bpy, 'data', None), 'node_groups', ())
    for tree in node_groups:
        if not getattr(tree, 'name', '').startswith('ZZZ_LightHead'):
            continue
        for key in ('zzz_main_light', 'zzz_default_light', 'zzz_face_light'):
            sun = queries._valid_sun(tree.get(key))
            if sun is not None:
                ptrs.add(sun.as_pointer() if hasattr(sun, 'as_pointer') else id(sun))
    return ptrs


def _iter_col_objects(col):
    visited = set()
    stack = [col]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in visited:
            continue
        visited.add(id(cur))
        yield from getattr(cur, 'objects', ())
        stack.extend(getattr(cur, 'children', ()))


def _is_bullet_collection(scene, col):
    name = getattr(col, 'name', '')
    if name.startswith('ZZZ_Bullet'):
        return True
    rbw = getattr(scene, 'rigidbody_world', None)
    if rbw is None:
        return False
    return col in (getattr(rbw, 'collection', None), getattr(rbw, 'constraints', None))


def _is_eye_external_collection(col, plugin_sun_ptrs):
    if col is None:
        return False
    if col.get('zzz_owner') or col.get('zzz_light_link') or col.get('zzz_collection_role'):
        return False
    name = getattr(col, 'name', '')
    if name in ('Collection', 'Eye', 'Hair') or name.startswith('ZZZ_'):
        return False
    for ob in _iter_col_objects(col):
        if bool(ob.get('zzz_owner')):
            return False
        ptr = ob.as_pointer() if hasattr(ob, 'as_pointer') else id(ob)
        if ptr in plugin_sun_ptrs:
            return False
    return True


def _load_col_record(scene, key):
    raw = scene.get(key)
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(k): [str(x) for x in v if isinstance(x, str)]
        for k, v in data.items() if isinstance(k, str) and isinstance(v, list)
    }


def _eye_layer_optimize_enabled(scene):
    settings = getattr(scene, 'zzz_toon', None)
    if settings is None:
        return True
    return bool(getattr(settings, 'eye_layer_optimize', True))


def sync_eye_layer_samples(scene):
    """在启用眼透层自动提速时，将未手工改写的受管眼层采样封顶至 EYE_LAYER_MAX_SAMPLES。"""
    if scene is None or getattr(scene, 'view_layers', None) is None:
        return 0
    settings = getattr(scene, 'zzz_toon', None)
    optimize = _eye_layer_optimize_enabled(scene) and getattr(settings, 'eye_layer_limit_samples', True)
    main_spp = int(getattr(getattr(scene, 'eevee', None), 'taa_render_samples', 64) or 64)
    target_names = [
        vl.name for vl in scene.view_layers
        if vl.name == 'Eye' or vl.name.startswith('ZZZ_Eye_')
    ]
    changed = 0
    for name in target_names:
        layer = scene.view_layers.get(name)
        if layer is None or not hasattr(layer, 'samples'):
            continue
        cur = int(layer.samples)
        managed = layer.get(MANAGED_EYE_SAMPLES_PROP)
        if optimize and main_spp > EYE_LAYER_MAX_SAMPLES:
            if cur == 0 or (managed is not None and int(managed) == cur):
                if cur != EYE_LAYER_MAX_SAMPLES:
                    layer.samples = EYE_LAYER_MAX_SAMPLES
                    changed += 1
                layer[MANAGED_EYE_SAMPLES_PROP] = EYE_LAYER_MAX_SAMPLES
        elif managed is not None and int(managed) == cur:
            layer.samples = 0
            del layer[MANAGED_EYE_SAMPLES_PROP]
            changed += 1
    return changed


def _sync_eye_external_and_physics_exclusions(scene, targets):
    """同步 Eye 视图层的物理/归档集合排除及可选外部场景集合自动排除。"""
    optimize = _eye_layer_optimize_enabled(scene)
    sun_ptrs = _plugin_sun_ptrs() if optimize else set()
    auto_rec = _load_col_record(scene, EYE_AUTO_EXCLUDED_PROP)
    manual_rec = _load_col_record(scene, 'zzz_eye_excluded_cols')
    changed = 0
    for layer_name, _owner in targets:
        layer = scene.view_layers.get(layer_name)
        if layer is None:
            continue
        lc_children = list(layer.layer_collection.children)
        for top in lc_children:
            col = top.collection
            if _is_bullet_collection(scene, col):
                if not top.exclude:
                    top.exclude = True
                    changed += 1
                continue
            if optimize and _is_eye_external_collection(col, sun_ptrs):
                col_name = getattr(col, 'name', '')
                if not top.exclude:
                    top.exclude = True
                    changed += 1
                    bucket = auto_rec.setdefault(layer_name, [])
                    if col_name not in bucket:
                        bucket.append(col_name)
        if not optimize and layer_name in auto_rec:
            locked = set(manual_rec.get(layer_name, ()))
            lc_map = {getattr(lc.collection, 'name', ''): lc for lc in lc_children}
            for col_name in auto_rec.pop(layer_name):
                if col_name in locked:
                    continue
                lc = lc_map.get(col_name)
                if lc is not None and lc.exclude:
                    lc.exclude = False
                    changed += 1
        pending = list(lc_children)
        while pending:
            item = pending.pop()
            role = item.collection.get('zzz_collection_role')
            if role in {'physics', 'archive'}:
                if not item.exclude:
                    item.exclude = True
                    changed += 1
            else:
                pending.extend(item.children)
    if auto_rec:
        scene[EYE_AUTO_EXCLUDED_PROP] = json.dumps(auto_rec, ensure_ascii=False)
    elif EYE_AUTO_EXCLUDED_PROP in scene:
        del scene[EYE_AUTO_EXCLUDED_PROP]
    return changed


def sync_eye_layer(scene):
    """同步所有角色的 Eye 视图层：排除未证明叠层、舞台环境、物理/归档与其他角色容器。

    髮+ 之类是头发的不透明重复壳，若留在这条「去头发」通道里，眼透叠回来的
    就是「头发盖眼的自己」，效果等于没有；多人同场时各角色专属眼层也须排除
    舞台（含阴影太阳）与其他角色容器，避免光照不一致与半透明边缘串色。
    """
    if scene is None:
        return 0
    targets = []
    if characters.REGISTRY in scene:
        try:
            for member in characters.list_characters(scene):
                if member.error:
                    continue
                try:
                    layer_name = __import__('json').loads(member.root['zzz_run']).get('eye_layer', 'Eye')
                except (ValueError, KeyError, TypeError):
                    layer_name = 'Eye'
                targets.append((layer_name, member.owner))
        except (ValueError, RuntimeError, ReferenceError):
            pass
    if not targets:
        owner = scene.get('zzz_owner')
        if owner:
            targets.append(('Eye', owner))
    changed = 0
    for layer_name, owner in targets:
        layer = scene.view_layers.get(layer_name)
        if layer is None:
            continue
        for top in layer.layer_collection.children:
            col = top.collection
            col_owner = col.get('zzz_owner')
            if col.get('zzz_stage_collection') or col.name == 'ZZZ_舞台环境':
                if not top.exclude:
                    top.exclude = True
                    changed += 1
                continue
            if col_owner and owner and col_owner != owner:
                if not top.exclude:
                    top.exclude = True
                    changed += 1
                continue
        pending = list(layer.layer_collection.children)
        while pending:
            item = pending.pop()
            if _is_scene_overlay(scene, item.collection, owner):
                if not item.exclude:
                    item.exclude = True
                    changed += 1
            else:
                pending.extend(item.children)
    changed += _sync_eye_external_and_physics_exclusions(scene, targets)
    sync_eye_layer_samples(scene)
    sync_eye_layer_sleep(scene)
    return changed


def attach_model(context, scene, rig, parts, rows, cols, controls, owner, source_scene, *, container=None, eye_layer="Eye"):
    # Parts were already created and proven by the native MMD material operator.
    # Keep one primary depth-tested render image; do not force through-hair eyes.
    meshes = set(parts.values())
    physics = bpy.data.collections.new('ZZZ_MMD物理_' + owner[:8])
    parent = container if container is not None else scene.collection
    physics['zzz_owner'], physics['zzz_collection_role'] = owner, 'physics'
    parent.children.link(physics)
    rigid_set, joint_set = set(rig.rigidBodies()), set(rig.joints())
    all_objects = list(rig.allObjects())
    managed_objects = []
    for ob in all_objects:
        if ob in meshes:
            continue
        if ob.type in {'LIGHT', 'CAMERA'} and getattr(ob, 'mmd_type', 'NONE') == 'NONE':
            continue
        managed_objects.append(ob)
        target = physics if ob in rigid_set or ob in joint_set or ob.mmd_type in {'RIGID_GRP_OBJ', 'JOINT_GRP_OBJ', 'TEMPORARY_GRP_OBJ', 'NON_COLLISION_CONSTRAINT', 'TRACK_TARGET'} else controls
        if ob.name not in target.objects:
            target.objects.link(ob)
    archive = bpy.data.collections.new('ZZZ_MME重复叠层_保留关闭_' + owner[:8])
    archive['zzz_owner'], archive['zzz_collection_role'] = owner, 'archive'
    parent.children.link(archive)
    # 未证明的加法叠层：默认渲染（宁可画错也别缺），但单独成集合，面板可一键关闭。
    overlay_col = bpy.data.collections.new(UNPROVEN_OVERLAY_COLLECTION + owner[:8])
    overlay_col['zzz_owner'] = owner
    overlay_col['zzz_collection_role'] = 'unproven_overlay'
    parent.children.link(overlay_col)
    # Eye 视图层必须排除叠层：髮+ 之类若进眼透用的「去头发」通道，叠回来的是
    # 「头发盖眼的自己」，眼透等于失效（0.8.18 起叠层改为渲染后出现）。
    eye = scene.view_layers.get(eye_layer)
    if eye is not None:
        branch = eye.layer_collection.children.get(container.name) if container else eye.layer_collection
        if branch is not None:
            branch.children[overlay_col.name].exclude = True
    _src_settings = getattr(source_scene, 'zzz_toon', None) if source_scene is not None else None
    _settings = _src_settings if (_src_settings is not None and hasattr(_src_settings, 'show_unproven_overlays')) else getattr(scene, 'zzz_toon', None)
    if _settings is not None and not getattr(_settings, 'show_unproven_overlays', True):
        overlay_col['zzz_hidden_by_overlay_switch'] = True
        overlay_col.hide_render = True
    effect_parts=[]
    row_by_slot={int(r['slot']):r for r in rows}
    for ob in parts.values():
        row=row_by_slot[int(ob['zzz_source_slot'])]
        effect=row.get('effect_policy')=='MME_DUPLICATE_OFF'
        # 三档：证明是重复层→丢弃；已绑定底槽→按 Additive Mode 正常渲染；
        # 未证明→渲染但放进可一键关闭的集合（宁可画错也别缺）。
        # 加法叠层（名字以 + 结尾）一律渲染，不再按重合度自动丢弃：
        # 丢错了用户没法恢复，黑/多余用户可以手动关。全部放进可一键关闭的集合。
        overlay=is_additive_overlay(row.get('name'))
        role = row.get('role')
        # 头发类加法叠层（髮+/后发+ …）是不透明重复壳，会把眼睛遮死、也让眼透失效；
        # 它们没有任何正收益，因此回到 0.8.17 的策略：不渲染，留在保留关闭集合里，
        # 用户随时可以手动打开。其它 + 层（衣肌+/体肌+ …）照旧渲染。
        hair_overlay = overlay and role == 'hair'
        # 用户在映射表里单独关掉的叠层（发黑的那一层），只隐藏它自己。
        user_off = overlay and not bool(row.get('render_overlay', True))
        if hair_overlay or user_off:
            target = archive
        elif overlay:
            target = overlay_col
        elif effect:
            target = archive
        elif role in {'eye', 'eyebrow', 'face_decal', 'eye_shadow', 'eye_shadow_texture', 'eye_highlight'}:
            target = cols['Eye']
        elif role == 'hair':
            target = cols['Hair']
        else:
            target = cols['Collection']
        if ob.name not in target.objects:
            target.objects.link(ob)
        if role == 'fx' and not effect and hasattr(ob, 'visible_shadow'):
            ob.visible_shadow = False
        if hair_overlay or user_off:
            policy = 'ADDITIVE_HAIR_OVERLAY_OFF' if hair_overlay else 'USER_DISABLED_OVERLAY'
            ob['zzz_effect_policy']=policy
            ob['zzz_effect_was_hide_render']=bool(ob.hide_render)
            ob.hide_render=True
            effect_parts.append({'object':ob.name,'source_slot':int(row['slot']),'policy':policy,
                                 'evidence':'hair additive duplicate shell; hidden so it cannot cover eyes'
                                             if hair_overlay else 'user disabled this additive layer in the mapping list'})
        elif overlay:
            ob['zzz_unproven_overlay']=True
        if effect:
            ob['zzz_effect_policy']='MME_DUPLICATE_OFF'
            ob['zzz_effect_was_hide_render']=bool(ob.hide_render)
            ob.hide_render=True
            ob.name='MME_OFF_'+ob.name
            effect_parts.append({'object':ob.name,'source_slot':int(row['slot']),
                                 'policy':'MME_DUPLICATE_OFF','evidence':row['effect_evidence']})
    archive['zzz_effect_policy']='MME_DUPLICATE_OFF'
    archive['zzz_restore_hint']='Toggle each MME_OFF part hide_render to restore; source Material and geometry are retained.'
    holder = rig.rootObject() if container is not None else scene
    holder['zzz_effect_parts'] = __import__('json').dumps(effect_parts, ensure_ascii=False)
    scene['zzz_universal'] = True
    if context.window:
        context.window.scene = scene
        context.window.view_layer = scene.view_layers['ViewLayer']
    # The existing Bullet world is shared by configured roles. An unbuilt
    # imported rig can contribute its native links without replacing the world.
    with context.temp_override(scene=scene, view_layer=scene.view_layers['ViewLayer']):
        if rigid_set or joint_set:
            world = scene.rigidbody_world
            if world is None:
                bpy.ops.rigidbody.world_add()
                world = scene.rigidbody_world
                rbcol = bpy.data.collections.new('ZZZ_Bullet刚体_' + owner[:8])
                jtcol = bpy.data.collections.new('ZZZ_Bullet约束_' + owner[:8])
                scene.collection.children.link(rbcol)
                scene.collection.children.link(jtcol)
                world.collection, world.constraints = rbcol, jtcol
                world.enabled = bool(rig.rootObject().mmd_root.is_built)
                world.substeps_per_frame = source_scene.rigidbody_world.substeps_per_frame if source_scene.rigidbody_world else 6
                world.solver_iterations = source_scene.rigidbody_world.solver_iterations if source_scene.rigidbody_world else 10
                world.point_cache.frame_start, world.point_cache.frame_end = scene.frame_start, scene.frame_end
            if world.collection is None:
                rbcol = bpy.data.collections.new('ZZZ_Bullet刚体_' + owner[:8])
                scene.collection.children.link(rbcol)
                world.collection = rbcol
            if world.constraints is None:
                jtcol = bpy.data.collections.new('ZZZ_Bullet约束_' + owner[:8])
                scene.collection.children.link(jtcol)
                world.constraints = jtcol
            rbcol, jtcol = world.collection, world.constraints
            for objects, collection in ((rigid_set, rbcol), (joint_set, jtcol),
                                        ((ob for ob in rig.temporaryObjects() if ob.rigid_body_constraint), jtcol)):
                for ob in objects:
                    if ob.name not in collection.objects:
                        collection.objects.link(ob)
                    ob.hide_render = True
                    ob.hide_set(True)
    # When a user imports a new PMX directly inside the active render scene,
    # move its objects cleanly out of the top-level / foreign collections into
    # this member's own container so per-member eye-layer exclusions stay exact.
    if container is not None and source_scene == scene:
        member_objs = set(managed_objects) | meshes
        keep_cols = {container, *container.children_recursive}
        world = scene.rigidbody_world
        if world is not None:
            if world.collection is not None:
                keep_cols.add(world.collection)
                keep_cols.update(world.collection.children_recursive)
            if world.constraints is not None:
                keep_cols.add(world.constraints)
                keep_cols.update(world.constraints.children_recursive)
        for col in (scene.collection, *scene.collection.children_recursive):
            if col in keep_cols:
                continue
            if col != scene.collection and any(
                    other != scene and col in list(other.collection.children_recursive)
                    for other in bpy.data.scenes):
                continue
            for ob in list(col.objects):
                if ob in member_objs:
                    col.objects.unlink(ob)
    if container is None:
        scene.frame_start, scene.frame_end = source_scene.frame_start, source_scene.frame_end
        scene.render.fps, scene.render.fps_base = source_scene.render.fps, source_scene.render.fps_base
        scene.gravity = source_scene.gravity
        scene.frame_set(source_scene.frame_current)
        if scene.rigidbody_world is not None:
            cache = scene.rigidbody_world.point_cache
            cache.frame_start, cache.frame_end = scene.frame_start, scene.frame_end
    return {'rigids': len(rigid_set), 'joints': len(joint_set), 'built': rig.rootObject().mmd_root.is_built}


def group_initial_member(scene, owner, cols, controls, keep):
    """Keep the first member removable without detaching the shared camera or Sun."""
    parent = scene.collection
    container = bpy.data.collections.new('ZZZ_角色_' + owner[:8])
    container['zzz_owner'], container['zzz_collection_role'] = owner, 'member'
    parent.children.link(container)
    private = bpy.data.collections.new('ZZZ_角色控制_' + owner[:8])
    container.children.link(private)
    for obj in list(controls.objects):
        if obj not in (keep['Camera'], keep['Sun']):
            private.objects.link(obj)
            controls.objects.unlink(obj)
    related = list(cols.values()) + [
        collection for collection in parent.children
        if collection.get('zzz_owner') == owner
        and collection.get('zzz_collection_role') in {'physics', 'archive', 'unproven_overlay'}
    ]
    for collection in related:
        container.children.link(collection)
        parent.children.unlink(collection)
    eye = scene.view_layers['Eye'].layer_collection.children[container.name]
    eye.children[cols['Collection'].name].holdout = True
    eye.children[cols['Hair'].name].exclude = True
    for item in eye.children:
        if item.collection.get('zzz_collection_role') == 'unproven_overlay':
            item.exclude = True
    return private, container


def ensure_member_container(scene, root, owner, cols, keep):
    """Backfill member container & collection zzz_owner on legacy scenes without altering zzz_run."""
    if scene is None or root is None or not owner:
        return None
    parent = scene.collection
    col_list = [col for col in (cols or {}).values() if col is not None]
    for col in col_list:
        if col.get('zzz_owner') != owner:
            col['zzz_owner'] = owner

    container = root.get('zzz_member_collection')
    try:
        if container is not None and parent.children.get(container.name) != container:
            container = None
    except ReferenceError:
        container = None
    if container is None:
        for col in parent.children:
            if col.get('zzz_owner') == owner and col.get('zzz_collection_role') == 'member':
                container = col
                break

    if container is None:
        shared = {keep.get('Camera'), keep.get('Sun')} if isinstance(keep, dict) else set()
        shared.discard(None)
        controls = None
        head_center = keep.get('HeadCenter') if isinstance(keep, dict) else None
        if head_center is not None:
            for col in getattr(head_center, 'users_collection', ()):
                if col != parent and col in list(parent.children_recursive):
                    controls = col
                    break
        container = bpy.data.collections.new('ZZZ_角色_' + owner[:8])
        container['zzz_owner'], container['zzz_collection_role'] = owner, 'member'
        parent.children.link(container)
        if controls is not None and controls != container:
            private = bpy.data.collections.new('ZZZ_角色控制_' + owner[:8])
            private['zzz_owner'], private['zzz_collection_role'] = owner, 'controls'
            container.children.link(private)
            for obj in list(controls.objects):
                if obj not in shared:
                    if obj.name not in private.objects:
                        private.objects.link(obj)
                    controls.objects.unlink(obj)

        # Collect legacy collections belonging to this member (explicit cols + owner-tagged + root's own physics/archive)
        related = []
        seen = set()

        def _add_related(col):
            if col is None or col in (parent, container, controls):
                return
            if col.get('zzz_stage_collection') or col.name == 'ZZZ_舞台环境':
                return
            ptr = col.as_pointer()
            if ptr not in seen:
                seen.add(ptr)
                related.append(col)

        for col in col_list:
            _add_related(col)
        for col in list(parent.children):
            if col.get('zzz_owner') == owner and col.get('zzz_collection_role') in {'physics', 'archive', 'unproven_overlay'}:
                _add_related(col)
            elif col.get('zzz_owner') is None and col.name.startswith('ZZZ_MMD') and root.name in col.objects:
                col['zzz_owner'] = owner
                _add_related(col)

        for col in related:
            if col.get('zzz_owner') != owner:
                col['zzz_owner'] = owner
            if col.name not in container.children:
                container.children.link(col)
            if parent.children.get(col.name) == col:
                parent.children.unlink(col)

    for sub in container.children_recursive:
        if sub.get('zzz_owner') is None:
            sub['zzz_owner'] = owner

    root['zzz_member_collection'] = container
    eye_vl = scene.view_layers.get('Eye')
    if eye_vl is not None:
        eye_branch = eye_vl.layer_collection.children.get(container.name)
        if eye_branch is not None:
            col_main = cols.get('Collection') if isinstance(cols, dict) else None
            col_hair = cols.get('Hair') if isinstance(cols, dict) else None
            if col_main is not None and col_main.name in eye_branch.children:
                eye_branch.children[col_main.name].holdout = True
            if col_hair is not None and col_hair.name in eye_branch.children:
                eye_branch.children[col_hair.name].exclude = True
            for item in eye_branch.children:
                if item.collection.get('zzz_collection_role') == 'unproven_overlay':
                    item.exclude = True
    return container


def head_frame(context, arm, keep, controls, owner, *, face_parts=None):
    head = head_bone(arm)
    context.view_layer.update()
    if head is not None:
        # validation.scene_gate strictly verifies HeadCenter tracks arm.matrix_world @ head.head.
        center = arm.matrix_world @ head.head
    elif face_parts:
        coords = []
        for ob in face_parts:
            me = getattr(ob, 'data', None)
            if me is None or not getattr(me, 'vertices', None):
                continue
            mw = ob.matrix_world
            for v in me.vertices:
                p = mw @ v.co
                coords.append((p.x, p.y, p.z))
        if coords:
            xs = [c[0] for c in coords]
            ys = [c[1] for c in coords]
            zs = [c[2] for c in coords]
            center = Vector((
                0.5 * (min(xs) + max(xs)),
                min(ys) + 0.65 * (max(ys) - min(ys)),
                0.5 * (min(zs) + max(zs)),
            ))
        else:
            center = arm.matrix_world.translation.copy()
    else:
        # Generic PMX need not expose a Japanese head name. This frame is only a
        # renderer coordinate fallback, never a new deform bone or guessed weight.
        points = [o.matrix_world @ Vector(corner) for o in context.scene.objects
                  if o.type == 'MESH' and o.get('zzz_owner') == owner for corner in o.bound_box]
        if points:
            center = Vector(((min(p.x for p in points)+max(p.x for p in points))/2,
                             (min(p.y for p in points)+max(p.y for p in points))/2,
                             min(p.z for p in points)*.18+max(p.z for p in points)*.82))
        else:
            center = arm.matrix_world.translation.copy()
    anchor = bpy.data.objects.new('ZZZ_头部坐标_' + owner[:8], None)
    controls.objects.link(anchor)
    anchor['zzz_owner'] = owner
    anchor.matrix_world = Matrix.Translation(center)
    if head is not None:
        con = anchor.constraints.new('CHILD_OF')
        con.target, con.subtarget = arm, head.name
        con.inverse_matrix = (arm.matrix_world @ head.matrix).inverted()
        anchor['zzz_head_bone'] = head.name
    else:
        anchor.parent = arm
        anchor.matrix_parent_inverse = arm.matrix_world.inverted()
        anchor['zzz_head_bone'] = ''
        anchor['zzz_head_fallback'] = True
    for name, delta in {'HeadCenter': (0, 0, 0), 'HeadForward': (0, -.05, 0), 'HeadRight': (-.05, 0, 0)}.items():
        ob = keep[name]
        ob.parent = anchor
        ob.matrix_parent_inverse = Matrix.Identity(4)
        ob.location = delta
        ob.rotation_euler = (0, 0, 0)
        ob.scale = (1, 1, 1)
        ob.hide_viewport = False
        ob.hide_set(False)
        ob.hide_render = True
    context.view_layer.update()
    if (keep['HeadCenter'].matrix_world.translation - center).length > 1e-5:
        raise RuntimeError('头部坐标未正确求值；请文件回退')
    return {'head_bone': head.name if head else None, 'center': list(center),
            'fallback': head is None, 'no_deform_bones_created': True}


def estimate_head_sphere(face_parts, keep, model_scale):
    center = keep['HeadCenter'].matrix_world.translation
    right = (keep['HeadRight'].matrix_world.translation - center).normalized()
    forward = (keep['HeadForward'].matrix_world.translation - center).normalized()
    up = right.cross(forward)
    points = [ob.matrix_world @ Vector(corner) - center for ob in face_parts if not ob.hide_render
              for corner in ob.bound_box]
    if not points or min(right.length, up.length) < .9:
        return .28
    widths = []
    for axis in (right, up):
        distances = [point.dot(axis) for point in points]
        widths.append(max(distances) - min(distances))
    radius = max(widths[0] * .85, widths[1] * .68) / model_scale
    return max(.16, min(.46, radius))


def estimate_model_scale(parts):
    """Estimate meter scale from visible character height relative to 1.6m reference."""
    zs = []
    for ob in parts.values():
        if getattr(ob, 'hide_render', False):
            continue
        me = getattr(ob, 'data', None)
        if me is None or not getattr(me, 'vertices', None):
            continue
        mw = ob.matrix_world
        for v in me.vertices:
            zs.append((mw @ v.co).z)
    if len(zs) < 2:
        return 1.0
    height = max(zs) - min(zs)
    if height <= 1e-4:
        return 1.0
    return round(max(0.4, min(15.0, height / 1.6)), 4)


def evaluated_vertices(objects, dg):
    """World-space vertices of the evaluated render subjects."""
    import numpy as np
    chunks = []
    for ob in objects:
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            co = np.empty(len(me.vertices) * 3, dtype=np.float32)
            me.vertices.foreach_get('co', co)
            matrix = np.array(ev.matrix_world, dtype=np.float64)
            chunks.append(co.reshape(-1, 3).astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3])
        finally:
            ev.to_mesh_clear()
    return np.concatenate(chunks) if chunks else np.empty((0, 3))


def fit_camera(context, scene, camera, parts, resolution, *, aspect_ratio=None,
               framing='FULL', lens=None, yaw_deg=None, pitch_deg=None, head_center=None):
    preset = stage_presets.FRAMING_PRESETS.get(framing, stage_presets.FRAMING_PRESETS['FULL'])
    res_x, res_y = stage_presets.resolution_for_aspect(resolution, aspect_ratio)
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    camera.data.type = 'PERSP'
    camera.data.lens = float(preset['lens'] if lens is None else lens)
    camera.data.sensor_width = 36
    camera.data.sensor_fit = 'HORIZONTAL'
    camera.data.shift_x = camera.data.shift_y = 0
    camera.data.clip_start, camera.data.clip_end = .01, 1000
    context.view_layer.update()
    dg = context.evaluated_depsgraph_get()
    import numpy as np
    def _render_visible(ob):
        if ob.hide_render:
            return False
        cols = getattr(ob, 'users_collection', ())
        if cols and all(getattr(c, 'hide_render', False) for c in cols):
            return False
        return True
    points = evaluated_vertices((ob for ob in parts.values() if _render_visible(ob)), dg)
    if not len(points):
        raise RuntimeError('没有可渲染顶点')

    target_points = points
    z_min, z_max = float(points[:, 2].min()), float(points[:, 2].max())
    total_h = max(1e-4, z_max - z_min)
    z0, z1 = preset['z_range']
    if z0 > 0.0 or z1 < 1.0:
        lo_z = z_min + total_h * z0
        hi_z = z_min + total_h * z1
        mask = (points[:, 2] >= lo_z) & (points[:, 2] <= hi_z)
        if int(mask.sum()) >= 16:
            target_points = points[mask]
    if preset['id'] == 'CLOSEUP' and head_center is not None:
        hc = np.array(head_center, dtype=np.float64)
        rad = total_h * 0.14
        dist_mask = np.linalg.norm(points - hc[None, :], axis=1) <= rad
        if int(dist_mask.sum()) >= 16:
            target_points = points[dist_mask]

    def project(cam, pts=target_points):
        # Vectorised bpy_extras.object_utils.world_to_camera_view (same formula).
        inv = np.array(cam.matrix_world.normalized().inverted(), dtype=np.float64)
        local = pts @ inv[:3, :3].T + inv[:3, 3]
        z = -local[:, 2]
        frame = [np.array(v, dtype=np.float64) for v in cam.data.view_frame(scene=scene)[:3]]
        safe = np.where(z == 0.0, 1.0, z)
        if cam.data.type != 'ORTHO':
            frame = [-(v[None, :] / (v[2] / safe)[:, None]) for v in frame]
        else:
            frame = [np.broadcast_to(v, (len(z), 3)) for v in frame]
        min_x, max_x, min_y, max_y = frame[2][:, 0], frame[1][:, 0], frame[1][:, 1], frame[0][:, 1]
        x = (local[:, 0] - min_x) / (max_x - min_x)
        y = (local[:, 1] - min_y) / (max_y - min_y)
        if cam.data.type != 'ORTHO':
            x, y = np.where(z == 0.0, 0.5, x), np.where(z == 0.0, 0.5, y)
        return x, y, z

    yaw = math.radians(float(preset['yaw_deg'] if yaw_deg is None else yaw_deg))
    pitch = math.radians(float(preset['pitch_deg'] if pitch_deg is None else pitch_deg))
    offset_dir = Vector((math.cos(pitch) * math.sin(yaw), -math.cos(pitch) * math.cos(yaw), -math.sin(pitch))).normalized()

    low, high = target_points.min(axis=0), target_points.max(axis=0)
    look = Vector(((low + high) / 2).tolist())
    dist, margin = 3., float(preset['margin'])
    for _ in range(45):
        camera.location = look + offset_dir * dist
        camera.rotation_euler = (look - camera.location).to_track_quat('-Z', 'Y').to_euler()
        context.view_layer.update()
        nx, ny, nz = project(camera, target_points)
        if nz.min() <= .001:
            dist *= 1.5
            continue
        a, b, c, d = float(nx.min()), float(nx.max()), float(ny.min()), float(ny.max())
        cx, cy = (a+b)/2-.5, (c+d)/2-.5
        hw = dist * camera.data.sensor_width / (2 * camera.data.lens)
        hh = hw * scene.render.resolution_y / scene.render.resolution_x
        look += camera.matrix_world.col[0].to_3d() * cx*2*hw + camera.matrix_world.col[1].to_3d() * cy*2*hh
        ratio = max(b-a, d-c)/(1-2*margin)
        dist *= max(.6, min(1.6, ratio))
        if abs(ratio-1) < .0001 and max(abs(cx), abs(cy)) < .0001:
            break
    camera.location = look + offset_dir * dist
    camera.rotation_euler = (look-camera.location).to_track_quat('-Z', 'Y').to_euler()
    context.view_layer.update()
    nx, ny, nz = project(camera, target_points)
    bounds = [float(nx.min()), float(nx.max()), float(ny.min()), float(ny.max())]
    if preset['id'] in ('FULL', 'HERO_45'):
        if bounds[0] < .07 or bounds[2] < .07 or bounds[1] > .93 or bounds[3] > .93 or nz.min() <= 0:
            raise RuntimeError('自动取景切边: ' + str(bounds))
    elif nz.min() <= 0:
        raise RuntimeError('局部取景相机穿入角色前方: ' + str(bounds))
    scene.camera = camera
    return {'projected_vertices': int(len(target_points)), 'ndc_bounds': bounds,
            'camera': camera.name, 'framing': preset['id'], 'resolution': [res_x, res_y]}
