# SPDX-License-Identifier: GPL-3.0-or-later
"""MMD 30fps -> 60fps 安全动作倍帧缩放（含镜头硬切保护与 30fps 一键还原）。"""
import base64
import json
import math
import time
import uuid
import zlib
import bpy
from ..core.queries import action_fcurves
from ..core.hashing import digest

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


def clear_inspect_cache():
    _INSPECT_CACHE.clear()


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
        for pos in range(len(ordered) - 1):
            orig_idx, curr = ordered[pos]
            _, nxt = ordered[pos + 1]
            dx = float(nxt['co'][0]) - float(curr['co'][0])
            dy = abs(float(nxt['co'][1]) - float(curr['co'][1]))
            if 0.0 < dx <= hard_cut_threshold and dy > 1e-4 and curr.get('interpolation') != 'CONSTANT':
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
        yield ad.action
    for track in getattr(ad, 'nla_tracks', ()):
        for strip in getattr(track, 'strips', ()):
            if getattr(strip, 'action', None) is not None:
                yield strip.action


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


def _iter_descendants(obj, *, skip_physics_helpers=False):
    stack = list(getattr(obj, 'children', ()))
    seen = set()
    while stack:
        cur = stack.pop()
        if skip_physics_helpers and getattr(cur, 'mmd_type', None) in _PHYSICS_HELPER_TYPES:
            continue
        ptr = id(cur)
        if ptr in seen:
            continue
        seen.add(ptr)
        yield cur
        stack.extend(getattr(cur, 'children', ()))


def _find_character_objects(scene, root):
    if root is not None:
        rig_owner = _root_owner(root)
        descendants = list(_iter_descendants(root, skip_physics_helpers=True))
        arms = [c for c in root.children if c.type == 'ARMATURE']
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


def collect_mmd_actions(scene, root=None, *, include_camera=False):
    """Collect deduplicated actions for armature, mesh ShapeKeys, root/materials, and optional camera."""
    actions = {}  # ptr -> {'action': Action, 'is_camera': bool, 'kind': str}

    def collect(holder, kind, is_camera=False):
        ad = getattr(holder, 'animation_data', None)
        if ad is None:
            return
        nla_ids = {strip.action.as_pointer() for track in ad.nla_tracks for strip in track.strips
                   if getattr(strip, 'action', None) is not None}
        for act in _iter_ad_actions(ad):
            ptr = act.as_pointer()
            row = actions.setdefault(ptr, {'action': act, 'kind': kind, 'is_camera': False,
                                           'has_nla': False, 'holders': []})
            row['is_camera'] |= is_camera
            row['has_nla'] |= ptr in nla_ids
            if not any(old is holder for old in row['holders']):
                row['holders'].append(holder)

    arms, meshes = _find_character_objects(scene, root)
    collect(root, 'root')
    for arm in arms:
        collect(arm, 'armature')
    for ob in meshes:
        collect(ob, 'mesh')
        collect(ob.data.shape_keys, 'shapekey')
        for mat in ob.data.materials:
            if mat is not None:
                collect(mat, 'material')
                if mat.use_nodes:
                    collect(mat.node_tree, 'material_tree')

    if include_camera:
        cameras = []
        if scene.camera is not None:
            cameras.append(scene.camera)
        for ob in scene.objects:
            if ob in cameras:
                continue
            if getattr(ob, 'mmd_type', None) == 'CAMERA' or (
                    ob.type == 'CAMERA' and ob.parent is not None and getattr(ob.parent, 'mmd_type', None) == 'CAMERA'):
                cameras.append(ob)
        for cam_ob in cameras:
            cur = cam_ob
            while cur is not None and getattr(cur, 'mmd_type', None) != 'ROOT' and cur.type != 'ARMATURE':
                collect(cur, 'camera', is_camera=True)
                cur = cur.parent
            if getattr(cam_ob, 'data', None) is not None:
                collect(cam_ob.data, 'camera_data', is_camera=True)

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


def _scene_actions(scene, include_camera):
    actions = {}
    for index, root in enumerate(_scene_roots(scene) or [None]):
        for row in collect_mmd_actions(scene, root, include_camera=include_camera and index == 0):
            key = row['action'].as_pointer()
            if key not in actions:
                actions[key] = row
            else:
                current = actions[key]
                current['is_camera'] |= row['is_camera']
                current['has_nla'] |= row['has_nla']
                current['holders'].extend(row['holders'])
    return list(actions.values())


def _scale_blender_action(act, factor, *, pivot=1.0, is_camera=False):
    backup_map = {}
    if not is_camera and HARDCUT_PROP not in act:
        backup_map = {}
    else:
        try:
            backup_map = json.loads(act.get(HARDCUT_PROP, '{}'))
        except Exception:
            backup_map = {}

    fcurves = action_fcurves(act)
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
            pts, factor, pivot=pivot, protect_hard_cuts=(is_camera and factor > 1.0))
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


def _motion_time(scene):
    return [scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end,
            getattr(scene, 'frame_current', scene.frame_start), getattr(scene, 'frame_subframe', 0.)]


def _set_motion_time(scene, state):
    fps, base, start, end, current, subframe = state
    scene.render.fps, scene.render.fps_base = fps, base
    if start > scene.frame_end:
        scene.frame_end = end
    scene.frame_start, scene.frame_end = start, end
    if hasattr(scene, 'frame_set'):
        scene.frame_set(current, subframe=subframe)
    cache = getattr(getattr(scene, 'rigidbody_world', None), 'point_cache', None)
    if cache is not None:
        cache.frame_start, cache.frame_end = start, end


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


def _preflight_motion(scene, items):
    if any(row['has_nla'] for row in items):
        raise RuntimeError('当前倍帧尚未支持 NLA 条带，请导入 VMD 时取消勾选 Use NLA，本次操作未写入')
    cache = getattr(getattr(scene, 'rigidbody_world', None), 'point_cache', None)
    if cache is not None and cache.is_baked:
        raise RuntimeError('刚体缓存已烘焙，请先在 MMD Tools 清理物理/烘焙，再转换动作时基')
    for row in items:
        if any(getattr(curve, 'sampled_points', ()) or getattr(curve, 'modifiers', ())
               for curve in action_fcurves(row['action'])):
            raise RuntimeError('当前倍帧仅支持未添加曲线修改器的原始关键帧：' + getattr(row['action'], 'name', ''))
        if hasattr(getattr(bpy, 'data', None), 'user_map'):
            action = row['action']
            users = bpy.data.user_map(subset={action}).get(action, set())
            holders = {holder for holder in row['holders']}
            holders.update(holder.id_data for holder in tuple(holders) if hasattr(holder, 'id_data'))
            if users - holders:
                raise RuntimeError('动作被操作范围以外的数据共用：' + action.name)
            conflicts = []
            for holder in holders:
                if hasattr(holder, 'users_scene'):
                    for other in holder.users_scene:
                        if other != scene and _is_conflicting_scene(scene, other):
                            if other.name not in conflicts:
                                conflicts.append(other.name)
            if conflicts:
                raise RuntimeError(
                    '动作使用者由多个场景共用（%s，冲突场景：%s）；请切换到已配置的渲染场景执行倍帧'
                    % (action.name, '、'.join(conflicts))
                )


def _is_conflicting_scene(scene, other):
    """Allow the unconfigured native source scene that still links the same MMD rig
    when scaling inside a ZZZ-configured render scene; reject sharing with another
    configured render scene or when the current scene itself is unconfigured."""
    from ..core import characters

    current_is_render = bool(scene.get('zzz_run') or characters.REGISTRY in scene)
    other_is_render = bool(other.get('zzz_run') or characters.REGISTRY in other or other.get(BATCH))
    if current_is_render and not other_is_render:
        return False
    return True


def _forget(action):
    for key in (ACTION_TOKEN, SCALED_FLAG, PIVOT_PROP, HARDCUT_PROP):
        if key in action:
            del action[key]


def _batch_actions(scene, batch, *, allow_prune=False):
    rows = _scene_actions(scene, include_camera=True)
    by_token = {}
    for row in rows:
        token = row['action'].get(ACTION_TOKEN)
        if token:
            if token in by_token:
                raise RuntimeError('倍帧动作身份重复，请从可信工程恢复')
            by_token[token] = row
    entries = batch['actions']
    kept_entries = []
    for row in entries:
        if row['token'] in by_token:
            kept_entries.append(row)
        elif not allow_prune:
            raise RuntimeError('倍帧批次成员已变化，请从可信工程恢复')
    extra_tokens = set(by_token) - {row['token'] for row in kept_entries}
    if extra_tokens:
        raise RuntimeError('检测到属于其他倍帧批次的动作，请先还原或重新导入该动作')
    for row in kept_entries:
        act = by_token[row['token']]['action']
        if digest(_snapshot(act)) != row['scaled']:
            raise RuntimeError(
                '倍帧动作「%s」在倍帧后被编辑过（或被叠导了新 VMD），请先「还原 30fps」或重新导入该动作后再倍帧'
                % getattr(act, 'name', '')
            )
    if allow_prune and len(kept_entries) != len(entries):
        batch['actions'] = kept_entries
    active_rows = [by_token[row['token']] for row in kept_entries]
    if active_rows:
        _preflight_motion(scene, active_rows)
    return [(by_token[row['token']]['action'], row['original']) for row in kept_entries]


def scale_scene_to_60fps(context, *, include_camera=True, pivot=None):
    """Convert all participating roles and the active lens as one scene batch."""
    clear_inspect_cache()
    scene = context.scene
    time = _motion_time(scene)
    physics = any(getattr(getattr(root, 'mmd_root', None), 'is_built', False) for root in _scene_roots(scene))
    if scene.get(BATCH):
        batch = _decode_batch(scene[BATCH])
        orig_count = len(batch['actions'])
        pairs = _batch_actions(scene, batch, allow_prune=True)
        pruned = len(batch['actions']) != orig_count
        # All previously scaled actions were removed/replaced: drop stale batch and fall through to fresh 30->60 scale.
        if not pairs:
            del scene[BATCH]
            if RANGE_FLAG in scene:
                del scene[RANGE_FLAG]
            if int(time[0]) == 60:
                scene.render.fps = int(batch['time'][0])
                scene.render.fps_base = float(batch['time'][1])
                time = _motion_time(scene)
        else:
            all_rows = _scene_actions(scene, include_camera)
            new_rows = [row for row in all_rows
                        if not row['action'].get(SCALED_FLAG) and not row['action'].get(ACTION_TOKEN)]
            origin = float(batch['time'][2] if pivot is None else pivot)
            if not math.isfinite(origin):
                raise ValueError('倍帧轴心无效')
            if new_rows:
                _preflight_motion(scene, new_rows)
            pending = [(row, _snapshot(row['action'])) for row in new_rows]
            attempted = []
            hard_cuts = 0
            try:
                for row, original in pending:
                    action = row['action']
                    attempted.append((action, original))
                    _, count = _scale_blender_action(action, 2., pivot=origin, is_camera=row['is_camera'])
                    hard_cuts += count
                    token = uuid.uuid4().hex
                    action[ACTION_TOKEN] = token
                    batch['actions'].append({'token': token, 'original': original, 'scaled': digest(_snapshot(action))})
                all_scaled_actions = [act for act, _ in pairs] + [row['action'] for row in new_rows]
                base_end = estimate_scaled_frame_end(batch['time'][2], batch['time'][3], 2.)
                target_end = _actions_max_frame(all_scaled_actions, max(int(time[3]), base_end))
                need_time_fix = (
                    int(time[0]) != 60
                    or not math.isclose(time[1], 1., abs_tol=1e-6)
                    or int(time[3]) != int(target_end)
                )
                if need_time_fix:
                    _set_motion_time(scene, [60, 1., int(time[2]), int(target_end), int(time[4]), float(time[5])])
                if new_rows or pruned:
                    scene[BATCH] = _encode_batch(batch)
            except Exception:
                for action, original in reversed(attempted):
                    _write_snapshot(action, original)
                    _forget(action)
                _set_motion_time(scene, time)
                raise
            if not new_rows and not need_time_fix:
                return {'status': 'already_scaled_60fps', 'scaled_actions': 0, 'skipped_already_scaled': len(pairs),
                        'hard_cuts_protected': 0, 'fps': 60, 'frame_end': int(scene.frame_end),
                        'physics_rebuild_required': physics}
            return {'status': 'scaled_to_60fps', 'scaled_actions': len(new_rows), 'skipped_already_scaled': len(pairs),
                    'hard_cuts_protected': hard_cuts, 'fps': int(scene.render.fps),
                    'frame_end': int(scene.frame_end), 'physics_rebuild_required': physics,
                    'timebase_repaired': bool(need_time_fix and not new_rows)}
    if scene.get(RANGE_FLAG):
        raise RuntimeError('旧版本的倍帧记录缺少批次清单，请使用旧版还原或打开原档')
    preset_only = time[0] == 60 and scene.get('zzz_render_preset') == 'DANCE_60FPS'
    if not (time[0] == 30 or preset_only) or not math.isclose(time[1], 1., abs_tol=1e-6):
        raise RuntimeError(
            '只接受明确的标准 30fps 动作与时基（当前为 %s fps / fps_base=%.4g）；请先在输出属性设回 30fps 后再倍帧'
            % (time[0], float(time[1]))
        )
    items = _scene_actions(scene, include_camera)
    if not items or any(row['action'].get(SCALED_FLAG) or row['action'].get(ACTION_TOKEN) for row in items):
        raise RuntimeError('找不到可倍帧的动作，或动作已属于另一个批次')
    _preflight_motion(scene, items)
    origin = float(time[2] if pivot is None else pivot)
    if not math.isfinite(origin):
        raise ValueError('倍帧轴心无效')
    pending = [(row, _snapshot(row['action'])) for row in items]
    end = estimate_scaled_frame_end(time[2], time[3], 2.)
    target_frame = origin + (time[4] + time[5] - origin) * 2
    batch = {'time': [30 if preset_only else time[0], *time[1:]], 'actions': []}
    attempted = []
    hard_cuts = 0
    try:
        for row, original in pending:
            action = row['action']
            attempted.append((action, original))
            _, count = _scale_blender_action(action, 2., pivot=origin, is_camera=row['is_camera'])
            hard_cuts += count
            token = uuid.uuid4().hex
            action[ACTION_TOKEN] = token
            batch['actions'].append({'token': token, 'original': original, 'scaled': digest(_snapshot(action))})
        end = _actions_max_frame([row['action'] for row in items], end)
        _set_motion_time(scene, [60, 1., time[2], end, math.floor(target_frame), target_frame % 1])
        scene[BATCH] = _encode_batch(batch)
        scene[RANGE_FLAG] = True
    except Exception:
        for action, original in reversed(attempted):
            _write_snapshot(action, original)
            _forget(action)
        for key in (BATCH, RANGE_FLAG):
            if key in scene:
                del scene[key]
        _set_motion_time(scene, time)
        raise
    return {'status': 'scaled_to_60fps', 'scaled_actions': len(items), 'skipped_already_scaled': 0,
            'hard_cuts_protected': hard_cuts, 'fps': 60, 'frame_end': end, 'physics_rebuild_required': physics}


def restore_scene_to_30fps(context, *, include_camera=True):
    """Restore the participants recorded at conversion, regardless of UI selection."""
    clear_inspect_cache()
    scene = context.scene
    if not scene.get(BATCH):
        if scene.get(RANGE_FLAG):
            raise RuntimeError('旧版本的倍帧记录缺少批次清单，请使用旧版还原或打开原档')
        return {'status': 'no_motion_batch', 'restored_actions': 0, 'fps': scene.render.fps,
                'frame_end': scene.frame_end}
    batch = _decode_batch(scene[BATCH])
    pairs = _batch_actions(scene, batch, allow_prune=True)
    time = _motion_time(scene)
    attempted = []
    try:
        for action, original in pairs:
            attempted.append((action, _snapshot(action)))
            _write_snapshot(action, original)
        _set_motion_time(scene, batch['time'])
    except Exception:
        for action, scaled in reversed(attempted):
            _write_snapshot(action, scaled)
        _set_motion_time(scene, time)
        raise
    for action, _ in pairs:
        _forget(action)
    del scene[BATCH], scene[RANGE_FLAG]
    if int(scene.render.fps) < 60 and scene.get('zzz_render_preset') == 'DANCE_60FPS':
        scene['zzz_render_preset'] = 'STILL_HD'
        if hasattr(scene, 'zzz_toon') and hasattr(scene.zzz_toon, 'render_preset'):
            try:
                scene.zzz_toon.render_preset = 'STILL_HD'
            except Exception:
                pass
    return {'status': 'restored_to_30fps', 'restored_actions': len(pairs),
            'fps': scene.render.fps, 'frame_end': scene.frame_end}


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
    if cached is not None and cached[0] == sig and (now - cached[1]) < _INSPECT_TTL:
        return dict(cached[2])

    roots = _scene_roots(scene)
    items = _scene_actions(scene, include_camera)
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
    }
    _INSPECT_CACHE[scene_ptr] = (sig, now, result)
    return dict(result)
