# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent member references, with a read-only adapter for legacy single-character scenes."""
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import json
import re
from typing import Any
from uuid import uuid4

REGISTRY = 'zzz_characters'
SCENE_ID = 'zzz_scene_id'
ACTIVE = 'zzz_active_char_id'
_ROOT_PREFIX = 'zzz_member_root_'
_SCHEMA = 1
_LIMIT = 3
_RUN_VERSIONS = frozenset({'0.8.29', '0.8.39', '0.8.40', '0.9.0', '0.9.1', '0.9.2', '0.9.3', '0.9.4', '0.9.4.1', '0.9.4.2', '0.9.5', '0.9.6', '0.9.7', '0.9.7.1'})
SUPPORTED_RUN_VERSIONS = _RUN_VERSIONS


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{32}', value) is not None


def _object_json(holder, key):
    raw = holder.get(key)
    if not isinstance(raw, str):
        raise ValueError(f'{key} 记录缺失')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f'{key} 记录格式无效')
    return data


@dataclass(frozen=True)
class Character:
    char_id: str
    root: Any
    owner: str
    revision: int
    error: str = ''

    @property
    def label(self):
        return self.root.name if self.root is not None else self.char_id[:8]


_RUN_META_CACHE = {}


def run_meta(holder):
    raw = holder.get('zzz_run')
    if not isinstance(raw, str):
        raise ValueError('zzz_run 记录缺失')
    sig = (len(raw), hash(raw))
    cached = _RUN_META_CACHE.get(sig)
    if cached is not None and cached[0] == raw:
        return cached[1]
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('zzz_run 记录格式无效')
    meta = (data.get('owner'), data.get('version'))
    if len(_RUN_META_CACHE) >= 32:
        _RUN_META_CACHE.clear()
    _RUN_META_CACHE[sig] = (raw, meta)
    return meta


def _check_root(scene, root, owner):
    try:
        if root is None or getattr(root, 'mmd_type', None) != 'ROOT' or scene_object(scene, root.name) != root:
            return '原生 MMD 根缺失或已移出场景'
    except ReferenceError:
        return '原生 MMD 根已被删除或失效'
    try:
        run_owner, run_version = run_meta(root)
    except (ValueError, ReferenceError) as exc:
        return str(exc)
    if run_owner != owner:
        return '运行记录与角色 owner 不符'
    if run_version not in _RUN_VERSIONS:
        return '角色运行记录版本不受支持'
    if root.get('zzz_phase') not in {'configured_saved', 'render_failed', 'rendered'}:
        return '角色配置尚未完成'
    return ''


_PANEL_READ = ContextVar('zzz_panel_read', default=None)


def reuse_panel_members(draw):
    """只在一次 draw 及其同步 RNA getter 内复用角色校验，不影响编辑和算子。"""
    @wraps(draw)
    def wrapped(self, context):
        token = _PANEL_READ.set((context.scene, getattr(context, 'view_layer', None), {}))
        try:
            return draw(self, context)
        finally:
            _PANEL_READ.reset(token)
    return wrapped


def scene_object(scene, name):
    """仅绘制时优先使用视图层的名称索引。排除的物体和非绘制查询仍以场景为准。"""
    read = _PANEL_READ.get()
    if read is not None and read[0] == scene and read[1] is not None:
        ob = read[1].objects.get(name)
        if ob is not None:
            return ob
    return scene.objects.get(name)


def list_characters(scene):
    """Read persistent references without deriving new IDs or changing the file."""
    read = _PANEL_READ.get()
    if read is None:
        return _read_characters(scene)
    cache = read[2]
    key = scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene)
    if key not in cache:
        cache[key] = _read_characters(scene)
    return cache[key]


def _read_characters(scene):
    if REGISTRY not in scene:
        owner = scene.get('zzz_owner')
        if not scene.get('zzz_run'):
            return ()
        if not owner:
            try:
                owner = _object_json(scene, 'zzz_run').get('owner')
            except ValueError:
                owner = None
        if not owner:
            return ()
        if not _valid_id(owner):
            raise ValueError('旧工程角色 owner 无效')
        roots = []
        for obj in scene.objects:
            if getattr(obj, 'mmd_type', None) != 'ROOT' or not obj.get('zzz_run'):
                continue
            try:
                if _object_json(obj, 'zzz_run').get('owner') == owner:
                    roots.append(obj)
            except ValueError:
                continue
        if len(roots) > 1:
            return (Character(owner, None, owner, 1, '旧工程含有多个相同 owner 的 MMD 根'),)
        root = roots[0] if roots else None
        return (Character(owner, root, owner, 1, _check_root(scene, root, owner)),)

    data = _object_json(scene, REGISTRY)
    if data.get('schema') != _SCHEMA or not _valid_id(scene.get(SCENE_ID)):
        raise ValueError('场景角色注册表版本或身份无效')
    rows = data.get('members')
    if not isinstance(rows, list) or len(rows) > _LIMIT:
        raise ValueError('场景角色人数或记录结构无效')
    members, ids, owners, roots = [], set(), set(), set()
    for row in rows:
        if (not isinstance(row, dict) or not _valid_id(row.get('id')) or not _valid_id(row.get('owner'))
                or type(row.get('revision')) is not int or row['revision'] < 1):
            raise ValueError('场景角色条目无效')
        char_id, owner, revision = row['id'], row['owner'], row['revision']
        if char_id in ids or owner in owners:
            raise ValueError('场景角色身份或 owner 重复')
        ids.add(char_id)
        owners.add(owner)
        root = scene.get(_ROOT_PREFIX + char_id)
        error = _check_root(scene, root, owner)
        if root is not None and not error:
            if root.as_pointer() in roots:
                error = '多个角色指向同一个 MMD 根'
            else:
                roots.add(root.as_pointer())
                if root.get('zzz_char_id') != char_id:
                    error = '角色身份标记丢失或已改变'
        members.append(Character(char_id, root, owner, revision, error))
    return tuple(members)


def resolve_character(scene, char_id):
    for member in list_characters(scene):
        if member.char_id == char_id:
            if member.error:
                raise ValueError(f'{member.label} · {member.error}')
            return member
    raise ValueError('指定角色不在当前渲染场景')


def resolve_root(scene, root):
    if root is None:
        raise ValueError('指定 MMD 根不在当前渲染场景')
    for member in list_characters(scene):
        if member.root == root:
            return resolve_character(scene, member.char_id)
    raise ValueError('指定 MMD 根不在当前渲染场景')


def slot_parts(scene, owner):
    meshes = [obj for obj in scene.objects if obj.type == 'MESH' and obj.get('zzz_owner') == owner]
    slots = [obj.get('zzz_slot') for obj in meshes]
    if not slots or any(type(slot) is not int or slot < 0 for slot in slots) or len(slots) != len(set(slots)):
        raise ValueError('角色网格缺失，或存在重复或无效的零件槽号')
    return dict(zip(slots, meshes))


def commit_members(scene, members, *, active=None):
    """Write after caller validates and saves a checkpoint for this operation."""
    members = tuple(members)
    ids = [member.char_id for member in members]
    owners = [member.owner for member in members]
    if (len(ids) > _LIMIT or len(ids) != len(set(ids)) or len(owners) != len(set(owners))
            or any(not _valid_id(key) for key in (*ids, *owners))):
        raise ValueError('角色数量、身份或 owner 无效')
    for member in members:
        error = _check_root(scene, member.root, member.owner)
        present = member.root.get('zzz_char_id') if member.root is not None else None
        if error or present not in (None, member.char_id) or type(member.revision) is not int or member.revision < 1:
            raise ValueError(error or '角色身份或配置代次无效')
    roots = [member.root.as_pointer() for member in members]
    if len(roots) != len(set(roots)):
        raise ValueError('多个角色指向同一个 MMD 根')
    if active is not None and active not in ids:
        raise ValueError('活动角色不在本次提交中')
    if scene.get(SCENE_ID) and not _valid_id(scene[SCENE_ID]):
        raise ValueError('当前场景身份无效')
    scene[SCENE_ID] = scene.get(SCENE_ID) or uuid4().hex
    for member in members:
        member.root['zzz_char_id'] = member.char_id
        scene[_ROOT_PREFIX + member.char_id] = member.root
    scene[REGISTRY] = json.dumps({'schema': _SCHEMA, 'members': [
        {'id': member.char_id, 'owner': member.owner, 'revision': member.revision} for member in members
    ]}, separators=(',', ':'))
    for key in tuple(scene.keys()):
        if key.startswith(_ROOT_PREFIX) and key[len(_ROOT_PREFIX):] not in ids:
            del scene[key]
    scene[ACTIVE] = active or (ids[0] if ids else '')

def active_owner(scene):
    if scene is None:
        return None
    has_registry = (REGISTRY in scene) if hasattr(scene, '__contains__') else (scene.get(REGISTRY) is not None)
    if not has_registry:
        return scene.get('zzz_owner')
    try:
        return resolve_character(scene, scene.get(ACTIVE)).owner
    except (RuntimeError, ValueError, ReferenceError):
        return None


def eye_node_name(scene, owner=None):
    owner = active_owner(scene) if owner is None else owner
    if not owner:
        return ''
    shared_owner = scene.get('zzz_owner') if scene is not None else None
    return 'ZZZ_EyeThrough' if owner == shared_owner else 'ZZZ_EyeThrough_' + str(owner)
