# SPDX-License-Identifier: GPL-3.0-or-later
"""主渲染面板、环境能力诊断展示与高级/回退面板。"""
import sys
import bpy
from ..core import capabilities
from ..scene import lighting
from . import ui_text

_ADDON_PACKAGE = (__package__ or 'zzz_mmd_toon.ui').rpartition('.')[0] or 'zzz_mmd_toon'
_STATUS_ICON = {'info': 'INFO', 'warn': 'ERROR', 'error': 'CANCEL', 'done': 'CHECKMARK'}


def _addon_version():
    info = getattr(sys.modules.get(_ADDON_PACKAGE), 'bl_info', None) or {}
    return '.'.join(str(x) for x in info.get('version', ()))


def _environment():
    """返回基于 core.capabilities 的实时环境能力报告。"""
    return capabilities.probe()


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
    if item.keep_original and not item.user_selected:
        return 'ERROR'
    if ui_text.is_transparent(item.transparency, item.transparent_auto):
        return 'GHOST_ENABLED'
    return 'MATERIAL_DATA' if item.keep_original else 'CHECKMARK'


def _draw_status(layout, context, settings):
    if not settings.status:
        return
    kind = ui_text.classify_status(settings.status, settings.status_kind)
    box = layout.box()
    box.alert = kind in ('warn', 'error')
    _wrapped(box, context, settings.status, _STATUS_ICON[kind], limit=10)
    if kind == 'done' and settings.checkpoint_path:
        box.label(text='已生成回退点，可在「高级与回退」恢复', icon='LOOP_BACK')


class ZZZ_PT_panel(bpy.types.Panel):
    bl_label = '仿ZZZ渲染'
    bl_idname = 'ZZZ_PT_render'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'

    def draw_header(self, context):
        rep = _environment()
        self.layout.label(text='v' + _addon_version())
        if not rep['can_render']:
            self.layout.alert = not rep['can_scan']
            self.layout.label(icon='ERROR' if not rep['can_scan'] else 'INFO')

    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        layout.use_property_split = False
        rep = _environment()
        if not rep['can_render']:
            box = layout.box()
            box.alert = not rep['can_scan']
            for idx, line in enumerate(rep.get('missing_capabilities') or ()):
                _wrapped(box, context, line, 'ERROR' if not rep['can_scan'] and idx == 0 else 'INFO', limit=4)
        col = layout.column(align=True)
        col.label(text='1  角色资源设置')
        col.prop(settings, 'no_resource_mode')
        if settings.no_resource_mode:
            _wrapped(col, context, '纯 PMX 免资源模式：无需 JSON 或 DNMA 贴图，直接按原模型贴图/UV 与质感预设生成仿绝区零渲染。', 'INFO', limit=4)
        else:
            _wrapped(col, context, '选这个角色的游戏资源文件夹（里面要有 Materials 和 Textures，放着材质 JSON 与贴图）。', 'INFO', limit=4)
            col.prop(settings, 'resource_dir', text='', icon='FILE_FOLDER')
            if settings.resource_dir:
                col.operator('zzz_toon.find_resources', icon='VIEWZOOM')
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
        tip = layout.box()
        tip.label(text='出图后头发/部件整块发黑？', icon='INFO')
        _wrapped(tip, context,
                 '先看有没有带 + 的重复层（映射表里取消它的勾即可，只影响这一层）；没有 + 层还是黑，就在映射表里把那一行的「着色来源」改成「保留MMD原材质」。',
                 'NONE', limit=4)
        if lighting.group_for(context.scene):
            layout.prop(settings, 'main_light', text='主光', icon='LIGHT_SUN')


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
        col.prop(settings, 'skin_smooth')
        if settings.skin_smooth:
            col.prop(settings, 'skin_smooth_strength', slider=True)
        col.prop(settings, 'show_unproven_overlays')
        hint = layout.box()
        hint.label(text='头发或某个部位发黑？先看这里', icon='INFO')
        _wrapped(hint, context,
                 '发黑两种可能：①名字以 + 结尾的重复层（映射表里单独关掉那个槽）；②该槽套错了游戏材质（把该行「着色来源」改成「保留MMD原材质」，用模型自带贴图）。下面这个勾是全部一起关 + 层的应急开关。',
                 'NONE', limit=6)
        col.prop(settings, 'chrome_hue')
        col.prop(settings, 'chrome_sat')
        col.prop(settings, 'chrome_val')
        col.prop(settings, 'keep_runs')
        col.prop(settings, 'rollback_archives')
        layout.use_property_split = False
        layout.operator('zzz_toon.run', text='仅配置，不渲染', icon='MATERIAL').render = False

        cap_box = layout.box()
        cap_box.label(text='环境能力矩阵', icon='SYSTEM')
        for line in capabilities.format_diagnostics(_environment()):
            _wrapped(cap_box, context, line, 'NONE', limit=3)

        box = layout.box()
        box.label(text='参考 FBX 空间投射（配置前可选）', icon='MOD_DATA_TRANSFER')
        _wrapped(box, context, '手里有同角色原版 FBX 时，可在「一键配置」前投射平滑描边法线与逐顶点粗细（自动清理临时数据块）。', 'NONE', limit=3)
        box.prop(settings, 'ref_fbx_path', text='')
        box.operator('zzz_toon.transfer_ref_fbx', icon='MOD_DATA_TRANSFER')

        box = layout.box()
        box.label(text='回退', icon='LOOP_BACK')
        box.prop(settings, 'checkpoint_path', text='')
        box.operator('zzz_toon.restore', icon='FILE_REFRESH')
        _wrapped(layout, context, '背面剔除按 PMX/JSON 推断，异常请自行检查。不含角色模型、贴图或游戏 JSON。', 'INFO', limit=6)
