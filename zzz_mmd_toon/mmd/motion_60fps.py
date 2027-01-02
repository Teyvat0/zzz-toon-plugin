# SPDX-License-Identifier: GPL-3.0-or-later
"""MMD 30fps -> 60fps 安全动作倍帧缩放（含镜头硬切保护与 30fps 一键还原）。"""
import base64
import json
import math
from pathlib import Path
import re
from statistics import median
import time
import uuid
import zlib
import bpy
from ..core import ui_hooks
from ..core.queries import action_fcurve_groups, action_fcurves
from ..core.hashing import digest
from .mesh_ops import indexed_children

SCALED_FLAG = 'zzz_scaled_60fps'
PIVOT_PROP = 'zzz_scale_pivot'
HARDCUT_PROP = 'zzz_hardcut_backup'
_BATCH_ZLIB_PREFIX = 'Z1:'
_PHYSICS_HELPER_TYPES = frozenset({
    'RIGID_BODY', 'JOINT', 'RIGID_GRP_OBJ', 'JOINT_GRP_OBJ',
    'TEMPORARY_GRP_OBJ', 'NON_COLLISION_CONSTRAINT', 'TRACK_TARGET',
})
_INSPECT_CACHE = {}
_INSPECT_TTL = 0.5


def clear_inspect_cache(_unused=None):
    _INSPECT_CACHE.clear()
    ui_hooks.clear_panel_cache()


def estimate_scaled_frame_end(frame_start, frame_end, factor):
    start = int(round(float(frame_start)))
    end = int(round(float(frame_end)))
    return max(start + 1, int(round(start + (end - start) * float(factor))))


def scale_keyframes_data(points, factor, *, pivot=1.0, protect_hard_cuts=False, hard_cut_threshold=1.05):
    """Pure-Python keyframe scaling (time co.x + handles) with 1-frame camera hard-cut protection.

    Args:
        points: list of dicts {'co': (x, y), 'handle_left': (lx, ly), 'handle_right': (rx, ry),
                               'interpolation': str} sorted or unsorted by frame x.
        factor: 2.0 for 30->60fps, 0.5 for restore.
        pivot: invariant starting frame (default 1.0).
        protect_hard_cuts: when True and factor > 1.0, convert single-frame jump pairs into CONSTANT
                           on the left keyframe so 60fps produces zero in-between camera flying.
    Returns:
        (scaled_points, hard_cut_backups) where hard_cut_backups maps point index -> original interp.
    """
    ordered = sorted(enumerate(points), key=lambda item: float(item[1]['co'][0]))
    hard_cut_backups = {}
    if protect_hard_cuts and factor > 1.0:
        coords = [(float(pt['co'][0]), float(pt['co'][1])) for _, pt in ordered]
        steps = [(x2 - x1, abs(y2 - y1)) for (x1, y1), (x2, y2) in zip(coords, coords[1:])]
        for pos, (dx, dy) in enumerate(steps):
            orig_idx, curr = ordered[pos]
            if not (0.0 < dx <= hard_cut_threshold and dy > 1e-4) or curr.get('interpolation') == 'CONSTANT':
                continue
            neighbors = steps[max(0, pos - 1):pos] + steps[pos + 1:pos + 2]
            speeds = [delta / gap for gap, delta in neighbors if 0.0 < gap <= hard_cut_threshold]
            sparse = any(gap > hard_cut_threshold for gap, _ in neighbors)
            if speeds:
                speed = dy / dx
                if sparse:
                    if speed <= 3.5 * median(speeds):
                        continue
                elif dy <= 0.05 or speed <= 4.0 * max(speeds):
                    continue
            hard_cut_backups[str(orig_idx)] = str(curr.get('interpolation', 'BEZIER'))

    scaled = []
    for idx, pt in enumerate(points):
        x, y = float(pt['co'][0]), float(pt['co'][1])
        lx, ly = pt.get('handle_left', (x, y))
        rx, ry = pt.get('handle_right', (x, y))
        new_x = pivot + (x - pivot) * factor
        new_lx = pivot + (float(lx) - pivot) * factor
        new_rx = pivot + (float(rx) - pivot) * factor
        interp = 'CONSTANT' if str(idx) in hard_cut_backups else pt.get('interpolation', 'BEZIER')
        scaled.append({
            'co': (new_x, y),
            'handle_left': (new_lx, float(ly)),
            'handle_right': (new_rx, float(ry)),
            'interpolation': interp,
        })
    return scaled, hard_cut_backups


def _iter_ad_actions(ad):
    if ad is None:
        return
    if getattr(ad, 'action', None) is not None:
        yield ad.action, getattr(ad, 'action_slot_handle', None), False
    for track in getattr(ad, 'nla_tracks', ()):
        for strip in getattr(track, 'strips', ()):
            if getattr(strip, 'action', None) is not None:
                yield strip.action, getattr(strip, 'action_slot_handle', None), True


def _id_key(data):
    return data.as_pointer() if hasattr(data, 'as_pointer') else id(data)


def _root_owner(root):
    if root is None:
        return None
    owner = root.get('zzz_owner')
    if owner:
        return owner
    raw = root.get('zzz_run')
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw).get('owner')
        except (ValueError, TypeError):
            return None
    return None


def _iter_descendants(obj, children, *, skip_physics_helpers=False):
    stack = list(children(obj))
    seen = set()
    while stack:
        cur = stack.pop()
        if skip_physics_helpers and getattr(cur, 'mmd_type', None) in _PHYSICS_HELPER_TYPES:
            continue
        ptr = _id_key(cur)
        if ptr in seen:
            continue
        seen.add(ptr)
        yield cur
        stack.extend(children(cur))


def _find_character_objects(scene, root, children=None):
    if root is not None:
        rig_owner = _root_owner(root)
        children = children or indexed_children() or (lambda ob: getattr(ob, 'children', ()))
        descendants = list(_iter_descendants(root, children, skip_physics_helpers=True))
        arms = [c for c in children(root) if c.type == 'ARMATURE']
        arm_ptrs = {c.as_pointer() if hasattr(c, 'as_pointer') else id(c) for c in arms}
        for c in descendants:
            if c.type == 'ARMATURE':
                ptr = c.as_pointer() if hasattr(c, 'as_pointer') else id(c)
                if ptr not in arm_ptrs:
                    arm_ptrs.add(ptr)
                    arms.append(c)
        meshes = []
        mesh_ptrs = set()
        for c in descendants:
            if c.type == 'MESH':
                ptr = c.as_pointer() if hasattr(c, 'as_pointer') else id(c)
                if ptr not in mesh_ptrs:
                    mesh_ptrs.add(ptr)
                    meshes.append(c)
        if rig_owner:
            for ob in scene.objects:
                if ob.type != 'MESH' or ob.get('zzz_owner') != rig_owner:
                    continue
                if getattr(ob, 'mmd_type', None) in _PHYSICS_HELPER_TYPES:
                    continue
                ptr = ob.as_pointer() if hasattr(ob, 'as_pointer') else id(ob)
                if ptr not in mesh_ptrs:
                    mesh_ptrs.add(ptr)
                    meshes.append(ob)
        return arms, meshes
    arms = [o for o in scene.objects if o.type == 'ARMATURE']
    arm_set = set(arms)
    meshes = [o for o in scene.objects
              if o.type == 'MESH'
              and getattr(o, 'mmd_type', None) not in _PHYSICS_HELPER_TYPES
              and (not arm_set or o.parent in arm_set)]
    return arms, meshes


def collect_mmd_actions(scene, root=None, *, include_camera=False, parts=None):
    """Collect deduplicated actions for armature, mesh ShapeKeys, root/materials, and optional camera."""
    actions = {}

    def collect(holder, kind, is_camera=False, *, owners=()):
        ad = getattr(holder, 'animation_data', None)
        for act, slot, is_nla in _iter_ad_actions(ad):
            ptr = act.as_pointer()
            row = actions.setdefault(ptr, {'action': act, 'kind': kind, 'is_camera': False,
                                           'has_nla': False, 'holders': [], 'owners': [],
                                           'camera_slots': set(), 'role_slots': set()})
            row['is_camera'] |= is_camera
            row['has_nla'] |= is_nla
            row['camera_slots' if is_camera else 'role_slots'].add(slot)
            if not any(old is holder for old in row['holders']):
                row['holders'].append(holder)
            row['owners'].extend(owners)

    arms, meshes = parts if parts is not None else _find_character_objects(scene, root)
    collect(root, 'root')
    for arm in arms:
        collect(arm, 'armature')
    for ob in meshes:
        collect(ob, 'mesh')
        collect(ob.data.shape_keys, 'shapekey', owners=(ob.data, ob))
        for mat in ob.data.materials:
            if mat is not None:
                collect(mat, 'material', owners=(ob.data, ob))
                if mat.use_nodes:
                    collect(mat.node_tree, 'material_tree', owners=(mat, ob.data, ob))

    if include_camera:
        cameras = []
        if scene.camera is not None:
            cameras.append(scene.camera)
        for ob in scene.objects:
            if getattr(ob, 'mmd_type', None) == 'CAMERA' or (
                    ob.type == 'CAMERA' and ob.parent is not None and getattr(ob.parent, 'mmd_type', None) == 'CAMERA'):
                if scene.camera is None or _id_key(ob) != _id_key(scene.camera):
                    cameras.append(ob)
        stack = list(cameras)
        seen = set()
        while stack:
            obj = stack.pop()
            if obj is None or getattr(obj, 'mmd_type', None) == 'ROOT' or obj.type == 'ARMATURE':
                continue
            ptr = _id_key(obj)
            if ptr in seen:
                continue
            seen.add(ptr)
            collect(obj, 'camera', is_camera=True)
            stack.append(obj.parent)
            for constraint in getattr(obj, 'constraints', ()):
                stack.extend((getattr(constraint, 'target', None), getattr(constraint, 'pole_target', None)))
        for cam_ob in cameras:
            if getattr(cam_ob, 'data', None) is not None:
                collect(cam_ob.data, 'camera_data', is_camera=True, owners=(cam_ob,))

    return list(actions.values())


def _selected_root(context):
    obj = getattr(context, 'active_object', None)
    cur = obj
    while cur is not None:
        if getattr(cur, 'mmd_type', None) == 'ROOT':
            return cur
        cur = cur.parent
    roots = _scene_roots(context.scene)
    return roots[0] if len(roots) == 1 else None


def _scene_roots(scene):
    return [obj for obj in scene.objects if getattr(obj, 'mmd_type', None) == 'ROOT']


def _scene_actions(scene, include_camera, *, source=None, roles=None):
    actions = {}
    for scan_scene in (scene,) if source is None else (scene, source):
        targets = roles if roles is not None and scan_scene is scene else [
            (root, None) for root in _scene_roots(scan_scene) or [None]]
        for index, (root, parts) in enumerate(targets):
            for row in collect_mmd_actions(scan_scene, root, parts=parts, include_camera=include_camera and index == 0):
                key = row['action'].as_pointer()
                if key not in actions:
                    actions[key] = row
                else:
                    current = actions[key]
                    current['is_camera'] |= row['is_camera']
                    current['has_nla'] |= row['has_nla']
                    current['holders'].extend(row['holders'])
                    current['owners'].extend(row['owners'])
                    current['camera_slots'].update(row['camera_slots'])
                    current['role_slots'].update(row['role_slots'])
    return list(actions.values())


def _scale_blender_action(act, factor, *, pivot=1.0, is_camera=False, camera_slots=()):
    backup_map = {}
    if not is_camera and HARDCUT_PROP not in act:
        backup_map = {}
    else:
        try:
            backup_map = json.loads(act.get(HARDCUT_PROP, '{}'))
        except Exception:
            backup_map = {}

    fcurves = action_fcurves(act)
    protect_all = is_camera and factor > 1.0 and getattr(act, 'fcurves', None) is not None
    camera_curves = set()
    if is_camera and factor > 1.0 and not protect_all:
        camera_curves = {_id_key(curve) for slot, curves in action_fcurve_groups(act)
                         if slot is not None and slot in camera_slots for curve in curves}
    new_backups = {}
    for fc_idx, fc in enumerate(fcurves):
        kps = list(fc.keyframe_points)
        if not kps:
            continue
        pts = [{
            'co': (kp.co[0], kp.co[1]),
            'handle_left': (kp.handle_left[0], kp.handle_left[1]),
            'handle_right': (kp.handle_right[0], kp.handle_right[1]),
            'interpolation': kp.interpolation,
        } for kp in kps]
        scaled_pts, hc_map = scale_keyframes_data(
            pts, factor, pivot=pivot, protect_hard_cuts=protect_all or _id_key(fc) in camera_curves)
        if hc_map:
            new_backups[str(fc_idx)] = hc_map
        restore_map = backup_map.get(str(fc_idx), {}) if factor < 1.0 else {}
        orig_handles = [(kp.handle_left_type, kp.handle_right_type) for kp in kps]
        for idx, (kp, sp, (lt, rt)) in enumerate(zip(kps, scaled_pts, orig_handles)):
            target_interp = restore_map[str(idx)] if (factor < 1.0 and str(idx) in restore_map) else sp['interpolation']
            if kp.interpolation != target_interp:
                kp.interpolation = target_interp
            kp.co[0] = sp['co'][0]
            kp.handle_left[0] = sp['handle_left'][0]
            kp.handle_right[0] = sp['handle_right'][0]
            if kp.handle_left_type != lt:
                kp.handle_left_type = lt
            if kp.handle_right_type != rt:
                kp.handle_right_type = rt
        fc.update()

    if factor > 1.0:
        act[SCALED_FLAG] = True
        act[PIVOT_PROP] = float(pivot)
        if new_backups:
            act[HARDCUT_PROP] = json.dumps(new_backups)
    else:
        for key in (SCALED_FLAG, PIVOT_PROP, HARDCUT_PROP):
            if key in act:
                del act[key]
    return len(fcurves), sum(len(v) for v in new_backups.values())


RANGE_FLAG = 'zzz_range_scaled'
BATCH = 'zzz_motion_batch_v1'
ACTION_TOKEN = 'zzz_motion_action_token'


def _snapshot(action):
    return [
        (getattr(curve, 'data_path', ''), getattr(curve, 'array_index', 0),
         [(list(key.co), list(key.handle_left), list(key.handle_right), key.interpolation,
           key.handle_left_type, key.handle_right_type) for key in curve.keyframe_points])
        for curve in action_fcurves(action)
    ]


def _write_snapshot(action, state):
    for curve, (_, _, points) in zip(action_fcurves(action), state, strict=True):
        for key, (co, left, right, method, left_type, right_type) in zip(curve.keyframe_points, points, strict=True):
            key.interpolation = method
            key.co[0], key.co[1] = co
            key.handle_left[0], key.handle_left[1] = left
            key.handle_right[0], key.handle_right[1] = right
            key.handle_left_type, key.handle_right_type = left_type, right_type
        curve.update()


def _point_cache(scene):
    return getattr(getattr(scene, 'rigidbody_world', None), 'point_cache', None)


def _motion_time(scene):
    state = [scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end,
             getattr(scene, 'frame_current', scene.frame_start), getattr(scene, 'frame_subframe', 0.)]
    cache = _point_cache(scene)
    if cache is not None:
        state.extend((cache.frame_start, cache.frame_end))
    return state


def _set_motion_time(scene, state):
    fps, base, start, end, current, subframe = state[:6]
    scene.render.fps, scene.render.fps_base = fps, base
    if start > scene.frame_end:
        scene.frame_end = end
    scene.frame_start, scene.frame_end = start, end
    cache = _point_cache(scene)
    if cache is not None:
        cache_start, cache_end = state[6:] or (start, end)
        if cache_start > cache.frame_end:
            cache.frame_end = cache_end
        cache.frame_start, cache.frame_end = cache_start, cache_end
    if hasattr(scene, 'frame_set'):
        scene.frame_set(current, subframe=subframe)


def _encode_batch(batch):
    raw = json.dumps(batch, allow_nan=False, separators=(',', ':')).encode('utf-8')
    return _BATCH_ZLIB_PREFIX + base64.b64encode(zlib.compress(raw, level=6)).decode('ascii')


def _decode_batch(raw):
    if isinstance(raw, str) and raw.startswith(_BATCH_ZLIB_PREFIX):
        data = zlib.decompress(base64.b64decode(raw[len(_BATCH_ZLIB_PREFIX):]))
        return json.loads(data.decode('utf-8'))
    return json.loads(raw)


def _actions_max_frame(actions, default_end):
    max_frame = int(round(float(default_end)))
    for act in actions:
        for fc in action_fcurves(act):
            kps = getattr(fc, 'keyframe_points', ())
            if not kps:
                continue
            hi = max(float(kp.co[0]) for kp in kps)
            if math.isfinite(hi):
                max_frame = max(max_frame, int(math.ceil(hi)))
    return max_frame


def _preflight_motion(scene, items, *, source=None):
    if any(row['has_nla'] for row in items):
        raise RuntimeError('当前倍帧尚未支持 NLA 条带，请导入 VMD 时取消勾选 Use NLA，本次操作未写入')
    scenes = (scene,) if source is None else (scene, source)
    allowed_scenes = {_id_key(owner) for owner in scenes}
    for owner in scenes:
        cache = _point_cache(owner)
        if cache is not None and cache.is_baked:
            raise RuntimeError('刚体缓存已烘焙，请先在 MMD Tools 清理物理/烘焙，再转换动作时基')

    user_map = getattr(getattr(bpy, 'data', None), 'user_map', None)
    users_by_id = {}

    def users_of(data):
        key = _id_key(data)
        if key not in users_by_id:
            users_by_id[key] = user_map(subset={data}).get(data, ())
        return users_by_id[key]

    for row in items:
        action = row['action']
        if any(getattr(curve, 'sampled_points', ()) or getattr(curve, 'modifiers', ())
               for curve in action_fcurves(action)):
            raise RuntimeError('当前倍帧仅支持未添加曲线修改器的原始关键帧：' + getattr(action, 'name', ''))
        holders = [*row['holders'], *row.get('owners', ())]
        holders.extend(data for holder in row['holders']
                       if (data := getattr(holder, 'id_data', None)) is not None)
        users = users_of(action) if user_map is not None else ()
        if {_id_key(user) for user in users} - {_id_key(holder) for holder in holders}:
            raise RuntimeError('动作被操作范围以外的数据共用：' + action.name)
        stack = [*holders, *users]
        seen = set()
        conflicts = set()
        while stack:
            holder = stack.pop()
            key = _id_key(holder)
            if key in seen:
                continue
            seen.add(key)
            host_scenes = getattr(holder, 'users_scene', None)
            if host_scenes is None and user_map is not None:
                stack.extend(users_of(holder))
            for other in host_scenes or ():
                if _id_key(other) not in allowed_scenes and _is_conflicting_scene(scene, other):
                    conflicts.add(other.name)
        if conflicts:
            raise RuntimeError(
                '动作使用者由多个场景共用（%s，冲突场景：%s）；请切换到已配置的渲染场景执行倍帧'
                % (action.name, '、'.join(sorted(conflicts)))
            )


def _is_render_scene(scene):
    from ..core import characters

    return bool(scene.get('zzz_run') or characters.REGISTRY in scene)


def _scene_source_names(scene):
    names = set()
    raw = scene.get('zzz_source_scenes')
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                names.update(str(item) for item in parsed if item)
        except (ValueError, TypeError):
            pass
    for obj in getattr(scene, 'objects', ()) or ():
        src = obj.get('zzz_source_scene') if hasattr(obj, 'get') else None
        if isinstance(src, str) and src:
            names.add(src)
    return names


def _scene_checkpoints(scene):
    cps = set()
    cp = scene.get('zzz_checkpoint')
    if isinstance(cp, str) and cp:
        cps.add(cp)
    for obj in getattr(scene, 'objects', ()) or ():
        ocp = obj.get('zzz_checkpoint') if hasattr(obj, 'get') else None
        if isinstance(ocp, str) and ocp:
            cps.add(ocp)
    return cps


def _is_conflicting_scene(scene, other):
    """A configured render scene may share the rig only with its confirmed native source scene."""
    if not _is_render_scene(scene) or _is_render_scene(other) or other.get(BATCH):
        return True
    names = _scene_source_names(scene)
    if names:
        return getattr(other, 'name', '') not in names
    # 旧档只接受唯一匹配的原生场景，关联副本也会继承准备状态和回退点。
    other_cp = other.get('zzz_checkpoint')
    if not isinstance(other_cp, str) or not other_cp or other_cp not in _scene_checkpoints(scene):
        return True
    return any(_id_key(candidate) != _id_key(other) and not _is_render_scene(candidate)
               and candidate.get('zzz_checkpoint') == other_cp
               for candidate in getattr(getattr(bpy, 'data', None), 'scenes', ()))


_ACTION_PROPS = (ACTION_TOKEN, SCALED_FLAG, PIVOT_PROP, HARDCUT_PROP)
_SCENE_PROPS = (BATCH, RANGE_FLAG)


def _write_props(owner, keys, values):
    for key in keys:
        if key in values:
            owner[key] = values[key]
        elif key in owner:
            del owner[key]


def _batch_actions(scene, batch, *, allow_prune=False, source=None):
    rows = _scene_actions(scene, include_camera=True, source=source)
    by_token = {}
    for row in rows:
        token = row['action'].get(ACTION_TOKEN)
        if token:
            if token in by_token:
                raise RuntimeError('倍帧动作身份重复，请从可信工程恢复')
            by_token[token] = row

    entries = batch['actions']
    tokens = {row['token'] for row in entries}
    if len(tokens) != len(entries):
        raise RuntimeError('倍帧动作身份重复，请从可信工程恢复')
    missing = tokens - by_token.keys()
    if missing:
        for action in getattr(getattr(bpy, 'data', None), 'actions', ()) or ():
            token = action.get(ACTION_TOKEN)
            if token in missing:
                if token in by_token:
                    raise RuntimeError('倍帧动作身份重复，请从可信工程恢复')
                by_token[token] = {'action': action, 'has_nla': False, 'holders': []}
    if by_token.keys() - tokens:
        raise RuntimeError('检测到属于其他倍帧批次的动作，请先还原或重新导入该动作')

    kept_entries = []
    for entry in entries:
        row = by_token.get(entry['token'])
        if row is None:
            if not allow_prune:
                raise RuntimeError('倍帧批次成员已变化，请从可信工程恢复')
            continue
        action = row['action']
        if digest(_snapshot(action)) != entry['scaled']:
            raise RuntimeError(
                '倍帧动作「%s」在倍帧后被编辑过（或被叠导了新 VMD），请先「还原 30fps」或重新导入该动作后再倍帧'
                % getattr(action, 'name', '')
            )
        kept_entries.append(entry)
    if kept_entries:
        _preflight_motion(scene, [by_token[row['token']] for row in kept_entries], source=source)
    if allow_prune:
        batch['actions'] = kept_entries
    return [(by_token[row['token']]['action'], row['original']) for row in kept_entries]


def scale_scene_to_60fps(context, *, include_camera=True, pivot=None):
    """Convert all participating roles and the active lens as one scene batch."""
    clear_inspect_cache()
    scene = context.scene
    time = _motion_time(scene)
    physics = any(getattr(getattr(root, 'mmd_root', None), 'is_built', False) for root in _scene_roots(scene))
    scene_props = {key: scene[key] for key in _SCENE_PROPS if key in scene}
    previous = _decode_batch(scene[BATCH]) if scene.get(BATCH) else None
    pairs = []
    pruned = False
    if previous is not None:
        orig_count = len(previous['actions'])
        pairs = _batch_actions(scene, previous, allow_prune=True)
        pruned = len(previous['actions']) != orig_count
    elif scene.get(RANGE_FLAG):
        raise RuntimeError('旧版本的倍帧记录缺少批次清单，请使用旧版还原或打开原档')

    baseline = list(previous['time'] if previous is not None else time)
    items = _scene_actions(scene, include_camera)
    if pairs:
        items = [row for row in items if not row['action'].get(SCALED_FLAG) and not row['action'].get(ACTION_TOKEN)]
    if previous is not None:
        if items:
            # 已有倍帧批次时，新增动作必须仍处于标准 30fps 或既有 60fps 时基下
            if baseline[0] != 30 or not math.isclose(baseline[1], 1., abs_tol=1e-6):
                raise RuntimeError(
                    '既有倍帧批次基准不是标准 30fps（%s fps / fps_base=%.4g），无法继续增量倍帧'
                    % (baseline[0], float(baseline[1]))
                )
            if time[0] not in (30, 60) or not math.isclose(time[1], 1., abs_tol=1e-6):
                raise RuntimeError(
                    '增量倍帧只接受标准 30fps 或既有 60fps 时基（当前为 %s fps / fps_base=%.4g）；请先改回 30fps 或 60fps 后再倍帧'
                    % (time[0], float(time[1]))
                )
    if not pairs:
        preset_only = previous is None and baseline[0] == 60 and scene.get('zzz_render_preset') == 'DANCE_60FPS'
        if preset_only:
            baseline[0] = 30
        if baseline[0] != 30 or not math.isclose(baseline[1], 1., abs_tol=1e-6):
            raise RuntimeError(
                '只接受明确的标准 30fps 动作与时基（当前为 %s fps / fps_base=%.4g）；请先在输出属性设回 30fps 后再倍帧'
                % (baseline[0], float(baseline[1]))
            )
        if not items or any(row['action'].get(SCALED_FLAG) or row['action'].get(ACTION_TOKEN) for row in items):
            raise RuntimeError('找不到可倍帧的动作，或动作已属于另一个批次')

    origin = float(baseline[2] if pairs or pivot is None else pivot)
    if not math.isfinite(origin):
        raise ValueError('倍帧轴心无效')
    if items:
        _preflight_motion(scene, items)
    pending = [(row, _snapshot(row['action'])) for row in items]
    if pairs and items:
        new_end = _actions_max_frame([row['action'] for row in items], baseline[2])
        if len(time) > 6 and len(baseline) == 6:
            baseline.extend(baseline[2:4])
        baseline[3] = max(baseline[3], new_end)
        if len(baseline) > 6:
            baseline[7] = max(baseline[7], new_end)

    batch = {'time': baseline, 'actions': previous['actions'] if pairs else []}
    attempted = []
    hard_cuts = 0
    try:
        for row, original in pending:
            action = row['action']
            action_props = {key: action[key] for key in _ACTION_PROPS if key in action}
            attempted.append((action, original, action_props))
            _, count = _scale_blender_action(action, 2., pivot=origin, is_camera=row['is_camera'],
                                             camera_slots=row['camera_slots'] - row['role_slots'])
            hard_cuts += count
            token = uuid.uuid4().hex
            action[ACTION_TOKEN] = token
            batch['actions'].append({'token': token, 'original': original, 'scaled': digest(_snapshot(action))})

        end = estimate_scaled_frame_end(baseline[2], baseline[3], 2.)
        all_scaled_actions = [act for act, _ in pairs] + [row['action'] for row in items]
        if pairs:
            end = max(end, time[3])
            current, subframe = time[4:6]
        else:
            target_frame = origin + (baseline[4] + baseline[5] - origin) * 2
            current, subframe = math.floor(target_frame), target_frame % 1
        end = _actions_max_frame(all_scaled_actions, end)
        target_time = [60, 1., baseline[2], end, current, subframe]
        if len(time) > 6:
            cache_start, cache_end = baseline[6:] or baseline[2:4]
            target_time.extend(round(origin + (frame - origin) * 2) for frame in (cache_start, cache_end))
        need_time_fix = (time[0] != 60 or not math.isclose(time[1], 1., abs_tol=1e-6)
                         or time[2:] != target_time[2:])
        if not pairs or need_time_fix:
            _set_motion_time(scene, target_time)
        if not pairs or items or pruned:
            scene[BATCH] = _encode_batch(batch)
            if not pairs:
                scene[RANGE_FLAG] = True
    except Exception:
        for action, original, action_props in reversed(attempted):
            _write_snapshot(action, original)
            _write_props(action, _ACTION_PROPS, action_props)
        _set_motion_time(scene, time)
        _write_props(scene, _SCENE_PROPS, scene_props)
        raise

    if pairs and not items and not need_time_fix:
        return {'status': 'already_scaled_60fps', 'scaled_actions': 0, 'skipped_already_scaled': len(pairs),
                'hard_cuts_protected': 0, 'fps': 60, 'frame_end': int(scene.frame_end),
                'physics_rebuild_required': physics}
    result = {'status': 'scaled_to_60fps', 'scaled_actions': len(items), 'skipped_already_scaled': len(pairs),
              'hard_cuts_protected': hard_cuts, 'fps': int(scene.render.fps),
              'frame_end': int(scene.frame_end), 'physics_rebuild_required': physics}
    if pairs:
        result['timebase_repaired'] = bool(need_time_fix and not items)
    return result


def _source_motion_batch(scene):
    if not _is_render_scene(scene):
        return None, None
    actions = [row['action'] for row in _scene_actions(scene, include_camera=True)
               if row['action'].get(SCALED_FLAG) or row['action'].get(ACTION_TOKEN)]
    tokens = {action.get(ACTION_TOKEN) for action in actions}
    if not tokens or not all(tokens):
        return None, None

    matches = []
    for source in getattr(getattr(bpy, 'data', None), 'scenes', ()):
        if _id_key(source) == _id_key(scene) or _is_render_scene(source) or not source.get(BATCH):
            continue
        batch = _decode_batch(source[BATCH])
        if tokens <= {entry['token'] for entry in batch['actions']}:
            matches.append((source, batch))
    if len(matches) > 1:
        raise RuntimeError('已倍帧动作匹配多个源场景批次，请从可信工程恢复')
    return matches[0] if matches else (None, None)


def restore_scene_to_30fps(context, *, include_camera=True):
    """Restore the participants recorded at conversion, regardless of UI selection."""
    clear_inspect_cache()
    scene = context.scene
    source = None
    if scene.get(BATCH):
        batch = _decode_batch(scene[BATCH])
    else:
        source, batch = _source_motion_batch(scene)
        if batch is None:
            if scene.get(RANGE_FLAG):
                raise RuntimeError('旧版本的倍帧记录缺少批次清单，请使用旧版还原或打开原档')
            return {'status': 'no_motion_batch', 'restored_actions': 0, 'fps': scene.render.fps,
                    'frame_end': scene.frame_end}

    pairs = _batch_actions(scene, batch, allow_prune=True, source=source)
    scenes = (scene,) if source is None else (source, scene)
    scene_states = [(owner, _motion_time(owner), {key: owner[key] for key in _SCENE_PROPS if key in owner})
                    for owner in scenes]
    attempted = []
    try:
        for action, original in pairs:
            props = {key: action[key] for key in _ACTION_PROPS if key in action}
            attempted.append((action, _snapshot(action), props))
            _write_snapshot(action, original)
        for owner in scenes:
            _set_motion_time(owner, batch['time'])
        for action, _ in pairs:
            _write_props(action, _ACTION_PROPS, {})
        for owner in scenes:
            if BATCH in owner:
                del owner[BATCH]
            if RANGE_FLAG in owner:
                del owner[RANGE_FLAG]
    except Exception:
        for action, scaled, props in reversed(attempted):
            _write_snapshot(action, scaled)
            _write_props(action, _ACTION_PROPS, props)
        for owner, time, props in scene_states:
            _set_motion_time(owner, time)
            _write_props(owner, _SCENE_PROPS, props)
        raise

    for owner in scenes:
        if int(owner.render.fps) < 60 and owner.get('zzz_render_preset') == 'DANCE_60FPS':
            owner['zzz_render_preset'] = 'STILL_HD'
            if hasattr(owner, 'zzz_toon') and hasattr(owner.zzz_toon, 'render_preset'):
                ui_hooks.set_populating(True)
                try:
                    owner.zzz_toon.render_preset = 'STILL_HD'
                except Exception:
                    pass
                finally:
                    ui_hooks.set_populating(False)
    return {'status': 'restored_to_30fps', 'restored_actions': len(pairs),
            'fps': scene.render.fps, 'frame_end': scene.frame_end}


SPECIAL_DANCE_BONES = ('上半身1', '上半身2', 'グルーブ', '腰', '全ての親')
_POSE_BONE_PATH_RE = re.compile(r'pose\.bones\[(?:"((?:[^"\\]|\\.)+)"|\'((?:[^\'\\]|\\.)+)\')\]')


def _extract_pose_bone_name(data_path):
    if not data_path:
        return None
    m = _POSE_BONE_PATH_RE.search(data_path)
    if not m:
        return None
    raw = m.group(1) if m.group(1) is not None else m.group(2)
    return raw.replace('\\"', '"').replace("\\'", "'").replace('\\\\', '\\')


def inspect_special_dance_tracks(scene, roots=None):
    """只读诊断动作 FCurve 引用的特殊舞蹈骨骼缺失或上半身1/2 叠加风险。"""
    if roots is None:
        roots = _scene_roots(scene) or [None]
    return _special_track_warnings(_find_character_objects(scene, root)[0] for root in roots)


def _special_track_warnings(arm_groups):
    warnings = []
    seen = set()

    def _warn(msg):
        if msg not in seen:
            seen.add(msg)
            warnings.append(msg)

    for arms in arm_groups:
        for arm in arms:
            arm_name = getattr(arm, 'name', 'Armature')
            pose_bones = getattr(getattr(arm, 'pose', None), 'bones', None) or ()
            present = set()
            jp_by_name = {}
            for pb in pose_bones:
                pb_name = getattr(pb, 'name', '')
                if pb_name:
                    present.add(pb_name)
                name_j = getattr(getattr(pb, 'mmd_bone', None), 'name_j', '') or ''
                if name_j:
                    present.add(name_j)
                    jp_by_name[pb_name] = name_j
            ad = getattr(arm, 'animation_data', None)
            if ad is None:
                continue
            keyed_special = set()
            for act, _, _ in _iter_ad_actions(ad):
                for fc in action_fcurves(act):
                    bname = _extract_pose_bone_name(getattr(fc, 'data_path', ''))
                    if not bname:
                        continue
                    canonical = jp_by_name.get(bname, bname)
                    if canonical in SPECIAL_DANCE_BONES:
                        if bname not in present and canonical not in present:
                            _warn(f'{arm_name} 缺少动作引用的特殊舞蹈骨「{canonical}」')
                        elif getattr(fc, 'keyframe_points', ()):
                            keyed_special.add(canonical)
            if '上半身1' in keyed_special and '上半身2' in keyed_special:
                _warn(f'{arm_name} 同时包含「上半身1」与「上半身2」关键帧，可能存在叠加旋转风险')
    return warnings


def _collect_nla_holders(scene, *, include_camera=True):
    """收集场景中所有含非空 NLA 条带的 holder（去重）。"""
    holders = []
    seen = set()

    def _add(holder, kind):
        if holder is None:
            return
        ad = getattr(holder, 'animation_data', None)
        if ad is None:
            return
        tracks = [t for t in getattr(ad, 'nla_tracks', ()) or () if getattr(t, 'strips', ())]
        if not tracks:
            return
        key = _id_key(holder)
        if key in seen:
            return
        seen.add(key)
        holders.append((holder, kind, tracks))

    for root in _scene_roots(scene) or [None]:
        arms, meshes = _find_character_objects(scene, root)
        _add(root, 'root')
        for arm in arms:
            _add(arm, 'armature')
        for ob in meshes:
            _add(ob, 'mesh')
            data = getattr(ob, 'data', None)
            if data is not None:
                _add(getattr(data, 'shape_keys', None), 'shapekey')
                for mat in getattr(data, 'materials', ()) or ():
                    if mat is not None:
                        _add(mat, 'material')
                        if getattr(mat, 'use_nodes', False):
                            _add(getattr(mat, 'node_tree', None), 'material_tree')

    if include_camera:
        cameras = []
        if getattr(scene, 'camera', None) is not None:
            cameras.append(scene.camera)
        for ob in getattr(scene, 'objects', ()) or ():
            if any(_id_key(ob) == _id_key(cam) for cam in cameras):
                continue
            if getattr(ob, 'mmd_type', None) == 'CAMERA' or (
                    getattr(ob, 'type', None) == 'CAMERA'
                    and getattr(ob, 'parent', None) is not None
                    and getattr(ob.parent, 'mmd_type', None) == 'CAMERA'):
                cameras.append(ob)
        stack = list(cameras)
        visited = set()
        while stack:
            obj = stack.pop()
            if obj is None or getattr(obj, 'mmd_type', None) == 'ROOT' or getattr(obj, 'type', None) == 'ARMATURE':
                continue
            ptr = _id_key(obj)
            if ptr in visited:
                continue
            visited.add(ptr)
            _add(obj, 'camera')
            stack.append(getattr(obj, 'parent', None))
            for constraint in getattr(obj, 'constraints', ()) or ():
                stack.extend((getattr(constraint, 'target', None), getattr(constraint, 'pole_target', None)))
        for cam_ob in cameras:
            if getattr(cam_ob, 'data', None) is not None:
                _add(cam_ob.data, 'camera_data')

    return holders


def _is_lossless_single_strip(ad, tracks):
    """判定 holder 的 NLA 是否满足无损单条提升条件（不破坏原始关键帧）。"""
    if len(tracks) != 1 or getattr(ad, 'action', None) is not None:
        return False
    strips = list(getattr(tracks[0], 'strips', ()) or ())
    if len(strips) != 1:
        return False
    strip = strips[0]
    if getattr(strip, 'action', None) is None or getattr(strip, 'mute', False):
        return False
    scale = float(getattr(strip, 'scale', 1.0))
    repeat = float(getattr(strip, 'repeat', 1.0))
    use_reverse = bool(getattr(strip, 'use_reverse', False))
    f_start = float(getattr(strip, 'frame_start', 0.0))
    af_start = float(getattr(strip, 'action_frame_start', 0.0))
    f_end = getattr(strip, 'frame_end', None)
    af_end = getattr(strip, 'action_frame_end', None)
    if f_end is not None and af_end is not None and abs(float(f_end) - float(af_end)) >= 1e-6:
        return False
    return (
        abs(scale - 1.0) < 1e-6
        and abs(repeat - 1.0) < 1e-6
        and not use_reverse
        and abs(f_start - af_start) < 1e-6
    )


def _read_channel_value(holder, data_path, array_index):
    try:
        val = holder.path_resolve(data_path)
    except Exception:
        return None, False
    if isinstance(val, (int, float, bool)):
        return float(val), True
    try:
        return float(val[array_index]), False
    except Exception:
        return None, False


def merge_nla_to_actions(context, *, include_camera=True, backup_filepath=None):
    """将场景内含 NLA 条带的动画无损提升或采样烘焙为标准 Action，并保留合并前 .blend 回退点。"""
    scene = context.scene
    cache = _point_cache(scene)
    if cache is not None and getattr(cache, 'is_baked', False):
        raise RuntimeError('刚体缓存已烘焙，请先清理烘焙后再合并 NLA 条带')

    candidates = _collect_nla_holders(scene, include_camera=include_camera)
    if not candidates:
        return {'status': 'no_nla', 'merged_holders': 0, 'promoted': 0, 'baked': 0, 'backup_path': None}

    backup_path = None
    data_filepath = getattr(getattr(bpy, 'data', None), 'filepath', '') or ''
    if backup_filepath:
        backup_path = str(backup_filepath)
    elif data_filepath:
        stamp = time.strftime('%Y%m%d_%H%M%S')
        backup_path = str(Path(data_filepath).parent / f'ZZZ_NLA合并前_{stamp}.blend')
    if backup_path:
        bpy.ops.wm.save_as_mainfile(filepath=backup_path, copy=True)

    promoted = 0
    bake_items = []
    for holder, kind, tracks in candidates:
        ad = holder.animation_data
        if _is_lossless_single_strip(ad, tracks):
            strip = tracks[0].strips[0]
            ad.action = strip.action
            if hasattr(ad, 'action_slot') and getattr(strip, 'action_slot', None) is not None:
                try:
                    ad.action_slot = strip.action_slot
                except Exception:
                    pass
            for tr in list(tracks):
                ad.nla_tracks.remove(tr)
            promoted += 1
        else:
            strips = [s for t in tracks for s in t.strips if getattr(s, 'action', None) is not None]
            if not strips:
                continue
            s_min = min(float(getattr(s, 'frame_start', scene.frame_start)) for s in strips)
            s_max = max(float(getattr(s, 'frame_end', scene.frame_end)) for s in strips)
            f_start = int(math.floor(min(float(scene.frame_start), s_min)))
            f_end = int(math.ceil(max(float(scene.frame_end), s_max)))
            channels = {}
            for act, _, _ in _iter_ad_actions(ad):
                for fc in action_fcurves(act):
                    dp = getattr(fc, 'data_path', '')
                    idx = int(getattr(fc, 'array_index', 0))
                    if dp:
                        channels.setdefault((dp, idx), {'is_scalar': False, 'values': []})
            if not channels:
                continue
            bake_items.append((holder, kind, tracks, f_start, f_end, channels))

    baked = 0
    if bake_items:
        global_start = min(item[3] for item in bake_items)
        global_end = max(item[4] for item in bake_items)
        prev_frame = getattr(scene, 'frame_current', scene.frame_start)
        prev_subframe = getattr(scene, 'frame_subframe', 0.0)
        try:
            for frame in range(global_start, global_end + 1):
                if hasattr(scene, 'frame_set'):
                    scene.frame_set(frame)
                for holder, _, _, f_start, f_end, channels in bake_items:
                    if frame < f_start or frame > f_end:
                        continue
                    for (dp, idx), info in channels.items():
                        val, is_scalar = _read_channel_value(holder, dp, idx)
                        if val is None:
                            continue
                        info['is_scalar'] = is_scalar
                        info['values'].append((float(frame), val))
        finally:
            if hasattr(scene, 'frame_set'):
                scene.frame_set(prev_frame, subframe=prev_subframe)

        for holder, kind, tracks, f_start, f_end, channels in bake_items:
            valid_channels = [(k, info) for k, info in channels.items() if info['values']]
            if not valid_channels:
                continue
            ad = holder.animation_data
            holder_name = getattr(holder, 'name', kind)
            new_action = bpy.data.actions.new(f'ZZZ_NLA_{holder_name}')
            new_action['zzz_merged_from_nla'] = True
            for tr in list(tracks):
                ad.nla_tracks.remove(tr)
            ad.action = new_action
            if hasattr(holder, 'keyframe_insert'):
                for (dp, idx), info in valid_channels:
                    f0 = int(round(info['values'][0][0]))
                    try:
                        if info['is_scalar']:
                            holder.keyframe_insert(data_path=dp, frame=f0)
                        else:
                            holder.keyframe_insert(data_path=dp, index=idx, frame=f0)
                    except Exception:
                        continue
                fc_map = {}
                for fc in action_fcurves(new_action):
                    fc_map[(getattr(fc, 'data_path', ''), int(getattr(fc, 'array_index', 0)))] = fc
                for (dp, idx), info in valid_channels:
                    fc = fc_map.get((dp, 0 if info['is_scalar'] else idx)) or fc_map.get((dp, idx))
                    if fc is None:
                        continue
                    pts = info['values']
                    existing = len(fc.keyframe_points)
                    if len(pts) > existing:
                        fc.keyframe_points.add(len(pts) - existing)
                    flat = []
                    for f_val, y_val in pts:
                        flat.extend((f_val, y_val))
                    if hasattr(fc.keyframe_points, 'foreach_set'):
                        fc.keyframe_points.foreach_set('co', flat)
                    else:
                        for kp, (f_val, y_val) in zip(fc.keyframe_points, pts):
                            kp.co[0], kp.co[1] = f_val, y_val
                    for kp in fc.keyframe_points:
                        kp.interpolation = 'LINEAR'
                    fc.update()
            baked += 1

    clear_inspect_cache()
    return {
        'status': 'merged',
        'merged_holders': promoted + baked,
        'promoted': promoted,
        'baked': baked,
        'backup_path': backup_path,
    }


def inspect_motion_status(context, *, include_camera=True):
    scene = context.scene
    cache = getattr(getattr(scene, 'rigidbody_world', None), 'point_cache', None)
    physics_baked = bool(cache is not None and cache.is_baked)
    has_batch = bool(scene.get(BATCH))
    fps = int(scene.render.fps)
    fps_base = float(getattr(scene.render, 'fps_base', 1.0))
    frame_start = int(scene.frame_start)
    frame_end = int(scene.frame_end)
    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    actions_data = getattr(getattr(bpy, 'data', None), 'actions', None)
    n_actions = len(actions_data) if actions_data is not None else -1
    cam = getattr(scene, 'camera', None)
    cam_ptr = (cam.as_pointer() if hasattr(cam, 'as_pointer') else id(cam)) if cam is not None else 0
    sig = (
        scene_ptr, bool(include_camera), len(scene.objects), n_actions, cam_ptr,
        fps, round(fps_base, 6), frame_start, frame_end, has_batch, physics_baked,
        scene.get('zzz_render_preset', ''),
    )
    now = time.monotonic()
    cached = _INSPECT_CACHE.get(scene_ptr)
    playing = getattr(getattr(context, 'screen', None), 'is_animation_playing', False)
    if cached is not None and cached[0] == sig and (playing or now - cached[1] < _INSPECT_TTL):
        return dict(cached[2])

    roots = _scene_roots(scene)
    children = indexed_children() if roots else None
    roles = [(root, _find_character_objects(scene, root, children)) for root in roots or [None]]
    items = _scene_actions(scene, include_camera, roles=roles)
    scaled = sum(1 for it in items if it['action'].get(SCALED_FLAG))
    camera_actions = sum(1 for it in items if it['is_camera'])
    role_actions = len(items) - camera_actions
    has_nla = any(it['has_nla'] for it in items)
    physics_built = any(getattr(getattr(root, 'mmd_root', None), 'is_built', False) for root in roots)
    preset_only = fps == 60 and scene.get('zzz_render_preset') == 'DANCE_60FPS'
    if has_batch:
        timebase_mismatch = (fps != 60) or not math.isclose(fps_base, 1.0, abs_tol=1e-6)
    else:
        timebase_mismatch = not (fps == 30 or preset_only) or not math.isclose(fps_base, 1.0, abs_tol=1e-6)
    result = {
        'fps': fps,
        'frame_start': frame_start,
        'frame_end': frame_end,
        'total_actions': len(items),
        'scaled_actions': scaled,
        'unscaled_actions': len(items) - scaled,
        'role_count': len(roots),
        'role_actions': role_actions,
        'camera_actions': camera_actions,
        'has_nla': has_nla,
        'physics_baked': physics_baked,
        'physics_built': physics_built,
        'has_batch': has_batch,
        'timebase_mismatch': timebase_mismatch,
        'special_bone_warnings': _special_track_warnings(parts[0] for root, parts in roles if root is not None),
    }
    _INSPECT_CACHE[scene_ptr] = (sig, time.monotonic(), result)
    return dict(result)
