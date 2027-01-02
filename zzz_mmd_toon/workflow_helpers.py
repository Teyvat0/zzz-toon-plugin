# SPDX-License-Identifier: GPL-3.0-or-later
"""仿ZZZ渲染主流程辅助函数：扫描缓存、签名、映射整理、依赖解析、UI 同步与渲染检查。"""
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

VERSION = '0.9.7.1'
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
                if 'pmx_hair_spec_mode' in override:
                    hm = str(override['pmx_hair_spec_mode'] or 'AUTO').upper()
                    if hm not in {'AUTO', 'PROCEDURAL', 'TEXTURE'}:
                        raise RuntimeError('无效头发高光模式: ' + hm)
                    row['pmx_hair_spec_mode'] = hm
                if 'pmx_auto_metal_parts' in override:
                    row['pmx_auto_metal_parts'] = bool(override['pmx_auto_metal_parts'])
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
            row.setdefault('pmx_hair_spec_mode', 'AUTO')
            row.setdefault('pmx_auto_metal_parts', preset in {'cloth', 'leather', 'stocking'})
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
            if (r.get('pmx_hair_spec_mode') or 'AUTO') != 'AUTO':
                d['pmx_hair_spec_mode'] = str(r['pmx_hair_spec_mode']).upper()
            default_metal = r.get('pmx_preset') in {'cloth', 'leather', 'stocking'}
            if 'pmx_auto_metal_parts' in r and bool(r['pmx_auto_metal_parts']) != default_metal:
                d['pmx_auto_metal_parts'] = bool(r['pmx_auto_metal_parts'])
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
        if hasattr(settings, 'eye_through_mode'):
            from .shader import hair_veil
            if hair_veil.is_enabled(scene, member.owner):
                settings.eye_through_mode = 'LIGHTWEIGHT'
            else:
                comp = queries.scene_compositor_tree(scene)
                eye_node = comp.nodes.get(characters.eye_node_name(scene, member.owner)) if comp else None
                if eye_node is not None:
                    e_sock = eye_node.inputs.get('EyeOpacity')
                    b_sock = eye_node.inputs.get('BrowOpacity')
                    e_val = float(e_sock.default_value) if e_sock is not None and not e_sock.is_linked else 1.0
                    b_val = float(b_sock.default_value) if b_sock is not None and not b_sock.is_linked else 1.0
                    settings.eye_through_mode = 'OFF' if (e_val <= 1e-4 and b_val <= 1e-4) else 'HIGH_PRECISION'
                else:
                    settings.eye_through_mode = 'HIGH_PRECISION'
        if hasattr(settings, 'prevent_inter_char_shadow'):
            from .scene import lighting
            settings.prevent_inter_char_shadow = bool(
                lighting.character_shadow_isolation_status(scene).get('enabled', False)
            )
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
    if (data.get('version') not in (characters.SUPPORTED_RUN_VERSIONS | {VERSION}) or data.get('mesh_guard_schema') != validation.MESH_GUARD_SCHEMA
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
    candidates = []
    active_cam = getattr(source_scene, 'camera', None)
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
        candidates.append((cam_child, chain))
    if candidates:
        chosen = None
        if active_cam is not None:
            chosen = next((item for item in candidates if active_cam in item[1]), None)
        if chosen is None:
            chosen = candidates[0]
        cam_child, chain = chosen
        for item in reversed(chain):
            if item.name not in target_scene.objects:
                target_scene.collection.objects.link(item)
        target_scene.camera = cam_child
        linked_cam = cam_child.name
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


