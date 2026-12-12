# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera-space crops and image statistics for fixed-framing comparisons."""
import json
from pathlib import Path

import bpy
import numpy as np

from .look_profiles import owned_meshes
from ..core.queries import scene_compositor_tree


def node_count(scene):
    seen = set()

    def count(tree):
        if not tree or tree.as_pointer() in seen:
            return 0
        seen.add(tree.as_pointer())
        return len(tree.nodes) + sum(count(getattr(node, 'node_tree', None)) for node in tree.nodes)

    total = count(scene_compositor_tree(scene))
    for obj in owned_meshes(scene):
        total += sum(count(mat.node_tree) for mat in obj.data.materials if mat)
        total += sum(count(mod.node_group) for mod in obj.modifiers if mod.type == 'NODES')
    return total


def projected_regions(scene, camera, depsgraph):
    """Bounds of evaluated slots, in bottom-origin normalized image coordinates."""
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    groups = {'hair': [], 'eyes': [], 'face': [], 'outline': []}
    roles = {'hair': 'hair', 'face': 'face', 'eye': 'eyes', 'eyebrow': 'eyes',
             'eye_highlight': 'eyes', 'eye_shadow': 'eyes', 'eye_shadow_texture': 'eyes'}
    for obj in owned_meshes(scene):
        if obj.hide_render:
            continue
        role = next((m.get('preview_role') for m in obj.data.materials if m and m.get('preview_role')), '')
        ev = obj.evaluated_get(depsgraph)
        points = [world_to_camera_view(scene, camera, ev.matrix_world @ Vector(corner))
                  for corner in ev.bound_box]
        points = [(p.x, p.y) for p in points if p.z > 0.]
        if role in roles:
            groups[roles[role]].extend(points)
        if obj.get('zzz_outline'):
            groups['outline'].extend(points)
    return {role: [min(a for a, _ in p), min(b for _, b in p),
                   max(a for a, _ in p), max(b for _, b in p)]
            for role, p in groups.items() if p}


def _pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size[:2]
        values = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(values)
        return values.reshape(height, width, 4)
    finally:
        bpy.data.images.remove(image)


def _save(pixels, path):
    height, width = pixels.shape[:2]
    image = bpy.data.images.new('ZZZ Camera Crop', width, height, alpha=True)
    try:
        image.pixels.foreach_set(np.ascontiguousarray(pixels).ravel())
        image.filepath_raw, image.file_format = str(path), 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)


def _outline_runs(luma, alpha):
    opaque = alpha > .9
    dark = luma < .06
    measures = []
    # Admit dark runs adjacent to both canvas and a brighter opaque interior.
    rows = ((dark, opaque, luma), (dark.T, opaque.T, luma.T))
    for mask, solid, value in rows:
        for d, a, v in zip(mask, solid, value):
            transitions = np.flatnonzero(np.diff(np.r_[False, d & a, False]))
            for first, last in zip(transitions[::2], transitions[1::2]):
                if first == 0 or last == len(d) or last - first > 24:
                    continue
                if (not a[first - 1] and a[last] and v[last] > .12) or (
                        not a[last] and a[first - 1] and v[first - 1] > .12):
                    measures.append(last - first)
    return float(np.median(measures)) if measures else None


def inspect(path, regions=None, baseline=None):
    """Save crops plus a pair image and measure brightness proxies on matching bounds."""
    image = _pixels(path)
    height, width = image.shape[:2]
    out = {}
    for role, bounds in (regions or {}).items():
        limits = np.clip(bounds, 0, 1)
        x0, y0, x1, y1 = (limits * (width, height, width, height)).astype(int)
        if x1 <= x0 or y1 <= y0:
            continue
        crop = image[y0:y1, x0:x1]
        _save(crop, Path(path).with_name(Path(path).stem + '-' + role + '.png'))
        lum = crop[:, :, :3] @ np.array((.2126, .7152, .0722))
        alpha = crop[:, :, 3]
        visible = alpha > .9
        if not visible.any():
            continue
        values = lum[visible]
        row = {'visible_pixels': int(len(values))}
        if role == 'hair':
            row['bright_fraction'] = float((values >= .65).mean())
        elif role == 'face':
            row['dark_fraction'] = float((values <= .32).mean())
        elif role == 'eyes':
            chroma = np.ptp(crop[:, :, :3], axis=2)
            white = visible & (lum >= .55) & (chroma <= .14)
            row['white_mean'] = float(lum[white].mean()) if white.any() else None
        elif role == 'outline':
            row['silhouette_dark_run_median_px'] = _outline_runs(lum, alpha)
        out[role] = row
    if baseline is not None:
        old = _pixels(baseline)
        if old.shape != image.shape:
            raise ValueError('前后对比图分辨率不同')
        _save(np.concatenate((old, image), axis=1), Path(path).with_name(Path(path).stem + '-AB.png'))
        out['rgb_mean_absolute_difference'] = float(np.abs(old[:, :, :3] - image[:, :, :3]).mean())
    return out


def write(path, record):
    Path(path).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
