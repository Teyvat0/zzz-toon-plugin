# SPDX-License-Identifier: GPL-3.0-or-later
"""Procedural low-poly stages, optional floor collider, camera, lighting & render presets.

CRITICAL INVARIANT: Stage objects MUST NOT carry the `zzz_owner` property (reserved strictly
for guarded character meshes/parts/rig controls). All stage objects carry `zzz_stage_owner`
and `zzz_stage_role` inside `ZZZ_舞台_<owner[:8]>`, excluded from the `Eye` view layer.
"""
import math
import bpy
import bmesh
from mathutils import Vector

from ..core import characters
from ..core import capabilities
from ..core.queries import scene_compositor_tree, set_image_format
from ..shader import backend as shader_backend
from . import light_rig, lighting, renderer, stage_presets
from .light_rig import sync_shadow_sun_target

STAGE_COLLECTION_PREFIX = 'ZZZ_舞台_'


def stage_collection_name(owner):
    return STAGE_COLLECTION_PREFIX + str(owner)[:8]


def find_stage_collection(scene, owner=None):
    target_owner = owner or (scene.get('zzz_owner') if scene else None)
    legacy = None
    for col in scene.collection.children:
        col_owner = col.get('zzz_stage_owner')
        if col_owner and (not target_owner or col_owner == target_owner):
            return col
        if target_owner and not col_owner and col.name == stage_collection_name(target_owner):
            legacy = col
    return legacy


def _find_layer_collection(layer_col, target_col):
    if layer_col.collection == target_col:
        return layer_col
    for child in layer_col.children:
        found = _find_layer_collection(child, target_col)
        if found is not None:
            return found
    return None


def ensure_stage_collection(scene, owner):
    """Create/reuse stage collection and guarantee Eye view layer excludes it."""
    col = find_stage_collection(scene, owner)
    if col is None:
        col = bpy.data.collections.new(stage_collection_name(owner))
        scene.collection.children.link(col)
    col['zzz_stage_owner'] = owner
    col['zzz_stage_collection'] = True
    if 'ViewLayer' in scene.view_layers:
        lc_main = _find_layer_collection(scene.view_layers['ViewLayer'].layer_collection, col)
        if lc_main is not None:
            lc_main.exclude = False
            lc_main.holdout = False
    for vl in scene.view_layers:
        if vl.name == 'Eye' or vl.name.startswith('ZZZ_Eye_'):
            lc_eye = _find_layer_collection(vl.layer_collection, col)
            if lc_eye is not None:
                lc_eye.exclude = True
    return col


def _stage_objects(scene, col, owner):
    objects = (*scene.objects, *col.objects) if col is not None else scene.objects
    return [ob for ob in dict.fromkeys(objects)
            if ob.get('zzz_stage_role') and ob.get('zzz_stage_owner') == owner]


def _require_private_stage(scene, owner, *, unlink_shared=False):
    if scene is None or not owner:
        return
    col = find_stage_collection(scene, owner)
    others = [s for s in bpy.data.scenes if s != scene]
    if col is not None and any(col in s.collection.children_recursive for s in others):
        raise RuntimeError('舞台集合由其他场景共用，请先解除共享再编辑舞台')
    if not unlink_shared and any(any(s != scene for s in ob.users_scene)
                                 for ob in _stage_objects(scene, col, owner)):
        raise RuntimeError('舞台对象由其他场景共用，请先解除共享再编辑舞台')


def _stage_scene_collections(scene):
    collections = {scene.collection, *scene.collection.children_recursive}
    rbw = getattr(scene, 'rigidbody_world', None)
    if rbw is not None and rbw.collection is not None:
        collections.add(rbw.collection)
    return collections


def _purge_orphan_stage_data(owner):
    for store in (bpy.data.meshes, bpy.data.materials, bpy.data.lights):
        for datablock in list(store):
            if datablock.users == 0 and datablock.get('zzz_stage_owner') == owner:
                store.remove(datablock)


def clear_stage(scene, owner=None, *, keep_collider=False):
    """Remove generated stage objects (optionally keeping the passive collider) with zero orphans."""
    target_owner = owner or (scene.get('zzz_owner') if scene else None)
    if not scene or not target_owner:
        return 0
    _require_private_stage(scene, target_owner, unlink_shared=True)
    col = find_stage_collection(scene, target_owner)
    candidates = _stage_objects(scene, col, target_owner)

    scene_collections = _stage_scene_collections(scene)
    shared_collections = set().union(*(_stage_scene_collections(s) for s in bpy.data.scenes if s != scene))
    local_collections = scene_collections - shared_collections
    removed = 0
    removed_shadow_sun = False
    for ob in candidates:
        role = ob.get('zzz_stage_role')
        if keep_collider and role == 'collider':
            continue
        users_scene = ob.users_scene
        users_collection = tuple(ob.users_collection)
        if (len(users_scene) > 1 or any(s != scene for s in users_scene)
                or shared_collections.intersection(users_collection)):
            local_links = local_collections.intersection(users_collection)
            for collection in local_links:
                collection.objects.unlink(ob)
            if not local_links:
                continue
            if scene in ob.users_scene:
                continue
        else:
            bpy.data.objects.remove(ob, do_unlink=True)
        removed_shadow_sun |= role == 'shadow_sun'
        removed += 1
    if removed_shadow_sun:
        main_sun = _current_sun(scene)
        if main_sun is not None and 'zzz_prev_diffuse_factor' in main_sun:
            main_sun.data.diffuse_factor = float(main_sun['zzz_prev_diffuse_factor'])
            del main_sun['zzz_prev_diffuse_factor']

    _purge_orphan_stage_data(target_owner)
    if col is not None and col.get('zzz_stage_owner') == target_owner and len(col.objects) == 0:
        if col.name in scene.collection.children:
            scene.collection.children.unlink(col)
        if col.users == 0:
            bpy.data.collections.remove(col)
    return removed


def character_bounds(scene, owner, *, owners=None):
    """World-space bounding box from guarded character meshes (evaluated when available)."""
    xs, ys, zs = [], [], []
    if owners is not None:
        owners = set(owners)
    else:
        owners = ({member.owner for member in characters.list_characters(scene) if not member.error}
                  if characters.REGISTRY in scene else {owner})
    depsgraph = None
    try:
        if getattr(bpy.context, 'scene', None) == scene:
            depsgraph = bpy.context.evaluated_depsgraph_get()
    except (AttributeError, RuntimeError):
        depsgraph = None
    for ob in scene.objects:
        if ob.type != 'MESH' or ob.get('zzz_owner') not in owners or ob.hide_render:
            continue
        cols = getattr(ob, 'users_collection', ())
        if cols and all(getattr(c, 'hide_render', False) for c in cols):
            continue
        if not getattr(ob.data, 'vertices', None):
            continue
        eval_ob = ob.evaluated_get(depsgraph) if depsgraph is not None else ob
        mw = eval_ob.matrix_world
        for corner in eval_ob.bound_box:
            wp = mw @ Vector(corner)
            xs.append(wp.x)
            ys.append(wp.y)
            zs.append(wp.z)
    if not xs:
        return Vector((-0.5, -0.5, 0.0)), Vector((0.5, 0.5, 1.6)), (0.0, 0.0), 0.0, 1.6
    min_v = Vector((min(xs), min(ys), min(zs)))
    max_v = Vector((max(xs), max(ys), max(zs)))
    center_xy = ((min_v.x + max_v.x) * 0.5, (min_v.y + max_v.y) * 0.5)
    height = max(0.2, max_v.z - min_v.z)
    return min_v, max_v, center_xy, float(min_v.z), float(height)


def _set_world_background(scene, color_rgb, strength=1.0):
    world = scene.world
    if world is None or not world.use_nodes or world.node_tree is None:
        return
    bg = next((n for n in world.node_tree.nodes if n.bl_idname == 'ShaderNodeBackground'), None)
    if bg is not None:
        bg.inputs[0].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
        bg.inputs[1].default_value = float(strength)


def _make_cyc_material(owner, name, color_rgb, roughness=0.92, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat['zzz_stage_owner'] = owner
    mat['zzz_stage_mat'] = 'stage'
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    n, l = tree.nodes, tree.links
    out = n.new('ShaderNodeOutputMaterial')
    bsdf = n.new('ShaderNodeBsdfPrincipled')
    bsdf.name = 'ZZZ_StagePrincipled'
    bsdf.inputs['Base Color'].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    bsdf.inputs['Metallic'].default_value = float(metallic)
    bsdf.inputs['Roughness'].default_value = float(roughness)
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.25 if metallic == 0.0 else 0.5
    l.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    return mat


def _make_soft_disc_material(owner, name, color_rgb, radius):
    """Matte floor disc whose alpha softly fades to transparent toward outer rim."""
    mat = bpy.data.materials.new(name)
    mat['zzz_stage_owner'] = owner
    mat['zzz_stage_mat'] = 'stage'
    mat.use_nodes = True
    if hasattr(mat, 'surface_render_method'):
        mat.surface_render_method = 'BLENDED'
    tree = mat.node_tree
    tree.nodes.clear()
    n, l = tree.nodes, tree.links
    out = n.new('ShaderNodeOutputMaterial')
    tex = n.new('ShaderNodeTexCoord')
    length = n.new('ShaderNodeVectorMath')
    length.operation = 'LENGTH'
    ramp = n.new('ShaderNodeMapRange')
    ramp.name = 'ZZZ_StageFadeRange'
    ramp.inputs['From Min'].default_value = float(radius * 0.45)
    ramp.inputs['From Max'].default_value = float(radius * 0.98)
    ramp.inputs['To Min'].default_value = 1.0
    ramp.inputs['To Max'].default_value = 0.0
    diff = n.new('ShaderNodeBsdfDiffuse')
    diff.name = 'ZZZ_StageDiffuse'
    diff.inputs['Color'].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    diff.inputs['Roughness'].default_value = 1.0
    trans = n.new('ShaderNodeBsdfTransparent')
    mix = n.new('ShaderNodeMixShader')
    l.new(tex.outputs['Object'], length.inputs[0])
    l.new(length.outputs['Value'], ramp.inputs['Value'])
    l.new(ramp.outputs['Result'], mix.inputs[0])
    l.new(trans.outputs['BSDF'], mix.inputs[1])
    l.new(diff.outputs['BSDF'], mix.inputs[2])
    l.new(mix.outputs['Shader'], out.inputs['Surface'])
    return mat


def _make_accent_material(owner, name, accent_rgb, strength=2.2):
    mat = bpy.data.materials.new(name)
    mat['zzz_stage_owner'] = owner
    mat['zzz_stage_mat'] = 'accent'
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    n, l = tree.nodes, tree.links
    out = n.new('ShaderNodeOutputMaterial')
    emit = n.new('ShaderNodeEmission')
    emit.name = 'ZZZ_StageAccentEmit'
    emit.inputs['Color'].default_value = (float(accent_rgb[0]), float(accent_rgb[1]), float(accent_rgb[2]), 1.0)
    emit.inputs['Strength'].default_value = float(strength)
    l.new(emit.outputs['Emission'], out.inputs['Surface'])
    return mat


def _link_stage_object(col, owner, role, name, mesh_data, location=(0.0, 0.0, 0.0), material=None):
    ob = bpy.data.objects.new(name, mesh_data)
    ob['zzz_stage_owner'] = owner
    ob['zzz_stage_role'] = role
    ob.location = location
    if material is not None:
        mesh_data.materials.append(material)
    col.objects.link(ob)
    return ob


def _build_disc_mesh(owner, name, radius, segments=48):
    mesh = bpy.data.meshes.new(name)
    mesh['zzz_stage_owner'] = owner
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=True, cap_tris=False, radius=float(radius), segments=segments)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return mesh


def _build_cyclorama_mesh(owner, name, scale):
    """Smooth curved studio cyclorama (floor + 16-segment arc + backdrop wall)."""
    mesh = bpy.data.meshes.new(name)
    mesh['zzz_stage_owner'] = owner
    bm = bmesh.new()
    half_w = 3.8 * scale
    front_y = -2.6 * scale
    arc_start_y = 0.85 * scale
    radius = 1.65 * scale
    top_z = 4.0 * scale

    profile = [(front_y, 0.0)]
    arc_steps = 14
    for i in range(arc_steps + 1):
        theta = (math.pi * 0.5) * (i / arc_steps)
        py = arc_start_y + radius * math.sin(theta)
        pz = radius * (1.0 - math.cos(theta))
        profile.append((py, pz))
    profile.append((arc_start_y + radius, top_z))

    cols = 8
    rows_verts = []
    for py, pz in profile:
        row = []
        for j in range(cols + 1):
            px = -half_w + (2.0 * half_w) * (j / cols)
            row.append(bm.verts.new((px, py, pz)))
        rows_verts.append(row)

    for i in range(len(rows_verts) - 1):
        for j in range(cols):
            face = bm.faces.new((
                rows_verts[i][j],
                rows_verts[i][j + 1],
                rows_verts[i + 1][j + 1],
                rows_verts[i + 1][j],
            ))
            face.smooth = True
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return mesh


def _build_pedestal_mesh(owner, name, top_r, bottom_r, height, segments=48):
    mesh = bpy.data.meshes.new(name)
    mesh['zzz_stage_owner'] = owner
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=float(bottom_r),
        radius2=float(top_r),
        depth=float(height),
    )
    # Bevel top & bottom rim slightly so smooth shading stays crisp on the flat deck
    rim_edges = [e for e in bm.edges if len(e.link_faces) == 2 and any(abs(f.normal.z) > 0.9 for f in e.link_faces)]
    if rim_edges:
        bmesh.ops.bevel(bm, geom=rim_edges, offset=min(height * 0.14, 0.012), segments=2, affect='EDGES')
    for f in bm.faces:
        f.smooth = True
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return mesh


def _build_ring_mesh(owner, name, inner_r, outer_r, thickness, segments=48):
    mesh = bpy.data.meshes.new(name)
    mesh['zzz_stage_owner'] = owner
    bm = bmesh.new()
    rings = []
    half_t = thickness * 0.5
    pts = ((inner_r, half_t), (outer_r, half_t), (outer_r, -half_t), (inner_r, -half_t))
    for r, z in pts:
        ring = []
        for s in range(segments):
            ang = 2.0 * math.pi * s / segments
            ring.append(bm.verts.new((r * math.cos(ang), r * math.sin(ang), z)))
        rings.append(ring)
    for k in range(4):
        kn = (k + 1) % 4
        for s in range(segments):
            sn = (s + 1) % segments
            face = bm.faces.new((rings[k][s], rings[k][sn], rings[kn][sn], rings[kn][s]))
            face.smooth = True
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return mesh


def _build_shadow_sun(scene, col, owner, shadow_strength):
    main_sun = _current_sun(scene)
    sun_data = bpy.data.lights.new('ZZZ_StageShadowSun', 'SUN')
    sun_data['zzz_stage_owner'] = owner
    sun_data.use_shadow = True
    sun_data.angle = 0.18
    sun_data.energy = max(0.05, 1.8 * float(shadow_strength))
    sun_data.color = (1.0, 1.0, 1.0)
    is_npr53 = capabilities.probe().get('active_backend') == 'npr53'
    if is_npr53:
        from ..shader import backend_npr53
        backend_npr53.NPR53Backend.configure_sun_shadow(sun_data, angle=0.075)
    sun_ob = bpy.data.objects.new('ZZZ_StageShadowSun', sun_data)
    sun_ob['zzz_stage_owner'] = owner
    sun_ob['zzz_stage_role'] = 'shadow_sun'
    sun_ob.hide_viewport = False
    sun_ob.hide_render = False
    if main_sun is not None:
        if is_npr53:
            if 'zzz_prev_diffuse_factor' not in main_sun:
                main_sun['zzz_prev_diffuse_factor'] = float(getattr(main_sun.data, 'diffuse_factor', 1.0))
            main_sun.data.diffuse_factor = 0.0
        sun_ob.rotation_euler = tuple(main_sun.rotation_euler)
        con = sun_ob.constraints.new('COPY_ROTATION')
        con.name = 'ZZZ_FollowMainSun'
        con.target = main_sun
    col.objects.link(sun_ob)
    return sun_ob


# sync_shadow_sun_target re-exported from .light_rig


def sync_floor_collider(scene, owner, enabled, *, ground_z=None, center_xy=None, scale=None):
    """Create or remove optional passive rigid-body floor collider (off by default)."""
    if not scene or not owner:
        return None
    _require_private_stage(scene, owner)
    existing = [o for o in list(scene.objects)
                if o.get('zzz_stage_owner') == owner and o.get('zzz_stage_role') == 'collider']
    rbw = getattr(scene, 'rigidbody_world', None)
    rb_col = rbw.collection if rbw else None

    if not enabled:
        for ob in existing:
            if rb_col is not None and ob.name in rb_col.objects:
                rb_col.objects.unlink(ob)
            bpy.data.objects.remove(ob, do_unlink=True)
        _purge_orphan_stage_data(owner)
        col = find_stage_collection(scene, owner)
        if col is not None and len(col.objects) == 0:
            if col.name in scene.collection.children:
                scene.collection.children.unlink(col)
            if col.users == 0:
                bpy.data.collections.remove(col)
        return None

    col = ensure_stage_collection(scene, owner)
    min_v, max_v, cxy, gz, h = character_bounds(scene, owner)
    span_xy = max(max_v.x - min_v.x, max_v.y - min_v.y)
    if ground_z is None or center_xy is None or scale is None:
        center_xy = cxy if center_xy is None else center_xy
        ground_z = gz if ground_z is None else ground_z
        scale = h / 1.6 if scale is None else scale
    floor_radius = max(2.2 * scale, span_xy * 0.9 + 1.2 * scale)

    collider_ob = existing[0] if existing else None
    if collider_ob is None:
        mesh = bpy.data.meshes.new('ZZZ_防穿透地板')
        mesh['zzz_stage_owner'] = owner
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=floor_radius)
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        collider_ob = bpy.data.objects.new('ZZZ_防穿透地板', mesh)
        collider_ob['zzz_stage_owner'] = owner
        collider_ob['zzz_stage_role'] = 'collider'
        collider_ob['zzz_floor_radius'] = float(floor_radius)
        collider_ob.hide_render = True
        collider_ob.display_type = 'WIRE'
        col.objects.link(collider_ob)
    else:
        base_r = float(collider_ob.get('zzz_floor_radius', 2.2 * scale) or 1.0)
        if floor_radius > base_r * 1.05:
            ratio = floor_radius / base_r
            collider_ob.scale = (ratio, ratio, 1.0)
    collider_ob.location = (center_xy[0], center_xy[1], float(ground_z) - 0.002)

    vl = (scene.view_layers.get('ViewLayer')
          or (scene.view_layers[0] if getattr(scene, 'view_layers', None) else None))
    if scene.rigidbody_world is None:
        ov = {'scene': scene}
        if vl is not None:
            ov['view_layer'] = vl
        with bpy.context.temp_override(**ov):
            bpy.ops.rigidbody.world_add()
    rbw = scene.rigidbody_world
    if collider_ob.rigid_body is None:
        ov = {'scene': scene, 'active_object': collider_ob, 'selected_objects': [collider_ob], 'object': collider_ob}
        if vl is not None:
            ov['view_layer'] = vl
        with bpy.context.temp_override(**ov):
            bpy.ops.rigidbody.object_add(type='PASSIVE')
    if collider_ob.rigid_body is not None:
        collider_ob.rigid_body.type = 'PASSIVE'
        collider_ob.rigid_body.collision_shape = 'BOX'
        collider_ob.rigid_body.friction = 0.5
        collider_ob.rigid_body.restitution = 0.0
        # 勾选全部碰撞层，确保任意 PMX 碰撞组下的裙摆/长发刚体均可与防穿透地板碰撞
        if hasattr(collider_ob.rigid_body, 'collision_collections'):
            collider_ob.rigid_body.collision_collections = [True] * len(collider_ob.rigid_body.collision_collections)
    rb_col = rbw.collection if rbw else None
    if rb_col is not None and collider_ob.name not in rb_col.objects:
        rb_col.objects.link(collider_ob)
    return collider_ob


def apply_stage(context, scene, preset_key, *, stage_color=None, accent_color=None,
                shadow_strength=None, floor_collider=None):
    """Build or switch procedural stage without touching guarded character meshes."""
    owner = scene.get('zzz_owner')
    if not owner:
        raise RuntimeError('请先完成角色渲染配置，再生成或切换舞台')
    preset = stage_presets.STAGE_PRESETS.get(preset_key, stage_presets.STAGE_PRESETS[stage_presets.DEFAULT_STAGE_PRESET])
    scol = tuple(stage_color) if stage_color is not None else preset['stage_color']
    acol = tuple(accent_color) if accent_color is not None else preset['accent_color']
    sh_str = float(preset['shadow_strength'] if shadow_strength is None else shadow_strength)

    clear_stage(scene, owner, keep_collider=True)
    scene.render.film_transparent = bool(preset['film_transparent'])
    if scene.world is not None and scene.world.users > 1:
        scene.world = scene.world.copy()
    _set_world_background(scene, preset['world_color'], preset['world_strength'])

    min_v, max_v, center_xy, ground_z, height = character_bounds(scene, owner)
    span_xy = max(max_v.x - min_v.x, max_v.y - min_v.y)
    scale = height / 1.6
    # 多人并排站开时适度放大地面/圆台半径，避免两侧角色悬空出圆台
    stage_radius_scale = max(scale, span_xy / 1.15)
    cx, cy = center_xy

    created = []
    if preset['id'] != 'NONE' and preset['id'] != 'TRANSPARENT':
        col = ensure_stage_collection(scene, owner)
        if preset['id'] == 'SOLID_SHADOW':
            radius = 2.6 * stage_radius_scale
            mat = _make_soft_disc_material(owner, 'ZZZ_StageMat_Disc', scol, radius)
            mesh = _build_disc_mesh(owner, 'ZZZ_StageMesh_Disc', radius)
            created.append(_link_stage_object(col, owner, 'ground', 'ZZZ_纯色地面', mesh, (cx, cy, ground_z - 0.001), mat))
        elif preset['id'] == 'STUDIO_CYC':
            mat = _make_cyc_material(owner, 'ZZZ_StageMat_Cyc', scol, roughness=0.92, metallic=0.0)
            mesh = _build_cyclorama_mesh(owner, 'ZZZ_StageMesh_Cyc', stage_radius_scale)
            created.append(_link_stage_object(col, owner, 'backdrop', 'ZZZ_弧形影棚', mesh, (cx, cy, ground_z - 0.001), mat))
        elif preset['id'] == 'ZZZ_PEDESTAL':
            mat_top = _make_cyc_material(owner, 'ZZZ_StageMat_Pedestal', scol, roughness=0.42, metallic=0.35)
            mat_base = _make_cyc_material(owner, 'ZZZ_StageMat_PedestalBase',
                                          (scol[0] * 0.65, scol[1] * 0.65, scol[2] * 0.65), roughness=0.55, metallic=0.25)
            mat_ring = _make_accent_material(owner, 'ZZZ_StageMat_Ring', acol, strength=2.4)
            disc_mat = _make_soft_disc_material(owner, 'ZZZ_StageMat_PedestalDisc',
                                                (scol[0] * 0.45, scol[1] * 0.45, scol[2] * 0.45), 3.0 * stage_radius_scale)

            top_h = 0.042 * scale
            top_mesh = _build_pedestal_mesh(owner, 'ZZZ_StageMesh_PedestalTop', 0.76 * stage_radius_scale, 0.81 * stage_radius_scale, top_h)
            created.append(_link_stage_object(
                col, owner, 'pedestal', 'ZZZ_绝区零主圆台', top_mesh,
                (cx, cy, ground_z - top_h * 0.5 - 0.0005), mat_top))

            base_h = 0.072 * scale
            base_mesh = _build_pedestal_mesh(owner, 'ZZZ_StageMesh_PedestalBase', 0.89 * stage_radius_scale, 0.99 * stage_radius_scale, base_h)
            created.append(_link_stage_object(
                col, owner, 'pedestal', 'ZZZ_绝区零底座', base_mesh,
                (cx, cy, ground_z - top_h - base_h * 0.5 - 0.001), mat_base))

            ring_mesh = _build_ring_mesh(owner, 'ZZZ_StageMesh_NeonRing', 0.82 * stage_radius_scale, 0.865 * stage_radius_scale, 0.015 * scale)
            created.append(_link_stage_object(
                col, owner, 'accent', 'ZZZ_霓虹灯环', ring_mesh,
                (cx, cy, ground_z - top_h - 0.001), mat_ring))

            disc_mesh = _build_disc_mesh(owner, 'ZZZ_StageMesh_PedestalFloor', 2.8 * stage_radius_scale)
            created.append(_link_stage_object(
                col, owner, 'ground', 'ZZZ_圆台接影地面', disc_mesh,
                (cx, cy, ground_z - top_h - base_h - 0.002), disc_mat))

        if preset['needs_shadow_sun']:
            shadow_sun = _build_shadow_sun(scene, col, owner, max(0.0, sh_str))
            if sh_str <= 0.001:
                shadow_sun.data.energy = 0.0
                shadow_sun.hide_render = True
                main_sun = _current_sun(scene)
                if main_sun is not None and 'zzz_prev_diffuse_factor' in main_sun:
                    main_sun.data.diffuse_factor = float(main_sun['zzz_prev_diffuse_factor'])
            created.append(shadow_sun)

    if floor_collider is not None:
        sync_floor_collider(scene, owner, bool(floor_collider), ground_z=ground_z, center_xy=center_xy, scale=scale)
    scene['zzz_stage_preset'] = preset['id']
    if context and getattr(context, 'view_layer', None):
        context.view_layer.update()
    return {'stage': preset['id'], 'objects': [o.name for o in created], 'film_transparent': scene.render.film_transparent}


def update_stage_look(scene, *, stage_color=None, accent_color=None, shadow_strength=None):
    """Hot-update stage surface tint, neon accent color, and ground shadow energy without rebuilding meshes."""
    owner = scene.get('zzz_owner') if scene else None
    if not owner:
        return
    _require_private_stage(scene, owner)
    materials = {mat for obj in scene.objects if obj.get('zzz_stage_owner') == owner
                 for slot in obj.material_slots if (mat := slot.material) is not None}
    for mat in materials:
        if mat.get('zzz_stage_owner') != owner or not mat.use_nodes or mat.node_tree is None:
            continue
        kind = mat.get('zzz_stage_mat')
        if kind == 'stage' and stage_color is not None:
            rgba = (float(stage_color[0]), float(stage_color[1]), float(stage_color[2]), 1.0)
            bsdf = mat.node_tree.nodes.get('ZZZ_StagePrincipled')
            if bsdf is not None:
                is_base = 'PedestalBase' in mat.name
                val = (rgba[0] * 0.65, rgba[1] * 0.65, rgba[2] * 0.65, 1.0) if is_base else rgba
                bsdf.inputs['Base Color'].default_value = val
            diff = mat.node_tree.nodes.get('ZZZ_StageDiffuse')
            if diff is not None:
                is_floor = 'PedestalDisc' in mat.name
                val = (rgba[0] * 0.45, rgba[1] * 0.45, rgba[2] * 0.45, 1.0) if is_floor else rgba
                diff.inputs['Color'].default_value = val
        elif kind == 'accent' and accent_color is not None:
            emit = mat.node_tree.nodes.get('ZZZ_StageAccentEmit')
            if emit is not None:
                emit.inputs['Color'].default_value = (float(accent_color[0]), float(accent_color[1]), float(accent_color[2]), 1.0)

    if shadow_strength is not None:
        val = max(0.0, float(shadow_strength))
        found_shadow = False
        for ob in scene.objects:
            if ob.get('zzz_stage_owner') == owner and ob.get('zzz_stage_role') == 'shadow_sun' and ob.type == 'LIGHT':
                found_shadow = True
                ob.data.energy = max(0.0, 1.8 * val)
                ob.hide_render = val <= 0.001
        if found_shadow:
            main_sun = _current_sun(scene)
            if main_sun is not None:
                if val <= 0.001 and 'zzz_prev_diffuse_factor' in main_sun:
                    main_sun.data.diffuse_factor = float(main_sun['zzz_prev_diffuse_factor'])
                elif val > 0.001:
                    if 'zzz_prev_diffuse_factor' not in main_sun:
                        main_sun['zzz_prev_diffuse_factor'] = float(main_sun.data.diffuse_factor)
                    main_sun.data.diffuse_factor = 0.0


def _current_sun(scene):
    gn = lighting.group_for(scene)
    if gn is None:
        return None
    sun = lighting.current(gn, None)
    if sun is not None and scene.objects.get(sun.name) == sun:
        return sun
    owner = characters.active_owner(scene) or scene.get('zzz_owner')
    default_sun = next((o for o in scene.objects
                        if o.type == 'LIGHT' and o.data.type == 'SUN'
                        and o.get('zzz_owner') in (owner, scene.get('zzz_owner'))
                        and not o.get('zzz_stage_role')), None)
    return lighting.current(gn, default_sun)


def get_sun_angles(scene):
    sun = _current_sun(scene)
    if sun is None:
        d = stage_presets.LIGHT_PRESETS[stage_presets.DEFAULT_LIGHT_PRESET]
        return d['azimuth_deg'], d['elevation_deg']
    rx, ry, rz = sun.rotation_euler
    return stage_presets.sun_angles_from_euler(rx, ry, rz)


def set_sun_angles(scene, azimuth_deg, elevation_deg):
    sun = _current_sun(scene)
    if sun is None:
        return None
    sun.rotation_euler = stage_presets.sun_euler_from_angles(azimuth_deg, elevation_deg)
    sun.update_tag()
    sync_shadow_sun_target(scene, sun, create_constraint=False)
    return sun


def apply_light_preset(scene, preset_key):
    preset = stage_presets.LIGHT_PRESETS.get(preset_key, stage_presets.LIGHT_PRESETS[stage_presets.DEFAULT_LIGHT_PRESET])
    sun = _current_sun(scene)
    if sun is None:
        raise RuntimeError('当前场景没有已配置的主光，请先完成角色配置')
    sun.rotation_euler = stage_presets.sun_euler_from_angles(preset['azimuth_deg'], preset['elevation_deg'])
    sun.data.color = tuple(preset['color'])
    sun.data.energy = float(preset['energy'])
    sun.update_tag()
    sync_shadow_sun_target(scene, sun)

    tree = scene_compositor_tree(scene)
    if tree is not None:
        rim = tree.nodes.get('Group')
        if rim is not None and 'Brightness' in rim.inputs:
            rim.inputs['Brightness'].default_value = float(preset['rim_brightness'])
        bloom = tree.nodes.get('ZZZ_MultiBloom')
        if bloom is not None:
            if 'Intensity' in bloom.inputs:
                bloom.inputs['Intensity'].default_value = float(preset['bloom_intensity'])
            if 'Threshold' in bloom.inputs and 'bloom_threshold' in preset:
                bloom.inputs['Threshold'].default_value = float(preset['bloom_threshold'])
        tree.update_tag()
    scene['zzz_light_preset'] = preset['id']
    return {'light_preset': preset['id'], 'azimuth_deg': preset['azimuth_deg'], 'elevation_deg': preset['elevation_deg']}


def _has_camera_animation(camera):
    ob = camera
    while ob is not None:
        ad = getattr(ob, 'animation_data', None)
        if ad and (ad.action is not None or len(getattr(ad, 'nla_tracks', ())) > 0):
            return True
        ob = ob.parent
    data_ad = getattr(getattr(camera, 'data', None), 'animation_data', None)
    return bool(data_ad and (data_ad.action is not None or len(getattr(data_ad, 'nla_tracks', ())) > 0))


def apply_camera_framing(context, scene, *, framing=None, aspect_ratio=None, lens=None,
                         dof_enabled=None, dof_fstop=None, vmd_camera_yield=False):
    """Reframe camera, apply focal length / aspect ratio / DoF, or yield to VMD camera animation."""
    owner = scene.get('zzz_owner')
    if not owner:
        raise RuntimeError('请先完成角色渲染配置，再调整相机取景')
    camera = scene.camera
    if camera is None or camera.type != 'CAMERA':
        raise RuntimeError('当前场景缺少可用渲染相机')

    # Resolution & aspect ratio can always be updated safely.
    if aspect_ratio is not None:
        w, h = stage_presets.resolution_for_aspect(scene.render.resolution_y, aspect_ratio)
        scene.render.resolution_x, scene.render.resolution_y = w, h

    if (vmd_camera_yield or characters.REGISTRY in scene) and _has_camera_animation(camera):
        return {'yielded_to_vmd': True, 'camera': camera.name}

    framing_key = framing or stage_presets.DEFAULT_FRAMING_PRESET
    preset = stage_presets.FRAMING_PRESETS.get(framing_key, stage_presets.FRAMING_PRESETS['FULL'])
    active = characters.active_owner(scene) or owner
    owners = ({member.owner for member in characters.list_characters(scene) if not member.error}
              if preset['id'] not in {'CLOSEUP', 'HALF'} and characters.REGISTRY in scene else {active})
    parts = {(o.get('zzz_owner'), int(o['zzz_slot'])): o for o in scene.objects
             if o.get('zzz_owner') in owners and o.type == 'MESH' and 'zzz_slot' in o}
    if not parts:
        raise RuntimeError('未找到可取景的角色分部网格')

    focal = float(preset['lens'] if lens is None else lens)
    head_ob = next((o for o in scene.objects
                    if o.get('zzz_owner') == active and o.name.startswith('HeadCenter')), None)
    head_center = head_ob.matrix_world.translation.copy() if head_ob is not None else None

    result = renderer.fit_camera(
        context, scene, camera, parts, scene.render.resolution_y,
        aspect_ratio=aspect_ratio,
        framing=preset['id'],
        lens=focal,
        yaw_deg=preset['yaw_deg'],
        pitch_deg=preset['pitch_deg'],
        head_center=head_center,
    )
    if dof_enabled is not None:
        camera.data.dof.use_dof = bool(dof_enabled)
        if head_ob is not None:
            camera.data.dof.focus_object = head_ob
        if dof_fstop is not None:
            camera.data.dof.aperture_fstop = max(0.5, float(dof_fstop))
    return result


def apply_camera_lens(scene, lens, *, vmd_camera_yield=None):
    """Lightweight focal-length update without running 45-step fit_camera or to_mesh."""
    if not scene or scene.camera is None or scene.camera.type != 'CAMERA':
        return None
    settings = getattr(scene, 'zzz_toon', None)
    should_yield = (
        bool(vmd_camera_yield)
        if vmd_camera_yield is not None
        else bool(getattr(settings, 'vmd_camera_yield', False))
    )
    if (should_yield or characters.REGISTRY in scene) and _has_camera_animation(scene.camera):
        return float(scene.camera.data.lens)
    scene.camera.data.lens = max(18.0, min(200.0, float(lens)))
    scene.camera.data.update_tag()
    return scene.camera.data.lens


def apply_camera_dof(scene, *, dof_enabled=None, dof_fstop=None):
    """Lightweight DoF toggle / aperture update without refitting camera framing."""
    if not scene or scene.camera is None or scene.camera.type != 'CAMERA':
        return None
    owner = characters.active_owner(scene) or scene.get('zzz_owner')
    dof = scene.camera.data.dof
    if dof_enabled is not None:
        dof.use_dof = bool(dof_enabled)
    if owner:
        head_ob = next((o for o in scene.objects
                        if o.get('zzz_owner') == owner and o.name.startswith('HeadCenter')), None)
        if head_ob is not None:
            dof.focus_object = head_ob
    if dof_fstop is not None:
        dof.aperture_fstop = max(0.5, min(16.0, float(dof_fstop)))
    scene.camera.data.update_tag()
    return dof.use_dof


def apply_render_preset(scene, preset_key, *, aspect_ratio=None, video_format='MP4'):
    """Apply render resolution, samples, fps, EEVEE speed flags, and image/video format."""
    preset = stage_presets.RENDER_PRESETS.get(preset_key, stage_presets.RENDER_PRESETS['STILL_HD'])
    w, h = stage_presets.resolution_for_aspect(preset['height'], aspect_ratio or stage_presets.DEFAULT_ASPECT_RATIO)
    r, e = scene.render, scene.eevee
    r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, 100
    e.taa_render_samples = int(preset['samples'])
    # 若已使用 60fps 倍帧工具缩放关键帧与帧范围，切回静帧/预览预设时不把帧率降回 30（防止动作变成半速）
    if scene.get('zzz_range_scaled') and int(preset['fps']) < 60:
        r.fps = 60
    else:
        r.fps = int(preset['fps'])
    r.fps_base = 1.0

    # Toon shader outputs pure Emission, so heavy SSR/GI/Raytracing can be disabled in fast presets.
    fast = bool(preset['fast_mode'])
    shader_backend.configure_eevee(scene, fast_mode=fast)

    if preset['output_kind'] == 'VIDEO' and video_format == 'MP4':
        set_image_format(r.image_settings, 'FFMPEG')
        if hasattr(r, 'ffmpeg'):
            r.ffmpeg.format = 'MPEG4'
            r.ffmpeg.codec = 'H264'
            r.ffmpeg.constant_rate_factor = 'MEDIUM'
            r.ffmpeg.ffmpeg_preset = 'GOOD'
    else:
        set_image_format(r.image_settings, 'PNG', 'RGBA')

    scene['zzz_render_preset'] = preset['id']
    return {
        'render_preset': preset['id'],
        'resolution': (w, h),
        'samples': int(e.taa_render_samples),
        'fps': int(r.fps),
        'file_format': r.image_settings.file_format,
        'fast_mode': fast,
    }
