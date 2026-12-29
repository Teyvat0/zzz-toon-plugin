# SPDX-License-Identifier: GPL-3.0-or-later
"""程序化舞台、相机构图、灯光预设、渲染预设与 60fps 倍帧操作。"""
import bpy
from bpy.props import FloatProperty, StringProperty
from ..core.ui_hooks import _POPULATING
from ..mmd import motion_60fps
from ..scene import lighting, stage, stage_presets
from ..shader import outline_geometry
from . import live_tune

class ZZZ_OT_apply_stage(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_stage'
    bl_label = '应用 / 刷新舞台'
    bl_description = '按当前舞台预设与配色刷新舞台地面、背景与可选防穿透地板'

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_owner'))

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

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_owner'))

    def execute(self, context):
        settings = context.scene.zzz_toon
        _POPULATING[0] = True
        try:
            settings.stage_preset = 'NONE'
        finally:
            _POPULATING[0] = False
        scene = context.scene
        try:
            if lighting.group_for(scene) is not None and scene.get('zzz_owner'):
                stage.apply_stage(context, scene, 'NONE', floor_collider=settings.floor_collider)
            else:
                stage.clear_stage(scene, keep_collider=True)
            self.report({'INFO'}, '已清空舞台预设')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_apply_framing(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_framing'
    bl_label = '应用构图 / 焦距'
    bl_description = '自动重新取景（全身 / 半身 / 面部特写 / 侧45°）或快速切换镜头焦距'

    framing: StringProperty(default='')
    lens: FloatProperty(default=0.0)

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_owner'))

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

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_owner'))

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

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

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
        try:
            res = stage.apply_render_preset(
                context.scene, key,
                aspect_ratio=settings.aspect_ratio,
                video_format=settings.video_format,
            )
            self.report({'INFO'}, '已应用 %s (%dx%d · %d采样 · %dfps)' % (
                stage_presets.RENDER_PRESETS[key]['label'],
                res['resolution'][0], res['resolution'][1], res['samples'], res['fps']))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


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
                if res.get('timebase_repaired'):
                    msg = '已将场景时基同步回 60fps（帧上限 %d）' % res['frame_end']
                else:
                    msg = '已倍帧 %d 个动作至 60fps（帧上限 %d）' % (res['scaled_actions'], res['frame_end'])
                    if res.get('skipped_already_scaled'):
                        msg += '（另有 %d 个已倍帧动作保持不变）' % res['skipped_already_scaled']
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
            if res['status'] == 'no_motion_batch':
                self.report({'INFO'}, '当前场景没有可还原的倍帧批次')
                return {'FINISHED'}
            self.report({'INFO'}, '已还原 %d 个动作至 %dfps（帧上限 %d）' % (
                res['restored_actions'], res['fps'], res['frame_end']))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_isolate_scene_lights(bpy.types.Operator):
    bl_idname = 'zzz_toon.isolate_scene_lights'
    bl_label = '隔离外部场景'
    bl_description = '使用 Light Linking 排除外部灯光防角色过曝，并在 Eye 眼透视图层排除外部场景集合避免双倍渲染'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = lighting.isolate_scene_lights(context.scene)
            msg = '已隔离 %d 盏外部灯光（保护 %d 个角色部件）' % (
                res['isolated'], res['character_meshes'])
            if res.get('eye_excluded'):
                msg += '，并在眼透视图层排除 %d 个外部集合' % res['eye_excluded']
            self.report({'INFO'}, msg)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_restore_scene_lights(bpy.types.Operator):
    bl_idname = 'zzz_toon.restore_scene_lights'
    bl_label = '恢复外部场景'
    bl_description = '撤销插件添加的外部灯光排除关联与眼透视图层集合排除'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = lighting.restore_scene_lights(context.scene)
            msg = '已恢复 %d 盏外部灯光关联' % res['restored']
            if res.get('eye_restored'):
                msg += '，并恢复 %d 个眼透外部集合' % res['eye_restored']
            self.report({'INFO'}, msg)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_sync_outline_camera(bpy.types.Operator):
    bl_idname = 'zzz_toon.sync_outline_camera'
    bl_label = '同步当前相机到描边'
    bl_description = '将当前活动相机同步到全部仿ZZZ描边几何节点，重绑场景驱动器并修复异常全 1 深度偏移'

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.camera)

    def execute(self, context):
        try:
            res = outline_geometry.sync_scene_camera(context.scene)
            msg = '已同步相机 %s 至 %d 个描边部件' % (res['camera'], res['synced_objects'])
            if res.get('zoffset_fixed'):
                msg += '（修正 %d 个异常深度偏移）' % res['zoffset_fixed']
            self.report({'INFO'}, msg)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
