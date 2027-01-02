# SPDX-License-Identifier: GPL-3.0-or-later
"""纯 Python 舞台、相机构图、灯光氛围与渲染出图预设定义（无 bpy 依赖）。"""
import math

DEFAULT_STAGE_PRESET = 'NONE'
DEFAULT_ASPECT_RATIO = '16:9'
DEFAULT_FRAMING_PRESET = 'FULL'
DEFAULT_LIGHT_PRESET = 'STUDIO_SOFT'
DEFAULT_RENDER_PRESET = 'STILL_HD'
DEFAULT_VIDEO_FORMAT = 'MP4'

STAGE_PRESETS = {
    'NONE': {
        'id': 'NONE',
        'label': '无舞台（纯背景）',
        'desc': '不生成地面与背景网格，保持纯粹暗中性世界背景',
        'film_transparent': False,
        'world_color': (0.050876, 0.050876, 0.050876),
        'world_strength': 1.0,
        'stage_color': (0.14, 0.14, 0.16),
        'accent_color': (0.85, 1.0, 0.18),
        'shadow_strength': 0.0,
        'needs_shadow_sun': False,
    },
    'SOLID_SHADOW': {
        'id': 'SOLID_SHADOW',
        'label': '极简纯色 + 接触影',
        'desc': '极简纯色棚拍背景配柔和地面接触影圆盘，凸显角色轮廓',
        'film_transparent': False,
        'world_color': (0.12, 0.13, 0.15),
        'world_strength': 1.0,
        'stage_color': (0.16, 0.17, 0.20),
        'accent_color': (0.35, 0.85, 1.0),
        'shadow_strength': 0.45,
        'needs_shadow_sun': True,
    },
    'STUDIO_CYC': {
        'id': 'STUDIO_CYC',
        'label': '无边弧形影棚',
        'desc': '平滑弧形无边影棚（Cyclorama），消除生硬地平线并承接主光柔和阴影',
        'film_transparent': False,
        'world_color': (0.07, 0.075, 0.09),
        'world_strength': 1.0,
        'stage_color': (0.20, 0.21, 0.24),
        'accent_color': (0.90, 0.92, 0.96),
        'shadow_strength': 0.50,
        'needs_shadow_sun': True,
    },
    'ZZZ_PEDESTAL': {
        'id': 'ZZZ_PEDESTAL',
        'label': '仿绝区零展示圆台',
        'desc': '斜切工业金属感双层展示圆台，内置酸柠黄/电光环状微自发光与工业暗背景',
        'film_transparent': False,
        'world_color': (0.025, 0.028, 0.036),
        'world_strength': 1.0,
        'stage_color': (0.085, 0.09, 0.105),
        'accent_color': (0.82, 1.0, 0.12),
        'shadow_strength': 0.55,
        'needs_shadow_sun': True,
    },
    'ZZZ_SCROLLING_BG': {
        'id': 'ZZZ_SCROLLING_BG',
        'label': '绝区零动态斜纹',
        'desc': '纯程序化 15° 无限斜向滚动暗工业背景，保留角色外溢 Bloom 且非 16:9 等比不拉伸',
        'film_transparent': False,
        'world_color': (0.032, 0.035, 0.044),
        'world_strength': 1.0,
        'stage_color': (0.045, 0.050, 0.064),
        'accent_color': (0.82, 1.0, 0.12),
        'shadow_strength': 0.0,
        'needs_shadow_sun': False,
    },
    'TRANSPARENT': {
        'id': 'TRANSPARENT',
        'label': '透明背景（Alpha）',
        'desc': '启用胶片透明通道输出纯净 PNG 角色抠图（Alpha 背景为 0）',
        'film_transparent': True,
        'world_color': (0.0, 0.0, 0.0),
        'world_strength': 1.0,
        'stage_color': (0.0, 0.0, 0.0),
        'accent_color': (0.82, 1.0, 0.12),
        'shadow_strength': 0.0,
        'needs_shadow_sun': False,
    },
}

STAGE_PRESET_ORDER = ('NONE', 'STUDIO_CYC', 'ZZZ_PEDESTAL', 'ZZZ_SCROLLING_BG', 'SOLID_SHADOW', 'TRANSPARENT')
STAGE_PRESET_ITEMS = tuple((k, STAGE_PRESETS[k]['label'], STAGE_PRESETS[k]['desc']) for k in STAGE_PRESET_ORDER)

ASPECT_RATIOS = {
    '16:9': {'id': '16:9', 'label': '16:9 横屏', 'desc': '宽屏横版视频 / 桌面壁纸（默认）', 'ratio': 16.0 / 9.0},
    '9:16': {'id': '9:16', 'label': '9:16 竖屏', 'desc': '短视频 / 手机竖屏舞蹈构图', 'ratio': 9.0 / 16.0},
    '4:3': {'id': '4:3', 'label': '4:3 经典', 'desc': '传统 4:3 标准比例', 'ratio': 4.0 / 3.0},
    '1:1': {'id': '1:1', 'label': '1:1 方形', 'desc': '头像 / 社交平台方形构图', 'ratio': 1.0},
}
ASPECT_RATIO_ORDER = ('16:9', '9:16', '4:3', '1:1')
ASPECT_RATIO_ITEMS = tuple((k, ASPECT_RATIOS[k]['label'], ASPECT_RATIOS[k]['desc']) for k in ASPECT_RATIO_ORDER)

FRAMING_PRESETS = {
    'FULL': {
        'id': 'FULL',
        'label': '全身',
        'desc': '完整囊括头顶至脚底，适合舞蹈与全身展示',
        'lens': 50.0,
        'margin': 0.08,
        'z_range': (0.0, 1.0),
        'yaw_deg': 0.0,
        'pitch_deg': 0.0,
        'focus_head': False,
    },
    'HALF': {
        'id': 'HALF',
        'label': '半身',
        'desc': '截取腰部以上半身人像，突出服饰与表情细节',
        'lens': 65.0,
        'margin': 0.06,
        'z_range': (0.48, 1.0),
        'yaw_deg': 0.0,
        'pitch_deg': -2.0,
        'focus_head': True,
    },
    'CLOSEUP': {
        'id': 'CLOSEUP',
        'label': '面部特写',
        'desc': '85mm 人像长焦近景聚焦面部与发丝（支持自动景深）',
        'lens': 85.0,
        'margin': 0.14,
        'z_range': (0.76, 1.0),
        'yaw_deg': 0.0,
        'pitch_deg': 0.0,
        'focus_head': True,
    },
    'HERO_45': {
        'id': 'HERO_45',
        'label': '侧 45° 英雄',
        'desc': '略微仰视与侧角英雄站姿构图，更有立体张力',
        'lens': 50.0,
        'margin': 0.11,
        'z_range': (0.0, 1.0),
        'yaw_deg': 32.0,
        'pitch_deg': -5.0,
        'focus_head': False,
    },
}
FRAMING_PRESET_ORDER = ('FULL', 'HALF', 'CLOSEUP', 'HERO_45')
FRAMING_PRESET_ITEMS = tuple((k, FRAMING_PRESETS[k]['label'], FRAMING_PRESETS[k]['desc']) for k in FRAMING_PRESET_ORDER)
LENS_PRESETS = (35.0, 50.0, 85.0)

LIGHT_PRESETS = {
    'STUDIO_SOFT': {
        'id': 'STUDIO_SOFT',
        'label': '棚拍柔光（默认）',
        'desc': '均衡清透的标准影棚侧前主光与温和屏幕边缘光',
        'azimuth_deg': -38.0,
        'elevation_deg': 34.0,
        'color': (1.0, 0.99, 0.98),
        'energy': 1.0,
        'rim_brightness': 1.0,
        'bloom_threshold': 0.58,
        'bloom_intensity': 0.72,
    },
    'DAYLIGHT': {
        'id': 'DAYLIGHT',
        'label': '晴朗日光',
        'desc': '高仰角明朗日光，色彩明快自然',
        'azimuth_deg': -28.0,
        'elevation_deg': 56.0,
        'color': (1.0, 0.97, 0.92),
        'energy': 1.15,
        'rim_brightness': 0.9,
        'bloom_threshold': 0.64,
        'bloom_intensity': 0.58,
    },
    'SUNSET': {
        'id': 'SUNSET',
        'label': '黄昏暖阳',
        'desc': '低角度金色夕阳斜射，拉长地面投影并强化暖色轮廓',
        'azimuth_deg': -62.0,
        'elevation_deg': 18.0,
        'color': (1.0, 0.74, 0.48),
        'energy': 1.15,
        'rim_brightness': 1.35,
        'bloom_threshold': 0.54,
        'bloom_intensity': 0.78,
    },
    'NEON_NIGHT': {
        'id': 'NEON_NIGHT',
        'label': '霓虹夜景',
        'desc': '冷调赛博电光氛围，增强边缘光与自发光辉光（绝配展示圆台）',
        'azimuth_deg': 52.0,
        'elevation_deg': 26.0,
        'color': (0.76, 0.88, 1.0),
        'energy': 0.95,
        'rim_brightness': 1.6,
        'bloom_threshold': 0.46,
        'bloom_intensity': 0.96,
    },
    'BACKLIT': {
        'id': 'BACKLIT',
        'label': '逆光轮廓',
        'desc': '后侧高对比逆光，强烈勾勒人物外轮廓与发丝光泽',
        'azimuth_deg': 152.0,
        'elevation_deg': 28.0,
        'color': (0.98, 0.94, 0.88),
        'energy': 1.1,
        'rim_brightness': 1.85,
        'bloom_threshold': 0.50,
        'bloom_intensity': 0.85,
    },
}
LIGHT_PRESET_ORDER = ('STUDIO_SOFT', 'DAYLIGHT', 'SUNSET', 'NEON_NIGHT', 'BACKLIT')
LIGHT_PRESET_ITEMS = tuple((k, LIGHT_PRESETS[k]['label'], LIGHT_PRESETS[k]['desc']) for k in LIGHT_PRESET_ORDER)

RENDER_PRESETS = {
    'PREVIEW': {
        'id': 'PREVIEW',
        'label': '快速预览',
        'desc': '720p · 16 采样 · 精简 EEVEE 开销，秒级调姿看效果',
        'height': 720,
        'samples': 16,
        'fps': 30,
        'output_kind': 'PNG',
        'fast_mode': True,
    },
    'STILL_HD': {
        'id': 'STILL_HD',
        'label': '高清静帧',
        'desc': '1080p · 64 采样 PNG 高清成片，兼顾抗锯齿与质感',
        'height': 1080,
        'samples': 64,
        'fps': 30,
        'output_kind': 'PNG',
        'fast_mode': False,
    },
    'DANCE_60FPS': {
        'id': 'DANCE_60FPS',
        'label': '60fps 舞蹈',
        'desc': '1080p · 60fps · 24 采样 + 轻量化 EEVEE 加速渲染舞蹈成片',
        'height': 1080,
        'samples': 24,
        'fps': 60,
        'output_kind': 'VIDEO',
        'fast_mode': True,
    },
}
RENDER_PRESET_ORDER = ('PREVIEW', 'STILL_HD', 'DANCE_60FPS')
RENDER_PRESET_ITEMS = tuple((k, RENDER_PRESETS[k]['label'], RENDER_PRESETS[k]['desc']) for k in RENDER_PRESET_ORDER)

VIDEO_FORMATS = {
    'MP4': ('MP4', 'MP4 (H.264)', '直接输出高兼容性 H.264 MP4 舞蹈视频'),
    'PNG_SEQ': ('PNG_SEQ', 'PNG 序列帧', '输出逐帧无损 PNG 透明/高清序列，便于后期剪辑合成'),
}
VIDEO_FORMAT_ITEMS = tuple(VIDEO_FORMATS[k] for k in ('MP4', 'PNG_SEQ'))


def resolution_for_aspect(height_px, aspect_key=None):
    """Compute (width_px, height_px) keeping legacy 4:3 when aspect_key is None."""
    h = max(128, min(4096, int(round(float(height_px)))))
    if aspect_key is None:
        return int(h * 4 / 3), h
    info = ASPECT_RATIOS.get(aspect_key, ASPECT_RATIOS[DEFAULT_ASPECT_RATIO])
    w = max(128, int(round((h * info['ratio']) / 2.0)) * 2)
    return w, h


def _clamp(value, low, high):
    return low if value < low else high if value > high else value


def _normalize(vec):
    length = math.sqrt(sum(c * c for c in vec))
    if length <= 1e-12:
        return (0.0, 0.0, 1.0)
    return tuple(c / length for c in vec)


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def sun_euler_from_angles(azimuth_deg, elevation_deg):
    """Convert (azimuth_deg, elevation_deg) to Blender XYZ Euler radians for SUN (+Z -> sun).

    Convention:
    - azimuth_deg = 0: sun in front (-Y), shining toward +Y
    - azimuth_deg = +90: sun on right (+X)
    - azimuth_deg = +-180: sun behind (+Y), backlit
    - elevation_deg = 0..90: horizon to zenith (+Z)
    """
    az = math.radians(float(azimuth_deg))
    el = math.radians(_clamp(float(elevation_deg), -89.0, 89.9))
    lz = _normalize((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el)))
    up = (0.0, 1.0, 0.0) if abs(lz[2]) > 0.995 else (0.0, 0.0, 1.0)
    lx = _normalize(_cross(up, lz))
    ly = _normalize(_cross(lz, lx))
    # Columns of R are (lx, ly, lz); extract Blender XYZ Euler (Rz @ Ry @ Rx).
    m00, m10, m20 = lx[0], lx[1], lx[2]
    m21, m22 = ly[2], lz[2]
    m11, m12 = ly[1], lz[1]
    ry = math.asin(_clamp(-m20, -1.0, 1.0))
    if abs(math.cos(ry)) > 1e-6:
        rx = math.atan2(m21, m22)
        rz = math.atan2(m10, m00)
    else:
        rx = math.atan2(-m12, m11)
        rz = 0.0
    return (rx, ry, rz)


def sun_angles_from_euler(rx, ry, rz):
    """Extract physical (azimuth_deg, elevation_deg) from Blender XYZ Euler radians."""
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # Third column of (Rz @ Ry @ Rx)
    ux = cz * sy * cx + sz * sx
    uy = sz * sy * cx - cz * sx
    uz = cy * cx
    ux, uy, uz = _normalize((ux, uy, uz))
    el_deg = math.degrees(math.asin(_clamp(uz, -1.0, 1.0)))
    if math.hypot(ux, uy) <= 1e-7:
        az_deg = 0.0
    else:
        az_deg = math.degrees(math.atan2(ux, -uy))
    return (round(az_deg, 4), round(el_deg, 4))
