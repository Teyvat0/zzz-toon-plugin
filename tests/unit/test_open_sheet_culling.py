# SPDX-License-Identifier: GPL-3.0-or-later
"""双面开放薄片几何拓扑检测与背面剔除策略单元测试（无 bpy 依赖）。"""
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
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.mmd import game_bridge  # noqa: E402


def _source(*, double=True, old_cull=False):
    return types.SimpleNamespace(
        name='MAT_Test',
        use_backface_culling=old_cull,
        mmd_material=types.SimpleNamespace(is_double_sided=double),
    )


def _surface(*, cull=True):
    return types.SimpleNamespace(use_backface_culling=cull)


class OpenSheetCullingTests(unittest.TestCase):
    def test_closed_cube_with_split_uv_seam_vertices_is_not_open_sheet(self):
        base = [
            (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
            (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
        ]
        faces = [
            (0, 3, 2, 1), (4, 5, 6, 7),
            (0, 1, 5, 4), (2, 3, 7, 6),
            (1, 2, 6, 5), (3, 0, 4, 7),
        ]
        # 故意把每个面拆成独立顶点，模拟 UV 接缝拆分。
        verts = []
        loops = []
        for f in faces:
            start = len(verts)
            verts.extend(base[i] for i in f)
            loops.append((start, start + 1, start + 2, start + 3))
        self.assertFalse(game_bridge.mesh_has_open_boundary(verts, loops))

    def test_single_layer_quad_grid_is_open_sheet(self):
        verts = [(x, y, 0) for y in range(3) for x in range(3)]
        loops = [
            (0, 1, 4, 3),
            (1, 2, 5, 4),
            (3, 4, 7, 6),
            (4, 5, 8, 7),
        ]
        self.assertTrue(game_bridge.mesh_has_open_boundary(verts, loops))

    def test_fewer_than_four_boundary_edges_returns_false(self):
        verts = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        loops = [(0, 1, 2)]
        self.assertFalse(game_bridge.mesh_has_open_boundary(verts, loops))
        self.assertTrue(game_bridge.mesh_has_open_boundary(verts, loops, min_boundary_edges=3))

    def test_empty_and_degenerate_inputs_return_false(self):
        self.assertFalse(game_bridge.mesh_has_open_boundary([], []))
        self.assertFalse(game_bridge.mesh_has_open_boundary([(0, 0, 0), (1, 0, 0)], [(0, 1)]))
        self.assertFalse(game_bridge.mesh_has_open_boundary([(0, 0, 0)] * 4, [(0, 1, 2)]))

    def test_culling_policy_auto_opens_double_sided_open_sheet_only(self):
        open_res = game_bridge.culling_policy(
            _source(double=True, old_cull=False), _surface(cull=True),
            role='body', open_sheet=True, override='AUTO',
        )
        self.assertFalse(open_res['enabled'])
        self.assertTrue(open_res['open_sheet'])

        closed_res = game_bridge.culling_policy(
            _source(double=True, old_cull=False), _surface(cull=True),
            role='body', open_sheet=False, override='AUTO',
        )
        self.assertTrue(closed_res['enabled'])
        self.assertFalse(closed_res['open_sheet'])

        single_pmx = game_bridge.culling_policy(
            _source(double=False, old_cull=False), _surface(cull=True),
            role='body', open_sheet=True, override='AUTO',
        )
        self.assertTrue(single_pmx['enabled'])

        face_res = game_bridge.culling_policy(
            _source(double=True, old_cull=False), _surface(cull=True),
            role='face', open_sheet=True, override='AUTO',
        )
        self.assertTrue(face_res['enabled'])

        forced_on = game_bridge.culling_policy(
            _source(double=True, old_cull=False), _surface(cull=True),
            role='body', open_sheet=True, override='ON',
        )
        self.assertTrue(forced_on['enabled'])


if __name__ == '__main__':
    unittest.main()
