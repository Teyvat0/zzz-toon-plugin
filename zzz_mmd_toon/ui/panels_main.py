# SPDX-License-Identifier: GPL-3.0-or-later
"""主渲染面板、环境能力诊断展示与高级/回退面板。"""
import sys
import bpy
from ..core import characters, ui_hooks
from ..core import capabilities
from ..core import update_check
from ..scene import lighting
from . import ui_text

_ADDON_PACKAGE = (__package__ or 'zzz_mmd_toon.ui').rpartition('.')[0] or 'zzz_mmd_toon'
_STATUS_ICON = {'info': 'INFO', 'warn': 'ERROR', 'error': 'CANCEL', 'done': 'CHECKMARK'}


def _addon_version():
    ver = update_check.current_version()
    if ver > (0, 0, 0):
        return update_check.format_version(ver)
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


def _selected_new_root(context):
    """Return the uniquely selected unconfigured MMD ROOT inside an active render scene."""
    scene = getattr(context, 'scene', None)
    if scene is None or not scene.get('zzz_run'):
        return None
    def _root_of(obj):
        cur = obj
        while cur is not None:
            if getattr(cur, 'mmd_type', None) == 'ROOT':
                return cur
            cur = cur.parent
        return None
    active = getattr(context, 'active_object', None)
    if active is not None:
        r = _root_of(active)
        if r is not None:
            return r if 'zzz_run' not in r else None
    roots = {}
    for obj in (getattr(context, 'selected_objects', ()) or ()):
        r = _root_of(obj)
        if r is not None:
            roots[r.as_pointer()] = r
    if len(roots) == 1:
        only = next(iter(roots.values()))
        return only if 'zzz_run' not in only else None
    return None


def _draw_status(layout, context, settings):
    if not settings.status:
        return
    kind = ui_text.classify_status(settings.status, settings.status_kind)
    box = layout.box()
    box.alert = kind in ('warn', 'error')
    _wrapped(box, context, settings.status, _STATUS_ICON[kind], limit=10)
    if kind == 'done' and settings.checkpoint_path:
        box.label(text='已生成回退点，可在「高级与回退」恢复', icon='LOOP_BACK')


def _detached_roots(scene, members):
    scene_id = scene.get(characters.SCENE_ID) if scene is not None else None
    if not scene_id:
        return ()
    active_ptrs = {m.root.as_pointer() for m in members if m.root is not None}
    detached = []
    for obj in bpy.data.objects:
        if getattr(obj, 'mmd_type', None) != 'ROOT':
            continue
        if obj.get('zzz_member_detached_from') != scene_id:
            continue
        if obj.as_pointer() in active_ptrs:
            continue
        container = obj.get('zzz_member_collection')
        if container is None:
            continue
        try:
            if any(container in list(other.collection.children_recursive) for other in bpy.data.scenes):
                continue
        except ReferenceError:
            continue
        detached.append((obj.name, str(obj.get('zzz_char_id') or '')))
    return tuple(detached)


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

    @characters.reuse_panel_members
    def draw(self, context):
        layout, settings = self.layout, context.scene.zzz_toon
        layout.use_property_split = False
        upd = update_check.get_state()
        if upd.get('status') == 'update_available' and not upd.get('dismissed'):
            ubox = layout.box()
            urow = ubox.row(align=True)
            urow.label(text=f"发现新版本 v{upd['latest']}", icon='URL')
            urow.operator('zzz_toon.dismiss_update', text='', icon='X', emboss=False)
            _wrapped(ubox, context, upd.get('message') or f"最新版本 v{upd['latest']} 已发布", 'NONE', limit=3)
            op = ubox.operator('wm.url_open', text='前往 GitHub 下载新版', icon='IMPORT')
            op.url = upd.get('url') or update_check.RELEASES_URL
        rep = _environment()
        if not rep['can_render']:
            box = layout.box()
            box.alert = not rep['can_scan']
            for idx, line in enumerate(rep.get('missing_capabilities') or ()):
                _wrapped(box, context, line, 'ERROR' if not rep['can_scan'] and idx == 0 else 'INFO', limit=4)
        if characters.REGISTRY in context.scene:
            members_box = layout.box()
            try:
                members = characters.list_characters(context.scene)
            except (ValueError, RuntimeError, ReferenceError) as exc:
                members_box.label(text='同场角色', icon='COMMUNITY')
                members_box.label(text=str(exc), icon='ERROR')
                members = ()
            else:
                members_box.label(text=f'同场角色（{len(members)} 人）', icon='COMMUNITY')
            for member in members:
                row = members_box.row(align=True)
                if member.error:
                    row.label(text=f'{member.label} · {member.error}', icon='ERROR')
                else:
                    active = member.char_id == context.scene.get(characters.ACTIVE)
                    row.operator('zzz_toon.select_member', text=member.label, depress=active).char_id = member.char_id
                    if len(members) > 1 and member.root.get('zzz_member_collection') is not None:
                        row.operator('zzz_toon.remove_member', text='', icon='X').char_id = member.char_id
            if len(members) > 1:
                members_box.operator('zzz_toon.scene_physics', icon='PHYSICS')
            elif members:
                members_box.operator('zzz_toon.fast_build_physics', text='一键极速构建物理', icon='PHYSICS')
            scene = context.scene
            detached = ui_hooks.panel_summary(
                context, 'detached', (scene.get(characters.SCENE_ID), scene.get(characters.REGISTRY),
                                      len(bpy.data.objects), len(bpy.data.scenes)),
                lambda: _detached_roots(scene, members))
            if detached:
                members_box.separator(factor=.3)
                members_box.label(text=f'已移出（可恢复 · {len(detached)} 人）', icon='LOOP_BACK')
                can_rejoin = 0 < len(members) < 3 and not any(m.error for m in members)
                for root_name, char_id in detached:
                    drow = members_box.row(align=True)
                    drow.enabled = can_rejoin
                    op = drow.operator('zzz_toon.rejoin_member', text=f'恢复：{root_name}', icon='ADD')
                    op.char_id = char_id
                    op.root_name = root_name
                if not can_rejoin and len(members) >= 3:
                    members_box.label(text='同场已达 3 人上限，移出其他成员后可恢复', icon='INFO')
        new_root = _selected_new_root(context)
        if new_root is not None:
            join_hint = layout.box()
            _wrapped(join_hint, context,
                     f'检测到新导入角色「{new_root.name}」：请先在下方「1 角色资源设置」确认/切换此角色的资源目录（或勾选免资源模式），再点击「3 配置并加入当前场景」。',
                     'ADD', limit=4)
        col = layout.column(align=True)
        col.label(text='1  角色资源设置')
        col.prop(settings, 'no_resource_mode')
        if settings.no_resource_mode:
            _wrapped(col, context, '纯 PMX 免资源模式：无需 JSON 或 DNMA 贴图，直接按原模型贴图/UV 与质感预设生成仿绝区零渲染。', 'INFO', limit=4)
        else:
            _wrapped(col, context, '选这个角色的游戏资源文件夹（里面要有 Materials 和 Textures，放着材质 JSON 与贴图）。', 'INFO', limit=4)
            col.prop(settings, 'resource_dir', text='', icon='FILE_FOLDER')
            col.prop(settings, 'use_shared_mapping')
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
        if new_root is not None:
            big.operator('zzz_toon.run', text='3  配置并加入当前场景', icon='ADD')
        else:
            big.operator('zzz_toon.run', text='3  一键配置并渲染', icon='RENDER_STILL')
        if not context.scene.get('zzz_run') and any(sc != context.scene and sc.get('zzz_run') for sc in bpy.data.scenes):
            layout.operator('zzz_toon.join_scene', icon='ADD')
        _draw_status(layout, context, settings)
        _wrapped(layout, context, '部件发黑：先在「材质映射」关掉 + 层，或改「保留MMD原材质」（详见「高级与回退」）。', 'INFO', limit=3)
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

        box_param = layout.box()
        box_param.label(text='描边、皮肤平滑与镀铬', icon='MODIFIER')
        col = box_param.column(align=True)
        col.prop(settings, 'outline_scale')
        col.prop(settings, 'skin_smooth')
        if settings.skin_smooth:
            col.prop(settings, 'skin_smooth_strength', slider=True)
        col.prop(settings, 'show_unproven_overlays')
        col.separator(factor=.3)
        col.prop(settings, 'chrome_hue')
        col.prop(settings, 'chrome_sat')
        col.prop(settings, 'chrome_val')
        hint = box_param.box()
        hint.label(text='头发或部位发黑排查', icon='INFO')
        _wrapped(hint, context,
                 '①名字带 + 的重复层：在「材质映射」单独取消勾选；②不带 + 仍发黑：改选「保留MMD原材质」。上方「显示未证明的加法叠层」为全部 + 层一键开关。',
                 'NONE', limit=4)

        box_disk = layout.box()
        box_disk.label(text='输出保留与运行选项', icon='DISK_DRIVE')
        col_d = box_disk.column(align=True)
        col_d.prop(settings, 'keep_runs')
        col_d.prop(settings, 'rollback_archives')
        col_d.prop(settings, 'carry_slot_tweaks')
        box_disk.use_property_split = False
        box_disk.operator('zzz_toon.run', text='仅配置，不渲染', icon='MATERIAL').render = False

        layout.use_property_split = False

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

        upd_box = layout.box()
        upd_row = upd_box.row(align=True)
        upd_row.label(text='插件版本 v' + _addon_version(), icon='URL')
        upd_row.operator('zzz_toon.check_update', text='检查更新', icon='FILE_REFRESH')
        upd_info = update_check.get_state()
        if upd_info.get('message'):
            _wrapped(upd_box, context, upd_info['message'],
                     'INFO' if upd_info.get('status') != 'error' else 'ERROR', limit=3)
        if upd_info.get('status') == 'update_available':
            op = upd_box.operator('wm.url_open', text='前往下载 v' + upd_info['latest'], icon='IMPORT')
            op.url = upd_info.get('url') or update_check.RELEASES_URL
        _wrapped(layout, context, '背面剔除按 PMX/JSON 推断，异常请自行检查。不含角色模型、贴图或游戏 JSON。', 'INFO', limit=6)
