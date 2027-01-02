# SPDX-License-Identifier: GPL-3.0-or-later
"""纯 PMX 免资源模式的仿ZZZ风格化材质构建器。

支持基于对称 UV 锚点生成自适应数学脸部 SDF（或退化至 3D 头部椭球光照）、构建程序化
工作室 MatCap 与头发丝带高光，并统一接入 `ZZZ_BaseTint` / `ZZZ_AlphaMul` 桥接节点，
确保原 PMX 贴图与 Diffuse/Alpha 材质 Morph 全程活体生效。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from ..core import node_layout
from . import backend, face_sdf_baker, toon_outline, toon_surface


ROLE_DOMAIN = {
    'face': 1,
    'body': 3,
    'hair': 3,
    'wing': 3,
    'stocking': 3,
    'weapon': 3,
    'fx': 2,
    'eye': 2,
    'eyebrow': 2,
    'face_decal': 2,
    'eye_shadow': 2,
    'eye_shadow_texture': 2,
    'eye_highlight': 2,
    'mouth': 2,
}
_BODY_ROLES = frozenset(('body', 'hair', 'wing', 'stocking', 'weapon'))
_EYE_AOV_ROLES = frozenset(('eye', 'eye_highlight'))
_BROW_AOV_ROLES = frozenset(('eyebrow',))
_OPAQUE_DOUBLE_ROLES = frozenset(('eye', 'mouth'))
_BLEND_DOUBLE_ROLES = frozenset(('eyebrow', 'face_decal', 'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'fx'))
_NO_EDGE_ROLES = frozenset(('eye', 'eyebrow', 'face_decal', 'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'mouth', 'fx'))

PRESETS = {
    'skin': {
        'ShallowTint': (0.82, 0.56, 0.54, 1.0),
        'DeepTint': (0.56, 0.30, 0.34, 1.0),
        'SkinMask': 1.0,
        'AlbedoPurify': 0.0,
        'Softness': 0.045,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.35,
        'TerminatorGlow': (1.0, 0.78, 0.70, 1.0),
        'SpecMask': 0.04,
        'Glossiness': 0.25,
        'SpecSize': 0.55,
        'SpecSoft': 0.12,
        'Metal': 0.0,
        'Chrome': 0.0,
        'ChromeTint': 0.0,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.0,
        'MatCapAlpha': 0.0,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.36, 0.16, 0.19),
    },
    'cloth': {
        'ShallowTint': (0.64, 0.58, 0.72, 1.0),
        'DeepTint': (0.35, 0.31, 0.46, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.18,
        'Softness': 0.030,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.85,
        'TerminatorGlow': (1.0, 0.88, 0.80, 1.0),
        'SpecMask': 0.08,
        'Glossiness': 0.35,
        'SpecSize': 0.58,
        'SpecSoft': 0.12,
        'Metal': 0.0,
        'Chrome': 0.0,
        'ChromeTint': 0.0,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.02,
        'MatCapAlpha': 0.0,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.22, 0.22, 0.29),
    },
    'leather': {
        'ShallowTint': (0.56, 0.52, 0.66, 1.0),
        'DeepTint': (0.28, 0.25, 0.40, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.32,
        'Softness': 0.025,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.75,
        'TerminatorGlow': (1.0, 0.88, 0.80, 1.0),
        'SpecMask': 0.48,
        'Glossiness': 0.68,
        'SpecSize': 0.55,
        'SpecSoft': 0.08,
        'Metal': 0.05,
        'Chrome': 0.2,
        'ChromeTint': 0.5,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.02,
        'MatCapAlpha': 0.26,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.20, 0.20, 0.28),
    },
    'metal': {
        'ShallowTint': (0.54, 0.54, 0.68, 1.0),
        'DeepTint': (0.24, 0.25, 0.38, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.25,
        'Softness': 0.020,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.50,
        'TerminatorGlow': (1.0, 0.88, 0.80, 1.0),
        'SpecMask': 0.90,
        'Glossiness': 0.78,
        'SpecSize': 0.65,
        'SpecSoft': 0.06,
        'Metal': 0.88,
        'Chrome': 1.0,
        'ChromeTint': 1.0,
        'MetalDiffuseDarken': 0.90,
        'HairSpec': 0.0,
        'Saturation': 1.04,
        'MatCapAlpha': 0.75,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.18, 0.20, 0.28),
    },
    'hair': {
        'ShallowTint': (0.62, 0.54, 0.70, 1.0),
        'DeepTint': (0.34, 0.28, 0.44, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.22,
        'Softness': 0.032,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.70,
        'TerminatorGlow': (1.0, 0.86, 0.80, 1.0),
        'SpecMask': 0.06,
        'Glossiness': 0.50,
        'SpecSize': 0.60,
        'SpecSoft': 0.10,
        'Metal': 0.0,
        'Chrome': 0.0,
        'ChromeTint': 0.0,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.065,
        'HairSoft': 0.65,
        'HeadSphere': 0.28,
        'Saturation': 1.06,
        'MatCapAlpha': 0.0,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.24, 0.12, 0.19),
    },
    'emissive': {
        'ShallowTint': (0.64, 0.58, 0.72, 1.0),
        'DeepTint': (0.35, 0.31, 0.46, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.30,
        'Softness': 0.030,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.85,
        'TerminatorGlow': (1.0, 0.88, 0.80, 1.0),
        'SpecMask': 0.08,
        'Glossiness': 0.35,
        'SpecSize': 0.58,
        'SpecSoft': 0.12,
        'Metal': 0.0,
        'Chrome': 0.0,
        'ChromeTint': 0.0,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.05,
        'MatCapAlpha': 0.0,
        'EmissionStrength': 2.0,
        'emissive_from_base': True,
        'OutlinePalette': (0.22, 0.22, 0.29),
    },
    'stocking': {
        'ShallowTint': (0.58, 0.48, 0.60, 1.0),
        'DeepTint': (0.32, 0.25, 0.36, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.15,
        'Softness': 0.12,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.60,
        'TerminatorGlow': (1.0, 0.82, 0.76, 1.0),
        'SpecMask': 0.28,
        'Glossiness': 0.55,
        'SpecSize': 0.52,
        'SpecSoft': 0.10,
        'Metal': 0.02,
        'Chrome': 0.10,
        'ChromeTint': 0.25,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.02,
        'MatCapAlpha': 0.18,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'StockingAmount': 0.90,
        'StockingDensity': 0.80,
        'StockingSkinColor': (0.60, 0.42, 0.37, 1.0),
        'StockingPower': 1.90,
        'OutlinePalette': (0.20, 0.16, 0.24),
    },
    'weapon': {
        'ShallowTint': (0.50, 0.52, 0.66, 1.0),
        'DeepTint': (0.20, 0.22, 0.35, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.28,
        'Softness': 0.018,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.45,
        'TerminatorGlow': (1.0, 0.88, 0.80, 1.0),
        'SpecMask': 0.92,
        'Glossiness': 0.82,
        'SpecSize': 0.65,
        'SpecSoft': 0.05,
        'Metal': 0.90,
        'Chrome': 1.15,
        'ChromeTint': 1.0,
        'MetalDiffuseDarken': 0.94,
        'HairSpec': 0.0,
        'Saturation': 1.06,
        'MatCapAlpha': 0.80,
        'EmissionStrength': 0.0,
        'emissive_from_base': False,
        'OutlinePalette': (0.15, 0.17, 0.24),
    },
    'fx': {
        'ShallowTint': (1.0, 1.0, 1.0, 1.0),
        'DeepTint': (1.0, 1.0, 1.0, 1.0),
        'SkinMask': 0.0,
        'AlbedoPurify': 0.0,
        'Softness': 0.030,
        'LightEdge': 0.665,
        'ShadowDepth': 0.33,
        'GlowAmount': 0.0,
        'TerminatorGlow': (1.0, 1.0, 1.0, 1.0),
        'SpecMask': 0.0,
        'Glossiness': 0.0,
        'SpecSize': 0.6,
        'SpecSoft': 0.1,
        'Metal': 0.0,
        'Chrome': 0.0,
        'ChromeTint': 0.0,
        'MetalDiffuseDarken': 0.96,
        'HairSpec': 0.0,
        'Saturation': 1.0,
        'MatCapAlpha': 0.0,
        'EmissionStrength': 1.35,
        'emissive_from_base': True,
        'AdditiveMode': 1.0,
        'RimStrength': 0.0,
        'RimAOVStrength': 0.0,
        'ToneCurve': 0.0,
        'OutlinePalette': (0.22, 0.22, 0.29),
    },
}

_MATCAP_CACHE = {}
_FACE_SDF_CACHE = {}
_BAKED_FACE_SDF_CACHE = {}


def generate_face_sdf_rgba(anchor=None, size: int = 512) -> np.ndarray:
    """Synthesize a pure-math 512x512 RGBA Face SDF texture aligned to UV anchors.

    Matches ZZZ_Toon_Core Face SDF polarity:
    - R: >0.5 on right half (u > mid_u), <0.5 on left half (u < mid_u);
         when Face Light Dir illuminates right cheek (dR > 0), ZZZ_06 samples (1-u, v).
    - G: sharpened nose/lip edge mask + facial subtle spec mask.
    - B: 0.0.
    - A: smooth facial UV mask (1 inside face ellipse, 0 outside).
    """
    a = anchor or {}
    mid_u = float(a.get('mid_u', 0.5))
    nose_v = float(a.get('nose_v', 0.52))
    u_min = float(a.get('u_min', 0.02))
    u_max = float(a.get('u_max', 0.98))
    v_min = float(a.get('v_min', 0.12))
    v_max = float(a.get('v_max', 0.98))

    u_half = max(0.5 * (u_max - u_min), 0.15)
    v_half = max(0.5 * (v_max - v_min), 0.15)
    center_v = 0.5 * (v_min + v_max)

    xs = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]

    nx = (xs - mid_u) / u_half
    ny = (ys - nose_v) / v_half

    # 主扫影斜坡（右侧 u>mid_u 亮，左侧暗；斜率匹配真实脸颊宽度，保证轻侧光即出清晰扫脸阴影）
    horiz = 0.5 + 0.48 * np.tanh((nx + 0.03) * 3.2)
    # 上下额头与下颌微收窄，避免正面顶光/底光死区过亮
    vert_curve = -0.05 * np.maximum(np.abs(ny) - 0.35, 0.0) ** 2
    # 鼻侧三角投影微台阶与 G 通道锐化遮罩
    nose_w = np.exp(-((nx + 0.04) / 0.11) ** 2 - ((ny - 0.06) / 0.24) ** 2)
    nose_step = 0.10 * nose_w * np.tanh((nx + 0.04) * 8.0)

    r = np.clip(horiz + vert_curve + nose_step, 0.02, 0.98).astype(np.float32)
    g = np.clip(0.75 * nose_w, 0.0, 1.0).astype(np.float32)
    b = np.zeros_like(r, dtype=np.float32)

    ey = (ys - center_v) / max(v_half * 1.18, 0.20)
    ex = (xs - mid_u) / max(u_half * 1.18, 0.20)
    ellip_r = np.sqrt(ex * ex + ey * ey)
    alpha = np.clip(1.0 - np.maximum(ellip_r - 0.88, 0.0) / 0.14, 0.0, 1.0).astype(np.float32)

    out = np.empty((size, size, 4), dtype=np.float32)
    out[..., 0] = r
    out[..., 1] = g
    out[..., 2] = b
    out[..., 3] = alpha
    return out


def studio_matcap_rgba(size: int = 256) -> np.ndarray:
    """Synthesize a neutral studio lighting sphere MatCap (0..1 RGBA float32)."""
    lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    x = lin[None, :]
    y = lin[:, None]  # +1 top, -1 bottom
    r2 = x * x + y * y
    inside = np.clip(1.0 - r2, 0.0, 1.0)
    z = np.sqrt(inside)
    # 归一化三维半球法线
    n_len = np.sqrt(np.maximum(x * x + y * y + z * z, 1e-6))
    nx, ny, nz = x / n_len, y / n_len, z / n_len

    # 顶置柔光箱主高光 + 右上方补光 + 地平线收缩暗带 + 底部暖地反射
    key_dir = np.array([-0.22, 0.72, 0.65], dtype=np.float32)
    key_dir /= np.linalg.norm(key_dir)
    ndotk = np.maximum(nx * key_dir[0] + ny * key_dir[1] + nz * key_dir[2], 0.0)
    softbox = (ndotk ** 6) * 0.72 + (ndotk ** 22) * 0.42

    fill_dir = np.array([0.55, 0.35, 0.75], dtype=np.float32)
    fill_dir /= np.linalg.norm(fill_dir)
    ndotf = np.maximum(nx * fill_dir[0] + ny * fill_dir[1] + nz * fill_dir[2], 0.0)
    fill = (ndotf ** 3) * 0.25

    horizon_band = np.exp(-((ny + 0.08) / 0.22) ** 2) * 0.16
    ground = np.maximum(-ny, 0.0) * 0.22
    fresnel = (1.0 - nz) ** 2.4 * 0.24

    base = 0.22 + softbox + fill + fresnel - horizon_band
    r = np.clip(base + ground * 0.12, 0.04, 0.98)
    g = np.clip(base + ground * 0.08, 0.04, 0.98)
    b = np.clip(base + fill * 0.08 - ground * 0.04, 0.04, 0.98)

    out = np.empty((size, size, 4), dtype=np.float32)
    out[..., 0] = r
    out[..., 1] = g
    out[..., 2] = b
    out[..., 3] = 1.0
    return out


def _packed_generated_image(cache, key, name, arr, colorspace, owner, *, float_buffer: bool = False):
    cached = cache.get(key)
    try:
        if cached is not None and bpy.data.images.get(cached.name) == cached:
            return cached
    except ReferenceError:
        pass
    h, w, _ = arr.shape
    is_data = (colorspace == 'Non-Color')
    im = bpy.data.images.new(
        name,
        width=w,
        height=h,
        alpha=True,
        float_buffer=bool(float_buffer),
        is_data=is_data,
    )
    im.colorspace_settings.name = colorspace
    im.alpha_mode = 'CHANNEL_PACKED'
    flat = np.ascontiguousarray(arr, dtype=np.float32).ravel()
    try:
        im.pixels.foreach_set(flat)
    except TypeError:
        im.pixels.foreach_set(flat.tolist())
    im['zzz_owned'] = True
    im['zzz_owner'] = owner
    im.update()
    im.pack()
    if not list(im.packed_files):
        raise RuntimeError('程序化贴图打包失败: ' + im.name)
    cache[key] = im
    return im


def studio_matcap_image(owner: str):
    key = ('matcap', owner)
    return _packed_generated_image(
        _MATCAP_CACHE, key, f'ZZZ_PMX_StudioMatCap_{owner[:6]}',
        studio_matcap_rgba(256), 'sRGB', owner,
    )


def face_sdf_image(owner: str, anchor=None):
    a = anchor or {}
    sig = (
        round(float(a.get('mid_u', 0.5)), 3),
        round(float(a.get('nose_v', 0.52)), 3),
        round(float(a.get('u_min', 0.02)), 3),
        round(float(a.get('u_max', 0.98)), 3),
        round(float(a.get('v_min', 0.12)), 3),
        round(float(a.get('v_max', 0.98)), 3),
    )
    key = ('face_sdf', owner, sig)
    return _packed_generated_image(
        _FACE_SDF_CACHE, key, f'ZZZ_PMX_FaceSDF_{owner[:6]}',
        generate_face_sdf_rgba(a, 512), 'Non-Color', owner,
    )


def is_dual_channel_sdf_array(rgba: np.ndarray) -> bool:
    """判定外部/自定义 SDF RGBA 数组是否为双通道（R=LTR, G=RTL 强负相关），以安全兼容单/双通道图。"""
    if rgba is None:
        return False
    arr = np.asarray(rgba, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.size == 0:
        return False
    r = arr[..., 0]
    g = arr[..., 1]
    if arr.shape[2] >= 4:
        a = arr[..., 3]
        valid = np.isfinite(r) & np.isfinite(g) & np.isfinite(a) & (a > 0.2)
    else:
        valid = np.isfinite(r) & np.isfinite(g)
    # 排除背景纯黑/纯白/纯黄常量像素，只统计扫影过渡带像素
    active = valid & (r > 0.03) & (r < 0.97) & (g > 0.03) & (g < 0.97)
    if int(active.sum()) < 32:
        return False
    rv = r[active]
    gv = g[active]
    std_r = float(np.std(rv))
    std_g = float(np.std(gv))
    if std_r < 0.12 or std_g < 0.12:
        return False
    corr = float(np.corrcoef(rv, gv)[0, 1])
    if not math.isfinite(corr):
        return False
    return corr < -0.55


def _detect_custom_sdf_is_dual(image) -> bool:
    """安全探测自定义外部 SDF 贴图是否为双通道（R=LTR, G=RTL），异常时保守回退单通道。"""
    if image is None:
        return False
    try:
        w, h = int(image.size[0]), int(image.size[1])
        ch = int(getattr(image, 'channels', 4) or 4)
        if w <= 0 or h <= 0 or ch < 3 or not len(image.pixels):
            return False
        buf = np.empty(w * h * ch, dtype=np.float32)
        image.pixels.foreach_get(buf)
        arr = buf.reshape((h, w, ch))
        step_y = max(1, h // 64)
        step_x = max(1, w // 64)
        return is_dual_channel_sdf_array(arr[::step_y, ::step_x, :])
    except Exception:
        return False


def _find_face_mesh_parts(source, face_mesh_parts=None):
    """获取用于 3D 脸部 SDF 烘焙的网格列表（优先显式传参，否则按 source 材质指针只读发现）。"""
    if face_mesh_parts is not None:
        if hasattr(face_mesh_parts, 'data'):
            return [face_mesh_parts]
        return [ob for ob in face_mesh_parts if ob is not None]
    if bpy is None or source is None or not hasattr(bpy, 'data') or not hasattr(bpy.data, 'objects'):
        return []
    src_ptr = source.as_pointer() if hasattr(source, 'as_pointer') else None
    found = []
    for ob in bpy.data.objects:
        if getattr(ob, 'type', None) != 'MESH':
            continue
        mesh = getattr(ob, 'data', None)
        mats = getattr(mesh, 'materials', None) if mesh is not None else None
        if not mats:
            continue
        for m in mats:
            if m is None:
                continue
            if m is source or (src_ptr is not None and hasattr(m, 'as_pointer') and m.as_pointer() == src_ptr):
                found.append(ob)
                break
    return found


def baked_face_sdf_image(owner: str, mesh_parts, source_material=None, *, resolution: int = 512):
    """基于 3D 脸部几何 JFA 烘焙 16-bit 浮点精度双通道 Face SDF 图像；退化/异常返回 (None, None)。"""
    res = face_sdf_baker.bake_face_sdf_from_meshes(
        mesh_parts,
        source_material,
        resolution=int(resolution),
    )
    if res is None:
        return None, None
    rgba, meta = res
    key = ('baked_face_sdf', owner, meta['cache_key'], int(resolution))
    im = _packed_generated_image(
        _BAKED_FACE_SDF_CACHE,
        key,
        f'ZZZ_PMX_BakedFaceSDF_{owner[:6]}',
        rgba,
        'Non-Color',
        owner,
        float_buffer=True,
    )
    im['zzz_sdf_dual_channel'] = True
    return im, meta


def cleanup(owner: str | None = None):
    for cache in (_MATCAP_CACHE, _FACE_SDF_CACHE, _BAKED_FACE_SDF_CACHE):
        for k in list(cache.keys()):
            if owner is not None and len(k) >= 2 and k[1] != owner:
                continue
            im = cache.pop(k, None)
            if bpy is None or im is None:
                continue
            try:
                if bpy.data.images.get(im.name) == im and im.users == 0:
                    bpy.data.images.remove(im)
            except ReferenceError:
                pass
    if owner is None:
        face_sdf_baker.clear_cache()


def _is_transparent(row):
    mode = row.get('transparency', 'AUTO')
    return mode == 'ON' or (mode == 'AUTO' and bool(row.get('transparent_auto')))


def _srgb_to_linear(color):
    return tuple((c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in color[:3])


def _aov(tree, name, *, value=None, source=None, location=(500, -300)):
    node = tree.nodes.new('ShaderNodeOutputAOV')
    node.name = name
    node.aov_name = name
    node.label = name + ' AOV'
    node.location = location
    if source is None:
        node.inputs['Value'].default_value = float(value)
    else:
        tree.links.new(source, node.inputs['Value'])
    return node


def _wire_procedural_hair_spec(tree, core, uv_socket):
    """Build pure-math anisotropic hair strand Spec Mask along UV horizontal bands."""
    mapping = tree.nodes.new('ShaderNodeMapping')
    mapping.name = 'ZZZ_HairStrandMapping'
    mapping.location = (-950, -320)
    mapping.inputs['Scale'].default_value = (30.0, 3.0, 1.0)
    tree.links.new(uv_socket, mapping.inputs['Vector'])

    noise = tree.nodes.new('ShaderNodeTexNoise')
    noise.name = 'ZZZ_HairStrandNoise'
    noise.location = (-740, -320)
    noise.inputs['Scale'].default_value = 3.2
    noise.inputs['Detail'].default_value = 4.0
    noise.inputs['Roughness'].default_value = 0.55
    tree.links.new(mapping.outputs['Vector'], noise.inputs['Vector'])

    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.name = 'ZZZ_HairSpecRange'
    mr.location = (-520, -320)
    mr.clamp = True
    mr.inputs['From Min'].default_value = 0.32
    mr.inputs['From Max'].default_value = 0.82
    mr.inputs['To Min'].default_value = 0.0
    mr.inputs['To Max'].default_value = 0.55
    tree.links.new(noise.outputs[0], mr.inputs['Value'])
    tree.links.new(mr.outputs['Result'], core.inputs['Spec Mask'])


def _native_sphere_source(source):
    src_tree = getattr(source, 'node_tree', None)
    sph_node = src_tree.nodes.get('mmd_sphere_tex') if src_tree else None
    im = getattr(sph_node, 'image', None)
    if im is None or min(getattr(im, 'size', (0, 0))) <= 0:
        return None, '0'
    stype = str(getattr(getattr(source, 'mmd_material', None), 'sphere_texture_type', '0'))
    if stype not in {'1', '2'}:
        return None, stype
    return im, stype


def build_material(
    source,
    row: dict,
    owner: str,
    *,
    face_uv_anchor=None,
    model_scale: float = 1.0,
    face_mesh_parts=None,
    face_sdf_resolution: int = 512,
):
    """Build a detached (surface, outline, diagnostics) pair for pure-PMX rendering."""
    role = str(row.get('role') or 'body').lower()
    if role not in ROLE_DOMAIN:
        raise ValueError(f'Unsupported PMX role: {role!r}')
    preset_name = str(row.get('pmx_preset') or ('hair' if role == 'hair' else 'skin' if role == 'face' else 'cloth')).lower()
    preset = PRESETS.get(preset_name, PRESETS['cloth'])
    domain = ROLE_DOMAIN[role]
    transparent = _is_transparent(row) and role in _BODY_ROLES

    # 决定哪些角色/槽位采信源贴图 Alpha（防止身体 rgb/脏 alpha 误透明，同时保透明件/眼/贴花/抠图发梢/FX/+叠层）
    is_additive_slot = bool(
        (role == 'fx' and row.get('fx_additive', True))
        or toon_surface.is_additive_overlay(row.get('name', ''))
        or (row.get('role') in {'body', 'wing', 'hair'} and (
            row.get('alpha_range') and row['alpha_range'][1] <= 0.45
        ))
    )
    use_source_alpha = bool(
        role in {'eye', 'eyebrow', 'face_decal', 'eye_shadow_texture', 'eye_highlight', 'mouth', 'fx'}
        or transparent
        or is_additive_slot
    )

    created = []
    created_images = []
    try:
        surface = bpy.data.materials.new(f'ZZZ_PMX_{owner[:8]}_{int(row["slot"])}')
        created.append(surface)
        surface.use_nodes = True
        tree = surface.node_tree
        tree.nodes.clear()
        output = tree.nodes.new('ShaderNodeOutputMaterial')
        output.location = (650, 200)
        core, maps = toon_surface.nodes(tree, owner, output, 200, 200)

        core.inputs['Domain'].default_value = domain
        core.inputs['Model Scale'].default_value = max(0.1, min(10.0, float(model_scale)))

        # 标准 Bridge 入口节点：game_bridge.attach 依名称连接 SourceColor / DiffuseRatio / Alpha
        uv = tree.nodes.new('ShaderNodeUVMap')
        uv.name = 'ZZZ UVMap'
        uv.uv_map = ''
        uv.location = (-1350, 100)

        tint = tree.nodes.new('ShaderNodeMixRGB')
        tint.name = toon_surface.BASE_TINT
        tint.label = toon_surface.BASE_TINT
        tint.blend_type = 'MULTIPLY'
        tint.location = (-450, -200)
        tint.inputs[0].default_value = 1.0
        tint.inputs[1].default_value = (1.0, 1.0, 1.0, 1.0)
        tint.inputs[2].default_value = (1.0, 1.0, 1.0, 1.0)
        tree.links.new(tint.outputs[0], core.inputs['Base Color'])

        am = tree.nodes.new('ShaderNodeMath')
        am.name = toon_surface.ALPHA_MUL
        am.label = toon_surface.ALPHA_MUL
        am.operation = 'MULTIPLY'
        am.location = (-300, -700)
        am.inputs[0].default_value = 1.0
        am.inputs[1].default_value = 1.0
        tree.links.new(am.outputs[0], core.inputs['Alpha'])

        if role == 'eye_shadow_texture':
            src_tree = getattr(source, 'node_tree', None)
            src_base = src_tree.nodes.get('mmd_base_tex') if src_tree else None
            src_im = getattr(src_base, 'image', None)
            if src_im is not None:
                tex_n = tree.nodes.new('ShaderNodeTexImage')
                tex_n.name = '_MainTex'
                tex_n.image = src_im
                tex_n.location = (-900, -500)
                tree.links.new(uv.outputs['UV'], tex_n.inputs['Vector'])
                tree.links.new(tex_n.outputs['Alpha'], am.inputs[1])

        toon_surface.live_vectors(tree, core)

        # 应用质感参数（适用于 Domain 1/3 及常规参数槽）
        core.inputs['Shallow Tint'].default_value = preset['ShallowTint']
        core.inputs['Deep Tint'].default_value = preset['DeepTint']
        core.inputs['Skin Mask'].default_value = preset['SkinMask']
        core.inputs['Albedo Purify'].default_value = preset['AlbedoPurify']
        core.inputs['Softness'].default_value = preset['Softness']
        core.inputs['Light Edge'].default_value = preset['LightEdge']
        core.inputs['Shadow Depth'].default_value = preset['ShadowDepth']
        core.inputs['Glow Amount'].default_value = preset['GlowAmount']
        core.inputs['Terminator Glow'].default_value = preset['TerminatorGlow']
        core.inputs['Spec Mask'].default_value = preset['SpecMask']
        core.inputs['Glossiness'].default_value = preset['Glossiness']
        core.inputs['Spec Size'].default_value = preset['SpecSize']
        core.inputs['Spec Soft'].default_value = preset['SpecSoft']
        core.inputs['Metal'].default_value = preset['Metal']
        core.inputs['Chrome'].default_value = preset['Chrome']
        core.inputs['Chrome Tint'].default_value = preset['ChromeTint']
        core.inputs['Metal Diffuse Darken'].default_value = preset['MetalDiffuseDarken']
        core.inputs['Saturation'].default_value = preset['Saturation']
        if 'Stocking Amount' in core.inputs:
            core.inputs['Stocking Amount'].default_value = float(preset.get('StockingAmount', 0.0))
            core.inputs['Stocking Density'].default_value = float(preset.get('StockingDensity', 0.65))
            core.inputs['Stocking Skin Color'].default_value = preset.get('StockingSkinColor', (0.85, 0.64, 0.56, 1.0))
            core.inputs['Stocking Power'].default_value = float(preset.get('StockingPower', 2.2))
        if role == 'fx':
            if 'Additive Mode' in core.inputs:
                core.inputs['Additive Mode'].default_value = 1.0 if is_additive_slot else 0.0
            core.inputs['Rim Strength'].default_value = float(preset.get('RimStrength', 0.0))
            core.inputs['Rim AOV Strength'].default_value = float(preset.get('RimAOVStrength', 0.0))
            core.inputs['Tone Curve'].default_value = float(preset.get('ToneCurve', 0.0))
            if float(preset.get('EmissionStrength', 0.0)) > 0.0:
                core.inputs['Emission Strength'].default_value = float(preset['EmissionStrength'] if is_additive_slot else 0.85)
        if is_additive_slot and role != 'fx':
            core.inputs['Additive Mode'].default_value = 1.0
            core.inputs['Rim Strength'].default_value = 0.0
            core.inputs['Rim AOV Strength'].default_value = 0.0

        face_mode_used = 'NONE'
        sdf_channel_mode = 'NONE'
        sdf_bake_ms = None
        custom_sdf_path = str(row.get('face_sdf_path') or '').strip()
        if custom_sdf_path and bpy is not None:
            # //相对路径 → 绝对路径（否则 Windows 下被当作网络共享路径而判定文件不存在）
            custom_sdf_path = bpy.path.abspath(custom_sdf_path)

        if domain == 1:
            core.inputs['Skin Mask'].default_value = 1.0
            core.inputs['Glow Amount'].default_value = toon_surface.FACE_GLOW
            core.inputs['Terminator Glow'].default_value = toon_surface.FACE_TERMINATOR
            core.inputs['Nose Line'].default_value = 0.0
            core.inputs['Face Spec Mask'].default_value = 0.0
            core.inputs['Face Mask'].default_value = 1.0
            core.inputs['Face Edge'].default_value = 0.0
            core.inputs['Face Edge Mirror'].default_value = 0.0

            req_mode = str(row.get('face_shade_mode') or 'AUTO')
            use_custom = req_mode == 'CUSTOM_SDF' or (req_mode == 'AUTO' and bool(custom_sdf_path))

            sdf_img = None
            sdf_is_dual = False
            sdf_baked_dual = False
            baked_meta = None
            if req_mode == 'CUSTOM_SDF' and not custom_sdf_path:
                raise ValueError('已选择「自定义外部 SDF」但未指定贴图路径，请先选择 SDF 贴图文件或切换为自动模式')
            if use_custom and custom_sdf_path:
                p = Path(custom_sdf_path)
                if not p.is_file():
                    raise FileNotFoundError('自定义脸部 SDF 贴图不存在: ' + custom_sdf_path)
                resolved = str(p.resolve())
                # 同角色同路径的自定义 SDF 贴图直接复用，避免多脸槽重复 load 泄漏数据块
                for existing in bpy.data.images:
                    if (
                        existing.get('zzz_owned')
                        and existing.get('zzz_owner') == owner
                        and existing.get('zzz_custom_sdf_path') == resolved
                    ):
                        sdf_img = existing
                        break
                if sdf_img is None:
                    sdf_img = bpy.data.images.load(resolved, check_existing=False)
                    created_images.append(sdf_img)
                    sdf_img.name = f'ZZZ_CustomSDF_{owner[:6]}'
                    sdf_img.colorspace_settings.name = 'Non-Color'
                    sdf_img.alpha_mode = 'CHANNEL_PACKED'
                    sdf_img['zzz_owned'] = True
                    sdf_img['zzz_owner'] = owner
                    sdf_img['zzz_custom_sdf_path'] = resolved
                sdf_is_dual = _detect_custom_sdf_is_dual(sdf_img)
                face_mode_used = 'CUSTOM_SDF'
                sdf_channel_mode = 'DUAL_CUSTOM' if sdf_is_dual else 'SINGLE_CUSTOM'
            elif req_mode in {'SDF_AUTO', 'AUTO'}:
                resolved_meshes = _find_face_mesh_parts(source, face_mesh_parts)
                baked_img, baked_meta = (None, None)
                if resolved_meshes:
                    baked_img, baked_meta = baked_face_sdf_image(
                        owner,
                        resolved_meshes,
                        source,
                        resolution=face_sdf_resolution,
                    )
                if baked_img is not None:
                    sdf_img = baked_img
                    sdf_is_dual = True
                    sdf_baked_dual = True
                    face_mode_used = 'SDF_AUTO'
                    sdf_channel_mode = 'DUAL_BAKED'
                    if baked_meta:
                        sdf_bake_ms = baked_meta.get('elapsed_ms')
                elif req_mode == 'SDF_AUTO' or bool(face_uv_anchor and face_uv_anchor.get('symmetric')):
                    # 无几何信息或退化网格时安全回退到纯数学 UV 锚点 SDF
                    sdf_img = face_sdf_image(owner, face_uv_anchor)
                    sdf_is_dual = False
                    face_mode_used = 'SDF_AUTO'
                    sdf_channel_mode = 'SINGLE_MATH'

            if sdf_img is not None:
                core.inputs['Face Normal Mix'].default_value = 0.0
                core.inputs['Face Soft'].default_value = 0.045
                core.inputs['Nose Shade'].default_value = 0.78

                n_sdf = tree.nodes.new('ShaderNodeTexImage')
                n_sdf.name = 'PMX_FaceSDF'
                n_sdf.image = sdf_img
                n_sdf.extension = 'EXTEND'
                n_sdf.location = (-1050, 120)
                if sdf_baked_dual:
                    uv_tf = (baked_meta or {}).get('uv_transform') or {}
                    baked_uv_layer = str((baked_meta or {}).get('uv_layer_name') or '')
                    sdf_uv = tree.nodes.new('ShaderNodeUVMap')
                    sdf_uv.name = 'PMX_FaceSDF_UV'
                    sdf_uv.uv_map = baked_uv_layer
                    sdf_uv.location = (-1600, 120)
                    sdf_vec = sdf_uv.outputs['UV']
                    du = float(uv_tf.get('offset_u', 0.0) or 0.0)
                    dv = float(uv_tf.get('offset_v', 0.0) or 0.0)
                    if abs(du) > 1e-6 or abs(dv) > 1e-6:
                        shift = tree.nodes.new('ShaderNodeVectorMath')
                        shift.name = 'PMX_FaceSDF_UVShift'
                        shift.operation = 'SUBTRACT'
                        shift.location = (-1420, 120)
                        shift.inputs[1].default_value = (du, dv, 0.0)
                        tree.links.new(sdf_vec, shift.inputs[0])
                        sdf_vec = shift.outputs['Vector']
                    wrap_u = bool(uv_tf.get('wrap_u', False))
                    wrap_v = bool(uv_tf.get('wrap_v', False))
                    if wrap_u or wrap_v:
                        sep = tree.nodes.new('ShaderNodeSeparateXYZ')
                        sep.name = 'PMX_FaceSDF_UVSep'
                        sep.location = (-1290, 120)
                        tree.links.new(sdf_vec, sep.inputs['Vector'])
                        cmb = tree.nodes.new('ShaderNodeCombineXYZ')
                        cmb.name = 'PMX_FaceSDF_UVWrap'
                        cmb.location = (-1160, 120)
                        for axis, need_wrap in (('X', wrap_u), ('Y', wrap_v)):
                            if need_wrap:
                                fr = tree.nodes.new('ShaderNodeMath')
                                fr.operation = 'FRACT'
                                fr.location = (-1220, 180 if axis == 'X' else 60)
                                tree.links.new(sep.outputs[axis], fr.inputs[0])
                                tree.links.new(fr.outputs['Value'], cmb.inputs[axis])
                            else:
                                tree.links.new(sep.outputs[axis], cmb.inputs[axis])
                        sdf_vec = cmb.outputs['Vector']
                    tree.links.new(sdf_vec, n_sdf.inputs['Vector'])
                else:
                    tree.links.new(uv.outputs['UV'], n_sdf.inputs['Vector'])

                if sdf_is_dual:
                    # 双通道 16-bit SDF：单次采样原 UV，R->Face SDF, G->Face SDF Mirror, A->Face Mask
                    # 严禁将 G 通道的右向 SDF 连给 Face Edge / Face Edge Mirror
                    sp = tree.nodes.new('ShaderNodeSeparateColor')
                    sp.name = 'PMX_FaceSDF_Split'
                    sp.location = (-800, 120)
                    tree.links.new(n_sdf.outputs['Color'], sp.inputs[0])
                    tree.links.new(sp.outputs[0], core.inputs['Face SDF'])
                    tree.links.new(sp.outputs[1], core.inputs['Face SDF Mirror'])
                    if sdf_baked_dual:
                        tree.links.new(sp.outputs[2], core.inputs['Face Spec Mask'])
                    tree.links.new(n_sdf.outputs['Alpha'], core.inputs['Face Mask'])
                else:
                    mirror = tree.nodes.new('ShaderNodeVectorMath')
                    mirror.name = 'Face mirrored UV: 1-u, v'
                    mirror.operation = 'MULTIPLY_ADD'
                    mirror.location = (-1250, -240)
                    mirror.inputs[1].default_value = (-1.0, 1.0, 1.0)
                    mirror.inputs[2].default_value = (1.0, 0.0, 0.0)
                    tree.links.new(uv.outputs['UV'], mirror.inputs[0])

                    n_sdf_m = tree.nodes.new('ShaderNodeTexImage')
                    n_sdf_m.name = 'PMX_FaceSDF_Mirror'
                    n_sdf_m.image = sdf_img
                    n_sdf_m.location = (-1050, -240)
                    tree.links.new(mirror.outputs['Vector'], n_sdf_m.inputs['Vector'])

                    for tex_n, sdf_sock, edge_sock in (
                        (n_sdf, 'Face SDF', 'Face Edge'),
                        (n_sdf_m, 'Face SDF Mirror', 'Face Edge Mirror'),
                    ):
                        sp = tree.nodes.new('ShaderNodeSeparateColor')
                        sp.location = (-800, tex_n.location.y)
                        tree.links.new(tex_n.outputs['Color'], sp.inputs[0])
                        tree.links.new(sp.outputs[0], core.inputs[sdf_sock])
                        tree.links.new(sp.outputs[1], core.inputs[edge_sock])
                    tree.links.new(n_sdf.outputs['Alpha'], core.inputs['Face Mask'])
            else:
                face_mode_used = 'ELLIPSOID_3D'
                core.inputs['Face Normal Mix'].default_value = 1.0
                core.inputs['Face Ellipsoid Blend'].default_value = 0.88
                core.inputs['Face Soft'].default_value = 0.045
                core.inputs['Receive Shadow'].default_value = 0.35

        elif domain == 3:
            hair_spec_mode = str(row.get('pmx_hair_spec_mode') or 'AUTO').upper()
            hair_has_painted = bool(row.get('hair_painted_band', False))
            suppress_hair_spec = False
            if role == 'hair':
                if hair_spec_mode == 'TEXTURE':
                    suppress_hair_spec = True
                elif hair_spec_mode == 'AUTO' and hair_has_painted:
                    suppress_hair_spec = True
                core.inputs['Hair Spec'].default_value = 0.0 if suppress_hair_spec else preset.get('HairSpec', 0.24)
                core.inputs['Hair Soft'].default_value = preset.get('HairSoft', 0.45)
                core.inputs['Head Sphere'].default_value = preset.get('HeadSphere', 0.30)
                if not suppress_hair_spec:
                    _wire_procedural_hair_spec(tree, core, uv.outputs['UV'])
                _aov(tree, 'Hair', source=core.outputs['Hair Front'], location=(500, 620))

            # 纯 PMX 共享图集五金小配件自动拆分（仅无自带金属贴图的布料/皮革/丝袜槽尝试）
            metal_mask_img = None
            metal_mask_stats = None
            if (preset_name in {'cloth', 'leather', 'stocking'}
                    and bool(row.get('pmx_auto_metal_parts', True))
                    and role not in {'hair', 'face'}
                    and face_mesh_parts is not None):
                try:
                    from ..mapping import pmx_surface_detect
                    metal_mask_img, metal_mask_stats = pmx_surface_detect.build_pmx_metal_mask_image(
                        face_mesh_parts, source, owner,
                        relaxed=bool(row.get('pmx_metal_relaxed', False)),
                    )
                    if metal_mask_img is not None:
                        created_images.append(metal_mask_img)
                except Exception:
                    metal_mask_img = None

            # 优先复用 PMX 原生 mmd_sphere_tex（仅读其图像指针，绝不改原图像属性），
            # 无自带 sphere 时，metal / leather 自动使用程序化工作室 MatCap。
            sph_img, sph_type = _native_sphere_source(source)
            if sph_img is not None:
                mc_node = tree.nodes.new('ShaderNodeTexImage')
                mc_node.name = 'PMX_NativeSphere'
                mc_node.image = sph_img
                mc_node.extension = 'EXTEND'
                mc_node.location = (-680, -900)
                tree.links.new(maps.outputs['MatCap UV'], mc_node.inputs['Vector'])
                tree.links.new(mc_node.outputs['Color'], core.inputs['MatCap'])
                if sph_type == '2':
                    core.inputs['MatCap Mode'].default_value = 1.0
                    core.inputs['MatCap Alpha'].default_value = 0.55 if preset_name == 'metal' else 0.25 if not is_additive_slot else 0.60
                else:
                    core.inputs['MatCap Mode'].default_value = 2.0
                    core.inputs['MatCap Alpha'].default_value = 0.65 if preset_name == 'metal' else 0.42
            elif preset_name in {'metal', 'leather', 'weapon', 'stocking'} or metal_mask_img is not None:
                mc_img = studio_matcap_image(owner)
                mc_node = tree.nodes.new('ShaderNodeTexImage')
                mc_node.name = 'PMX_StudioMatCap'
                mc_node.image = mc_img
                mc_node.extension = 'EXTEND'
                mc_node.location = (-680, -900)
                tree.links.new(maps.outputs['MatCap UV'], mc_node.inputs['Vector'])
                tree.links.new(mc_node.outputs['Color'], core.inputs['MatCap'])
                core.inputs['MatCap Mode'].default_value = 2.0
                core.inputs['MatCap Alpha'].default_value = preset['MatCapAlpha']

            if metal_mask_img is not None:
                mk = tree.nodes.new('ShaderNodeTexImage')
                mk.name = 'PMX_AutoMetalMask'
                mk.image = metal_mask_img
                mk.extension = 'EXTEND'
                mk.location = (-880, -680)
                tree.links.new(uv.outputs['UV'], mk.inputs['Vector'])

                def _blend_socket(sock_name, base_val, target_val):
                    sock = core.inputs.get(sock_name)
                    if sock is None:
                        return
                    mix_v = tree.nodes.new('ShaderNodeMapRange')
                    mix_v.name = f'PMX_MetalMix_{sock_name.replace(" ", "")}'
                    mix_v.clamp = True
                    mix_v.inputs['From Min'].default_value = 0.0
                    mix_v.inputs['From Max'].default_value = 1.0
                    mix_v.inputs['To Min'].default_value = float(base_val)
                    mix_v.inputs['To Max'].default_value = float(target_val)
                    tree.links.new(mk.outputs['Color'], mix_v.inputs['Value'])
                    tree.links.new(mix_v.outputs['Result'], sock)

                _blend_socket('Metal', preset['Metal'], 0.88)
                _blend_socket('Chrome', preset['Chrome'], 1.0)
                _blend_socket('Spec Mask', preset['SpecMask'], 0.90)
                _blend_socket('MatCap Alpha', preset['MatCapAlpha'], 0.75)

            if float(preset.get('EmissionStrength', 0.0)) > 0.0:
                core.inputs['Emission Strength'].default_value = float(preset['EmissionStrength'])

        # 合成器眼透 AOV（face_decal/mouth 严格不写 Eye/Eyebrow AOV，防腮红透刘海）
        if role in _EYE_AOV_ROLES:
            _aov(tree, 'Eye', value=1.0, location=(500, -300))
        elif role in _BROW_AOV_ROLES:
            _aov(tree, 'Eyebrow', value=1.0, location=(500, -450))

        # 混合与单双面状态（忠实继承 PMX 原生双面设定）
        native_double = bool(getattr(getattr(source, 'mmd_material', None), 'is_double_sided', False))
        cull_flag = False if role in (_OPAQUE_DOUBLE_ROLES | _BLEND_DOUBLE_ROLES) else (not native_double)
        if role in _OPAQUE_DOUBLE_ROLES:
            blend_mode = 'OPAQUE'
        elif is_additive_slot:
            blend_mode = 'BLEND'
        elif role in _BLEND_DOUBLE_ROLES or transparent:
            blend_mode = 'BLEND'
        else:
            blend_mode = 'HASHED'
        overlap = False if blend_mode == 'BLEND' else None
        backend.apply_surface_render_state(
            surface, blend_mode, cull_flag,
            screen_refraction=False, transparency_overlap=overlap,
        )
        no_shadow = bool(role == 'fx' or is_additive_slot or transparent)
        if hasattr(surface, 'use_transparent_shadow'):
            surface.use_transparent_shadow = not no_shadow
        if no_shadow and hasattr(surface, 'shadow_method'):
            surface.shadow_method = 'NONE'

        # 描边构造材质
        outline = bpy.data.materials.new(surface.name + '::Outline')
        created.append(outline)
        outline.use_nodes = True
        ot = outline.node_tree
        ot.nodes.clear()
        o_out = ot.nodes.new('ShaderNodeOutputMaterial')
        o_out.location = (350, 0)
        o_grp = ot.nodes.new('ShaderNodeGroup')
        o_grp.node_tree = toon_outline.shader_group(owner)
        o_grp.name = 'OutlineShader'
        o_grp.label = 'ZZZ_Toon_Outline'
        o_grp.location = (0, 0)
        o_grp.width = 250
        o_grp.inputs['Domain'].default_value = domain
        if role == 'hair' and 'Is Hair' in o_grp.inputs:
            o_grp.inputs['Is Hair'].default_value = 1.0
        o_grp.inputs['OtherDataTex'].default_value = (1.0, 0.0, 0.0, 1.0)
        pal_lin = (*_srgb_to_linear(preset['OutlinePalette']), 1.0)
        for i in range(1, 6):
            o_grp.inputs['OutlineColor' + (str(i) if i > 1 else '')].default_value = pal_lin
        if is_additive_slot:
            # Additive overlay passes have no outline of their own; keep a transparent hull.
            ot.nodes.new('ShaderNodeBsdfTransparent')
            ot.links.new([n for n in ot.nodes if n.bl_idname == 'ShaderNodeBsdfTransparent'][0].outputs[0], o_out.inputs['Surface'])
        else:
            ot.links.new(o_grp.outputs['Shader'], o_out.inputs['Surface'])
        backend.apply_surface_render_state(outline, 'OPAQUE', True, screen_refraction=False)

        for mat in (surface, outline):
            mat['zzz_owned'] = True
            mat['zzz_owner'] = owner
            mat['preview_role'] = role
            mat['pmx_preset'] = preset_name

        for mat in (surface, outline):
            if getattr(mat, 'node_tree', None) is not None:
                node_layout.layout_tree(mat.node_tree, x_gap=115.0, y_pad=64.0)
        diagnostics = {
            'backend': 'PMX_STYLIZED',
            'owner': owner,
            'slot': int(row['slot']),
            'role': role,
            'domain': domain,
            'pmx_preset': preset_name,
            'face_shade_mode': face_mode_used,
            'face_sdf_channel_mode': sdf_channel_mode,
            'use_source_alpha': use_source_alpha,
            'emissive_from_base': bool(preset.get('emissive_from_base', False)),
            'transparent': transparent,
            'additive': is_additive_slot,
            'surface': surface.name,
            'outline': outline.name,
            'custom_sdf_path': custom_sdf_path if face_mode_used == 'CUSTOM_SDF' else '',
        }
        if sdf_bake_ms is not None:
            diagnostics['face_sdf_bake_ms'] = float(sdf_bake_ms)
        json.dumps(diagnostics, ensure_ascii=False, allow_nan=False)
        return surface, outline, diagnostics
    except Exception:
        for mat in reversed(created):
            if bpy is not None and bpy.data.materials.get(mat.name) == mat:
                bpy.data.materials.remove(mat, do_unlink=True)
        for img in reversed(created_images):
            if bpy is not None and bpy.data.images.get(img.name) == img:
                bpy.data.images.remove(img, do_unlink=True)
        raise
