# SPDX-License-Identifier: GPL-3.0-or-later
"""纯 PMX 免资源模式的纯几何/图像自动探测算法。

1. 头发原画手绘高光带检测（头空间 57×79 正交亮度场 + 多尺度亮脊 + 抛物线弧匹配），
   避免在自带手绘天使环的 MMD 头发贴图上重复叠加程序高光导致过曝。
2. 共享图集内独立金属小配件岛拆分（NumPy Union-Find 拓扑连通岛 + 金/银多特征筛查 +
   2× SSAA 光栅化与 1px 四向膨胀 padding），让纽扣/拉链单独出绝区零金属质感而不影响布料。

所有探测均只读原网格与原贴图，严禁修改源网格属性。异常静默降级，不阻塞主构建流程。
"""
from __future__ import annotations

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

GRID_ROWS = 57
GRID_COLS = 79
MIN_VALID_SAMPLES = 128
_BAND_CACHE: dict = {}


def clear_cache():
    _BAND_CACHE.clear()


def _linear_to_srgb_luma(rgb):
    """线性 RGB 转近似 sRGB 亮度（权值 [0.24, 0.65, 0.11]）。"""
    c = np.clip(rgb, 0.0, 1.0) ** (1.0 / 2.2)
    return c[..., 0] * 0.24 + c[..., 1] * 0.65 + c[..., 2] * 0.11


def detect_hair_painted_band_from_grid(luma_grid) -> bool:
    """基于 57×79 头空间亮度场检测头发贴图是否自带手绘横向弧形高光带。"""
    grid = np.asarray(luma_grid, dtype=np.float32)
    if grid.shape != (GRID_ROWS, GRID_COLS):
        return False
    valid = np.isfinite(grid)
    if int(valid.sum()) < MIN_VALID_SAMPLES:
        return False
    vals = grid[valid]
    median = float(np.median(vals))
    contrast = float(np.clip(0.10 * (1.0 - median), 0.004, 0.025))

    hits = np.zeros_like(valid, dtype=bool)
    for step in (4, 7, 10):
        lo_r, hi_r = step, GRID_ROWS - step
        center = grid[lo_r:hi_r, :]
        up = grid[lo_r - step:hi_r - step, :]
        dn = grid[lo_r + step:hi_r + step, :]
        ok = np.isfinite(center) & np.isfinite(up) & np.isfinite(dn)
        c_safe = np.where(ok, center, -1.0)
        u_safe = np.where(ok, up, 2.0)
        d_safe = np.where(ok, dn, 2.0)
        side_max = np.maximum(u_safe, d_safe)
        ridge = ok & ((c_safe - side_max) > contrast) & (c_safe > (median + contrast))
        hits[lo_r:hi_r, :] |= ridge

    # 过滤孤立单列噪点（仅保留横向相邻命中点）
    neighbor = np.zeros_like(hits, dtype=bool)
    neighbor[:, :-1] |= hits[:, 1:]
    neighbor[:, 1:] |= hits[:, :-1]
    hits &= neighbor

    rows, cols = np.nonzero(hits)
    if rows.size < 85:
        return False
    arc = rows.astype(np.float32) - 0.0075 * ((cols.astype(np.float32) - 39.0) ** 2)
    mid_col = GRID_COLS // 2
    for z in range(10, 40):
        in_band = np.abs(arc - float(z)) < 5.0
        if int(in_band.sum()) < 85:
            continue
        band_cols = cols[in_band]
        uniq_cols = np.unique(band_cols)
        if uniq_cols.size < 30:
            continue
        left_cols = int(np.sum(uniq_cols < mid_col))
        right_cols = int(np.sum(uniq_cols >= mid_col))
        if left_cols >= 6 and right_cols >= 6:
            return True
    return False


def _sample_image_bilinear(pixels, w, h, u, v):
    """在 [H, W, 4] float32 图像上双线性采样单点 (u, v)（循环包裹 UV）。"""
    x = (float(u) % 1.0) * (w - 1)
    y = (float(v) % 1.0) * (h - 1)
    x0 = int(np.floor(x)); y0 = int(np.floor(y))
    x1 = min(x0 + 1, w - 1); y1 = min(y0 + 1, h - 1)
    fx = x - x0; fy = y - y0
    c00 = pixels[y0, x0]
    c10 = pixels[y0, x1]
    c01 = pixels[y1, x0]
    c11 = pixels[y1, x1]
    top = c00 * (1.0 - fx) + c10 * fx
    bot = c01 * (1.0 - fx) + c11 * fx
    return top * (1.0 - fy) + bot * fy


def _sample_image_batch(pixels, w, h, us, vs):
    """在 [H, W, 4] float32 图像上批量最近邻/线性采样 UV 数组。"""
    xs = np.mod(us, 1.0) * float(w - 1)
    ys = np.mod(vs, 1.0) * float(h - 1)
    x0 = np.clip(np.floor(xs).astype(np.int32), 0, w - 1)
    y0 = np.clip(np.floor(ys).astype(np.int32), 0, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (xs - x0)[..., None]
    fy = (ys - y0)[..., None]
    top = pixels[y0, x0] * (1.0 - fx) + pixels[y0, x1] * fx
    bot = pixels[y1, x0] * (1.0 - fx) + pixels[y1, x1] * fx
    return top * (1.0 - fy) + bot * fy


def _image_pixels_rgba(image):
    w, h = int(image.size[0]), int(image.size[1])
    if w <= 0 or h <= 0 or w * h > 4096 * 4096:
        return None, 0, 0
    buf = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(buf)
    return buf.reshape(h, w, 4), w, h


def _main_image_from_material(mat):
    tree = getattr(mat, 'node_tree', None)
    if tree is None:
        return None
    for name in ('mmd_base_tex', '_MainTex'):
        node = tree.nodes.get(name)
        im = getattr(node, 'image', None) if node is not None else None
        if im is not None:
            return im
    for node in tree.nodes:
        if getattr(node, 'type', '') == 'TEX_IMAGE' and getattr(node, 'image', None) is not None:
            return node.image
    return None


def _compute_head_basis(arm, meshes):
    """估算头部局部坐标原点、基向量与半眼距 eye_span（异常返回 None）。"""
    from mathutils import Vector

    if arm is None or getattr(arm, 'data', None) is None:
        return None
    head_bone = None
    for b in arm.data.bones:
        jp = getattr(getattr(arm.pose.bones.get(b.name), 'mmd_bone', None), 'name_j', '')
        if jp == '頭' or b.name.lower() in ('head', '頭', '头'):
            head_bone = b
            break
    if head_bone is None:
        return None
    head_pos = arm.matrix_world @ head_bone.head_local
    tail_pos = arm.matrix_world @ head_bone.tail_local
    up = (tail_pos - head_pos)
    if up.length < 1e-4:
        up = Vector((0.0, 0.0, 1.0))
    else:
        up.normalize()
    fwd = Vector((0.0, -1.0, 0.0))
    right = fwd.cross(up)
    if right.length < 1e-4:
        right = Vector((1.0, 0.0, 0.0))
    else:
        right.normalize()
    fwd = up.cross(right).normalized()
    # 以头骨长度近似半眼距尺度
    head_len = max((tail_pos - head_pos).length, 1e-3)
    eye_span = head_len * 0.42
    center = head_pos + up * (head_len * 0.45)
    return center, right, fwd, up, eye_span


def detect_hair_painted_band(meshes, mat, arm=None) -> bool:
    """只读 BVHTree 头空间射线采样检测头发材质是否自带手绘高光带。"""
    if bpy is None or mat is None or not meshes:
        return False
    image = _main_image_from_material(mat)
    if image is None:
        return False
    try:
        basis = _compute_head_basis(arm, meshes)
        if basis is None:
            return False
        uv_name = ''
        for ob in meshes:
            if getattr(ob, 'type', None) == 'MESH' and ob.data.uv_layers:
                uv_name = ob.data.uv_layers[0].name
                break
        cache_key = (image.as_pointer(), uv_name)
        if cache_key in _BAND_CACHE:
            return bool(_BAND_CACHE[cache_key])

        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        from mathutils.geometry import barycentric_transform

        center, right, fwd, up, eye_span = basis
        if eye_span < 1e-4:
            return False
        inv_span = 1.0 / eye_span
        verts_local = []
        polys_local = []
        tri_uvs = []
        for ob in meshes:
            if getattr(ob, 'type', None) != 'MESH':
                continue
            mesh = ob.data
            slots = {i for i, m in enumerate(mesh.materials) if m == mat}
            if not slots or not mesh.uv_layers:
                continue
            uv_data = mesh.uv_layers[0].data
            mesh.calc_loop_triangles()
            mw = ob.matrix_world
            for tri in mesh.loop_triangles:
                if tri.material_index not in slots:
                    continue
                base = len(verts_local)
                for vi in tri.vertices:
                    wco = mw @ mesh.vertices[vi].co
                    rel = wco - center
                    # 头空间归一化：(x=右, y=前, z=上)，射线从 y=-4 沿 +y 射向脸/发
                    lx = rel.dot(right) * inv_span
                    ly = -rel.dot(fwd) * inv_span
                    lz = rel.dot(up) * inv_span
                    verts_local.append(Vector((lx, ly, lz)))
                polys_local.append((base, base + 1, base + 2))
                tri_uvs.append(tuple(uv_data[li].uv.copy() for li in tri.loops))
        if len(polys_local) < 16:
            _BAND_CACHE[cache_key] = False
            return False

        pixels, w, h = _image_pixels_rgba(image)
        if pixels is None:
            return False

        bvh = BVHTree.FromPolygons(verts_local, polys_local)
        grid = np.full((GRID_ROWS, GRID_COLS), np.nan, dtype=np.float32)
        zs = np.linspace(-0.20, 2.60, GRID_ROWS, dtype=np.float32)
        xs = np.linspace(-1.95, 1.95, GRID_COLS, dtype=np.float32)
        direction = Vector((0.0, 1.0, 0.0))
        for r, zv in enumerate(zs):
            for c, xv in enumerate(xs):
                loc, _norm, idx, _dist = bvh.ray_cast(Vector((float(xv), -4.0, float(zv))), direction, 4.1)
                if idx is None:
                    continue
                pi0, pi1, pi2 = polys_local[idx]
                u0, u1, u2 = tri_uvs[idx]
                uv = barycentric_transform(
                    loc,
                    verts_local[pi0], verts_local[pi1], verts_local[pi2],
                    Vector((u0.x, u0.y, 0.0)), Vector((u1.x, u1.y, 0.0)), Vector((u2.x, u2.y, 0.0)),
                )
                rgba = _sample_image_bilinear(pixels, w, h, uv.x, uv.y)
                if float(rgba[3]) > 0.60:
                    grid[r, c] = float(_linear_to_srgb_luma(rgba[:3]))
        found = detect_hair_painted_band_from_grid(grid)
        _BAND_CACHE[cache_key] = found
        return found
    except Exception:
        return False


def _union_find_components(n_verts, tri_verts):
    """纯 NumPy/迭代 Union-Find 按三角形共享顶点编号合并拓扑连通岛（禁用 UV 合并）。"""
    parent = np.arange(n_verts, dtype=np.int32)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tri_verts:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        root = min(ra, rb, rc)
        parent[ra] = root
        parent[rb] = root
        parent[rc] = root

    tri_roots = np.array([find(int(a)) for a in tri_verts[:, 0]], dtype=np.int32)
    _, comp_ids = np.unique(tri_roots, return_inverse=True)
    return comp_ids.astype(np.int32)


def _rasterize_ssaa_mask(tri_uvs_selected, size):
    """对选中三角形做 2× SSAA 光栅化下采样 + 1px 四向膨胀 padding。"""
    ss = min(2048, size * 2)
    hi = np.zeros((ss, ss), dtype=np.float32)
    for uv in tri_uvs_selected:
        px = np.mod(uv[:, 0], 1.0) * float(ss - 1)
        py = np.mod(uv[:, 1], 1.0) * float(ss - 1)
        x0 = max(0, int(np.floor(px.min())))
        x1 = min(ss - 1, int(np.ceil(px.max())))
        y0 = max(0, int(np.floor(py.min())))
        y1 = min(ss - 1, int(np.ceil(py.max())))
        if x1 < x0 or y1 < y0 or (x1 - x0) * (y1 - y0) > 250000:
            continue
        ax, ay = px[0], py[0]
        bx, by = px[1], py[1]
        cx, cy = px[2], py[2]
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) < 1e-6:
            continue
        yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        w1 = ((by - cy) * (xx - cx) + (cx - bx) * (yy - cy)) / denom
        w2 = ((cy - ay) * (xx - cx) + (ax - cx) * (yy - cy)) / denom
        w3 = 1.0 - w1 - w2
        inside = (w1 >= -0.001) & (w2 >= -0.001) & (w3 >= -0.001)
        hi[y0:y1 + 1, x0:x1 + 1][inside] = 1.0
    if ss == size * 2:
        mask = hi.reshape(size, 2, size, 2).mean(axis=(1, 3))
    else:
        ys = (np.arange(size) * (ss / float(size))).astype(np.int32)
        xs = (np.arange(size) * (ss / float(size))).astype(np.int32)
        mask = hi[np.ix_(ys, xs)]
    # 1px 四向膨胀 padding，防止线性纹理采样吞掉细小斜边
    pad = mask.copy()
    pad[1:, :] = np.maximum(pad[1:, :], mask[:-1, :])
    pad[:-1, :] = np.maximum(pad[:-1, :], mask[1:, :])
    pad[:, 1:] = np.maximum(pad[:, 1:], mask[:, :-1])
    pad[:, :-1] = np.maximum(pad[:, :-1], mask[:, 1:])
    return np.clip(pad, 0.0, 1.0).astype(np.float32)


def detect_metal_islands_numpy(
    verts_co,
    tri_verts,
    tri_uvs,
    pixels_rgba,
    *,
    relaxed: bool = False,
    mask_size: int = 512,
):
    """纯 NumPy 在共享服装图集内按拓扑连通岛识别独立金属小配件并生成遮罩。

    返回 `(mask_2d_float32_or_None, stats_dict)`。
    """
    tri_verts = np.asarray(tri_verts, dtype=np.int32)
    tri_uvs = np.asarray(tri_uvs, dtype=np.float32)
    verts_co = np.asarray(verts_co, dtype=np.float32)
    pixels = np.asarray(pixels_rgba, dtype=np.float32)
    if tri_verts.ndim != 2 or tri_verts.shape[0] < 5 or pixels.ndim != 3:
        return None, {'selected_islands': 0, 'reason': 'too_few_tris'}
    h, w = pixels.shape[:2]
    if w * h > 4096 * 4096:
        return None, {'selected_islands': 0, 'reason': 'image_too_large'}

    comp_ids = _union_find_components(verts_co.shape[0], tri_verts)
    n_comp = int(comp_ids.max()) + 1

    # 每三角形采重心 + 3 个内缩点（0.53*uv + 0.47*center），避开透明边沟与装饰接缝
    centers = tri_uvs.mean(axis=1, keepdims=True)
    shrunk = 0.53 * tri_uvs + 0.47 * centers
    sample_uvs = np.concatenate([centers, shrunk], axis=1)  # (N, 4, 2)
    rgba = _sample_image_batch(pixels, w, h, sample_uvs[..., 0], sample_uvs[..., 1])
    rgb = np.clip(rgba[..., :3], 0.0, 1.0) ** (1.0 / 2.2)
    alpha = rgba[..., 3]
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    light = r * 0.24 + g * 0.65 + b * 0.11

    valid = (alpha > 0.52) & (light > 0.12)
    span = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    silver = (span < 0.112) & (light > 0.52) & (b >= r - 0.025)
    gold_main = (r > 0.58) & (r > g + 0.033) & (g > b + 0.108) & ((r - b) > 0.18) & (g > 0.36)
    gold_pale = (r > g + 0.012) & (g > b + 0.01) & ((r - b) > 0.046) & ((r - b) < 0.18) & (light > 0.56)
    gold = gold_main | gold_pale
    is_metal_px = (silver | gold) & valid
    is_sparkle = ((silver & (light > 0.79)) | (gold & (r > 0.83))) & valid

    # 3D 三角形面积与整体包围盒跨度
    p0 = verts_co[tri_verts[:, 0]]
    p1 = verts_co[tri_verts[:, 1]]
    p2 = verts_co[tri_verts[:, 2]]
    tri_areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    total_area = float(tri_areas.sum())
    if total_area <= 1e-8:
        return None, {'selected_islands': 0, 'reason': 'zero_area'}
    extent = float(np.max(verts_co.max(axis=0) - verts_co.min(axis=0)))

    area_frac_limit = 0.36 if relaxed else 0.16
    selected_tris = np.zeros(tri_verts.shape[0], dtype=bool)
    selected_islands = 0
    selected_area = 0.0

    for cid in range(n_comp):
        tmask = comp_ids == cid
        tri_cnt = int(tmask.sum())
        if tri_cnt < 5:
            continue
        v_mask = valid[tmask]
        v_cnt = int(v_mask.sum())
        if v_cnt <= tri_cnt * 1.5:
            continue
        comp_area = float(tri_areas[tmask].sum())
        if comp_area / total_area >= area_frac_limit:
            continue
        metal_ratio = float(is_metal_px[tmask].sum()) / float(v_cnt)
        if metal_ratio <= 0.64:
            continue
        l_vals = light[tmask][v_mask]
        if float(l_vals.std()) <= 0.048:
            continue
        sparkle_ratio = float(is_sparkle[tmask].sum()) / float(v_cnt)
        if sparkle_ratio <= 0.085:
            continue
        if not relaxed:
            used_v = np.unique(tri_verts[tmask].ravel())
            v_sub = verts_co[used_v]
            sub_max_edge = float(np.max(v_sub.max(axis=0) - v_sub.min(axis=0)))
            if sub_max_edge >= extent * 0.082:
                continue
            if float(l_vals.mean()) >= 0.914:
                continue
        selected_tris |= tmask
        selected_islands += 1
        selected_area += comp_area

    if selected_islands == 0:
        return None, {'selected_islands': 0, 'reason': 'none_matched'}
    # 非放松模式下，若全槽命中岛总面积 > 30% 总面积，判为白色分片服装整组撤回
    if not relaxed and (selected_area / total_area) > 0.30:
        return None, {'selected_islands': 0, 'reason': 'reverted_white_garment', 'area_ratio': selected_area / total_area}

    size = max(128, min(1024, int(mask_size)))
    mask = _rasterize_ssaa_mask(tri_uvs[selected_tris], size)
    return mask, {
        'selected_islands': selected_islands,
        'selected_tris': int(selected_tris.sum()),
        'area_ratio': round(selected_area / total_area, 4),
    }


def build_pmx_metal_mask_image(meshes, mat, owner, *, relaxed: bool = False, mask_size: int = 512):
    """只读采集共享图集服装网格并生成独立五金配件金属遮罩图像（无命中返回 None）。"""
    if bpy is None or mat is None or not meshes:
        return None, {'selected_islands': 0, 'reason': 'no_blender'}
    image = _main_image_from_material(mat)
    if image is None:
        return None, {'selected_islands': 0, 'reason': 'no_image'}
    try:
        pixels, w, h = _image_pixels_rgba(image)
        if pixels is None:
            return None, {'selected_islands': 0, 'reason': 'image_too_large'}
        verts_list = []
        tris_list = []
        uvs_list = []
        v_offset = 0
        for ob in meshes:
            if getattr(ob, 'type', None) != 'MESH':
                continue
            mesh = ob.data
            slots = {i for i, m in enumerate(mesh.materials) if m == mat}
            if not slots or not mesh.uv_layers:
                continue
            uv_data = mesh.uv_layers[0].data
            mesh.calc_loop_triangles()
            mw = ob.matrix_world
            n_v = len(mesh.vertices)
            if n_v == 0:
                continue
            for v in mesh.vertices:
                co = mw @ v.co
                verts_list.append((co.x, co.y, co.z))
            for tri in mesh.loop_triangles:
                if tri.material_index not in slots:
                    continue
                tris_list.append((tri.vertices[0] + v_offset, tri.vertices[1] + v_offset, tri.vertices[2] + v_offset))
                uvs_list.append(tuple((uv_data[li].uv.x, uv_data[li].uv.y) for li in tri.loops))
            v_offset += n_v
        if len(tris_list) < 5:
            return None, {'selected_islands': 0, 'reason': 'too_few_tris'}
        mask, stats = detect_metal_islands_numpy(
            np.asarray(verts_list, dtype=np.float32),
            np.asarray(tris_list, dtype=np.int32),
            np.asarray(uvs_list, dtype=np.float32),
            pixels,
            relaxed=relaxed,
            mask_size=mask_size,
        )
        if mask is None:
            return None, stats
        sz = int(mask.shape[0])
        # 写入后切换色彩空间会让 Blender 重新载入空白像素，同时清掉待打包标记。
        img = bpy.data.images.new(f'ZZZ_PMXMetalMask_{owner[:6]}_{mat.name[:16]}',
                                  width=sz, height=sz, alpha=False, float_buffer=False, is_data=True)
        img.colorspace_settings.name = 'Non-Color'
        rgba = np.empty((sz, sz, 4), dtype=np.float32)
        rgba[..., 0] = mask
        rgba[..., 1] = mask
        rgba[..., 2] = mask
        rgba[..., 3] = 1.0
        img.pixels.foreach_set(rgba.ravel())
        img.update()
        img.pack()
        if not img.packed_file or not img.packed_file.size:
            bpy.data.images.remove(img)
            return None, {'selected_islands': 0, 'reason': 'pack_failed'}
        img['zzz_owned'] = True
        img['zzz_owner'] = owner
        return img, stats
    except Exception:
        return None, {'selected_islands': 0, 'reason': 'exception'}
