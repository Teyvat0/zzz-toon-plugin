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

# 参考 FBX 空间投射写入的自定义网格属性名（由 mmd/fbx_transfer 写入、shader/outline_geometry 条件读取）
FBX_SMOOTH_NORMAL_LOCAL_ATTR = 'ZZZ_OutlineSmoothLocal'
FBX_OUTLINE_WIDTH_MASK_ATTR = 'ZZZ_OutlineWidthMask'
FBX_OUTLINE_ZOFFSET_MASK_ATTR = 'ZZZ_OutlineZOffsetMask'
