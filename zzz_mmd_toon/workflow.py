# SPDX-License-Identifier: GPL-3.0-or-later
"""通用无角色白名单的仿ZZZ渲染主流程编排器；保持原生 MMD 数据块与 Morph 完整无损。"""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import bpy
import numpy as np
from . import application
from .core import characters, dependencies, queries, scan_cache, transaction, ui_hooks, validation
from .mapping import auto_mapping, common, pmx_classify, resources, user_mapping
from .mmd import game_bridge, mmd_adapter, normal_audit
from .scene import compositor_post, renderer, renderer_rim, stage, stage_presets
from .shader import fringe_depth, hair_shadow, materials, outline_geometry, viewport_preview

from .workflow_helpers import (
    ROLE_SET,
    _PROGRESS_ACTIVE,
    _SCAN_CACHE,
    _apply,
    _chrome_hsv,
    _dependencies,
    _disk_policy,
    _existing,
    _file_stamp,
    _has_id_animation,
    _inherit_source_vmd_camera_and_range,
    _inherit_ui,
    _live_checkpoints,
    _mapping,
    _mapping_digest,
    _phase,
    _preflight_meshes,
    _progress,
    _progress_end,
    _render,
    _render_checked,
    _resource_path,
    _resource_stamp,
    _safe_write_json,
    _save_new,
    _scan_cache_clear,
    _scan_cache_get,
    _scan_cache_put,
    _scan_signature,
    _set_checkpoint,
    _validate_member,
    material_slot_signature,
    sync_member_ui,
)
from .workflow_members import (
    _preflight_member_physics,
    build_physics,
    build_scene_physics,
    rejoin_character,
    remove_character,
    upgrade_character_scene,
)

VERSION = '0.9.7.1'


def scan(context, resource_dir='', *, mode='GAME_JSON', force=False, use_shared_mapping=True):
    dependencies.invalidate_image_cache()
    mode = 'PMX_STYLIZED' if mode == 'PMX_STYLIZED' else 'GAME_JSON'
    selection = mmd_adapter.selected(context)
    _, _, root, arm, meshes = selection
    source = mmd_adapter.original_materials(meshes)
    dir_arg = '' if mode == 'PMX_STYLIZED' else _resource_path(resource_dir)
    signature = _scan_signature(selection, dir_arg, mode, source)
    draft = root.get('zzz_mapping_draft')
    if signature is not None:
        signature += (use_shared_mapping, draft)
    if not force:
        cached = _scan_cache_get(signature)
        if cached is not None:
            return cached
    else:
        _scan_cache_clear()
    # On a miss or an explicit scan the live image may have been painted or
    # reloaded without changing its filepath or disk stamp.
    common._THUMB_CACHE.clear()
    plan = auto_mapping.plan(source, meshes, arm, dir_arg, mode=mode)
    plan.update(root=root.name, arm=arm.name, mode=mode)
    plan.setdefault('warnings', [])
    plan.setdefault('errors', [])
    plan.setdefault('slot_errors', [])
    plan.setdefault('rows', [])
    # ZZZ_E2E_IGNORE_SAVED_MAPPING lets the automated E2E exercise the automatic
    # resolver even on a machine that still has an old manual choice saved.
    if mode == 'GAME_JSON' and plan['rows'] and os.environ.get('ZZZ_E2E_IGNORE_SAVED_MAPPING') != '1':
        newly_kept = {row['slot'] for row in plan['rows'] if not row.get('keep_original')}
        if use_shared_mapping:
            user_mapping.apply_saved(plan)
        if draft:
            try:
                local = json.loads(draft)
            except (ValueError, TypeError):
                local = {'error': '角色自己的映射记录损坏'}
            user_mapping.apply_saved(
                plan,
                data=local if isinstance(local, dict) else {'error': '角色映射记录无效'},
                source_label='角色映射草稿',
            )
        rows = [row for row in plan['rows'] if row['slot'] in newly_kept and row.get('keep_original')]
        auto_mapping.scan_source_alpha(rows, [source[row['slot']] for row in rows], meshes)
    plan['warnings'].extend(normal_audit.audit(meshes, source, plan['rows']))
    if len(root.mmd_root.material_morphs):
        plan['warnings'].append('保留原材质ID和原生Morph链；Diffuse/Alpha接入游戏着色，其他参数等效性不作保证。')
    # A strict MME archive decision depends on all authored UVs, weights,
    # shape keys and Morph targets. Re-prove it before every automatic reuse.
    if any(row.get('effect_policy') == 'MME_DUPLICATE_OFF' for row in plan['rows']):
        _scan_cache_clear()
    else:
        _scan_cache_put(signature, plan)
    if mode == 'GAME_JSON' and plan.get('resource_dir') and not fatal_dir_error(plan):
        try:
            from .mapping import dir_memory
            fp = dir_memory.model_fingerprint(meshes, plan.get('material_names') or [])
            dir_memory.remember(fp, plan['resource_dir'])
        except Exception:
            pass
    return plan


def fatal_dir_error(plan):
    return any(e not in set(plan.get('slot_errors', [])) for e in plan.get('errors', []))




def run(context, resource_dir='', output_dir='', render=True, mapping=None, outline_scale=1.,
        samples=32, resolution=960, eye_opacity=None, brow_opacity=None, mode='GAME_JSON',
        stage_preset=None, aspect_ratio=None, light_preset=None, floor_collider=None,
        stage_options=None, *, target_scene=None, use_shared_mapping=True):
    mode = 'PMX_STYLIZED' if mode == 'PMX_STYLIZED' else 'GAME_JSON'
    if not .05<=float(outline_scale)<=5 or not 1<=int(samples)<=1024 or not 128<=int(resolution)<=4096:
        raise RuntimeError('描边/采样/分辨率超出安全范围')
    for _val in (eye_opacity, brow_opacity):
        if _val is not None and not (math.isfinite(float(_val)) and 0. <= float(_val) <= 1.):
            raise RuntimeError('眼透/眉透参数超出安全范围')
    renderer.preflight()
    # Native save_pre compatibility handlers can change IDs even for copy=True.
    # Reject their ambiguous/legacy inputs before creating any rollback file.
    transaction.material_save_state()
    _,rig,root,arm,meshes=mmd_adapter.selected(context)
    joining = target_scene is not None
    members = ()
    if joining:
        if not compositor_post.is_comp_v5():
            raise RuntimeError('多人合拍需要 Blender 5.3 的原生合成器')
        if 'zzz_run' in root:
            if root.get('zzz_member_detached_from') == target_scene.get(characters.SCENE_ID) and root.get('zzz_member_detached_from'):
                return rejoin_character(context, target_scene, root, output_dir)
            member = characters.resolve_root(target_scene, root)
            data = json.loads(member.root['zzz_run'])
            render_layer = target_scene.view_layers.get('ViewLayer')
            if render_layer is None:
                raise RuntimeError('目标渲染场景缺少主视图层 ViewLayer')
            with context.temp_override(scene=target_scene, view_layer=render_layer):
                _validate_member(context, root, data)
            return {'status': 'already_configured_noop', 'owner': member.owner,
                    'output': data['output'], 'image': None, 'checkpoint': {'path': root.get('zzz_checkpoint', '')}}
        if 'zzz_run' in root or root.get('zzz_phase') or root.mmd_root.is_built:
            raise RuntimeError('加入需要未配置且未构建物理的原生 MMD 根')
        members = characters.list_characters(target_scene)
        if not members or len(members) >= 3 or any(member.error for member in members):
            raise RuntimeError('目标必须是有效渲染场景，最多支持三名角色')
        render_layer = target_scene.view_layers.get('ViewLayer')
        if render_layer is None:
            raise RuntimeError('目标渲染场景缺少主视图层 ViewLayer')
        with context.temp_override(scene=target_scene, view_layer=render_layer):
            for member in members:
                _validate_member(context, member.root, json.loads(member.root['zzz_run']))
        if (context.scene.render.fps, context.scene.render.fps_base) != (
                target_scene.render.fps, target_scene.render.fps_base):
            raise RuntimeError('源与目标场景时基不同，请先核对动作时基')
        world = target_scene.rigidbody_world
        if world is not None and (world.enabled or world.point_cache.is_baked):
            raise RuntimeError('目标刚体世界正在求值或已烘焙，请先从独立副本加入角色')
    if 'zzz_run' in root:
        data,parts,rig,arm=_existing(context,root,resource_dir,outline_scale,mode=mode)
        if mapping is not None and _mapping_digest(mapping)!=_mapping_digest(data['mapping']):
            raise RuntimeError('配置已改变，请文件回退后重新配置')
        if eye_opacity is not None or brow_opacity is not None:
            comp_tree = queries.scene_compositor_tree(context.scene)
            et_node = comp_tree.nodes.get(characters.eye_node_name(context.scene, data['owner'])) if comp_tree else None
            if et_node is not None:
                if eye_opacity is not None and 'EyeOpacity' in et_node.inputs:
                    et_node.inputs['EyeOpacity'].default_value = float(eye_opacity)
                if brow_opacity is not None and 'BrowOpacity' in et_node.inputs:
                    et_node.inputs['BrowOpacity'].default_value = float(brow_opacity)
                comp_tree.update_tag()
        preset_key = (stage_options or {}).get('render_preset')
        if preset_key in {'PREVIEW', 'DANCE_60FPS'}:
            samples = context.scene.eevee.taa_render_samples
            resolution = None
        image=_render_checked(context.scene,root,data['output'],samples,resolution,aspect_ratio=aspect_ratio,context=context) if render else None
        return {'status':'already_configured_noop','owner':data['owner'],'output':data['output'],'image':image,'checkpoint':{'path':root.get('zzz_checkpoint','')}}
    if root.get('zzz_phase'):raise RuntimeError('此前配置未完成，请使用完整文件回退点')
    if (not joining or context.scene != target_scene) and (
            context.scene.get('zzz_motion_batch_v1') or context.scene.get('zzz_range_scaled')):
        raise RuntimeError('当前源场景存在未还原的 60fps 倍帧批次，请先在源场景「还原 30fps」后再配置/加入渲染场景')
    try:
        _progress(context,3,'扫描材质与资源')
        plan=scan(context,resource_dir,mode=mode,use_shared_mapping=use_shared_mapping)
        # Only resource-level problems block. Slots without proof keep their native MMD
        # material (reported), they never stop the character from being configured.
        fatal=[e for e in plan.get('errors',[]) if e not in set(plan.get('slot_errors',[]))]
        if fatal:
            raise RuntimeError('资源关联尚未完成：\n'+'\n'.join(fatal))
        rows=_mapping(plan,mapping)
        _preflight_meshes(context,root,arm,meshes)
        keep_runs,archives=_disk_policy(context)
        if joining and archives == 'NONE':
            raise RuntimeError('加入角色需要独立回退副本，请先启用此次回退点存档')
        owner,output=transaction.new_run(output_dir)
        dependencies.invalidate_image_cache()
        chrome_hsv=_chrome_hsv(context)
        from .shader import toon_build_npr53 as _npr53
        previous_chrome_hsv = _npr53.CHROME_HSV
        report={'version':VERSION,'render_policy':game_bridge.RENDER_POLICY,'owner':owner,'output':str(output),'profile':'universal-no-character-profile',
                'warnings':plan.get('warnings',[]),'plan':copy.deepcopy(rows),
                'limits':['Common game JSON/material-domain reconstruction, not exact game-shader reproduction','Native material separation verified by exact original-index provenance; original Material IDs retained',
                          'Missing required resources or unresolved material identities block configuration; inferred and optional unresolved bindings are reported','Native physics is separate, not baked or collision-free certified',
                          'Source/render scenes share model IDs; file checkpoint is authoritative']}
        report['disk']={'output':str(output),'keep_runs':keep_runs,'rollback_archives':archives,
                        'pruned':[]}
        _progress(context,20,'保存配置前回退文件')
        cp=(transaction.checkpoint(output/'00_配置前完整回退.blend') if archives!='NONE'
            else {'path':'','label':'before_prepare','skipped':'回退点存档已设为“不保存”'})
        report['checkpoint']=cp
        source_scene=context.scene
        _set_checkpoint(context,root,cp['path'],scene=target_scene if joining else source_scene)
        if joining and target_scene != source_scene:
            _set_checkpoint(context,root,cp['path'],scene=source_scene)
        saved=False
    except Exception:
        _progress_end(context)
        raise
    try:
        _npr53.CHROME_HSV = chrome_hsv
        # Native MMD material separation clears globally unused Mesh IDs. Do not
        # build a renderer depsgraph before that native cleanup has completed.
        print('ZZZ_STAGE native_separation_before_template', flush=True)
        source_materials=mmd_adapter.original_materials(meshes)
        try:
            from .mapping import dir_memory
            model_fp = dir_memory.model_fingerprint(meshes, plan.get('material_names') or [])
            root['zzz_model_fingerprint'] = model_fp
        except Exception:
            model_fp = ''
        # Native MMD Tools lazily assigns negative material IDs on first Morph
        # use. Do it explicitly via its own API after the full-file checkpoint,
        # so later normal binding is not mistaken for external corruption.
        module, _ = mmd_adapter.native()
        FnMaterial = __import__('importlib').import_module(module.__name__+'.core.material').FnMaterial
        id_initializations = []
        initialized_by_ptr = {}
        for material in source_materials:
            previous_id = int(material.mmd_material.material_id)
            assigned_id = FnMaterial(material).material_id
            if assigned_id != previous_id:
                rec = {'material':material.name,'before':previous_id,'after':assigned_id}
                id_initializations.append(rec)
                initialized_by_ptr[material.as_pointer()] = rec
        report['native_material_id_initializations'] = id_initializations
        # Mirror only IDs initialized by the native API into matching modern
        # targets. This is an explicit, reported ID initialization, not a legacy
        # pointer repair; save-pre preflight already rejected conflicting input.
        for target_root in bpy.data.objects:
            if getattr(target_root,'mmd_type',None)!='ROOT':continue
            for morph in target_root.mmd_root.material_morphs:
                for offset in morph.data:
                    material=offset.material_data
                    if material and material.as_pointer() in initialized_by_ptr:
                        record=initialized_by_ptr[material.as_pointer()]
                        if int(offset.material_id)!=record['before']:
                            raise RuntimeError('原生ID初始化后的Morph数值目标冲突；请使用00回退点')
                        offset.material_id=record['after']
        transaction.material_save_state()
        if joining:
            root['zzz_phase'] = 'preparing'
        else:
            _phase(source_scene, root, 'preparing')
        _progress(context,25,'按材质原生拆分网格')
        parts,prep=mmd_adapter.prepare_universal(context,rig,root,arm,meshes,owner)
        report['prepare']=prep
        _scan_cache_clear()
        material_targets = validation.digest(validation.material_targets(root))
        # Save a distinct post-separation / pre-shading rollback point, never
        # replace the authoritative complete pre-operation file.
        report['separated_checkpoint']=(transaction.checkpoint(output/'01_原生分材质_着色前回退.blend')
                                        if archives=='FULL' else {'path':'','label':'before_prepare','skipped':True})
        print('ZZZ_STAGE native_separation_verified_checkpoint_saved', flush=True)
        _progress(context,50,'创建渲染场景')
        container = None
        if joining:
            scene = target_scene
            sun = stage._current_sun(scene)
            if sun is None:
                raise RuntimeError('目标场景主光缺失')
            groups, keep, cols, controls, container, eye_layer = renderer.build_member(scene, owner, sun)
        else:
            scene,groups,keep,cols,controls=renderer.build(context,owner,eye_opacity=eye_opacity,brow_opacity=brow_opacity)
            eye_layer = scene.view_layers['Eye']
        print('ZZZ_STAGE renderer_appended_after_native_cleanup', flush=True)
        main_layer = scene.view_layers.get('ViewLayer')
        if main_layer is None:
            raise RuntimeError('渲染场景缺少主视图层 ViewLayer')
        if context.window:
            context.window.scene=scene;context.window.view_layer=main_layer
        with context.temp_override(scene=scene, view_layer=main_layer):
            report['physics']=renderer.attach_model(context, scene, rig, parts, rows, cols, controls, owner, source_scene,
                                                      container=container, eye_layer=eye_layer.name)
            if not joining:
                controls, container = renderer.group_initial_member(scene, owner, cols, controls, keep)
            row_by_slot={int(r['slot']):r for r in rows}
            face_parts=[ob for ob in parts.values() if row_by_slot[int(ob['zzz_source_slot'])]['role']=='face']
            report['head']=renderer.head_frame(context,arm,keep,controls,owner,face_parts=(face_parts if mode=='PMX_STYLIZED' else None))
            eye_parts = [ob for ob in parts.values()
                         if row_by_slot[int(ob['zzz_source_slot'])]['role'] == 'eye'
                         and not ob.hide_render]
            report['head']['viewport_eye_preview'] = viewport_preview.configure_eye_attributes(
                groups['LightHead'], scene, keep, eye_parts)
            model_scale=renderer.estimate_model_scale(parts) if mode=='PMX_STYLIZED' else 1.0
            compositor = queries.scene_compositor_tree(scene)
            eye_mix = compositor.nodes.get('ZZZ_EyeThrough') if compositor else None
            if not joining and eye_mix is not None and 'EyeDistance' in eye_mix.inputs:
                eye_mix.inputs['EyeDistance'].default_value = max(.005, min(5.0, .20 * model_scale))
            face_uv_anchor = plan.get('face_uv_anchor')
            if face_uv_anchor is None and mode == 'GAME_JSON':
                math_slots = {
                    int(r['slot']) for r in rows
                    if not r.get('keep_original') and (
                        r.get('math_face_sdf') or (r['role'] == 'face' and r.get('face_sdf_source') == 'MATH_SDF')
                    )
                }
                if math_slots:
                    try:
                        face_ptrs = {source_materials[s].as_pointer() for s in math_slots if 0 <= s < len(source_materials)}
                        face_uv_anchor = pmx_classify.detect_face_uv_anchor(list(parts.values()), face_ptrs)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).warning('face_uv_anchor 二次检测失败，回退默认落区', exc_info=True)
                        face_uv_anchor = None
            _progress(context,60,'构建游戏材质与描边')
            _src_ui = getattr(source_scene, 'zzz_toon', None)
            _skin_smooth = bool(getattr(_src_ui, 'skin_smooth', False)) if _src_ui is not None else False
            _skin_smooth_strength = float(getattr(_src_ui, 'skin_smooth_strength', 0.65)) if _src_ui is not None else 0.65
            _viewport_eye = bool(getattr(_src_ui, 'viewport_eye_preview', False)) if _src_ui is not None else False
            _fast_preview = bool(getattr(_src_ui, 'fast_preview', False)) if _src_ui is not None else False
            report['materials'],used_hashes=_apply(parts,source_materials,rows,groups,plan['resource_dir'],owner,outline_scale,root,mode=mode,face_uv_anchor=face_uv_anchor,model_scale=model_scale,camera=keep['Camera'],skin_smooth=_skin_smooth,skin_smooth_strength=_skin_smooth_strength)
            if all(hasattr(bpy.types, node) for node in _npr53.NPR53_REQUIRED_NODES):
                eligible_hair = []
                for ob in parts.values():
                    row = row_by_slot[int(ob['zzz_source_slot'])]
                    if row['role'] == 'hair' and not ob.hide_render and not application.is_transparent(row):
                        eligible_hair.append(ob)
                report['fringe'] = hair_shadow.configure(face_parts, eligible_hair, keep, owner, scene, model_scale, holder=root if joining else None)
            if mode == 'GAME_JSON':
                from .scene.look_profiles import material_cores

                radius = renderer.estimate_head_sphere(face_parts, keep, model_scale)
                for _, material, core in material_cores(scene, owner):
                    painted = core.inputs.get('Painted Hair')
                    if material.get('preview_role') == 'hair' and painted is not None and painted.is_linked:
                        core.inputs['Head Sphere'].default_value = radius
                report['head']['hair_radius'] = radius
            if validation.skeleton(arm)!=prep['skeleton'] or validation.mesh_state(parts)!=prep['mesh']:
                raise RuntimeError('渲染挂接意外改变原骨架/网格/UV/权重/形态键，请文件回退')
            if compositor_post.is_comp_v5():
                if joining:
                    for existing_member in members:
                        existing_run = json.loads(existing_member.root['zzz_run'])
                        _, existing_keep, existing_cols = _dependencies(existing_run)
                        renderer.ensure_member_container(scene, existing_member.root, existing_member.owner, existing_cols, existing_keep)
                    original = members[0]
                    original_run = json.loads(original.root['zzz_run'])
                    if original_run['version'] != VERSION and not original.root.get('zzz_member_shader'):
                        old_parts = characters.slot_parts(scene, original.owner)
                        renderer_rim.install_member_aovs(old_parts, original.owner)
                        renderer_rim.bind_member_eye(scene, original.owner, scene.view_layers['Eye'])
                        original.root['zzz_member_shader'] = validation.shader_state(old_parts)
                renderer_rim.install_member_aovs(parts, owner)
                eye_mix = renderer_rim.bind_member_eye(
                    scene, owner, eye_layer, previous_owner=members[-1].owner if joining else None,
                    eye_opacity=eye_opacity, brow_opacity=brow_opacity)
                eye_mix.inputs['EyeDistance'].default_value = max(.005, min(5.0, .20 * model_scale))
            if not joining:
                _progress(context,72,'自动取景')
                report['framing']=renderer.fit_camera(context,scene,keep['Camera'],parts,resolution,aspect_ratio=aspect_ratio)
            mmd_adapter.show_complete_rig(root,arm);mmd_adapter.select_root(context,root)
            # Retention is deliberately broader than current-render admission: hidden
            # MME parts and disconnected native sources stay portable when valid.
            report['retained_images']=dependencies.pack_retained_images(parts)
            if validation.digest(validation.material_targets(root)) != material_targets:
                raise RuntimeError('着色挂接意外改变原生材质Morph目标，请文件回退')
            _progress(context,80,'校验网格/材质/着色未被改动')
            report['gate']=validation.scene_gate(scene,parts,groups,keep,cols,root,arm,eye_layer=eye_layer.name)
            data={'version':VERSION,'mode':mode,'mesh_guard_schema':validation.MESH_GUARD_SCHEMA,'render_policy':game_bridge.RENDER_POLICY,'owner':owner,'output':str(output),'scene':scene.name,'resource_dir':plan['resource_dir'],
                  'model_fingerprint':model_fp,
                  'resource_hashes':used_hashes,'retained_images':report['retained_images'],'outline_scale':float(outline_scale),'mapping':rows,
                  'skeleton':prep['skeleton'],'mesh':prep['mesh'],'shader':validation.shader_state(parts),
                   'material_targets':material_targets,
                  'checkpoint':cp['path'],'chrome_hsv':list(chrome_hsv),'compositor':validation.digest(validation.graph_state(queries.scene_compositor_tree(scene))),
                  'groups':{k:v.name for k,v in groups.items()},'keep':{k:v.name for k,v in keep.items()},'collections':{k:v.name for k,v in cols.items()}}
            data['eye_layer'] = eye_layer.name
            if container is not None:
                data['member_collection'] = container.name
                root['zzz_member_collection'] = container
            root['zzz_run'] = json.dumps(data, ensure_ascii=False)
            if source_scene is not None and source_scene != scene:
                root['zzz_source_scene'] = source_scene.name
                try:
                    raw_sources = scene.get('zzz_source_scenes')
                    known_sources = json.loads(raw_sources) if isinstance(raw_sources, str) else []
                    if not isinstance(known_sources, list):
                        known_sources = []
                except (ValueError, TypeError):
                    known_sources = []
                if source_scene.name not in known_sources:
                    known_sources.append(source_scene.name)
                scene['zzz_source_scenes'] = json.dumps(known_sources, ensure_ascii=False)
            if joining:
                scene['zzz_compositor_digest'] = data['compositor']
                _set_checkpoint(context, root, cp['path'], scene=scene)
                eff_samples, eff_resolution = scene.eevee.taa_render_samples, None
                for member in members:
                    _validate_member(context, member.root, json.loads(member.root['zzz_run']))
            else:
                scene['zzz_run'] = root['zzz_run']
                src_settings = getattr(source_scene, 'zzz_toon', None)
                src_show_overlays = getattr(src_settings, 'show_unproven_overlays', None) if src_settings is not None else None
                _set_checkpoint(context,root,cp['path'],scene=scene);_inherit_ui(scene,root,rows,plan['resource_dir'],output.parent,outline_scale,samples,resolution,eye_opacity=eye_opacity,brow_opacity=brow_opacity,mode=mode,stage_preset=stage_preset,aspect_ratio=aspect_ratio,light_preset=light_preset,floor_collider=floor_collider,stage_options=stage_options,chrome_hsv=chrome_hsv,show_unproven_overlays=src_show_overlays,skin_smooth=_skin_smooth,skin_smooth_strength=_skin_smooth_strength,viewport_eye_preview=_viewport_eye,fast_preview=_fast_preview)
                stage_opts = dict(stage_options or {})
                if stage_preset is not None or floor_collider is not None:
                    chosen_stage = stage_preset or stage_presets.DEFAULT_STAGE_PRESET
                    if chosen_stage != 'NONE' or floor_collider:
                        report['stage'] = stage.apply_stage(
                            context, scene, chosen_stage,
                            stage_color=stage_opts.get('stage_color'),
                            accent_color=stage_opts.get('stage_accent_color'),
                            shadow_strength=stage_opts.get('stage_shadow_strength'),
                            floor_collider=floor_collider,
                        )
                if light_preset is not None and light_preset != stage_presets.DEFAULT_LIGHT_PRESET:
                    report['light_mood'] = stage.apply_light_preset(scene, light_preset)
                framing_req = stage_opts.get('framing_preset')
                lens_req = stage_opts.get('camera_lens')
                if (framing_req and framing_req != stage_presets.DEFAULT_FRAMING_PRESET) or stage_opts.get('dof_enabled') or (lens_req is not None and abs(float(lens_req) - 50.0) > 1e-3):
                    report['framing'] = stage.apply_camera_framing(
                        context, scene,
                        framing=framing_req,
                        aspect_ratio=aspect_ratio,
                        lens=lens_req,
                        dof_enabled=stage_opts.get('dof_enabled'),
                        dof_fstop=stage_opts.get('dof_fstop'),
                        vmd_camera_yield=bool(stage_opts.get('vmd_camera_yield', False)),
                    )
                rp_req = stage_opts.get('render_preset')
                eff_samples = int(samples)
                eff_resolution = int(resolution)
                if rp_req in {'PREVIEW', 'DANCE_60FPS'}:
                    report['render_preset'] = stage.apply_render_preset(
                        scene, rp_req,
                        aspect_ratio=aspect_ratio,
                        video_format=stage_opts.get('video_format', stage_presets.DEFAULT_VIDEO_FORMAT),
                    )
                    eff_samples = int(getattr(scene.eevee, 'taa_render_samples', eff_samples))
                    eff_resolution = None
                else:
                    scene.eevee.taa_render_samples=eff_samples
                inherited_cam = _inherit_source_vmd_camera_and_range(source_scene, scene)
                if inherited_cam:
                    report['inherited_vmd_camera'] = inherited_cam
                scene.render.filepath=str(output/'仿ZZZ渲染_正面.png')
            if joining:
                root['zzz_phase'] = 'configured_saved'
            else:
                _phase(scene, root, 'configured_saved')
            new_member = characters.Character(owner, root, owner, 1)
            characters.commit_members(scene, (*members, new_member), active=owner)
            renderer.sync_eye_layer(scene)
            if joining and scene.get('zzz_char_shadow_iso'):
                from .scene import lighting
                lighting.sync_character_shadow_isolation(scene, True)
            if joining:
                from .scene import look_profiles

                look_profiles.save(scene, '__auto__', owner=owner)
                if hasattr(scene, 'zzz_toon'):
                    scene.zzz_toon.look_categories = {'material'}
                    sync_member_ui(scene, new_member)
            elif getattr(scene, 'zzz_toon', None) is not None:
                from .scene import look_profiles

                look_profiles.save(scene, '__auto__', owner=owner)
            if getattr(getattr(scene, 'zzz_toon', None), 'carry_slot_tweaks', True):
                snap = None
                raw_tweaks = root.get('zzz_saved_slot_tweaks')
                if raw_tweaks:
                    try:
                        snap = json.loads(raw_tweaks) if isinstance(raw_tweaks, str) else dict(raw_tweaks)
                    except (ValueError, TypeError):
                        snap = None
                if not snap and model_fp:
                    try:
                        from .mapping import dir_memory
                        snap = dir_memory.recall_slot_tweaks(model_fp) or None
                    except Exception:
                        snap = None
                if snap:
                    try:
                        from .scene import look_profiles
                        carried = look_profiles.carry_material_tweaks(scene, snap, owner=owner)
                        if carried:
                            report['carried_slot_tweaks'] = carried
                    except (ValueError, TypeError):
                        pass
        report['artifact'] = _save_new(output/'仿ZZZ渲染_通用配置.blend')
        saved = True
        try:
            report['disk']['pruned'] = transaction.prune_runs(output.parent, keep_runs, _live_checkpoints())
        except OSError as exc:
            report['warnings'].append('清理旧输出失败：' + str(exc))
        report['mapping']=rows;report['status']='pass_configured';transaction.write_json(output/'配置验证报告.json',report)
        if render:_progress(context,92,'渲染中')
        report['image']=_render_checked(scene,root,output,eff_samples,eff_resolution,aspect_ratio=aspect_ratio) if render else None
        report['status']='pass_configured_rendered' if render else 'pass_configured';transaction.write_json(output/'配置验证报告.json',report)
        return report
    except Exception as exc:
        if not saved:
            if joining:
                root['zzz_phase'] = 'configuration_failed'
            else:
                _phase(context.scene,root,'configuration_failed')
                if source_scene != context.scene:
                    source_scene['zzz_phase'] = 'configuration_failed'
            if context.window and context.scene != source_scene:
                try:
                    context.window.scene = source_scene
                except ReferenceError:
                    pass
        report.update(status='render_failed_config_saved' if saved else 'failed_use_file_checkpoint',error=str(exc),traceback=__import__('traceback').format_exc(),rollback_path=cp['path'])
        _safe_write_json(output/'配置失败_请文件回退.json',report)
        raise RuntimeError(str(exc)+'\n完整回退文件: '+cp['path']) from exc
    finally:
        _npr53.CHROME_HSV = previous_chrome_hsv
        _progress_end(context)


