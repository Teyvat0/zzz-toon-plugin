# SPDX-License-Identifier: GPL-3.0-or-later
"""材质映射列表、诊断面板与实时微调面板。"""
import json
from pathlib import Path
import bpy
from ..core import characters
from ..core.constants import PAUSED_EYE_PROP, is_additive_overlay
from ..mmd import game_bridge, mmd_adapter
from ..scene import compositor_post, lighting
from . import live_tune, slot_highlight, ui_text
from .panels_main import _row_icon, _wrapped
from .state import pending

# pending imported from .state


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
            right.label(text='未映射')
        else:
            if is_additive_overlay(item.source_name):
                right.prop(item, 'render_overlay', text='')
            if item.keep_original:
                right.label(text='保留MMD原材质 · 法线已自动修正' if item.reversed_normals else '保留MMD原材质')
            elif item.backend == 'PMX_STYLIZED':
                right.label(text=ui_text.pmx_row_label(item.role, item.pmx_preset))
                if ui_text.is_transparent(item.transparency, item.transparent_auto):
                    right.label(text='透明')
            else:
                right.label(text=ui_text.short_stem(item.stem))
                if ui_text.is_transparent(item.transparency, item.transparent_auto):
                    right.label(text='透明')

class ZZZ_PT_mapping(bpy.types.Panel):
    bl_label = '材质映射'
    bl_idname = 'ZZZ_PT_mapping'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        return bool(scene is not None and hasattr(scene, 'zzz_toon') and scene.zzz_toon.rows)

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
        diag_row = layout.row(align=True)
        diag_row.operator('zzz_toon.mapping_unresolved', text='下一项待确认', icon='VIEWZOOM')
        diag_row.operator('zzz_toon.mapping_report', text='导出映射报告', icon='EXPORT')
        if not 0 <= settings.row_index < len(settings.rows):
            return
        row = settings.rows[settings.row_index]
        box = layout.box()
        tools = box.row(align=True)
        enabled = slot_highlight.active(context)
        tools.operator('zzz_toon.slot_highlight', icon='FACESEL', depress=enabled,
                       text='关闭高亮' if enabled else '高亮此材质槽')
        tools.operator('zzz_toon.slot_highlight', icon='VIEWZOOM', text='定位').frame = True
        box.label(text='%02d · %s' % (row.slot, row.source_name), icon='MATERIAL')
        if row.backend == 'PMX_STYLIZED' or (settings.no_resource_mode and row.backend != 'GAME_JSON'):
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
            if row.role in ('body', 'hair', 'wing', 'stocking', 'weapon', 'fx'):
                col.label(text='透明材质')
                col.row(align=True).prop(row, 'transparency', expand=True)
        for message in (row.warning_text.splitlines() if row.warning_text else ())[:2]:
            _wrapped(box, context, str(message), 'INFO', limit=4)
        _draw_row_diagnostics(box, context, row)
        if row.role in game_bridge.EYE_SHADOW_ROLES:
            _draw_eye_shadow_tint(box, context, row)
        if settings.no_resource_mode and not row.keep_original:
            if row.role == 'hair':
                box.prop(row, 'pmx_hair_spec_mode', text='头发高光')
            elif row.pmx_preset in ('cloth', 'leather', 'stocking') and row.role != 'face':
                box.prop(row, 'pmx_auto_metal_parts')


def _draw_row_diagnostics(box, context, row):
    settings = context.scene.zzz_toon
    editing_unconfigured = (settings.scan_root is not None and 'zzz_run' not in settings.scan_root) or not context.scene.get('zzz_run')
    if not row.keep_original and editing_unconfigured:
        box.prop(row, 'special_surface')
    try:
        info = json.loads(row.evidence_json or '{}')
    except (ValueError, TypeError):
        info = {}
    ev = info.get('evidence') or []
    src_tag = next((e for e in ev if 'sha256' in e or 'MAE' in e), '')
    if src_tag:
        _wrapped(box, context, '图集证据: ' + src_tag, 'CHECKMARK', limit=2)
    uv = info.get('uv_match') or {}
    if not info.get('user_selected') and uv:
        method = uv.get('method')
        if method == 'UV_PIXEL':
            gap = '无' if uv['gap'] is None else f"{uv['gap']:.3f}"
            result = '已关联数据贴图，保留 PMX 源图' if uv['accepted'] else '保留 MMD 原材质'
            if uv.get('reason') == 'NO_COMPATIBLE_JSON':
                result += '（无相容材质 JSON）'
            _wrapped(box, context, f"UV 像素 · 误差 {uv['score']:.3f} · 分差 {gap} · {result}", limit=3)
        elif method == 'UV_BOUNDARY':
            _wrapped(box, context, f"UV 边界候选 · {Path(uv['path']).name} · 仅供手动核对", limit=3)
        elif method == 'UV_SKIPPED':
            _wrapped(box, context, f"UV 匹配要求 2–24 张候选贴图，当前 {uv['count']} 张", limit=2)
        else:
            _wrapped(box, context, 'UV 样本不足或候选分差过小，保留 MMD 原材质', limit=2)
    for candidate in uv.get('candidates', ())[:3]:
        scores = []
        if candidate.get('pixel_error') is not None:
            scores.append(f"像素误差 {candidate['pixel_error']:.3f}")
        if candidate.get('boundary') is not None:
            scores.append(f"边界 {candidate['boundary']:.3f}")
        if candidate.get('compatible_json'):
            scores.append('相容 JSON ' + ', '.join(candidate['compatible_json']))
        if candidate.get('conflicting_slots'):
            scores.append('跨域候选冲突 ' + ', '.join(map(str, candidate['conflicting_slots'])))
        _wrapped(box, context, Path(candidate['path']).name + ' · ' + ' / '.join(scores), limit=3)
    states = info.get('unresolved_states') or {}
    if states:
        parts = [f'{k}={states[k]}' for k in ('missing', 'ambiguous', 'outside') if states.get(k)]
        if parts:
            _wrapped(box, context, '贴图三态诊断: ' + ', '.join(parts), 'INFO', limit=2)
    sw = info.get('switches') or {}
    flags = [lbl for key, lbl in (('emission', '自发光'), ('matcap', 'MatCap'), ('overlay', '叠层'), ('additive', '加色FX')) if sw.get(key)]
    if flags:
        _wrapped(box, context, 'JSON特性: ' + ' / '.join(flags), 'SHADERFX', limit=2)


def _draw_eye_shadow_tint(box, context, row):
    try:
        settings = context.scene.zzz_toon
        _, _, root, _, meshes = mmd_adapter.selected(context, for_display=True)
        if settings.scan_root is not None and root != settings.scan_root:
            return
        part = next((ob for ob in meshes if int(ob.get('zzz_source_slot', ob.get('zzz_slot', -1))) == row.slot), None)
        material = next((mat for mat in part.data.materials if mat and mat.get('zzz_source_slot') == row.slot), None) if part else None
        socket = game_bridge.eye_shadow_tint_input(material) if material else None
        if socket is not None:
            box.prop(socket, 'default_value', text='目影透射颜色')
    except (RuntimeError, ReferenceError, ValueError):
        pass

class ZZZ_PT_live_tune(bpy.types.Panel):
    bl_label = '外观与眼透微调'
    bl_idname = 'ZZZ_PT_live_tune'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    @characters.reuse_panel_members
    def draw(self, context):
        layout, settings, scene = self.layout, context.scene.zzz_toon, context.scene
        layout.use_property_split = True
        layout.use_property_decorate = False
        light_tree = lighting.group_for(scene)
        configured = light_tree is not None

        rim = live_tune._comp_node(scene, 'Group')
        box = layout.box()
        box.label(text='前刘海眼透与边缘光', icon='HIDE_OFF')
        eye_mode = getattr(settings, 'eye_through_mode', 'HIGH_PRECISION')
        if configured:
            box.prop(settings, 'eye_through_mode', text='眼透模式')
        box.prop(settings, 'eye_opacity', text='眼睛透刘海', slider=True)
        if eye_mode != 'LIGHTWEIGHT' or not configured:
            box.prop(settings, 'brow_opacity', text='眉毛透刘海', slider=True)
        if configured:
            box.prop(settings, 'eye_layer_optimize')
            if getattr(settings, 'eye_layer_optimize', True):
                box.prop(settings, 'eye_layer_limit_samples')
        if configured and eye_mode == 'LIGHTWEIGHT':
            box.label(text='轻眼透已启用：眼透层已休眠（视口实时可见）', icon='CHECKMARK')
        elif any((layer.name == 'Eye' or layer.name.startswith('ZZZ_Eye_'))
                 and not layer.use and bool(layer.get(PAUSED_EYE_PROP))
                 for layer in getattr(scene, 'view_layers', ())):
            box.label(text='眼透层已自动休眠（渲染提速）', icon='CHECKMARK')
        if configured and light_tree.get('zzz_viewport_eye'):
            box.prop(settings, 'viewport_eye_preview')
            if settings.viewport_eye_preview:
                box.label(text='按头部眼区近似，F12 使用双层眼透')
        if configured and rim is not None and 'Brightness' in rim.inputs:
            box.prop(settings, 'rim_brightness', text='屏幕边缘光强度（全场）', slider=True)
        if configured and rim is not None and 'Width' in rim.inputs:
            box.prop(settings, 'rim_width', text='屏幕边缘光宽度（全场）', slider=True)
        if not configured:
            _wrapped(box, context, '配置前可预设眼透；完成配置后此处将实时解锁灯光、描边、3D LUT 与 Bloom（眼透/LUT/Bloom 需 F12 渲染后查看）。', 'INFO', limit=3)

        if not configured:
            return

        space = getattr(context, 'space_data', None)
        shading = getattr(space, 'shading', None) if getattr(space, 'type', '') == 'VIEW_3D' else None
        if shading is not None and hasattr(shading, 'use_compositor'):
            vp_on = shading.use_compositor != 'DISABLED'
            vp_box = layout.box()
            vp_row = vp_box.row(align=True)
            vp_row.operator(
                'zzz_toon.toggle_viewport_compositor',
                text='视口实时合成预览：开' if vp_on else '视口实时合成预览：关',
                icon='SHADING_RENDERED' if vp_on else 'SHADING_SOLID',
                depress=vp_on,
            )
            _wrapped(vp_box, context, '开启后在 Rendered 视口实时看到 LUT / Bloom / 屏幕边缘光；多视图层眼透仍以 F12 最终渲染为准。', 'INFO', limit=2)

        box = layout.box()
        box.label(text='灯光与描边', icon='LIGHT_SUN')
        box.prop(settings, 'face_light', text='面部主光')
        if live_tune._first_outline_scale_socket(scene):
            box.prop(settings, 'live_outline_scale', text='实时描边倍率', slider=True)

        box = layout.box()
        box.label(text='画面白平衡（视口即时生效）', icon='COLOR')
        _wrapped(box, context, '直接改色彩管理：曝光压高光，白平衡温度调高可去黄。视口 Rendered 与 F12 都生效。', 'INFO', limit=2)
        box.prop(settings, 'view_exposure', text='曝光', slider=True)
        box.prop(settings, 'view_temperature', text='白平衡温度', slider=True)
        box.prop(settings, 'view_tint', text='白平衡色调', slider=True)

        lut = live_tune._comp_node(scene, 'ZZZ_ToneLUT')
        if lut is not None:
            box = layout.box()
            box.label(text='角色 3D LUT 调色', icon='COLOR')
            _wrapped(box, context, '模拟绝区零电影感对比与高光色调（仅作用于角色；可开启上方视口实时合成预览，或 F12 渲染查看）。', 'INFO', limit=2)
            box.prop(settings, 'lut_mode', text='模式')
            if 'Strength' in lut.inputs:
                box.prop(settings, 'lut_strength', text='LUT 强度', slider=True)
            if 'Exposure' in lut.inputs:
                box.prop(settings, 'lut_exposure', text='曝光', slider=True)
            if 'Contrast' in lut.inputs:
                box.prop(settings, 'lut_contrast', text='对比度', slider=True)
            if settings.lut_mode == '2':
                row = box.row()
                row.operator('zzz_toon.load_lut', text='选择外部 LUT (1024×32)', icon='FILE_IMAGE')
                ext_node = lut.node_tree.nodes.get('ZZZ_ExternalLUT') if lut.node_tree else None
                if ext_node is None or ext_node.image is None:
                    _wrapped(box, context, '尚未加载外部 LUT，当前暂时保持原色或请加载 .dds/.exr/.png。', 'INFO', limit=3)

        bloom = live_tune._comp_node(scene, 'ZZZ_MultiBloom')
        if bloom is not None:
            box = layout.box()
            box.label(text='多级金字塔 Bloom 辉光', icon='LIGHT_POINT')
            _wrapped(box, context, '让白衣、发丝高光、自发光饰品与边缘光产生柔和空气泛光（高度归一化半径，1080p 与 4K 比例一致）。', 'INFO', limit=2)
            box.prop(settings, 'bloom_enabled', text='启用 Bloom')
            if 'Mode' in bloom.inputs:
                box.prop(settings, 'bloom_mode', text='模式')
            if 'Threshold' in bloom.inputs:
                box.prop(settings, 'bloom_threshold', text='阈值', slider=True)
            if 'Intensity' in bloom.inputs:
                box.prop(settings, 'bloom_intensity', text='强度', slider=True)
            if 'Radius' in bloom.inputs:
                box.prop(settings, 'bloom_radius', text='扩散半径', slider=True)
            if 'SoftGlow' in bloom.inputs and ('Mode' not in bloom.inputs or settings.bloom_mode == '1'):
                box.prop(settings, 'bloom_soft_glow', text='空气宽晕', slider=True)
            if 'Tint' in bloom.inputs:
                box.prop(settings, 'bloom_tint', text='光晕色调')

        grade = live_tune._comp_node(scene, 'ZZZ_ArtGrade')
        if grade is not None and 'Chromatic' in grade.inputs:
            box = layout.box()
            box.label(text='镜头后期效果', icon='CAMERA_DATA')
            box.prop(settings, 'chromatic', text='镜头色散', slider=True)

        box = layout.box()
        box.label(text='近景皮肤轮廓平滑', icon='MOD_SUBSURF')
        box.prop(settings, 'fast_preview')
        if settings.fast_preview:
            box.label(text='播放时跳过皮肤细分、光栅发影与描边焊接（F12 仍全精度）')
        box.prop(settings, 'fringe_viewport_fast')
        box.prop(settings, 'skin_smooth', text='启用皮肤剪影平滑（特写推荐）')
        if settings.skin_smooth:
            box.prop(settings, 'skin_smooth_strength', text='平滑强度', slider=True)
