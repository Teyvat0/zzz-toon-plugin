# SPDX-License-Identifier: GPL-3.0-or-later
"""确定性摘要与文件哈希工具，不依赖任何上层业务模块。"""
import hashlib
import json
from pathlib import Path

_FILE_HASH_CACHE = {}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    ).hexdigest()


def file_hash(path):
    p = Path(path)
    try:
        st = p.stat()
        key = (str(p.resolve()), st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and key in _FILE_HASH_CACHE:
        return _FILE_HASH_CACHE[key]
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            h.update(block)
    out = h.hexdigest()
    if key is not None:
        if len(_FILE_HASH_CACHE) >= 512:
            _FILE_HASH_CACHE.clear()
        _FILE_HASH_CACHE[key] = out
    return out


def artifact(path):
    path = Path(path)
    sha, md5 = hashlib.sha256(), hashlib.md5()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1048576), b''):
            sha.update(block)
            md5.update(block)
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': sha.hexdigest(), 'md5': md5.hexdigest()}
