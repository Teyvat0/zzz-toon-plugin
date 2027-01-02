# SPDX-License-Identifier: GPL-3.0-or-later
"""workflow 与 ui 之间的单向回调钩子，彻底消除双向循环导入。"""
import time

_POPULATING = [False]
_POPULATING_DEPTH = [0]
_POPULATE_HANDLER = [None]
_PANEL_CACHE = {}


def clear_panel_cache():
    _PANEL_CACHE.clear()


def panel_summary(context, name, signature, read):
    """仅复用只读面板摘要，值和签名不保留 RNA 对象。外部编辑由短时过期兜底。"""
    scene = context.scene
    key = (scene.as_pointer() if hasattr(scene, 'as_pointer') else id(scene), name)
    entry = _PANEL_CACHE.get(key)
    playing = getattr(getattr(context, 'screen', None), 'is_animation_playing', False)
    if entry is not None and entry[0] == signature and (playing or time.monotonic() < entry[1]):
        return entry[2]
    value = read()
    if len(_PANEL_CACHE) >= 64:
        _PANEL_CACHE.clear()
    _PANEL_CACHE[key] = (signature, time.monotonic() + 2.0, value)
    return value


def is_populating():
    return bool(_POPULATING[0])


def set_populating(flag):
    if flag:
        _POPULATING_DEPTH[0] += 1
        _POPULATING[0] = True
    else:
        _POPULATING_DEPTH[0] = max(0, _POPULATING_DEPTH[0] - 1)
        _POPULATING[0] = _POPULATING_DEPTH[0] > 0


def register_populate(fn):
    _POPULATE_HANDLER[0] = fn


def populate(settings, plan):
    handler = _POPULATE_HANDLER[0]
    if handler is not None:
        return handler(settings, plan)
    return None
