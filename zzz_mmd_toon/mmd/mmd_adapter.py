# SPDX-License-Identifier: GPL-3.0-or-later
"""原生 MMD Tools 数据访问适配层：不自行导入 PMX，不重绑骨架或篡改权重。"""
from contextlib import contextmanager
import json
import time
import bpy
from ..core import characters, validation
from ..core.queries import head_bone
from .mesh_ops import indexed_children, native
from .native_split import separate


def selected(context, *, for_display=False):
    module, Model = native()
    active = context.view_layer.objects.active
    root = Model.findRoot(active) if active else None
    if root is None:
        roots = {Model.findRoot(o) for o in context.selected_objects}
        roots.discard(None)
        if len(roots) == 1:
            root = roots.pop()
    if root is None:
        raise RuntimeError('请在对象模式选择已导入模型的 MMD 根物体、骨架或网格')
    if context.mode != 'OBJECT':
        raise RuntimeError('请先切换对象模式')
    rig = Model(root)
    arm = rig.armature()
    if for_display and arm is not None and hasattr(type(arm), 'children_recursive'):
        # 与 MMD Tools 的模型网格筛选和先序遍历一致，避开逐节点查询 children。
        meshes = [ob for ob in arm.children_recursive if ob.type == 'MESH' and ob.mmd_type == 'NONE']
    else:
        meshes = list(rig.meshes())
    if not meshes:
        raise RuntimeError('所选 MMD 根节点没有模型网格')
    return module, rig, root, arm, meshes


def original_materials(meshes):
    result = []
    seen = set()
    for ob in meshes:
        for mat in ob.data.materials:
            if mat is None:
                raise RuntimeError('存在空材质槽，拒绝猜测原始材质序号')
            if mat.as_pointer() not in seen:
                seen.add(mat.as_pointer())
                result.append(mat)
    # Enumeration follows original mesh slots. Native numeric IDs are lazy Morph
    # identifiers, NOT a stable ordering key (some imported IDs can be negative).
    # Prepared parts carry the immutable ORIGINAL source-material order.
    if result and all('zzz_source_slot' in mat for mat in result):
        result.sort(key=lambda mat:int(mat['zzz_source_slot']))
    return result


def material_name(mat):
    return getattr(getattr(mat, 'mmd_material', None), 'name_j', '') or mat.name


# head_bone re-exported from ..core.queries


def show_complete_rig(root, arm):
    root.mmd_root.show_armature = True
    arm.hide_viewport = False
    arm.hide_set(False)
    arm.show_in_front = True
    arm.data.display_type = 'STICK'
    originals = [b for b in arm.data.bones if not arm.pose.bones[b.name].is_mmd_shadow_bone]
    union = arm.data.collections.get('ZZZ_全部原始MMD骨') or arm.data.collections.new('ZZZ_全部原始MMD骨')
    for b in originals:
        b.hide = False
        b.hide_select = False
        union.assign(b)
    for col in arm.data.collections:
        col.is_visible = col.name not in {'mmd_shadow', 'mmd_dummy'}
    for scr in bpy.data.screens:
        for area in scr.areas:
            for space in area.spaces:
                if space.type == 'VIEW_3D':
                    space.overlay.show_overlays = True
                    space.overlay.show_bones = True
    finger_names = ('親指', '人指', '中指', '薬指', '小指')
    fingers = [b for b in originals if any(k in arm.pose.bones[b.name].mmd_bone.name_j for k in finger_names)]
    return {'total_bones': len(arm.data.bones), 'original_bones': len(originals), 'fingers': len(fingers),
            'visible_fingers': sum(not b.hide and any(c.is_visible for c in b.collections) for b in fingers), 'display_frames': len(root.mmd_root.display_item_frames)}


def prepare_universal(context, rig, root, arm, meshes, owner):
    """Native material separation FIRST, exact provenance proof, then strict guard."""
    parts, report = separate(context, rig, root, arm, meshes, original_materials(meshes), owner)
    report['bone_ui'] = show_complete_rig(root, arm)
    return parts, report


def select_root(context, root):
    for ob in context.view_layer.objects:
        if ob.select_get():
            ob.select_set(False)
    root.hide_set(False)
    root.select_set(True)
    context.view_layer.objects.active = root


def validate_physics(context, rig, root, arm):
    """Do not trust is_built alone: native build sets it before it can fail."""
    world = context.scene.rigidbody_world
    rigids, joints = list(rig.rigidBodies()), list(rig.joints())
    if not root.mmd_root.is_built or not world or not world.enabled or not rigids or not joints or not world.collection or not world.constraints:
        raise RuntimeError('物理构建标志、刚体世界或启用状态不完整；请使用最新文件回退点')
    if any(not o.rigid_body or o.name not in world.collection.all_objects for o in rigids) or any(not o.rigid_body_constraint or o.name not in world.constraints.all_objects for o in joints):
        raise RuntimeError('原生物理刚体/关节未完整接入 Bullet 世界')
    expected = {o.mmd_rigid.bone for o in rigids if str(o.mmd_rigid.type) != '0' and o.mmd_rigid.bone}
    missing = []
    for name in expected:
        bone = arm.pose.bones.get(name)
        track = bone.constraints.get('mmd_tools_rigid_track') if bone else None
        if not track or track.mute or not track.target or track.influence < .999:
            missing.append(name)
    if missing:
        raise RuntimeError('动态骨追踪未完成，拒绝把半构建当成功: ' + ', '.join(sorted(missing)[:8]))
    return {'status': 'validated_built', 'rigids': len(rigids), 'joints': len(joints),
            'bone_tracks': len(expected), 'baked': bool(world.point_cache.is_baked)}


def collect_unrelated_layer_collections(root_lc, needed_collections):
    """递归收集自身及后代均不在 needed_collections 中且未排除的 LayerCollection 分支。"""
    needed = set(needed_collections or ())

    def _has_needed(lc):
        if lc.collection in needed:
            return True
        return any(_has_needed(child) for child in lc.children)

    excluded = []

    def _walk(lc):
        for child in lc.children:
            if not _has_needed(child):
                if not child.exclude:
                    excluded.append(child)
            else:
                _walk(child)

    _walk(root_lc)
    return excluded


@contextmanager
def _fast_mmd_ncc_context(scene):
    """临时用纯数据 API 批量生成 MMD Tools 的非碰撞约束，消除 O(N^2) hide_set 与 duplicate 依赖图重建。"""
    import importlib
    mmd_mod, _ = native()
    model_mod = importlib.import_module(mmd_mod.__name__ + '.core.model')
    model_cls = model_mod.Model
    attr_name = '_Model__createNonCollisionConstraint'
    orig = getattr(model_cls, attr_name, None)
    if orig is None:
        yield
        return

    def _fast_create_ncc(self, nonCollisionJointTable):
        total_len = len(nonCollisionJointTable)
        if total_len < 1:
            return
        ncc_obj = model_mod.createObject(name='ncc', object_data=None)
        ncc_obj.location = [0, 0, 0]
        setattr(ncc_obj, model_mod.Props.empty_display_type, 'ARROWS')
        setattr(ncc_obj, model_mod.Props.empty_display_size,
                0.5 * getattr(self.rootObject(), model_mod.Props.empty_display_size))
        ncc_obj.mmd_type = 'NON_COLLISION_CONSTRAINT'
        ncc_obj.hide_render = True
        ncc_obj.parent = self.temporaryGroupObject()

        bpy.ops.rigidbody.constraint_add(type='GENERIC')
        ncc_obj.rigid_body_constraint.disable_collisions = True
        ncc_obj.hide_viewport = True
        ncc_obj.hide_select = True

        rbw = getattr(scene, 'rigidbody_world', None)
        rbw_cc = rbw.constraints if rbw is not None else None
        # copy() 会自动将带 rigid_body_constraint 的新物体纳入约束集合，避免重复 link 报错
        link_cols = [col for col in ncc_obj.users_collection if col != rbw_cc]
        first_a, first_b = nonCollisionJointTable[0]
        ncc_obj.rigid_body_constraint.object1 = first_a
        ncc_obj.rigid_body_constraint.object2 = first_b
        for obj1, obj2 in nonCollisionJointTable[1:]:
            c = ncc_obj.copy()
            rbc = c.rigid_body_constraint
            rbc.object1 = obj1
            rbc.object2 = obj2
            for col in link_cols:
                col.objects.link(c)

    setattr(model_cls, attr_name, _fast_create_ncc)
    try:
        yield
    finally:
        setattr(model_cls, attr_name, orig)


@contextmanager
def _isolate_rig_build_view(context, scene, owner, *, rig=None, root=None):
    """Temporarily exclude unrelated scene/mesh collections and viewport compositor
    during mmd_tools.build_rig so Blender does not re-evaluate heavy outlines or rooms."""
    vl = getattr(context, 'view_layer', None)
    if vl is None or scene is None:
        yield
        return

    def _iter_lc(lc):
        yield lc
        for child in lc.children:
            yield from _iter_lc(child)

    def _contains_lc(ancestor, target):
        if ancestor == target:
            return True
        return any(_contains_lc(c, target) for c in ancestor.children)

    saved_lc = []
    if rig is not None and root is not None:
        needed_objs = {root}
        arm = rig.armature()
        if arm is not None:
            needed_objs.add(arm)
        if hasattr(rig, 'hasRigidGroupObject') and rig.hasRigidGroupObject():
            needed_objs.add(rig.rigidGroupObject())
        if hasattr(rig, 'hasJointGroupObject') and rig.hasJointGroupObject():
            needed_objs.add(rig.jointGroupObject())
        if hasattr(rig, 'hasTemporaryGroupObject') and rig.hasTemporaryGroupObject():
            needed_objs.add(rig.temporaryGroupObject())
        needed_objs.update(rig.rigidBodies())
        needed_objs.update(rig.joints())
        needed_cols = {c for o in needed_objs for c in getattr(o, 'users_collection', ())}
        rbw = getattr(scene, 'rigidbody_world', None)
        if rbw is not None:
            if rbw.collection is not None:
                needed_cols.add(rbw.collection)
            if rbw.constraints is not None:
                needed_cols.add(rbw.constraints)
        saved_lc = collect_unrelated_layer_collections(vl.layer_collection, needed_cols)
    else:
        for lc in _iter_lc(vl.layer_collection):
            col = lc.collection
            role = col.get('zzz_collection_role')
            col_owner = col.get('zzz_owner')
            if (
                role in {'Collection', 'Eye', 'Hair', 'archive', 'unproven_overlay'}
                or (role == 'member' and col_owner and owner and col_owner != owner)
                or col.get('zzz_stage_collection')
                or col.name == 'ZZZ_舞台环境'
            ):
                if not lc.exclude:
                    saved_lc.append(lc)

    # 临时关闭所有 3D 视口实时合成器，避免构建期间反复触发合成求值
    saved_comp = []
    for scr in getattr(bpy.data, 'screens', ()):
        for area in getattr(scr, 'areas', ()):
            if getattr(area, 'type', '') != 'VIEW_3D':
                continue
            for space in getattr(area, 'spaces', ()):
                if getattr(space, 'type', '') == 'VIEW_3D' and hasattr(space.shading, 'use_compositor'):
                    prev = space.shading.use_compositor
                    if prev != 'DISABLED':
                        saved_comp.append((space.shading, prev))

    prev_active_lc = getattr(vl, 'active_layer_collection', None)
    switched_active = False
    if prev_active_lc is not None and any(_contains_lc(lc, prev_active_lc) for lc in saved_lc):
        vl.active_layer_collection = vl.layer_collection
        switched_active = True
    try:
        for shading, _ in saved_comp:
            shading.use_compositor = 'DISABLED'
        for lc in saved_lc:
            lc.exclude = True
        yield
    finally:
        for lc in saved_lc:
            try:
                lc.exclude = False
            except ReferenceError:
                pass
        for shading, prev in saved_comp:
            try:
                shading.use_compositor = prev
            except ReferenceError:
                pass
        if switched_active and prev_active_lc is not None:
            try:
                vl.active_layer_collection = prev_active_lc
            except ReferenceError:
                pass


def build_physics(context, rig, root, arm, parts, *, verify_integrity=True, non_collision_distance_scale=1.5):
    scene = context.scene
    rigids, joints = list(rig.rigidBodies()), list(rig.joints())
    if not rigids or not joints:
        raise RuntimeError('PMX 导入时没有刚体/关节。请回到导入前并勾选 Physics；插件不会凭空生成物理')
    if root.mmd_root.is_built:
        return {**validate_physics(context, rig, root, arm), 'status': 'already_built_noop'}
    world = scene.rigidbody_world
    if not world:
        raise RuntimeError('渲染场景的刚体世界不存在，请先完成配置')
    tag = (root.get('zzz_owner') or scene.get('zzz_owner') or 'mmd')[:8]
    if world.collection is None:
        rbcol = bpy.data.collections.new('ZZZ_Bullet刚体_' + tag)
        scene.collection.children.link(rbcol)
        world.collection = rbcol
    if world.constraints is None:
        jtcol = bpy.data.collections.new('ZZZ_Bullet约束_' + tag)
        scene.collection.children.link(jtcol)
        world.constraints = jtcol
    existing_rb = set(world.collection.objects)
    for ob in rigids:
        if ob not in existing_rb:
            world.collection.objects.link(ob)
    existing_jt = set(world.constraints.objects)
    for ob in joints:
        if ob not in existing_jt:
            world.constraints.objects.link(ob)
    if verify_integrity:
        bones, geometry, shaders = validation.skeleton(arm), validation.mesh_state(parts), validation.shader_state(parts)
    owner = root.get('zzz_owner')
    if not owner and isinstance(root.get('zzz_run'), str):
        try:
            owner = json.loads(root['zzz_run']).get('owner')
        except (ValueError, TypeError):
            owner = None
    scale = max(0.3, min(2.0, float(non_collision_distance_scale)))
    with _isolate_rig_build_view(context, scene, owner, rig=rig, root=root), _fast_mmd_ncc_context(scene):
        select_root(context, root)
        result = bpy.ops.mmd_tools.build_rig(non_collision_distance_scale=scale, collision_margin=1e-6)
    if result != {'FINISHED'} or not root.mmd_root.is_built:
        raise RuntimeError('原生 MMD Tools 物理构建失败')
    existing_jt = set(world.constraints.objects)
    temp_objs = list(rig.temporaryObjects())
    for ob in temp_objs:
        if ob.rigid_body_constraint and ob not in existing_jt:
            world.constraints.objects.link(ob)
        ob.hide_render = True
        ob.hide_viewport = True
    # Native Model.build may set Armature.show_viewport=True, but must not alter
    # its render/target contract, geometry or authored renderer data.
    if verify_integrity:
        if bones != validation.skeleton(arm) or geometry != validation.mesh_state(parts) or shaders != validation.shader_state(parts):
            raise RuntimeError('物理构建意外改变原骨 rest/父级、网格数据或着色器，请文件回退')
    world.enabled = True
    rb_all = set(world.collection.all_objects)
    jt_all = set(world.constraints.all_objects)
    if not all(o in rb_all for o in rigids) or not all(o in jt_all for o in joints):
        raise RuntimeError('刚体或关节不在 Bullet 世界中')
    return {'status': 'built', 'rigids': len(rigids), 'joints': len(joints),
            'bone_tracks': sum('mmd_tools_rigid_track' in b.constraints for b in arm.pose.bones),
            'temporary_helpers': len(temp_objs), 'baked': world.point_cache.is_baked,
            'ncc_scale': scale,
            'limits': 'native build only; no collision-free/arbitrary dance guarantee; play sequentially from cache start'}


def fast_build_physics(context, *, non_collision_distance_scale=1.5):
    """面向单人/多人的极速物理构建入口（隔离外部集合 + 批量 API 生成约束）。"""
    scene = context.scene
    t0 = time.perf_counter()
    scale = max(0.3, min(2.0, float(non_collision_distance_scale)))
    targets = []
    if characters.REGISTRY in scene:
        for member in characters.list_characters(scene):
            if member.error:
                continue
            _, model_cls = native()
            rig = model_cls(member.root)
            arm = rig.armature()
            if arm is None:
                continue
            targets.append((member.root, rig, arm))
    if not targets:
        _, rig, root, arm, _ = selected(context)
        targets.append((root, rig, arm))

    world = scene.rigidbody_world
    if world is None:
        bpy.ops.rigidbody.world_add()
        world = scene.rigidbody_world
    if world is None:
        raise RuntimeError('无法创建刚体世界')
    if world.point_cache.is_baked:
        raise RuntimeError('物理缓存已烘焙，请先在刚体世界清理缓存后再构建')

    pending = [(root, rig, arm) for root, rig, arm in targets
               if not root.mmd_root.is_built and list(rig.rigidBodies()) and list(rig.joints())]
    if not pending:
        already = [(root, rig, arm) for root, rig, arm in targets if root.mmd_root.is_built]
        if already:
            return {
                'status': 'already_built_noop',
                'roles': len(already),
                'rigids': sum(len(list(r.rigidBodies())) for _, r, _ in already),
                'joints': sum(len(list(r.joints())) for _, r, _ in already),
                'temporary_helpers': sum(len(list(r.temporaryObjects())) for _, r, _ in already),
                'elapsed_sec': round(time.perf_counter() - t0, 2),
                'ncc_scale': scale,
            }
        raise RuntimeError('目标角色不包含原生刚体与关节，请确认导入 PMX 时勾选了 Physics')

    prev_enabled = bool(world.enabled)
    world.enabled = False
    total_rigids = 0
    total_joints = 0
    total_helpers = 0
    try:
        for root, rig, arm in pending:
            res = build_physics(
                context, rig, root, arm, [],
                verify_integrity=False,
                non_collision_distance_scale=scale,
            )
            world.enabled = False
            total_rigids += int(res.get('rigids', 0))
            total_joints += int(res.get('joints', 0))
            total_helpers += int(res.get('temporary_helpers', 0))
        world.enabled = True
        for root, rig, arm in pending:
            validate_physics(context, rig, root, arm)
    except Exception:
        world.enabled = prev_enabled
        raise

    return {
        'status': 'built',
        'roles': len(pending),
        'rigids': total_rigids,
        'joints': total_joints,
        'temporary_helpers': total_helpers,
        'elapsed_sec': round(time.perf_counter() - t0, 2),
        'ncc_scale': scale,
    }


def _iter_scene_physics_targets(scene):
    """枚举场景内的 MMD 角色目标 (root, rig, owner)，兼容单人与多角色注册表。"""
    targets = []
    model_cls = None
    try:
        _, model_cls = native()
    except Exception:
        model_cls = None

    roots = []
    if characters.REGISTRY in scene:
        for member in characters.list_characters(scene):
            if not member.error and member.root is not None:
                roots.append((member.root, member.owner))
    if not roots:
        for ob in getattr(scene, 'objects', ()) or ():
            if getattr(ob, 'mmd_type', None) == 'ROOT':
                roots.append((ob, ob.get('zzz_owner') or scene.get('zzz_owner')))

    for root, owner in roots:
        rig = model_cls(root) if model_cls is not None else None
        targets.append((root, rig, owner))
    return targets


def _physics_counts(root, children, built):
    """按 MMD Tools 的组归属统计。构建后部分刚体转到骨架下，关节仍在关节组内。"""
    top = children(root)

    def count(group_type, kind):
        group = next((ob for ob in top if ob.type == 'EMPTY' and ob.mmd_type == group_type), None)
        stack = list(children(group)) if group is not None else []
        if built and kind == 'RIGID_BODY':
            arm = next((ob for ob in top if ob.type == 'ARMATURE'), None)
            if arm is not None:
                stack.extend(children(arm))
        total = 0
        while stack:
            ob = stack.pop()
            total += ob.mmd_type == kind
            stack.extend(children(ob))
        return total

    return count('RIGID_GRP_OBJ', 'RIGID_BODY'), count('JOINT_GRP_OBJ', 'JOINT')


def inspect_physics_status(scene):
    """只读统计场景物理构建与烘焙状态（供 UI 状态条与算子前置校验使用）。"""
    targets = _iter_scene_physics_targets(scene)
    built_roles = 0
    total_rigids = 0
    total_joints = 0
    children = indexed_children() if any(rig is not None for _, rig, _ in targets) else None
    for root, rig, _ in targets:
        mmd_root = getattr(root, 'mmd_root', None)
        built = getattr(mmd_root, 'is_built', False)
        if built:
            built_roles += 1
        if rig is not None and children is not None:
            rigids, joints = _physics_counts(root, children, built)
            total_rigids += rigids
            total_joints += joints
        elif rig is not None:
            try:
                total_rigids += len(list(rig.rigidBodies()))
            except Exception:
                pass
            try:
                total_joints += len(list(rig.joints()))
            except Exception:
                pass
    world = getattr(scene, 'rigidbody_world', None)
    cache = getattr(world, 'point_cache', None) if world is not None else None
    default_start = int(getattr(scene, 'frame_start', 1))
    default_end = int(getattr(scene, 'frame_end', 250))
    return {
        'roles': len(targets),
        'built_roles': built_roles,
        'total_rigids': total_rigids,
        'total_joints': total_joints,
        'is_baked': bool(getattr(cache, 'is_baked', False)) if cache is not None else False,
        'cache_start': int(getattr(cache, 'frame_start', default_start)) if cache is not None else default_start,
        'cache_end': int(getattr(cache, 'frame_end', default_end)) if cache is not None else default_end,
        'world_enabled': bool(getattr(world, 'enabled', False)) if world is not None else False,
    }


def free_scene_physics_bake(context):
    """安全清除刚体世界点缓存烘焙（使用 temp_override 兼容 Blender 5.3）。"""
    scene = context.scene
    world = getattr(scene, 'rigidbody_world', None)
    cache = getattr(world, 'point_cache', None) if world is not None else None
    if world is None or cache is None:
        return {'status': 'no_world', 'was_baked': False, 'is_baked': False}
    was_baked = bool(getattr(cache, 'is_baked', False))
    with context.temp_override(scene=scene, point_cache=cache):
        bpy.ops.ptcache.free_bake()
    return {
        'status': 'freed' if was_baked else 'already_free',
        'was_baked': was_baked,
        'is_baked': bool(getattr(cache, 'is_baked', False)),
    }


def clean_scene_physics(context):
    """清理场景内全部已构建 MMD 角色的物理（若已烘焙先自动清除烘焙缓存）。"""
    t0 = time.perf_counter()
    scene = context.scene
    world = getattr(scene, 'rigidbody_world', None)
    cache = getattr(world, 'point_cache', None) if world is not None else None
    if cache is not None and getattr(cache, 'is_baked', False):
        free_scene_physics_bake(context)

    targets = [
        (root, rig, owner)
        for root, rig, owner in _iter_scene_physics_targets(scene)
        if getattr(getattr(root, 'mmd_root', None), 'is_built', False)
    ]
    if not targets:
        return {
            'status': 'nothing_to_clean',
            'cleaned_roles': 0,
            'elapsed_sec': round(time.perf_counter() - t0, 2),
        }

    cleaned = 0
    for root, rig, owner in targets:
        with _isolate_rig_build_view(context, scene, owner, rig=rig, root=root):
            select_root(context, root)
            bpy.ops.mmd_tools.clean_rig()
        if not getattr(getattr(root, 'mmd_root', None), 'is_built', False):
            cleaned += 1

    return {
        'status': 'cleaned' if cleaned else 'clean_incomplete',
        'cleaned_roles': cleaned,
        'elapsed_sec': round(time.perf_counter() - t0, 2),
    }


def bake_scene_physics(context):
    """同步刚体缓存帧范围至场景帧范围并执行刚体物理烘焙。"""
    t0 = time.perf_counter()
    scene = context.scene
    status = inspect_physics_status(scene)
    if status['built_roles'] < 1:
        raise RuntimeError('当前没有已构建物理的角色，请先执行「构建物理」')
    world = getattr(scene, 'rigidbody_world', None)
    cache = getattr(world, 'point_cache', None) if world is not None else None
    if world is None or cache is None:
        raise RuntimeError('渲染场景缺少刚体世界，请先完成角色配置并构建物理')

    if getattr(cache, 'is_baked', False):
        free_scene_physics_bake(context)

    target_start = int(scene.frame_start)
    target_end = int(scene.frame_end)
    if target_start > int(cache.frame_end):
        cache.frame_end = target_end
    cache.frame_start = target_start
    cache.frame_end = target_end
    world.enabled = True

    with context.temp_override(scene=scene, point_cache=cache):
        res = bpy.ops.ptcache.bake(bake=True)
    is_baked = bool(getattr(cache, 'is_baked', False))
    return {
        'status': 'baked' if (res == {'FINISHED'} and is_baked) else 'bake_finished',
        'frame_start': int(cache.frame_start),
        'frame_end': int(cache.frame_end),
        'elapsed_sec': round(time.perf_counter() - t0, 2),
        'is_baked': is_baked,
    }
