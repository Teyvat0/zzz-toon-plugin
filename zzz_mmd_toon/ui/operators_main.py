# SPDX-License-Identifier: GPL-3.0-or-later
"""扫描、配置/渲染、映射选择、回退与外部 LUT 加载操作。"""
import json
from pathlib import Path
import bpy
from bpy.props import BoolProperty, StringProperty
from .. import workflow
from ..core import transaction
from ..core.queries import scene_compositor_tree
from ..mapping import resources, user_mapping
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


class ZZZ_OT_scan(bpy.types.Operator):
    bl_idname = 'zzz_toon.scan'
    bl_label = '扫描材质 / 自动映射'
    bl_description = '只读扫描所选 MMD 与资源，保留所有 JSON 状态，不按主贴图合并'

    def execute(self, context):
        settings = context.scene.zzz_toon
        try:
            mode = 'PMX_STYLIZED' if settings.no_resource_mode else 'GAME_JSON'
            state.populate(settings, workflow.scan(context, settings.resource_dir, mode=mode, force=True))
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
                state.populate(settings, workflow.scan(context, settings.resource_dir, mode=mode))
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
                names = {r.slot: r.source_name for r in settings.rows}
                path = user_mapping.save(bpy.path.abspath(raw_dir), state.mapping(settings), names)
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
    bl_description = '开启或关闭 3D 视口的实时合成器预览（用于实时查看 3D LUT / Bloom / 屏幕边缘光）'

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
    bl_description = '配置前可选预处理：从同角色参考 FBX 投射平滑描边法线、逐顶点描边粗细/深度偏移及 UV2/UV3 到当前 PMX（不改变原渲染法线）'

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
