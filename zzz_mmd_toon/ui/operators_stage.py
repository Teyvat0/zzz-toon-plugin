# SPDX-License-Identifier: GPL-3.0-or-later
"""程序化舞台、相机构图、灯光预设、渲染预设与 60fps 倍帧操作。"""
from pathlib import Path
import bpy
from bpy.props import FloatProperty, StringProperty
from ..core.ui_hooks import _POPULATING, clear_panel_cache
from ..mmd import mmd_adapter, motion_60fps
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
            clear_panel_cache()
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
            clear_panel_cache()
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
    bl_description = '一键设置当前主光角度/颜色与屏幕边缘光、Bloom 氛围（简单说：一键换打光和整体辉光感觉）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene and context.scene.get('zzz_owner'))

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            stage.apply_light_preset(context.scene, settings.light_preset)
            clear_panel_cache()
            self.report({'INFO'}, '已应用灯光氛围: ' + settings.light_preset)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_optimize_render(bpy.types.Operator):
    bl_idname = 'zzz_toon.optimize_render'
    bl_label = '一键提速 · 眼透层与阴影池'
    bl_description = ('精简眼透层集合，保留原有采样，2048 MB 阴影池改为 1024 MB。'
                      '眼眉光照可能略有变化，阴影缺失时请撤销（简单说：一键给老工程精简眼透层并减半阴影显存占用，更快更省显存）')
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = context.scene
        return bool(scene and scene.get('zzz_owner') and scene.render.engine == 'BLENDER_EEVEE'
                    and scene.render.image_settings.file_format != 'OPEN_EXR_MULTILAYER'
                    and not bpy.app.is_job_running('RENDER'))

    def execute(self, context):
        from ..scene import renderer
        from ..core.constants import MANAGED_EYE_SAMPLES_PROP
        scene = context.scene
        settings = scene.zzz_toon
        # 旧工程保留跟随主层的采样，已受管的 16 采样不主动抬高。
        managed = any(layer.get(MANAGED_EYE_SAMPLES_PROP) == layer.samples
                      for layer in scene.view_layers
                      if layer.name == 'Eye' or layer.name.startswith('ZZZ_Eye_'))
        previous = _POPULATING[0]
        _POPULATING[0] = True
        try:
            if not managed:
                settings.eye_layer_limit_samples = False
            settings.eye_layer_optimize = True
        finally:
            _POPULATING[0] = previous
        changed = renderer.sync_eye_layer(scene)
        if scene.eevee.shadow_pool_size == '2048':
            scene.eevee.shadow_pool_size = '1024'
        clear_panel_cache()
        scene.update_tag()
        self.report({'INFO'}, f'眼透层更新 {changed} 处，阴影池 {scene.eevee.shadow_pool_size} MB')
        return {'FINISHED'}


class ZZZ_OT_apply_render_preset(bpy.types.Operator):
    bl_idname = 'zzz_toon.apply_render_preset'
    bl_label = '应用出图预设'
    bl_description = '同步应用分辨率、画幅、采样、帧率与 EEVEE 轻量化性能参数（简单说：一键切画质和出图流畅度档位）'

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
    bl_description = '将全部骨骼、表情 ShapeKey、材质动画与可选相机同步关键帧 ×2，并设场景为 60fps（带防重复锁与硬切保护）（简单说：把 30 帧舞蹈变丝滑 60 帧）'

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
    bl_description = '将已倍帧的关键帧、相机插值与场景帧率安全缩回原始 30fps（简单说：恢复回原来的 30 帧动作）'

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
    bl_description = '使用 Light Linking 排除外部灯光防角色过曝，并在 Eye 眼透视图层排除外部场景集合避免双倍渲染（简单说：挡掉房间杂灯避免发白，还能加快渲染）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = lighting.isolate_scene_lights(context.scene)
            clear_panel_cache()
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
    bl_description = '撤销插件添加的外部灯光排除关联与眼透视图层集合排除（简单说：恢复房间原来的打光设置）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = lighting.restore_scene_lights(context.scene)
            clear_panel_cache()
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
    bl_description = '将当前活动相机同步到全部仿ZZZ描边几何节点，重绑场景驱动器并修复异常全 1 深度偏移（简单说：换相机后点一下，让描边重新对准新镜头）'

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


class ZZZ_OT_merge_nla_to_actions(bpy.types.Operator):
    bl_idname = 'zzz_toon.merge_nla_to_actions'
    bl_label = '备份并合并 NLA 为标准 Action'
    bl_description = '先保存合并前回退副本，再将场景内 NLA 条带无损提升或采样烘焙为标准 Action，便于安全 60fps 倍帧（简单说：把锁住的动作轨道整理成普通动作，方便倍帧）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            res = motion_60fps.merge_nla_to_actions(
                context, include_camera=settings.motion_include_camera
            )
            motion_60fps.clear_inspect_cache()
            if res.get('status') == 'no_nla':
                self.report({'INFO'}, '当前场景没有可合并的 NLA 条带')
            else:
                msg = '已合并 %d 个 NLA 目标（提升 %d / 烘焙 %d）' % (
                    res.get('merged_holders', 0),
                    res.get('promoted', 0),
                    res.get('baked', 0),
                )
                if res.get('backup_path'):
                    msg += ' · 回退副本: %s' % Path(res['backup_path']).name
                self.report({'INFO'}, msg)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_clean_physics(bpy.types.Operator):
    bl_idname = 'zzz_toon.clean_physics'
    bl_label = '清理物理'
    bl_description = '自动清除旧刚体缓存并清理场景内全部已构建 MMD 角色的刚体物理（简单说：删掉旧物理，方便重新做）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = mmd_adapter.clean_scene_physics(context)
            motion_60fps.clear_inspect_cache()
            status = res.get('status')
            if status == 'nothing_to_clean':
                self.report({'INFO'}, '当前没有已构建物理的角色需要清理')
            elif status == 'cleaned':
                self.report({'INFO'}, '已清理 %d 位角色物理（耗时 %.1fs）' % (
                    res.get('cleaned_roles', 0), float(res.get('elapsed_sec', 0.0))))
            else:
                self.report({'WARNING'}, '物理清理未完全完成，请检查角色物理状态')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_bake_physics(bpy.types.Operator):
    bl_idname = 'zzz_toon.bake_physics'
    bl_label = '烘焙缓存'
    bl_description = '同步刚体缓存帧范围至当前场景帧范围，并烘焙全场景 MMD 物理缓存（简单说：提前算好整段舞蹈的裙摆头发飘动）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = mmd_adapter.bake_scene_physics(context)
            motion_60fps.clear_inspect_cache()
            msg = '刚体缓存烘焙完成（帧 %d–%d，耗时 %.1fs）' % (
                res.get('frame_start', context.scene.frame_start),
                res.get('frame_end', context.scene.frame_end),
                float(res.get('elapsed_sec', 0.0)),
            )
            if res.get('is_baked'):
                self.report({'INFO'}, msg)
            else:
                self.report({'WARNING'}, msg + '（未检测到已烘焙标记）')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_free_physics_bake(bpy.types.Operator):
    bl_idname = 'zzz_toon.free_physics_bake'
    bl_label = '清缓存'
    bl_description = '安全清除当前场景刚体世界的点缓存烘焙结果（简单说：删掉预存的物理结果，改动作前先点它）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            res = mmd_adapter.free_scene_physics_bake(context)
            motion_60fps.clear_inspect_cache()
            status = res.get('status')
            if status == 'no_world':
                self.report({'INFO'}, '当前场景无刚体世界缓存')
            elif status == 'freed':
                self.report({'INFO'}, '已清除刚体物理烘焙缓存')
            else:
                self.report({'INFO'}, '当前刚体缓存未处于烘焙状态')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
