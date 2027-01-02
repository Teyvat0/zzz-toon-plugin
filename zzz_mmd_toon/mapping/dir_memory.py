# SPDX-License-Identifier: GPL-3.0-or-later
"""按模型拓扑指纹（SHA-256）原子记忆上次手选的游戏资源目录。

- 仅在交互式会话读写本机 JSON（`bpy.app.background` 下自动跳过，避免污染批渲染环境）。
- 使用 NamedTemporaryFile + os.replace 原子写入，防止半截损坏。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

try:
    import bpy
except ImportError:
    bpy = None

SCHEMA = 'zzz-dir-memory.v1'
MAX_ENTRIES = 200
FILENAME = 'resource_dir_memory.json'


def model_fingerprint(meshes, material_names) -> str:
    """按排序后的网格顶点数/面数与材质槽名清单计算确定性 SHA-256 指纹。"""
    mesh_sigs = []
    for ob in meshes or ():
        data = getattr(ob, 'data', None)
        if data is None:
            continue
        nv = len(getattr(data, 'vertices', ()))
        np_ = len(getattr(data, 'polygons', ()))
        mesh_sigs.append([nv, np_])
    mesh_sigs.sort()
    names = [str(n or '') for n in (material_names or ())]
    payload = json.dumps({'m': mesh_sigs, 's': names}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def _default_store_path() -> Path | None:
    if bpy is None or getattr(bpy.app, 'background', False):
        return None
    try:
        base = bpy.utils.user_resource('CONFIG', path='zzz_mmd_toon', create=True)
        return Path(base) / FILENAME if base else None
    except Exception:
        return None


def _load_store(path: Path) -> dict:
    if not path.is_file():
        return {'schema': SCHEMA, 'entries': {}}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict) and data.get('schema') == SCHEMA and isinstance(data.get('entries'), dict):
            return data
    except (OSError, ValueError):
        pass
    return {'schema': SCHEMA, 'entries': {}}


def recall(fingerprint: str, *, store_path: str | Path | None = None) -> str:
    """查询该模型指纹记忆的资源目录（不存在或已失效则返回空串）。"""
    if not fingerprint:
        return ''
    path = Path(store_path) if store_path is not None else _default_store_path()
    if path is None:
        return ''
    store = _load_store(path)
    entry = store['entries'].get(fingerprint)
    if not isinstance(entry, dict):
        return ''
    candidate = str(entry.get('dir') or '').strip()
    if candidate and Path(candidate).is_dir():
        return candidate
    return ''


def remember(fingerprint: str, resource_dir: str, *, store_path: str | Path | None = None) -> bool:
    """原子保存模型指纹到资源目录的映射记录。"""
    directory = str(resource_dir or '').strip()
    if not fingerprint or not directory or not Path(directory).is_dir():
        return False
    path = Path(store_path) if store_path is not None else _default_store_path()
    if path is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        store = _load_store(path)
        entries = store['entries']
        entries[fingerprint] = {'dir': directory, 'ts': float(time.time())}
        if len(entries) > MAX_ENTRIES:
            ordered = sorted(entries.items(), key=lambda kv: float((kv[1] or {}).get('ts', 0.0)), reverse=True)
            store['entries'] = dict(ordered[:MAX_ENTRIES])
        payload = json.dumps(store, ensure_ascii=False, indent=1)
        fd, tmp_name = tempfile.mkstemp(prefix='.zzz_mem_', suffix='.tmp', dir=str(path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                fh.write(payload)
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False
