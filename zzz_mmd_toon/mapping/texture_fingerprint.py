# SPDX-License-Identifier: GPL-3.0-or-later
"""按单个材质槽的 UV 比较图像。边界分数仅作人工核对提示。"""
from collections import Counter
import math

try:
    import numpy as np
except ImportError:
    np = None

MAX_CANDIDATES = 24
MAX_SAMPLES = 768


def _limited(values):
    if len(values) <= MAX_SAMPLES:
        return values
    return [values[i * len(values) // MAX_SAMPLES] for i in range(MAX_SAMPLES)]


def slot_samples(meshes, material):
    """同一槽独立采样，按 UV 边计数识别开口边，避免跨槽合并。"""
    if np is None:
        return None, None
    points, edges, counts = [], {}, Counter()
    for ob in meshes:
        mesh = ob.data
        slots = {idx for idx, mat in enumerate(mesh.materials) if mat == material}
        layer = getattr(getattr(mesh, 'uv_layers', None), 'active', None)
        if not slots or layer is None:
            continue
        data = layer.data
        for poly in mesh.polygons:
            if poly.material_index not in slots or poly.loop_total < 3:
                continue
            corners = tuple(tuple(round(c, 6) for c in data[i].uv) for i in poly.loop_indices)
            if not all(math.isfinite(c) for uv in corners for c in uv):
                continue
            u0, v0 = corners[0]
            for (u1, v1), (u2, v2) in zip(corners[1:-1], corners[2:]):
                if abs((u1-u0)*(v2-v0) - (u2-u0)*(v1-v0)) < 1e-9:
                    continue
                for a, b, c in ((1, 1, 1), (4, 1, 1), (1, 4, 1), (1, 1, 4)):
                    points.append(((a*u0+b*u1+c*u2)/(a+b+c), (a*v0+b*v1+c*v2)/(a+b+c)))
            for idx, first in enumerate(corners):
                second = corners[(idx + 1) % len(corners)]
                other = corners[(idx + 2) % len(corners)]
                edge = (ob.as_pointer(), *sorted((first, second)))
                counts[edge] += 1
                edges[edge] = first, second, other

    border = []
    for key, (first, second, other) in edges.items():
        if counts[key] != 1:
            continue
        dx, dy = second[0]-first[0], second[1]-first[1]
        length = math.hypot(dx, dy)
        side = dx*(other[1]-first[1]) - dy*(other[0]-first[0])
        if length < .002 or abs(side) < 1e-9:
            continue
        mid_u, mid_v = (first[0]+second[0])*.5, (first[1]+second[1])*.5
        offset = math.copysign(min(.004, length*.2, abs(side)/length*.4)/length, side)
        inner = (mid_u-dy*offset, mid_v+dx*offset)
        outer = (mid_u+dy*offset, mid_v-dx*offset)
        if all(0 < coord < 1 for pair in (inner, outer) for coord in pair):
            border.append((inner, outer))
    return np.asarray(_limited(sorted(set(points)))).reshape(-1, 2), np.asarray(
        _limited(sorted(set(border)))).reshape(-1, 2, 2)


def read_rgba(image):
    if image is None or np is None:
        return None
    try:
        width, height = image.size[:2]
        if width < 4 or height < 4 or width * height > 4096**2:
            return None
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(height, width, 4)
    except (RuntimeError, AttributeError, ValueError):
        return None


def sample(pixels, uv):
    """按像素中心做双线性循环采样，使相同 UV 可比较不同分辨率的图像。"""
    height, width = pixels.shape[:2]
    xy = (uv % 1) * (width, height) - .5
    x, y = np.floor(xy).astype(int).T
    dx, dy = (xy - np.column_stack((x, y))).T[:, :, None]
    lo = pixels[y % height, x % width] * (1 - dx) + pixels[y % height, (x+1) % width] * dx
    hi = pixels[(y+1) % height, x % width] * (1 - dx) + pixels[(y+1) % height, (x+1) % width] * dx
    return lo * (1 - dy) + hi * dy


def _boundary_signature(image, border):
    center = border.mean(axis=1)
    offset = border[:, 0] - center
    signatures = []
    for scale in (.55, 1., 1.6):
        inside = sample(image, center + offset * scale)
        outside = sample(image, center - offset * scale)
        interior = sample(image, center + offset * (scale + .5))
        across = inside - outside
        within = interior - inside
        signatures.append((across, within))
    return signatures


def rank(points, border, source, candidates, read_mask=None):
    """返回可解释的候选排序及结果；候选迭代器逐张解码。"""
    pixels, boundaries = [], []
    source_values = sample(source, points) if source is not None and len(points) >= 32 else None
    if source_values is not None:
        mask = source_values[:, 3] >= .5
        rgb = source_values[mask, :3]
        usable = len(rgb) >= 32 and float(rgb.std(axis=0).max()) >= .04
    else:
        usable = False
    source_edges = _boundary_signature(source, border) if source is not None and len(border) >= 16 else []
    for path, image in candidates:
        if image is None:
            continue
        if usable:
            rgba = sample(image, points[mask])
            mae = float(np.abs(rgba[:, :3] - rgb).mean())
            coverage = float((rgba[:, 3] >= .5).mean())
            if math.isfinite(mae):
                pixels.append((mae + (1 - coverage) * .25, path))
        if len(border) >= 16:
            levels = _boundary_signature(image, border)
            score = 0.
            for index, (across, within) in enumerate(levels):
                jump = np.abs(across[:, :3]).mean(axis=1)
                interior = np.abs(within[:, :3]).mean(axis=1)
                score += float(np.maximum(jump - interior, 0).mean() + .35 * np.maximum(across[:, 3], 0).mean())
                if source_edges:
                    expected = source_edges[index][0][:, :3]
                    actual = across[:, :3]
                    # Luma gradient sign survives many hue/scale changes.
                    luma = np.array((.2126, .7152, .0722))
                    left, right = expected @ luma, actual @ luma
                    weight = np.minimum(np.abs(left), np.abs(right))
                    score += .18 * float((np.sign(left * right) * weight).mean())
            score /= len(levels)
            mask_image = read_mask(path) if read_mask is not None and not usable else None
            if mask_image is not None:
                pair = sample(mask_image, border.reshape(-1, 2))[:, 0].reshape(-1, 2)
                inner_id = sample(mask_image, border[:, 0] * 2 - border[:, 1])[:, 0]
                stable_inside = np.abs(pair[:, 0] - inner_id) < .07
                score += .12 * float(((np.abs(pair[:, 0] - pair[:, 1]) > .1) & stable_inside).mean())
                del mask_image
            if math.isfinite(score):
                boundaries.append((score, path))
    pixels.sort()
    boundaries.sort(key=lambda row: (-row[0], row[1]))
    candidates = [{'path': path, 'pixel_error': score} for score, path in pixels[:5]]
    boundary_scores = {path: score for score, path in boundaries}
    for candidate in candidates:
        candidate['boundary'] = boundary_scores.get(candidate['path'])
    if not candidates:
        candidates = [{'path': path, 'boundary': score} for score, path in boundaries[:5]]
    if pixels:
        best, path = pixels[0]
        gap = pixels[1][0] - best if len(pixels) > 1 else None
        return {'method': 'UV_PIXEL', 'path': path, 'score': best, 'gap': gap,
                'candidates': candidates, 'accepted': len(pixels) >= 2 and best <= .045 and gap >= .025}
    if len(boundaries) >= 2:
        best, path = boundaries[0]
        gap = best - boundaries[1][0]
        if best >= .08 and gap >= .035:
            return {'method': 'UV_BOUNDARY', 'path': path, 'score': best, 'gap': gap, 'accepted': False, 'candidates': candidates}
    return {'method': 'UV_NONE', 'accepted': False, 'candidates': candidates}

