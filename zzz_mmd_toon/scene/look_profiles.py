# SPDX-License-Identifier: GPL-3.0-or-later
"""Local look profiles of approved settings. Profiles never store material bindings."""
from collections import Counter, defaultdict
import hashlib
import json
import math

import numpy as np
from pathlib import Path

from ..core import characters, queries, validation
from . import compositor_post, stage

SCHEMA = 1
CATEGORIES = ('look', 'material', 'light', 'post')
SETTING_FIELDS = {
    'look': ('view_exposure',),
}


def owned_meshes(scene, owner=None):
    owner = characters.active_owner(scene) if owner is None else owner
    if owner:
        yield from (obj for obj in scene.objects if obj.type == 'MESH' and obj.get('zzz_owner') == owner)


def material_cores(scene, owner=None):
    owner = characters.active_owner(scene) if owner is None else owner
    seen = set()
    for obj in sorted(owned_meshes(scene, owner), key=lambda ob: (ob.get('zzz_source_slot', -1), ob.name)):
        for material in obj.data.materials:
            if not material or not material.node_tree or material.name in seen:
                continue
            wrapper = material.node_tree.nodes.get('ZZZ_GameEnhancement')
            tree = wrapper.node_tree if wrapper is not None and wrapper.type == 'GROUP' else material.node_tree
            core = tree.nodes.get('ZZZ_Toon') if tree is not None else None
            if core is None or core.type != 'GROUP' or core.node_tree.get('zzz_owner') != owner:
                continue
            seen.add(material.name)
            yield obj, material, core


def _addresses(scene, *, legacy_angles=False, owner=None):
    settings = scene.zzz_toon
    for category, fields in SETTING_FIELDS.items():
        for name in fields:
            field = settings.bl_rna.properties[name]
            yield (category, '', '', name), settings, name, {
                'type': 'FLOAT', 'min': field.hard_min, 'max': field.hard_max,
            }
    view = scene.view_settings
    if hasattr(view, 'use_white_balance'):
        for name, attr in (('view_temperature', 'white_balance_temperature'), ('view_tint', 'white_balance_tint')):
            field = view.bl_rna.properties[attr]
            yield ('look', '', '', name), view, attr, {
                'type': 'FLOAT', 'min': field.hard_min, 'max': field.hard_max,
            }
        yield ('look', '', '', 'use_white_balance'), view, 'use_white_balance', {'type': 'BOOL'}
    sun = stage._current_sun(scene)
    if sun is not None and sun.type == 'LIGHT' and sun.data.type == 'SUN':
        if legacy_angles:
            for name in ('sun_azimuth', 'sun_elevation'):
                field = settings.bl_rna.properties[name]
                yield ('light', '', '', name), settings, name, {
                    'type': 'FLOAT', 'min': field.hard_min, 'max': field.hard_max,
                }
        else:
            yield ('light', '', '', 'sun_rotation'), sun, '_sun_rotation', {
                'type': 'RGBA', 'min': -1.000001, 'max': 1.000001,
            }
        yield ('light', '', '', 'sun_energy'), sun.data, 'energy', {'type': 'FLOAT', 'min': 0., 'max': 1e6}
        yield ('light', '', '', 'sun_color'), sun.data, 'color', {'type': 'VECTOR', 'min': 0., 'max': 1.}
    for obj, mat, core in material_cores(scene, owner):
        material_type = mat.get('preview_role', 'body')
        slot = str(obj.get('zzz_source_slot', -1))
        outline = core.id_data.nodes.get('ZZZ_Outline_OutlineShader')
        for node in (core, outline):
            if node is None:
                continue
            for name, spec in validation.editable_inputs_spec(node.node_tree).items():
                socket = node.inputs.get(name)
                if socket is not None and not socket.is_linked:
                    yield ('material', material_type, slot, name), socket, 'default_value', spec
    for obj in owned_meshes(scene, owner):
        if 'zzz_source_slot' not in obj:
            continue
        slot = str(obj['zzz_source_slot'])
        role = next((mat.get('preview_role') for mat in obj.data.materials
                     if mat and mat.get('preview_role')), 'body')
        for modifier in obj.modifiers:
            if modifier.type != 'NODES' or modifier.node_group is None:
                continue
            editable = validation.editable_inputs_spec(modifier.node_group)
            for socket in modifier.node_group.interface.items_tree:
                name = socket.name
                if (getattr(socket, 'in_out', '') == 'INPUT' and name in editable
                        and queries.gn_mod_has_input(modifier, socket.identifier)):
                    yield ('material', role, slot, f'GN {name} @ {obj.get("zzz_slot", -1)}'), modifier, socket.identifier, editable[name]
    comp = queries.scene_compositor_tree(scene)
    if comp:
        target_eye = characters.eye_node_name(scene, owner)
        multiplayer = characters.REGISTRY in scene and len(characters.list_characters(scene)) > 1
        for node in comp.nodes:
            if node.type != 'GROUP' or not node.node_tree:
                continue
            character_eye = multiplayer and node.name.startswith('ZZZ_EyeThrough')
            if character_eye and node.name != target_eye:
                continue
            for name, spec in validation.editable_inputs_spec(node.node_tree).items():
                socket = node.inputs.get(name)
                if socket is not None and not socket.is_linked:
                    address = (('material', 'eye', '@eye', name) if character_eye
                               else ('post', '', node.name, name))
                    yield address, socket, 'default_value', spec


def _get(target, attr):
    if attr == '_sun_rotation':
        if target.rotation_mode == 'QUATERNION':
            return tuple(target.rotation_quaternion)
        if target.rotation_mode == 'AXIS_ANGLE':
            from mathutils import Quaternion, Vector

            angle, x, y, z = target.rotation_axis_angle
            axis = Vector((x, y, z))
            return tuple(Quaternion(axis, angle)) if axis.length else (1., 0., 0., 0.)
        return tuple(target.rotation_euler.to_quaternion())
    return queries.gn_mod_get_input(target, attr) if attr.startswith('Socket_') else getattr(target, attr)


def _set(target, attr, value):
    if attr == '_sun_rotation':
        from mathutils import Quaternion

        rotation = Quaternion(value)
        if target.rotation_mode == 'QUATERNION':
            target.rotation_quaternion = rotation
        elif target.rotation_mode == 'AXIS_ANGLE':
            axis, angle = rotation.to_axis_angle()
            target.rotation_axis_angle = (angle, *axis)
        else:
            target.rotation_euler = rotation.to_euler(target.rotation_mode, target.rotation_euler)
        target.update_tag()
    elif attr.startswith('Socket_'):
        queries.gn_mod_set_input(target, attr, value)
        target.id_data.update_tag()
    else:
        setattr(target, attr, value)


def capture(scene, *, owner=None):
    owner = characters.active_owner(scene) if owner is None else owner
    values = []
    seen = set()
    for address, target, attr, _spec in _addresses(scene, owner=owner):
        if address in seen:
            continue
        seen.add(address)
        value = _get(target, attr)
        values.append({'address': list(address), 'value': value if isinstance(value, (int, float)) else list(value)})
    return {'schema': SCHEMA, 'owner': owner, 'source': scene.name,
            'resources': _resources(scene), 'layout': _layout(scene, owner), 'values': values}


def _lut_node(scene):
    tree = queries.scene_compositor_tree(scene)
    return tree.nodes.get('ZZZ_ToneLUT') if tree else None


def _resources(scene):
    image = compositor_post.external_lut_image(_lut_node(scene))
    if image is None:
        return {}
    result = {'external_lut': image.name}
    if image.packed_file:
        result['external_lut_sha256'] = hashlib.sha256(image.packed_file.data).hexdigest()
    return result


def _layout(scene, owner=None):
    slots = defaultdict(list)
    for obj in owned_meshes(scene, owner):
        if 'zzz_source_slot' not in obj or 'zzz_slot' not in obj:
            continue
        part = obj['zzz_slot']
        mesh = obj.data
        roles = sorted({mat.get('preview_role', 'body') for mat in mesh.materials if mat})
        digest = hashlib.sha256()
        positions = np.empty(len(mesh.vertices) * 3, dtype='<f4')
        corners = np.empty(len(mesh.loops), dtype='<i4')
        mesh.vertices.foreach_get('co', positions)
        mesh.loops.foreach_get('vertex_index', corners)
        digest.update(positions)
        digest.update(corners)
        slots[str(obj['zzz_source_slot'])].append([
            part, obj.get('zzz_source_name', ''), roles, digest.hexdigest(),
            len(mesh.vertices), len(mesh.loops), len(mesh.polygons),
        ])
    return {slot: sorted(parts) for slot, parts in slots.items()}


def _slot_identity(parts):
    if not isinstance(parts, list) or not parts or not all(isinstance(part, list) and len(part) == 7 and part[1] for part in parts):
        return None
    return tuple(sorted(json.dumps(part[1:], ensure_ascii=False, sort_keys=True) for part in parts))


def _material_matches(scene, profile, values, targets):
    if profile.get('owner') and profile['owner'] == characters.active_owner(scene):
        return {key: key for key in values if key[0] == 'material'}
    source = profile.get('layout')
    target = _layout(scene) if isinstance(source, dict) else {}
    if source and target and source == target:
        return {key: key for key in values if key[0] == 'material'}
    if isinstance(source, dict):
        # Geometry controls carry the part number in the address. Leave these
        # alone when the independent configuration has a different layout.
        old = {slot: _slot_identity(parts) for slot, parts in source.items()}
        new = {slot: _slot_identity(parts) for slot, parts in target.items()}
        old_count, new_count = Counter(old.values()), Counter(new.values())
        equivalents = {identity: slot for slot, identity in new.items()
                       if identity and new_count[identity] == old_count[identity] == 1}
        matched = {(category, role, equivalents[old[slot]], name): (category, role, slot, name)
                   for category, role, slot, name in values if category == 'material'
                   and not name.startswith('GN ') and old.get(slot) in equivalents}
        for key in values:
            if key[0] == 'material' and key[1] == 'eye' and key[2] == '@eye':
                matched[key] = key
        return matched
    # Schema 1 without layout can only migrate parameters unique on both sides.
    by_role = defaultdict(list)
    counts = Counter((key[1], key[3]) for key, *_ in targets if key[0] == 'material')
    for key in values:
        if key[0] == 'material' and not key[3].startswith('GN '):
            by_role[key[1], key[3]].append(key)
    return {key: by_role[key[1], key[3]][0] for key, *_ in targets if key[0] == 'material'
            and counts[key[1], key[3]] == len(by_role[key[1], key[3]]) == 1}


def _profile_holder(scene, owner=None):
    owner = characters.active_owner(scene) if owner is None else owner
    if owner is None or owner == scene.get('zzz_owner'):
        return scene
    holder = next((member.root for member in characters.list_characters(scene)
                   if member.owner == owner and not member.error), None)
    if holder is None:
        raise ValueError('当前活动角色无效或已移出场景')
    return holder


def _profile_dict(scene, storage):
    return json.loads(_profile_holder(scene).get(storage, '{}'))


def save(scene, name, storage='zzz_look_profiles', *, owner=None):
    holder = _profile_holder(scene, owner)
    profiles = json.loads(holder.get(storage, '{}'))
    profiles[name] = capture(scene, owner=owner)
    holder[storage] = json.dumps(profiles, ensure_ascii=False, allow_nan=False)


def _decode(profile):
    if not isinstance(profile, dict) or profile.get('schema') != SCHEMA or not isinstance(profile.get('values'), list):
        raise ValueError('外观预设格式或版本不兼容')
    values = {}
    for row in profile['values']:
        if not isinstance(row, dict):
            raise ValueError('外观预设参数记录无效')
        address = row.get('address')
        if (not isinstance(address, list) or len(address) != 4
                or not all(isinstance(key, str) for key in address) or address[0] not in CATEGORIES
                or 'value' not in row or tuple(address) in values):
            raise ValueError('外观预设地址无效或重复')
        values[tuple(address)] = row['value']
    return values


def _eye_source_key(address, values, categories):
    """Bridge single-character ('post', '', 'ZZZ_EyeThrough[_<owner>]', name) and
    multiplayer ('material', 'eye', '@eye', name) eye-through addresses so
    saved snapshots survive 1 <-> 2/3 character transitions."""
    if address[0] == 'material' and address[1] == 'eye' and address[2] == '@eye':
        if 'material' in categories or 'post' in categories:
            legacy = ('post', '', 'ZZZ_EyeThrough', address[3])
            if legacy in values:
                return legacy
            for candidate in values:
                if (candidate[0] == 'post' and candidate[2].startswith('ZZZ_EyeThrough')
                        and candidate[3] == address[3]):
                    return candidate
    if address[0] == 'post' and address[2].startswith('ZZZ_EyeThrough'):
        if 'post' in categories or 'material' in categories:
            multi = ('material', 'eye', '@eye', address[3])
            if multi in values:
                return multi
            if address[2] != 'ZZZ_EyeThrough':
                legacy = ('post', '', 'ZZZ_EyeThrough', address[3])
                if legacy in values:
                    return legacy
    return None


def apply(scene, profile, categories=CATEGORIES):
    values = _decode(profile)
    legacy_angles = ('light', '', '', 'sun_rotation') not in values
    targets = list(_addresses(scene, legacy_angles=legacy_angles))
    materials = _material_matches(scene, profile, values, targets) if 'material' in categories else {}
    for address, *_ in targets:
        if address[0] == 'material' and address not in materials:
            alt = _eye_source_key(address, values, categories)
            if alt is not None:
                materials[address] = alt
    mode_key = ('post', '', 'ZZZ_ToneLUT', 'Mode')
    changes, used, notices = [], set(), []
    lut = _lut_node(scene) if 'post' in categories else None
    mode = lut.inputs.get('Mode') if lut is not None else None
    reject_lut = False
    if mode is not None:
        requested = values.get(mode_key, mode.default_value)
        if mode_key in values:
            validation._validate_editable_value('LUT Mode', {'type': 'INT', 'min': 0, 'max': 2}, requested)
        if requested > 1.5:
            bound = _resources(scene)
            expected = profile.get('resources', {})
            if not bound:
                reason = '外部 LUT 缺失或无法读取'
            elif not isinstance(expected, dict):
                reason = '外部 LUT 资源记录无效'
            elif 'external_lut_sha256' in expected:
                reason = '' if expected['external_lut_sha256'] == bound.get('external_lut_sha256') else '当前外部 LUT 内容与预设不符'
            elif 'external_lut' in expected:
                # Older snapshots carry a display name only.
                reason = '' if expected['external_lut'] == bound['external_lut'] else '当前外部 LUT 与预设不符'
            else:
                reason = ''
            if reason:
                reject_lut = True
                notices.append(('post', '', 'External LUT', reason))
                if mode.default_value > 1.5 and not bound:
                    changes.append((mode, 'default_value', 0.))
    for key, target, attr, spec in targets:
        if reject_lut and key[:3] == mode_key[:3]:
            continue
        is_eye_target = (
            (key[0] == 'post' and key[2].startswith('ZZZ_EyeThrough'))
            or (key[0] == 'material' and key[1] == 'eye' and key[2] == '@eye')
        )
        if key[0] not in categories:
            if not is_eye_target:
                continue
            actual = _eye_source_key(key, values, categories)
            if actual is None:
                continue
        else:
            actual = materials.get(key) if key[0] == 'material' else (key if key in values else _eye_source_key(key, values, categories))
        if actual not in values:
            continue
        value = values[actual]
        validation._validate_editable_value(key[-1], spec, value)
        if attr == '_sun_rotation' and not .999 <= math.hypot(*value) <= 1.001:
            raise RuntimeError('主光旋转四元数无效')
        changes.append((target, attr, int(value) if spec['type'] == 'INT' else value))
        used.add(actual)
    # Read every old value before writing. RNA setters may also update other fields.
    before = []
    for target, attr, value in changes:
        old = _get(target, attr)
        before.append((target, attr, old if isinstance(old, (int, float)) else tuple(old)))
    attempted = 0
    try:
        for target, attr, value in changes:
            attempted += 1
            _set(target, attr, value)
    except Exception as exc:
        for target, attr, previous in reversed(before[:attempted]):
            try:
                _set(target, attr, previous)
            except Exception as rollback:
                exc.add_note(f'无法恢复 {attr} · {rollback}')
        raise
    scene.update_tag()
    slots = profile.get('layout')
    unmatched = []
    for key in values:
        if key[0] not in categories or key in used or (reject_lut and key[:3] == mode_key[:3]):
            continue
        if key[0] == 'material':
            parts = slots.get(key[2]) if isinstance(slots, dict) else None
            name = parts[0][1] if _slot_identity(parts) else key[2]
            reason = '槽位或分件无法唯一对应' if slots else '旧预设缺少可确认的槽位信息'
            key = (key[0], key[1], f'{key[2]} {name} · {reason}', key[3])
        unmatched.append(key)
    return notices + unmatched


def differences(a, b):
    a, b = _decode(a), _decode(b)
    return [{'address': key, 'a': a.get(key), 'b': b.get(key)}
            for key in sorted(a.keys() | b.keys()) if a.get(key) != b.get(key)]


def read(path):
    profile = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    _decode(profile)
    return profile


def write(path, profile):
    _decode(profile)
    Path(path).write_text(json.dumps(profile, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def _tweak_values_equal(a, b, tol=1e-5):
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= tol
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))
    return a == b


def _auto_slot_defaults(scene, owner):
    """读取当前角色 __auto__ 快照中各槽位参数的初始默认值（失败返回 None）。"""
    try:
        holder = _profile_holder(scene, owner)
        profiles = json.loads(holder.get('zzz_look_profiles', '{}'))
        profile = profiles.get('__auto__')
        if not profile or profile.get('owner') != owner:
            return None
        values = _decode(profile)
        return {(addr[2], addr[3]): val for addr, val in values.items() if addr[0] == 'material'}
    except (ValueError, TypeError, AttributeError, KeyError):
        return None


def capture_material_tweaks(scene, owner=None, *, only_modified=True):
    """按槽名与可编辑参数抓取当前角色的单槽手调快照（用于重配时自动继承）。

    当 `only_modified=True` 且存在 `__auto__` 快照时，仅记录相对自动初始值有改动的参数。
    """
    owner = characters.active_owner(scene) if owner is None else owner
    if not owner or scene is None:
        return {}
    auto_map = _auto_slot_defaults(scene, owner) if only_modified else None
    tweaks = {}
    for obj, mat, core in material_cores(scene, owner):
        slot_name = str(obj.get('zzz_source_name') or '')
        if not slot_name:
            continue
        slot_id = str(obj.get('zzz_source_slot', -1))
        outline = core.id_data.nodes.get('ZZZ_Outline_OutlineShader')
        bucket = {'core': {}, 'outline': {}}
        for label, node in (('core', core), ('outline', outline)):
            if node is None:
                continue
            for name, spec in validation.editable_inputs_spec(node.node_tree).items():
                sock = node.inputs.get(name)
                if sock is not None and not sock.is_linked:
                    val = sock.default_value
                    enc = val if isinstance(val, (int, float, bool)) else [float(x) for x in val]
                    if auto_map is not None and (slot_id, name) in auto_map:
                        if _tweak_values_equal(enc, auto_map[(slot_id, name)]):
                            continue
                    bucket[label][name] = enc
        if bucket['core'] or bucket['outline']:
            existing = tweaks.setdefault(slot_name, {'core': {}, 'outline': {}})
            existing['core'].update(bucket['core'])
            existing['outline'].update(bucket['outline'])
    return tweaks


def _clamp_tweak_value(val, spec):
    t = spec.get('type')
    lo, hi = spec.get('min'), spec.get('max')
    if t == 'BOOL':
        return bool(val)
    if t == 'INT':
        iv = int(round(float(val)))
        return max(int(lo), min(int(hi), iv)) if lo is not None and hi is not None else iv
    if t == 'FLOAT':
        fv = float(val)
        return max(float(lo), min(float(hi), fv)) if lo is not None and hi is not None else fv
    if t in ('RGBA', 'VECTOR'):
        out = [float(x) for x in val]
        if lo is not None and hi is not None:
            out = [max(float(lo), min(float(hi), x)) for x in out]
        return out
    return val


def carry_material_tweaks(scene, snapshot, owner=None):
    """将此前保存的单槽手调参数安全回写到新配置好的同槽材质（不替换材质绑定）。"""
    owner = characters.active_owner(scene) if owner is None else owner
    if not owner or scene is None or not isinstance(snapshot, dict) or not snapshot:
        return 0
    restored = 0
    for obj, _mat, core in material_cores(scene, owner):
        slot_name = str(obj.get('zzz_source_name') or '')
        bucket = snapshot.get(slot_name)
        if not isinstance(bucket, dict):
            continue
        outline = core.id_data.nodes.get('ZZZ_Outline_OutlineShader')
        for label, node in (('core', core), ('outline', outline)):
            entries = bucket.get(label)
            if node is None or not isinstance(entries, dict):
                continue
            editable = validation.editable_inputs_spec(node.node_tree)
            for name, raw_val in entries.items():
                spec = editable.get(name)
                sock = node.inputs.get(name)
                if spec is None or sock is None or sock.is_linked:
                    continue
                try:
                    sock.default_value = _clamp_tweak_value(raw_val, spec)
                    restored += 1
                except (TypeError, ValueError):
                    continue
    return restored
