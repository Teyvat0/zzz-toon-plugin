# SPDX-License-Identifier: GPL-3.0-or-later
"""跨子包共享的不可变契约常量与属性键。"""

RENDER_POLICY = 'mmd-game.v5-stage-alpha'
MESH_GUARD_SCHEMA = 'authored-mesh.v3-shape-attribute-uv-structure'

EYE_SHADOW_ROLES = frozenset({'eye_shadow', 'eye_shadow_texture'})
EYE_SHADOW_TINT_SOCKET = 'EyeShadowTint'
EYE_SHADOW_TINT = (.713, .687, .687, 1.)

LIGHT_KEY = 'zzz_main_light'
LIGHT_DEFAULT_KEY = 'zzz_default_light'
LIGHT_FACE_KEY = 'zzz_face_light'
LIGHT_CHANNELS = frozenset({'color.r', 'color.g', 'color.b', 'energy'})
