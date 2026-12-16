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
from .shader import hair_shadow, materials, outline_geometry, viewport_preview

VERSION = '0.9.2'
ROLE_SET = {'face','body','hair','wing','stocking','weapon','fx','eye','eyebrow','face_decal','eye_shadow','eye_shadow_texture','eye_highlight','mouth'}


_PROGRESS_ACTIVE = [False]


def _progress(context, percent, text):
    """Show stage progress in the status bar. Cosmetic only: never raises."""
    print('ZZZ_PROGRESS %d%% %s' % (percent, text), flush=True)
    try:
        wm = context.window_manager
        if not _PROGRESS_ACTIVE[0]:
            wm.progress_begin(0, 100)
            _PROGRESS_ACTIVE[0] = True
        wm.progress_update(int(percent))
        if context.workspace:
            context.workspace.status_text_set('仿ZZZ渲染 %d%%：%s' % (percent, text))
    except Exception:
        pass


def _progress_end(context):
    try:
        if _PROGRESS_ACTIVE[0]:
            context.window_manager.progress_end()
            _PROGRESS_ACTIVE[0] = False
        if context.workspace:
            context.workspace.status_text_set(None)
    except Exception:
        _PROGRESS_ACTIVE[0] = False


def _resource_path(value):
    value = str(value or '').strip()
    if not value:
        return ''
    path = str(Path(bpy.path.abspath(value)).expanduser().resolve())
    try:
        return resources.normalize_root(path)
    except (ValueError, OSError):
        return path


_SCAN_CACHE = scan_cache.ScanCache()


def _scan_cache_clear():
    _SCAN_CACHE.clear()


def _scan_cache_get(signature, *, now=None):
    return _SCAN_CACHE.get(signature, now=now)


def _scan_cache_put(signature, plan, *, now=None):
    _SCAN_CACHE.put(signature, plan, now=now)


def _file_stamp(path):
    stat = os.stat(path)
    return (os.path.normcase(str(path)), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _resource_stamp(resource_dir):
    """Track the JSON, textures and manual decisions read by the planner."""
    if not resource_dir or not Path(resource_dir).is_dir():
        return ()
    files = []
    for path in resources._walk_files(Path(resource_dir)):
        if path.suffix.casefold() in resources.IMAGE_EXTS or path.suffix.casefold() == '.json':
            stamp = _file_stamp(path)
            if path.name.casefold() == user_mapping.FILE:
                stamp += (hashlib.sha256(path.read_bytes()).digest(),)
            files.append(stamp)
    return tuple(files)


def _scan_signature(selection, resource_dir, mode, source):
    """Hash live buffers used by classification, without reloading user images."""
    _, _, root, arm, meshes = selection
    try:
        images = {}
        material_keys = []
        for material in source:
            image = common._base_image(material)
            image_key = None
            if image is not None:
                if not common._static_image(image):
                    return None
                ptr = image.as_pointer()
                if ptr not in images:
                    path = common._image_path(image)
                    stamp = _file_stamp(path) if path and os.path.isfile(path) else None
                    pixels = np.empty(len(image.pixels), dtype=np.float32)
                    if len(pixels):
                        image.pixels.foreach_get(pixels)
                    images[ptr] = (ptr, path, stamp, tuple(image.size), image.channels,
                                   image.colorspace_settings.name, image.alpha_mode,
                                   hashlib.sha256(pixels).digest())
                image_key = images[ptr]
            tex_names = tuple(pmx_classify._tex_basename(material, name)
                              for name in ('mmd_base_tex', 'mmd_sphere_tex', 'mmd_toon_tex'))
            material_keys.append((material.as_pointer(), scan_cache.material_signature(material), image_key, tex_names))

        mesh_keys = []
        for obj in meshes:
            mesh = obj.data
            if obj.mode != 'OBJECT':
                return None
            digest = hashlib.blake2b(digest_size=16)
            arrays = [(mesh.polygons, 'material_index', len(mesh.polygons), np.int32),
                      (mesh.polygons, 'loop_total', len(mesh.polygons), np.int32),
                      (mesh.loops, 'vertex_index', len(mesh.loops), np.int32),
                      (mesh.vertices, 'co', len(mesh.vertices) * 3, np.float32),
                      (mesh.corner_normals, 'vector', len(mesh.loops) * 3, np.float32)]
            uv = mesh.uv_layers.active or (mesh.uv_layers[0] if mesh.uv_layers else None)
            if uv is not None:
                arrays.append((uv.uv, 'vector', len(uv.uv) * 2, np.float32))
            for collection, attribute, count, dtype in arrays:
                data = np.empty(count, dtype=dtype)
                if count:
                    collection.foreach_get(attribute, data)
                digest.update(data)
            mesh_keys.append((obj.as_pointer(), mesh.as_pointer(), obj.name,
                              tuple(tuple(row) for row in obj.matrix_world),
                              tuple(slot.material.as_pointer() if slot.material else None for slot in obj.material_slots),
                              uv.name if uv else None, len(mesh.polygons), len(mesh.loops), digest.digest()))
        return (mode, resource_dir, bpy.data.filepath, root.as_pointer(), root.name, arm.as_pointer(), arm.name,
                tuple(material_keys), tuple(mesh_keys),
                len(arm.data.bones), len(root.mmd_root.material_morphs), os.environ.get('ZZZ_E2E_IGNORE_SAVED_MAPPING'),
                _resource_stamp(resource_dir))
    except (RuntimeError, AttributeError, ReferenceError, ValueError, OSError):
        return None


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
    return plan


def material_slot_signature(meshes):
    """Persist the ordered source slots separately from that root's editable draft."""
    return validation.digest([(mat.name, mmd_adapter.material_name(mat))
                              for mat in mmd_adapter.original_materials(meshes)])


def _mapping(plan, mapping):
    # Recompute and retain resolver evidence; UI controls cannot silently drop
    # inferred texture bindings, source-overlay preservation or dependency hashes.
    mode = plan.get('mode', 'GAME_JSON')
    rows = copy.deepcopy(plan['rows'])
    if mapping is not None:
        if len(mapping) != len(rows) or {r['slot'] for r in mapping} != set(range(len(rows))):
            raise RuntimeError('原始材质槽发生变化，请重新扫描')
        for override in mapping:
            row = rows[int(override['slot'])]
            if 'special_surface' in override:
                from .shader.special_surfaces import OPTIONS

                if override['special_surface'] not in {option[0] for option in OPTIONS}:
                    raise RuntimeError('无效特殊着色')
                row['special_surface'] = override['special_surface']
            if mode == 'PMX_STYLIZED':
                if 'alpha' in override and abs(float(override['alpha']) - float(row.get('alpha', 1.))) > 1e-6:
                    raise RuntimeError('原PMX Alpha由原生材质Morph控制，不能在映射表覆盖')
                if 'keep_original' in override:
                    row['keep_original'] = bool(override['keep_original'])
                if 'role' in override:
                    if override['role'] not in ROLE_SET:
                        raise RuntimeError('无效材质语义域: ' + str(override['role']))
                    row['role'] = override['role']
                if 'pmx_preset' in override:
                    if override['pmx_preset'] not in pmx_classify.PMX_PRESETS:
                        raise RuntimeError('无效材质质感预设: ' + str(override['pmx_preset']))
                    row['pmx_preset'] = override['pmx_preset']
                if 'face_shade_mode' in override:
                    if override['face_shade_mode'] not in pmx_classify.FACE_SHADE_MODES:
                        raise RuntimeError('无效脸部阴影模式: ' + str(override['face_shade_mode']))
                    row['face_shade_mode'] = override['face_shade_mode']
                if 'face_sdf_path' in override:
                    row['face_sdf_path'] = str(override['face_sdf_path'] or '').strip()
                for key in ('outline', 'palette', 'cull', 'transparency', 'render_overlay'):
                    if key in override:
                        row[key] = override[key]
            else:
                if override.get('keep_original') and not row.get('keep_original'):
                    user_mapping.keep(row)
                elif 'stem' in override and override['stem'] != row.get('stem') and not override.get('keep_original'):
                    user_mapping.choose(row, override['stem'])
                    if 'role' in override and override['role'] in ROLE_SET: row['role'] = override['role']
                elif not override.get('keep_original') and row.get('keep_original') and override.get('stem'):
                    user_mapping.choose(row, override['stem'])
                for key in ('name','stem','state'):
                    if key in override and override[key] != row.get(key) and not (key == 'stem' and (override.get('keep_original') or not override[key])):
                        raise RuntimeError('自动关联结果已被修改，请重新扫描；当前仅支持调整描边参数: '+str(key))
                if 'role' in override and override['role'] != row.get('role') and not row.get('user_selected'):
                    raise RuntimeError('自动关联结果已被修改，请重新扫描；当前仅支持调整描边参数: role')
                if 'alpha' in override and abs(float(override['alpha'])-float(row.get('alpha',1.))) > 1e-6:
                    raise RuntimeError('原PMX Alpha由原生材质Morph控制，不能在映射表覆盖')
                for key in ('outline','palette','cull','transparency','render_overlay'):
                    if key in override: row[key] = override[key]
                if 'face_sdf_source' in override:
                    src = str(override['face_sdf_source'] or 'AUTO')
                    if src not in {'AUTO', 'BUILTIN_FEMALE_01', 'BUILTIN_FEMALE_02', 'BUILTIN_FEMALE_03', 'BUILTIN_MALE_01', 'CUSTOM_SDF', 'MATH_SDF'}:
                        raise RuntimeError('无效脸部 SDF 来源: ' + src)
                    row['face_sdf_source'] = src
                if 'face_sdf_path' in override:
                    row['face_sdf_path'] = str(override['face_sdf_path'] or '').strip()
    if len(rows) != len(plan['material_names']) or {r['slot'] for r in rows} != set(range(len(rows))):
        raise RuntimeError('原始材质槽发生变化，请重新扫描')
    for row in rows:
        slot = row['slot']
        if row['name'] != plan['material_names'][slot]:
            raise RuntimeError('原始材质顺序改变，请重新扫描')
        row['role'] = row.get('role') if row.get('role') in ROLE_SET else 'body'
        if mode == 'PMX_STYLIZED':
            preset = row.get('pmx_preset')
            if preset not in pmx_classify.PMX_PRESETS:
                preset = 'hair' if row['role'] == 'hair' else 'skin' if row['role'] == 'face' else row['role'] if row['role'] in {'stocking', 'weapon', 'fx'} else 'cloth'
            row['pmx_preset'] = preset
            if row.get('face_shade_mode') not in pmx_classify.FACE_SHADE_MODES:
                row['face_shade_mode'] = 'AUTO'
            row['face_sdf_path'] = str(row.get('face_sdf_path') or '').strip()
            if row.get('keep_original'):
                row.update(backend='MMD_ORIGINAL', stem='', keep_original=True, preserve_source_texture=False)
            else:
                row.update(backend='PMX_STYLIZED', stem='PMX:' + preset, keep_original=False, preserve_source_texture=True)
        else:
            row['backend'] = 'GAME_JSON'
            if not row.get('stem'):
                # Explicitly reported, never guessed: the native MMD material stays.
                row.update(backend='MMD_ORIGINAL', keep_original=True, texture_overrides={}, preserve_source_texture=False)
        # Only the evidence-based, recomputed MME policy may default a duplicate
        # effect OFF. UI mappings cannot disable arbitrary original surfaces.
        row['archive'] = row.get('effect_policy') == 'MME_DUPLICATE_OFF'
        row.setdefault('stem', '')
        row.setdefault('state', 'AUTO')
        row.setdefault('palette', None)
        row.setdefault('alpha', plan['rows'][slot].get('alpha', 1.))
        row.setdefault('outline', .34)
        if row.get('cull') not in ('AUTO','ON','OFF'): row['cull'] = 'AUTO'
        if row.get('transparency') not in ('AUTO','ON','OFF'): row['transparency'] = 'AUTO'
        row['render_overlay'] = bool(row.get('render_overlay', True))
        row.setdefault('transparent_auto', plan['rows'][slot].get('transparent_auto', False))
        if row['state'] not in {'AUTO','OPAQUE','BLEND','CLIP','HASHED'}:
            row['state'] = 'AUTO'
        if not math.isfinite(float(row['alpha'])) or not 0 <= float(row['alpha']) <= 1:
            raise RuntimeError('材质 Alpha 超出0..1')
        if not math.isfinite(float(row['outline'])) or not 0 <= float(row['outline']) <= 5:
            raise RuntimeError('描边宽度超出0..5')
        palette = row.get('palette')
        if palette is not None and (len(palette) != 3 or not all(math.isfinite(float(x)) and 0 <= float(x) <= 1 for x in palette)):
            row['palette'] = None
    return sorted(rows, key=lambda r: r['slot'])


def _mapping_digest(rows):
    # Evidence/diagnostics are not user controls. Float properties roundtrip as f32.
    def _row_dict(r):
        d = {
            k: ([round(float(x), 6) for x in r[k]] if k == 'palette' and r.get(k) else
                round(float(r.get(k, 1. if k == 'alpha' else 0.)), 6) if k in {'alpha', 'outline'} else
                r.get(k, True) if k == 'render_overlay' else r.get(k))
            for k in ('slot', 'name', 'stem', 'role', 'backend', 'state', 'alpha', 'outline', 'palette', 'cull', 'render_overlay', 'transparency')
        }
        if r.get('special_surface') not in (None, 'NONE'):
            d['special_surface'] = r['special_surface']
        if r.get('backend') == 'PMX_STYLIZED':
            d['pmx_preset'] = r.get('pmx_preset')
            d['face_shade_mode'] = r.get('face_shade_mode')
            d['face_sdf_path'] = r.get('face_sdf_path') or ''
        elif (r.get('face_sdf_source') or 'AUTO') != 'AUTO':
            d['face_sdf_source'] = r.get('face_sdf_source')
            d['face_sdf_path'] = r.get('face_sdf_path') or ''
        return d
    return validation.digest([_row_dict(r) for r in sorted(rows, key=lambda x: x['slot'])])


def _dependencies(data, *, scene=None):
    owner = data.get('owner')

    def _resolve_group(key, name):
        ng = bpy.data.node_groups.get(name)
        if ng is not None and (not owner or ng.get('zzz_owner') in (None, owner)):
            return ng
        if owner:
            for cand in bpy.data.node_groups:
                if cand.get('zzz_owner') != owner:
                    continue
                if key == 'LightHead' and cand.get('zzz_role') == 'light_head':
                    return cand
                if key == 'Outline' and cand.get('zzz_toon_role') == 'ZZZ_Toon_Outline':
                    return cand
                if key == 'ToonCore' and cand.bl_idname == 'ShaderNodeTree' and cand.get('zzz_toon_role') == 'ZZZ_Toon_Core':
                    return cand
        return bpy.data.node_groups[name]

    def _resolve_object(key, name, groups_map):
        ob = bpy.data.objects.get(name)
        if ob is not None:
            if key == 'Camera' and ob.type == 'CAMERA':
                return ob
            if key == 'Sun' and ob.type == 'LIGHT':
                return ob
            if key not in {'Camera', 'Sun'} and (not owner or ob.get('zzz_owner') in (None, owner)):
                return ob
        if key == 'Camera':
            if scene is not None and getattr(scene, 'camera', None) is not None and scene.camera.type == 'CAMERA':
                return scene.camera
        if key == 'Sun':
            lh = groups_map.get('LightHead')
            if lh is not None:
                cand = lh.get('zzz_default_light') or lh.get('zzz_main_light')
                if cand is not None and getattr(cand, 'type', None) == 'LIGHT':
                    return cand
        if owner and key in {'HeadCenter', 'HeadForward', 'HeadRight'}:
            lh = groups_map.get('LightHead')
            if lh is not None:
                for node in lh.nodes:
                    if node.bl_idname == 'GeometryNodeStoreNamedAttribute' and node.inputs['Name'].default_value == key:
                        val_in = node.inputs.get('Value')
                        if val_in and val_in.is_linked:
                            src = val_in.links[0].from_node
                            if src.bl_idname == 'GeometryNodeObjectInfo' and src.inputs['Object'].default_value is not None:
                                return src.inputs['Object'].default_value
        return bpy.data.objects[name]

    def _resolve_collection(key, name):
        col = bpy.data.collections.get(name)
        if col is not None and (not owner or col.get('zzz_owner') in (None, owner)):
            return col
        if owner:
            role_map = {'Collection': 'body', 'Eye': 'eye', 'Hair': 'hair'}
            want = role_map.get(key)
            for cand in bpy.data.collections:
                if cand.get('zzz_owner') == owner and (
                        (want and cand.get('zzz_collection_role') == want)
                        or (cand.name.split('.')[0] == key)
                ):
                    return cand
        return bpy.data.collections[name]

    try:
        groups_map = {k: _resolve_group(k, v) for k, v in data['groups'].items()}
        keep_map = {k: _resolve_object(k, v, groups_map) for k, v in data['keep'].items()}
        col_map = {k: _resolve_collection(k, v) for k, v in data['collections'].items()}
        return groups_map, keep_map, col_map
    except (KeyError, ReferenceError) as exc:
        raise RuntimeError('已配置的必需渲染依赖丢失，请文件回退: '+str(exc)) from exc


def _set_checkpoint(context, root, path, *, scene=None):
    target_scene = scene if scene is not None else getattr(context, 'scene', None)
    if root is not None:
        root['zzz_checkpoint'] = str(path)
    if target_scene is not None:
        target_scene['zzz_checkpoint'] = str(path)
        if hasattr(target_scene, 'zzz_toon'):
            target_scene.zzz_toon.checkpoint_path = str(path)


def _safe_write_json(path, value):
    try:
        transaction.write_json(path, value)
    except Exception:
        pass


def sync_member_ui(scene, member):
    """Synchronize scene.zzz_toon controls to a configured member without firing clear_scan."""
    if scene is None or member is None or not hasattr(scene, 'zzz_toon'):
        return
    settings = scene.zzz_toon
    data = json.loads(member.root['zzz_run'])
    mode = data.get('mode', 'GAME_JSON')
    ui_hooks.set_populating(True)
    try:
        settings.resource_dir = data.get('resource_dir', '')
        settings.no_resource_mode = mode == 'PMX_STYLIZED'
        settings.outline_scale = float(data.get('outline_scale', settings.outline_scale))
        hsv = data.get('chrome_hsv')
        if hsv and len(hsv) == 3:
            settings.chrome_hue, settings.chrome_sat, settings.chrome_val = (float(x) for x in hsv)
        ui_hooks.populate(settings, {'rows': data.get('mapping', []), 'resource_dir': data.get('resource_dir', ''), 'mode': mode})
        settings.scan_root = member.root
        settings.scan_mode = mode
        try:
            parts = characters.slot_parts(scene, member.owner)
            settings.scan_slots = material_slot_signature(list(parts.values()))
        except (ValueError, RuntimeError):
            settings.scan_slots = ''
        if hasattr(settings, 'row_index'):
            count = len(settings.rows)
            settings.row_index = min(max(0, int(settings.row_index)), count - 1) if count else 0
        if hasattr(settings, 'face_light'):
            gn = bpy.data.node_groups.get(data.get('groups', {}).get('LightHead', ''))
            face_ob = gn.get(queries.LIGHT_FACE_KEY) if gn is not None else None
            settings.face_light = queries._valid_sun(face_ob)
        if hasattr(settings, 'show_unproven_overlays'):
            overlay_cols = [
                col for col in bpy.data.collections
                if col.get('zzz_owner') == member.owner and col.get('zzz_collection_role') == 'unproven_overlay'
            ]
            if overlay_cols:
                settings.show_unproven_overlays = not any(col.hide_render for col in overlay_cols)
        if hasattr(settings, 'skin_smooth') and hasattr(settings, 'skin_smooth_strength'):
            from .shader import skin_smooth_gn
            skin_state = skin_smooth_gn.read_scene_state(scene)
            if skin_state is not None:
                settings.skin_smooth = bool(skin_state['enabled'])
                settings.skin_smooth_strength = float(skin_state['strength'])
    finally:
        ui_hooks.set_populating(False)


def _phase(scene, root, value):
    root['zzz_phase'] = scene['zzz_phase'] = value


def _disk_policy(context):
    """每次配置约写 61MB：返回（保留运行目录数，回退点存档档位）。"""
    settings = getattr(getattr(context, 'scene', None), 'zzz_toon', None)
    keep = getattr(settings, 'keep_runs', 0) if settings is not None else 0
    archives = getattr(settings, 'rollback_archives', 'FULL') if settings is not None else 'FULL'
    if archives not in {'FULL', 'PRE_ONLY', 'NONE'}:
        archives = 'FULL'
    return max(0, int(keep or 0)), archives


def _chrome_hsv(context):
    """镀铬金色 HSV（D4）：面板可调，构建前写入着色器构建器。"""
    settings = getattr(getattr(context, 'scene', None), 'zzz_toon', None)
    if settings is None:
        return (0.49, 1.45, 0.87)
    return (float(getattr(settings, 'chrome_hue', 0.49)),
            float(getattr(settings, 'chrome_sat', 1.45)),
            float(getattr(settings, 'chrome_val', 0.87)))


def _live_checkpoints():
    """清理旧运行目录时必须保留的路径：当前打开的工程与各场景正在用的回退点。"""
    paths = [bpy.data.filepath]
    for scene in [*bpy.data.scenes, *(obj for obj in bpy.data.objects if obj.get('zzz_run') or obj.get('zzz_checkpoint'))]:
        value = scene.get('zzz_checkpoint')
        if value:
            paths.append(value)
        owner_run = scene.get('zzz_run')
        if owner_run:
            try:
                paths.append(json.loads(owner_run).get('output', ''))
            except (TypeError, ValueError):
                pass
    return [p for p in paths if p]


def _save_new(path):
    path = Path(path).resolve()
    if path.exists():
        raise RuntimeError('拒绝覆盖已有工程: '+str(path))
    before = transaction.material_save_state()
    try:
        result = bpy.ops.wm.save_as_mainfile(filepath=str(path),check_existing=False,compress=True)
    except Exception:
        transaction.verify_material_save_state(before, path)
        raise
    transaction.verify_material_save_state(before, path)
    if result != {'FINISHED'} or not path.is_file() or path.stat().st_size < 1024:
        raise RuntimeError('保存工程未完成，不能报告成功')
    return validation.artifact(path)


def _existing(context, root, resource_dir, outline_scale, *, mode=None):
    data = json.loads(root['zzz_run'])
    if (data.get('version') not in {VERSION, '0.8.40', '0.8.39', '0.8.29'} or data.get('mesh_guard_schema') != validation.MESH_GUARD_SCHEMA
            or data.get('render_policy') != game_bridge.RENDER_POLICY):
        raise RuntimeError('这是旧版配置或旧守卫格式；请在原文件回退点/原PMX上使用新版，不能转换或重设旧基线')
    existing_mode = data.get('mode', 'GAME_JSON')
    if mode is not None and mode != existing_mode:
        raise RuntimeError('渲染模式已改变（免资源 vs 游戏资源），请文件回退后重新配置')
    if root.get('zzz_phase') not in {'configured_saved','render_failed','rendered'}:
        raise RuntimeError('此前配置未完成，请打开文件回退点')
    if root.get('zzz_physics_phase') in {'failed','building'}:
        raise RuntimeError('物理此前构建未完成，请打开最新02回退点')
    scene = context.scene
    try:
        member = characters.resolve_root(scene, root)
    except ValueError as exc:
        raise RuntimeError(f'请切换到已配置的渲染场景 · {exc}') from exc
    if member.owner != data['owner']:
        raise RuntimeError('角色身份与运行记录不符，请使用原回退点')
    if existing_mode == 'GAME_JSON' and _resource_path(resource_dir) != data['resource_dir']:
        raise RuntimeError('资源目录已改变，请文件回退再配置')
    if abs(float(outline_scale)-data['outline_scale']) > 1e-6:
        raise RuntimeError('描边参数改变，请文件回退重新配置，不重复叠加')
    if 'chrome_hsv' in data and any(abs(float(a)-float(b)) > 1e-6 for a, b in zip(data['chrome_hsv'], _chrome_hsv(context))):
        raise RuntimeError('镀铬金色参数改变，请文件回退重新配置')
    return _validate_member(context, root, data)


def _validate_member(context, root, data):
    scene = context.scene
    for path, expected in data['resource_hashes'].items():
        if not Path(path).is_file() or validation.file_hash(path) != expected:
            raise RuntimeError('本次实际使用的增强资源已改变，请文件回退: '+path)
    try:
        parts = characters.slot_parts(scene, data['owner'])
    except ValueError as exc:
        raise RuntimeError(f'{exc}，请使用原回退点') from exc
    _, model_type = mmd_adapter.native()
    rig = model_type(root)
    arm = rig.armature()
    if arm is None:
        raise RuntimeError('角色骨架缺失，请使用原回退点')
    context.view_layer.update()
    if validation.skeleton(arm) != data['skeleton'] or validation.mesh_state(parts) != data['mesh'] or not validation.shader_state_matches(parts, root.get('zzz_member_shader', data['shader'])):
        raise RuntimeError('原骨 rest/网格/渲染挂接被外部修改，拒绝静默重建；请文件回退')
    if validation.digest(validation.material_targets(root)) != data['material_targets']:
        raise RuntimeError('原生材质Morph目标引用或材质ID被修改，请文件回退')
    dependencies.verify_retained_images(data.get('retained_images',[]))
    groups,keep,cols = _dependencies(data, scene=scene)
    validation.scene_gate(scene, parts, groups, keep, cols, root, arm,
                          scene.get('zzz_compositor_digest') or data['compositor'],
                          eye_layer=data.get('eye_layer', 'Eye'))
    if root.mmd_root.is_built:
        mmd_adapter.validate_physics(context,rig,root,arm)
    return data,parts,rig,arm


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


def _preflight_meshes(context, root, arm, meshes):
    # Non-character-gated constraints only. No scale/head-name/bone-count/JSON/pose
    # admission rule: generic shading keeps original rest, weights, animation, IDs.
    if not arm or not len(arm.data.bones):
        raise RuntimeError('MMD骨架数据丢失，无法保留原生动作入口')
    for ob in meshes:
        if ob.library or ob.data.library:
            raise RuntimeError('模型为只读链接库，请先创建本地可编辑副本: '+ob.name)
        others = [o for o in bpy.data.objects if o.type == 'MESH' and o.data == ob.data and o not in meshes]
        if others:
            raise RuntimeError('mesh数据与其它模型共用，请先单用户化，避免修改其它模型: '+ob.name)
        if not len(ob.data.polygons):
            continue
        if any(m.type == 'NODES' and m.node_group and m.node_group.get('zzz_owner') for m in ob.modifiers):
            raise RuntimeError('模型已有其它运行的仿ZZZ挂接，请使用原文件回退点')
    source = mmd_adapter.original_materials(meshes)
    if not source:
        raise RuntimeError('导入模型没有任何材质，请先用MMD Tools正常导入PMX')
    # In-place wrapping changes only the selected model's materials. Reject actual
    # outside-object sharing rather than confusing native Morph ID references.
    for ob in bpy.data.objects:
        if ob.type == 'MESH' and ob not in meshes and any(m in source for m in ob.data.materials):
            raise RuntimeError('材质与其它模型共用，请先单用户化: '+ob.name)


def _apply(parts, source_materials, rows, groups, directory, owner, outline_scale, root,
           *, mode='GAME_JSON', face_uv_anchor=None, model_scale=1.0, camera=None,
           skin_smooth=False, skin_smooth_strength=0.65):
    from .application import apply
    return apply(parts, source_materials, rows, groups, directory, owner, outline_scale, root,
                 mode=mode, face_uv_anchor=face_uv_anchor, model_scale=model_scale, camera=camera,
                 skin_smooth=skin_smooth, skin_smooth_strength=skin_smooth_strength)


def _render(scene, output, samples, resolution, *, aspect_ratio=None):
    from .scene import renderer as scene_renderer
    from .shader import fringe_depth
    scene_renderer.sync_eye_layer(scene)
    size = (stage_presets.resolution_for_aspect(resolution, aspect_ratio)
            if resolution is not None else (scene.render.resolution_x, scene.render.resolution_y))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    target = output / '仿ZZZ渲染_正面.png'
    index = 2
    while target.exists():
        target = output / ('仿ZZZ渲染_正面_%03d.png' % index)
        index += 1
    with queries.temporary_render_output(scene):
        scene.eevee.taa_render_samples = int(samples)
        scene.render.resolution_x, scene.render.resolution_y = size
        scene.render.filepath = str(target)
        queries.set_image_format(scene.render.image_settings, 'PNG', 'RGBA')
        main_layer = scene.view_layers.get('ViewLayer')
        if main_layer is not None:
            with bpy.context.temp_override(scene=scene, view_layer=main_layer):
                fringe_depth.update(scene, bpy.context.evaluated_depsgraph_get())
        result = bpy.ops.render.render(write_still=True, scene=scene.name)
    if result != {'FINISHED'} or not target.is_file() or not target.stat().st_size:
        raise RuntimeError('渲染未完成')
    return str(target)


def _render_checked(scene, root, output, samples, resolution, *, aspect_ratio=None, context=None):
    try:
        if characters.REGISTRY in scene:
            if not validation.configured_graph_matches(scene, authored=True):
                raise RuntimeError('场景共享配置或参与角色校验失败')
            ctx = context if context is not None else bpy.context
            members = characters.list_characters(scene)
            if not members or any(member.error for member in members):
                raise RuntimeError('场景共享配置或参与角色校验失败')
            main_layer = scene.view_layers.get('ViewLayer')
            if main_layer is not None:
                with ctx.temp_override(scene=scene, view_layer=main_layer):
                    for member in members:
                        _validate_member(ctx, member.root, json.loads(member.root['zzz_run']))
            else:
                for member in members:
                    _validate_member(ctx, member.root, json.loads(member.root['zzz_run']))
        image=_render(scene,output,samples,resolution,aspect_ratio=aspect_ratio);_phase(scene,root,'rendered');return image
    except Exception as exc:
        _phase(scene,root,'render_failed')
        _safe_write_json(Path(output)/'渲染失败_配置已保存可重试.json',{'error':str(exc),'checkpoint':root.get('zzz_checkpoint','')})
        raise RuntimeError('配置已保存，渲染失败可再次点击: '+str(exc)) from exc


def _has_id_animation(item):
    ad = getattr(item, 'animation_data', None)
    if ad is None:
        return False
    if getattr(ad, 'action', None) is not None:
        return True
    return any(getattr(s, 'action', None) is not None for t in getattr(ad, 'nla_tracks', ()) for s in getattr(t, 'strips', ()))


def _inherit_source_vmd_camera_and_range(source_scene, target_scene):
    """Carry over an animated MMD_Camera and animation frame range from source_scene on first configure."""
    if source_scene is None or target_scene is None or source_scene == target_scene:
        return None
    linked_cam = None
    for ob in source_scene.objects:
        if getattr(ob, 'mmd_type', None) != 'CAMERA':
            continue
        cam_child = next((c for c in getattr(ob, 'children', ()) if c.type == 'CAMERA'), None)
        if cam_child is None:
            continue
        if not (_has_id_animation(ob) or _has_id_animation(cam_child) or _has_id_animation(getattr(cam_child, 'data', None))):
            continue
        chain = [cam_child, ob]
        cur = ob.parent
        while cur is not None and cur not in chain:
            chain.append(cur)
            cur = cur.parent
        for item in reversed(chain):
            if item.name not in target_scene.objects:
                target_scene.collection.objects.link(item)
        target_scene.camera = cam_child
        linked_cam = cam_child.name
        break
    if linked_cam is not None or (
        (source_scene.frame_start != 1 or source_scene.frame_end != 250)
        and any(_has_id_animation(o) for o in source_scene.objects)
    ):
        start = int(source_scene.frame_start)
        end = int(source_scene.frame_end)
        if start > target_scene.frame_end:
            target_scene.frame_end = end
        target_scene.frame_start = start
        target_scene.frame_end = end
        cache = getattr(getattr(target_scene, 'rigidbody_world', None), 'point_cache', None)
        if cache is not None:
            cache.frame_start, cache.frame_end = start, end
    return linked_cam


def _inherit_ui(scene, root, rows, directory, output, outline_scale, samples, resolution,
                eye_opacity=None, brow_opacity=None, mode='GAME_JSON',
                stage_preset=None, aspect_ratio=None, light_preset=None, floor_collider=None,
                stage_options=None, chrome_hsv=None, show_unproven_overlays=None,
                skin_smooth=None, skin_smooth_strength=None,
                viewport_eye_preview=None, fast_preview=None):
    if not hasattr(scene,'zzz_toon'):return
    settings=scene.zzz_toon
    ui_hooks.set_populating(True)
    try:
        settings.no_resource_mode = (mode == 'PMX_STYLIZED')
        settings.resource_dir,settings.output_dir=directory,str(output)
        settings.outline_scale,settings.samples,settings.resolution=outline_scale,samples,resolution
        if chrome_hsv is not None and len(chrome_hsv) == 3:
            if hasattr(settings, 'chrome_hue'):
                settings.chrome_hue = float(chrome_hsv[0])
            if hasattr(settings, 'chrome_sat'):
                settings.chrome_sat = float(chrome_hsv[1])
            if hasattr(settings, 'chrome_val'):
                settings.chrome_val = float(chrome_hsv[2])
        if show_unproven_overlays is not None and hasattr(settings, 'show_unproven_overlays'):
            settings.show_unproven_overlays = bool(show_unproven_overlays)
        if skin_smooth is not None and hasattr(settings, 'skin_smooth'):
            settings.skin_smooth = bool(skin_smooth)
        if skin_smooth_strength is not None and hasattr(settings, 'skin_smooth_strength'):
            settings.skin_smooth_strength = float(skin_smooth_strength)
        # 视口预览开关是渲染场景里的属性（驱动器直接读它），配置后要跟着源场景走。
        if viewport_eye_preview is not None and hasattr(settings, 'viewport_eye_preview'):
            settings.viewport_eye_preview = bool(viewport_eye_preview)
        if fast_preview is not None and hasattr(settings, 'fast_preview'):
            settings.fast_preview = bool(fast_preview)
        if eye_opacity is not None:
            settings.eye_opacity = float(eye_opacity)
        if brow_opacity is not None:
            settings.brow_opacity = float(brow_opacity)
        if stage_preset is not None and stage_preset in stage_presets.STAGE_PRESETS:
            settings.stage_preset = stage_preset
        if aspect_ratio is not None and aspect_ratio in stage_presets.ASPECT_RATIOS:
            settings.aspect_ratio = aspect_ratio
        if light_preset is not None and light_preset in stage_presets.LIGHT_PRESETS:
            settings.light_preset = light_preset
        if floor_collider is not None:
            settings.floor_collider = bool(floor_collider)
        if stage_options:
            for key in ('stage_color', 'stage_accent_color', 'stage_shadow_strength',
                        'framing_preset', 'camera_lens', 'dof_enabled', 'dof_fstop',
                        'vmd_camera_yield', 'render_preset', 'video_format', 'motion_include_camera'):
                if key in stage_options and stage_options[key] is not None and hasattr(settings, key):
                    setattr(settings, key, stage_options[key])
    finally:
        ui_hooks.set_populating(False)
    ui_hooks.populate(settings,{'rows':rows,'resource_dir':directory,'mode':mode,'profile':None,'warnings':[], 'errors':[], 'catalog':[]})
    settings.scan_root, settings.scan_mode = root, mode
    settings.checkpoint_path=root.get('zzz_checkpoint','')
    settings.status=('纯 PMX 免资源配置完成；原骨架、网格、材质ID与Morph入口保留。'
                     if mode == 'PMX_STYLIZED'
                     else '通用配置完成：使用所选游戏JSON/贴图；原骨架、网格、材质ID与Morph入口保留。')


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
            if joining:
                from .scene import look_profiles

                look_profiles.save(scene, '__auto__', owner=owner)
                if hasattr(scene, 'zzz_toon'):
                    scene.zzz_toon.look_categories = {'material'}
                    sync_member_ui(scene, new_member)
            elif getattr(scene, 'zzz_toon', None) is not None:
                from .scene import look_profiles

                look_profiles.save(scene, '__auto__', owner=owner)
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


def build_physics(context, output_dir=None):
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
        root['zzz_physics_phase']='building';report.update(mmd_adapter.build_physics(context,rig,root,arm,parts))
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


def build_scene_physics(context, output_dir=''):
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
            result = mmd_adapter.build_physics(context, rig, root, arm, parts, verify_integrity=False)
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
