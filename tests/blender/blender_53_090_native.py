# SPDX-License-Identifier: GPL-3.0-or-later
"""Prove two independent native MMD imports and save/reopen with explicit Morph targets."""
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import bpy

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(REPO)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from mmd_tools.core.material import FnMaterial
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import transaction, validation
from zzz_mmd_toon.mmd import mmd_adapter


def import_character(kind):
    path, _ = testenv.fixtures()[kind]
    bpy.ops.object.select_all(action='DESELECT')
    assert bpy.ops.mmd_tools.import_model(
        filepath=path, scale=.08, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        clean_model=False, remove_doubles=False, rename_bones=False, save_log=False) == {'FINISHED'}
    _, _, root, _, meshes = mmd_adapter.selected(bpy.context)
    mesh = next(obj for obj in meshes if obj.data.materials)
    material = mesh.data.materials[0]
    morph = root.mmd_root.material_morphs.add()
    morph.name = 'Maintenance proof offset'
    data = morph.data.add()
    data.material = material.name
    data.related_mesh = mesh.data.name
    data.diffuse_color = (.1, .05, .02, -.1)
    for mat in mmd_adapter.original_materials(meshes):
        _ = FnMaterial(mat).material_id
    assert data.material_data == material and data.material_id == material.mmd_material.material_id
    return root.name


def snapshots(names):
    transaction.material_save_state()
    return [validation.material_targets(bpy.data.objects[name]) for name in names]


def main(dst, *kinds):
    assert len(kinds) == 2
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    source = bpy.context.scene
    names = [import_character(kind) for kind in kinds]
    before = snapshots(names)
    checkpoint = transaction.checkpoint(dst / 'pair.blend')
    bpy.ops.wm.open_mainfile(filepath=checkpoint['path'], load_ui=False)
    assert snapshots(names) == before
    print('MAINT090 W0', kinds, 'independent IDs and nonempty native material Morph pointers survive reopen', flush=True)

    source = bpy.context.scene
    a, b = [bpy.data.objects[name] for name in names]
    mmd_adapter.select_root(bpy.context, a)
    settings = source.zzz_toon
    settings.no_resource_mode = True
    settings.output_dir = str(dst / 'results')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    settings.rows[0].special_surface = 'FLOW'
    mmd_adapter.select_root(bpy.context, b)
    with patch.object(transaction, 'checkpoint', side_effect=OSError('injected disk failure')):
        with patch.object(transaction, 'prune_runs') as prune:
            try:
                workflow.run(bpy.context, mode='PMX_STYLIZED', render=False, output_dir=settings.output_dir)
            except OSError as exc:
                assert 'injected' in str(exc)
            else:
                raise AssertionError('injected checkpoint failure did not propagate')
            prune.assert_not_called()
    assert snapshots(names) == before
    print('MAINT090 D13 injected checkpoint failure caused no deletion and changed no Morph targets', flush=True)

    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}
    scene_b = bpy.context.scene
    run_b = json.loads(scene_b['zzz_run'])
    assert run_b['mapping'][0].get('special_surface', 'NONE') == 'NONE'
    assert validation.configured_graph_matches(scene_b, authored=True)
    b_after = validation.material_targets(b)
    print('MAINT090 D06 first draft did not transfer to second root', flush=True)

    bpy.context.window.scene = source
    mmd_adapter.select_root(bpy.context, a)
    settings.chrome_hue = .26
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}
    assert validation.configured_graph_matches(bpy.context.scene, authored=True)
    assert validation.configured_graph_matches(scene_b, authored=True)
    assert validation.material_targets(b) == b_after
    print('MAINT090 D07 both configured graphs and original material Morph targets valid after second hue', flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
