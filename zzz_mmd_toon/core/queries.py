# SPDX-License-Identifier: GPL-3.0-or-later
"""无副作用的跨层只读查询，消除 core/scene/mmd/shader 之间的反向导入循环。"""
from contextlib import contextmanager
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
    if arm is None or getattr(arm, 'pose', None) is None:
        return None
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
    if gn is None:
        return _valid_sun(fallback)
    return _valid_sun(gn.get(LIGHT_KEY)) or _valid_sun(fallback) or _valid_sun(gn.get(LIGHT_DEFAULT_KEY))


def current_face_light(gn, fallback):
    if gn is None:
        return _valid_sun(fallback)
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


def _escape_path_key(text):
    return str(text).replace('\\', '\\\\').replace('"', '\\"')


def gn_mod_input_data_path(mod, ident):
    mod_name = _escape_path_key(mod.name)
    key = _escape_path_key(ident)
    if _gn_inputs_5x(mod) is not None:
        return 'modifiers["%s"].properties.inputs["%s"]["value"]' % (mod_name, key)
    return 'modifiers["%s"]["%s"]' % (mod_name, key)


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


def action_fcurve_groups(action):
    """Group F-Curves by the slot handle used by AnimData."""
    if action is None:
        return []
    direct = getattr(action, 'fcurves', None)
    if direct is not None:
        return [(None, list(direct))]
    groups = {}
    for layer in getattr(action, 'layers', ()) or ():
        for strip in getattr(layer, 'strips', ()) or ():
            for bag in getattr(strip, 'channelbags', ()) or ():
                handle = getattr(bag, 'slot_handle', None)
                if handle is None:
                    handle = getattr(getattr(bag, 'slot', None), 'handle', None)
                groups.setdefault(handle, []).extend(getattr(bag, 'fcurves', ()) or ())
    return list(groups.items())


def render_output_settings(render):
    # Explicitly restore media_type and file_format before dependent fields
    # (color_mode/depth/ffmpeg codec), avoiding Blender 5.x RNA order fragility.
    blocks = [render.image_settings]
    if (getattr(render, 'ffmpeg', None) is not None
            and (getattr(render.image_settings, 'media_type', None) == 'VIDEO'
                 or render.image_settings.file_format == 'FFMPEG')):
        blocks.append(render.ffmpeg)
    priority = {'media_type': 0, 'file_format': 1, 'format': 0, 'codec': 1}
    rows = []
    for block in blocks:
        props = [
            prop for prop in block.bl_rna.properties
            if not prop.is_readonly and prop.type in {'ENUM', 'BOOLEAN', 'INT', 'FLOAT', 'STRING'}
        ]
        props.sort(key=lambda prop: priority.get(prop.identifier, 10))
        for prop in props:
            rows.append((block, prop.identifier, getattr(block, prop.identifier)))
    return rows


@contextmanager
def temporary_render_output(scene):
    render = scene.render
    before = [
        (render, 'filepath', render.filepath),
        (render, 'resolution_x', render.resolution_x),
        (render, 'resolution_y', render.resolution_y),
        (render, 'resolution_percentage', render.resolution_percentage),
        *render_output_settings(render),
    ]
    if getattr(scene, 'eevee', None) is not None and hasattr(scene.eevee, 'taa_render_samples'):
        before.append((scene.eevee, 'taa_render_samples', scene.eevee.taa_render_samples))
    try:
        yield
    finally:
        primary = sys.exc_info()[1]
        failures = []
        for target, name, value in before:
            try:
                if getattr(target, name) != value:
                    setattr(target, name, value)
            except Exception as exc:
                failures.append((name, exc))
        if failures:
            error = primary or RuntimeError('部分正式输出设置恢复失败')
            for name, exc in failures:
                error.add_note(f'{name} · {exc}')
            if primary is None:
                raise error from failures[0][1]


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
