# SPDX-License-Identifier: GPL-3.0-or-later
"""Build all three native rigs in a shared Bullet world and evaluate 120 frames."""
import os
from pathlib import Path
import sys

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import stage


def main(input_file, output):
    mmd_tools.register()
    zzz_mmd_toon.register()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.open_mainfile(filepath=str(Path(input_file).resolve()), load_ui=False)
    ctx = bpy.context
    scene = ctx.scene
    assert len(characters.list_characters(scene)) == 3
    scene.frame_end = 120
    stage.sync_floor_collider(scene, scene['zzz_owner'], True)
    result = workflow.build_scene_physics(ctx, output)
    assert len(result['members']) == 3
    target = bpy.data.filepath
    bpy.ops.wm.open_mainfile(filepath=target, load_ui=False)
    scene = ctx.scene
    assert validation.configured_graph_matches(scene, authored=True)
    _, model = mmd_adapter.native()
    groups = [list(model(member.root).rigidBodies()) for member in characters.list_characters(scene)]
    assert all(groups)
    record = []
    for frame in range(scene.frame_start, scene.frame_start + 120):
        scene.frame_set(frame)
        depsgraph = ctx.evaluated_depsgraph_get()
        record.append([[tuple(obj.evaluated_get(depsgraph).matrix_world.translation) for obj in objects[:10]]
                       for objects in groups])
    values = np.asarray(record)
    assert np.isfinite(values).all() and values.shape == (120, 3, 10, 3)
    assert workflow.build_scene_physics(ctx)['status'] == 'already_built_noop'
    np.save(output / 'rigids-samples.npy', values)
    print('W6_PHYSICS', [len(group) for group in groups], '120 consecutive frames, finite, reload and no-op passed', flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
