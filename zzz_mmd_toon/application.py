# SPDX-License-Identifier: GPL-3.0-or-later
"""在触碰任何原材质之前，先完成全部离线着色器构建与依赖文件哈希预校验。"""
from pathlib import Path
import bpy
from .core import validation
from .mapping import resources
from .mmd import game_bridge, normal_audit
from .shader import materials, outline_geometry, pmx_materials, skin_smooth_gn, special_surfaces, toon_surface

NO_EDGE = {'eye', 'eyebrow', 'face_decal', 'eye_shadow', 'eye_shadow_texture', 'eye_highlight', 'mouth', 'fx'}
PALETTES = {'face': (.36, .16, .19), 'hair': (.24, .12, .19), 'body': (.22, .22, .29), 'wing': (.30, .30, .37),
            'stocking': (.20, .16, .24), 'weapon': (.15, .17, .24), 'fx': (.22, .22, .29)}


def _palette(outline, color):
    linear = [(x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4) for x in color]
    shader = next(n for n in outline.node_tree.nodes if n.type == 'GROUP')
    for i in range(1, 6):
        shader.inputs['OutlineColor' + (str(i) if i > 1 else '')].default_value = (*linear, 1.)


def is_transparent(row):
    """ON/OFF are explicit user choices; AUTO follows the scan's glass/sheer evidence."""
    mode = row.get('transparency', 'AUTO')
    return mode == 'ON' or (mode == 'AUTO' and bool(row.get('transparent_auto')))


def _record_source_image_hash(image, used_hashes, checked_images, label):
    if image is None:
        return
    ptr = image.as_pointer()
    if ptr not in checked_images:
        if min(image.size) <= 0 or not len(image.pixels):
            raise RuntimeError(f'{label}解码失败: {image.filepath}')
        checked_images.add(ptr)
    path = bpy.path.abspath(image.filepath, library=image.library) if getattr(image, 'filepath', '') else ''
    if path and Path(path).is_file():
        target = str(Path(path).resolve())
        if target not in used_hashes:
            used_hashes[target] = validation.file_hash(target)


def apply(parts, source_materials, rows, groups, directory, owner, outline_scale, root,
          *, mode='GAME_JSON', face_uv_anchor=None, model_scale=1.0, camera=None,
          skin_smooth=False, skin_smooth_strength=skin_smooth_gn.DEFAULT_STRENGTH):
    if mode == 'GAME_JSON':
        materials.configure(directory, groups, owner)
    pending = []
    used_hashes = {}
    diagnostics = []
    checked_images = set()
    skin_smooth_targets = {}
    # Nothing touches original materials until ALL selected JSON/data images have
    # decoded and ALL used file hashes are readable. No false generic fallback.
    try:
        for row, source in zip(rows, source_materials):
            if row.get('keep_original'):
                continue
            if mode == 'PMX_STYLIZED':
                surface, outline, info = pmx_materials.build_material(
                    source,
                    row,
                    owner,
                    face_uv_anchor=face_uv_anchor,
                    model_scale=model_scale,
                    face_mesh_parts=list(parts.values()),
                )
                pending.append((row, source, surface, outline, info))
                if row.get('palette'):
                    _palette(outline, row['palette'])
                src_tree = getattr(source, 'node_tree', None)
                if src_tree:
                    for node_name in ('mmd_base_tex', 'mmd_sphere_tex'):
                        nd = src_tree.nodes.get(node_name)
                        if nd is not None:
                            _record_source_image_hash(getattr(nd, 'image', None), used_hashes, checked_images, 'PMX贴图')
                if info.get('custom_sdf_path'):
                    sdf_target = str(Path(info['custom_sdf_path']).resolve())
                    if not Path(sdf_target).is_file():
                        raise RuntimeError('自定义脸部 SDF 贴图丢失: ' + sdf_target)
                    used_hashes[sdf_target] = validation.file_hash(sdf_target)
                for node in surface.node_tree.nodes:
                    im = getattr(node, 'image', None)
                    if im is not None:
                        ptr = im.as_pointer()
                        if ptr not in checked_images:
                            if min(im.size) <= 0 or not len(im.pixels):
                                raise RuntimeError('材质贴图解码失败: ' + str(im.filepath or im.name))
                            checked_images.add(ptr)
            else:
                face_sdf_override = None
                use_math_sdf = bool(row.get('math_face_sdf'))
                if row['role'] == 'face':
                    sdf_src = row.get('face_sdf_source', 'AUTO')
                    if sdf_src == 'MATH_SDF':
                        face_sdf_override, use_math_sdf = 'MATH_SDF', True
                    elif sdf_src in resources.BUILTIN_FACE_SDF_MAP:
                        builtin_path = resources.builtin_face_sdf_path(sdf_src)
                        if not builtin_path:
                            raise RuntimeError('找不到内置脸部 SDF 资源: ' + sdf_src)
                        face_sdf_override, use_math_sdf = builtin_path, False
                    elif sdf_src == 'CUSTOM_SDF':
                        custom_path = str(row.get('face_sdf_path') or '').strip()
                        # 文件选择器保存工程后默认给 //相对路径，必须先按 .blend 位置转绝对路径再判断。
                        if custom_path:
                            custom_path = bpy.path.abspath(custom_path)
                        if not custom_path or not Path(custom_path).is_file():
                            raise RuntimeError('自定义脸部 SDF 贴图不存在: ' + custom_path)
                        face_sdf_override, use_math_sdf = str(Path(custom_path).resolve()), False
                surface, outline, info = materials.build_material(
                    row['stem'], row['role'],
                    'ZZZ_Game_' + owner[:8] + '_' + str(row['slot']), alpha_override=1.,
                    color_override=row.get('color_override'), texture_overrides=row.get('texture_overrides'),
                    transparent=is_transparent(row),
                    face_sdf_override=face_sdf_override,
                    math_face_sdf=use_math_sdf,
                    face_uv_anchor=face_uv_anchor,
                    source_albedo=bool((row.get('atlas_region') or {}).get('empty')),
                    source_name=row.get('name'),
                    sparse_alpha=bool(row.get('sparse_alpha_blend')),
                )
                pending.append((row, source, surface, outline, info))
                _palette(outline, row.get('palette') or PALETTES.get(row['role'], PALETTES['body']))
                info['binding_resolution'] = row.get('resolution', {})
                info['binding_unresolved'] = row.get('unresolved', {})
                info['inferred_texture_overrides'] = row.get('texture_overrides', {})
                paths = {info['resource_json']}
                for item in info.get('images', []):
                    paths.add(item['path'])
                for path in sorted(paths):
                    target = str(Path(path).resolve())
                    if target in used_hashes:
                        continue
                    if not Path(target).is_file():
                        raise RuntimeError('必需游戏资源丢失: ' + target)
                    used_hashes[target] = validation.file_hash(target)
                for node in surface.node_tree.nodes:
                    im = getattr(node, 'image', None)
                    if im is not None:
                        ptr = im.as_pointer()
                        if ptr not in checked_images:
                            if min(im.size) <= 0 or not len(im.pixels):
                                raise RuntimeError('游戏贴图解码失败: ' + str(im.filepath))
                            checked_images.add(ptr)
                if row.get('preserve_source_texture'):
                    src_tree = getattr(source, 'node_tree', None)
                    node = src_tree.nodes.get('mmd_base_tex') if src_tree else None
                    im = getattr(node, 'image', None)
                    if im is None or min(im.size) <= 0:
                        raise RuntimeError('PMX叠层原图解码失败: ' + source.name)
                    _record_source_image_hash(im, used_hashes, checked_images, 'PMX叠层原图')

        for row, source, surface, outline, info in pending:
            special = row.get('special_surface', 'NONE')
            second_uv = ''
            mesh_parts = [ob for ob in parts.values() if ob.get('zzz_source_slot') == row['slot']]
            if special == 'CLOTH_BACK':
                second_uv, uv_reason = special_surfaces.resolve_backface_uv(mesh_parts, row['slot'], material=source)
                if not second_uv:
                    info.setdefault('limits', []).append(f'织物背面 UV 回退主 UV（{uv_reason}）')
            if special == 'GLASS' and (not is_transparent(row) or info.get('additive')):
                info.setdefault('limits', []).append('折射玻璃需要透明且非加法的材质槽')
                special = 'NONE'
            info['special_surface'] = special
            use_blend = bool(row.get('sparse_alpha_blend') or info.get('additive') or row['role'] == 'fx')
            target_blend = 'BLEND' if use_blend else 'HASHED'
            is_open_sheet = (
                mode != 'PMX_STYLIZED'
                and row.get('cull', 'AUTO') == 'AUTO'
                and row['role'] in game_bridge._OPEN_SHEET_ROLES
                and bool(mesh_parts)
                and game_bridge.slot_has_open_sheet(mesh_parts, row['slot'], material=source)
            )
            # 记录具备皮肤剪影平滑资格的身体槽（须在 surface 释放前提取 _OtherDataTex 引用）
            if (
                row['role'] == 'body'
                and not is_transparent(row)
                and not info.get('additive')
                and not toon_surface.is_additive_overlay(row.get('name'))
            ):
                if mode == 'PMX_STYLIZED':
                    if info.get('pmx_preset') == 'skin':
                        skin_smooth_targets[source.as_pointer()] = (None, None)
                else:
                    skin_param = (info.get('parameters') or {}).get('ZZZ_Toon.SkinMatId')
                    skin_id = int(round(float(skin_param['value']))) if skin_param is not None else 5
                    if 0 <= skin_id <= 4:
                        s_tree = getattr(surface, 'node_tree', None)
                        m_node = s_tree.nodes.get('_OtherDataTex') if s_tree else None
                        m_img = getattr(m_node, 'image', None)
                        if m_img is not None:
                            skin_smooth_targets[source.as_pointer()] = (m_img, skin_id)
            if mode == 'PMX_STYLIZED':
                info['bridge'] = game_bridge.attach(
                    source, surface, outline, owner,
                    role=row['role'],
                    preserve_source_texture=True,
                    use_source_alpha=bool(info.get('use_source_alpha', True)),
                    emissive_from_base=bool(info.get('emissive_from_base', False)),
                    cull='OFF' if special == 'CLOTH_BACK' and second_uv else row.get('cull', 'AUTO'),
                    blend_mode=target_blend,
                    viewport_eye=bool(groups['LightHead'].get('zzz_viewport_eye')),
                    special=special, second_uv=second_uv,
                )
                source['zzz_source_slot'] = row['slot']
                source['zzz_material_uid'] = owner + ':' + str(row['slot'])
                source['preview_role'] = row['role']
                source['pmx_preset'] = info.get('pmx_preset', 'cloth')
                info['backend'] = 'PMX_STYLIZED'
                row['applied_backend'] = 'PMX_STYLIZED'
            else:
                info['bridge'] = game_bridge.attach(
                    source, surface, outline, owner,
                    role=row['role'],
                    preserve_source_texture=row.get('preserve_source_texture', False),
                    cull='OFF' if special == 'CLOTH_BACK' and second_uv else row.get('cull', 'AUTO'),
                    blend_mode=target_blend,
                    viewport_eye=bool(groups['LightHead'].get('zzz_viewport_eye')),
                    special=special, second_uv=second_uv,
                    open_sheet=is_open_sheet,
                )
                source['zzz_source_slot'] = row['slot']
                source['source_json'] = info['resource_json']
                source['zzz_material_uid'] = owner + ':' + str(row['slot'])
                source['resource_stem'] = row['stem']
                source['preview_role'] = row['role']
                info['backend'] = 'GAME_JSON'
                row['applied_backend'] = 'GAME_JSON'
            diagnostics.append(info)

        # Slots without a selected JSON (or user-excluded slots) keep native MMD material untouched.
        for row, source in zip(rows, source_materials):
            if not row.get('keep_original'):
                continue
            source['zzz_source_slot'] = row['slot']
            source['zzz_material_uid'] = owner + ':' + str(row['slot'])
            source['preview_role'] = row['role']
            source['zzz_keep_original'] = True
            repaired = bool(row.get('reversed_normals')) and normal_audit.repair(source)
            diagnostics.append({'slot': row['slot'], 'backend': 'MMD_ORIGINAL', 'material': source.name, 'true_normal_repair': repaired})

        bymat = {m.as_pointer(): r for m, r in zip(source_materials, rows)}
        for ob in parts.values():
            specs = {}
            for index, mat in enumerate(ob.data.materials):
                row = bymat[mat.as_pointer()]
                ob['zzz_material_ref_' + str(index)] = mat
                outline_ok = (
                    bool(mat.mmd_material.enabled_toon_edge)
                    and row['role'] not in NO_EDGE
                    and not row.get('keep_original')
                    and not is_transparent(row)
                    and not (row.get('sparse_alpha_blend') and toon_surface.is_additive_overlay(row.get('name')))
                    and (mode != 'PMX_STYLIZED' or float(row['outline']) > 1e-6)
                )
                specs[index] = {
                    'material': mat,
                    'width': float(row['outline']) * outline_scale,
                    'role': row['role'],
                    'enabled': outline_ok,
                }
            # 皮肤轮廓平滑修改器须挂在描边 GN 之前，使描边壳随平滑后的皮肤剪影贴合
            smooth_info = None
            for mat in ob.data.materials:
                if mat is None:
                    continue
                target = skin_smooth_targets.get(mat.as_pointer())
                if target is not None:
                    skin_img, skin_id = target
                    smooth_info = skin_smooth_gn.attach(
                        ob, owner,
                        skin_image=skin_img,
                        skin_id=skin_id,
                        enabled=bool(skin_smooth),
                        strength=float(skin_smooth_strength),
                        scene=bpy.context.scene,
                    )
                    break
            info = outline_geometry.attach(ob, specs, groups['LightHead'], owner, camera=camera, scene=bpy.context.scene)
            entry = {'object': ob.name, 'per_face_outline': info}
            if smooth_info is not None:
                entry['skin_smooth'] = smooth_info
            diagnostics.append(entry)
        return diagnostics, used_hashes
    finally:
        # Detached construction materials are NOT source IDs and no longer needed.
        # Owned groups retain every actual shader/image dependency after cloning.
        for row, source, surface, outline, info in pending:
            for construction in (surface, outline):
                if bpy.data.materials.get(construction.name) == construction and construction.users == 0:
                    bpy.data.materials.remove(construction)
        if mode == 'GAME_JSON':
            materials.cleanup()
        else:
            pmx_materials.cleanup(owner)
