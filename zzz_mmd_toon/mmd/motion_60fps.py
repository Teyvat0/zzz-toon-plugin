# SPDX-License-Identifier: GPL-3.0-or-later
"""MMD 30fps -> 60fps safe motion scaling with camera hard-cut preservation and 30fps restore."""
import json
import bpy
from ..core.queries import action_fcurves

SCALED_FLAG = 'zzz_scaled_60fps'
PIVOT_PROP = 'zzz_scale_pivot'
HARDCUT_PROP = 'zzz_hardcut_backup'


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


def _find_character_objects(scene, root):
    if root is not None:
        rig_owner = root.get('zzz_owner')
        arm = next((c for c in root.children if c.type == 'ARMATURE'), None)
        meshes = [c for c in (arm.children if arm else ()) if c.type == 'MESH']
        if rig_owner:
            for ob in scene.objects:
                if ob.get('zzz_owner') == rig_owner and ob.type == 'MESH' and ob not in meshes:
                    meshes.append(ob)
        return arm, meshes
    arm = next((o for o in scene.objects if o.type == 'ARMATURE'), None)
    meshes = [o for o in scene.objects if o.type == 'MESH' and (arm is None or o.parent == arm)]
    return arm, meshes


def collect_mmd_actions(scene, root=None, *, include_camera=False):
    """Collect deduplicated actions for armature, mesh ShapeKeys, root/materials, and optional camera."""
    actions = {}  # ptr -> {'action': Action, 'is_camera': bool, 'kind': str}

    def add(act, kind, is_camera=False):
        if act is None:
            return
        ptr = act.as_pointer()
        if ptr not in actions:
            actions[ptr] = {'action': act, 'kind': kind, 'is_camera': is_camera}
        elif is_camera:
            actions[ptr]['is_camera'] = True

    arm, meshes = _find_character_objects(scene, root)
    if root is not None:
        for act in _iter_ad_actions(getattr(root, 'animation_data', None)):
            add(act, 'root')
    if arm is not None:
        for act in _iter_ad_actions(getattr(arm, 'animation_data', None)):
            add(act, 'armature')
    for me_ob in meshes:
        for act in _iter_ad_actions(getattr(me_ob, 'animation_data', None)):
            add(act, 'mesh')
        keys = getattr(getattr(me_ob, 'data', None), 'shape_keys', None)
        if keys is not None:
            for act in _iter_ad_actions(getattr(keys, 'animation_data', None)):
                add(act, 'shapekey')
        for mat in getattr(getattr(me_ob, 'data', None), 'materials', ()):
            if mat is None:
                continue
            for act in _iter_ad_actions(getattr(mat, 'animation_data', None)):
                add(act, 'material')
            if mat.use_nodes and mat.node_tree is not None:
                for act in _iter_ad_actions(getattr(mat.node_tree, 'animation_data', None)):
                    add(act, 'material')

    if include_camera:
        cams = []
        if scene.camera is not None:
            cams.append(scene.camera)
        for ob in scene.objects:
            if ob.type == 'CAMERA' and ob not in cams:
                cams.append(ob)
        for cam in cams:
            cur = cam
            while cur is not None:
                if getattr(cur, 'mmd_type', None) == 'ROOT' or cur.type == 'ARMATURE':
                    break
                for act in _iter_ad_actions(getattr(cur, 'animation_data', None)):
                    add(act, 'camera', is_camera=True)
                cur = cur.parent
            for act in _iter_ad_actions(getattr(getattr(cam, 'data', None), 'animation_data', None)):
                add(act, 'camera_data', is_camera=True)

    return list(actions.values())


def _selected_root(context):
    obj = getattr(context, 'active_object', None)
    cur = obj
    while cur is not None:
        if getattr(cur, 'mmd_type', None) == 'ROOT':
            return cur
        cur = cur.parent
    scene = context.scene
    for o in scene.objects:
        if getattr(o, 'mmd_type', None) == 'ROOT':
            return o
    return None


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
            if kp.handle_left_type != lt:
                kp.handle_left_type = lt
            if kp.handle_right_type != rt:
                kp.handle_right_type = rt
            kp.handle_left[0] = sp['handle_left'][0]
            kp.handle_right[0] = sp['handle_right'][0]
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


RANGE_FLAG = 'zzz_range_scaled'   # 场景帧范围已由本工具倍帧的标记（帧率由渲染预设改为 60 时不会误判）


def scale_scene_to_60fps(context, *, include_camera=True, pivot=None):
    """Safely double all unscaled MMD actions (30->60fps) and set scene/physics range to 60fps.

    pivot=None 时以场景 frame_start 为不动点，关键帧与帧范围保持同一中心（起始帧不是 1 也不会错位）。
    """
    scene = context.scene
    root = _selected_root(context)
    pivot = float(scene.frame_start) if pivot is None else float(pivot)
    items = collect_mmd_actions(scene, root, include_camera=include_camera)
    to_scale = [item for item in items if not item['action'].get(SCALED_FLAG)]
    already_scaled = len(items) - len(to_scale)

    scaled_count = 0
    hardcut_count = 0
    for item in to_scale:
        _, hc = _scale_blender_action(item['action'], 2.0, pivot=pivot, is_camera=item['is_camera'])
        scaled_count += 1
        hardcut_count += hc

    prev_fps = int(scene.render.fps)
    fps_changed = False
    range_pending = not scene.get(RANGE_FLAG)
    if range_pending and (to_scale or prev_fps != 60):
        # 帧范围只随“首次倍帧”乘 2，与当前帧率是否已被渲染预设改成 60 无关。
        scene['zzz_prev_fps'] = prev_fps
        scene['zzz_prev_frame_end'] = int(scene.frame_end)
        scene[RANGE_FLAG] = True
        scene.render.fps = 60
        scene.render.fps_base = 1.0
        scene.frame_end = estimate_scaled_frame_end(scene.frame_start, scene.frame_end, 2.0)
        fps_changed = True
    elif prev_fps != 60:
        scene.render.fps = 60
        scene.render.fps_base = 1.0
        fps_changed = True

    rbw = getattr(scene, 'rigidbody_world', None)
    if rbw is not None and getattr(rbw, 'point_cache', None) is not None:
        rbw.point_cache.frame_start = int(scene.frame_start)
        rbw.point_cache.frame_end = int(scene.frame_end)

    physics_built = bool(root is not None and getattr(getattr(root, 'mmd_root', None), 'is_built', False))
    return {
        'status': 'already_scaled_60fps' if (items and not to_scale and not fps_changed) else 'scaled_to_60fps',
        'scaled_actions': scaled_count,
        'skipped_already_scaled': already_scaled,
        'hard_cuts_protected': hardcut_count,
        'fps': int(scene.render.fps),
        'frame_end': int(scene.frame_end),
        'physics_rebuild_required': physics_built,
    }


def restore_scene_to_30fps(context, *, include_camera=True):
    """Restore actions scaled by this tool back to 30fps (x0.5) and restore scene fps/range."""
    scene = context.scene
    root = _selected_root(context)
    items = collect_mmd_actions(scene, root, include_camera=include_camera)
    to_restore = [item for item in items if item['action'].get(SCALED_FLAG)]

    restored_count = 0
    for item in to_restore:
        pivot = float(item['action'].get(PIVOT_PROP, 1.0))
        _scale_blender_action(item['action'], 0.5, pivot=pivot, is_camera=item['is_camera'])
        restored_count += 1

    prev_fps = int(scene.get('zzz_prev_fps', 30))
    scene.render.fps = 30 if prev_fps == 60 else prev_fps
    scene.render.fps_base = 1.0
    if 'zzz_prev_frame_end' in scene:
        scene.frame_end = int(scene['zzz_prev_frame_end'])
        del scene['zzz_prev_frame_end']
    elif restored_count > 0 and scene.get(RANGE_FLAG):
        scene.frame_end = estimate_scaled_frame_end(scene.frame_start, scene.frame_end, 0.5)
    # 当前场景从未由本工具倍帧过范围（例如只点过 60fps 预设）时，绝不凭空把结束帧砍半。
    for key in ('zzz_prev_fps', RANGE_FLAG):
        if key in scene:
            del scene[key]

    rbw = getattr(scene, 'rigidbody_world', None)
    if rbw is not None and getattr(rbw, 'point_cache', None) is not None:
        rbw.point_cache.frame_start = int(scene.frame_start)
        rbw.point_cache.frame_end = int(scene.frame_end)

    return {
        'status': 'restored_to_30fps',
        'restored_actions': restored_count,
        'fps': int(scene.render.fps),
        'frame_end': int(scene.frame_end),
    }


def inspect_motion_status(context, *, include_camera=True):
    scene = context.scene
    root = _selected_root(context)
    items = collect_mmd_actions(scene, root, include_camera=include_camera)
    scaled = sum(1 for it in items if it['action'].get(SCALED_FLAG))
    physics_built = bool(root is not None and getattr(getattr(root, 'mmd_root', None), 'is_built', False))
    return {
        'fps': int(scene.render.fps),
        'frame_start': int(scene.frame_start),
        'frame_end': int(scene.frame_end),
        'total_actions': len(items),
        'scaled_actions': scaled,
        'unscaled_actions': len(items) - scaled,
        'physics_built': physics_built,
    }
