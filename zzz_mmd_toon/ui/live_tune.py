# SPDX-License-Identifier: GPL-3.0-or-later
"""实时微调读写回调与舞台/灯光/相机属性更新钩子。"""
import logging
import bpy
from ..core import characters
from ..core.queries import gn_mod_get_input, gn_mod_has_input, gn_mod_set_input, scene_compositor_tree
from ..core.ui_hooks import _POPULATING, clear_panel_cache
from ..scene import compositor_post, lighting, renderer, stage, stage_presets
from ..shader import hair_veil, skin_smooth_gn
from . import ui_text

def _is_sun(self, ob):
    if ob is None or ob.type != 'LIGHT' or getattr(ob, 'data', None) is None or ob.data.type != 'SUN':
        return False
    scene = _owner_scene(self)
    return scene is None or scene.objects.get(ob.name) == ob


def _set_main_light(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    gn = lighting.group_for(scene) if scene is not None else None
    try:
        if gn is not None:
            light = self.main_light
            if light is not None and scene.objects.get(light.name) != light:
                raise ValueError('主光必须属于当前场景')
            prev_light = lighting.current(gn, gn.get(lighting.DEFAULT_KEY))
            if scene.get(characters.REGISTRY):
                resolved = [lighting.group_for(scene, member.owner) for member in characters.list_characters(scene)
                            if not member.error]
                if any(group is None for group in resolved):
                    raise RuntimeError('主光绑定缺少角色节点')
                for group in set([gn, *resolved]):
                    lighting.set_main_light(group, light if light is not None else gn.get(lighting.DEFAULT_KEY))
            else:
                lighting.set_main_light(gn, light)
            if scene.get('zzz_char_shadow_iso'):
                new_light = lighting.current(gn, gn.get(lighting.DEFAULT_KEY))
                if prev_light != new_light:
                    lighting.release_managed_char_shadow_isolation_on_light(prev_light)
                lighting.sync_character_shadow_isolation(scene, True)
    except Exception as exc:
        self.status, self.status_kind = '切换主光失败：%s' % exc, 'warn'
        if gn is not None:
            _POPULATING[0] = True
            try:
                self.main_light = lighting.current(gn, gn.get(lighting.DEFAULT_KEY))
            except Exception:
                pass
            finally:
                _POPULATING[0] = False


def _set_face_light(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    owner = characters.active_owner(scene)
    gn = lighting.group_for(scene, owner) if scene is not None and owner else None
    try:
        if gn is not None:
            light = self.face_light
            if light is not None and scene.objects.get(light.name) != light:
                raise ValueError('面部主光必须属于当前场景')
            lighting.set_face_light(gn, light)
    except Exception as exc:
        self.status, self.status_kind = '切换面部主光失败：%s' % exc, 'warn'
        if gn is not None:
            _POPULATING[0] = True
            try:
                self.face_light = lighting._valid_sun(gn.get(lighting.FACE_KEY))
            except Exception:
                pass
            finally:
                _POPULATING[0] = False


_log = logging.getLogger(__name__)
_DEFERRED_TASKS = {}
_DEFERRED_SEQ = [0]
_OUTLINE_FIRST_CACHE = {}


def clear_deferred():
    """Invalidate all pending debounced UI callbacks (called on unregister / load)."""
    _DEFERRED_SEQ[0] += 1
    _DEFERRED_TASKS.clear()
    _OUTLINE_FIRST_CACHE.clear()


def _defer(key, fn, delay=0.0):
    """Run UI-heavy or datablock-mutating callbacks safely outside Blender's RNA draw/update stack."""
    if getattr(bpy.app, 'background', False) or not hasattr(bpy.app, 'timers'):
        fn()
        return
    _DEFERRED_SEQ[0] += 1
    token = _DEFERRED_SEQ[0]
    _DEFERRED_TASKS[key] = token

    def _runner():
        if _DEFERRED_TASKS.get(key) != token:
            return None
        _DEFERRED_TASKS.pop(key, None)
        try:
            fn()
        except Exception:
            # 滑杆回调失败时界面看不出来，至少让控制台里有记录
            _log.warning('延迟执行的界面任务失败: %s', key, exc_info=True)
        return None

    bpy.app.timers.register(_runner, first_interval=max(0.0, float(delay)))


def _owner_scene(settings):
    scene = getattr(settings, 'id_data', None)
    return scene if isinstance(scene, bpy.types.Scene) else bpy.context.scene


def _comp_node(scene, name):
    tree = scene_compositor_tree(scene)
    return tree.nodes.get(name) if tree else None


def _tag_compositor(scene):
    tree = scene_compositor_tree(scene)
    if tree is not None:
        tree.update_tag()


def _outline_scale_sockets(scene, owner=None):
    owner = characters.active_owner(scene) if owner is None else owner
    if not scene or not owner:
        return []
    result = []
    for ob in scene.objects:
        if ob.type != 'MESH' or ob.get('zzz_owner') != owner:
            continue
        for mod in ob.modifiers:
            if mod.type == 'NODES' and mod.node_group and mod.node_group.get('zzz_owner') == owner:
                if hasattr(mod.node_group, 'interface'):
                    ident = next((s.identifier for s in mod.node_group.interface.items_tree
                                  if getattr(s, 'in_out', '') == 'INPUT' and s.name == 'Global Scale'), None)
                    if ident is not None and gn_mod_has_input(mod, ident):
                        result.append((ob, mod, ident))
    return result


def _first_outline_scale_socket(scene, owner=None):
    if not scene:
        return None
    owner = characters.active_owner(scene) if owner is None else owner
    if not owner:
        return None
    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    cache_key = (scene_ptr, owner)
    cached = _OUTLINE_FIRST_CACHE.get(cache_key)
    if cached is not None:
        obj_name, mod_name, ident = cached
        ob = characters.scene_object(scene, obj_name)
        if ob is not None and ob.type == 'MESH' and ob.get('zzz_owner') == owner:
            mod = ob.modifiers.get(mod_name)
            if mod is not None and mod.type == 'NODES' and mod.node_group and mod.node_group.get('zzz_owner') == owner:
                if gn_mod_has_input(mod, ident):
                    return (ob, mod, ident)
        _OUTLINE_FIRST_CACHE.pop(cache_key, None)
    for ob in scene.objects:
        if ob.type != 'MESH' or ob.get('zzz_owner') != owner:
            continue
        for mod in ob.modifiers:
            if mod.type == 'NODES' and mod.node_group and mod.node_group.get('zzz_owner') == owner:
                if hasattr(mod.node_group, 'interface'):
                    ident = next((s.identifier for s in mod.node_group.interface.items_tree
                                  if getattr(s, 'in_out', '') == 'INPUT' and s.name == 'Global Scale'), None)
                    if ident is not None and gn_mod_has_input(mod, ident):
                        _OUTLINE_FIRST_CACHE[cache_key] = (ob.name, mod.name, ident)
                        return (ob, mod, ident)
    return None


def _get_live_outline(self):
    scene = _owner_scene(self)
    owner = characters.active_owner(scene)
    if not owner:
        return 1.0
    key = ('live_outline', scene.name, owner)
    if key in _DEFERRED_TASKS and '_live_outline_scale' in self and self.get('_live_outline_owner') == (owner or ''):
        return float(self['_live_outline_scale'])
    item = _first_outline_scale_socket(scene, owner)
    if item is None:
        return float(self.get('_live_outline_scale', 1.0))
    ob, mod, ident = item
    return float(gn_mod_get_input(mod, ident))


def _set_live_outline(self, value):
    val = max(0.05, min(5.0, float(value)))
    scene = _owner_scene(self)
    if scene is None:
        return
    owner = characters.active_owner(scene)
    if not owner:
        return
    self['_live_outline_scale'] = val
    self['_live_outline_owner'] = owner or ''
    scene_name = scene.name
    key = ('live_outline', scene_name, owner)

    def _apply():
        sc = bpy.data.scenes.get(scene_name)
        if sc is None:
            return
        for ob, mod, ident in _outline_scale_sockets(sc, owner):
            gn_mod_set_input(mod, ident, val)
            ob.update_tag()
        if hasattr(sc, 'zzz_toon') and sc.zzz_toon.get('_live_outline_owner') == (owner or ''):
            for prop in ('_live_outline_scale', '_live_outline_owner'):
                if prop in sc.zzz_toon:
                    del sc.zzz_toon[prop]

    _defer(key, _apply, delay=0.08)


def _get_view_exposure(self):
    scene = _owner_scene(self)
    return float(scene.view_settings.exposure) if scene else 0.0


def _set_view_exposure(self, value):
    scene = _owner_scene(self)
    if scene is None:
        return
    scene.view_settings.exposure = max(-3.0, min(3.0, float(value)))


def _get_view_temperature(self):
    scene = _owner_scene(self)
    if scene is None:
        return 6500.0
    vs = scene.view_settings
    if not hasattr(vs, 'use_white_balance') or not hasattr(vs, 'white_balance_temperature'):
        return 6500.0
    return float(vs.white_balance_temperature) if vs.use_white_balance else 6500.0


def _set_view_temperature(self, value):
    scene = _owner_scene(self)
    if scene is None:
        return
    vs = scene.view_settings
    if not hasattr(vs, 'use_white_balance') or not hasattr(vs, 'white_balance_temperature'):
        return
    vs.use_white_balance = True
    vs.white_balance_temperature = max(4500.0, min(10000.0, float(value)))


def _get_view_tint(self):
    scene = _owner_scene(self)
    if scene is None:
        return 0.0
    vs = scene.view_settings
    if not hasattr(vs, 'use_white_balance') or not hasattr(vs, 'white_balance_tint'):
        return 0.0
    return float(vs.white_balance_tint) if vs.use_white_balance else 0.0


def _set_view_tint(self, value):
    scene = _owner_scene(self)
    if scene is None:
        return
    vs = scene.view_settings
    if not hasattr(vs, 'use_white_balance') or not hasattr(vs, 'white_balance_tint'):
        return
    vs.use_white_balance = True
    vs.white_balance_tint = max(-50.0, min(50.0, float(value)))


def _get_lut_mode(self):
    node = _comp_node(_owner_scene(self), 'ZZZ_ToneLUT')
    if node is None or 'Mode' not in node.inputs:
        return 1
    mode_val = max(0, min(2, int(round(node.inputs['Mode'].default_value))))
    if mode_val == 0 and self.get('_lut_want_external'):
        if compositor_post.external_lut_image(node) is None:
            return 2
    return mode_val


def _set_lut_mode(self, value):
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_ToneLUT')
    if node is not None and 'Mode' in node.inputs:
        socket = node.inputs['Mode']
        val = int(value)
        if val == 2 and compositor_post.external_lut_image(node) is None:
            self['_lut_want_external'] = True
            if socket.default_value > 1.5:
                socket.default_value = 0.
            self.status, self.status_kind = '外部 LUT 不可用，已保留安全色调模式，请先载入 LUT。', 'warn'
        else:
            self['_lut_want_external'] = False
            socket.default_value = float(val)
        _tag_compositor(scene)


def _get_bloom_enabled(self):
    node = _comp_node(_owner_scene(self), 'ZZZ_MultiBloom')
    if node is None or 'Enabled' not in node.inputs:
        return True
    return float(node.inputs['Enabled'].default_value) > 0.5


def _set_bloom_enabled(self, value):
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_MultiBloom')
    if node is not None and 'Enabled' in node.inputs:
        node.inputs['Enabled'].default_value = 1.0 if value else 0.0
        _tag_compositor(scene)


def _get_eye_opacity(self):
    scene = _owner_scene(self)
    owner = characters.active_owner(scene) if scene is not None else None
    if scene is not None and owner and hair_veil.is_enabled(scene, owner):
        return hair_veil.get_light_veil_strength(scene, owner)
    node = _comp_node(scene, characters.eye_node_name(scene))
    if node is not None and 'EyeOpacity' in node.inputs:
        return float(node.inputs['EyeOpacity'].default_value)
    return float(self.get('_eye_opacity', 0.30))


def _set_eye_opacity(self, value):
    val = max(0.0, min(1.0, float(value)))
    self['_eye_opacity'] = val
    scene = _owner_scene(self)
    owner = characters.active_owner(scene) if scene is not None else None
    if scene is not None and owner and hair_veil.is_enabled(scene, owner):
        hair_veil.set_light_veil_strength(scene, owner, val)
        if hasattr(scene, 'update_tag'):
            scene.update_tag()
        return
    node = _comp_node(scene, characters.eye_node_name(scene))
    if node is not None and 'EyeOpacity' in node.inputs:
        node.inputs['EyeOpacity'].default_value = val
        renderer.sync_eye_layer_sleep(scene)
        _tag_compositor(scene)
        if scene is not None and hasattr(scene, 'update_tag'):
            scene.update_tag()


def _get_brow_opacity(self):
    scene = _owner_scene(self)
    node = _comp_node(scene, characters.eye_node_name(scene))
    if node is not None and 'BrowOpacity' in node.inputs:
        return float(node.inputs['BrowOpacity'].default_value)
    return float(self.get('_brow_opacity', 0.20))


def _set_brow_opacity(self, value):
    val = max(0.0, min(1.0, float(value)))
    self['_brow_opacity'] = val
    scene = _owner_scene(self)
    node = _comp_node(scene, characters.eye_node_name(scene))
    if node is not None and 'BrowOpacity' in node.inputs:
        node.inputs['BrowOpacity'].default_value = val
        renderer.sync_eye_layer_sleep(scene)
        _tag_compositor(scene)
        if scene is not None and hasattr(scene, 'update_tag'):
            scene.update_tag()


def _get_comp_float(settings, node_name, sock_name, default, lo, hi):
    node = _comp_node(_owner_scene(settings), node_name)
    if node is not None and sock_name in node.inputs:
        return max(lo, min(hi, float(node.inputs[sock_name].default_value)))
    return float(default)


def _set_comp_float(settings, node_name, sock_name, value, lo, hi):
    val = max(lo, min(hi, float(value)))
    scene = _owner_scene(settings)
    node = _comp_node(scene, node_name)
    if node is not None and sock_name in node.inputs:
        node.inputs[sock_name].default_value = val
        _tag_compositor(scene)


def _get_rim_brightness(self):
    return _get_comp_float(self, 'Group', 'Brightness', 1.0, 0.0, 10.0)


def _set_rim_brightness(self, value):
    _set_comp_float(self, 'Group', 'Brightness', value, 0.0, 10.0)


def _get_rim_width(self):
    return _get_comp_float(self, 'Group', 'Width', 6.0, 0.0, 12.0)


def _set_rim_width(self, value):
    _set_comp_float(self, 'Group', 'Width', value, 0.0, 12.0)


def _get_chromatic(self):
    return _get_comp_float(self, 'ZZZ_ArtGrade', 'Chromatic', 0.0, 0.0, 1.0)


def _set_chromatic(self, value):
    _set_comp_float(self, 'ZZZ_ArtGrade', 'Chromatic', value, 0.0, 1.0)


def _get_lut_strength(self):
    return _get_comp_float(self, 'ZZZ_ToneLUT', 'Strength', 1.0, 0.0, 1.0)


def _set_lut_strength(self, value):
    _set_comp_float(self, 'ZZZ_ToneLUT', 'Strength', value, 0.0, 1.0)


def _get_lut_exposure(self):
    return _get_comp_float(self, 'ZZZ_ToneLUT', 'Exposure', 1.0, 0.1, 4.0)


def _set_lut_exposure(self, value):
    _set_comp_float(self, 'ZZZ_ToneLUT', 'Exposure', value, 0.1, 4.0)


def _get_lut_contrast(self):
    return _get_comp_float(self, 'ZZZ_ToneLUT', 'Contrast', 1.12, 0.5, 2.0)


def _set_lut_contrast(self, value):
    _set_comp_float(self, 'ZZZ_ToneLUT', 'Contrast', value, 0.5, 2.0)


def _get_bloom_mode(self):
    node = _comp_node(_owner_scene(self), 'ZZZ_MultiBloom')
    if node is None or 'Mode' not in node.inputs:
        return 1
    return 1 if float(node.inputs['Mode'].default_value) > 0.5 else 0


def _set_bloom_mode(self, value):
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_MultiBloom')
    if node is not None and 'Mode' in node.inputs:
        is_game = int(value) == 1 if isinstance(value, (int, float)) else str(value) == '1'
        node.inputs['Mode'].default_value = 1.0 if is_game else 0.0
        _tag_compositor(scene)


def _get_bloom_threshold(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'Threshold', 0.58, 0.0, 10.0)


def _set_bloom_threshold(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'Threshold', value, 0.0, 10.0)


def _get_bloom_intensity(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'Intensity', 0.72, 0.0, 3.0)


def _set_bloom_intensity(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'Intensity', value, 0.0, 3.0)


def _get_bloom_radius(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'Radius', 1.0, 0.25, 2.5)


def _set_bloom_radius(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'Radius', value, 0.25, 2.5)


def _get_bloom_soft_glow(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'SoftGlow', 1.0, 0.0, 2.0)


def _set_bloom_soft_glow(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'SoftGlow', value, 0.0, 2.0)


def _get_bloom_tint(self):
    node = _comp_node(_owner_scene(self), 'ZZZ_MultiBloom')
    if node is not None and 'Tint' in node.inputs:
        return tuple(float(v) for v in node.inputs['Tint'].default_value[:4])
    return (1.0, 1.0, 1.0, 1.0)


def _set_bloom_tint(self, value):
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_MultiBloom')
    if node is not None and 'Tint' in node.inputs:
        node.inputs['Tint'].default_value = tuple(max(0.0, min(1.0, float(v))) for v in value[:4])
        _tag_compositor(scene)


def _on_stage_preset_change(self, context):
    if _POPULATING[0]:
        return
    preset = stage_presets.STAGE_PRESETS.get(self.stage_preset, stage_presets.STAGE_PRESETS['NONE'])
    _POPULATING[0] = True
    try:
        self.stage_color = preset['stage_color']
        self.stage_accent_color = preset['accent_color']
        self.stage_shadow_strength = preset['shadow_strength']
    finally:
        _POPULATING[0] = False
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        scene_name = scene.name

        def _apply():
            sc = bpy.data.scenes.get(scene_name)
            if sc is None or not hasattr(sc, 'zzz_toon'):
                return
            st = sc.zzz_toon
            try:
                with bpy.context.temp_override(scene=sc):
                    stage.apply_stage(
                        bpy.context, sc, st.stage_preset,
                        stage_color=st.stage_color,
                        accent_color=st.stage_accent_color,
                        shadow_strength=st.stage_shadow_strength,
                        floor_collider=st.floor_collider,
                    )
            except Exception as exc:
                st.status, st.status_kind = '切换舞台失败：%s' % exc, 'warn'

        _defer(('stage_preset', scene_name), _apply, delay=0.0)


def _on_stage_look_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        try:
            stage.update_stage_look(
                scene,
                stage_color=self.stage_color,
                accent_color=self.stage_accent_color,
                shadow_strength=self.stage_shadow_strength,
            )
        except Exception as exc:
            self.status, self.status_kind = '调节舞台外观失败：%s' % exc, 'warn'


def _on_floor_collider_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        scene_name = scene.name

        def _apply():
            sc = bpy.data.scenes.get(scene_name)
            if sc is None or not hasattr(sc, 'zzz_toon'):
                return
            st = sc.zzz_toon
            try:
                with bpy.context.temp_override(scene=sc):
                    stage.sync_floor_collider(sc, sc.get('zzz_owner'), st.floor_collider)
            except Exception as exc:
                st.status, st.status_kind = '切换防穿透地板失败：%s' % exc, 'warn'

        _defer(('floor_collider', scene_name), _apply, delay=0.0)


def _on_camera_framing_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        scene_name = scene.name

        def _apply():
            sc = bpy.data.scenes.get(scene_name)
            if sc is None or not hasattr(sc, 'zzz_toon'):
                return
            st = sc.zzz_toon
            try:
                with bpy.context.temp_override(scene=sc):
                    stage.apply_camera_framing(
                        bpy.context, sc,
                        framing=st.framing_preset,
                        aspect_ratio=st.aspect_ratio,
                        lens=st.camera_lens,
                        dof_enabled=st.dof_enabled,
                        dof_fstop=st.dof_fstop,
                        vmd_camera_yield=st.vmd_camera_yield,
                    )
            except Exception as exc:
                st.status, st.status_kind = '切换构图失败：%s' % exc, 'warn'

        _defer(('camera_framing', scene_name), _apply, delay=0.02)


def _on_camera_lens_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        try:
            stage.apply_camera_lens(scene, self.camera_lens)
        except Exception as exc:
            self.status, self.status_kind = '调节焦距失败：%s' % exc, 'warn'


def _on_camera_dof_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        try:
            stage.apply_camera_dof(scene, dof_enabled=self.dof_enabled, dof_fstop=self.dof_fstop)
        except Exception as exc:
            self.status, self.status_kind = '调节景深失败：%s' % exc, 'warn'


def _on_light_preset_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None:
        try:
            stage.apply_light_preset(scene, self.light_preset)
        except Exception as exc:
            self.status, self.status_kind = '切换灯光氛围失败：%s' % exc, 'warn'


def _get_sun_azimuth(self):
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None:
        return stage.get_sun_angles(scene)[0]
    return float(self.get('_sun_az', -38.0))


def _set_sun_azimuth(self, value):
    az = max(-180.0, min(180.0, float(value)))
    self['_sun_az'] = az
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None:
        el = stage.get_sun_angles(scene)[1]
        stage.set_sun_angles(scene, az, el)


def _get_sun_elevation(self):
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None:
        return stage.get_sun_angles(scene)[1]
    return float(self.get('_sun_el', 34.0))


def _set_sun_elevation(self, value):
    el = max(-15.0, min(85.0, float(value)))
    self['_sun_el'] = el
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None:
        az = stage.get_sun_angles(scene)[0]
        stage.set_sun_angles(scene, az, el)


def _on_skin_smooth_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None:
        skin_smooth_gn.set_scene_state(
            scene,
            enabled=bool(self.skin_smooth),
            strength=float(self.skin_smooth_strength),
        )


def _on_eye_layer_optimize_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None:
        renderer.sync_eye_layer(scene)
        clear_panel_cache()
        scene.update_tag()


def _on_char_shadow_iso_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is None:
        return
    res = lighting.sync_character_shadow_isolation(scene, bool(self.prevent_inter_char_shadow))
    if res.get('status') == 'skipped_custom_ll':
        self.status = '主光已配置自定义灯光链接，已跳过自动隔离以保护你的原设置。'
        self.status_kind = 'warn'
    clear_panel_cache()
    scene.update_tag()


def _on_eye_through_mode_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is None:
        return
    owner = characters.active_owner(scene)
    if not owner:
        return
    mode = str(self.eye_through_mode or 'HIGH_PRECISION')
    if mode == 'LIGHTWEIGHT':
        strength = max(0.05, float(self.get('_eye_opacity', 0.45)))
        hair_veil.apply_light_veil(scene, owner, True, strength=strength)
        renderer.sync_eye_layer_sleep(scene)
    elif mode == 'OFF':
        hair_veil.apply_light_veil(scene, owner, False)
        node = _comp_node(scene, characters.eye_node_name(scene))
        if node is not None:
            for sname in ('EyeOpacity', 'BrowOpacity'):
                sock = node.inputs.get(sname)
                if sock is not None and not sock.is_linked:
                    sock.default_value = 0.0
        renderer.sync_eye_layer_sleep(scene)
        _tag_compositor(scene)
    else:
        hair_veil.apply_light_veil(scene, owner, False)
        node = _comp_node(scene, characters.eye_node_name(scene))
        if node is not None:
            e_sock = node.inputs.get('EyeOpacity')
            b_sock = node.inputs.get('BrowOpacity')
            if e_sock is not None and not e_sock.is_linked and float(e_sock.default_value) <= 1e-4:
                e_sock.default_value = max(0.05, float(self.get('_eye_opacity', 0.30)))
            if b_sock is not None and not b_sock.is_linked and float(b_sock.default_value) <= 1e-4:
                b_sock.default_value = max(0.05, float(self.get('_brow_opacity', 0.20)))
        renderer.sync_eye_layer_sleep(scene)
        _tag_compositor(scene)
    if hasattr(scene, 'update_tag'):
        scene.update_tag()


def _on_render_preset_change(self, context):
    if _POPULATING[0]:
        return
    preset = stage_presets.RENDER_PRESETS.get(self.render_preset, stage_presets.RENDER_PRESETS['STILL_HD'])
    _POPULATING[0] = True
    try:
        self.samples = int(preset['samples'])
        self.resolution = int(preset['height'])
    finally:
        _POPULATING[0] = False
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None:
        try:
            stage.apply_render_preset(
                scene, self.render_preset,
                aspect_ratio=self.aspect_ratio,
                video_format=self.video_format,
            )
        except Exception as exc:
            self.status, self.status_kind = '切换出图预设失败：%s' % exc, 'warn'
