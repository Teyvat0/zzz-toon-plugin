# SPDX-License-Identifier: GPL-3.0-or-later
"""跨子包共享的不可变契约常量与属性键。"""

import unicodedata

RENDER_POLICY = 'mmd-npr53.v1'
ADDITIVE_OVERLAY_MARK = '+'


def is_additive_overlay(name):
    """MMD/ZZZ rips mark additive overlay passes with a trailing '+' (e.g. 髮+, 衣+).

    The single rule for every path (JSON mapping, PMX classify, materials, renderer, UI).
    NFKC folds a full-width '＋'. A '+' inside the name (e.g. 'a+b') is not a mark.
    """
    return unicodedata.normalize('NFKC', str(name or '')).strip().endswith(ADDITIVE_OVERLAY_MARK)
MESH_GUARD_SCHEMA = 'authored-mesh.v3-shape-attribute-uv-structure'

EYE_SHADOW_ROLES = frozenset({'eye_shadow', 'eye_shadow_texture'})
EYE_SHADOW_TINT_SOCKET = 'EyeShadowTint'
EYE_SHADOW_TINT = (.713, .687, .687, 1.)

LIGHT_KEY = 'zzz_main_light'
LIGHT_DEFAULT_KEY = 'zzz_default_light'
LIGHT_FACE_KEY = 'zzz_face_light'
LIGHT_CHANNELS = frozenset({'color.r', 'color.g', 'color.b', 'energy'})

PAUSED_EYE_PROP = 'zzz_paused_eye_layer'
EYE_SLEEP_EPSILON = 1e-4
MANAGED_EYE_SAMPLES_PROP = 'zzz_managed_eye_samples'
EYE_AUTO_EXCLUDED_PROP = 'zzz_eye_auto_excluded'
EYE_LAYER_MAX_SAMPLES = 16
LIGHT_VEIL_OWNERS_PROP = 'zzz_light_veil_owners'
LIGHT_VEIL_NODE = 'ZZZ_LightVeil'

# 参考 FBX 空间投射写入的自定义网格属性名（由 mmd/fbx_transfer 写入、shader/outline_geometry 条件读取）
FBX_SMOOTH_NORMAL_LOCAL_ATTR = 'ZZZ_OutlineSmoothLocal'
FBX_OUTLINE_WIDTH_MASK_ATTR = 'ZZZ_OutlineWidthMask'
FBX_OUTLINE_ZOFFSET_MASK_ATTR = 'ZZZ_OutlineZOffsetMask'


SPECIAL_SURFACE_OPTIONS = (
    ('NONE', '标准 Toon', ''),
    ('CLOTH_BACK', '织物背面 UV', '背面颜色使用网格第二 UV'),
    ('LEATHER', '方向性皮革', '窄高光沿网格切线分布'),
    ('GLASS', '折射玻璃', '透明槽使用折射与边缘反光'),
    ('FLOW', '饰品流光', '使用 UV 与帧号驱动的自发光条纹'),
    ('MATCAP_ROLL', '滚动 MatCap', '沿 UV 横向滚动已配置的 MatCap'),
)
