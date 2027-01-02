# SPDX-License-Identifier: GPL-3.0-or-later
"""扫描、配置/渲染、映射选择、回退与外部 LUT 加载操作。"""
import json
from pathlib import Path
import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty
from .. import workflow
from ..core import characters, transaction, update_check
from ..core.queries import scene_compositor_tree
from ..mapping import resources
from ..mmd import fbx_transfer, mmd_adapter
from ..scene import compositor_post
from . import live_tune, state
from .live_tune import _comp_node
from .state import pending

class ZZZ_OT_find_resources(bpy.types.Operator):
    bl_idname = 'zzz_toon.find_resources'
    bl_label = '查找资源子目录'
    bl_description = '从已选目录中查找同时包含 Materials 和 Textures 的外观'
    candidate: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            candidates = resources.discover_resource_roots(bpy.path.abspath(settings.resource_dir))
        except (OSError, ValueError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if self.candidate in candidates:
            settings.resource_dir = self.candidate
            return {'FINISHED'}
        if len(candidates) == 1 and not self.candidate:
            settings.resource_dir = candidates[0]
            return {'FINISHED'}
        self.report({'WARNING'}, '资源目录已变化，请重新查找' if candidates else '找不到成对的 Materials 和 Textures')
        return {'CANCELLED'}

    def invoke(self, context, event):
        if self.candidate:
            return self.execute(context)
        try:
            base = Path(resources.normalize_root(bpy.path.abspath(context.scene.zzz_toon.resource_dir)))
            candidates = resources.discover_resource_roots(base)
        except (OSError, ValueError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if len(candidates) <= 1:
            return self.execute(context)

        def draw(menu, _context):
            menu.layout.operator_context = 'EXEC_DEFAULT'
            for path in candidates:
                label = str(Path(path).relative_to(base))
                menu.layout.operator('zzz_toon.find_resources', text=label, icon='FILE_FOLDER').candidate = path

        context.window_manager.popup_menu(draw, title='选择角色外观')
        return {'FINISHED'}


def _bound_scan(context, settings, mode, *, force=False):
    _, _, root, _, meshes = mmd_adapter.selected(context)
    if mode == 'GAME_JSON' and not str(settings.resource_dir or '').strip():
        try:
            from ..mapping import dir_memory
            mats = mmd_adapter.original_materials(meshes)
            names = [mmd_adapter.material_name(m) for m in mats]
            recalled = dir_memory.recall(dir_memory.model_fingerprint(meshes, names))
            if recalled:
                settings.resource_dir = recalled
        except Exception:
            pass
    plan = workflow.scan(context, settings.resource_dir, mode=mode, force=force,
                         use_shared_mapping=settings.use_shared_mapping)
    state.populate(settings, dict(plan, scan_root=root, scan_slots=workflow.material_slot_signature(meshes)))


class ZZZ_OT_join_scene(bpy.types.Operator):
    bl_idname = 'zzz_toon.join_scene'
    bl_label = '加入已有渲染场景'
    bl_description = '把当前选中的原生 MMD 角色加入到已配置好的渲染场景（最多 3 人同场）；保留原有舞台、相机、主光与后期设置，并在写入前生成完整回退点（简单说：往现有场景再加一位舞伴一起跳）'
    scene_name: StringProperty(name='目标渲染场景')

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        return bool(scene is not None and not scene.get('zzz_run')
                    and any(sc != scene and sc.get('zzz_run') for sc in bpy.data.scenes))

    def draw(self, context):
        self.layout.prop_search(self, 'scene_name', bpy.data, 'scenes')
        self.layout.label(text='当前所选 MMD 根会加入目标场景，并生成完整文件回退点。')

    def invoke(self, context, event):
        if not self.scene_name or self.scene_name not in bpy.data.scenes:
            targets = [sc.name for sc in bpy.data.scenes if sc != context.scene and sc.get('zzz_run')]
            if len(targets) == 1:
                self.scene_name = targets[0]
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            scene = bpy.data.scenes.get(self.scene_name)
            if scene is None:
                raise ValueError('请选择目标渲染场景')
            settings = context.scene.zzz_toon
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            _, _, root, _, meshes = mmd_adapter.selected(context)
            mapping = (state.mapping(settings) if settings.scan_root == root and settings.scan_mode == mode
                       and settings.scan_slots == workflow.material_slot_signature(meshes)
                       and settings.rows else None)
            report = workflow.run(context, settings.resource_dir, settings.output_dir, False,
                                  mapping=mapping, outline_scale=settings.outline_scale, mode=mode,
                                  eye_opacity=settings.eye_opacity, brow_opacity=settings.brow_opacity,
                                  target_scene=scene, use_shared_mapping=settings.use_shared_mapping)
            self.report({'INFO'}, '已加入角色，工程已另存至 ' + report['output'])
            return {'FINISHED'}
        except (RuntimeError, ValueError, OSError, ReferenceError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_select_member(bpy.types.Operator):
    bl_idname = 'zzz_toon.select_member'
    bl_label = '编辑角色'
    bl_description = '切换为当前编辑的角色：后续材质映射、眼透强度、刘海发影、面部补光与外观快照都将仅作用于此角色（简单说：点谁就单独调谁）'
    char_id: StringProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return bool(context.scene and characters.REGISTRY in context.scene)

    def execute(self, context):
        try:
            scene = context.scene
            member = characters.resolve_character(scene, self.char_id)
            main_layer = scene.view_layers.get('ViewLayer')
            if main_layer is not None:
                with context.temp_override(scene=scene, view_layer=main_layer):
                    mmd_adapter.select_root(context, member.root)
            else:
                mmd_adapter.select_root(context, member.root)
            scene[characters.ACTIVE] = member.char_id
            workflow.sync_member_ui(scene, member)
            settings = scene.zzz_toon
            settings.checkpoint_path = scene.get('zzz_checkpoint', '') or member.root.get('zzz_checkpoint', '')
            return {'FINISHED'}
        except (RuntimeError, ValueError, TypeError, KeyError, ReferenceError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_remove_member(bpy.types.Operator):
    bl_idname = 'zzz_toon.remove_member'
    bl_label = '移出角色并另存工程'
    bl_description = '将此角色从当前渲染场景安全移出并另存新工程（先生成完整回退点）；原始 MMD 模型与动作会完整保留，其余角色不受影响（简单说：暂时请出舞台，原模型不删还能恢复）'
    char_id: StringProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        if scene is None or characters.REGISTRY not in scene:
            return False
        try:
            return len(characters.list_characters(scene)) > 1
        except (ValueError, RuntimeError, ReferenceError):
            return False

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            result = workflow.remove_character(context, self.char_id, context.scene.zzz_toon.output_dir)
            self.report({'INFO'}, '角色已移出，可在成员列表中一键恢复 · ' + result['output'])
            return {'FINISHED'}
        except (RuntimeError, ValueError, OSError, ReferenceError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_rejoin_member(bpy.types.Operator):
    bl_idname = 'zzz_toon.rejoin_member'
    bl_label = '恢复已移出角色'
    bl_description = '将此前从当前渲染场景移出的角色重新接入，保留其原始材质、眼透设置与动作（先生成完整回退点）（简单说：把之前请出去的舞伴接回舞台）'
    char_id: StringProperty(options={'HIDDEN'})
    root_name: StringProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        if scene is None or characters.REGISTRY not in scene or not scene.get(characters.SCENE_ID):
            return False
        try:
            members = characters.list_characters(scene)
            return 0 < len(members) < 3 and not any(m.error for m in members)
        except (ValueError, RuntimeError, ReferenceError):
            return False

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            scene = context.scene
            scene_id = scene.get(characters.SCENE_ID)
            root = None
            for obj in bpy.data.objects:
                if getattr(obj, 'mmd_type', None) != 'ROOT':
                    continue
                if obj.get('zzz_member_detached_from') != scene_id:
                    continue
                if self.char_id and obj.get('zzz_char_id') == self.char_id:
                    root = obj
                    break
                if not self.char_id and self.root_name and obj.name == self.root_name:
                    root = obj
                    break
            if root is None:
                raise RuntimeError('找不到对应的已移出角色，可能已被删除或已恢复')
            report = workflow.rejoin_character(context, scene, root, scene.zzz_toon.output_dir)
            self.report({'INFO'}, f'角色「{root.name}」已恢复 · ' + report['output'])
            return {'FINISHED'}
        except (RuntimeError, ValueError, OSError, ReferenceError, KeyError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_scene_physics(bpy.types.Operator):
    bl_idname = 'zzz_toon.scene_physics'
    bl_label = '构建全场角色物理并另存'
    bl_description = '为同场所有原生 MMD 角色构建物理，共享 Bullet 时基，先保存完整回退点（简单说：一次算好全场角色的裙摆和头发飘动）'

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        if scene is None or characters.REGISTRY not in scene:
            return False
        try:
            return len(characters.list_characters(scene)) > 1
        except (ValueError, RuntimeError, ReferenceError):
            return False

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            report = workflow.build_scene_physics(
                context,
                context.scene.zzz_toon.output_dir,
                non_collision_distance_scale=context.scene.zzz_toon.physics_ncc_scale,
            )
            skipped = report.get('skipped_no_physics') or []
            base = '全场角色物理已就绪' if report['status'] == 'scene_physics_built' else '全场物理已构建'
            if skipped:
                base += '（已跳过无刚体/关节角色：' + '、'.join(skipped) + '）'
            self.report({'INFO'}, base)
            return {'FINISHED'}
        except (RuntimeError, ValueError, OSError, ReferenceError, KeyError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_set_ncc_scale(bpy.types.Operator):
    bl_idname = 'zzz_toon.set_ncc_scale'
    bl_label = '切换非碰撞距离倍率'
    bl_description = '切换 MMD 刚体非碰撞约束检测距离倍率（0.8 流畅 / 1.5 完整）（简单说：刚体多的复杂模型选 0.8 算得更快）'

    scale: FloatProperty(default=1.5, min=0.3, max=2.0)

    def execute(self, context):
        context.scene.zzz_toon.physics_ncc_scale = float(self.scale)
        return {'FINISHED'}


class ZZZ_OT_fast_build_physics(bpy.types.Operator):
    bl_idname = 'zzz_toon.fast_build_physics'
    bl_label = '一键极速构建物理'
    bl_description = '自动隔离无关场景集合并批量生成非碰撞约束，大幅提速 MMD 刚体构建（单人/多人通用）（简单说：更快更稳地做好裙摆头发物理）'

    @classmethod
    def poll(cls, context):
        return bool(context.scene)

    def execute(self, context):
        try:
            scale = float(context.scene.zzz_toon.physics_ncc_scale)
            res = mmd_adapter.fast_build_physics(context, non_collision_distance_scale=scale)
            from ..mmd import motion_60fps
            motion_60fps.clear_inspect_cache()
            if res['status'] == 'already_built_noop':
                msg = '物理已构建：%d 位角色 · %d 刚体 / %d 关节' % (res['roles'], res['rigids'], res['joints'])
            else:
                msg = '物理已就绪：%d 位角色 · %d 刚体 / %d 关节（倍率 %.2f，耗时 %.1fs），可直接烘焙缓存' % (
                    res['roles'], res['rigids'], res['joints'], res['ncc_scale'], res['elapsed_sec'])
            self.report({'INFO'}, msg)
            return {'FINISHED'}
        except (RuntimeError, ValueError, OSError, ReferenceError, KeyError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_scan(bpy.types.Operator):
    bl_idname = 'zzz_toon.scan'
    bl_label = '扫描材质 / 自动映射'
    bl_description = '只读扫描所选 MMD 与资源，保留所有 JSON 状态，不按主贴图合并（简单说：先检查模型各部位该用哪个材质，不改原模型）'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            _bound_scan(context, settings, mode, force=True)
            self.report({'INFO'}, settings.status.splitlines()[0])
            return {'FINISHED'}
        except Exception as exc:
            settings.status, settings.status_kind = str(exc), 'error'
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_run(bpy.types.Operator):
    bl_idname = 'zzz_toon.run'
    bl_label = '一键配置并渲染'
    bl_description = '自动扫描、文件备份、准备材质、灯光、描边、双层合成并渲染；不导入PMX、不重建物理（简单说：一键配好全部卡通效果并出图）'
    render: BoolProperty(default=True)

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            _, _, root, _, meshes = mmd_adapter.selected(context)
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            options = {k: getattr(settings, k) for k in ('resource_dir', 'output_dir', 'outline_scale', 'samples', 'resolution', 'eye_opacity', 'brow_opacity')}
            joining_current = bool(context.scene.get('zzz_run')) and 'zzz_run' not in root
            if joining_current:
                # 同场景直接加入的新角色使用干净的默认眼透，不继承既有角色当前的实时滑杆值
                options['eye_opacity'] = None
                options['brow_opacity'] = None
            if 'zzz_run' not in root and (
                not settings.rows or settings.scan_root != root or settings.scan_mode != mode
                or settings.scan_slots != workflow.material_slot_signature(meshes)
                or (mode == 'GAME_JSON' and settings.scan_directory != workflow._resource_path(settings.resource_dir))
            ):
                _bound_scan(context, settings, mode)
            todo = [r for r in settings.rows if pending(r)] if ('zzz_run' not in root and mode != 'PMX_STYLIZED') else []
            if todo and not settings.unmapped_ack:
                settings.unmapped_ack, settings.status_kind = True, 'warn'
                settings.status = ('有 %d 个材质槽没有映射（列表顶部红色）：\n' % len(todo)
                                   + '请为它们选JSON，或再点一次“一键配置并渲染”，忽略它们（保留MMD原材质）直接渲染。')
                self.report({'WARNING'}, '有 %d 个材质槽未映射；再点一次将忽略它们并渲染' % len(todo))
                return {'CANCELLED'}
            settings.unmapped_ack = False
            # Existing rows are checked when editing the same configured root.
            # When the user selected a different configured root directly in the
            # viewport (or changed the form for a new role), use that root's own
            # saved configuration instead of cross-contaminating it with the form.
            if 'zzz_run' in root:
                root_run = json.loads(root['zzz_run'])
                editing_same = (settings.scan_root == root)
                if not editing_same:
                    mode = root_run.get('mode', 'GAME_JSON')
                    options['resource_dir'] = root_run.get('resource_dir', '')
                    options['outline_scale'] = float(root_run.get('outline_scale', options['outline_scale']))
                    options['eye_opacity'] = None
                    options['brow_opacity'] = None
                    rows = None
                else:
                    rows = state.mapping(settings) if settings.rows else None
                    if characters.active_owner(context.scene) != root_run.get('owner'):
                        options['eye_opacity'] = None
                        options['brow_opacity'] = None
            else:
                rows = state.mapping(settings) if settings.rows else None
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
            result = workflow.run(context, mapping=rows, render=self.render, mode=mode,
                                  target_scene=(context.scene if joining_current else None),
                                  use_shared_mapping=settings.use_shared_mapping, **options)
            new = context.scene.zzz_toon
            # workflow inherits paths/mapping BEFORE saving the renderer scene.
            new.status = '完成：' + result['status'] + '\n输出：' + result['output']
            new.status_kind = 'done'
            new.checkpoint_path = root.get('zzz_checkpoint', '')
            self.report({'INFO'}, '角色已加入当前渲染场景；原工程回退点和验证报告已保留' if joining_current
                        else '仿ZZZ渲染完成；原工程回退点和验证报告已保留')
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
    bl_description = '仅限该槽自己提供的候选JSON；选择是用户决定，会如实标记（简单说：手动指定这一块用的游戏材质文件）'
    keep: BoolProperty(default=False)

    def execute(self, context):
        settings = context.scene.zzz_toon
        if not 0 <= settings.row_index < len(settings.rows):
            return {'CANCELLED'}
        row = settings.rows[settings.row_index]
        if self.keep:
            row.stem, row.keep_original, row.backend = '', True, 'MMD_ORIGINAL'
            try:
                ev = json.loads(row.evidence_json or '{}')
            except (ValueError, TypeError):
                ev = {}
            ev['math_face_sdf'] = False
            ev['builtin_face_sdf'] = ''
            row.evidence_json = json.dumps(ev, ensure_ascii=False)
        elif settings.choice:
            row.stem, row.keep_original, row.backend = settings.choice, False, 'GAME_JSON'
            try:
                ev = json.loads(row.evidence_json or '{}')
            except (ValueError, TypeError):
                ev = {}
            offered = next((c for c in (ev.get('choices') or []) if c.get('stem') == settings.choice), None)
            ev['math_face_sdf'] = bool(offered and offered.get('math_face_sdf'))
            ev['builtin_face_sdf'] = offered.get('builtin_face_sdf', '') if offered else ''
            row.evidence_json = json.dumps(ev, ensure_ascii=False)
        else:
            return {'CANCELLED'}
        row.user_selected = True
        settings.unmapped_ack = False
        try:
            storage = state.remember_mapping(settings)
            settings.status, settings.status_kind = '已选择，保存位置 · ' + (storage or '当前材质表'), 'info'
        except (RuntimeError, OSError, ValueError, TypeError) as exc:
            settings.status, settings.status_kind = '选择保存失败 · ' + str(exc), 'warn'
        return {'FINISHED'}


class ZZZ_OT_restore(bpy.types.Operator):
    bl_idname = 'zzz_toon.restore'
    bl_label = '打开完整文件回退点'
    bl_description = '重新打开备份 .blend，会放弃当前未保存改动；不是对象级假回滚（简单说：直接回到配置之前的备份工程）'

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        if scene is None or not hasattr(scene, 'zzz_toon'):
            return False
        return bool(scene.zzz_toon.checkpoint_path or scene.get('zzz_checkpoint', ''))

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            scene = getattr(context, 'scene', None)
            if scene is not None and scene.get('zzz_run') and getattr(getattr(scene, 'zzz_toon', None), 'carry_slot_tweaks', True):
                try:
                    from ..mapping import dir_memory
                    from ..scene import look_profiles
                    owner = characters.active_owner(scene)
                    if owner:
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
            path = context.scene.zzz_toon.checkpoint_path or context.scene.get('zzz_checkpoint', '')
            transaction.restore(path)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

class ZZZ_OT_load_lut(bpy.types.Operator):
    bl_idname = 'zzz_toon.load_lut'
    bl_label = '加载外部 3D LUT'
    bl_description = '安全加载并打包 1024×32 (.dds / .exr / .png) 外部 3D LUT 到合成器白名单槽位（简单说：导入你自己的电影调色滤镜表）'

    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.dds;*.exr;*.png;*.tga;*.hdr', options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        scene = getattr(context, 'scene', None)
        return _comp_node(scene, 'ZZZ_ToneLUT') is not None if scene is not None else False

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
            im = compositor_post.load_external_lut(self.filepath, scene.get('zzz_owner'))
            ext_node.image = im
            if hasattr(scene, 'zzz_toon'):
                scene.zzz_toon['_lut_want_external'] = False
            lut_node.inputs['Mode'].default_value = 2.0
            comp_tree = scene_compositor_tree(scene)
            if comp_tree is not None:
                comp_tree.update_tag()
            self.report({'INFO'}, '已加载并打包外部 LUT: ' + im.name)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class ZZZ_OT_toggle_viewport_compositor(bpy.types.Operator):
    bl_idname = 'zzz_toon.toggle_viewport_compositor'
    bl_label = '切换视口实时合成预览'
    bl_description = '开启或关闭 3D 视口的实时合成器预览（用于实时查看 3D LUT / Bloom / 屏幕边缘光）（简单说：在画面里直接看调色、发光和轮廓亮边）'

    def execute(self, context):
        space = getattr(context, 'space_data', None)
        shading = getattr(space, 'shading', None) if getattr(space, 'type', '') == 'VIEW_3D' else None
        if shading is None or not hasattr(shading, 'use_compositor'):
            self.report({'WARNING'}, '当前区域不是 3D 视口，或此 Blender 版本不支持视口实时合成预览')
            return {'CANCELLED'}
        if shading.use_compositor == 'DISABLED':
            shading.use_compositor = 'ALWAYS'
            if getattr(shading, 'type', '') != 'RENDERED':
                self.report({'INFO'}, '已开启视口实时合成预览；请切到渲染预览视图 (Rendered) 查看实时合成效果')
            else:
                self.report({'INFO'}, '已开启视口实时合成预览')
        else:
            shading.use_compositor = 'DISABLED'
            self.report({'INFO'}, '已关闭视口实时合成预览')
        return {'FINISHED'}


class ZZZ_OT_transfer_ref_fbx(bpy.types.Operator):
    bl_idname = 'zzz_toon.transfer_ref_fbx'
    bl_label = '投射参考 FBX 描边法线与顶点色'
    bl_description = '配置前可选预处理：从同角色参考 FBX 投射平滑描边法线、逐顶点描边粗细/深度偏移及 UV2/UV3 到当前 PMX（不改变原渲染法线）（简单说：借原版模型让描边更顺滑整齐）'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            _, _, root, _, _ = mmd_adapter.selected(context)
            fbx_path = bpy.path.abspath(settings.ref_fbx_path or '')
            info = fbx_transfer.transfer_from_fbx(context, root, fbx_path)
        except Exception as exc:
            settings.status, settings.status_kind = str(exc), 'error'
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        msg = (
            f"FBX 空间投射完成：法线 {info['smooth_normal_meshes']} 网格、"
            f"顶点色 {info['vertex_color_meshes']} 网格，缩放比 {info['scale_ratio']}"
        )
        settings.status, settings.status_kind = msg, 'done'
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class ZZZ_OT_check_update(bpy.types.Operator):
    bl_idname = 'zzz_toon.check_update'
    bl_label = '检查更新'
    bl_description = '异步检查 GitHub 是否有新版本（原域名超时时自动改走镜像源）'

    def execute(self, context):
        started = update_check.start_check(manual=True)
        info = update_check.get_state()
        if not started and info.get('status') == 'offline':
            self.report({'WARNING'}, info.get('message') or 'Blender 未允许在线访问')
            return {'CANCELLED'}
        self.report({'INFO'}, '正在后台检查更新…')
        return {'FINISHED'}


class ZZZ_OT_dismiss_update(bpy.types.Operator):
    bl_idname = 'zzz_toon.dismiss_update'
    bl_label = '忽略本次更新提示'
    bl_description = '在本次 Blender 会话中隐藏顶部的更新提醒'

    def execute(self, context):
        update_check.dismiss()
        return {'FINISHED'}
