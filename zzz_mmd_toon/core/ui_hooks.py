# SPDX-License-Identifier: GPL-3.0-or-later
"""workflow 与 ui 之间的单向回调钩子，彻底消除双向循环导入。"""

_POPULATING = [False]
_POPULATE_HANDLER = [None]


def is_populating():
    return bool(_POPULATING[0])


def set_populating(flag):
    _POPULATING[0] = bool(flag)


def register_populate(fn):
    _POPULATE_HANDLER[0] = fn


def populate(settings, plan):
    handler = _POPULATE_HANDLER[0]
    if handler is not None:
        return handler(settings, plan)
    return None
