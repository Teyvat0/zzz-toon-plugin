# SPDX-License-Identifier: GPL-3.0-or-later
"""舞台/构图/灯光出图预设面板与 60fps 舞蹈倍帧面板。"""
import bpy
from ..core import characters, ui_hooks
from ..mmd import mmd_adapter, motion_60fps
from ..scene import lighting, stage, stage_presets
from . import live_tune
from .panels_main import _wrapped

class ZZZ_PT_stage(bpy.types.Panel):
    bl_label = '舞台与出图'
    bl_idname = 'ZZZ_PT_stage'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '仿ZZZ渲染'
    bl_parent_id = 'ZZZ_PT_render'

    @characters.reuse_panel_members
    def draw(self, context):
        layout, settings, scene = self.layout, context.scene.zzz_toon, context.scene
        configured = lighting.group_for(scene) is not None and bool(scene.get('zzz_owner'))

        # 1. 舞台与地面
        box = layout.box()
        box.label(text='舞台与地面（可选）', icon='MESH_GRID')
        box.prop(settings, 'stage_preset', text='预设')
        if settings.stage_preset == 'ZZZ_SCROLLING_BG':
            row_col = box.row(align=True)
            row_col.prop(settings, 'stage_color', text='底色')
            row_col.prop(settings, 'stage_accent_color', text='点缀色')
        elif settings.stage_preset not in ('NONE', 'TRANSPARENT'):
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
            box.operator('zzz_toon.sync_outline_camera', text='同步当前相机到描边', icon='VIEW_CAMERA')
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
            box.prop(settings, 'prevent_inter_char_shadow')
            light_info = ui_hooks.panel_summary(
                context, 'lights', (scene.get('zzz_owner'), len(scene.objects),
                                    len(getattr(scene, 'view_layers', ())), scene.get('zzz_eye_excluded_cols')),
                lambda: lighting.inspect_scene_lights(scene))
            box.separator(factor=0.3)
            if light_info['external_total'] > 0 or light_info['eye_external_total'] > 0:
                if light_info['external_total'] > 0:
                    box.label(text='外部灯光: %d 盏（已隔离 %d）' % (
                        light_info['external_total'], light_info['isolated']), icon='OUTLINER_OB_LIGHT')
                if light_info['eye_external_total'] > 0:
                    box.label(text='眼透排除外部集合: %d / %d' % (
                        light_info['eye_external_excluded'], light_info['eye_external_total']), icon='RENDERLAYERS')
                row_ll = box.row(align=True)
                row_ll.operator('zzz_toon.isolate_scene_lights', text='隔离外部场景', icon='HIDE_ON')
                row_ll.operator('zzz_toon.restore_scene_lights', text='恢复', icon='HIDE_OFF')
            else:
                box.label(text='场景无外部杂灯', icon='CHECKMARK')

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
            box.operator('zzz_toon.optimize_render', icon='MODIFIER')


def _physics_summary(context, info):
    scene = context.scene
    cache = getattr(getattr(scene, 'rigidbody_world', None), 'point_cache', None)
    signature = (scene.get(characters.REGISTRY), len(scene.objects), info['physics_built'],
                 info['physics_baked'], getattr(cache, 'frame_start', info['frame_start']),
                 getattr(cache, 'frame_end', info['frame_end']))

    def read():
        status = mmd_adapter.inspect_physics_status(scene)
        if not status['total_rigids']:
            status['total_rigids'] = sum(1 for ob in scene.objects if getattr(ob, 'mmd_type', '') == 'RIGID_BODY')
        return status

    return ui_hooks.panel_summary(context, 'physics', signature, read)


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
            box.label(
                text='角色 %d 位（动作 %d）· 相机动作 %d' % (
                    info['role_count'], info['role_actions'], info['camera_actions']),
                icon='ACTION',
            )
            box.label(
                text='状态: 已倍帧 %d / 待处理 %d' % (info['scaled_actions'], info['unscaled_actions']),
                icon='CHECKMARK' if info['unscaled_actions'] == 0 else 'SORTTIME',
            )
        else:
            box.label(text='尚未检测到关键帧动作（可先导入人物与相机 VMD）', icon='INFO')
        if settings.motion_include_camera and info['total_actions'] and info['camera_actions'] == 0:
            box.label(text='未检测到相机动画（导完镜头 VMD 后可一起倍帧）', icon='CAMERA_DATA')
        if info['has_nla']:
            warn_nla = box.box()
            warn_nla.alert = True
            _wrapped(warn_nla, context, '检测到 NLA 条带：请合并为标准 Action，或导入 VMD 时取消勾选 Use NLA 再执行倍帧。', 'ERROR', limit=3)
            warn_nla.operator('zzz_toon.merge_nla_to_actions', text='备份并合并 NLA 为标准 Action', icon='NLA')
        elif info['physics_baked']:
            warn_bake = box.box()
            warn_bake.alert = True
            _wrapped(warn_bake, context, '刚体缓存已烘焙：请先清理物理烘焙后再倍帧。', 'ERROR', limit=3)
        elif info['timebase_mismatch']:
            warn_fps = box.box()
            warn_fps.alert = not info['has_batch']
            if info['has_batch']:
                _wrapped(warn_fps, context, '帧率被新导入的 VMD 改回 %dfps：点下方倍帧会自动同步回 60fps 并补倍新动作。' % info['fps'], 'INFO', limit=3)
            else:
                _wrapped(warn_fps, context, '当前场景为 %dfps（需标准 30fps）：请先在输出属性设回 30fps 或重新导入 VMD。' % info['fps'], 'ERROR', limit=3)
        special_warnings = info.get('special_bone_warnings') or ()
        if special_warnings:
            warn_bone = box.box()
            for msg in special_warnings[:3]:
                _wrapped(warn_bone, context, str(msg), 'INFO', limit=3)
        layout.prop(settings, 'motion_include_camera')
        row = layout.row(align=True)
        row.scale_y = 1.25
        row.operator('zzz_toon.scale_60fps', text='一键 30 → 60fps 倍帧', icon='PLAY')
        row.operator('zzz_toon.restore_30fps', text='还原 30fps', icon='REW')
        if info['physics_built']:
            warn = layout.box()
            warn.alert = True
            _wrapped(warn, context, '检测到已构建 MMD 物理：倍帧后请先点下方「清理物理」，再在 60fps 下「极速构建」并「烘焙缓存」！', 'ERROR', limit=4)

        pbox = layout.box()
        pbox.label(text='极速物理构建（替代 MMD Tools Build）', icon='PHYSICS')
        try:
            pstat = _physics_summary(context, info)
        except (ValueError, ReferenceError, RuntimeError) as exc:
            _wrapped(pbox, context, f'物理状态不可用，检查同场角色记录。{exc}', 'ERROR', limit=3)
            return
        rb_count = pstat['total_rigids']
        bake_label = '已烘焙(%d–%d)' % (pstat['cache_start'], pstat['cache_end']) if pstat['is_baked'] else '未烘焙'
        pbox.label(
            text='已构建 %d/%d 角色 · 刚体 %d · %s' % (
                pstat['built_roles'], pstat['roles'], rb_count, bake_label),
            icon='CHECKMARK' if (pstat['built_roles'] > 0 and pstat['is_baked']) else 'INFO',
        )
        prow = pbox.row(align=True)
        prow.prop(settings, 'physics_ncc_scale', text='倍率')
        prow.operator('zzz_toon.set_ncc_scale', text='0.8流畅',
                      depress=(abs(settings.physics_ncc_scale - 0.8) < 0.05)).scale = 0.8
        prow.operator('zzz_toon.set_ncc_scale', text='1.5完整',
                      depress=(abs(settings.physics_ncc_scale - 1.5) < 0.05)).scale = 1.5
        if rb_count > 400 and settings.physics_ncc_scale > 1.0:
            _wrapped(pbox, context, f'检测到 {rb_count} 个刚体，建议切「0.8流畅」倍率加速构建与烘焙。', 'INFO', limit=3)
        pbtn = pbox.row(align=True)
        pbtn.scale_y = 1.25
        pbtn.operator('zzz_toon.clean_physics', text='清理物理', icon='TRASH')
        pbtn.operator('zzz_toon.fast_build_physics', text='极速构建', icon='PHYSICS')
        pbtn_cache = pbox.row(align=True)
        pbtn_cache.operator('zzz_toon.bake_physics', text='烘焙缓存', icon='REC')
        pbtn_cache.operator('zzz_toon.free_physics_bake', text='清缓存', icon='X')
