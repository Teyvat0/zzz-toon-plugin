# SPDX-License-Identifier: GPL-3.0-or-later
"""Save and reopen a same-scene A/B/C project using the real workflow."""
import json
import os
from pathlib import Path
import sys

import bpy

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(REPO)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import look_profiles, preview_studio


def add_source(scene, kind, x):
    bpy.context.window.scene = scene
    path, resources = testenv.fixtures()[kind]
    bpy.ops.object.select_all(action='DESELECT')
    assert bpy.ops.mmd_tools.import_model(
        filepath=path, scale=.08, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        clean_model=False, remove_doubles=False, rename_bones=False, save_log=False) == {'FINISHED'}
    _, _, root, _, _ = mmd_adapter.selected(bpy.context)
    root.location.x += x
    mmd_adapter.select_root(bpy.context, root)
    bpy.context.view_layer.update()
    return root, resources


def shared(scene):
    return (scene.camera, scene.world, scene.render.fps, scene.render.fps_base,
            scene.render.resolution_x, scene.render.resolution_y, scene.render.filepath,
            scene.frame_current, scene.frame_start, scene.frame_end)


def main(out):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    os.environ['ZZZ_E2E_IGNORE_SAVED_MAPPING'] = '1'
    source = bpy.context.scene
    root_a, resources = add_source(source, 'miyabi', -.9)
    workflow.run(bpy.context, resources, str(out), False, resolution=384, samples=4)
    render_scene = bpy.context.scene
    a, = characters.list_characters(render_scene)
    assert a.root == root_a and not a.error
    shared_before = shared(render_scene)
    runs = {a.char_id: root_a['zzz_run']}
    for kind, offset, mode in (('yanagi', 0., 'PMX_STYLIZED'), ('miyabi', .9, 'GAME_JSON')):
        root, resources = add_source(source, kind, offset)
        result = workflow.run(bpy.context, resources if mode == 'GAME_JSON' else '', str(out), False,
                              mode=mode, target_scene=render_scene)
        assert shared(render_scene) == shared_before
        member = characters.resolve_root(render_scene, root)
        assert member.owner != a.owner
        for old in characters.list_characters(render_scene)[:-1]:
            assert old.root['zzz_run'] == runs[old.char_id]
        runs[member.char_id] = root['zzz_run']
        assert validation.configured_graph_matches(render_scene, authored=True)
        print('W2_JOIN', kind, mode, len(runs), 'preserved camera, world, timebase and prior runs', flush=True)
    assert list(runs) == [member.char_id for member in characters.list_characters(render_scene)]
    path = Path(bpy.data.filepath)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    render_scene = bpy.context.scene
    members = characters.list_characters(render_scene)
    assert len(members) == 3 and all(not member.error for member in members)
    assert all(member.root['zzz_run'] == runs[member.char_id] for member in members)
    assert validation.configured_graph_matches(render_scene, authored=True)
    render_scene.render.resolution_x = 640
    render_scene.render.resolution_y = 360
    render_scene.eevee.taa_render_samples = 4
    preview_studio.render_views(bpy.context, out / 'three-render', 'FULL', 1)
    assert (out / 'three-render/0001.png').stat().st_size > 1024
    print('W2_THREE_RENDERED', path, flush=True)


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1])
