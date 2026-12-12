# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 regression check. Run with -- yanagi GAME_JSON or -- yanagi PMX_STYLIZED."""
import json
import os
from pathlib import Path
import sys
import tempfile

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.mmd import mmd_adapter


def main(kind, mode):
    assert mode in ('GAME_JSON', 'PMX_STYLIZED')
    mmd_tools.register()
    zzz_mmd_toon.register()
    path, directory = testenv.fixtures()[kind]
    os.environ['ZZZ_E2E_IGNORE_SAVED_MAPPING'] = '1'
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    assert bpy.ops.mmd_tools.import_model(
        filepath=path, scale=.08, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        clean_model=False, remove_doubles=False, rename_bones=False, save_log=False) == {'FINISHED'}
    _, _, root, _, meshes = mmd_adapter.selected(bpy.context)
    mmd_adapter.select_root(bpy.context, root)
    mats = mmd_adapter.original_materials(meshes)
    slot = next(i for i, mat in enumerate(mats) if mat.mmd_material.name_j == '镜片')
    lens = mats[slot]

    def scan():
        return workflow.scan(bpy.context, directory, mode=mode)['rows'][slot]

    initial = scan()
    assert initial['role'] == 'body' and initial['alpha'] > .99
    lens.mmd_material.alpha = .30
    bpy.context.view_layer.update()
    for _ in range(2):
        row = scan()
        assert abs(row['sourceAlpha'] - .30) < 1e-5 and row['transparent_auto'], row

    out = ROOT / 'test_outputs' / 'rescan'
    out.mkdir(parents=True, exist_ok=True)
    folder = tempfile.mkdtemp(dir=out, prefix=mode + '_')
    workflow.run(bpy.context, directory, output_dir=folder, render=False, mode=mode)
    saved = bpy.data.filepath
    assert Path(saved).is_file()
    bpy.ops.wm.open_mainfile(filepath=saved, load_ui=False)
    scene = bpy.context.scene
    root = next(o for o in scene.objects if o.get('zzz_run'))
    data = json.loads(root['zzz_run'])
    assert abs(data['mapping'][slot]['sourceAlpha'] - .30) < 1e-5
    mat = next(m for m in bpy.data.materials if m.get('zzz_source_slot') == slot)
    native = mat.node_tree.nodes['mmd_shader']
    wrapper = mat.node_tree.nodes['ZZZ_GameEnhancement']
    assert abs(mat.mmd_material.alpha - .30) < 1e-5
    assert abs(native.inputs['Alpha'].default_value - .30) < 1e-5
    assert wrapper.inputs['NativeAlpha'].links[0].from_socket == native.outputs['ZZZ_Alpha']
    mul = wrapper.node_tree.nodes['ZZZ_AlphaMul']
    assert mul.inputs[0].is_linked
    assert mul.inputs[1].is_linked or wrapper.inputs['SourceAlpha'].is_linked
    mmd_adapter.select_root(bpy.context, root)

    def counts():
        return (len(bpy.data.materials), len(bpy.data.node_groups), len(scene.objects),
                sum(len(o.modifiers) for o in scene.objects))

    before = counts()
    res = workflow.run(bpy.context, directory, mode=mode, render=False)
    assert res['status'] == 'already_configured_noop' and counts() == before
    print('RESCAN_OK', kind, mode, counts())


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
