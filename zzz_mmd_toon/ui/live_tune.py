# SPDX-License-Identifier: GPL-3.0-or-later
"""实时微调读写回调与舞台/灯光/相机属性更新钩子。"""
import logging
import bpy
from ..core.queries import gn_mod_get_input, gn_mod_has_input, gn_mod_set_input, scene_compositor_tree
from ..core.ui_hooks import _POPULATING
from ..scene import compositor_post, lighting, stage, stage_presets
from ..shader import skin_smooth_gn
from . import ui_text

def _is_sun(self, ob):
    return ob.type == 'LIGHT' and ob.data.type == 'SUN'


def _set_main_light(self, context):
    try:
        gn = lighting.group_for(context.scene)
        if gn is not None:
            lighting.set_main_light(gn, self.main_light)
    except Exception as exc:
        self.status, self.status_kind = '切换主光失败：%s' % exc, 'warn'


def _set_face_light(self, context):
    try:
        gn = lighting.group_for(context.scene)
        if gn is not None:
            lighting.set_face_light(gn, self.face_light)
    except Exception as exc:
        self.status, self.status_kind = '切换面部主光失败：%s' % exc, 'warn'


_log = logging.getLogger(__name__)
_DEFERRED_TASKS = {}
_DEFERRED_SEQ = [0]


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


def _outline_scale_sockets(scene):
    owner = scene.get('zzz_owner') if scene else None
    result = []
    if not scene:
        return result
    for ob in scene.objects:
        if ob.type != 'MESH' or (owner and ob.get('zzz_owner') != owner):
            continue
        for mod in ob.modifiers:
            if mod.type == 'NODES' and mod.node_group and (not owner or mod.node_group.get('zzz_owner') == owner):
                if hasattr(mod.node_group, 'interface'):
                    ident = next((s.identifier for s in mod.node_group.interface.items_tree
                                  if getattr(s, 'in_out', '') == 'INPUT' and s.name == 'Global Scale'), None)
                    if ident is not None and gn_mod_has_input(mod, ident):
                        result.append((ob, mod, ident))
    return result


def _get_live_outline(self):
    if 'live_outline' in _DEFERRED_TASKS and '_live_outline_scale' in self:
        return float(self['_live_outline_scale'])
    items = _outline_scale_sockets(_owner_scene(self))
    if not items:
        return float(self.get('_live_outline_scale', 1.0))
    ob, mod, ident = items[0]
    return float(gn_mod_get_input(mod, ident))


def _set_live_outline(self, value):
    val = max(0.05, min(5.0, float(value)))
    self['_live_outline_scale'] = val
    scene = _owner_scene(self)
    if scene is None:
        return
    scene_name = scene.name

    def _apply():
        sc = bpy.data.scenes.get(scene_name)
        if sc is None:
            return
        for ob, mod, ident in _outline_scale_sockets(sc):
            gn_mod_set_input(mod, ident, val)
            ob.update_tag()
        if hasattr(sc, 'zzz_toon') and '_live_outline_scale' in sc.zzz_toon:
            del sc.zzz_toon['_live_outline_scale']

    _defer('live_outline', _apply, delay=0.08)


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
        ext_node = node.node_tree.nodes.get('ZZZ_ExternalLUT') if node.node_tree else None
        if ext_node is None or ext_node.image is None:
            return 2
    return mode_val


def _set_lut_mode(self, value):
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_ToneLUT')
    if node is not None and 'Mode' in node.inputs:
        val = int(value)
        if val == 2:
            ext_node = node.node_tree.nodes.get('ZZZ_ExternalLUT') if node.node_tree else None
            if ext_node is None or ext_node.image is None:
                # 尚未加载外部 LUT 图片时实际保持 Mode=0（原色），避免采样空图像变黑
                self['_lut_want_external'] = True
                node.inputs['Mode'].default_value = 0.0
            else:
                self['_lut_want_external'] = False
                node.inputs['Mode'].default_value = 2.0
        else:
            self['_lut_want_external'] = False
            node.inputs['Mode'].default_value = float(val)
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
    node = _comp_node(_owner_scene(self), 'ZZZ_EyeThrough')
    if node is not None and 'EyeOpacity' in node.inputs:
        return float(node.inputs['EyeOpacity'].default_value)
    return float(self.get('_eye_opacity', 0.30))


def _set_eye_opacity(self, value):
    val = max(0.0, min(1.0, float(value)))
    self['_eye_opacity'] = val
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_EyeThrough')
    if node is not None and 'EyeOpacity' in node.inputs:
        node.inputs['EyeOpacity'].default_value = val
        _tag_compositor(scene)


def _get_brow_opacity(self):
    node = _comp_node(_owner_scene(self), 'ZZZ_EyeThrough')
    if node is not None and 'BrowOpacity' in node.inputs:
        return float(node.inputs['BrowOpacity'].default_value)
    return float(self.get('_brow_opacity', 0.20))


def _set_brow_opacity(self, value):
    val = max(0.0, min(1.0, float(value)))
    self['_brow_opacity'] = val
    scene = _owner_scene(self)
    node = _comp_node(scene, 'ZZZ_EyeThrough')
    if node is not None and 'BrowOpacity' in node.inputs:
        node.inputs['BrowOpacity'].default_value = val
        _tag_compositor(scene)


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


def _get_bloom_threshold(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'Threshold', 1.0, 0.0, 10.0)


def _set_bloom_threshold(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'Threshold', value, 0.0, 10.0)


def _get_bloom_intensity(self):
    return _get_comp_float(self, 'ZZZ_MultiBloom', 'Intensity', 0.28, 0.0, 3.0)


def _set_bloom_intensity(self, value):
    _set_comp_float(self, 'ZZZ_MultiBloom', 'Intensity', value, 0.0, 3.0)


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
                stage.apply_stage(
                    bpy.context, sc, st.stage_preset,
                    stage_color=st.stage_color,
                    accent_color=st.stage_accent_color,
                    shadow_strength=st.stage_shadow_strength,
                    floor_collider=st.floor_collider,
                )
            except Exception as exc:
                st.status, st.status_kind = '切换舞台失败：%s' % exc, 'warn'

        _defer('stage_preset', _apply, delay=0.0)


def _on_stage_look_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if scene is not None and lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        stage.update_stage_look(
            scene,
            stage_color=self.stage_color,
            accent_color=self.stage_accent_color,
            shadow_strength=self.stage_shadow_strength,
        )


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
                stage.sync_floor_collider(sc, sc.get('zzz_owner'), st.floor_collider)
            except Exception as exc:
                st.status, st.status_kind = '切换防穿透地板失败：%s' % exc, 'warn'

        _defer('floor_collider', _apply, delay=0.0)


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

        _defer('camera_framing', _apply, delay=0.02)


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
        stage.apply_render_preset(
            scene, self.render_preset,
            aspect_ratio=self.aspect_ratio,
            video_format=self.video_format,
        )
