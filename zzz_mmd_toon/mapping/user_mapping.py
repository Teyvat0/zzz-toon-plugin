# SPDX-License-Identifier: GPL-3.0-or-later
"""持久化并校验用户对材质槽的手动映射决策（指定 JSON 或保留 MMD 原材质）。

决策以纯数据文件 `zzz_mapping.json` 存储，不含硬编码角色名；手动选项必须落在
该槽有效候选清单内，严禁无根据猜测。
"""
from copy import deepcopy
import json
import re
from pathlib import Path

from ..core.constants import SPECIAL_SURFACE_OPTIONS, is_additive_overlay

FILE = 'zzz_mapping.json'
SCHEMA = 'zzz-user-mapping.v1'
MAX_CHOICES = 80
_SURFACE_CODES = tuple(code for code, *_ in SPECIAL_SURFACE_OPTIONS)
_SDF_CODES = ('AUTO', 'BUILTIN_FEMALE_01', 'BUILTIN_FEMALE_02', 'BUILTIN_FEMALE_03',
              'BUILTIN_MALE_01', 'CUSTOM_SDF', 'MATH_SDF')


def choose(row, stem):
    """Apply the user's JSON choice for one planned row. Raises if not offered."""
    offered = next((c for c in row.get('choices', []) if c['stem'] == stem), None)
    if offered is None:
        raise RuntimeError('%02d %s: 所选JSON「%s」缺少该材质域必需贴图，或不在资源目录中' % (row['slot'], row['name'], stem))
    row.update(stem=stem, keep_original=False, texture_overrides=dict(offered['texture_overrides']),
               preserve_source_texture=is_additive_overlay(row.get('name')), confidence=.5,
               math_face_sdf=bool(offered.get('math_face_sdf')),
               builtin_face_sdf=offered.get('builtin_face_sdf', ''))
    row.pop('json_path', None)
    row.pop('unresolved_reason', None)
    row.setdefault('warnings', []).append('用户手动选择JSON：%s（非自动证据）' % stem)
    row.setdefault('evidence', []).append('user-selected JSON')
    row['user_selected'] = True
    return row


def keep(row):
    row.update(stem='', keep_original=True, texture_overrides={}, preserve_source_texture=False,
               math_face_sdf=False, builtin_face_sdf='')
    row.pop('effect_policy', None)
    row['archive'] = False
    row['user_selected'] = True
    return row


def path_for(directory):
    return Path(directory) / FILE


def encode(rows, material_names):
    slots = []
    for r in rows:
        sdf_src = r.get('face_sdf_source') or 'AUTO'
        sdf_path = str(r.get('face_sdf_path') or '').strip()
        special = r.get('special_surface', 'NONE')
        if (r.get('user_selected') or special in _SURFACE_CODES[1:]
                or r.get('cull') in ('ON', 'OFF')
                or r.get('transparency') in ('ON', 'OFF')
                or sdf_src != 'AUTO'):
            item = {
                'slot': int(r['slot']), 'name': material_names[int(r['slot'])],
                'keep_original': bool(r.get('keep_original')) and bool(r.get('user_selected')),
                'cull': r.get('cull') or 'AUTO',
                'transparency': r.get('transparency') or 'AUTO',
            }
            if r.get('user_selected') and not item['keep_original'] and r.get('stem'):
                item['stem'] = r['stem']
                item['user_selected'] = True
            if special in _SURFACE_CODES[1:]:
                item['special_surface'] = special
            if sdf_src != 'AUTO':
                item['face_sdf_source'] = sdf_src
                if sdf_path:
                    item['face_sdf_path'] = sdf_path
            slots.append(item)
    return {'schema': SCHEMA, 'slots': slots}


def save(directory, rows, material_names):
    if not str(directory or '').strip():
        return ''
    data = encode(rows, material_names)
    target = path_for(directory)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    return str(target)


def load(directory):
    target = path_for(directory) if directory else None
    if target is None or not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'error': '无法读取 ' + str(target)}
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('slots'), list):
        return {'error': '映射文件格式不被识别: ' + str(target)}
    return data


def apply_saved(plan, *, data=None, source_label=None):
    """Re-apply saved decisions to a fresh plan; mismatching slots are only reported."""
    data = load(plan.get('resource_dir')) if data is None else data
    if data is None:
        return plan
    if not isinstance(data, dict):
        plan['warnings'].append('映射记录无效')
        return plan
    if 'error' in data:
        plan['warnings'].append(data['error'])
        return plan
    if data.get('schema') != SCHEMA:
        plan['warnings'].append('映射记录版本不受支持')
        return plan
    if not isinstance(data.get('slots'), list):
        plan['warnings'].append('映射槽列表无效')
        return plan
    names = plan['material_names']
    applied = 0
    accepted = set()
    for index, item in enumerate(data['slots'], 1):
        slot = item.get('slot') if isinstance(item, dict) else None
        note = None
        try:
            if type(slot) is not int or not 0 <= slot < len(plan['rows']) or slot in accepted:
                raise ValueError('槽号无效或重复')
            original = plan['rows'][slot]
            if names[slot] != item.get('name') or original.get('slot') != slot:
                raise ValueError('槽名已变化')
            row = deepcopy(original)
            stem, use_original = item.get('stem', ''), item.get('keep_original', False)
            explicit = item.get('user_selected', False)
            if (not isinstance(stem, str) or not isinstance(use_original, bool)
                    or not isinstance(explicit, bool) or (stem and use_original)):
                raise ValueError('材质选择无效')
            changed = False
            for field, choices, default in (
                ('cull', ('AUTO', 'ON', 'OFF'), 'AUTO'),
                ('transparency', ('AUTO', 'ON', 'OFF'), 'AUTO'),
                ('face_sdf_source', _SDF_CODES, 'AUTO'),
                ('special_surface', _SURFACE_CODES, 'NONE'),
            ):
                if field not in item:
                    continue
                value = item[field]
                if value not in choices:
                    raise ValueError(f'{field} 无效')
                current = row.get(field, default)
                if value != current or (field == 'special_surface' and value != default):
                    row[field] = value
                    changed = True
            if 'face_sdf_path' in item:
                if not isinstance(item['face_sdf_path'], str):
                    raise ValueError('SDF 路径无效')
                if row.get('face_sdf_source') not in (None, 'AUTO'):
                    row['face_sdf_path'] = item['face_sdf_path']
            if use_original:
                if is_additive_overlay(row.get('name')) and row.get('stem'):
                    note = (f'槽 {slot}（{names[slot]}）此前被手动设为「保留MMD原材质」；'
                            '当前已能自动绑定加法叠层，若要恢复请改回自动或重新选择 JSON。')
                keep(row)
                changed = True
            elif stem:
                if row.get('stem') != stem or row.get('keep_original'):
                    choose(row, stem)
                    changed = True
                elif explicit:
                    row['user_selected'] = True
                    changed = True
        except (KeyError, IndexError, ValueError, TypeError, RuntimeError) as exc:
            plan['warnings'].append(f'已保存的映射不再适用，已忽略第 {index} 条记录（槽 {slot}） · {exc}')
            continue
        accepted.add(slot)
        if changed:
            if note:
                row.setdefault('warnings', []).append(note)
                plan['warnings'].append(note)
            original.clear()
            original.update(row)
            applied += 1
    if applied:
        decided = {r['slot'] for r in plan['rows'] if r.get('stem') or r.get('user_selected')}
        def _err_slot(msg):
            m = re.match(r'^(\d+)\s', str(msg))
            return int(m.group(1)) if m else None
        for key in ('slot_errors', 'errors'):
            plan[key][:] = [e for e in plan[key] if _err_slot(e) not in decided]
        plan['warnings'].append('已载入 %s：%d 个槽使用用户保存的选择' % (source_label or FILE, applied))
        summary = plan.get('summary')
        if summary:
            summary['mapped'] = sum(bool(r['stem']) for r in plan['rows'])
            summary['unresolved'] = sum(not r['stem'] for r in plan['rows'])
    return plan
