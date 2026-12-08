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


def _gn_inputs_5x(mod):
    props = getattr(mod, 'properties', None)
    return getattr(props, 'inputs', None) if props is not None else None


def gn_mod_has_input(mod, ident):
    """兼容 Blender 4.x (mod[ident]) 与 Blender 5.x (mod.properties.inputs[ident]['value'])。"""
    inputs = _gn_inputs_5x(mod)
    if inputs is not None:
        return ident in inputs and 'value' in inputs[ident]
    try:
        return ident in mod
    except TypeError:
        return False


def gn_mod_get_input(mod, ident):
    inputs = _gn_inputs_5x(mod)
    if inputs is not None:
        return inputs[ident]['value']
    return mod[ident]


def gn_mod_set_input(mod, ident, value):
    inputs = _gn_inputs_5x(mod)
    if inputs is not None:
        inputs[ident]['value'] = value
    else:
        mod[ident] = value


def gn_mod_input_data_path(mod, ident):
    if _gn_inputs_5x(mod) is not None:
        return 'modifiers["%s"].properties.inputs["%s"]["value"]' % (mod.name, ident)
    return 'modifiers["%s"]["%s"]' % (mod.name, ident)


def action_fcurves(action):
    """兼容 Blender 4.x (action.fcurves) 与 Blender 5.0+ Slotted Actions (layers -> strips -> channelbags)。"""
    if action is None:
        return []
    direct = getattr(action, 'fcurves', None)
    if direct is not None:
        return list(direct)
    curves = []
    for layer in getattr(action, 'layers', ()) or ():
        for strip in getattr(layer, 'strips', ()) or ():
            for bag in getattr(strip, 'channelbags', ()) or ():
                curves.extend(getattr(bag, 'fcurves', ()) or ())
    return curves


def set_image_format(image_settings, file_format, color_mode=None):
    """兼容 Blender 4.x 与 Blender 5.x (需先切换 media_type 再设 file_format)。"""
    if hasattr(image_settings, 'media_type'):
        if file_format == 'FFMPEG':
            image_settings.media_type = 'VIDEO'
        elif file_format == 'OPEN_EXR_MULTILAYER':
            image_settings.media_type = 'MULTI_LAYER_IMAGE'
        else:
            image_settings.media_type = 'IMAGE'
    image_settings.file_format = file_format
    if color_mode is not None:
        try:
            image_settings.color_mode = color_mode
        except TypeError:
            pass


def get_image_format_state(image_settings):
    """记录 image_settings 的 media_type / file_format / color_mode 状态。"""
    return (
        getattr(image_settings, 'media_type', None),
        image_settings.file_format,
        image_settings.color_mode,
    )


def restore_image_format_state(image_settings, state):
    """恢复由 get_image_format_state 保存的格式状态。"""
    saved_media, saved_format, saved_mode = state
    if saved_media is not None and hasattr(image_settings, 'media_type'):
        image_settings.media_type = saved_media
    set_image_format(image_settings, saved_format, saved_mode)
