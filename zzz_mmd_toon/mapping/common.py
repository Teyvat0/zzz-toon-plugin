# SPDX-License-Identifier: GPL-3.0-or-later
"""auto_mapping 与 pmx_classify 共享的图像读取、哈希索引与人脸 UV 锚点工具。"""
from __future__ import annotations
import hashlib
import math
import os
from pathlib import Path
import sys

try:
    import numpy as np
except ImportError:
    np = None


def _base_image(mat):
    n = mat.node_tree.nodes.get('mmd_base_tex') if getattr(mat, 'node_tree', None) else None
    return getattr(n, 'image', None)


_RESOLVE_CACHE = {}   # raw path -> resolved path (Path.resolve() is slow on every scan, P5)


def _resolve_path(raw):
    key = str(raw)
    hit = _RESOLVE_CACHE.get(key)
    if hit is None:
        if len(_RESOLVE_CACHE) > 4096:
            _RESOLVE_CACHE.clear()
        hit = _RESOLVE_CACHE[key] = str(Path(key).resolve())
    return hit


def _image_path(im):
    if im is None:
        return ''
    raw = im.filepath
    if not raw:
        return ''
    bpy = sys.modules.get('bpy')
    return _resolve_path(bpy.path.abspath(raw, library=im.library) if bpy else raw)


def _file_size(path):
    """快速获取文件字节大小，兼容真实磁盘与测试虚拟文件系统。"""
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        if Path(path).is_file():
            with open(path, 'rb') as stream:
                stream.seek(0, os.SEEK_END)
                return stream.tell()
    except OSError:
        return None
    return None


_DIGEST_CACHE = {}   # resolved path -> (size, mtime_ns, digest)


def _digest_stamp(key):
    try:
        stat = os.stat(key)
        return (stat.st_size, stat.st_mtime_ns)
    except (OSError, AttributeError):
        return None


def _file_sha256(path, cache):
    """懒加载并缓存文件 SHA-256，用于 Tier-0 精确图集字节匹配。"""
    key = _resolve_path(path)
    if key in cache:
        return cache[key]
    stamp = _digest_stamp(key)
    if stamp is not None:
        hit = _DIGEST_CACHE.get(key)
        if hit is not None and hit[0] == stamp:
            cache[key] = hit[1]
            return hit[1]
    h = hashlib.sha256()
    with open(key, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    digest = h.hexdigest()
    cache[key] = digest
    if stamp is not None:
        _DIGEST_CACHE[key] = (stamp, digest)
    return digest


def _build_size_hash_index(paths):
    """按文件字节大小分桶索引候选图集，仅在命中同大小桶时再算 SHA-256。"""
    buckets = {}
    for p in sorted(paths):
        sz = _file_size(p)
        if sz is not None and sz > 0:
            buckets.setdefault(sz, []).append(p)
    return buckets


def _exact_sha256_matches(source_path, size_buckets, hash_cache):
    """在同字节大小桶内做 Tier-0 精确 SHA-256 比对。"""
    if not source_path:
        return []
    src_size = _file_size(source_path)
    if src_size is None:
        return []
    candidates = size_buckets.get(src_size)
    if not candidates:
        return []
    try:
        src_digest = _file_sha256(source_path, hash_cache)
    except OSError:
        return []
    matches = []
    for cand in candidates:
        try:
            if _file_sha256(cand, hash_cache) == src_digest:
                matches.append(cand)
        except OSError:
            continue
    return matches


_THUMB_CACHE = {}   # (path, size, mtime_ns, pixel size) -> thumbnail


def _thumbnail_key(im):
    path = _image_path(im)
    if not path:
        return None
    stamp = _digest_stamp(path)
    if stamp is None:
        return None
    try:
        size = tuple(int(v) for v in im.size)
    except (TypeError, ValueError):
        return None
    return (path, stamp[0], stamp[1], size)


def _thumbnail(im, cache):
    """Blender image copy is scaled, never the user's image or color space."""
    if im is None:
        return None
    key = im.as_pointer()
    if key in cache:
        return cache[key]
    file_key = _thumbnail_key(im)
    if file_key is not None and file_key in _THUMB_CACHE:
        cache[key] = _THUMB_CACHE[file_key]
        return _THUMB_CACHE[file_key]
    bpy = sys.modules.get('bpy')
    try:
        if not bpy or im.size[0] == 0:
            return None
        cp = im.copy()
        try:
            cp.scale(32, 32)
            if np is not None and hasattr(cp.pixels, 'foreach_get'):
                n_px = int(cp.size[0]) * int(cp.size[1])
                buf = np.empty(n_px * 4, dtype=np.float32)
                cp.pixels.foreach_get(buf)
                result = (tuple(im.size), buf.reshape(n_px, 4)[:, :3].ravel().tolist())
            else:
                pixels = list(cp.pixels)
                result = (tuple(im.size), [pixels[i] for i in range(len(pixels)) if i % 4 != 3])
        finally:
            bpy.data.images.remove(cp)
        cache[key] = result
        if file_key is not None:
            if len(_THUMB_CACHE) > 4096:
                _THUMB_CACHE.clear()
            _THUMB_CACHE[file_key] = result
        return result
    except (RuntimeError, ValueError, OSError):
        return None


def image_mean_rgb(im, cache=None):
    """32px 缩略图的三通道均值（线性），用于需要「平均颜色」的通用规则。"""
    thumb = _thumbnail(im, {} if cache is None else cache)
    if not thumb or len(thumb) < 2:
        return None
    pixels = thumb[1]
    count = len(pixels) // 3
    if count <= 0:
        return None
    return (sum(pixels[0::3]) / count, sum(pixels[1::3]) / count, sum(pixels[2::3]) / count)


HAIR_OUTLINE_SCALE = 0.35        # 发色均值 -> 描边色（黑发近黑、金发偏暖）
HAIR_OUTLINE_RANGE = (0.02, 0.55)


def hair_outline_color(im, cache=None, fallback=(0.09, 0.09, 0.09, 1.0)):
    """头发描边按该材质基础贴图均值自适应，替代写死的近黑色（D29 的通用化）。

    规则只依赖贴图本身，不含任何角色名/材质名；贴图不可读时退回近黑。
    """
    mean = image_mean_rgb(im, cache)
    if mean is None:
        return tuple(fallback)
    low, high = HAIR_OUTLINE_RANGE
    return tuple(min(high, max(low, channel * HAIR_OUTLINE_SCALE)) for channel in mean) + (1.0,)


def _static_image(image):
    # Current-frame pixels cannot prove a low-alpha layer stays low-alpha. Do not
    # admit movies, sequences, tiled/viewer images, or animated image datablocks.
    return (
        image is not None
        and getattr(image, 'source', None) in {'FILE', 'GENERATED'}
        and not getattr(image, 'animation_data', None)
    )


def _alpha_range(image):
    """Read all static source alpha without scaling or altering the source image."""
    if not _static_image(image) or min(image.size) <= 0:
        return None
    try:
        pixels = image.pixels
        total = int(image.size[0]) * int(image.size[1]) * 4
        if len(pixels) != total:
            return None
        if int(getattr(image, 'channels', 4)) != 4:
            return None
        if np is not None and hasattr(pixels, 'foreach_get'):
            values = np.empty(total, dtype=np.float32)
            pixels.foreach_get(values)
            alpha = values[3::4]
            if not alpha.size or not np.isfinite(alpha).all():
                return None
            lo, hi = float(alpha.min()), float(alpha.max())
            if lo < 0. or hi > 1.:
                return None
            return [lo, hi]
        from array import array
        values = array('f', [0.]) * len(pixels)
        if hasattr(pixels, 'foreach_get'):
            pixels.foreach_get(values)
        else:
            values[:] = array('f', pixels)
        alpha = values[3::4]
        if not alpha or not all(math.isfinite(x) and 0. <= x <= 1. for x in alpha):
            return None
        return [float(min(alpha)), float(max(alpha))]
    except (RuntimeError, ValueError, TypeError):
        return None


def _distance(a, b):
    if not a or not b:
        return math.inf
    wa, ha = a[0]
    wb, hb = b[0]
    if abs(wa / ha - wb / hb) > .01:
        return math.inf
    return sum(abs(x - y) for x, y in zip(a[1], b[1])) / len(a[1])


def detect_face_uv_anchor(meshes, face_mat_pointers):
    """Inspect active UV bounds & nose-tip UV anchor of face polygons.

    ZZZ models share U~0.5 midline symmetry across characters while male vs female
    bodies shift the vertical V layout (nose_v ~ 0.30 vs ~0.52). Returns None if
    numpy is unavailable or no valid face triangles exist.
    """
    if np is None or not meshes or not face_mat_pointers:
        return None
    pts = []
    uvs = []
    for ob in meshes:
        mesh = getattr(ob, 'data', None)
        if mesh is None or not getattr(mesh, 'polygons', None):
            continue
        uv_layer = mesh.uv_layers.active if getattr(mesh, 'uv_layers', None) else None
        if uv_layer is None and getattr(mesh, 'uv_layers', None) and len(mesh.uv_layers):
            uv_layer = mesh.uv_layers[0]
        if uv_layer is None:
            continue
        mats = mesh.materials
        wanted_idx = {
            idx for idx, m in enumerate(mats)
            if m is not None and m.as_pointer() in face_mat_pointers
        }
        if not wanted_idx:
            continue
        for poly in mesh.polygons:
            if poly.material_index not in wanted_idx:
                continue
            for li in poly.loop_indices:
                vi = mesh.loops[li].vertex_index
                co = ob.matrix_world @ mesh.vertices[vi].co if hasattr(ob, 'matrix_world') else mesh.vertices[vi].co
                uv = uv_layer.data[li].uv
                pts.append((float(co[0]), float(co[1]), float(co[2])))
                uvs.append((float(uv[0]), float(uv[1])))
    if len(pts) < 12:
        return None
    p = np.asarray(pts, dtype=np.float64)
    u = np.asarray(uvs, dtype=np.float64)
    u_min, u_max = float(u[:, 0].min()), float(u[:, 0].max())
    v_min, v_max = float(u[:, 1].min()), float(u[:, 1].max())
    cx = 0.5 * (float(p[:, 0].min()) + float(p[:, 0].max()))
    x_span = max(float(p[:, 0].max() - p[:, 0].min()), 1e-4)
    center_band = np.abs(p[:, 0] - cx) <= 0.22 * x_span
    cand = np.where(center_band)[0]
    if not len(cand):
        cand = np.arange(len(p))
    # Blender MMD faces -Y forward; pick minimum-Y vertex within the facial mid-column as nose tip.
    nose_idx = int(cand[np.argmin(p[cand, 1])])
    nose_u = float(u[nose_idx, 0])
    nose_v = float(u[nose_idx, 1])

    mid_mask = np.abs(p[:, 0] - cx) <= 0.08 * x_span
    mid_u = float(np.median(u[mid_mask, 0])) if mid_mask.any() else nose_u
    u_span = u_max - u_min
    v_span = v_max - v_min
    symmetric = (
        abs(mid_u - 0.5) <= 0.06
        and abs(nose_u - 0.5) <= 0.06
        and u_span >= 0.45
        and v_span >= 0.35
    )
    return {
        'symmetric': bool(symmetric),
        'u_min': round(u_min, 4),
        'u_max': round(u_max, 4),
        'v_min': round(v_min, 4),
        'v_max': round(v_max, 4),
        'nose_u': round(nose_u, 4),
        'nose_v': round(nose_v, 4),
        'mid_u': round(mid_u, 4),
    }
