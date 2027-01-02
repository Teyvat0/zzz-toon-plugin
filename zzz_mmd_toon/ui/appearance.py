# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-material tuning, local look profiles, and character presentation."""
import json
from pathlib import Path
from uuid import uuid4

import bpy
from bpy.props import IntProperty, StringProperty

from ..core import characters, queries, validation
from ..scene import art_grade, look_profiles, preview_studio, renderer

LABELS = {
    'Hair Mode': '高光 0 自动 / 1 球面 / 2 丝带 / 3 关闭',
    'Hair Debug': '诊断 0 关闭 / 1 ID / 2 原图 / 3 球域 / 4 造型 / 5 高光',
    'Hair Spec': '高光强度', 'Hair Width': '高光宽度', 'Hair Soft': '丝带柔和度',
    'Hair Tint': '贴图高光染色', 'Head Sphere': '高光半径', 'Hair Offset': '球心偏移',
    'Hair Ellipsoid': '椭球比例', 'Hair Color Curve': '发色曲线', 'Hair Light Tint': '发丝亮部色',
    'Hair Shadow Tint': '发丝阴影色', 'Light Edge': '明暗阈值', 'Softness': '明暗过渡',
    'Fringe Mode': '发影 0 关闭 / 1 快速 / 2 光栅', 'Fringe Strength': '发影强度',
    'Fringe Offset': '发影偏移', 'Fringe Softness': '发影柔和度', 'Fringe Color': '发影颜色',
    'Fringe Debug': '发影遮罩', 'Face Bias': 'SDF 阴影偏移', 'Face Soft': 'SDF 柔和度',
    'Face Spec Strength': '鼻部与面部高光', 'Cheek Fill': '脸颊提亮', 'Shallow Tint': '浅阴影',
    'Deep Tint': '深阴影', 'Eye Front Min': '眼透正面阈值', 'Eye Look Up': '仰视透出',
    'Eye Look Down': '俯视透出', 'EyeDistance': '眼透最大距离', 'EyeWhiteProtection': '眼白保护', 'EyeFalloff': '眼睛衰减', 'BrowFalloff': '眉毛衰减',
    'Mode': '0 关闭 / 1 柔和 / 2 硬 / 3 主光 / 4 双侧', 'Left Color': '左侧颜色',
    'Right Color': '右侧颜色', 'Width': '边缘光宽度', 'Pixel Width': '像素线宽（0 使用画幅比例）',
    'Strict View Plane': '视平面挤出比例', 'Part Width': '该槽描边倍率',
    'Highlights': '高光', 'Midtones': '中间调', 'Shadows': '阴影', 'Compression': '高亮压缩',
    'Highlight Tint': '高光颜色', 'Midtone Tint': '中间调颜色', 'Shadow Tint': '阴影颜色',
    'Skin Protection': '肤色保护', 'Background': '背景亮度', 'Vignette': '暗角',
    'Chromatic': '镜头色散', 'Sharpen': '锐化', 'Compare': '前后比较',
    'Additional Band': '附加明暗段', 'Material Anisotropy': '方向性光泽', 'Glossiness': '光滑度', 'Spec Size': '高光范围',
    'Spec Soft': '高光过渡', 'Spec Color': '高光颜色', 'Chrome': '金属反射',
    'MatCap Alpha': 'MatCap 混合', 'Reflection Tint': '反射颜色',
    'Stocking Amount': '丝袜透肉', 'Stocking Density': '织物浓度', 'Stocking Power': '边缘浓度',
    'Emission Strength': '发光强度', 'Emission Color': '发光颜色',
}
HAIR = ('Hair Mode', 'Hair Spec', 'Hair Width', 'Hair Soft', 'Hair Tint', 'Head Sphere',
        'Hair Offset', 'Hair Ellipsoid', 'Hair Color Curve', 'Light Edge', 'Softness',
        'Hair Light Tint', 'Hair Shadow Tint', 'Eye Front Min', 'Eye Look Up', 'Eye Look Down', 'Hair Debug')
FACE = ('Face Bias', 'Face Soft', 'Face Spec Strength', 'Cheek Fill', 'Shallow Tint', 'Deep Tint',
        'Fringe Mode', 'Fringe Strength', 'Fringe Offset', 'Fringe Softness', 'Fringe Color', 'Fringe Debug')
MATERIAL = ('Additional Band', 'Light Edge', 'Softness', 'Skin Protection', 'Shallow Tint', 'Deep Tint',
            'Glossiness', 'Material Anisotropy', 'Spec Size', 'Spec Soft', 'Spec Color', 'Chrome', 'MatCap Alpha',
            'Reflection Tint', 'Emission Strength', 'Emission Color')


_AUTO_PROFILE_CACHE = {}
_SLOT_CORE_CACHE = {}


def clear_cache():
    _AUTO_PROFILE_CACHE.clear()
    _SLOT_CORE_CACHE.clear()


def _core_from_material(mat, owner):
    tree = getattr(mat, 'node_tree', None)
    if tree is None:
        return None
    wrapper = tree.nodes.get('ZZZ_GameEnhancement')
    inner = wrapper.node_tree if wrapper is not None and wrapper.type == 'GROUP' else tree
    core = inner.nodes.get('ZZZ_Toon') if inner is not None else None
    if core is None or core.type != 'GROUP' or core.node_tree.get('zzz_owner') != owner:
        return None
    return core


def _find_slot_core(scene, owner, slot):
    """按场景、角色与槽号缓存 (obj_name, mat_name) 查找，避免侧栏每次滚轮全场景扫描。"""
    if not owner or scene is None:
        return []
    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    key = (scene_ptr, owner, int(slot), len(getattr(scene, 'objects', ())))
    cached = _SLOT_CORE_CACHE.get(key)
    if cached is not None:
        resolved = []
        valid = True
        for obj_name, mat_name in cached:
            ob = characters.scene_object(scene, obj_name)
            mat = bpy.data.materials.get(mat_name)
            if (ob is None or getattr(ob, 'type', None) != 'MESH'
                    or ob.get('zzz_owner') != owner
                    or ob.get('zzz_source_slot') != slot
                    or mat is None or mat not in getattr(getattr(ob, 'data', None), 'materials', ())):
                valid = False
                break
            core = _core_from_material(mat, owner)
            if core is None:
                valid = False
                break
            resolved.append((ob, mat, core))
        if valid:
            return resolved
        _SLOT_CORE_CACHE.pop(key, None)

    matches = []
    names = []
    for ob, mat, core in look_profiles.material_cores(scene, owner):
        if ob.get('zzz_source_slot') != slot:
            continue
        matches.append((ob, mat, core))
        names.append((ob.name, mat.name))
    if len(_SLOT_CORE_CACHE) >= 64:
        _SLOT_CORE_CACHE.clear()
    _SLOT_CORE_CACHE[key] = tuple(names)
    return matches


def _has_auto_profile(scene):
    try:
        holder = look_profiles._profile_holder(scene)
    except (ValueError, TypeError, AttributeError, ReferenceError):
        holder = scene
    if holder is None:
        return False
    raw = holder.get('zzz_look_profiles')
    if not isinstance(raw, str) or '"__auto__"' not in raw:
        return False
    owner = characters.active_owner(scene) or ''
    scene_ptr = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    holder_ptr = holder.as_pointer() if hasattr(holder, 'as_pointer') else id(holder)
    sig = (owner, holder_ptr, len(raw), hash(raw))
    cached = _AUTO_PROFILE_CACHE.get(scene_ptr)
    if cached is not None and cached[0] == sig:
        return cached[1]
    ok = _auto_profile(scene) is not None
    _AUTO_PROFILE_CACHE[scene_ptr] = (sig, ok)
    return ok


def _auto_profile(scene):
    try:
        profile = look_profiles._profile_dict(scene, 'zzz_look_profiles').get('__auto__')
        return profile if look_profiles._decode(profile) and profile.get('owner') == characters.active_owner(scene) else None
    except (ValueError, TypeError, AttributeError):
        return None


def _require_auto_profile(scene):
    profile = _auto_profile(scene)
    if profile is None:
        raise ValueError('此工程没有自动参数快照。可先保存自定义外观或 A/B 快照。')
    return profile


def _profile(scene, name):
    profiles = look_profiles._profile_dict(scene, 'zzz_look_profiles')
    if name not in profiles:
        raise ValueError('找不到已保存的外观 ' + name)
    return profiles[name]


def _report_result(operator, missing):
    if missing:
        text = ', '.join('/'.join(key[1:]) for key in missing[:3])
        operator.report({'WARNING'}, f'{len(missing)} 项未对应到此场景 · {text}')
    else:
        operator.report({'INFO'}, '已应用外观')


class ZZZ_OT_look_action(bpy.types.Operator):
    bl_idname = 'zzz_toon.look_action'
    bl_label = '应用外观工具'
    bl_description = '保存、应用、对比或恢复当前角色的外观与后期参数'
    action: StringProperty()
    name: StringProperty()

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_run'))

    @classmethod
    def description(cls, context, properties):
        act = getattr(properties, 'action', '')
        name = getattr(properties, 'name', '')
        if act == 'SAVE':
            return f'将当前角色的外观参数保存为「{name or "指定名称"}」快照'
        if act == 'LOAD':
            return f'将已保存的「{name or "指定名称"}」快照按下方勾选的类别应用到当前角色'
        if act == 'DIFF':
            return '对比 A 与 B 两套外观快照的参数差异，并将明细写入 Blender 文本编辑器'
        if act == 'POST':
            return f'一键应用「{name}」后期调色风格预设（高光、中间调、阴影与对比度）'
        if act == 'EYE':
            hints = {
                '自然': '自然眼透：适度透出眼眉，侧脸平滑淡出（推荐日常使用）',
                '强化': '强化眼透：提高前刘海下眼睛和眉毛的可见度，适合厚刘海角色',
                '仅正面': '仅正面眼透：只在正对镜头时透出，稍微转头即快速隐藏',
                '关闭': '关闭当前角色的前刘海眼透效果（仍可随时重新打开）',
            }
            return hints.get(name, f'应用「{name}」眼透预设到当前角色')
        if act == 'RESET':
            return '将下方勾选类别的参数恢复为当前角色配置完成时的自动初始值'
        if act == 'RESET_SLOT':
            return '仅将当前选中的这一个材质槽恢复为配置完成时的自动初始参数'
        return cls.bl_description

    def execute(self, context):
        scene, settings = context.scene, context.scene.zzz_toon
        name = self.name or settings.look_name.strip()
        try:
            if self.action == 'SAVE':
                if not name or name == '__auto__':
                    raise ValueError('请填写外观名称')
                look_profiles.save(scene, name)
                if getattr(settings, 'carry_slot_tweaks', True):
                    try:
                        from ..mapping import dir_memory
                        owner = characters.active_owner(scene)
                        fp = ''
                        for member in characters.list_characters(scene):
                            if member.owner == owner and not member.error and member.root is not None:
                                fp = str(member.root.get('zzz_model_fingerprint') or '')
                                if not fp and member.root.get('zzz_run'):
                                    fp = str(json.loads(member.root['zzz_run']).get('model_fingerprint') or '')
                                break
                        if fp:
                            tweaks = look_profiles.capture_material_tweaks(scene, owner=owner, only_modified=True)
                            if tweaks:
                                dir_memory.remember_slot_tweaks(fp, tweaks)
                    except Exception:
                        pass
            elif self.action == 'LOAD':
                _report_result(self, look_profiles.apply(scene, _profile(scene, name), settings.look_categories))
            elif self.action == 'DIFF':
                differences = look_profiles.differences(_profile(scene, 'A'), _profile(scene, 'B'))
                report = bpy.data.texts.new('ZZZ A–B 外观差异')
                report.write(json.dumps(differences, ensure_ascii=False, indent=2))
                self.report({'INFO'}, f'{len(differences)} 项差异已写入文本编辑器')
            elif self.action == 'POST':
                art_grade.apply_preset(scene, name)
            elif self.action == 'EYE':
                eye, brow, front = {'自然': (.30, .20, .30), '强化': (.56, .44, .25),
                                    '仅正面': (.30, .20, .73), '关闭': (0., 0., .30)}[name]
                if hasattr(settings, 'eye_through_mode'):
                    if name == '关闭' and settings.eye_through_mode != 'OFF':
                        settings.eye_through_mode = 'OFF'
                    elif name != '关闭' and settings.eye_through_mode == 'OFF':
                        settings.eye_through_mode = 'HIGH_PRECISION'
                settings.eye_opacity, settings.brow_opacity = eye, brow
                renderer.sync_eye_layer_sleep(scene)
                for _, _, core in look_profiles.material_cores(scene):
                    if 'Eye Front Min' in core.inputs:
                        core.inputs['Eye Front Min'].default_value = front
            elif self.action == 'RESET':
                _report_result(self, look_profiles.apply(scene, _require_auto_profile(scene), settings.look_categories))
            elif self.action == 'RESET_SLOT':
                index = settings.row_index
                if not 0 <= index < len(settings.rows):
                    raise ValueError('请先选中材质槽')
                slot = str(settings.rows[index].slot)
                profile = _require_auto_profile(scene)
                profile['values'] = [row for row in profile['values']
                                     if row['address'][0] == 'material' and row['address'][2] == slot]
                _report_result(self, look_profiles.apply(scene, profile, ('material',)))
            else:
                raise ValueError('未知外观操作')
            scene.update_tag()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


def _select_file(operator, context, filename=''):
    operator.filepath = str(Path(bpy.path.abspath(context.scene.zzz_toon.output_dir or '//')) / filename)
    context.window_manager.fileselect_add(operator)
    return {'RUNNING_MODAL'}


class ZZZ_OT_look_export(bpy.types.Operator):
    bl_idname = 'zzz_toon.look_export'
    bl_label = '导出当前外观'
    bl_description = '将当前角色（及勾选类别）的外观调色参数导出为 JSON 文件，便于备份或复用到其他工程（简单说：把调好的参数存成文件分享或复用）'
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.json', options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_run'))

    def invoke(self, context, event):
        return _select_file(self, context, 'ZZZ_look.json')

    def execute(self, context):
        try:
            profile = look_profiles.capture(context.scene)
            selected = context.scene.zzz_toon.look_categories
            profile['values'] = [item for item in profile['values'] if item['address'][0] in selected]
            look_profiles.write(bpy.path.ensure_ext(self.filepath, '.json'), profile)
        except (OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class ZZZ_OT_look_import(bpy.types.Operator):
    bl_idname = 'zzz_toon.look_import'
    bl_label = '导入并应用外观'
    bl_description = '读取外部外观 JSON 文件，并按勾选的类别安全应用到当前角色或场景（不会替换材质绑定）（简单说：一键套用别人分享或存好的调色方案）'
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.json', options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_run'))

    def invoke(self, context, event):
        return _select_file(self, context, '')

    def execute(self, context):
        try:
            _report_result(self, look_profiles.apply(context.scene, look_profiles.read(self.filepath),
                                                     context.scene.zzz_toon.look_categories))
        except (OSError, ValueError, RuntimeError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class ZZZ_OT_mapping_report(bpy.types.Operator):
    bl_idname = 'zzz_toon.mapping_report'
    bl_label = '导出材质映射报告'
    bl_description = '将当前所有材质槽的识别依据、手动映射和警告明细导出为 JSON 文件，便于排查问题（简单说：导出一份材质检查单方便排错）'
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.json', options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        return bool(scene is not None and hasattr(scene, 'zzz_toon') and scene.zzz_toon.rows)

    def invoke(self, context, event):
        return _select_file(self, context, 'ZZZ_mapping.json')

    def execute(self, context):
        scene = context.scene
        settings = scene.zzz_toon
        run = {}
        if settings.scan_root is not None:
            raw_run = settings.scan_root.get('zzz_run', '')
            if raw_run:
                try:
                    run = json.loads(raw_run)
                except (ValueError, TypeError):
                    run = {}
        elif characters.REGISTRY in scene and scene.get(characters.ACTIVE):
            try:
                member = characters.resolve_character(scene, scene.get(characters.ACTIVE))
                run = json.loads(member.root.get('zzz_run', '{}'))
            except (ValueError, RuntimeError, TypeError, ReferenceError):
                run = {}
        else:
            try:
                run = json.loads(scene.get('zzz_run', '{}'))
            except (ValueError, TypeError):
                run = {}
        rows = []
        for row in settings.rows:
            try:
                detail = json.loads(row.evidence_json or '{}')
            except (ValueError, TypeError):
                detail = {}
            rows.append({
                'slot': row.slot, 'name': row.source_name, 'role': row.role, 'stem': row.stem,
                'source': row.backend, 'manual': row.user_selected, 'keep_original': row.keep_original,
                'warning': row.warning_text, 'detail': detail,
            })
        originals = {row['slot']: row for row in run.get('mapping', ())}
        for row in rows:
            source = originals.get(row['slot'])
            if source:
                row['configured'] = source
        try:
            Path(bpy.path.ensure_ext(self.filepath, '.json')).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class ZZZ_OT_mapping_unresolved(bpy.types.Operator):
    bl_idname = 'zzz_toon.mapping_unresolved'
    bl_label = '定位下一项待确认材质'
    bl_description = '在材质映射列表中自动跳到下一个未确认或低置信度的材质槽，方便逐项核对'

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        return bool(scene is not None and hasattr(scene, 'zzz_toon') and scene.zzz_toon.rows)

    def execute(self, context):
        settings = context.scene.zzz_toon
        for offset in range(1, len(settings.rows) + 1):
            index = (settings.row_index + offset) % len(settings.rows)
            row = settings.rows[index]
            try:
                confidence = json.loads(row.evidence_json or '{}').get('confidence')
            except (ValueError, TypeError):
                confidence = None
            if not row.user_selected and (row.keep_original or confidence is not None and confidence < .8):
                settings.row_index = index
                return {'FINISHED'}
        self.report({'INFO'}, '当前列表没有待确认材质')
        return {'CANCELLED'}


class ZZZ_OT_showcase(bpy.types.Operator):
    bl_idname = 'zzz_toon.showcase'
    bl_label = '进入角色展示'
    bl_description = '拖动左键旋转，拖动中键平移，滚轮缩放，Esc 退出'

    @classmethod
    def poll(cls, context):
        return context.area and context.area.type == 'VIEW_3D' and bool(context.scene.get('zzz_run'))

    def invoke(self, context, event):
        try:
            self.key = preview_studio.start_orbit(context)
        except RuntimeError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.azimuth = self.elevation = self.x = self.y = 0.
        self.zoom = 1.
        self.drag = None
        self.mx, self.my = event.mouse_x, event.mouse_y
        self.scene_pointer = context.scene.as_pointer()
        self.kind = context.scene.zzz_toon.showcase_framing
        try:
            self._update(context)
        except (RuntimeError, ValueError, ReferenceError, AttributeError) as exc:
            preview_studio.stop_orbit(self.key)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _update(self, context):
        preview_studio.set_view(context, self.kind, self.azimuth, self.elevation, self.zoom, (self.x, self.y))

    def cancel(self, context):
        preview_studio.stop_orbit(self.key)

    def modal(self, context, event):
        if (self.key not in preview_studio._ORBITS or not context.area
                or context.area.as_pointer() != self.key or context.scene.as_pointer() != self.scene_pointer
                or event.type in {'ESC', 'WINDOW_DEACTIVATE'}):
            self.cancel(context)
            return {'CANCELLED'}
        x, y = event.mouse_x, event.mouse_y
        if event.type in {'LEFTMOUSE', 'MIDDLEMOUSE'}:
            self.drag = event.type if event.value == 'PRESS' else None
            self.mx, self.my = x, y
        elif event.type == 'MOUSEMOVE' and self.drag:
            dx, dy = x - self.mx, y - self.my
            if self.drag == 'MIDDLEMOUSE':
                self.x -= dx * .002 / self.zoom
                self.y -= dy * .002 / self.zoom
            else:
                self.azimuth -= dx * .009
                self.elevation = max(-1.36, min(1.36, self.elevation + dy * .009))
            self.mx, self.my = x, y
        elif event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            self.zoom = min(8., max(.2, self.zoom * (1.12 if event.type == 'WHEELUPMOUSE' else 1 / 1.12)))
        else:
            return {'RUNNING_MODAL'}
        try:
            self._update(context)
        except (RuntimeError, ValueError, ReferenceError) as exc:
            self.cancel(context)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}


class ZZZ_OT_showcase_render(bpy.types.Operator):
    bl_idname = 'zzz_toon.showcase_render'
    bl_label = '输出展示序列'
    bl_description = '按当前构图和取景范围批量渲染角色展示图或 360° 转台（不改动正式相机与动作）'
    count: IntProperty(default=4, min=1, max=360)
    directory: StringProperty(subtype='DIR_PATH')

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_run'))

    @classmethod
    def description(cls, context, properties):
        count = getattr(properties, 'count', 4)
        if count == 4:
            return '以当前姿态渲染正/侧/背四方向展示 PNG，并记录 render.json 指标（自动恢复原相机与输出格式）'
        if count == 8:
            return '以当前姿态渲染 8 个等距角度的展示 PNG，并记录 render.json 指标（自动恢复原相机与输出格式）'
        if count > 8:
            return f'以当前姿态输出 {count} 帧 360° 转台 PNG 序列（若本机已安装 FFmpeg，将同时编码 MP4 视频）'
        return cls.bl_description

    def invoke(self, context, event):
        self.directory = bpy.path.abspath(context.scene.zzz_toon.output_dir or '//')
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        folder = Path(bpy.path.abspath(self.directory)) / ('ZZZ_Showcase_' + uuid4().hex[:8])
        try:
            metadata = preview_studio.render_views(context, folder, context.scene.zzz_toon.showcase_framing,
                                                   self.count, video=self.count > 8,
                                                   scope=context.scene.zzz_toon.showcase_scope)
        except (OSError, RuntimeError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if self.count > 8 and metadata.get('video_status') != 'MP4 saved':
            self.report({'WARNING'}, '已保存 PNG 动画帧，MP4 编码情况见 render.json')
        else:
            self.report({'INFO'}, f'已保存 {self.count} 帧 · {folder}')
        return {'FINISHED'}


def _action(layout, label, action, name=''):
    operator = layout.operator(ZZZ_OT_look_action.bl_idname, text=label)
    operator.action, operator.name = action, name


def _sockets(layout, node, names):
    editable = validation.editable_inputs_spec(node.node_tree)
    for name in names:
        socket = node.inputs.get(name)
        if name in editable and socket is not None and not socket.is_linked:
            layout.prop(socket, 'default_value', text=LABELS.get(name, name))


class ZZZ_PT_look_profiles(bpy.types.Panel):
    bl_idname = 'ZZZ_PT_look_profiles'
    bl_label = '材质调色与外观预设'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return bool(context.scene.get('zzz_run'))

    @characters.reuse_panel_members
    def draw(self, context):
        scene, layout = context.scene, self.layout
        settings = scene.zzz_toon
        can_reset = _has_auto_profile(scene)
        active_owner = characters.active_owner(scene)
        scan_root = settings.scan_root
        rows_match_active = True
        if scan_root is not None:
            if 'zzz_run' not in scan_root:
                rows_match_active = False
            elif active_owner:
                try:
                    rows_match_active = characters.run_meta(scan_root)[0] == active_owner
                except (ValueError, TypeError):
                    rows_match_active = False
        index = settings.row_index
        if not rows_match_active:
            hint_box = layout.box()
            hint_box.label(text='当前材质列表属于新导入/非活动角色，完成配置或切换编辑角色后再调整材质调色。', icon='INFO')
        elif 0 <= index < len(settings.rows):
            slot = settings.rows[index].slot
            for obj, mat, core in _find_slot_core(scene, active_owner, slot):
                role = mat.get('preview_role')
                box = layout.box()
                box.label(text='当前槽调色 · ' + settings.rows[index].source_name, icon='MATERIAL')
                names = HAIR if role == 'hair' else FACE if role == 'face' else MATERIAL
                if role == 'stocking':
                    names += ('Stocking Amount', 'Stocking Density', 'Stocking Power')
                _sockets(box, core, names)
                painted = core.inputs.get('Painted Hair')
                if role == 'hair' and painted is not None and not painted.is_linked:
                    box.label(text='无手绘高光数据，使用丝带高光', icon='INFO')
                outline = core.id_data.nodes.get('ZZZ_Outline_OutlineShader')
                if role == 'hair' and outline is not None:
                    for segment in range(1, 6):
                        name = 'OutlineColor' + (str(segment) if segment > 1 else '')
                        if name in validation.editable_inputs_spec(outline.node_tree):
                            socket = outline.inputs.get(name)
                            if socket is not None and not socket.is_linked:
                                box.prop(socket, 'default_value', text=f'描边颜色与明度 {segment}')
                reset = box.row()
                reset.enabled = can_reset
                _action(reset, '恢复此槽自动参数', 'RESET_SLOT')
                for mod in obj.modifiers:
                    if mod.type != 'NODES' or not mod.node_group:
                        continue
                    for socket in mod.node_group.interface.items_tree:
                        if getattr(socket, 'in_out', '') != 'INPUT':
                            continue
                        if socket.name in {'Pixel Width', 'Strict View Plane', 'Part Width'} or socket.name.startswith('Hair slot '):
                            ident = socket.identifier
                            if queries.gn_mod_has_input(mod, ident):
                                if hasattr(mod, 'properties'):
                                    box.prop(mod, f'properties.inputs["{ident}"]["value"]', text=LABELS.get(socket.name, socket.description))
                                else:
                                    box.prop(mod, f'["{ident}"]', text=LABELS.get(socket.name, socket.description))
        comp = queries.scene_compositor_tree(scene)
        if comp:
            section_titles = {
                'ZZZ_EyeThrough': ('眼透精细参数', 'HIDE_OFF'),
                'ZZZ_RimStyle': ('边缘光风格', 'LIGHT_POINT'),
                art_grade.GROUP: ('后期分级调色', 'COLOR'),
            }
            for group, names in (('ZZZ_EyeThrough', ('EyeDistance', 'EyeWhiteProtection', 'EyeFalloff', 'BrowFalloff')),
                                 ('ZZZ_RimStyle', ('Mode', 'Left Color', 'Right Color')),
                                 (art_grade.GROUP, (*art_grade.CONTROLS, *art_grade.COLOR_CONTROLS))):
                name = characters.eye_node_name(scene) if group == 'ZZZ_EyeThrough' else group
                node = comp.nodes.get(name)
                if node is not None:
                    box = layout.box()
                    title, icon = section_titles[group]
                    box.label(text=title, icon=icon)
                    _sockets(box, node, names)
                    if group == 'ZZZ_EyeThrough':
                        erow = box.row(align=True)
                        for key in ('自然', '强化', '仅正面', '关闭'):
                            _action(erow, key, 'EYE', key)
                    elif group == 'ZZZ_RimStyle':
                        rim_node = comp.nodes.get('Group')
                        if rim_node is not None and getattr(rim_node, 'node_tree', None) is not None:
                            _sockets(box, rim_node, ('Width',))
                    elif group == art_grade.GROUP:
                        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
                        for key in art_grade.PRESETS:
                            _action(grid, key, 'POST', key)
        box = layout.box()
        box.label(text='外观预设与 A/B 对比', icon='PRESET')
        box.prop(settings, 'look_name')
        row = box.row(align=True)
        _action(row, '保存', 'SAVE')
        _action(row, '应用', 'LOAD')
        box.prop(settings, 'look_categories')
        ab = box.row(align=True)
        for slot in ('A', 'B'):
            _action(ab, '存 ' + slot, 'SAVE', slot)
            _action(ab, '用 ' + slot, 'LOAD', slot)
        act_row = box.row(align=True)
        _action(act_row, '查看 A/B 差异', 'DIFF')
        reset = act_row.row(align=True)
        reset.enabled = can_reset
        _action(reset, '恢复自动参数', 'RESET')
        if not can_reset:
            box.label(text='此工程没有自动参数快照，可保存自定义外观或 A/B。', icon='INFO')
        row = box.row(align=True)
        row.operator(ZZZ_OT_look_import.bl_idname, text='导入 JSON', icon='IMPORT')
        row.operator(ZZZ_OT_look_export.bl_idname, text='导出 JSON', icon='EXPORT')


class ZZZ_PT_showcase(bpy.types.Panel):
    bl_idname = 'ZZZ_PT_showcase'
    bl_label = '角色展示与转台'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'
    bl_options = {'DEFAULT_CLOSED'}
    poll = classmethod(lambda cls, context: bool(context.scene.get('zzz_run')))

    @characters.reuse_panel_members
    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text='交互预览', icon='VIEW_CAMERA')
        box.prop(context.scene.zzz_toon, 'showcase_framing')
        show_scope = False
        if characters.REGISTRY in context.scene:
            try:
                show_scope = len(characters.list_characters(context.scene)) > 1
            except (ValueError, RuntimeError, ReferenceError):
                show_scope = False
        if show_scope:
            box.prop(context.scene.zzz_toon, 'showcase_scope')
        box.operator(ZZZ_OT_showcase.bl_idname, icon='ORIENTATION_GIMBAL')
        box.label(text='视口为眼区近似，F12 为双层深度合成', icon='INFO')

        out_box = layout.box()
        out_box.label(text='批量出图（自动还原原相机）', icon='RENDER_STILL')
        views = out_box.row(align=True)
        views.operator(ZZZ_OT_showcase_render.bl_idname, text='四视图', icon='VIEW_ORTHO').count = 4
        views.operator(ZZZ_OT_showcase_render.bl_idname, text='八视图', icon='VIEW_ORTHO').count = 8
        out_box.operator(ZZZ_OT_showcase_render.bl_idname, text='输出 360° 转台（72 帧 / MP4）',
                         icon='RENDER_ANIMATION').count = 72


CLASSES = (
    ZZZ_OT_look_action, ZZZ_OT_look_export, ZZZ_OT_look_import, ZZZ_OT_mapping_report,
    ZZZ_OT_mapping_unresolved, ZZZ_OT_showcase, ZZZ_OT_showcase_render, ZZZ_PT_look_profiles, ZZZ_PT_showcase,
)
