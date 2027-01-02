# SPDX-License-Identifier: GPL-3.0-or-later
"""多人同场成员生命周期管理：旧档升级、移出、恢复与共享刚体物理构建。"""
import json
from pathlib import Path
import bpy
from .core import characters, queries, transaction, validation
from .mmd import mmd_adapter
from .scene import renderer, renderer_rim, stage
from .workflow_helpers import (
    _dependencies,
    _existing,
    _live_checkpoints,
    _progress,
    _progress_end,
    _safe_write_json,
    _save_new,
    _set_checkpoint,
    _validate_member,
    sync_member_ui,
)


def upgrade_character_scene(context, destination):
    """Validate a legacy scene and save an upgraded copy without overwriting its source."""
    scene = context.scene
    if characters.REGISTRY in scene:
        raise RuntimeError('当前工程已经具备角色注册表')
    members = characters.list_characters(scene)
    if len(members) != 1 or members[0].error:
        raise RuntimeError('旧工程没有可唯一识别的角色')
    member = members[0]
    run = json.loads(member.root['zzz_run'])
    _existing(context, member.root, run['resource_dir'], run['outline_scale'], mode=run.get('mode'))
    destination = Path(destination).resolve()
    if destination.suffix.casefold() != '.blend' or destination.exists() or destination == Path(bpy.data.filepath).resolve():
        raise ValueError('请选择新的独立 .blend 文件')
    backup = destination.with_name(destination.stem + '_升级前.blend')
    checkpoint = transaction.checkpoint(backup, label='before_registry_upgrade')
    saved_root_id = member.root.get('zzz_char_id')
    saved_cp = scene.get('zzz_checkpoint')
    _, keep, cols = _dependencies(run)
    try:
        renderer.ensure_member_container(scene, member.root, member.owner, cols, keep)
        characters.commit_members(scene, members)
        renderer.sync_eye_layer(scene)
        _set_checkpoint(context, member.root, checkpoint['path'], scene=scene)
        artifact = _save_new(destination)
    except Exception:
        for key in (characters.REGISTRY, characters.SCENE_ID, characters.ACTIVE,
                    'zzz_member_root_' + member.char_id):
            if key in scene:
                del scene[key]
        if saved_root_id is None:
            if 'zzz_char_id' in member.root:
                del member.root['zzz_char_id']
        else:
            member.root['zzz_char_id'] = saved_root_id
        if saved_cp is not None:
            _set_checkpoint(context, member.root, saved_cp, scene=scene)
        raise
    return {'checkpoint': checkpoint, 'artifact': artifact, 'char_id': member.char_id}




def remove_character(context, char_id, output_dir=''):
    """Detach a joined render member while retaining the native MMD source and private data."""
    scene = context.scene
    member = characters.resolve_character(scene, char_id)
    others = tuple(other for other in characters.list_characters(scene) if other.char_id != char_id)
    if not others:
        raise RuntimeError('渲染场景至少需保留一名角色，不能移出最后一名成员')
    data = json.loads(member.root['zzz_run'])
    name = data.get('member_collection')
    container = member.root.get('zzz_member_collection')
    if container is None and name:
        container = scene.collection.children.get(name)
    if container is not None and scene.collection.children.get(container.name) != container:
        container = None
    if container is None or container.get('zzz_owner') != member.owner:
        raise RuntimeError('该成员含原始场景控制器，当前无法单独移出')
    if any(container in list(other.collection.children_recursive) for other in bpy.data.scenes if other != scene):
        raise RuntimeError('角色渲染集合被其它场景共用')
    if scene.get('zzz_range_scaled'):
        raise RuntimeError('请先还原当前场景的倍帧批次，再移出角色')
    world = scene.rigidbody_world
    if world is not None and (world.enabled or world.point_cache.is_baked):
        raise RuntimeError('刚体世界仍在运行或已烘焙，请先从副本处理物理')
    for one in (*others, member):
        if one.error:
            raise RuntimeError(one.error)
        _validate_member(context, one.root, json.loads(one.root['zzz_run']))
    layer = scene.view_layers.get(data.get('eye_layer') or 'Eye')
    if layer is None:
        raise RuntimeError('角色专属眼层缺失')
    _, output = transaction.new_run(output_dir)
    cp = transaction.checkpoint(output / '00_移出前完整回退.blend', label='before_member_removal')
    try:
        eye = queries.scene_compositor_tree(scene).nodes[characters.eye_node_name(scene, member.owner)]
        member.root['zzz_detached_eye_values'] = json.dumps({
            name: eye.inputs[name].default_value for name in validation.editable_inputs_spec(eye.node_tree)
            if eye.inputs.get(name) is not None and not eye.inputs[name].is_linked
        })
        renderer_rim.unbind_member_eye(scene, member.owner, layer)
        if world is not None:
            objects = set(container.all_objects)
            for col in (world.collection, world.constraints):
                if col is not None:
                    for obj in list(col.objects):
                        if obj in objects:
                            col.objects.unlink(obj)
        container.use_fake_user = True
        scene.collection.children.unlink(container)
        scene['zzz_compositor_digest'] = validation.digest(validation.graph_state(queries.scene_compositor_tree(scene)))
        if member.owner == scene.get('zzz_owner'):
            if 'zzz_fringe_raster' in scene:
                member.root['zzz_fringe_raster'] = scene['zzz_fringe_raster']
                del scene['zzz_fringe_raster']
            if 'zzz_look_profiles' in scene:
                member.root['zzz_look_profiles'] = scene['zzz_look_profiles']
                del scene['zzz_look_profiles']
        member.root['zzz_member_detached_from'] = scene[characters.SCENE_ID]
        member.root['zzz_detached_revision'] = member.revision
        active = scene.get(characters.ACTIVE)
        characters.commit_members(scene, others, active=active if active != char_id else None)
        renderer.sync_eye_layer(scene)
        if scene.get('zzz_char_shadow_iso'):
            from .scene import lighting
            lighting.sync_character_shadow_isolation(scene, True)
        new_active_id = scene.get(characters.ACTIVE)
        new_active = characters.resolve_character(scene, new_active_id) if new_active_id else others[0]
        render_layer = scene.view_layers.get('ViewLayer')
        with context.temp_override(scene=scene, view_layer=render_layer):
            for other in others:
                _validate_member(context, other.root, json.loads(other.root['zzz_run']))
            mmd_adapter.select_root(context, new_active.root)
        sync_member_ui(scene, new_active)
        _set_checkpoint(context, member.root, cp['path'], scene=scene)
        report = {'status': 'member_removed', 'output': str(output), 'char_id': char_id,
                  'checkpoint': cp, 'artifact': _save_new(output / '仿ZZZ渲染_移出角色.blend')}
        transaction.write_json(output / '移出角色报告.json', report)
        return report
    except Exception as exc:
        _safe_write_json(output / '移出失败_请文件回退.json', {'error': str(exc), 'checkpoint': cp})
        raise RuntimeError(f'{exc}\n完整回退文件: {cp["path"]}') from exc


def rejoin_character(context, scene, root, output_dir=''):
    """Relink the exact detached, guarded rig without creating new native slots."""
    current = characters.list_characters(scene)
    if (not current or len(current) >= 3 or any(member.error for member in current)
            or root.get('zzz_member_detached_from') != scene.get(characters.SCENE_ID)):
        raise RuntimeError('目标场景当前无法恢复此角色')
    data = json.loads(root['zzz_run'])
    owner = data['owner']
    container = root.get('zzz_member_collection') or bpy.data.collections.get(data.get('member_collection', ''))
    if (container is None or container.get('zzz_owner') != owner
            or any(container in list(other.collection.children_recursive) for other in bpy.data.scenes)):
        raise RuntimeError('保留的角色集合缺失或仍链接在其他场景')
    if root.mmd_root.is_built or scene.get('zzz_range_scaled'):
        raise RuntimeError('构建物理或倍帧后，须先还原至可安全恢复角色的工程状态')
    world = scene.rigidbody_world
    if world is not None and (world.enabled or world.point_cache.is_baked):
        raise RuntimeError('目标场景的物理仍在运行或已烘焙')
    if not validation.configured_graph_matches(scene, authored=True):
        raise RuntimeError('目标场景校验失败')
    eye_values = json.loads(root.get('zzz_detached_eye_values', '{}'))
    groups, keep, cols = _dependencies(data)
    _, output = transaction.new_run(output_dir)
    cp = transaction.checkpoint(output / '00_恢复成员前回退.blend', label='before_member_rejoin')
    previous_scene = context.scene
    prev_active = scene.get(characters.ACTIVE)
    prev_comp_digest = scene.get('zzz_compositor_digest')
    prev_detached_from = root.get('zzz_member_detached_from')
    prev_scene_cp = scene.get('zzz_checkpoint')
    prev_root_cp = root.get('zzz_checkpoint')
    render_layer = scene.view_layers.get('ViewLayer')
    if render_layer is None:
        raise RuntimeError('目标渲染场景缺少主视图层 ViewLayer')
    linked_container = False
    added_world_links = []
    created_eye_layer = None
    bound_eye = False
    moved_scene_keys = []
    committed = False
    try:
        scene.collection.children.link(container)
        linked_container = True
        if context.window:
            context.window.scene = scene
            context.window.view_layer = render_layer
        with context.temp_override(scene=scene, view_layer=render_layer):
            _, model = mmd_adapter.native()
            rig = model(root)
            if world is not None:
                if world.collection is None:
                    rbcol = bpy.data.collections.new('ZZZ_Bullet刚体_' + owner[:8])
                    scene.collection.children.link(rbcol)
                    world.collection = rbcol
                if world.constraints is None:
                    jtcol = bpy.data.collections.new('ZZZ_Bullet约束_' + owner[:8])
                    scene.collection.children.link(jtcol)
                    world.constraints = jtcol
                for items, collection in ((rig.rigidBodies(), world.collection), (rig.joints(), world.constraints),
                                          ((ob for ob in rig.temporaryObjects() if ob.rigid_body_constraint), world.constraints)):
                    for obj in items:
                        if obj.name not in collection.objects:
                            collection.objects.link(obj)
                            added_world_links.append((collection, obj))
            eye_layer_name = data.get('eye_layer') or 'Eye'
            eye_layer = renderer.member_eye_layer(scene, cols, container, eye_layer_name)
            created_eye_layer = eye_layer
            node = renderer_rim.bind_member_eye(scene, owner, eye_layer, previous_owner=current[-1].owner)
            bound_eye = True
            editable = validation.editable_inputs_spec(node.node_tree)
            for name, value in eye_values.items():
                validation._validate_editable_value(name, editable[name], value)
                node.inputs[name].default_value = value
            scene['zzz_compositor_digest'] = validation.digest(validation.graph_state(queries.scene_compositor_tree(scene)))
            if owner == scene.get('zzz_owner'):
                for key in ('zzz_look_profiles', 'zzz_fringe_raster'):
                    if key in root:
                        scene[key] = root[key]
                        del root[key]
                        moved_scene_keys.append(key)
            # Validate rejoined member and existing members BEFORE committing registry
            _validate_member(context, root, data)
            for person in current:
                _validate_member(context, person.root, json.loads(person.root['zzz_run']))
            new_member = characters.Character(root['zzz_char_id'], root, owner, root.get('zzz_detached_revision', 1))
            characters.commit_members(scene, (*current, new_member), active=new_member.char_id)
            committed = True
            renderer.sync_eye_layer(scene)
            if scene.get('zzz_char_shadow_iso'):
                from .scene import lighting
                lighting.sync_character_shadow_isolation(scene, True)
            del root['zzz_member_detached_from']
            _set_checkpoint(context, root, cp['path'], scene=scene)
            sync_member_ui(scene, new_member)
            mmd_adapter.select_root(context, root)
        report = {'status': 'member_rejoined', 'output': str(output), 'owner': owner, 'checkpoint': cp,
                  'artifact': _save_new(output / '仿ZZZ渲染_恢复角色.blend')}
        transaction.write_json(output / '恢复角色报告.json', report)
        return report
    except Exception as exc:
        try:
            if committed:
                characters.commit_members(scene, current, active=prev_active)
            if prev_detached_from is not None and 'zzz_member_detached_from' not in root:
                root['zzz_member_detached_from'] = prev_detached_from
            for key in moved_scene_keys:
                if key in scene:
                    root[key] = scene[key]
                    del scene[key]
            if bound_eye and created_eye_layer is not None:
                renderer_rim.unbind_member_eye(scene, owner, created_eye_layer)
            elif created_eye_layer is not None and scene.view_layers.get(created_eye_layer.name) == created_eye_layer:
                scene.view_layers.remove(created_eye_layer)
            if prev_comp_digest is None:
                if 'zzz_compositor_digest' in scene:
                    del scene['zzz_compositor_digest']
            else:
                scene['zzz_compositor_digest'] = prev_comp_digest
            for collection, obj in reversed(added_world_links):
                try:
                    if obj.name in collection.objects:
                        collection.objects.unlink(obj)
                except ReferenceError:
                    pass
            if linked_container and scene.collection.children.get(container.name) == container:
                container.use_fake_user = True
                scene.collection.children.unlink(container)
            if prev_scene_cp is not None:
                scene['zzz_checkpoint'] = prev_scene_cp
                if hasattr(scene, 'zzz_toon'):
                    scene.zzz_toon.checkpoint_path = prev_scene_cp
            if prev_root_cp is not None:
                root['zzz_checkpoint'] = prev_root_cp
            renderer.sync_eye_layer(scene)
        except Exception:
            pass
        if context.window and previous_scene != scene:
            context.window.scene = previous_scene
        _safe_write_json(output / '恢复角色失败.json', {'error': str(exc), 'checkpoint': cp})
        raise RuntimeError(f'{exc}\n完整回退文件: {cp["path"]}') from exc


def build_physics(context, output_dir=None, *, non_collision_distance_scale=1.5):
    scene = context.scene
    members = characters.list_characters(scene)
    if len(members) > 1:
        raise RuntimeError('多人场景共用一个刚体世界，请使用「构建全场角色物理」')
    _,rig,root,arm,_=mmd_adapter.selected(context)
    if 'zzz_run' not in root:raise RuntimeError('先完成通用渲染配置，再显式构建已导入的原生MMD物理')
    if root.get('zzz_physics_phase') in {'failed','building'}:raise RuntimeError('此前物理未完成，请打开最新02文件回退点')
    data=json.loads(root['zzz_run'])
    data,parts,rig,arm=_existing(context,root,data['resource_dir'],data['outline_scale'])
    if root.mmd_root.is_built:return {**mmd_adapter.validate_physics(context,rig,root,arm),'status':'already_built_noop'}
    if not list(rig.rigidBodies()) or not list(rig.joints()):raise RuntimeError('PMX未导入刚体关节；渲染仍可用，但不能凭空生成物理')
    output=Path(data['output']);target=output/'仿ZZZ渲染_含原生物理.blend'
    if target.exists():raise RuntimeError('物理输出已存在，拒绝覆盖')
    path=output/'02_原生物理构建前回退.blend';number=2
    while path.exists():path=output/('02_原生物理构建前回退_%03d.blend'%number);number+=1
    previous=root.get('zzz_checkpoint','');_set_checkpoint(context,root,str(path))
    try:cp=transaction.checkpoint(path,'before_native_physics')
    except Exception:_set_checkpoint(context,root,previous);raise
    report={'checkpoint':cp,'output':str(output)}
    try:
        root['zzz_physics_phase']='building';report.update(mmd_adapter.build_physics(context,rig,root,arm,parts,non_collision_distance_scale=non_collision_distance_scale))
        report['validation']=mmd_adapter.validate_physics(context,rig,root,arm);root['zzz_physics_phase']='built_saved'
        report['artifact']=_save_new(target);transaction.write_json(output/'原生物理构建报告.json',report);return report
    except Exception as exc:
        root['zzz_physics_phase']='failed';_set_checkpoint(context,root,cp['path'])
        report.update(status='failed_use_latest_checkpoint',error=str(exc),rollback_path=cp['path'])
        transaction.write_json(output/'原生物理构建失败_请打开最新02回退点.json',report)
        raise RuntimeError(str(exc)+'\n物理构建前完整回退: '+cp['path']) from exc

def _preflight_member_physics(scene, root, data):
    """Lightweight pre-build check; full mesh/shader/scene_gate verification runs once after build."""
    try:
        parts = characters.slot_parts(scene, data['owner'])
    except ValueError as exc:
        raise RuntimeError(f'{exc}，请使用原回退点') from exc
    _, model_type = mmd_adapter.native()
    rig = model_type(root)
    arm = rig.armature()
    if arm is None:
        raise RuntimeError('角色骨架缺失，请使用原回退点')
    return data, parts, rig, arm


def build_scene_physics(context, output_dir='', *, non_collision_distance_scale=1.5):
    """Explicit all-member native physics operation with one full rollback point."""
    scene = context.scene
    members = characters.list_characters(scene)
    if not members or any(member.error for member in members):
        raise RuntimeError('先完成并校验场景中的所有角色')
    world = scene.rigidbody_world
    if world is None or world.point_cache.is_baked:
        raise RuntimeError('目标缺少刚体世界或已有烘焙，请在可信副本中处理后重试')
    ready = []
    built_members = []
    skipped_no_physics = []
    for member in members:
        run = json.loads(member.root['zzz_run'])
        _, parts, rig, arm = _preflight_member_physics(scene, member.root, run)
        if member.root.get('zzz_physics_phase') in {'building', 'failed'}:
            raise RuntimeError(f'{member.label} 物理此前未完成，请使用 02 回退点')
        if member.root.mmd_root.is_built:
            built_members.append((member, rig, arm))
        elif list(rig.rigidBodies()) and list(rig.joints()):
            ready.append((member, parts, rig, arm))
        else:
            skipped_no_physics.append(member)
    if not ready:
        if not built_members:
            raise RuntimeError('当前场景没有包含原生刚体与关节的角色；渲染仍可用，但插件不会凭空生成物理')
        if not world.enabled:
            raise RuntimeError('刚体世界当前未启用，请打开最新 02 回退点重新构建全场物理')
        for member, rig, arm in built_members:
            mmd_adapter.validate_physics(context, rig, member.root, arm)
        return {
            'status': 'already_built_noop',
            'members': len(built_members),
            'skipped_no_physics': [m.label for m in skipped_no_physics],
        }
    if world.enabled:
        raise RuntimeError('当前已有物理在全场生效，请从未构建的完整副本执行本次操作')
    _, output = transaction.new_run(output_dir)
    _progress(context, 5, '保存物理构建前回退文件')
    cp = transaction.checkpoint(output / '02_全场原生物理构建前.blend', label='before_scene_physics')
    _set_checkpoint(context, None, cp['path'], scene=scene)
    if world.collection is None:
        rbcol = bpy.data.collections.new('ZZZ_Bullet刚体_' + members[0].owner[:8])
        scene.collection.children.link(rbcol)
        world.collection = rbcol
    if world.constraints is None:
        jtcol = bpy.data.collections.new('ZZZ_Bullet约束_' + members[0].owner[:8])
        scene.collection.children.link(jtcol)
        world.constraints = jtcol
    results = []
    try:
        total = max(1, len(ready))
        for idx, (member, parts, rig, arm) in enumerate(ready):
            _progress(context, 15 + int(60 * idx / total), f'构建原生物理 ({idx + 1}/{total}): {member.label}')
            root = member.root
            root['zzz_checkpoint'] = cp['path']
            root['zzz_physics_phase'] = 'building'
            result = mmd_adapter.build_physics(context, rig, root, arm, parts, verify_integrity=False,
                                               non_collision_distance_scale=non_collision_distance_scale)
            world.enabled = False
            results.append({'char_id': member.char_id, **result})
        world.enabled = True
        _progress(context, 80, '校验骨架、网格与物理完整性')
        physics_member_ids = {m.char_id for m, *_ in (*built_members, *ready)}
        for member in members:
            _, _, rig, arm = _validate_member(context, member.root, json.loads(member.root['zzz_run']))
            if member.char_id in physics_member_ids:
                mmd_adapter.validate_physics(context, rig, member.root, arm)
        for member, *_ in ready:
            member.root['zzz_physics_phase'] = 'built_saved'
        from .mmd import motion_60fps
        motion_60fps.clear_inspect_cache()
        _progress(context, 92, '保存含全场物理的工程')
        report = {'status': 'scene_physics_built', 'output': str(output), 'checkpoint': cp,
                  'members': results, 'skipped_no_physics': [m.label for m in skipped_no_physics],
                  'artifact': _save_new(output / '仿ZZZ渲染_全场物理.blend')}
        transaction.write_json(output / '全场物理报告.json', report)
        return report
    except Exception as exc:
        world.enabled = False
        for member, *_ in ready:
            if member.root.get('zzz_physics_phase') in {'building', 'built_saved'}:
                member.root['zzz_physics_phase'] = 'failed'
        _safe_write_json(output / '全场物理失败.json', {'error': str(exc), 'checkpoint': cp, 'members': results})
        raise RuntimeError(f'{exc}\n全场物理回退文件: {cp["path"]}') from exc
    finally:
        _progress_end(context)
