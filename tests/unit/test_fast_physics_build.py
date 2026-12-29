# SPDX-License-Identifier: GPL-3.0-or-later
"""极速 MMD 物理构建集合隔离辅助函数单元测试（无 bpy 依赖）。"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 1), version_string='5.3.1')
    _bpy.types = types.SimpleNamespace()
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.mmd import mmd_adapter  # noqa: E402


class _FakeCol:
    def __init__(self, name):
        self.name = name


class _FakeLC:
    def __init__(self, col, children=(), exclude=False):
        self.collection = col
        self.children = list(children)
        self.exclude = exclude
        self.name = col.name


class FastPhysicsBuildTests(unittest.TestCase):
    def test_collect_unrelated_layer_collections_keeps_only_physics_ancestors(self):
        c_root = _FakeCol('Scene Collection')
        c_room = _FakeCol('Room')
        c_room_sub = _FakeCol('Furniture')
        c_char = _FakeCol('CharGroup')
        c_mesh = _FakeCol('CharMesh')
        c_rig = _FakeCol('CharRig')
        c_rb = _FakeCol('BulletRigids')
        c_jt = _FakeCol('BulletJoints')
        c_already = _FakeCol('AlreadyExcluded')

        lc_room = _FakeLC(c_room, [_FakeLC(c_room_sub)])
        lc_mesh = _FakeLC(c_mesh)
        lc_rig = _FakeLC(c_rig)
        lc_char = _FakeLC(c_char, [lc_mesh, lc_rig])
        lc_rb = _FakeLC(c_rb)
        lc_jt = _FakeLC(c_jt)
        lc_already = _FakeLC(c_already, exclude=True)
        lc_root = _FakeLC(c_root, [lc_room, lc_char, lc_rb, lc_jt, lc_already])

        excluded = mmd_adapter.collect_unrelated_layer_collections(lc_root, {c_rig, c_rb, c_jt})
        names = [lc.name for lc in excluded]
        # 顶层整个 Room 被一次性排除（不重复收集其子集合），角色分支下仅排除描边网格集合
        self.assertEqual(names, ['Room', 'CharMesh'])


if __name__ == '__main__':
    unittest.main()
