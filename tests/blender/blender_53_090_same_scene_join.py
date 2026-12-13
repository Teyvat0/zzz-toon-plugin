# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify MMD-Tools-style same-scene multi-character flow: import B directly inside A's render scene."""
import json
import os
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.ui import panels_main


def main(single_blend, dst):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    os.environ['ZZZ_E2E_IGNORE_SAVED_MAPPING'] = '1'

    bpy.ops.wm.open_mainfile(filepath=str(Path(single_blend).resolve()), load_ui=False)
    ctx = bpy.context
    scene = ctx.scene
    a, = characters.list_characters(scene)
    a_run_before = a.root['zzz_run']
    shared_before = (scene.name, scene.camera, scene.world, scene.render.fps, scene.render.fps_base)

    # Import character B directly inside the active render scene (no scene switching).
    pmx_b, _ = testenv.fixtures()['yanagi']
    bpy.ops.object.select_all(action='DESELECT')
    assert bpy.ops.mmd_tools.import_model(
        filepath=pmx_b, scale=.08, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        clean_model=False, remove_doubles=False, rename_bones=False, save_log=False) == {'FINISHED'}
    _, _, root_b, _, _ = mmd_adapter.selected(ctx)
    root_b.location.x += 0.9
    mmd_adapter.select_root(ctx, root_b)
    ctx.view_layer.update()

    # Main panel must auto-detect the newly imported unconfigured root.
    assert panels_main._selected_new_root(ctx) == root_b

    settings = scene.zzz_toon
    settings.no_resource_mode = True
    settings.output_dir = str(dst)
    settings.resolution = 384
    settings.samples = 3
    assert bpy.ops.zzz_toon.run(render=True) == {'FINISHED'}

    # Must remain in the same scene with 2 valid members and intact shared settings.
    assert (ctx.scene.name, ctx.scene.camera, ctx.scene.world,
            ctx.scene.render.fps, ctx.scene.render.fps_base) == shared_before
    members = characters.list_characters(ctx.scene)
    assert len(members) == 2 and all(not m.error for m in members)
    assert members[0].root['zzz_run'] == a_run_before
    b = members[1]
    assert b.root == root_b

    # All of B's objects must have moved out of top-level scene.collection into B's container.
    container_b = b.root['zzz_member_collection']
    b_objs = set(container_b.all_objects)
    assert b.root in b_objs
    leaked_top = [ob.name for ob in ctx.scene.collection.objects if ob in b_objs]
    assert not leaked_top, f'B objects still linked at top-level collection: {leaked_top}'

    assert validation.configured_graph_matches(ctx.scene, authored=True)
    b_run = json.loads(b.root['zzz_run'])
    png = Path(b_run['output']) / '仿ZZZ渲染_正面.png'
    assert png.is_file() and png.stat().st_size > 1024

    # Reopen saved project and verify 2 members + remove -> rejoin roundtrip.
    saved = bpy.data.filepath
    bpy.ops.wm.open_mainfile(filepath=saved, load_ui=False)
    scene = bpy.context.scene
    assert len(characters.list_characters(scene)) == 2
    assert validation.configured_graph_matches(scene, authored=True)

    b_id = characters.list_characters(scene)[1].char_id
    b_name = characters.list_characters(scene)[1].root.name
    workflow.remove_character(bpy.context, b_id, str(dst / 'remove'))
    assert len(characters.list_characters(scene)) == 1
    assert validation.configured_graph_matches(scene, authored=True)

    workflow.rejoin_character(bpy.context, scene, bpy.data.objects[b_name], str(dst / 'rejoin'))
    assert len(characters.list_characters(scene)) == 2
    assert validation.configured_graph_matches(scene, authored=True)
    print('SAME_SCENE_JOIN_OK', saved, str(png), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
