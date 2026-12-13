# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate per-role controls, animated turns, and excision of the middle member."""
import json
import math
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
from zzz_mmd_toon.core import characters, queries, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import look_profiles, preview_studio
from zzz_mmd_toon.shader import fringe_depth


def core_with(scene, owner, socket):
    return next(core for _, _, core in look_profiles.material_cores(scene, owner)
                if socket in core.inputs and not core.inputs[socket].is_linked)


def value(scene, owner, socket):
    return core_with(scene, owner, socket).inputs[socket].default_value


def main(input_file, dst):
    mmd_tools.register()
    zzz_mmd_toon.register()
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.open_mainfile(filepath=str(Path(input_file).resolve()), load_ui=False)
    scene = bpy.context.scene
    a, b, c = characters.list_characters(scene)
    assert validation.configured_graph_matches(scene, authored=True)
    assert bpy.ops.zzz_toon.select_member(char_id=b.char_id) == {'FINISHED'}
    before = (value(scene, a.owner, 'Fringe Strength'), value(scene, c.owner, 'Fringe Strength'))
    core = core_with(scene, b.owner, 'Fringe Mode')
    core.inputs['Fringe Mode'].default_value = 2
    core.inputs['Fringe Strength'].default_value = .42
    scene.zzz_toon.eye_opacity = .62
    comp = queries.scene_compositor_tree(scene)
    nodes = [comp.nodes[characters.eye_node_name(scene, one.owner)] for one in (a, b, c)]
    assert abs(nodes[1].inputs['EyeOpacity'].default_value - .62) < 1e-5
    assert all(abs(node.inputs['EyeOpacity'].default_value - .62) > 1e-5 for node in (nodes[0], nodes[2]))
    look_profiles.save(scene, 'B_local')
    assert 'B_local' in b.root['zzz_look_profiles'] and 'B_local' not in scene['zzz_look_profiles']
    assert before == (value(scene, a.owner, 'Fringe Strength'), value(scene, c.owner, 'Fringe Strength'))
    assert validation.configured_graph_matches(scene, authored=True)
    print('W3_EDIT independent eye, fringe and preset', flush=True)

    for index, member in enumerate((a, b, c)):
        _, model = mmd_adapter.native()
        arm = model(member.root).armature()
        head = queries.head_bone(arm)
        pose = arm.pose.bones[head.name]
        pose.rotation_mode = 'XYZ'
        for frame, ratio in ((1, -1.), (24, 0.), (48, 1.)):
            member.root.location.x = (index - 1) * ratio * .9
            member.root.location.y = .16 * index
            member.root.keyframe_insert(data_path='location', frame=frame)
            pose.rotation_euler.z = ratio * (.16 + index * .04)
            pose.keyframe_insert(data_path='rotation_euler', frame=frame)
    scene.render.resolution_x, scene.render.resolution_y = 480, 270
    scene.eevee.taa_render_samples = 3
    for frame in (1, 24, 48):
        scene.frame_set(frame)
        preview_studio.render_views(bpy.context, dst / f'frame-{frame}', 'FULL', 1)
    assert validation.configured_graph_matches(scene, authored=True)
    print('W6_TURNS synthetic actions on three real rigs, three crossing frames rendered', flush=True)

    scene.frame_set(1)
    report = workflow.remove_character(bpy.context, b.char_id, dst)
    assert [row.char_id for row in characters.list_characters(scene)] == [a.char_id, c.char_id]
    assert b.root.get('zzz_member_detached_from') == scene[characters.SCENE_ID]
    assert any(other != scene and other.objects.get(b.root.name) == b.root for other in bpy.data.scenes)
    assert validation.configured_graph_matches(scene, authored=True)
    output_file = bpy.data.filepath
    bpy.ops.wm.open_mainfile(filepath=output_file, load_ui=False)
    scene = bpy.context.scene
    assert len(characters.list_characters(scene)) == 2
    preview_studio.render_views(bpy.context, dst / 'after-removal', 'FULL', 1)
    print('W2_REMOVAL', report['output'], 'two remaining roles rendered after reopen', flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
