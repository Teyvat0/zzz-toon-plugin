# SPDX-License-Identifier: GPL-3.0-or-later
"""Sidebar deliberately follows imported model -> material folder -> render."""
import json
from pathlib import Path
import bpy
from bpy.props import StringProperty, BoolProperty, IntProperty, FloatProperty, FloatVectorProperty, EnumProperty, CollectionProperty, PointerProperty
from . import workflow, transaction, mmd_adapter, game_bridge, lighting, ui_text, stage_presets, stage, motion_60fps, resources

ROLE_ITEMS = [(x, label, '') for x, label in (
    ('UNASSIGNED', '默认身体'), ('face', '脸 / SDF'), ('body', '身体 / 衣物'), ('hair', '头发'), ('wing', '翅膀'),
    ('eye', '眼白 / 虹膜'), ('eyebrow', '眉睫 / 线条'), ('face_decal', '脸部贴花（不透刘海）'),
    ('eye_shadow', '无贴图眼影'), ('eye_shadow_texture', '贴图眼影'), ('eye_highlight', '眼高光'), ('mouth', '口腔 / 牙齿'))]
STATE_ITEMS = [(x, x, '') for x in ('AUTO', 'OPAQUE', 'BLEND', 'CLIP', 'HASHED')]
PRESET_ITEMS = [(x, label, '') for x, label in (
    ('cloth', '布料（默认）'), ('skin', '皮肤'), ('leather', '皮革 / 丝袜'),
    ('metal', '金属（Chrome + MatCap）'), ('hair', '头发（发丝高光）'), ('emissive', '自发光（Bloom）'))]
FACE_SHADE_ITEMS = [
    ('AUTO', '自动（绝区零对称 UV 优先数学 SDF）', '若脸部 UV 以 0.5 中轴对称则自动生成自适应 SDF；否则用 3D 椭球平滑法线'),
    ('SDF_AUTO', '强制自适应数学 SDF', '基于当前模型鼻尖/UV 锚点生成 512×512 纯数学 Face SDF'),
    ('ELLIPSOID_3D', '3D 头部椭球平滑法线', 'UV 无关平滑脸部阴影，适配原神/星铁/鸣潮/非对称 UV 模型'),
    ('CUSTOM_SDF', '自定义外部 SDF 贴图', '手动指定 FaceLightmap（Non-Color）贴图文件'),
]


def clear_scan(self, context):
    self.rows.clear()
    self.scan_directory = ''
    self.profile_label = ''
    self.status = '材质目录已改变，请扫描，或直接点击一键配置并渲染。'
    self.status_kind = 'info'


class ZZZ_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    def draw(self, context):
        self.layout.label(text='渲染场景、着色器、描边与合成器均由插件代码生成，无需另选 .blend。')
        self.layout.label(text='不含角色模型、骨骼、角色贴图或游戏资源 JSON。')
        self.layout.label(text='仍需 Goo Engine 4.4 + 已启用 MMD Tools；普通 Blender 不承诺等效降级。')


_POPULATING = [False]


def _save_cull(self, context):
    if _POPULATING[0]:
        return
    settings = context.scene.zzz_toon
    raw_dir = str(settings.scan_directory or settings.resource_dir or '').strip()
    if settings.no_resource_mode or not raw_dir:
        return
    try:
        from . import user_mapping
        names = {r.slot: r.source_name for r in settings.rows}
        target_dir = bpy.path.abspath(raw_dir)
        user_mapping.save(target_dir, mapping(settings), names)
    except Exception as exc:
        settings.status, settings.status_kind = '背面剔除/透明材质已改，但无法写入映射文件（本次仍然有效）：%s' % exc, 'warn'


def _toggle_keep_original(self, context):
    if _POPULATING[0]:
        return
    settings = getattr(context.scene, 'zzz_toon', None)
    if settings and settings.no_resource_mode:
        self.backend = 'MMD_ORIGINAL' if self.keep_original else 'PMX_STYLIZED'


class ZZZ_MappingRow(bpy.types.PropertyGroup):
    slot: IntProperty()
    source_name: StringProperty()
    stem: StringProperty(name='JSON stem', description='精确 JSON 文件名（不含扩展名），不可用共享主贴图代替语义')
    role: EnumProperty(name='域', items=ROLE_ITEMS)
    pmx_preset: EnumProperty(name='质感预设', items=PRESET_ITEMS, default='cloth')
    face_shade_mode: EnumProperty(name='脸部阴影', items=FACE_SHADE_ITEMS, default='AUTO')
    face_sdf_source: EnumProperty(name='脸部 SDF', items=resources.BUILTIN_FACE_SDF_ITEMS, default='AUTO', update=_save_cull,
        description='默认优先角色目录贴图；缺失时自动匹配 4 张内置通用 SDF 或数学自适应兜底，特殊脸型可手选或指定本地贴图')
    face_sdf_path: StringProperty(name='自定义 SDF', subtype='FILE_PATH', default='', update=_save_cull)
    state: EnumProperty(name='状态', items=STATE_ITEMS, default='AUTO')
    alpha: FloatProperty(name='Alpha', min=0., max=1., default=1.)
    outline: FloatProperty(name='描边宽度', min=0., max=5., default=0.)
    palette_json: StringProperty(default='null')
    archive: BoolProperty(default=False)
    backend: EnumProperty(name='着色来源', items=[
        ('GAME_JSON', '游戏JSON与贴图', '按原材质槽独立关联JSON、域和状态'),
        ('PMX_STYLIZED', '纯PMX仿绝区零', '无需游戏JSON/贴图，按PMX原贴图与质感预设构建'),
        ('MMD_ORIGINAL', '保留MMD原材质', '该槽没有足够证据或由用户决定保留，不套用游戏着色'),
    ], default='GAME_JSON')
    user_selected: BoolProperty(default=False)
    cull: EnumProperty(name='背面剔除', items=[('AUTO','自动','按游戏材质的 _Cull/_DoubleSided 决定'),
        ('ON','开','强制开启：隐藏背面；头发、披风等双面薄片会出现缺失'),('OFF','关','强制关闭：双面显示；会露出法线朝内的内层')], default='AUTO', update=_save_cull)
    transparency: EnumProperty(name='透明材质', items=[('AUTO','自动','材质名含镜片/玻璃/薄纱，或PMX Alpha<1 时按透明处理'),
        ('ON','透明','强制透明/半透明：不透明度 = 材质Alpha × 贴图Alpha；该槽不生成描边'),('OFF','不透明','忽略贴图Alpha，按普通身体材质')],
        default='AUTO', update=_save_cull)
    transparent_auto: BoolProperty(default=False)
    keep_original: BoolProperty(name='保留MMD原材质', default=False, update=_toggle_keep_original,
        description='该槽不套用游戏着色，保持PMX原材质；不会参与描边')
    reversed_normals: BoolProperty(default=False)
    warning_text: StringProperty(default='')
    evidence_json: StringProperty(default='{}')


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
            pass
        return None

    bpy.app.timers.register(_runner, first_interval=max(0.0, float(delay)))


def _owner_scene(settings):
    scene = getattr(settings, 'id_data', None)
    return scene if isinstance(scene, bpy.types.Scene) else bpy.context.scene


def _comp_node(scene, name):
    tree = scene.node_tree if (scene and scene.use_nodes and scene.node_tree) else None
    return tree.nodes.get(name) if tree else None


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
                    if ident is not None and ident in mod:
                        result.append((ob, mod, ident))
    return result


def _get_live_outline(self):
    if 'live_outline' in _DEFERRED_TASKS and '_live_outline_scale' in self:
        return float(self['_live_outline_scale'])
    items = _outline_scale_sockets(_owner_scene(self))
    if not items:
        return float(self.get('_live_outline_scale', 1.0))
    ob, mod, ident = items[0]
    return float(mod[ident])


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
            mod[ident] = val
            ob.update_tag()
        if hasattr(sc, 'zzz_toon') and '_live_outline_scale' in sc.zzz_toon:
            del sc.zzz_toon['_live_outline_scale']

    _defer('live_outline', _apply, delay=0.08)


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
        if scene.node_tree:
            scene.node_tree.update_tag()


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
        if scene.node_tree:
            scene.node_tree.update_tag()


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
        if scene.node_tree:
            scene.node_tree.update_tag()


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
        if scene.node_tree:
            scene.node_tree.update_tag()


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
        if scene.node_tree:
            scene.node_tree.update_tag()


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
    if lighting.group_for(scene) is not None and scene.get('zzz_owner'):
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
    if lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        try:
            stage.apply_camera_lens(scene, self.camera_lens)
        except Exception as exc:
            self.status, self.status_kind = '调节焦距失败：%s' % exc, 'warn'


def _on_camera_dof_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None and scene.get('zzz_owner'):
        try:
            stage.apply_camera_dof(scene, dof_enabled=self.dof_enabled, dof_fstop=self.dof_fstop)
        except Exception as exc:
            self.status, self.status_kind = '调节景深失败：%s' % exc, 'warn'


def _on_light_preset_change(self, context):
    if _POPULATING[0]:
        return
    scene = _owner_scene(self)
    if lighting.group_for(scene) is not None:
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
    if lighting.group_for(scene) is not None:
        stage.apply_render_preset(
            scene, self.render_preset,
            aspect_ratio=self.aspect_ratio,
            video_format=self.video_format,
        )


_CHOICE_EMPTY = [('', '无', '')]  # Blender C++ 层会长期持有动态 Enum 字符串裸指针，必须持久化复用避免 UAF 崩溃
_CHOICE_NONE = [('', '无可选JSON', '')]
_CHOICE_CACHE = {}


def _choice_items(self, context):
    scene = getattr(context, 'scene', None) or getattr(self, 'id_data', None)
    settings = getattr(scene, 'zzz_toon', None) if scene is not None else self
    if settings is None or not 0 <= settings.row_index < len(settings.rows):
        return _CHOICE_EMPTY
    raw = settings.rows[settings.row_index].evidence_json or '{}'
    cached = _CHOICE_CACHE.get(raw)
    if cached is not None:
        return cached
    choices = json.loads(raw).get('choices') or []
    items = [(
        c['stem'],
        c['stem'] + ('（域不同）' if not c.get('same_role') else '（内置公共SDF）' if c.get('builtin_face_sdf') else '（缺SDF·数学兜底）' if c.get('math_face_sdf') else ''),
        '',
    ) for c in choices[:80]] or _CHOICE_NONE
    if len(_CHOICE_CACHE) >= 256:
        _CHOICE_CACHE.pop(next(iter(_CHOICE_CACHE)))
    _CHOICE_CACHE[raw] = items
    return items


class ZZZ_Settings(bpy.types.PropertyGroup):
    main_light: PointerProperty(name='主光', type=bpy.types.Object, poll=_is_sun, update=_set_main_light,
                                description='选一盏已有的日光灯作主光：方向、颜色、强度驱动着色；留空为内置 Sun')
    face_light: PointerProperty(name='面部主光', type=bpy.types.Object, poll=_is_sun, update=_set_face_light,
                                description='可选独立面部日光灯（仅驱动脸部阴影/高光方向；留空则跟随主光）')
    live_outline_scale: FloatProperty(name='实时描边倍率', min=.05, max=5., default=1.,
                                      get=_get_live_outline, set=_set_live_outline,
                                      description='配置后实时调整所有分部描边几何节点 Global Scale（无需重新配置）')
    lut_mode: EnumProperty(name='3D LUT 模式',
                           items=[('0', '关闭', '禁用角色 3D LUT 调色，输出原始着色器颜色'),
                                  ('1', '内置仿游戏 LUT', '使用纯数学实时生成的 1024×32 浮点 EXR 调色表，还原绝区零电影感对比与高光'),
                                  ('2', '外部自定义 LUT', '使用手动加载的 1024×32 (.dds / .exr / .png) 调色表')],
                           get=_get_lut_mode, set=_set_lut_mode,
                           description='控制角色 3D LUT 调色表模式：模拟绝区零电影感色彩与高光过渡（仅作用于角色；F12 渲染后调节实时刷新）')
    lut_strength: FloatProperty(name='LUT 强度', min=0.0, max=1.0, default=1.0, subtype='FACTOR',
                                get=_get_lut_strength, set=_set_lut_strength,
                                description='3D LUT 调色混合比例：0=关闭调色（原色），1=全量应用游戏风格调色（F12 渲染后调节实时刷新）')
    lut_exposure: FloatProperty(name='LUT 曝光', min=0.1, max=4.0, soft_min=0.5, soft_max=2.0, default=1.0,
                                get=_get_lut_exposure, set=_set_lut_exposure,
                                description='进入 3D LUT 调色前的角色线性曝光倍率：1.0 为默认，调大提亮画面与高光、调小压暗')
    bloom_enabled: BoolProperty(name='启用多级 Bloom', get=_get_bloom_enabled, set=_set_bloom_enabled,
                                description='启用 Goo 4.4 原生 3 级多尺度金字塔 Bloom：让自发光饰品、灯环与强高光产生柔和外溢光晕（F12 渲染后调节实时刷新）')
    bloom_threshold: FloatProperty(name='Bloom 阈值', min=0.0, max=10.0, soft_max=3.0, default=1.0,
                                   get=_get_bloom_threshold, set=_set_bloom_threshold,
                                   description='触发 Bloom 泛光的最低线性亮度门槛：1.0 只对自发光/强高光生效，调低(如 0.5)会让更多亮部泛光')
    bloom_intensity: FloatProperty(name='Bloom 强度', min=0.0, max=3.0, soft_max=1.5, default=0.28,
                                   get=_get_bloom_intensity, set=_set_bloom_intensity,
                                   description='多级金字塔 Bloom 光晕叠加浓度：0=无光晕，默认 0.28 温和通透，建议范围 0.15~0.80')
    rim_brightness: FloatProperty(name='屏幕边缘光强度', min=0.0, max=10.0, soft_max=3.0, default=1.0,
                                  get=_get_rim_brightness, set=_set_rim_brightness,
                                  description='屏幕空间深度边缘光亮度：沿受光一侧轮廓勾勒亮边，0=关闭，1.0=默认，逆光/夜景可调高至 1.5~2.0（F12 渲染后调节实时刷新）')
    eye_opacity: FloatProperty(name='眼睛透刘海', min=0.0, max=1.0, default=0.30, subtype='FACTOR',
                               get=_get_eye_opacity, set=_set_eye_opacity,
                               description='前刘海区域眼睛（虹膜/高光）的透出程度；0=不透，1=全透；默认 0.30；需 F12 渲染后查看')
    brow_opacity: FloatProperty(name='眉毛透刘海', min=0.0, max=1.0, default=0.20, subtype='FACTOR',
                                get=_get_brow_opacity, set=_set_brow_opacity,
                                description='前刘海区域眉毛/睫毛线条的透出程度；0=不透，1=全透；默认 0.20；需 F12 渲染后查看')
    no_resource_mode: BoolProperty(
        name='纯 PMX 免资源（无需 JSON / 贴图目录）',
        default=False,
        update=clear_scan,
        description='默认关闭（使用游戏 JSON/贴图目录）；勾选后可对无解包资源的绝区零及原神/星铁/鸣潮/通用 PMX 直接一键渲染',
    )
    resource_dir: StringProperty(name='必需：对应角色JSON与贴图目录', subtype='DIR_PATH', update=clear_scan,
        description='选择对应角色含Materials/Textures的资源目录；同一算法跨角色关联，不使用角色白名单；未解析项明确报告')
    output_dir: StringProperty(name='输出文件夹', subtype='DIR_PATH')   # not shown: empty = next to the .blend (temp if unsaved)
    rows: CollectionProperty(type=ZZZ_MappingRow)
    row_index: IntProperty(default=0)
    choice: EnumProperty(name='候选JSON', items=_choice_items)
    scan_directory: StringProperty()
    profile_label: StringProperty()
    status: StringProperty(default='先用 MMD Tools 自行导入 PMX，并选中 MMD 根节点。')
    status_kind: StringProperty(default='info')   # info / warn / error / done: picks the status icon
    checkpoint_path: StringProperty(name='文件回退点', subtype='FILE_PATH')
    outline_scale: FloatProperty(name='描边倍率', min=.05, max=5., default=1.,
        description='所有材质槽描边宽度的总乘数，和每个槽自己的「描边宽度」相乘；1 为默认，首次配置前设置')
    samples: IntProperty(name='采样', min=1, max=1024, default=32)         # not shown: export settings are the user's own
    resolution: IntProperty(name='高度像素', min=128, max=4096, default=960)   # not shown: preview render height
    unmapped_ack: BoolProperty(default=False)  # first click warns about unmapped slots, second click renders anyway
    stage_preset: EnumProperty(
        name='舞台', items=stage_presets.STAGE_PRESET_ITEMS, default=stage_presets.DEFAULT_STAGE_PRESET,
        update=_on_stage_preset_change,
        description='一键生成或切换低面数舞台地面与背景（默认无舞台，可随时自选）',
    )
    stage_color: FloatVectorProperty(
        name='舞台主色', subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.20, 0.21, 0.24),
        update=_on_stage_look_change,
        description='实时调整影棚/地面/展示台表面底色',
    )
    stage_accent_color: FloatVectorProperty(
        name='光环点缀色', subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.82, 1.0, 0.12),
        update=_on_stage_look_change,
        description='仿绝区零展示圆台外圈发光灯环颜色',
    )
    stage_shadow_strength: FloatProperty(
        name='地面阴影浓度', min=0.0, max=1.0, default=0.50, subtype='FACTOR',
        update=_on_stage_look_change,
        description='单独调节地面/影棚上的角色投影深浅，不影响角色自身卡通明暗',
    )
    floor_collider: BoolProperty(
        name='刚体防穿透地板（可选）', default=False, update=_on_floor_collider_change,
        description='在角色脚底生成隐形 PASSIVE 刚体碰撞平面，防止烘焙舞蹈物理时裙摆/长发穿入地板',
    )
    aspect_ratio: EnumProperty(
        name='画面比例', items=stage_presets.ASPECT_RATIO_ITEMS, default=stage_presets.DEFAULT_ASPECT_RATIO,
        update=_on_camera_framing_change,
        description='默认 16:9 横屏，可随时切换竖屏 9:16、4:3 或 1:1 方形',
    )
    framing_preset: EnumProperty(
        name='相机构图', items=stage_presets.FRAMING_PRESET_ITEMS, default=stage_presets.DEFAULT_FRAMING_PRESET,
        update=_on_camera_framing_change,
        description='自动居中并匹配角色高度，防止上下切边',
    )
    camera_lens: FloatProperty(
        name='焦距 (mm)', min=18.0, max=200.0, default=50.0,
        update=_on_camera_lens_change,
        description='相机镜头焦距：35mm 广角 / 50mm 标准 / 85mm 特写人像',
    )
    dof_enabled: BoolProperty(
        name='头部自动景深 (DoF)', default=False, update=_on_camera_dof_change,
        description='启用相机景深并将对焦点绑定到角色 HeadCenter（特写模式强烈推荐）',
    )
    dof_fstop: FloatProperty(
        name='光圈 F-Stop', min=0.7, max=16.0, default=2.8,
        update=_on_camera_dof_change,
        description='景深虚化程度；数值越小背景越柔和',
    )
    vmd_camera_yield: BoolProperty(
        name='保留 VMD 相机（自动让位）', default=False,
        description='若已导入舞蹈 VMD 镜头动画，启用后一键构图不再覆盖 VMD 相机位置与旋转',
    )
    light_preset: EnumProperty(
        name='灯光氛围', items=stage_presets.LIGHT_PRESET_ITEMS, default=stage_presets.DEFAULT_LIGHT_PRESET,
        update=_on_light_preset_change,
        description='一键切换主光角度、色温与合成器边缘光/Bloom 氛围',
    )
    sun_azimuth: FloatProperty(
        name='主光方位角 (°)', min=-180.0, max=180.0, default=-38.0,
        get=_get_sun_azimuth, set=_set_sun_azimuth,
        description='水平绕角色旋转主光方向（0° 正前，90° 右侧，±180° 逆光）',
    )
    sun_elevation: FloatProperty(
        name='主光仰角 (°)', min=-15.0, max=85.0, default=34.0,
        get=_get_sun_elevation, set=_set_sun_elevation,
        description='主光高度俯仰角；地面投影太阳灯同步联动转向',
    )
    render_preset: EnumProperty(
        name='出图与性能档', items=stage_presets.RENDER_PRESET_ITEMS, default=stage_presets.DEFAULT_RENDER_PRESET,
        update=_on_render_preset_change,
        description='快速预览(720p) / 高清静帧(1080p) / 60fps舞蹈(1080p轻量化)',
    )
    video_format: EnumProperty(
        name='视频输出格式', items=stage_presets.VIDEO_FORMAT_ITEMS, default=stage_presets.DEFAULT_VIDEO_FORMAT,
        update=_on_render_preset_change,
        description='选择 60fps 舞蹈档的导出格式（MP4 直出 或 PNG 无损序列帧）',
    )
    motion_include_camera: BoolProperty(
        name='同步倍帧相机动作（含 1 帧硬切保护）', default=True,
        description='30->60fps 时一并处理绑定到相机/父级空物体的 VMD 动作，并保护 1 帧瞬间切镜不产生中间飞镜',
    )


def populate(settings, plan):
    _POPULATING[0] = True
    try:
        _populate_rows(settings, plan)
    finally:
        _POPULATING[0] = False


def _populate_rows(settings, plan):
    settings.rows.clear()
    settings.unmapped_ack = False
    mode = plan.get('mode', 'GAME_JSON')
    for data in plan['rows']:
        row = settings.rows.add()
        row.slot, row.source_name = data['slot'], data['name']
        row.stem, row.role = data.get('stem') or '', data.get('role') or 'body'
        row.pmx_preset = data.get('pmx_preset') or ('hair' if row.role == 'hair' else 'skin' if row.role == 'face' else 'cloth')
        row.face_shade_mode = data.get('face_shade_mode') or 'AUTO'
        row.face_sdf_source = data.get('face_sdf_source') or 'AUTO'
        row.face_sdf_path = data.get('face_sdf_path') or ''
        row.state, row.alpha, row.outline = data.get('state','AUTO'), data.get('alpha',1.), data.get('outline',.34)
        row.palette_json, row.archive = json.dumps(data.get('palette')), data.get('effect_policy')=='MME_DUPLICATE_OFF'
        row.keep_original = bool(data.get('keep_original'))
        row.cull = data.get('cull') if data.get('cull') in ('AUTO','ON','OFF') else 'AUTO'
        row.transparency = data.get('transparency') if data.get('transparency') in ('AUTO','ON','OFF') else 'AUTO'
        row.transparent_auto = bool(data.get('transparent_auto'))
        row.user_selected = bool(data.get('user_selected'))
        row.backend = 'MMD_ORIGINAL' if row.keep_original else ('PMX_STYLIZED' if mode == 'PMX_STYLIZED' else 'GAME_JSON')
        row.reversed_normals = bool(data.get('reversed_normals'))
        row.warning_text = '\n'.join(str(x)[:100] for x in (data.get('warnings') or [])[:2])
        row.evidence_json = json.dumps({k:data.get(k) for k in ('confidence','evidence','warnings','texture_overrides','preserve_source_texture','resolution','unresolved','switches','unresolved_states','color_override','effect_policy','effect_evidence','choices','user_selected','reversed_normals','alpha_range','math_face_sdf','builtin_face_sdf')},ensure_ascii=False)
    settings.scan_directory = plan.get('resource_dir','')
    kept = sum(bool(r.get('keep_original')) for r in plan['rows'])
    if mode == 'PMX_STYLIZED':
        settings.profile_label = '纯 PMX 免资源 · %d / %d 个材质槽已自动分类' % (len(plan['rows']) - kept, len(plan['rows']))
        settings.status = '纯 PMX 扫描完成：已按材质语义、贴图与 UV 自动分类，可直接一键渲染。'
        settings.status_kind = 'done'
    else:
        settings.profile_label = '通用关联 · 无角色白名单 · %d / %d 个材质槽已关联，%d 个保留MMD原材质' % (sum(bool(r.get('stem')) for r in plan['rows']),len(plan['rows']),kept)
        settings.status = '扫描完成：游戏JSON、材质域和状态按原槽保留。'
        settings.status_kind = 'done'
    slot_errors = set(plan.get('slot_errors', []))
    fatal = [e for e in plan.get('errors', []) if e not in slot_errors]
    if fatal:
        settings.status = '资源未就绪（不会报告渲染成功）：\n'+'\n'.join(fatal[:6])
        settings.status_kind = 'error'
    elif kept and mode != 'PMX_STYLIZED':
        settings.status = '%d 个材质槽没有足够证据，将保留MMD原材质；可在“材质映射”中为它们手动选JSON。' % kept
        settings.status_kind = 'warn'
    if plan.get('warnings'):
        settings.status += '\n' + '\n'.join(str(x) for x in plan['warnings'][:5])


def mapping(settings):
    return [{'slot': r.slot, 'name': r.source_name, 'role': 'body' if r.role == 'UNASSIGNED' else r.role,
             'pmx_preset': r.pmx_preset, 'face_shade_mode': r.face_shade_mode,
             'face_sdf_source': r.face_sdf_source, 'face_sdf_path': r.face_sdf_path,
             'backend':r.backend, 'alpha': r.alpha, 'state': r.state, 'outline': r.outline, 'cull': r.cull,
             'transparency': r.transparency, 'transparent_auto': r.transparent_auto,
             'palette': json.loads(r.palette_json), 'archive':False, **json.loads(r.evidence_json or '{}'),
             'stem': r.stem, 'keep_original': bool(r.keep_original), 'user_selected': bool(r.user_selected)} for r in settings.rows]


class ZZZ_OT_scan(bpy.types.Operator):
    bl_idname = 'zzz_toon.scan'
    bl_label = '扫描材质 / 自动映射'
    bl_description = '只读扫描所选 MMD 与资源，保留所有 JSON 状态，不按主贴图合并'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            populate(settings, workflow.scan(context, settings.resource_dir, mode=mode))
            self.report({'INFO'}, settings.status.splitlines()[0])
            return {'FINISHED'}
        except Exception as exc:
            settings.status, settings.status_kind = str(exc), 'error'
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_run(bpy.types.Operator):
    bl_idname = 'zzz_toon.run'
    bl_label = '一键配置并渲染'
    bl_description = '自动扫描、文件备份、准备材质、灯光、描边、双层合成并渲染；不导入PMX、不重建物理'
    render: BoolProperty(default=True)

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            _, _, root, _, _ = mmd_adapter.selected(context)
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            options = {k: getattr(settings, k) for k in ('resource_dir', 'output_dir', 'outline_scale', 'samples', 'resolution', 'eye_opacity', 'brow_opacity')}
            if not settings.rows and 'zzz_run' not in root:
                populate(settings, workflow.scan(context, settings.resource_dir, mode=mode))
            todo = [r for r in settings.rows if pending(r)] if ('zzz_run' not in root and mode != 'PMX_STYLIZED') else []
            if todo and not settings.unmapped_ack:
                settings.unmapped_ack, settings.status_kind = True, 'warn'
                settings.status = ('有 %d 个材质槽没有映射（列表顶部红色）：\n' % len(todo)
                                   + '请为它们选JSON，或再点一次“一键配置并渲染”，忽略它们（保留MMD原材质）直接渲染。')
                self.report({'WARNING'}, '有 %d 个材质槽未映射；再点一次将忽略它们并渲染' % len(todo))
                return {'CANCELLED'}
            settings.unmapped_ack = False
            # Existing rows are checked, not silently discarded. Changing a row
            # after configure requires file rollback, never a hidden rebuild.
            rows = mapping(settings) if settings.rows else None
            options.update({
                'stage_preset': settings.stage_preset,
                'aspect_ratio': settings.aspect_ratio,
                'light_preset': settings.light_preset,
                'floor_collider': settings.floor_collider,
                'stage_options': {
                    'stage_color': tuple(settings.stage_color),
                    'stage_accent_color': tuple(settings.stage_accent_color),
                    'stage_shadow_strength': float(settings.stage_shadow_strength),
                    'framing_preset': settings.framing_preset,
                    'camera_lens': float(settings.camera_lens),
                    'dof_enabled': bool(settings.dof_enabled),
                    'dof_fstop': float(settings.dof_fstop),
                    'vmd_camera_yield': bool(settings.vmd_camera_yield),
                    'render_preset': settings.render_preset,
                    'video_format': settings.video_format,
                    'motion_include_camera': bool(settings.motion_include_camera),
                },
            })
            result = workflow.run(context, mapping=rows, render=self.render, mode=mode, **options)
            new = context.scene.zzz_toon
            # workflow inherits paths/mapping BEFORE saving the renderer scene.
            new.status = '完成：' + result['status'] + '\n输出：' + result['output']
            new.status_kind = 'done'
            new.checkpoint_path = root.get('zzz_checkpoint', '')
            self.report({'INFO'}, '仿ZZZ渲染完成；原工程回退点和验证报告已保留')
            return {'FINISHED'}
        except Exception as exc:
            context.scene.zzz_toon.status = str(exc)
            context.scene.zzz_toon.status_kind = 'error'
            if 'root' in locals():
                context.scene.zzz_toon.checkpoint_path = root.get('zzz_checkpoint', '')
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        finally:
            workflow._progress_end(context)


class ZZZ_OT_choice(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_choice'
    bl_label = '使用所选JSON'
    bl_description = '仅限该槽自己提供的候选JSON；选择是用户决定，会如实标记'
    keep: BoolProperty(default=False)

    def execute(self, context):
        settings = context.scene.zzz_toon
        if not 0 <= settings.row_index < len(settings.rows):
            return {'CANCELLED'}
        row = settings.rows[settings.row_index]
        if self.keep:
            row.stem, row.keep_original, row.backend = '', True, 'MMD_ORIGINAL'
            ev = json.loads(row.evidence_json or '{}')
            ev['math_face_sdf'] = False
            ev['builtin_face_sdf'] = ''
            row.evidence_json = json.dumps(ev, ensure_ascii=False)
        elif settings.choice:
            row.stem, row.keep_original, row.backend = settings.choice, False, 'GAME_JSON'
            ev = json.loads(row.evidence_json or '{}')
            offered = next((c for c in (ev.get('choices') or []) if c.get('stem') == settings.choice), None)
            ev['math_face_sdf'] = bool(offered and offered.get('math_face_sdf'))
            ev['builtin_face_sdf'] = offered.get('builtin_face_sdf', '') if offered else ''
            row.evidence_json = json.dumps(ev, ensure_ascii=False)
        else:
            return {'CANCELLED'}
        row.user_selected = True
        settings.unmapped_ack = False
        raw_dir = str(settings.scan_directory or settings.resource_dir or '').strip()
        if raw_dir:
            try:
                from . import user_mapping
                names = {r.slot: r.source_name for r in settings.rows}
                path = user_mapping.save(bpy.path.abspath(raw_dir), mapping(settings), names)
                settings.status, settings.status_kind = '已选择并记住（下次扫描自动沿用）：' + path, 'info'
            except Exception as exc:
                settings.status, settings.status_kind = '已选择，但无法写入映射文件（本次仍然有效）：%s' % exc, 'warn'
        else:
            settings.status, settings.status_kind = '已选择（未指定资源目录，未写入映射文件）', 'info'
        return {'FINISHED'}


class ZZZ_OT_restore(bpy.types.Operator):
    bl_idname = 'zzz_toon.restore'
    bl_label = '打开完整文件回退点'
    bl_description = '重新打开备份 .blend，会放弃当前未保存改动；不是对象级假回滚'

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            path = context.scene.zzz_toon.checkpoint_path or context.scene.get('zzz_checkpoint', '')
            transaction.restore(path)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


def pending(row):
    """A slot nobody mapped (neither automatically nor by the user)."""
    return bool(row.keep_original and not row.user_selected)


class ZZZ_UL_mapping(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        order = sorted(range(len(items)), key=lambda i: (not pending(items[i]), items[i].slot))
        neworder = [0] * len(items)
        for position, index in enumerate(order):
            neworder[index] = position
        return [self.bitflag_filter_item] * len(items), neworder

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        split = layout.split(factor=.5, align=True)
        split.alert = pending(item)   # must be set BEFORE the children exist: they copy it at creation
        left, right = split.row(align=True), split.row(align=True)
        left.alert = right.alert = pending(item)
        left.label(text='%02d  %s' % (item.slot, item.source_name), icon=_row_icon(item))
        if pending(item):
            right.label(text='未映射 · 法线朝内' if item.reversed_normals else '未映射')
        elif item.keep_original:
            right.label(text='保留MMD原材质')
        elif item.backend == 'PMX_STYLIZED':
            right.label(text=ui_text.pmx_row_label(item.role, item.pmx_preset))
            if ui_text.is_transparent(item.transparency, item.transparent_auto):
                right.label(text='透明')
        else:
            right.label(text=ui_text.short_stem(item.stem))
            if ui_text.is_transparent(item.transparency, item.transparent_auto):
                right.label(text='透明')


_STATUS_ICON = {'info': 'INFO', 'warn': 'ERROR', 'error': 'CANCEL', 'done': 'CHECKMARK'}


def _addon_version():
    import sys
    info = getattr(sys.modules.get(__package__), 'bl_info', None) or {}
    return '.'.join(str(x) for x in info.get('version', ()))


def _environment():
    """(Goo 4.4 ready, MMD Tools ready): drawn in the panel header area."""
    goo = tuple(bpy.app.version[:2]) == (4, 4) and 'Goo' in bpy.app.version_string
    return goo, hasattr(bpy.types.PoseBone, 'mmd_bone')


def _wrapped(layout, context, text, icon='NONE', limit=8):
    """Blender labels never wrap: split by region width so nothing is cut off."""
    width = context.region.width if context.region else 300
    scale = max(.5, context.preferences.system.ui_scale)
    col = layout.column(align=True)
    col.scale_y = .85
    for i, line in enumerate(ui_text.wrap(text, width - 56 * scale, scale, limit)):
        col.label(text=line, icon=icon if i == 0 else 'BLANK1')
    return col


def _row_icon(item):
    if pending(item):
        return 'ERROR'
    if ui_text.is_transparent(item.transparency, item.transparent_auto):
        return 'GHOST_ENABLED'
    return 'MATERIAL_DATA' if item.keep_original else 'CHECKMARK'


class ZZZ_PT_panel(bpy.types.Panel):
    bl_label = '仿ZZZ渲染'
    bl_idname = 'ZZZ_PT_render'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'

    def draw_header(self, context):
        goo, mmd = _environment()
        self.layout.label(text='v' + _addon_version())
        if not (goo and mmd):
            self.layout.alert = True
            self.layout.label(icon='ERROR')

    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        layout.use_property_split = False
        goo, mmd = _environment()
        if not (goo and mmd):
            box = layout.box()
            box.alert = True
            if not goo:
                _wrapped(box, context, '当前不是 Goo Engine 4.4，渲染会被拒绝。', 'ERROR')
            if not mmd:
                _wrapped(box, context, '没有检测到已启用的 MMD Tools。', 'ERROR')
        col = layout.column(align=True)
        col.label(text='1  角色资源设置')
        col.prop(settings, 'no_resource_mode')
        if settings.no_resource_mode:
            _wrapped(col, context, '纯 PMX 免资源模式：无需 JSON 或 DNMA 贴图，直接按原模型贴图/UV 与质感预设生成仿绝区零渲染。', 'INFO', limit=4)
        else:
            _wrapped(col, context, '选这个角色的游戏资源文件夹（里面要有 Materials 和 Textures，放着材质 JSON 与贴图）。', 'INFO', limit=4)
            col.prop(settings, 'resource_dir', text='', icon='FILE_FOLDER')
        layout.separator(factor=.4)
        box_pre = layout.box()
        box_pre.label(text='出图预设（可选）', icon='SCENE_DATA')
        split_pre = box_pre.split(factor=.56, align=True)
        split_pre.prop(settings, 'stage_preset', text='')
        split_pre.prop(settings, 'aspect_ratio', text='')
        layout.separator(factor=.3)
        row = layout.row(align=True)
        row.operator('zzz_toon.scan', text='2  扫描材质', icon='VIEWZOOM')
        big = layout.row(align=True)
        big.scale_y = 1.7
        big.operator('zzz_toon.run', text='3  一键配置并渲染', icon='RENDER_STILL')
        _draw_status(layout, context, settings)
        if lighting.group_for(context.scene):
            layout.prop(settings, 'main_light', text='主光', icon='LIGHT_SUN')


def _draw_status(layout, context, settings):
    if not settings.status:
        return
    kind = ui_text.classify_status(settings.status, settings.status_kind)
    box = layout.box()
    box.alert = kind in ('warn', 'error')
    _wrapped(box, context, settings.status, _STATUS_ICON[kind], limit=10)
    if kind == 'done' and settings.checkpoint_path:
        box.label(text='已生成回退点，可在「高级与回退」恢复', icon='LOOP_BACK')


class ZZZ_PT_mapping(bpy.types.Panel):
    bl_label = '材质映射'
    bl_idname = 'ZZZ_PT_mapping'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    @classmethod
    def poll(cls, context):
        return bool(context.scene.zzz_toon.rows)

    def draw_header(self, context):
        settings = context.scene.zzz_toon
        todo = sum(pending(r) for r in settings.rows)
        self.layout.label(text='%d 待映射' % todo if todo else '%d 个槽' % len(settings.rows),
                          icon='ERROR' if todo else 'CHECKMARK')

    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        todo = sum(pending(r) for r in settings.rows)
        if todo:
            box = layout.box()
            box.alert = True
            _wrapped(box, context, '%d 个材质槽未映射（红色，已置顶）。选好 JSON，或直接渲染以保留 MMD 原材质。' % todo, 'ERROR')
        layout.template_list('ZZZ_UL_mapping', '', settings, 'rows', settings, 'row_index', rows=6)
        if not 0 <= settings.row_index < len(settings.rows):
            return
        row = settings.rows[settings.row_index]
        box = layout.box()
        box.label(text='%02d · %s' % (row.slot, row.source_name), icon='MATERIAL')
        if row.backend == 'PMX_STYLIZED' or settings.no_resource_mode:
            col_pmx = box.column(align=True)
            col_pmx.prop(row, 'role', text='语义域')
            col_pmx.prop(row, 'pmx_preset', text='质感预设')
            if row.role == 'face':
                col_pmx.prop(row, 'face_shade_mode', text='脸部阴影')
                if row.face_shade_mode == 'CUSTOM_SDF':
                    col_pmx.prop(row, 'face_sdf_path', text='SDF贴图')
            col_pmx.prop(row, 'keep_original', text='保留 MMD 原材质')
        else:
            box.prop(settings, 'choice', text='')
            line = box.row(align=True)
            line.operator('zzz_toon.apply_choice', text='使用此 JSON').keep = False
            line.operator('zzz_toon.apply_choice', text='保留原材质').keep = True
            if row.role == 'face' and not row.keep_original:
                col_sdf = box.column(align=True)
                col_sdf.prop(row, 'face_sdf_source', text='脸部 SDF')
                if row.face_sdf_source == 'CUSTOM_SDF':
                    col_sdf.prop(row, 'face_sdf_path', text='自定义 SDF')
        box.separator(factor=.3)
        col = box.column(align=True)
        col.prop(row, 'outline', text='描边宽度')
        if not row.keep_original:
            col.label(text='背面剔除')
            col.row(align=True).prop(row, 'cull', expand=True)
            if row.role in ('body', 'wing'):
                col.label(text='透明材质')
                col.row(align=True).prop(row, 'transparency', expand=True)
        for message in (row.warning_text.splitlines() if row.warning_text else ())[:2]:
            _wrapped(box, context, str(message), 'INFO', limit=4)
        _draw_row_diagnostics(box, context, row)
        if row.role in game_bridge.EYE_SHADOW_ROLES:
            _draw_eye_shadow_tint(box, context, row)


def _draw_row_diagnostics(box, context, row):
    info = json.loads(row.evidence_json or '{}')
    ev = info.get('evidence') or []
    src_tag = next((e for e in ev if 'sha256' in e or 'MAE' in e), '')
    if src_tag:
        _wrapped(box, context, '图集证据: ' + src_tag, 'CHECKMARK', limit=2)
    states = info.get('unresolved_states') or {}
    if states:
        parts = [f'{k}={states[k]}' for k in ('missing', 'ambiguous', 'outside') if states.get(k)]
        if parts:
            _wrapped(box, context, '贴图三态诊断: ' + ', '.join(parts), 'INFO', limit=2)
    sw = info.get('switches') or {}
    flags = [lbl for key, lbl in (('emission', '自发光'), ('matcap', 'MatCap'), ('overlay', '叠层')) if sw.get(key)]
    if flags:
        _wrapped(box, context, 'JSON特性: ' + ' / '.join(flags), 'SHADERFX', limit=2)


def _draw_eye_shadow_tint(box, context, row):
    try:
        _, _, _, _, meshes = mmd_adapter.selected(context)
        part = next((ob for ob in meshes if int(ob.get('zzz_slot', -1)) == row.slot), None)
        material = next((mat for mat in part.data.materials if mat and mat.get('zzz_source_slot') == row.slot), None) if part else None
        socket = game_bridge.eye_shadow_tint_input(material) if material else None
        if socket is not None:
            box.prop(socket, 'default_value', text='目影透射颜色')
    except (RuntimeError, ReferenceError, ValueError):
        pass


class ZZZ_OT_load_lut(bpy.types.Operator):
    bl_idname = 'zzz_toon.load_lut'
    bl_label = '加载外部 3D LUT'
    bl_description = '安全加载并打包 1024×32 (.dds / .exr / .png) 外部 3D LUT 到合成器白名单槽位'

    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.dds;*.exr;*.png;*.tga;*.hdr', options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        scene = context.scene
        lut_node = _comp_node(scene, 'ZZZ_ToneLUT')
        if lut_node is None or lut_node.node_tree is None:
            self.report({'ERROR'}, '当前场景未配置 ZZZ_ToneLUT 节点')
            return {'CANCELLED'}
        ext_node = lut_node.node_tree.nodes.get('ZZZ_ExternalLUT')
        if ext_node is None:
            self.report({'ERROR'}, '合成器缺少 ZZZ_ExternalLUT 白名单节点')
            return {'CANCELLED'}
        try:
            from . import compositor_post
            im = compositor_post.load_external_lut(self.filepath, scene.get('zzz_owner'))
            ext_node.image = im
            if hasattr(scene, 'zzz_toon'):
                scene.zzz_toon['_lut_want_external'] = False
            lut_node.inputs['Mode'].default_value = 2.0
            if scene.node_tree:
                scene.node_tree.update_tag()
            self.report({'INFO'}, '已加载并打包外部 LUT: ' + im.name)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_PT_live_tune(bpy.types.Panel):
    bl_label = '外观与眼透微调'
    bl_idname = 'ZZZ_PT_live_tune'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    def draw(self, context):
        layout, settings, scene = self.layout, context.scene.zzz_toon, context.scene
        layout.use_property_split = True
        layout.use_property_decorate = False
        configured = lighting.group_for(scene) is not None

        et = _comp_node(scene, 'ZZZ_EyeThrough')
        rim = _comp_node(scene, 'Group')
        box = layout.box()
        box.label(text='前刘海眼透与边缘光', icon='HIDE_OFF')
        box.prop(settings, 'eye_opacity', text='眼睛透刘海', slider=True)
        box.prop(settings, 'brow_opacity', text='眉毛透刘海', slider=True)
        if configured and rim is not None and 'Brightness' in rim.inputs:
            box.prop(settings, 'rim_brightness', text='屏幕边缘光强度', slider=True)
        if not configured:
            _wrapped(box, context, '配置前可预设眼透；完成配置后此处将实时解锁灯光、描边、3D LUT 与 Bloom（眼透/LUT/Bloom 需 F12 渲染后查看）。', 'INFO', limit=3)

        if not configured:
            return

        box = layout.box()
        box.label(text='灯光与描边', icon='LIGHT_SUN')
        box.prop(settings, 'face_light', text='面部主光')
        if _outline_scale_sockets(scene):
            box.prop(settings, 'live_outline_scale', text='实时描边倍率', slider=True)

        lut = _comp_node(scene, 'ZZZ_ToneLUT')
        if lut is not None:
            box = layout.box()
            box.label(text='角色 3D LUT 调色', icon='COLOR')
            _wrapped(box, context, '模拟绝区零电影感对比与高光色调（仅作用于角色，F12 渲染后实时生效）。', 'INFO', limit=2)
            box.prop(settings, 'lut_mode', text='模式')
            if 'Strength' in lut.inputs:
                box.prop(settings, 'lut_strength', text='LUT 强度', slider=True)
            if 'Exposure' in lut.inputs:
                box.prop(settings, 'lut_exposure', text='曝光', slider=True)
            if settings.lut_mode == '2':
                row = box.row()
                row.operator('zzz_toon.load_lut', text='选择外部 LUT (1024×32)', icon='FILE_IMAGE')
                ext_node = lut.node_tree.nodes.get('ZZZ_ExternalLUT') if lut.node_tree else None
                if ext_node is None or ext_node.image is None:
                    _wrapped(box, context, '尚未加载外部 LUT，当前暂时保持原色或请加载 .dds/.exr/.png。', 'INFO', limit=3)

        bloom = _comp_node(scene, 'ZZZ_MultiBloom')
        if bloom is not None:
            box = layout.box()
            box.label(text='多级金字塔 Bloom', icon='LIGHT_POINT')
            _wrapped(box, context, '让自发光饰品、展示台光环与强高光产生柔和外溢光晕（F12 渲染后实时生效）。', 'INFO', limit=2)
            box.prop(settings, 'bloom_enabled', text='启用 Bloom')
            if 'Threshold' in bloom.inputs:
                box.prop(settings, 'bloom_threshold', text='阈值', slider=True)
            if 'Intensity' in bloom.inputs:
                box.prop(settings, 'bloom_intensity', text='强度', slider=True)


class ZZZ_OT_apply_stage(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_stage'
    bl_label = '应用 / 刷新舞台'
    bl_description = '按当前舞台预设与配色刷新舞台地面、背景与可选防穿透地板'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            res = stage.apply_stage(
                context, context.scene, settings.stage_preset,
                stage_color=settings.stage_color,
                accent_color=settings.stage_accent_color,
                shadow_strength=settings.stage_shadow_strength,
                floor_collider=settings.floor_collider,
            )
            self.report({'INFO'}, '舞台已更新: ' + res['stage'])
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_clear_stage(bpy.types.Operator):
    bl_idname = 'zzz_toon.clear_stage'
    bl_label = '清空舞台'
    bl_description = '移除所有程序化生成的舞台地面与背景物体，保留角色与可选碰撞体设定'

    def execute(self, context):
        settings = context.scene.zzz_toon
        _POPULATING[0] = True
        try:
            settings.stage_preset = 'NONE'
        finally:
            _POPULATING[0] = False
        scene = context.scene
        if lighting.group_for(scene) is not None and scene.get('zzz_owner'):
            stage.apply_stage(context, scene, 'NONE', floor_collider=settings.floor_collider)
        else:
            stage.clear_stage(scene, keep_collider=True)
        self.report({'INFO'}, '已清空舞台预设')
        return {'FINISHED'}


class ZZZ_OT_apply_framing(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_framing'
    bl_label = '应用构图 / 焦距'
    bl_description = '自动重新取景（全身 / 半身 / 面部特写 / 侧45°）或快速切换镜头焦距'

    framing: StringProperty(default='')
    lens: FloatProperty(default=0.0)

    def execute(self, context):
        settings = context.scene.zzz_toon
        _POPULATING[0] = True
        try:
            if self.framing and self.framing in stage_presets.FRAMING_PRESETS:
                settings.framing_preset = self.framing
                if self.lens <= 0.0:
                    settings.camera_lens = float(stage_presets.FRAMING_PRESETS[self.framing]['lens'])
            if self.lens > 0.0:
                settings.camera_lens = float(self.lens)
        finally:
            _POPULATING[0] = False
        try:
            res = stage.apply_camera_framing(
                context, context.scene,
                framing=settings.framing_preset,
                aspect_ratio=settings.aspect_ratio,
                lens=settings.camera_lens,
                dof_enabled=settings.dof_enabled,
                dof_fstop=settings.dof_fstop,
                vmd_camera_yield=settings.vmd_camera_yield,
            )
            if res.get('yielded_to_vmd'):
                self.report({'INFO'}, '检测到 VMD 相机动画，已让位保持原运镜')
            else:
                self.report({'INFO'}, '已切换构图: %s (%smm)' % (settings.framing_preset, int(round(settings.camera_lens))))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_apply_light_preset(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_light_preset'
    bl_label = '应用灯光氛围'
    bl_description = '一键设置当前主光角度/颜色与屏幕边缘光、Bloom 氛围'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            stage.apply_light_preset(context.scene, settings.light_preset)
            self.report({'INFO'}, '已应用灯光氛围: ' + settings.light_preset)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_apply_render_preset(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_render_preset'
    bl_label = '应用出图预设'
    bl_description = '同步应用分辨率、画幅、采样、帧率与 EEVEE 轻量化性能参数'

    preset: StringProperty(default='')

    def execute(self, context):
        settings = context.scene.zzz_toon
        key = self.preset if self.preset in stage_presets.RENDER_PRESETS else settings.render_preset
        _POPULATING[0] = True
        try:
            settings.render_preset = key
            preset = stage_presets.RENDER_PRESETS[key]
            settings.samples = int(preset['samples'])
            settings.resolution = int(preset['height'])
        finally:
            _POPULATING[0] = False
        res = stage.apply_render_preset(
            context.scene, key,
            aspect_ratio=settings.aspect_ratio,
            video_format=settings.video_format,
        )
        self.report({'INFO'}, '已应用 %s (%dx%d · %d采样 · %dfps)' % (
            stage_presets.RENDER_PRESETS[key]['label'],
            res['resolution'][0], res['resolution'][1], res['samples'], res['fps']))
        return {'FINISHED'}


class ZZZ_OT_scale_60fps(bpy.types.Operator):
    bl_idname = 'zzz_toon.scale_60fps'
    bl_label = '30 → 60fps 安全倍帧'
    bl_description = '将全部骨骼、表情 ShapeKey、材质动画与可选相机同步关键帧 ×2，并设场景为 60fps（带防重复锁与硬切保护）'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            res = motion_60fps.scale_scene_to_60fps(context, include_camera=settings.motion_include_camera)
            if res['status'] == 'already_scaled_60fps':
                self.report({'WARNING'}, '动作已处于 60fps 倍帧状态，未重复叠加（可点还原 30fps）')
            else:
                msg = '已倍帧 %d 个动作至 60fps（帧上限 %d）' % (res['scaled_actions'], res['frame_end'])
                if res['hard_cuts_protected']:
                    msg += ' · 保护 %d 处相机硬切' % res['hard_cuts_protected']
                if res['physics_rebuild_required']:
                    msg += ' · 请在 MMD Tools 先 Clean Physics 再 60fps 重建物理！'
                    self.report({'WARNING'}, msg)
                else:
                    self.report({'INFO'}, msg)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_restore_30fps(bpy.types.Operator):
    bl_idname = 'zzz_toon.restore_30fps'
    bl_label = '还原 30fps'
    bl_description = '将已倍帧的关键帧、相机插值与场景帧率安全缩回原始 30fps'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            res = motion_60fps.restore_scene_to_30fps(context, include_camera=settings.motion_include_camera)
            self.report({'INFO'}, '已还原 %d 个动作至 %dfps（帧上限 %d）' % (
                res['restored_actions'], res['fps'], res['frame_end']))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_PT_stage(bpy.types.Panel):
    bl_label = '舞台与出图'
    bl_idname = 'ZZZ_PT_stage'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    def draw(self, context):
        layout, settings, scene = self.layout, context.scene.zzz_toon, context.scene
        configured = lighting.group_for(scene) is not None and bool(scene.get('zzz_owner'))

        # 1. 舞台与地面
        box = layout.box()
        box.label(text='舞台与地面（可选）', icon='MESH_GRID')
        box.prop(settings, 'stage_preset', text='预设')
        if settings.stage_preset not in ('NONE', 'TRANSPARENT'):
            row_col = box.row(align=True)
            row_col.prop(settings, 'stage_color', text='主色')
            if settings.stage_preset == 'ZZZ_PEDESTAL':
                row_col.prop(settings, 'stage_accent_color', text='光环')
            box.prop(settings, 'stage_shadow_strength', slider=True)
        box.prop(settings, 'floor_collider')
        if configured:
            row_act = box.row(align=True)
            row_act.operator('zzz_toon.apply_stage', text='刷新舞台', icon='FILE_REFRESH')
            row_act.operator('zzz_toon.clear_stage', text='清空舞台', icon='TRASH')

        # 2. 相机与构图
        box = layout.box()
        box.label(text='相机与构图', icon='CAMERA_DATA')
        box.row(align=True).prop(settings, 'aspect_ratio', expand=True)
        if configured:
            row_fr = box.row(align=True)
            for key, label in (('FULL', '全身'), ('HALF', '半身'), ('CLOSEUP', '特写'), ('HERO_45', '侧45°')):
                op = row_fr.operator('zzz_toon.apply_framing', text=label, depress=(settings.framing_preset == key))
                op.framing = key
                op.lens = 0.0
            row_lens = box.row(align=True)
            row_lens.prop(settings, 'camera_lens', text='焦距')
            for mm in stage_presets.LENS_PRESETS:
                op = row_lens.operator('zzz_toon.apply_framing', text='%d' % int(mm),
                                       depress=(abs(settings.camera_lens - mm) < 0.5))
                op.framing = ''
                op.lens = mm
            row_dof = box.row(align=True)
            row_dof.prop(settings, 'dof_enabled', text='头部景深')
            if settings.dof_enabled:
                row_dof.prop(settings, 'dof_fstop', text='F')
            box.prop(settings, 'vmd_camera_yield')
        else:
            _wrapped(box, context, '可先选好画幅比例（默认 16:9 横屏）；配置后可一键切全身/半身/特写及头部景深。', 'INFO', limit=3)

        # 3. 灯光氛围
        box = layout.box()
        box.label(text='灯光氛围', icon='LIGHT_SUN')
        box.prop(settings, 'light_preset', text='氛围')
        if configured:
            col_sun = box.column(align=True)
            col_sun.prop(settings, 'sun_azimuth', slider=True)
            col_sun.prop(settings, 'sun_elevation', slider=True)

        # 4. 渲染与性能
        box = layout.box()
        box.label(text='渲染与性能预设', icon='RENDER_ANIMATION')
        row_rp = box.row(align=True)
        for key, label in (('PREVIEW', '快速预览'), ('STILL_HD', '高清静帧'), ('DANCE_60FPS', '60fps舞蹈')):
            op = row_rp.operator('zzz_toon.apply_render_preset', text=label, depress=(settings.render_preset == key))
            op.preset = key
        if settings.render_preset == 'DANCE_60FPS':
            box.row(align=True).prop(settings, 'video_format', expand=True)
            if settings.stage_preset == 'TRANSPARENT' and settings.video_format == 'MP4':
                warn = box.box()
                warn.alert = True
                _wrapped(warn, context, 'H.264 MP4 不支持 Alpha 透明通道，导出将为黑底；如需透明底请改选「PNG 序列帧」。', 'ERROR', limit=3)
        if configured:
            box.operator('zzz_toon.apply_render_preset', text='应用当前渲染参数到场景', icon='CHECKMARK').preset = ''


class ZZZ_PT_motion_60fps(bpy.types.Panel):
    bl_label = 'MMD 舞蹈 60fps'
    bl_idname = 'ZZZ_PT_motion_60fps'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        info = motion_60fps.inspect_motion_status(context, include_camera=settings.motion_include_camera)
        box = layout.box()
        box.label(text='帧率: %d fps  ·  帧范围: %d–%d' % (info['fps'], info['frame_start'], info['frame_end']), icon='TIME')
        if info['total_actions']:
            box.label(text='动作: %d 个（已倍帧 %d / 待处理 %d）' % (
                info['total_actions'], info['scaled_actions'], info['unscaled_actions']), icon='ACTION')
        else:
            box.label(text='尚未检测到关键帧动作（可先导入 VMD 动作）', icon='INFO')
        layout.prop(settings, 'motion_include_camera')
        row = layout.row(align=True)
        row.scale_y = 1.25
        row.operator('zzz_toon.scale_60fps', text='一键 30 → 60fps 倍帧', icon='PLAY')
        row.operator('zzz_toon.restore_30fps', text='还原 30fps', icon='REW')
        if info['physics_built']:
            warn = layout.box()
            warn.alert = True
            _wrapped(warn, context, '检测到已构建 MMD 物理：倍帧后请前往 MMD Tools 先点 Clean Physics，再在 60fps 下重新 Build 并烘焙缓存！', 'ERROR', limit=4)


class ZZZ_PT_advanced(bpy.types.Panel):
    bl_label = '高级与回退'
    bl_idname = 'ZZZ_PT_advanced'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        layout.use_property_split = True
        layout.use_property_decorate = False
        col = layout.column(align=True)
        col.prop(settings, 'outline_scale')
        layout.use_property_split = False
        layout.operator('zzz_toon.run', text='仅配置，不渲染', icon='MATERIAL').render = False
        box = layout.box()
        box.label(text='回退', icon='LOOP_BACK')
        box.prop(settings, 'checkpoint_path', text='')
        box.operator('zzz_toon.restore', icon='FILE_REFRESH')
        _wrapped(layout, context, 'Goo 4.4 预览：背面剔除按 PMX/JSON 推断，异常请自行检查。不含角色模型、贴图或游戏 JSON。', 'INFO', limit=6)


CLASSES = (
    ZZZ_Preferences, ZZZ_MappingRow, ZZZ_Settings,
    ZZZ_OT_scan, ZZZ_OT_run, ZZZ_OT_choice, ZZZ_OT_restore, ZZZ_OT_load_lut,
    ZZZ_OT_apply_stage, ZZZ_OT_clear_stage, ZZZ_OT_apply_framing,
    ZZZ_OT_apply_light_preset, ZZZ_OT_apply_render_preset,
    ZZZ_OT_scale_60fps, ZZZ_OT_restore_30fps,
    ZZZ_UL_mapping, ZZZ_PT_panel, ZZZ_PT_stage, ZZZ_PT_motion_60fps,
    ZZZ_PT_mapping, ZZZ_PT_live_tune, ZZZ_PT_advanced,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.zzz_toon = PointerProperty(type=ZZZ_Settings)


def unregister():
    if hasattr(bpy.types.Scene, 'zzz_toon'):
        del bpy.types.Scene.zzz_toon
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
