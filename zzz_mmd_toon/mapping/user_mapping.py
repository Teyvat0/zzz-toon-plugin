# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit user decisions for material slots: pick a JSON, or keep the MMD original.

Decisions are plain data (zzz_mapping.json); no character names appear in code.
A choice must be one of the slot's own offered choices (resource JSONs that have, or
can complete from the slot's atlas family, every required map). Nothing is guessed.
"""
import json
import re
from pathlib import Path

from ..core.constants import is_additive_overlay

FILE = 'zzz_mapping.json'
SCHEMA = 'zzz-user-mapping.v1'
MAX_CHOICES = 80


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


def save(directory, rows, material_names):
    if not str(directory or '').strip():
        return ''
    slots = []
    for r in rows:
        sdf_src = r.get('face_sdf_source') or 'AUTO'
        sdf_path = str(r.get('face_sdf_path') or '').strip()
        if (r.get('user_selected')
                or r.get('cull') in ('ON', 'OFF')
                or r.get('transparency') in ('ON', 'OFF')
                or sdf_src != 'AUTO'):
            item = {
                'slot': int(r['slot']), 'name': material_names[int(r['slot'])],
                'keep_original': bool(r.get('keep_original')) and bool(r.get('user_selected')),
                'stem': r.get('stem') or '', 'cull': r.get('cull') or 'AUTO',
                'transparency': r.get('transparency') or 'AUTO',
            }
            if sdf_src != 'AUTO':
                item['face_sdf_source'] = sdf_src
                if sdf_path:
                    item['face_sdf_path'] = sdf_path
            slots.append(item)
    data = {'schema': SCHEMA, 'slots': slots}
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


def apply_saved(plan):
    """Re-apply saved decisions to a fresh plan; mismatching slots are only reported."""
    data = load(plan.get('resource_dir'))
    if data is None:
        return plan
    if 'error' in data:
        plan['warnings'].append(data['error'])
        return plan
    names = plan['material_names']
    applied = 0
    for item in data['slots']:
        try:
            slot = int(item['slot'])
            row = plan['rows'][slot]
            if names[slot] != item.get('name'):
                raise ValueError('name')
            flag_changed = False
            if item.get('cull') in ('ON', 'OFF'):
                row['cull'] = item['cull']
                flag_changed = True
            if item.get('transparency') in ('ON', 'OFF'):
                row['transparency'] = item['transparency']
                flag_changed = True
            if item.get('face_sdf_source') in {'BUILTIN_FEMALE_01', 'BUILTIN_FEMALE_02', 'BUILTIN_FEMALE_03', 'BUILTIN_MALE_01', 'CUSTOM_SDF', 'MATH_SDF'}:
                row['face_sdf_source'] = item['face_sdf_source']
                if item.get('face_sdf_path'):
                    row['face_sdf_path'] = str(item['face_sdf_path'])
                flag_changed = True
            if item.get('keep_original'):
                stale_additive = is_additive_overlay(row.get('name')) and bool(row.get('stem'))
                keep(row)
                applied += 1
                if stale_additive:
                    note = ('槽 %s（%s）此前被手动设为「保留MMD原材质」；当前版本已能自动绑定加法叠层，'
                            '若要恢复请在该行改回自动或重新选择 JSON。' % (slot, item.get('name')))
                    plan.setdefault('warnings', []).append(note)
                    row.setdefault('warnings', []).append(note)
            elif item.get('stem'):
                if row.get('stem') != item['stem'] or row.get('keep_original'):
                    choose(row, item['stem'])
                    applied += 1
                elif flag_changed:
                    applied += 1
            elif flag_changed:
                applied += 1
        except (KeyError, IndexError, ValueError, TypeError, RuntimeError):
            plan['warnings'].append('已保存的映射不再适用，已忽略: 槽 %s / %s' % (item.get('slot'), item.get('name')))
    if applied:
        decided = {r['slot'] for r in plan['rows'] if r.get('stem') or r.get('user_selected')}
        def _err_slot(msg):
            m = re.match(r'^(\d+)\s', str(msg))
            return int(m.group(1)) if m else None
        for key in ('slot_errors', 'errors'):
            plan[key][:] = [e for e in plan[key] if _err_slot(e) not in decided]
        plan['warnings'].append('已载入 %s：%d 个槽使用用户保存的选择' % (FILE, applied))
        summary = plan.get('summary')
        if summary:
            summary['mapped'] = sum(bool(r['stem']) for r in plan['rows'])
            summary['unresolved'] = sum(not r['stem'] for r in plan['rows'])
    return plan
