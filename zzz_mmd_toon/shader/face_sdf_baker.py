# SPDX-License-Identifier: GPL-3.0-or-later
"""纯 NumPy 3D 几何 JFA 16-bit 双通道脸部 SDF 烘焙内核（零外部依赖）。

算法来源归属（GPL-3.0-or-later）：
  本模块中的纯 NumPy Jump Flooding Algorithm (JFA+1) 2D 欧氏距离场变换、多关键帧矢量扫影
  轮廓合成、3D 脸部正交对齐及深度防折返 UV 反投影算法参考自开源项目
  Timeless0720/Anime-Face-SDF-Baker
  (https://github.com/Timeless0720/Anime-Face-SDF-Baker，GPL-3.0-or-later)。

  本实现剥离了全部 3D 视口交互拖调 UI、额外灯光与空物体依赖，作为《仿ZZZ渲染 · MMD》
  纯 PMX 管线的纯计算烘焙内核，输出 16-bit 浮点高精度 RGBA 数组（float32 供 Blender
  `float_buffer=True` 图像写入），通道语义严格对齐 `ZZZ_Toon_Core`：
  - R：LTR（左→右）扫影 SDF（0..1，右侧亮/左侧暗，对齐 `Face SDF`）
  - G：RTL（右→左）扫影 SDF（0..1，左侧亮/右侧暗，对齐 `Face SDF Mirror`，免 `1-u` 翻转）
  - B：鼻梁/脸颊微高光遮罩（平滑 0..1，对齐 `Face Spec Mask`）
  - A：脸部平滑遮罩（面部 UV 有效区为 1，边缘平滑衰减至 0，对齐 `Face Mask`）
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
import hashlib
import math
import time

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None


LTR = 'LTR'
RTL = 'RTL'

DEFAULT_RESOLUTION = 512
SUPPORTED_RESOLUTIONS = (256, 512, 1024)
_MIN_VERTICES = 12
_MIN_TRIANGLES = 12
_MAX_CACHE_ENTRIES = 16

_BAKE_CACHE: OrderedDict[tuple, tuple[np.ndarray, dict]] = OrderedDict()

_EYE_AUX_KW = ('白目', '眼白', 'eyewhite', 'sirome', 'eye_white', '瞳', 'iris', 'hitomi', 'eye')
_EYE_AUX_EXCLUDE = ('lash', '睫', 'brow', '眉', 'shadow', '阴影', 'hl', '高光', 'tear', '泪', 'line', '线', '線', 'kage', 'eyeline')
_MOUTH_AUX_KW = ('口腔', 'mouth', '口舌', '唇', 'lip', '嘴', '牙齿', '牙齒', '牙', 'teeth', '舌', 'tongue')
_MOUTH_AUX_EXCLUDE = ('口球', '口枷', '胸口', '袖口', '领口', '領口', '创口', '口红', '口水', 'gag', 'collar', 'cuff', 'saliva')


@dataclass
class FaceGeometry:
    """脱离 Blender API 的纯 NumPy 脸部 3D 几何与 UV 容器。"""
    verts_world: np.ndarray                 # (V, 3) float64
    triangles: np.ndarray                   # (T, 3) int32
    uvs: np.ndarray                         # (T, 3, 2) float64
    poly_normals: np.ndarray | None = None  # (T, 3) float64 可选世界法线
    head_forward: tuple[float, float, float] | None = None
    head_up: tuple[float, float, float] | None = None
    eye_points_world: np.ndarray | None = None
    mouth_points_world: np.ndarray | None = None
    uv_layer_name: str = ''


@dataclass
class AlignedFace:
    """正交对齐并归一化后的 3D 脸部数据。"""
    alignment: dict
    triangles: np.ndarray          # (T, 3) int32
    projected: np.ndarray          # (T, 3, 3) float64 归一化 [x, y, z]
    uvs: np.ndarray                # (T, 3, 2) float64 (已处理整数 UDIM 偏移，不改原模型)
    face_normals_local: np.ndarray # (T, 3) float64
    eye_points_proj: np.ndarray | None = None
    mouth_points_proj: np.ndarray | None = None
    uv_transform: dict | None = None


def clear_cache() -> None:
    """清空内存烘焙缓存。"""
    _BAKE_CACHE.clear()


def _normalize(vec: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float64)
    n = float(np.linalg.norm(v))
    if not math.isfinite(n) or n < 1e-8:
        return fallback.copy()
    return v / n


def _make_point(x: float, y: float, mode: str = 'AUTO', left=None, right=None) -> dict:
    return {
        'co': (float(x), float(y)),
        'mode': str(mode),
        'left': (float(left[0]), float(left[1])) if left is not None else (0.0, 0.0),
        'right': (float(right[0]), float(right[1])) if right is not None else (0.0, 0.0),
    }


def _hash_aux_points(h, tag: bytes, pts: np.ndarray | None) -> None:
    if pts is None:
        h.update(tag + b'0')
        return
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3 or len(arr) == 0:
        h.update(tag + b'0')
        return
    q = np.round(arr, 4).astype(np.float32)
    order = np.lexsort((q[:, 2], q[:, 1], q[:, 0]))
    q = np.ascontiguousarray(q[order])
    h.update(tag + b'1')
    h.update(q.shape[0].to_bytes(4, 'little', signed=False))
    h.update(q.tobytes())


def _geometry_digest(geom: FaceGeometry, resolution: int, smoothing: float | None, padding: int | None) -> tuple:
    """对脸部顶点、拓扑、UV 及眼口辅助点生成轻量稳定摘要，用作内存缓存键。"""
    h = hashlib.blake2b(digest_size=16)
    v = np.ascontiguousarray(np.round(geom.verts_world, 4), dtype=np.float32)
    t = np.ascontiguousarray(geom.triangles, dtype=np.int32)
    u = np.ascontiguousarray(np.round(geom.uvs, 4), dtype=np.float32)
    h.update(v.shape[0].to_bytes(4, 'little', signed=False))
    h.update(t.shape[0].to_bytes(4, 'little', signed=False))
    h.update(v.tobytes())
    h.update(t.tobytes())
    h.update(u.tobytes())
    if geom.head_forward is not None:
        h.update(np.round(np.asarray(geom.head_forward, dtype=np.float32), 3).tobytes())
    if geom.head_up is not None:
        h.update(np.round(np.asarray(geom.head_up, dtype=np.float32), 3).tobytes())
    _hash_aux_points(h, b'E', geom.eye_points_world)
    _hash_aux_points(h, b'M', geom.mouth_points_world)
    return (
        h.hexdigest(),
        int(resolution),
        None if smoothing is None else round(float(smoothing), 3),
        None if padding is None else int(padding),
    )


def _infer_armature_head_axes(mesh_obj):
    """若物体绑定了骨架，尝试读取头骨静置世界朝向作为辅助提示（失败返回 None）。"""
    if bpy is None or mesh_obj is None:
        return None, None
    arm = None
    try:
        arm = mesh_obj.find_armature()
    except Exception:
        arm = None
    if arm is None:
        parent = getattr(mesh_obj, 'parent', None)
        if parent is not None and getattr(parent, 'type', None) == 'ARMATURE':
            arm = parent
    if arm is None or not getattr(getattr(arm, 'data', None), 'bones', None):
        return None, None
    bones = arm.data.bones
    hb = None
    for exact in ('頭', '头', 'Head', 'head', 'Bip001 Head', 'cf_J_Head', 'J_Bip_C_Head', 'mixamorig:Head'):
        if exact in bones:
            hb = bones[exact]
            break
    if hb is None:
        for b in bones:
            low = b.name.lower()
            if (('頭' in b.name) or ('头' in b.name) or ('head' in low)) and not any(
                ex in low for ex in ('end', 'hair', 'hat', 'ribbon', 'acc')
            ):
                hb = b
                break
    if hb is None:
        return None, None
    try:
        rot = arm.matrix_world.to_3x3()
        head_up = rot @ (hb.tail_local - hb.head_local)
        if head_up.length > 1e-6:
            head_up.normalize()
            return None, (float(head_up.x), float(head_up.y), float(head_up.z))
    except Exception:
        pass
    return None, None


def extract_face_geometry_from_meshes(
    mesh_parts,
    face_material=None,
    *,
    face_mat_pointers=None,
    uv_layer_name: str | None = None,
    head_forward=None,
    head_up=None,
) -> FaceGeometry | None:
    """从 Blender 网格对象（单物体或多拆件）只读提取脸部 3D 顶点、法线与当前激活 UV。

    绝不修改或新建任何 UV 层，不新建灯光/空物体，也不改变修改器状态。
    """
    if mesh_parts is None:
        return None
    if hasattr(mesh_parts, 'data'):
        objects = [mesh_parts]
    else:
        objects = [ob for ob in mesh_parts if ob is not None]
    if not objects:
        return None

    ptrs = set(face_mat_pointers or ())
    if face_material is not None and hasattr(face_material, 'as_pointer'):
        ptrs.add(face_material.as_pointer())

    verts_w: list[tuple[float, float, float]] = []
    tri_vi: list[tuple[int, int, int]] = []
    tri_uv: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    tri_nrms: list[tuple[float, float, float]] = []
    eye_pts: list[tuple[float, float, float]] = []
    mouth_pts: list[tuple[float, float, float]] = []

    inferred_fwd = head_forward
    inferred_up = head_up
    chosen_uv_name = ''

    for ob in objects:
        if ob is None:
            continue
        if getattr(ob, 'type', 'MESH') != 'MESH':
            continue
        mesh = getattr(ob, 'data', None)
        if mesh is None or not getattr(mesh, 'polygons', None):
            continue

        mats = list(getattr(mesh, 'materials', ()) or ())
        if ptrs or face_material is not None:
            wanted_slots = set()
            for idx, m in enumerate(mats):
                if m is None:
                    continue
                if m is face_material or (hasattr(m, 'as_pointer') and m.as_pointer() in ptrs):
                    wanted_slots.add(idx)
        else:
            wanted_slots = None

        # 独立收集当前物体的辅助眼部/口腔材质槽 3D 顶点（分材质拆分后眼/口常位于无脸槽物体上）
        eye_slots = set()
        mouth_slots = set()
        for si, m in enumerate(mats):
            if m is None or (wanted_slots is not None and si in wanted_slots):
                continue
            low = getattr(m, 'name', '').lower()
            if any(k in low for k in _EYE_AUX_KW) and not any(k in low for k in _EYE_AUX_EXCLUDE):
                eye_slots.add(si)
            elif any(k in low for k in _MOUTH_AUX_KW) and not any(k in low for k in _MOUTH_AUX_EXCLUDE):
                mouth_slots.add(si)

        has_face = wanted_slots is None or bool(wanted_slots)
        if not has_face and not eye_slots and not mouth_slots:
            continue

        mw = getattr(ob, 'matrix_world', None)
        rot_m = mw.to_3x3() if mw is not None and hasattr(mw, 'to_3x3') else None
        mesh_verts = mesh.vertices

        eye_vi: set[int] = set()
        mouth_vi: set[int] = set()

        uv_data = None
        if has_face:
            uv_layers = getattr(mesh, 'uv_layers', None)
            if uv_layers:
                uv_layer = uv_layers.get(uv_layer_name) if (uv_layer_name and hasattr(uv_layers, 'get')) else None
                if uv_layer is None:
                    # 优先选用渲染活动层，避免编辑 UV 与最终渲染 UV 不一致导致遮罩错位
                    try:
                        uv_layer = next((u for u in uv_layers if getattr(u, 'active_render', False)), None)
                    except TypeError:
                        uv_layer = None
                if uv_layer is None:
                    uv_layer = getattr(uv_layers, 'active', None)
                if uv_layer is None and len(uv_layers) > 0:
                    uv_layer = uv_layers[0]
                if uv_layer is not None:
                    uv_data = uv_layer.data
                    if not chosen_uv_name:
                        chosen_uv_name = str(getattr(uv_layer, 'name', '') or '')

        if uv_data is not None and inferred_up is None:
            f_hint, u_hint = _infer_armature_head_axes(ob)
            if inferred_fwd is None and f_hint is not None:
                inferred_fwd = f_hint
            if u_hint is not None:
                inferred_up = u_hint

        v_map: dict[int, int] = {}

        for poly in mesh.polygons:
            mi = getattr(poly, 'material_index', 0)
            if wanted_slots is not None and mi not in wanted_slots:
                if mi in eye_slots:
                    eye_vi.update(poly.vertices)
                elif mi in mouth_slots:
                    mouth_vi.update(poly.vertices)
                continue
            if uv_data is None:
                continue
            v_idxs = list(poly.vertices)
            l_idxs = list(poly.loop_indices)
            if len(v_idxs) < 3 or len(l_idxs) != len(v_idxs):
                continue

            p_nrm = getattr(poly, 'normal', None)
            if p_nrm is not None:
                nw = (rot_m @ p_nrm) if rot_m is not None else p_nrm
                nx, ny_, nz = float(nw[0]), float(nw[1]), float(nw[2])
                nl = math.sqrt(nx * nx + ny_ * ny_ + nz * nz)
                n_tuple = (nx / nl, ny_ / nl, nz / nl) if nl > 1e-8 else (0.0, 0.0, 0.0)
            else:
                n_tuple = (0.0, 0.0, 0.0)

            local_v = []
            local_uv = []
            for vi, li in zip(v_idxs, l_idxs):
                nv = v_map.get(vi)
                if nv is None:
                    nv = len(verts_w)
                    v_map[vi] = nv
                    co = mesh_verts[vi].co
                    wco = (mw @ co) if mw is not None else co
                    verts_w.append((float(wco[0]), float(wco[1]), float(wco[2])))
                local_v.append(nv)
                uv_co = uv_data[li].uv
                local_uv.append((float(uv_co[0]), float(uv_co[1])))

            for k in range(1, len(local_v) - 1):
                tri_vi.append((local_v[0], local_v[k], local_v[k + 1]))
                tri_uv.append((local_uv[0], local_uv[k], local_uv[k + 1]))
                tri_nrms.append(n_tuple)

        for vi in eye_vi:
            co = mesh_verts[vi].co
            wco = (mw @ co) if mw is not None else co
            eye_pts.append((float(wco[0]), float(wco[1]), float(wco[2])))
        for vi in mouth_vi:
            co = mesh_verts[vi].co
            wco = (mw @ co) if mw is not None else co
            mouth_pts.append((float(wco[0]), float(wco[1]), float(wco[2])))

    if len(verts_w) < _MIN_VERTICES or len(tri_vi) < _MIN_TRIANGLES:
        return None

    return FaceGeometry(
        verts_world=np.asarray(verts_w, dtype=np.float64),
        triangles=np.asarray(tri_vi, dtype=np.int32),
        uvs=np.asarray(tri_uv, dtype=np.float64),
        poly_normals=np.asarray(tri_nrms, dtype=np.float64),
        head_forward=inferred_fwd,
        head_up=inferred_up,
        eye_points_world=np.asarray(eye_pts, dtype=np.float64) if len(eye_pts) >= 6 else None,
        mouth_points_world=np.asarray(mouth_pts, dtype=np.float64) if len(mouth_pts) >= 6 else None,
        uv_layer_name=chosen_uv_name,
    )


def _normalize_uvs_with_transform(uvs: np.ndarray) -> tuple[np.ndarray, dict] | tuple[None, None]:
    """在内存副本中将 UDIM 整数偏移归一到 [0, 1] 并返回精确采样变换；不修改源网格 UV。"""
    out = np.asarray(uvs, dtype=np.float64).copy()
    if out.ndim != 3 or out.shape[1:] != (3, 2) or len(out) == 0:
        return None, None
    if not np.isfinite(out).all():
        return None, None
    u_min, u_max = float(out[..., 0].min()), float(out[..., 0].max())
    v_min, v_max = float(out[..., 1].min()), float(out[..., 1].max())
    if (u_max - u_min) < 1e-4 or (v_max - v_min) < 1e-4:
        return None, None
    offset_u = 0.0
    offset_v = 0.0
    wrap_u = False
    wrap_v = False
    if u_min < -0.01 or u_max > 1.01:
        offset_u = float(math.floor(u_min))
        out[..., 0] -= offset_u
    if v_min < -0.01 or v_max > 1.01:
        offset_v = float(math.floor(v_min))
        out[..., 1] -= offset_v
    if float(out[..., 0].min()) < -0.01 or float(out[..., 0].max()) > 1.01:
        out[..., 0] = np.mod(out[..., 0], 1.0)
        wrap_u = True
    if float(out[..., 1].min()) < -0.01 or float(out[..., 1].max()) > 1.01:
        out[..., 1] = np.mod(out[..., 1], 1.0)
        wrap_v = True
    transform = {
        'offset_u': offset_u,
        'offset_v': offset_v,
        'wrap_u': wrap_u,
        'wrap_v': wrap_v,
    }
    return out, transform


def _normalize_uvs_in_memory(uvs: np.ndarray) -> np.ndarray | None:
    """兼容旧调用：仅返回归一到 [0, 1] 的 UV 数组。"""
    out, _ = _normalize_uvs_with_transform(uvs)
    return out


def align_face_geometry(geom: FaceGeometry) -> AlignedFace | None:
    """自动建立脸部正交局部坐标系（兼容任意导入角度）并输出归一化 3D 投影坐标。"""
    if geom is None:
        return None
    verts = np.asarray(geom.verts_world, dtype=np.float64)
    tris = np.asarray(geom.triangles, dtype=np.int32)
    if verts.ndim != 2 or verts.shape[1] != 3 or len(verts) < _MIN_VERTICES:
        return None
    if tris.ndim != 2 or tris.shape[1] != 3 or len(tris) < _MIN_TRIANGLES:
        return None
    if not np.isfinite(verts).all():
        return None
    if int(tris.min()) < 0 or int(tris.max()) >= len(verts):
        return None

    uvs, uv_transform = _normalize_uvs_with_transform(geom.uvs)
    if uvs is None or len(uvs) != len(tris):
        return None

    # 计算三角形面积加权法线（优先使用几何叉积面积权重，兼顾输入多边形法线方向）
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    cross_vec = np.cross(v1 - v0, v2 - v0)
    area2 = np.linalg.norm(cross_vec, axis=1)
    valid_tri = area2 > 1e-12
    if int(valid_tri.sum()) < _MIN_TRIANGLES:
        return None

    tri_nrm = np.zeros_like(cross_vec)
    tri_nrm[valid_tri] = cross_vec[valid_tri] / area2[valid_tri, None]

    # 若调用方提供了显式多边形法线，用它校验整体朝向符号（兼容绕序反向的导入网格）
    if geom.poly_normals is not None and len(geom.poly_normals) == len(tris):
        pn = np.asarray(geom.poly_normals, dtype=np.float64)
        pn_len = np.linalg.norm(pn, axis=1)
        has_pn = valid_tri & (pn_len > 1e-6)
        if int(has_pn.sum()) >= _MIN_TRIANGLES:
            dots = np.sum(tri_nrm[has_pn] * (pn[has_pn] / pn_len[has_pn, None]), axis=1)
            if float(np.median(dots)) < 0.0:
                tri_nrm = -tri_nrm
                cross_vec = -cross_vec

    # 确定向上参考向量（默认 +Z；若提供了 head_up 则优先采用）
    world_up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if geom.head_up is not None:
        up_ref = _normalize(np.asarray(geom.head_up, dtype=np.float64), world_up)
    else:
        up_ref = world_up

    # 确定正面朝向 forward（支持任意水平/空间导入角度）
    if geom.head_forward is not None:
        raw_fwd = _normalize(np.asarray(geom.head_forward, dtype=np.float64), np.array([0.0, -1.0, 0.0]))
    else:
        avg_n = cross_vec[valid_tri].sum(axis=0)
        raw_fwd = _normalize(avg_n, np.array([0.0, -1.0, 0.0]))

    # 将 forward 投影到垂直于 up_ref 的水平面（消除抬头/低头仰角偏差）
    horiz = raw_fwd - float(np.dot(raw_fwd, up_ref)) * up_ref
    hlen = float(np.linalg.norm(horiz))
    if hlen > 0.20:
        forward = horiz / hlen
    else:
        # 极端情况：人脸法线几乎平行于默认 +Z（例如模型仰躺），重选参考上向量
        alt_up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        if abs(float(np.dot(raw_fwd, alt_up))) > 0.9:
            alt_up = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        up_ref = alt_up
        forward = raw_fwd

    # 仅在极接近正交主轴（< ~5.7°）时做微幅吸附，任意旋转角（如 30°/45°/135°）保持精确朝向
    if geom.head_forward is None and abs(float(np.dot(up_ref, world_up))) > 0.99:
        if abs(forward[1]) > 0.995 and abs(forward[0]) < 0.10:
            forward = np.array([0.0, -1.0 if forward[1] < 0.0 else 1.0, 0.0], dtype=np.float64)
        elif abs(forward[0]) > 0.995 and abs(forward[1]) < 0.10:
            forward = np.array([1.0 if forward[0] > 0.0 else -1.0, 0.0, 0.0], dtype=np.float64)

    # 观众正视角色时的屏幕右方向：right = up × forward
    # 验证：up=(0,0,1), forward=(0,-1,0) -> right=(+1,0,0)（屏幕右侧 / 角色左脸）
    right = np.cross(up_ref, forward)
    right = _normalize(right, np.array([1.0, 0.0, 0.0], dtype=np.float64))
    up = _normalize(np.cross(forward, right), up_ref)

    basis = np.stack([right, up, forward], axis=1)  # (3, 3)
    local_v = verts @ basis

    x_min, x_max = float(local_v[:, 0].min()), float(local_v[:, 0].max())
    y_min, y_max = float(local_v[:, 1].min()), float(local_v[:, 1].max())
    z_min, z_max = float(local_v[:, 2].min()), float(local_v[:, 2].max())
    width = x_max - x_min
    height = y_max - y_min
    if width < 1e-5 or height < 1e-5:
        return None

    local_center = np.array(
        [0.5 * (x_min + x_max), 0.5 * (y_min + y_max), 0.5 * (z_min + z_max)],
        dtype=np.float64,
    )
    world_center = local_center @ basis.T
    span_max = max(width, height)

    norm_v = np.empty_like(local_v)
    norm_v[:, 0] = (local_v[:, 0] - local_center[0]) / width + 0.5
    norm_v[:, 1] = (local_v[:, 1] - local_center[1]) / height + 0.5
    norm_v[:, 2] = (local_v[:, 2] - local_center[2]) / span_max

    projected = norm_v[tris]  # (T, 3, 3)
    fn_local = tri_nrm @ basis

    def _proj_aux(w_pts):
        if w_pts is None or len(w_pts) == 0:
            return None
        loc = (np.asarray(w_pts, dtype=np.float64) - world_center) @ basis
        loc[:, 0] = loc[:, 0] / width + 0.5
        loc[:, 1] = loc[:, 1] / height + 0.5
        loc[:, 2] = loc[:, 2] / span_max
        return loc

    alignment = {
        'center': world_center.tolist(),
        'right': right.tolist(),
        'up': up.tolist(),
        'forward': forward.tolist(),
        'width': float(width),
        'height': float(height),
    }
    return AlignedFace(
        alignment=alignment,
        triangles=tris,
        projected=projected,
        uvs=uvs,
        face_normals_local=fn_local,
        eye_points_proj=_proj_aux(geom.eye_points_world),
        mouth_points_proj=_proj_aux(geom.mouth_points_world),
        uv_transform=uv_transform,
    )


def _detect_eye_bounds(aligned: AlignedFace, ny: float, z_nose: float) -> dict:
    """多级眼眶定位：1) 拓扑开放眼洞环；2) 辅助眼部网格投影；3) 3D 眼眶凹陷深度检测；4) 比例兜底。"""
    tris = aligned.triangles
    pts = aligned.projected.reshape(-1, 3)
    n_verts = int(tris.max()) + 1 if len(tris) else 0
    v_proj = np.zeros((n_verts, 3), dtype=np.float64)
    if n_verts > 0:
        v_proj[tris.ravel()] = pts

    # 1 级：左右眼洞拓扑开放边界连通环（参考 Anime-Face-SDF-Baker face_detect.py）
    if len(tris) > 0:
        all_e = np.vstack((
            np.sort(tris[:, [0, 1]], axis=1),
            np.sort(tris[:, [1, 2]], axis=1),
            np.sort(tris[:, [2, 0]], axis=1),
        ))
        uniq_e, cnts = np.unique(all_e, axis=0, return_counts=True)
        b_edges = uniq_e[cnts == 1]
        if len(b_edges) > 0:
            adj = defaultdict(list)
            for u_idx, v_idx in b_edges:
                iu, iv = int(u_idx), int(v_idx)
                adj[iu].append(iv)
                adj[iv].append(iu)
            vis_v = set()
            left_loops, right_loops = [], []
            for sv in adj:
                if sv in vis_v:
                    continue
                q = deque([sv])
                vis_v.add(sv)
                comp = []
                while q:
                    cur = q.popleft()
                    comp.append(cur)
                    for nb in adj[cur]:
                        if nb not in vis_v:
                            vis_v.add(nb)
                            q.append(nb)
                if len(comp) < 8:
                    continue
                cp = v_proj[comp]
                x0, x1 = float(cp[:, 0].min()), float(cp[:, 0].max())
                y0, y1 = float(cp[:, 1].min()), float(cp[:, 1].max())
                zm = float(np.median(cp[:, 2]))
                lw, lh = x1 - x0, y1 - y0
                if lw < 0.06 or lw > 0.36 or lh < 0.04 or lh > 0.30:
                    continue
                if (lh / max(lw, 1e-5)) < 0.22:
                    continue
                if zm < z_nose - 0.25 or y0 < ny + 0.01 or y1 > 0.85:
                    continue
                cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                item = {'pts': cp[:, :2], 'x0': x0, 'x1': x1, 'y0': y0, 'y1': y1, 'cx': cx, 'cy': cy, 'h': lh}
                if 0.13 <= cx <= 0.44 and x1 < 0.485:
                    left_loops.append(item)
                elif 0.56 <= cx <= 0.87 and x0 > 0.515:
                    right_loops.append(item)

            best_loop_pts = None
            best_pair_sc = -1e9
            for ll in left_loops:
                for rl in right_loops:
                    sym_x = abs((ll['cx'] + rl['cx']) - 1.0)
                    sym_y = abs(ll['cy'] - rl['cy'])
                    sym_h = abs(ll['h'] - rl['h'])
                    if sym_x > 0.06 or sym_y > 0.05 or sym_h > 0.05:
                        continue
                    avg_h = 0.5 * (ll['h'] + rl['h'])
                    avg_y0 = 0.5 * (ll['y0'] + rl['y0'])
                    sc = avg_h * 8.0 - max(0.0, avg_y0 - (ny + 0.08)) * 3.0 - (sym_x + sym_y) * 4.0
                    if sc > best_pair_sc:
                        best_pair_sc = sc
                        rm = rl['pts'].copy()
                        rm[:, 0] = 1.0 - rm[:, 0]
                        best_loop_pts = np.vstack((ll['pts'], rm))

            if best_loop_pts is not None and len(best_loop_pts) >= 12:
                eye_x_out = float(np.percentile(best_loop_pts[:, 0], 4))
                eye_x_in = float(np.percentile(best_loop_pts[:, 0], 96))
                eye_bot_y = float(np.percentile(best_loop_pts[:, 1], 4))
                eye_top_y = float(np.percentile(best_loop_pts[:, 1], 96))
                if (eye_x_in - eye_x_out) >= 0.07 and (eye_top_y - eye_bot_y) >= 0.03:
                    return {
                        'eye_x_out': eye_x_out,
                        'eye_x_in': eye_x_in,
                        'eye_bot_y': eye_bot_y,
                        'eye_top_y': eye_top_y,
                        'src': f'eye_loop({len(best_loop_pts)}v)',
                    }

    # 2 级：辅助眼部材质槽 3D 顶点投影
    if aligned.eye_points_proj is not None and len(aligned.eye_points_proj) >= 6:
        ep = aligned.eye_points_proj
        lp = ep[(ep[:, 0] > 0.12) & (ep[:, 0] < 0.46) & (ep[:, 1] > ny + 0.01) & (ep[:, 1] < 0.85)]
        rp = ep[(ep[:, 0] > 0.54) & (ep[:, 0] < 0.88) & (ep[:, 1] > ny + 0.01) & (ep[:, 1] < 0.85)]
        comb = []
        if len(lp) >= 4:
            comb.append(lp[:, :2])
        if len(rp) >= 4:
            rm = rp[:, :2].copy()
            rm[:, 0] = 1.0 - rm[:, 0]
            comb.append(rm)
        if comb:
            c_pts = np.vstack(comb)
            x_out = float(np.percentile(c_pts[:, 0], 8))
            x_in = float(np.percentile(c_pts[:, 0], 92))
            y_bot = float(np.percentile(c_pts[:, 1], 8))
            y_top = float(np.percentile(c_pts[:, 1], 92))
            if (x_in - x_out) >= 0.07 and (y_top - y_bot) >= 0.03:
                return {
                    'eye_x_out': x_out,
                    'eye_x_in': x_in,
                    'eye_bot_y': y_bot,
                    'eye_top_y': y_top,
                    'src': 'eye_aux',
                }

    # 3 级：无缝闭合脸网格的 3D 眼窝凹陷深度检测
    front_v = v_proj[v_proj[:, 2] > z_nose - 0.35] if len(v_proj) else pts
    y_lo = ny + 0.035
    y_hi = min(0.86, ny + 0.34)
    left_zone = front_v[
        (front_v[:, 0] > 0.14) & (front_v[:, 0] < 0.44)
        & (front_v[:, 1] > y_lo) & (front_v[:, 1] < y_hi)
    ]
    right_zone = front_v[
        (front_v[:, 0] > 0.56) & (front_v[:, 0] < 0.86)
        & (front_v[:, 1] > y_lo) & (front_v[:, 1] < y_hi)
    ]
    if len(left_zone) >= 12 and len(right_zone) >= 12:
        # 把右半脸镜像到左侧合并，对每个点估算无眼窝曲面基准（用多项式拟合 z(x, y)），正残差即眼窝凹陷深度
        rz_m = right_zone.copy()
        rz_m[:, 0] = 1.0 - rz_m[:, 0]
        ez = np.vstack((left_zone, rz_m))
        dx = ez[:, 0] - 0.5
        dy = ez[:, 1] - ny
        design = np.column_stack((np.ones(len(ez)), dx, dy, dx * dx, dx * dy, dy * dy))
        try:
            coeff, *_ = np.linalg.lstsq(design, ez[:, 2], rcond=None)
            z_fit = design @ coeff
            # 眼窝凹陷：真实 z 显著低于平滑拟合曲面
            concavity = z_fit - ez[:, 2]
            thr = max(float(np.percentile(concavity, 82)), 0.008)
            socket_pts = ez[concavity >= thr]
            if len(socket_pts) >= 6:
                x_out = float(np.clip(np.percentile(socket_pts[:, 0], 10), 0.14, 0.34))
                x_in = float(np.clip(np.percentile(socket_pts[:, 0], 90), x_out + 0.075, 0.45))
                y_bot = float(np.clip(np.percentile(socket_pts[:, 1], 12), ny + 0.035, 0.72))
                y_top = float(np.clip(np.percentile(socket_pts[:, 1], 88), y_bot + 0.04, 0.85))
                return {
                    'eye_x_out': x_out,
                    'eye_x_in': x_in,
                    'eye_bot_y': y_bot,
                    'eye_top_y': y_top,
                    'src': f'eye_concavity({len(socket_pts)}v)',
                }
        except np.linalg.LinAlgError:
            pass

    # 4 级：标准比例兜底
    return {
        'eye_x_out': 0.175,
        'eye_x_in': 0.375,
        'eye_bot_y': float(np.clip(ny + 0.062, 0.30, 0.60)),
        'eye_top_y': float(np.clip(ny + 0.185, 0.42, 0.76)),
        'src': 'eye_fallback',
    }


def _detect_mouth_and_lip_y(aligned: AlignedFace, ny: float, z_nose: float, chin_y: float):
    """三级嘴缝与下唇阴影中心定位。"""
    tris = aligned.triangles
    pts = aligned.projected.reshape(-1, 3)
    n_verts = int(tris.max()) + 1 if len(tris) else 0
    v_proj = np.zeros((n_verts, 3), dtype=np.float64)
    if n_verts > 0:
        v_proj[tris.ravel()] = pts

    mouth_y = None
    mouth_bottom_y = None
    mouth_width = None
    source_tag = 'ratio_fallback'

    # 1 级：拓扑开放边界边（嘴缝环）
    if len(tris) > 0:
        all_e = np.vstack((
            np.sort(tris[:, [0, 1]], axis=1),
            np.sort(tris[:, [1, 2]], axis=1),
            np.sort(tris[:, [2, 0]], axis=1),
        ))
        uniq_e, cnts = np.unique(all_e, axis=0, return_counts=True)
        b_edges = uniq_e[cnts == 1]
        if len(b_edges) > 0:
            mids = 0.5 * (v_proj[b_edges[:, 0]] + v_proj[b_edges[:, 1]])
            m_mask = (
                (np.abs(mids[:, 0] - 0.5) < 0.068)
                & (mids[:, 1] > max(0.04, chin_y + 0.015))
                & (mids[:, 1] < ny - 0.042)
                & (mids[:, 2] > z_nose - 0.16)
            )
            cand = mids[m_mask]
            if len(cand) >= 4 and int((np.abs(cand[:, 0] - 0.5) < 0.035).sum()) >= 2:
                in_band = cand[(cand[:, 1] >= ny - 0.22) & (cand[:, 1] <= ny - 0.052)]
                if len(in_band) >= 4:
                    cand = in_band
                ys_c = cand[:, 1]
                best_peak_y = float(np.median(ys_c))
                best_cnt = -1
                for y_probe in ys_c:
                    in_win = cand[np.abs(ys_c - y_probe) <= 0.012]
                    if len(in_win) > best_cnt and int((np.abs(in_win[:, 0] - 0.5) < 0.035).sum()) >= 2:
                        best_cnt = len(in_win)
                        best_peak_y = float(np.median(in_win[:, 1]))
                cluster = cand[np.abs(ys_c - best_peak_y) <= 0.015]
                if len(cluster) >= 4:
                    mouth_y = float(np.median(cluster[:, 1]))
                    mouth_bottom_y = max(mouth_y - 0.012, float(np.percentile(cluster[:, 1], 15)))
                    mouth_width = float(np.percentile(cluster[:, 0], 95) - np.percentile(cluster[:, 0], 5))
                    source_tag = f'topo_boundary({len(cluster)}e)'

    # 2 级：辅助口腔/唇材质槽投影
    if mouth_y is None and aligned.mouth_points_proj is not None and len(aligned.mouth_points_proj) >= 6:
        mp = aligned.mouth_points_proj
        z_thr = float(np.percentile(mp[:, 2], 70))
        front_p = mp[mp[:, 2] >= z_thr]
        if len(front_p) < 3:
            front_p = mp
        px_med = float(np.median(front_p[:, 0]))
        py_med = float(np.median(front_p[:, 1]))
        if abs(px_med - 0.5) <= 0.085 and max(0.04, ny - 0.24) <= py_med <= ny - 0.050:
            mouth_y = py_med
            py_bot = float(np.percentile(front_p[:, 1], 25))
            mouth_bottom_y = min(mouth_y, max(mouth_y - 0.008, py_bot))
            source_tag = 'mouth_aux'

    # 3 级：中轴 3D 深度凹槽
    if mouth_y is None:
        c_line = pts[(np.abs(pts[:, 0] - 0.5) < 0.032) & (pts[:, 2] > z_nose - 0.18)]
        bins_y, bins_z = [], []
        step_y = 0.008
        y_cur = max(chin_y + 0.022, ny - 0.22)
        y_end = ny - 0.055
        while y_cur < y_end:
            bm = (c_line[:, 1] >= y_cur) & (c_line[:, 1] < y_cur + step_y)
            if int(bm.sum()) >= 3:
                bins_y.append(y_cur + 0.5 * step_y)
                bins_z.append(float(np.median(c_line[bm, 2])))
            y_cur += step_y
        if len(bins_y) >= 5:
            by, bz = np.array(bins_y), np.array(bins_z)
            best_dip, best_y = 0.0, None
            for i in range(2, len(by) - 2):
                dip = 0.5 * (bz[i - 2] + bz[i + 2]) - bz[i]
                if dip > best_dip and max(chin_y + 0.028, ny - 0.20) <= by[i] <= (ny - 0.065):
                    best_dip = dip
                    best_y = float(by[i])
            if best_y is not None and best_dip > 0.0020:
                mouth_y = best_y
                mouth_bottom_y = best_y
                source_tag = 'depth_dip'

    if mouth_y is None:
        face_lower = max(0.11, ny - chin_y)
        mouth_y = chin_y + face_lower * 0.45
        mouth_bottom_y = mouth_y
        source_tag = 'ratio_fallback'

    d_nm = max(0.075, ny - mouth_y)
    lip_offset = float(np.clip(d_nm * 0.175, 0.0192, 0.0222))
    lip_y = mouth_bottom_y - lip_offset

    c_chin = pts[(np.abs(pts[:, 0] - 0.5) < 0.032) & (pts[:, 2] > z_nose - 0.22)]
    true_chin_y = float(np.percentile(c_chin[:, 1], 2)) if len(c_chin) > 10 else chin_y
    true_chin_y = min(true_chin_y, chin_y)
    lip_y = float(np.clip(lip_y, max(0.030, true_chin_y + 0.016), mouth_bottom_y - 0.0185))
    mouth_y = float(np.clip(mouth_y, lip_y + 0.0185, ny - 0.048))

    return mouth_y, mouth_bottom_y, lip_y, mouth_width, source_tag


def detect_face_landmarks(aligned: AlignedFace) -> dict:
    """从归一化 3D 脸部几何自动推断鼻尖、眼眶、嘴唇、下巴与脸宽比例地标。"""
    pts = aligned.projected.reshape(-1, 3)
    front_pts = pts[pts[:, 2] > -0.02]
    if len(front_pts) < 50:
        front_pts = pts

    px_min, px_max = float(front_pts[:, 0].min()), float(front_pts[:, 0].max())
    x_span = max(0.45, px_max - px_min)
    sx_ratio = float(np.clip(x_span / 0.914, 0.56, 1.00))

    # 鼻尖定位：优先中庭局部前凸最高 Z（兼顾完整头部网格 y∈(0.18, 0.46) 与无额头纯前脸网格 y∈(0.18, 0.56)）
    c_mid = (np.abs(pts[:, 0] - 0.5) < 0.048) & (pts[:, 1] > 0.18) & (pts[:, 1] < 0.56)
    if np.any(c_mid):
        c_idx = np.where(c_mid)[0]
        bi = c_idx[int(np.argmax(pts[c_idx, 2]))]
        ny_raw = float(pts[bi, 1])
        # 若最高点落在高额头区（> 0.50），检查中庭 (0.18, 0.44) 是否存在显著鼻尖凸起以防额头误判
        if ny_raw > 0.50:
            c_low = (np.abs(pts[:, 0] - 0.5) < 0.048) & (pts[:, 1] > 0.18) & (pts[:, 1] < 0.44)
            if np.any(c_low):
                cl_idx = np.where(c_low)[0]
                bi_low = cl_idx[int(np.argmax(pts[cl_idx, 2]))]
                if float(pts[bi_low, 2]) >= float(pts[bi, 2]) - 0.04:
                    bi = bi_low
                    ny_raw = float(pts[bi, 1])
        ny = float(np.clip(ny_raw, 0.19, 0.54))
        z_nose = float(pts[bi, 2])
    else:
        ny = 0.34
        z_nose = float(front_pts[:, 2].max()) if len(front_pts) else 0.25

    c_line = pts[(np.abs(pts[:, 0] - 0.5) < 0.036) & (pts[:, 2] > z_nose - 0.22)]
    chin_y = float(np.percentile(c_line[:, 1], 3)) if len(c_line) > 10 else 0.05
    chin_y = float(np.clip(chin_y, 0.025, ny - 0.10))

    mouth_y, mouth_bottom_y, lip_y, mouth_width, mouth_src = _detect_mouth_and_lip_y(aligned, ny, z_nose, chin_y)
    eye_info = _detect_eye_bounds(aligned, ny, z_nose)

    return {
        'ny': round(ny, 4),
        'z_nose': round(z_nose, 4),
        'chin_y': round(chin_y, 4),
        'sx_ratio': round(sx_ratio, 4),
        'x_span': round(x_span, 4),
        'mouth_y': round(mouth_y, 4),
        'mouth_bottom_y': round(mouth_bottom_y, 4),
        'mouth_width': round(mouth_width, 4) if mouth_width is not None else None,
        'lip_y': round(lip_y, 4),
        'mouth_src': mouth_src,
        'eye_x_out': round(float(eye_info['eye_x_out']), 4),
        'eye_x_in': round(float(eye_info['eye_x_in']), 4),
        'eye_bot_y': round(float(eye_info['eye_bot_y']), 4),
        'eye_top_y': round(float(eye_info['eye_top_y']), 4),
        'eye_src': eye_info['src'],
    }


def mirror_contour_x(contour: dict) -> dict:
    """沿中轴 x=0.5 镜像单条轮廓，生成 RTL 反向扫描轮廓。"""
    pts = []
    for p in contour.get('points', ()):
        co = p['co']
        l_h = p.get('left', (0.0, 0.0))
        r_h = p.get('right', (0.0, 0.0))
        pts.append({
            'co': (1.0 - float(co[0]), float(co[1])),
            'mode': p.get('mode', 'AUTO'),
            'left': (-float(r_h[0]), float(r_h[1])),
            'right': (-float(l_h[0]), float(l_h[1])),
        })
    if contour.get('closed', False):
        pts.reverse()
    return {
        'name': contour.get('name', ''),
        'closed': bool(contour.get('closed', False)),
        'operation': contour.get('operation', 'ADD'),
        'enabled': bool(contour.get('enabled', True)),
        'points': pts,
    }


def build_sweep_keyframes(aligned: AlignedFace, landmarks: dict) -> tuple[list[dict], list[dict], dict]:
    """合成覆盖 LTR 与 RTL 的 13 帧矢量扫影轮廓（主边界 + 眼角倒三角 + 水滴鼻影 + 下唇阴影）。"""
    ny = float(landmarks['ny'])
    chin_y = float(landmarks['chin_y'])
    sx_ratio = float(landmarks['sx_ratio'])
    xs_scale = 0.92 * sx_ratio
    mouth_y = float(landmarks['mouth_y'])
    mouth_bottom_y = float(landmarks['mouth_bottom_y'])
    lip_y = float(landmarks['lip_y'])
    mouth_width = landmarks.get('mouth_width')

    eye_bot = float(landmarks['eye_bot_y'])
    eye_top = float(landmarks['eye_top_y'])
    eye_x_out = float(landmarks['eye_x_out'])
    eye_x_in = float(landmarks['eye_x_in'])

    lip_gap = max(0.018, mouth_bottom_y - lip_y)
    lip_ry_scale = float(np.clip(lip_gap / 0.0255, 0.76, 0.88))
    if mouth_width is not None and mouth_width > 0.025:
        mw_scale = float(np.clip(mouth_width / 0.088, 0.80, 1.08))
    else:
        mw_scale = max(sx_ratio, 0.90)
    lip_rx_scale = float(np.clip(mw_scale * (0.5 + 0.5 * max(sx_ratio, 0.88)), 0.78, 1.06))

    nsy = ny - 0.0205
    nhy = ny - 0.0085

    y_mid_hi = min(0.72, max(ny + 0.12, eye_top - 0.02))
    y_nose_top = ny + 0.006
    y_under_nose = max(mouth_y + 0.020, min(ny - 0.042, 0.5 * (ny + mouth_y)))
    y_chin = max(0.015, min(chin_y + 0.01, lip_y - 0.042))
    y_levels = [1.23, 0.88, max(0.62, y_mid_hi + 0.06), y_mid_hi, y_nose_top, y_under_nose, mouth_y, y_chin, -0.23]

    def sx(base_xs):
        return [round(0.50 + (x - 0.50) * xs_scale, 4) for x in base_xs]

    def sx_one(x):
        return 0.50 + (x - 0.50) * sx_ratio

    al_w = float(aligned.alignment.get('width', 1.0))
    al_h = max(float(aligned.alignment.get('height', 1.0)), 1e-5)
    aspect_wh = float(np.clip(al_w / al_h, 0.65, 1.80))

    eye_w = max(0.070, eye_x_in - eye_x_out)
    cheek_h = max(0.070, eye_bot - mouth_y)

    eye_gap = float(np.clip(cheek_h * 0.055, 0.0070, 0.0120))
    tri_top_y = float(np.clip(eye_bot - eye_gap, min(eye_bot - eye_gap, mouth_y + cheek_h * 0.88), 0.70))
    safe_inner_x = 0.50 + (0.376 - 0.50) * xs_scale

    min_w = 0.095 * sx_ratio
    max_w = 0.205 * max(sx_ratio, 0.72)
    desired_w = float(np.clip(max(eye_w * 0.90, 0.182 * sx_ratio), min_w, max_w))

    phys_w_est = desired_w * aspect_wh
    raw_h = float(np.clip(cheek_h * 0.60, 0.054, 0.125))
    tri_h = float(np.clip(raw_h, min(raw_h, phys_w_est * 0.58), phys_w_est * 0.66))
    tri_bot_y = max(mouth_y + cheek_h * 0.24, tri_top_y - tri_h)
    tri_h = max(0.048, tri_top_y - tri_bot_y)
    tri_w = float(np.clip(desired_w, tri_h / (0.66 * aspect_wh), tri_h / (0.58 * aspect_wh)))

    eye_cx = 0.5 * (eye_x_out + eye_x_in)
    target_v1 = min(safe_inner_x, max(eye_x_in - 0.01 * eye_w, eye_cx + 0.44 * tri_w))
    v1_x = float(np.clip(target_v1, 0.50 - 0.22 * sx_ratio, safe_inner_x))
    v0_x = max(0.145 * sx_ratio, v1_x - tri_w)
    tri_w = max(0.06, v1_x - v0_x)

    v2_x = v0_x + 0.64 * tri_w
    v0_y = tri_top_y - min(0.019, tri_h * 0.17)
    v1_y = tri_top_y
    v2_y = tri_bot_y
    tri_verts = np.array([[v0_x, v0_y], [v1_x, v1_y], [v2_x, v2_y]], dtype=np.float64)
    tri_anchor = (v0_x + 0.60 * tri_w, tri_top_y - tri_h * 0.28)

    def make_droplet(cx_raw, cy, rx, ry, top_shift_x=0.008, top_pinch=0.72):
        cx = sx_one(cx_raw)
        rx_s = rx * sx_ratio
        ts_s = top_shift_x * sx_ratio
        pts_l = (
            (cx + ts_s, cy + ry * 1.04),
            (cx + rx_s * 0.94, cy + ry * 0.40),
            (cx + rx_s * 0.86, cy - ry * 0.58),
            (cx - ts_s * 0.25, cy - ry * 1.00),
            (cx - rx_s * 0.98, cy - ry * 0.50),
            (cx - rx_s * 0.78 * top_pinch, cy + ry * 0.48),
        )
        return {
            'name': 'Nose Shadow',
            'closed': True,
            'operation': 'ADD',
            'enabled': True,
            'points': [_make_point(x, y) for x, y in pts_l],
        }

    def make_filleted_triangle(scale=1.0, fillet=0.31):
        ax, ay = tri_anchor
        verts = np.array([[ax + (x - ax) * scale, ay + (y - ay) * scale] for x, y in tri_verts], dtype=np.float64)
        pts_l = []
        fillets = (fillet * 0.96, fillet * 1.04, fillet * 1.08)
        for i in range(3):
            p_prev, p_curr, p_next = verts[(i - 1) % 3], verts[i], verts[(i + 1) % 3]
            f = min(0.42, fillets[i])
            a = p_curr + (p_prev - p_curr) * f
            b = p_curr + (p_next - p_curr) * f
            h_a_left = (p_prev - p_curr) * (0.20 * max(0.05, 1.0 - 2.0 * f))
            h_a_right = (p_curr - a) * 0.66
            h_b_left = (p_curr - b) * 0.66
            h_b_right = (p_next - p_curr) * (0.20 * max(0.05, 1.0 - 2.0 * f))
            pts_l.append(_make_point(a[0], a[1], mode='FREE', left=h_a_left, right=h_a_right))
            pts_l.append(_make_point(b[0], b[1], mode='FREE', left=h_b_left, right=h_b_right))
        return {
            'name': 'Under-Eye Triangle',
            'closed': True,
            'operation': 'REMOVE',
            'enabled': True,
            'points': pts_l,
        }

    def make_under_lip_shadow(cx_raw, cy, rx, ry):
        cx = sx_one(cx_raw)
        rx_s = rx * lip_rx_scale
        ry_s = ry * lip_ry_scale
        pts_l = (
            (cx, cy + ry_s * 0.65),
            (cx + rx_s * 0.82, cy + ry_s * 0.48),
            (cx + rx_s * 0.96, cy - ry_s * 0.12),
            (cx + rx_s * 0.55, cy - ry_s * 0.95),
            (cx, cy - ry_s * 1.00),
            (cx - rx_s * 0.62, cy - ry_s * 0.85),
            (cx - rx_s * 0.98, cy - ry_s * 0.08),
            (cx - rx_s * 0.80, cy + ry_s * 0.50),
        )
        return {
            'name': 'Under-Lip Shadow',
            'closed': True,
            'operation': 'ADD',
            'enabled': True,
            'points': [_make_point(x, y) for x, y in pts_l],
        }

    def make_highlight_bean(cx_raw, cy, rx, ry):
        cx = sx_one(cx_raw)
        rx_s = rx * sx_ratio
        pts_l = (
            (cx - rx_s * 0.12, cy + ry * 1.00),
            (cx + rx_s * 0.90, cy + ry * 0.46),
            (cx + rx_s * 0.96, cy - ry * 0.48),
            (cx + rx_s * 0.04, cy - ry * 1.00),
            (cx - rx_s * 0.90, cy - ry * 0.46),
            (cx - rx_s * 0.82, cy + ry * 0.46),
        )
        return {
            'name': 'Nose Highlight',
            'closed': True,
            'operation': 'REMOVE',
            'enabled': True,
            'points': [_make_point(x, y) for x, y in pts_l],
        }

    kf_specs = [
        (0.00, [-0.20] * 9, []),
        (0.09, sx([-0.05, -0.02, 0.02, 0.05, 0.08, 0.11, 0.14, 0.18, 0.16]), []),
        (0.17, sx([0.04, 0.07, 0.10, 0.12, 0.15, 0.18, 0.22, 0.27, 0.25]), [
            make_droplet(0.471, nsy + 0.003, rx=0.018, ry=0.020, top_shift_x=0.006),
            make_under_lip_shadow(0.494, lip_y + 0.001, rx=0.016, ry=0.0065),
        ]),
        (0.26, sx([0.14, 0.17, 0.19, 0.20, 0.215, 0.245, 0.30, 0.35, 0.33]), [
            make_droplet(0.464, nsy, rx=0.033, ry=0.037, top_shift_x=0.010),
            make_under_lip_shadow(0.493, lip_y, rx=0.025, ry=0.0095),
        ]),
        (0.35, sx([0.29, 0.32, 0.36, 0.39, 0.405, 0.395, 0.405, 0.45, 0.44]), [
            make_droplet(0.462, nsy + 0.001, rx=0.039, ry=0.044, top_shift_x=0.011),
            make_under_lip_shadow(0.492, lip_y, rx=0.029, ry=0.0110),
            make_filleted_triangle(scale=1.00, fillet=0.31),
        ]),
        (0.44, sx([0.40, 0.42, 0.45, 0.45, 0.494, 0.494, 0.486, 0.488, 0.482]), [
            make_droplet(0.462, nsy + 0.001, rx=0.040, ry=0.045, top_shift_x=0.011),
            make_under_lip_shadow(0.492, lip_y, rx=0.031, ry=0.0115),
            make_filleted_triangle(scale=0.84, fillet=0.32),
        ]),
        (0.52, sx([0.46, 0.48, 0.505, 0.500, 0.508, 0.518, 0.510, 0.508, 0.502]), [
            make_under_lip_shadow(0.492, lip_y, rx=0.032, ry=0.0120),
            make_filleted_triangle(scale=0.58, fillet=0.33),
        ]),
        (0.58, sx([0.52, 0.535, 0.560, 0.550, 0.538, 0.562, 0.560, 0.548, 0.538]), [
            make_filleted_triangle(scale=0.28, fillet=0.34),
        ]),
        (0.65, sx([0.59, 0.61, 0.635, 0.615, 0.600, 0.618, 0.615, 0.592, 0.582]), [
            make_highlight_bean(0.532, nhy, rx=0.025, ry=0.027),
        ]),
        (0.73, sx([0.69, 0.71, 0.735, 0.710, 0.688, 0.698, 0.688, 0.655, 0.645]), [
            make_highlight_bean(0.531, nhy, rx=0.021, ry=0.023),
        ]),
        (0.82, sx([0.80, 0.82, 0.835, 0.820, 0.798, 0.790, 0.770, 0.730, 0.740]), [
            make_highlight_bean(0.530, nhy, rx=0.015, ry=0.017),
        ]),
        (0.90, sx([0.92, 0.93, 0.94, 0.93, 0.91, 0.89, 0.86, 0.82, 0.86]), []),
        (1.00, [1.20] * 9, []),
    ]

    ltr_frames = []
    rtl_frames = []
    for prog, xs, extras in kf_specs:
        main = {
            'name': 'Main boundary',
            'closed': False,
            'operation': 'ADD',
            'enabled': True,
            'points': [_make_point(x, y) for x, y in zip(xs, y_levels)],
        }
        contours = [main] + list(extras)
        ltr_frames.append({'progress': float(prog), 'contours': contours})
        rtl_frames.append({'progress': float(prog), 'contours': [mirror_contour_x(c) for c in contours]})

    meta = {
        'tri_verts': [[round(float(p[0]), 5), round(float(p[1]), 5)] for p in tri_verts],
        'tri_anchor': [round(float(tri_anchor[0]), 5), round(float(tri_anchor[1]), 5)],
        'nose_shadow_center': [round(float(sx_one(0.462)), 5), round(float(nsy), 5)],
        'lip_shadow_center': [round(float(sx_one(0.492)), 5), round(float(lip_y), 5)],
    }
    return ltr_frames, rtl_frames, meta


def _sample_curve(contour: dict, steps: int = 10) -> np.ndarray:
    """将开放或闭合 Bezier / Catmull-Rom 轮廓细分采样为平滑 2D 点列 (M, 2)。"""
    pts_spec = contour.get('points') or ()
    n = len(pts_spec)
    closed = bool(contour.get('closed', False))
    if n < 2:
        return np.zeros((0, 2), dtype=np.float64)

    coords = [np.asarray(p['co'], dtype=np.float64) for p in pts_spec]
    seg_cnt = n if closed else (n - 1)
    out = []
    for i in range(seg_cnt):
        j = (i + 1) % n
        p0_s, p1_s = pts_spec[i], pts_spec[j]
        p0, p1 = coords[i], coords[j]
        if p0_s.get('mode') == 'FREE' or p1_s.get('mode') == 'FREE':
            hr = np.asarray(p0_s.get('right', (0.0, 0.0)), dtype=np.float64)
            hl = np.asarray(p1_s.get('left', (0.0, 0.0)), dtype=np.float64)
            c0 = p0 + hr
            c1 = p1 + hl
        else:
            pm = coords[(i - 1) % n] if closed else coords[max(0, i - 1)]
            pp = coords[(i + 2) % n] if closed else coords[min(n - 1, i + 2)]
            c0 = p0 + (p1 - pm) / 6.0
            c1 = p1 - (pp - p0) / 6.0

        ts = np.linspace(0.0, 1.0, steps, endpoint=(not closed and i == seg_cnt - 1))
        mt = 1.0 - ts
        seg = (
            (mt ** 3)[:, None] * p0
            + (3.0 * (mt ** 2) * ts)[:, None] * c0
            + (3.0 * mt * (ts ** 2))[:, None] * c1
            + (ts ** 3)[:, None] * p1
        )
        out.append(seg)
    return np.vstack(out) if out else np.zeros((0, 2), dtype=np.float64)


def _rasterize_closed_poly_mask(poly_xy: np.ndarray, size: int) -> np.ndarray:
    """纯 NumPy 紧凑包围盒扫描线多边形填充，返回 (size, size) bool（row=0 在底部，y 向上）。"""
    mask = np.zeros((size, size), dtype=bool)
    if len(poly_xy) < 3:
        return mask
    px = poly_xy[:, 0] * float(size)
    py = poly_xy[:, 1] * float(size)

    x0 = max(0, int(math.floor(float(px.min()))) - 1)
    x1 = min(size - 1, int(math.ceil(float(px.max()))) + 1)
    y0 = max(0, int(math.floor(float(py.min()))) - 1)
    y1 = min(size - 1, int(math.ceil(float(py.max()))) + 1)
    if x1 < x0 or y1 < y0:
        return mask

    gx = np.arange(x0, x1 + 1, dtype=np.float64)[None, :] + 0.5
    gy = np.arange(y0, y1 + 1, dtype=np.float64)[:, None] + 0.5
    sub = np.zeros((y1 - y0 + 1, x1 - x0 + 1), dtype=bool)

    x_j = np.roll(px, 1)
    y_j = np.roll(py, 1)
    for k in range(len(px)):
        yi, yj = py[k], y_j[k]
        if yi == yj:
            continue
        cond_y = (yi > gy) != (yj > gy)
        if not np.any(cond_y):
            continue
        x_int = (x_j[k] - px[k]) * (gy - yi) / (yj - yi) + px[k]
        sub ^= cond_y & (gx < x_int)

    mask[y0:y1 + 1, x0:x1 + 1] = sub
    return mask


def rasterize_keyframe(frame: dict, sweep_dir: str, size: int) -> np.ndarray:
    """将单个关键帧（开放主边界 + ADD/REMOVE 闭合轮廓）光栅化为 (size, size) 阴影掩膜 bool。"""
    mask = np.zeros((size, size), dtype=bool)
    ys_norm = (np.arange(size, dtype=np.float64) + 0.5) / float(size)
    xs_norm = (np.arange(size, dtype=np.float64) + 0.5) / float(size)

    for c in frame.get('contours', ()):
        if not c.get('enabled', True):
            continue
        op = c.get('operation', 'ADD')
        if not c.get('closed', False):
            pts = _sample_curve(c, steps=12)
            if len(pts) < 2:
                continue
            if pts[0, 1] > pts[-1, 1]:
                pts = pts[::-1]
            pts = pts[np.argsort(pts[:, 1], kind='mergesort')]
            xb = np.interp(ys_norm, pts[:, 1], pts[:, 0])
            if sweep_dir == LTR:
                m_c = xs_norm[None, :] <= xb[:, None]
            else:
                m_c = xs_norm[None, :] >= xb[:, None]
        else:
            pts = _sample_curve(c, steps=8)
            m_c = _rasterize_closed_poly_mask(pts, size)

        if op == 'REMOVE':
            mask &= ~m_c
        else:
            mask |= m_c
    return mask


def edt_2d_jfa(seed_mask: np.ndarray, max_step: int | None = None):
    """纯 NumPy 向量化 Jump Flooding (JFA+1) 2D 欧氏距离场变换。

    输入 seed_mask (H, W) bool：True 为种子点（距离=0）。
    返回 (dist float32, near_y int32, near_x int32)。
    """
    h, w = seed_mask.shape
    if not np.any(seed_mask):
        inf_d = np.full((h, w), float(h + w), dtype=np.float32)
        return inf_d, np.zeros((h, w), dtype=np.int32), np.zeros((h, w), dtype=np.int32)
    if np.all(seed_mask):
        yy, xx = np.indices((h, w), dtype=np.int32)
        return np.zeros((h, w), dtype=np.float32), yy, xx

    yy, xx = np.indices((h, w), dtype=np.int32)
    sent = np.int32(-16000)
    ny = np.where(seed_mask, yy, sent)
    nx = np.where(seed_mask, xx, sent)
    best_d2 = np.where(seed_mask, np.int32(0), np.int32(1 << 29))

    span = max(h, w) if max_step is None else min(max(h, w), int(max_step))
    step = 1
    while (step << 1) < span:
        step <<= 1

    steps = []
    s = step
    while s >= 1:
        steps.append(s)
        s >>= 1
    steps.append(1)  # JFA+1 终轮 1px 精修

    offsets = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    valid_thr = np.int32(-10000)
    for st in steps:
        for oy, ox in offsets:
            dy, dx = oy * st, ox * st
            if abs(dy) >= h or abs(dx) >= w:
                continue
            sy0 = max(0, -dy)
            sy1 = min(h, h - dy)
            sx0 = max(0, -dx)
            sx1 = min(w, w - dx)
            ty0 = max(0, dy)
            ty1 = min(h, h + dy)
            tx0 = max(0, dx)
            tx1 = min(w, w + dx)

            cand_y = ny[sy0:sy1, sx0:sx1]
            valid = cand_y > valid_thr
            if not np.any(valid):
                continue
            cand_x = nx[sy0:sy1, sx0:sx1]
            diff_y = yy[ty0:ty1, tx0:tx1] - cand_y
            diff_x = xx[ty0:ty1, tx0:tx1] - cand_x
            d2 = diff_y * diff_y + diff_x * diff_x

            cur_d2 = best_d2[ty0:ty1, tx0:tx1]
            better = valid & (d2 < cur_d2)
            if np.any(better):
                cur_d2[better] = d2[better]
                ny[ty0:ty1, tx0:tx1][better] = cand_y[better]
                nx[ty0:ty1, tx0:tx1][better] = cand_x[better]

    dist = np.sqrt(best_d2.astype(np.float32))
    return dist, ny, nx


def compile_sweep_threshold(frames: list[dict], sweep_dir: str, size: int) -> np.ndarray:
    """用 JFA+1 欧氏距离场编译单个扫描方向（LTR 或 RTL）的连续 2D 阈值场 (size, size) float32。"""
    masks = [rasterize_keyframe(fr, sweep_dir, size) for fr in frames]
    progs = [float(fr['progress']) for fr in frames]

    # 反向单调包络保证 masks[0] ⊆ masks[1] ⊆ ... ⊆ masks[-1]，无冲突且完整保留眼角倒三角与鼻梁高光
    for idx in range(len(masks) - 2, -1, -1):
        masks[idx] = masks[idx] & masks[idx + 1]

    threshold = np.ones((size, size), dtype=np.float32)
    threshold[masks[0]] = progs[0]

    pad = max(12, size // 14)
    for i in range(len(frames) - 1):
        m0 = masks[i]
        m1 = masks[i + 1]
        band = m1 & (~m0)
        if not np.any(band):
            continue
        p0, p1 = progs[i], progs[i + 1]
        by, bx = np.where(band)
        y0 = max(0, int(by.min()) - pad)
        y1 = min(size, int(by.max()) + pad + 1)
        x0 = max(0, int(bx.min()) - pad)
        x1 = min(size, int(bx.max()) + pad + 1)

        sub_m0 = m0[y0:y1, x0:x1].copy()
        sub_out = (~m1[y0:y1, x0:x1]).copy()
        sub_band = band[y0:y1, x0:x1]

        if not np.any(sub_m0):
            if sweep_dir == LTR:
                sub_m0[:, 0] = True
            else:
                sub_m0[:, -1] = True
        if not np.any(sub_out):
            if sweep_dir == LTR:
                sub_out[:, -1] = True
            else:
                sub_out[:, 0] = True

        # band 每一行水平跨度受限于 sub_m0.shape[1]，用其作为 max_step 即可精确覆盖全 band 最近距离
        local_span = max(32, min(max(sub_m0.shape[0], sub_m0.shape[1]), sub_m0.shape[1]))
        d_from_dark, _, _ = edt_2d_jfa(sub_m0, max_step=local_span)
        d_from_light, _, _ = edt_2d_jfa(sub_out, max_step=local_span)
        denom = np.maximum(d_from_dark + d_from_light, np.float32(1e-6))
        t_val = np.float32(p0) + np.float32(p1 - p0) * (d_from_dark / denom)
        threshold[y0:y1, x0:x1][sub_band] = t_val[sub_band]

    return np.clip(threshold, 0.0, 1.0)


def gaussian_smooth_2d(img: np.ndarray, sigma: float) -> np.ndarray:
    """纯 NumPy 可分离 1D 高斯模糊（edge 边界填充防止暗边）。"""
    if sigma <= 0.05:
        return img.astype(np.float32, copy=False)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (x / np.float32(sigma)) ** 2)
    kernel /= kernel.sum()

    padded = np.pad(img.astype(np.float32, copy=False), ((radius, radius), (0, 0)), mode='edge')
    out = np.zeros_like(img, dtype=np.float32)
    h = img.shape[0]
    for k, w in enumerate(kernel):
        out += w * padded[k:k + h, :]

    padded2 = np.pad(out, ((0, 0), (radius, radius)), mode='edge')
    out2 = np.zeros_like(img, dtype=np.float32)
    width = img.shape[1]
    for k, w in enumerate(kernel):
        out2 += w * padded2[:, k:k + width]
    return out2


def build_face_spec_field(landmarks: dict, size: int) -> np.ndarray:
    """在 2D 脸部投影空间生成鼻梁与双颊微高光遮罩 (size, size) float32 ∈ [0, 1]。"""
    ny = float(landmarks['ny'])
    eye_bot = float(landmarks['eye_bot_y'])
    sx_ratio = float(landmarks['sx_ratio'])

    xs = (np.arange(size, dtype=np.float32) + 0.5) / np.float32(size)
    ys = (np.arange(size, dtype=np.float32) + 0.5) / np.float32(size)
    xx = xs[None, :]
    yy = ys[:, None]

    # 鼻梁竖向柔和高光 + 鼻尖微亮点
    bridge_rx = np.float32(max(0.025, 0.042 * sx_ratio))
    bridge_ry = np.float32(0.085)
    bridge = np.exp(-(((xx - 0.5) / bridge_rx) ** 2 + ((yy - (ny + 0.045)) / bridge_ry) ** 2))

    tip_rx = np.float32(max(0.018, 0.028 * sx_ratio))
    tip_ry = np.float32(0.024)
    tip = np.exp(-(((xx - 0.5) / tip_rx) ** 2 + ((yy - (ny + 0.005)) / tip_ry) ** 2))

    # 双颊苹果肌微高光（严格左右对称，位于下眼眶略下方）
    cheek_dx = np.float32(0.185 * sx_ratio)
    cheek_y = np.float32(max(ny + 0.015, eye_bot - 0.032))
    cheek_rx = np.float32(max(0.055, 0.088 * sx_ratio))
    cheek_ry = np.float32(0.050)
    cheek_l = np.exp(-(((xx - (0.5 - cheek_dx)) / cheek_rx) ** 2 + ((yy - cheek_y) / cheek_ry) ** 2))
    cheek_r = np.exp(-(((xx - (0.5 + cheek_dx)) / cheek_rx) ** 2 + ((yy - cheek_y) / cheek_ry) ** 2))

    spec = np.clip(0.55 * bridge + 0.35 * tip + 0.42 * np.maximum(cheek_l, cheek_r), 0.0, 0.90)
    return spec.astype(np.float32)


def _bilinear_sample_multi(grids: tuple[np.ndarray, ...], x_norm: np.ndarray, y_norm: np.ndarray):
    """共享双线性权重一次性采样多张同尺寸 2D 场。"""
    h, w = grids[0].shape
    fx = np.clip(x_norm * np.float32(w - 1), np.float32(0.0), np.float32(w - 1.0001))
    fy = np.clip(y_norm * np.float32(h - 1), np.float32(0.0), np.float32(h - 1.0001))
    x0 = fx.astype(np.int32)
    y0 = fy.astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    tx = (fx - x0).astype(np.float32)
    ty = (fy - y0).astype(np.float32)
    omx = np.float32(1.0) - tx
    omy = np.float32(1.0) - ty
    w00 = omx * omy
    w10 = tx * omy
    w01 = omx * ty
    w11 = tx * ty
    return tuple(
        g[y0, x0] * w00 + g[y0, x1] * w10 + g[y1, x0] * w01 + g[y1, x1] * w11
        for g in grids
    )


def bake_fields_to_uv(
    thr_ltr: np.ndarray,
    thr_rtl: np.ndarray,
    spec_field: np.ndarray,
    aligned: AlignedFace,
    size: int,
) -> tuple[np.ndarray, np.ndarray]:
    """3D 深度防折返反投影到模型原 UV（绝不改原 UV），返回 (rgba float32, valid_mask bool)。"""
    out = np.zeros((size, size, 4), dtype=np.float32)
    valid_mask = np.zeros((size, size), dtype=bool)
    uvs = aligned.uvs
    projected = aligned.projected
    if len(uvs) == 0:
        return out, valid_mask

    uv_z = np.full((size, size), -np.inf, dtype=np.float32)
    s_m1 = np.float32(size - 1)
    ux = (uvs[:, :, 0] * s_m1).astype(np.float32)
    uy = (uvs[:, :, 1] * s_m1).astype(np.float32)
    proj32 = projected.astype(np.float32)

    # 逐顶点平滑法线 Z 分量，用于侧后脸/耳后防几何折返单调外推
    e1 = projected[:, 1, :] - projected[:, 0, :]
    e2 = projected[:, 2, :] - projected[:, 0, :]
    fn = np.cross(e1, e2)
    if len(fn) > 0 and float(np.median(fn[:, 2])) < 0.0:
        fn = -fn
    tris = aligned.triangles
    n_verts = int(tris.max()) + 1 if len(tris) else 0
    if n_verts > 0:
        v_nrm = np.zeros((n_verts, 3), dtype=np.float64)
        np.add.at(v_nrm, tris[:, 0], fn)
        np.add.at(v_nrm, tris[:, 1], fn)
        np.add.at(v_nrm, tris[:, 2], fn)
        v_len = np.linalg.norm(v_nrm, axis=1, keepdims=True)
        v_nrm = v_nrm / np.maximum(v_len, 1e-8)
        tri_vnz = v_nrm[tris, 2].astype(np.float32)
    else:
        tri_vnz = np.ones((len(uvs), 3), dtype=np.float32)

    denoms = (uy[:, 1] - uy[:, 2]) * (ux[:, 0] - ux[:, 2]) + (ux[:, 2] - ux[:, 1]) * (uy[:, 0] - uy[:, 2])
    bx0s = np.maximum(0, np.floor(ux.min(axis=1)).astype(np.int32))
    bx1s = np.minimum(size - 1, np.ceil(ux.max(axis=1)).astype(np.int32))
    by0s = np.maximum(0, np.floor(uy.min(axis=1)).astype(np.int32))
    by1s = np.minimum(size - 1, np.ceil(uy.max(axis=1)).astype(np.int32))
    tri_min_nz = tri_vnz.min(axis=1)
    valid_idx = np.flatnonzero((np.abs(denoms) >= 1e-6) & (bx1s >= bx0s) & (by1s >= by0s))

    coord = np.arange(size, dtype=np.float32)
    eps = np.float32(-1e-4)
    z_eps = np.float32(1e-4)
    one32 = np.float32(1.0)
    grids = (thr_ltr, thr_rtl, spec_field)

    for i in valid_idx:
        u0, u1, u2 = ux[i, 0], ux[i, 1], ux[i, 2]
        v0, v1, v2 = uy[i, 0], uy[i, 1], uy[i, 2]
        bx0, bx1, by0, by1 = int(bx0s[i]), int(bx1s[i]), int(by0s[i]), int(by1s[i])

        gu = coord[bx0:bx1 + 1][None, :]
        gv = coord[by0:by1 + 1][:, None]
        inv_d = one32 / denoms[i]
        w0 = ((v1 - v2) * (gu - u2) + (u2 - u1) * (gv - v2)) * inv_d
        w1 = ((v2 - v0) * (gu - u2) + (u0 - u2) * (gv - v2)) * inv_d
        w2 = one32 - w0 - w1
        inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
        if not np.any(inside):
            continue

        pz = w0 * proj32[i, 0, 2] + w1 * proj32[i, 1, 2] + w2 * proj32[i, 2, 2]
        sub_z = uv_z[by0:by1 + 1, bx0:bx1 + 1]
        upd = inside & (pz >= sub_z - z_eps)
        if not np.any(upd):
            continue

        w0_u, w1_u, w2_u = w0[upd], w1[upd], w2[upd]
        px = w0_u * proj32[i, 0, 0] + w1_u * proj32[i, 1, 0] + w2_u * proj32[i, 2, 0]
        py = w0_u * proj32[i, 0, 1] + w1_u * proj32[i, 1, 1] + w2_u * proj32[i, 2, 1]

        if tri_min_nz[i] < 0.30:
            nz_p = w0_u * tri_vnz[i, 0] + w1_u * tri_vnz[i, 1] + w2_u * tri_vnz[i, 2]
            back_t = np.clip((np.float32(0.30) - nz_p) / np.float32(0.55), np.float32(0.0), one32)
            back_t = back_t * back_t * (np.float32(3.0) - np.float32(2.0) * back_t)
            dist_mid = np.abs(px - np.float32(0.5))
            side_w = np.clip((dist_mid - np.float32(0.08)) / np.float32(0.18), np.float32(0.0), one32) * back_t
            target_edge = np.where(px < np.float32(0.5), np.float32(0.0), one32)
            px = px * (one32 - side_w) + target_edge * side_w

        val_l, val_r, val_spec = _bilinear_sample_multi(grids, px, py)
        sub_z[upd] = pz[upd]
        valid_mask[by0:by1 + 1, bx0:bx1 + 1][upd] = True
        sub_out = out[by0:by1 + 1, bx0:bx1 + 1]
        sub_out[upd, 0] = val_l
        sub_out[upd, 1] = val_r
        sub_out[upd, 2] = val_spec
        sub_out[upd, 3] = one32

    return out, valid_mask


def pad_and_finalize_rgba(rgba: np.ndarray, valid_mask: np.ndarray, pad_px: int = 8) -> np.ndarray:
    """用 JFA 最近邻对有效脸部 UV 外扩填充（消接缝），并将 Alpha 边缘平滑衰减至 0。"""
    out = rgba.copy()
    if not np.any(valid_mask):
        return out
    pad_px = max(2, int(pad_px))
    dist, ny, nx = edt_2d_jfa(valid_mask, max_step=max(8, pad_px + 2))

    # 空白背景区默认填充中性安全值，避免未覆盖区出现 0/NaN
    bg = ~valid_mask
    out[bg, 0] = 0.5
    out[bg, 1] = 0.5
    out[bg, 2] = 0.0
    out[bg, 3] = 0.0

    # RGB 外扩 pad_px 像素消除 UV 接缝与双线性采样漏边
    pad_band = bg & (dist <= float(pad_px) + 0.5)
    if np.any(pad_band):
        py_idx = ny[pad_band]
        px_idx = nx[pad_band]
        out[pad_band, 0] = rgba[py_idx, px_idx, 0]
        out[pad_band, 1] = rgba[py_idx, px_idx, 1]
        out[pad_band, 2] = rgba[py_idx, px_idx, 2]

        # Alpha 在紧贴 UV 边缘（<= 25% pad_px）保持 1.0 防采样黑边，随后 smoothstep 平滑衰减到 0
        inner = max(1.0, float(pad_px) * 0.25)
        span = max(1.0, float(pad_px) - inner)
        t = np.clip((dist[pad_band] - inner) / span, 0.0, 1.0).astype(np.float32)
        fade = np.float32(1.0) - t * t * (np.float32(3.0) - np.float32(2.0) * t)
        out[pad_band, 3] = fade

    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def bake_face_sdf_from_geometry(
    geom: FaceGeometry | None,
    *,
    resolution: int = DEFAULT_RESOLUTION,
    smoothing: float | None = None,
    padding: int | None = None,
    use_cache: bool = True,
) -> tuple[np.ndarray, dict] | None:
    """从纯 NumPy FaceGeometry 烘焙 16-bit 浮点精度 RGBA 双通道脸部 SDF。

    返回 (rgba_float32, metadata)；若网格退化/点数不足/无有效 UV/异常则返回 None。
    """
    if geom is None:
        return None
    res = int(resolution)
    if res < 64 or res > 2048:
        raise ValueError(f'Unsupported SDF bake resolution: {res}')

    t0 = time.perf_counter()
    cache_key = _geometry_digest(geom, res, smoothing, padding)
    if use_cache and cache_key in _BAKE_CACHE:
        arr_cached, meta_cached = _BAKE_CACHE[cache_key]
        _BAKE_CACHE.move_to_end(cache_key)
        meta_out = dict(meta_cached)
        # 像素只依赖坐标，材质绑定的 UV 层名则属于本次网格。
        meta_out['uv_layer_name'] = str(geom.uv_layer_name or '')
        meta_out['cache_hit'] = True
        meta_out['elapsed_ms'] = round((time.perf_counter() - t0) * 1000.0, 2)
        return arr_cached, meta_out

    aligned = align_face_geometry(geom)
    if aligned is None:
        return None

    landmarks = detect_face_landmarks(aligned)
    ltr_frames, _, sweep_meta = build_sweep_keyframes(aligned, landmarks)

    # LTR 与 RTL 在 2D 归一化脸空间严格水平镜像对称：thr_rtl == thr_ltr[:, ::-1]
    thr_ltr = compile_sweep_threshold(ltr_frames, LTR, res)

    scale_ref = float(res) / 512.0
    if smoothing is None:
        base_sigma = 1.15 if (landmarks['sx_ratio'] < 0.72 or len(aligned.triangles) < 2000) else 0.90
        sigma = base_sigma * scale_ref
    else:
        sigma = float(smoothing) * scale_ref
    thr_ltr = np.clip(gaussian_smooth_2d(thr_ltr, sigma), 0.0, 1.0)
    thr_rtl = np.ascontiguousarray(thr_ltr[:, ::-1])

    spec_field = build_face_spec_field(landmarks, res)
    pad_px = max(4, int(round(8.0 * scale_ref))) if padding is None else max(1, int(padding))

    raw_rgba, valid_mask = bake_fields_to_uv(thr_ltr, thr_rtl, spec_field, aligned, res)
    valid_pixels = int(valid_mask.sum())
    if valid_pixels < 16:
        return None

    rgba = pad_and_finalize_rgba(raw_rgba, valid_mask, pad_px=pad_px)
    if not np.isfinite(rgba).all():
        return None

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    meta = {
        'resolution': res,
        'elapsed_ms': elapsed_ms,
        'cache_hit': False,
        'cache_key': cache_key[0],
        'triangles': int(len(aligned.triangles)),
        'valid_pixels': valid_pixels,
        'uv_coverage': round(valid_pixels / float(res * res), 4),
        'alignment': aligned.alignment,
        'landmarks': landmarks,
        'sweep_meta': sweep_meta,
        'uv_transform': dict(aligned.uv_transform or {'offset_u': 0.0, 'offset_v': 0.0, 'wrap_u': False, 'wrap_v': False}),
        'uv_layer_name': str(geom.uv_layer_name or ''),
    }
    if use_cache:
        _BAKE_CACHE[cache_key] = (rgba, meta)
        _BAKE_CACHE.move_to_end(cache_key)
        while len(_BAKE_CACHE) > _MAX_CACHE_ENTRIES:
            _BAKE_CACHE.popitem(last=False)
    return rgba, meta


def bake_face_sdf_from_meshes(
    mesh_parts,
    face_material=None,
    *,
    face_mat_pointers=None,
    uv_layer_name: str | None = None,
    resolution: int = DEFAULT_RESOLUTION,
    smoothing: float | None = None,
    padding: int | None = None,
    head_forward=None,
    head_up=None,
    use_cache: bool = True,
) -> tuple[np.ndarray, dict] | None:
    """从 Blender 网格对象直接烘焙 16-bit 浮点精度 RGBA 双通道脸部 SDF；失败安全返回 None。"""
    try:
        geom = extract_face_geometry_from_meshes(
            mesh_parts,
            face_material,
            face_mat_pointers=face_mat_pointers,
            uv_layer_name=uv_layer_name,
            head_forward=head_forward,
            head_up=head_up,
        )
        if geom is None:
            return None
        return bake_face_sdf_from_geometry(
            geom,
            resolution=resolution,
            smoothing=smoothing,
            padding=padding,
            use_cache=use_cache,
        )
    except Exception:
        return None
