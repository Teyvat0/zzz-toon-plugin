# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 integration for material slot geometry and nested outfit selection.

Also asserts the viewport highlight reuses its GPU batch across redraws instead of
rebuilding the per-slot edge list every frame, and reports cold/warm refresh cost.
"""
import json
from pathlib import Path
import shutil
import sys
import time
from unittest.mock import patch

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.mapping.texture_fingerprint import slot_samples
from zzz_mmd_toon.ui import slot_highlight


def main():
    mmd_tools.register()
    zzz_mmd_toon.register()
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    scene = bpy.context.scene
    settings = scene.zzz_toon
    # 固定写到 test_outputs/（已 gitignore）。不用系统 TEMP：受限机器上 TEMP 可能不可写，
    # 而且 tempfile.mkdtemp 建的目录在部分沙箱里不允许再建子目录。
    root = ROOT / 'test_outputs' / 'mapping_tools' / 'outfits'
    shutil.rmtree(root, ignore_errors=True)
    for label in ('Light', 'Dark'):
        for child in ('Materials', 'Textures'):
            (root / label / child).mkdir(parents=True)
    with bpy.context.temp_override(area=area, region=region):
        settings.resource_dir = str(root)
        assert bpy.ops.zzz_toon.find_resources(candidate=str(root / 'Dark')) == {'FINISHED'}
        assert Path(settings.resource_dir) == root / 'Dark'

        path, _ = testenv.fixtures()['miyabi']
        assert bpy.ops.mmd_tools.import_model(
            filepath=path, scale=.08, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
            clean_model=False, remove_doubles=False, rename_bones=False, save_log=False) == {'FINISHED'}
        _, _, model, _, meshes = mmd_adapter.selected(bpy.context)
        mmd_adapter.select_root(bpy.context, model)
        settings.no_resource_mode = True
        assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
        assert len(settings.rows) > 1
        settings.row_index = 0
        root_object, material, visible = slot_highlight._current(bpy.context)
        assert root_object == model
        assert sum(len(slot_highlight.slot_edges(ob.data, material)) for ob in visible) > 0
        points, border = slot_samples(meshes, material)
        assert 10 <= len(points) <= 768 and len(border) <= 768
        before = (len(scene.objects), len(bpy.data.meshes), len(bpy.data.materials))
        assert bpy.ops.zzz_toon.slot_highlight(frame=True) == {'FINISHED'}
        assert slot_highlight.active(bpy.context)

        # 视口重绘必须复用 batch：连续两次刷新只允许重建一次边集/批处理。
        builds = []
        original_edges = slot_highlight.slot_edges

        def counting(mesh, slot_material):
            builds.append(1)
            return original_edges(mesh, slot_material)

        with patch.object(slot_highlight, 'slot_edges', counting), \
                patch('gpu.shader.from_builtin', lambda name: object()), \
                patch('gpu_extras.batch.batch_for_shader', lambda *a, **k: object()):
            start = time.perf_counter()
            assert slot_highlight._refresh(bpy.context) is not None
            built_first = len(builds)
            cold_ms = (time.perf_counter() - start) * 1000.
            start = time.perf_counter()
            assert slot_highlight._refresh(bpy.context) is not None
            warm_ms = (time.perf_counter() - start) * 1000.
            reused = len(builds)
        assert built_first > 0 and reused == built_first, (built_first, reused)

        # 换行必须让缓存失效并重建。
        settings.row_index = 1
        with patch.object(slot_highlight, 'slot_edges', counting), \
                patch('gpu.shader.from_builtin', lambda name: object()), \
                patch('gpu_extras.batch.batch_for_shader', lambda *a, **k: object()):
            assert slot_highlight._refresh(bpy.context) is not None
        assert len(builds) > built_first, (built_first, len(builds))
        assert slot_highlight._current(bpy.context)[1] != material
        assert bpy.ops.zzz_toon.slot_highlight() == {'FINISHED'}
        assert not slot_highlight.active(bpy.context)
        assert (len(scene.objects), len(bpy.data.meshes), len(bpy.data.materials)) == before
    print('MAPPING_TOOLS_OK', json.dumps({'rows': len(settings.rows), 'uv_samples': len(points),
                                         'boundary_samples': len(border),
                                         'highlight_cold_ms': round(cold_ms, 2),
                                         'highlight_warm_ms': round(warm_ms, 2)}))


if __name__ == '__main__':
    main()
