# SPDX-License-Identifier: GPL-3.0-or-later
"""无副作用的跨层只读查询，消除 core/scene/mmd/shader 之间的反向导入循环。"""
import sys
from .constants import (
    EYE_SHADOW_ROLES,
    EYE_SHADOW_TINT_SOCKET,
    LIGHT_DEFAULT_KEY,
    LIGHT_FACE_KEY,
    LIGHT_KEY,
    RENDER_POLICY,
)


def head_bone(arm):
    """Language-independent aliases; no profile, character name or bone count."""
    for aliases in (
        {'頭'},
        {'head', '頭部', '头', '头部', '頭骨', 'bip001 head', 'bip001_head', 'bone_head', 'j_head', 'head_01'},
    ):
        found = [
            b for b in arm.pose.bones
            if (getattr(getattr(b, 'mmd_bone', None), 'name_j', '') or b.name).casefold() in aliases
            or b.name.casefold() in aliases
        ]
        if len(found) == 1:
            return found[0]
    return None


def _valid_sun(ob):
    if ob is None:
        return None
    try:
        if ob.type == 'LIGHT' and getattr(ob, 'data', None) is not None and ob.data.type == 'SUN':
            bpy_mod = sys.modules.get('bpy')
            if bpy_mod is None or not hasattr(bpy_mod, 'data') or ob.name in bpy_mod.data.objects:
                return ob
    except ReferenceError:
        return None
    return None


def current_light(gn, fallback):
    return _valid_sun(gn.get(LIGHT_KEY)) or _valid_sun(fallback) or fallback


def current_face_light(gn, fallback):
    return _valid_sun(gn.get(LIGHT_FACE_KEY)) or current_light(gn, fallback)


def eye_shadow_tint_input(material):
    """The one documented editable renderer input; graph/links stay guarded."""
    if material.get('zzz_render_policy') != RENDER_POLICY or material.get('preview_role') not in EYE_SHADOW_ROLES:
        return None
    tree = material.node_tree if material.use_nodes else None
    wrapper = tree.nodes.get('ZZZ_GameEnhancement') if tree else None
    if wrapper is None or wrapper.type != 'GROUP' or wrapper.node_tree is None:
        return None
    if wrapper.node_tree.get('zzz_eye_shadow_tint_control') != EYE_SHADOW_TINT_SOCKET:
        return None
    socket = wrapper.inputs.get(EYE_SHADOW_TINT_SOCKET)
    return socket if socket is not None and not socket.is_linked else None


def surface_blend_mode(mat):
    """读取材质表面混合模式，兼容 Legacy EEVEE blend_method 与 5.x surface_render_method。"""
    if hasattr(mat, 'blend_method'):
        return mat.blend_method
    if hasattr(mat, 'surface_render_method'):
        return mat.surface_render_method
    return 'OPAQUE'


def scene_compositor_tree(scene):
    """兼容 Blender 4.x (scene.node_tree) 与 Blender 5.x (scene.compositing_node_group)。"""
    if scene is None:
        return None
    group = getattr(scene, 'compositing_node_group', None)
    if group is not None:
        return group
    if getattr(scene, 'use_nodes', False):
        return getattr(scene, 'node_tree', None)
    return None
