# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 real-rig regression suite for v0.9.0 audit fixes."""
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
from zzz_mmd_toon.core import characters, queries, validation
from zzz_mmd_toon.mmd import mmd_adapter, motion_60fps
from zzz_mmd_toon.scene import look_profiles, renderer, stage
from zzz_mmd_toon.shader import fringe_depth
from zzz_mmd_toon.ui import state as ui_state


def _find_layer_col(layer_col, target):
    if layer_col.collection == target:
        return layer_col
    for child in layer_col.children:
        found = _find_layer_col(child, target)
        if found is not None:
            return found
    return None


def main(base_blend, dst):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()

    # 1. Open configured 1-character render scene (Miyabi)
    bpy.ops.wm.open_mainfile(filepath=str(Path(base_blend).resolve()), load_ui=False)
    scene = bpy.context.scene
    members_1 = characters.list_characters(scene)
    assert len(members_1) == 1, members_1
    member_a = members_1[0]
    root_a = member_a.root

    # Guard 1: Removing the last remaining character must be blocked (no 0-member deadlock)
    try:
        workflow.remove_character(bpy.context, member_a.char_id, str(dst / 'should_fail_remove'))
    except RuntimeError as exc:
        assert '至少需保留一名角色' in str(exc), str(exc)
    else:
        raise AssertionError('Expected removing last character to raise RuntimeError')

    # Guard 2: Simulate single-char auto snapshot + turning off A's eye opacity before joining B
    comp = queries.scene_compositor_tree(scene)
    eye_a = comp.nodes[characters.eye_node_name(scene, member_a.owner)]
    orig_eye_a = float(eye_a.inputs['EyeOpacity'].default_value)
    eye_a.inputs['EyeOpacity'].default_value = 0.0
    root_a_draft_before = root_a.get('zzz_mapping_draft')

    # Guard 3: Enable stage + floor collider (creates rigidbody_world with constraints=None if no physics yet)
    stage.apply_stage(bpy.context, scene, 'ZZZ_PEDESTAL', floor_collider=True)
    if scene.rigidbody_world is not None:
        scene.rigidbody_world.enabled = False
        scene.rigidbody_world.constraints = None

    # 2. Import 2nd character (Yanagi) directly inside the active render scene
    pmx_b, _ = testenv.fixtures()['yanagi']
    bpy.ops.object.select_all(action='DESELECT')
    assert bpy.ops.mmd_tools.import_model(
        filepath=pmx_b, scale=0.08, clean_model=False,
        remove_doubles=False, rename_bones=False, save_log=False,
        types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
    ) == {'FINISHED'}
    roots = [o for o in scene.objects if getattr(o, 'mmd_type', None) == 'ROOT']
    root_b = next(r for r in roots if r != root_a)
    root_b.location.x = 0.9
    mmd_adapter.select_root(bpy.context, root_b)

    # Guard 4: Scan B and modify B's mapping draft -> must write to root_b, NEVER pollute root_a
    settings = scene.zzz_toon
    settings.no_resource_mode = True
    settings.output_dir = str(dst / 'run_join')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    assert settings.scan_root == root_b
    settings.rows[0].cull = 'OFF'
    assert root_a.get('zzz_mapping_draft') == root_a_draft_before, 'Role A draft was polluted by Role B!'
    assert root_b.get('zzz_mapping_draft'), 'Role B draft was not saved on root_b!'

    # Guard 5: Join B via zzz_toon.run(render=False) -> succeeds even with constraints=None,
    # and B gets clean default eye opacity (0.30), NOT A's 0.0!
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}
    members_2 = characters.list_characters(scene)
    assert len(members_2) == 2, members_2
    member_b = next(m for m in members_2 if m.root == root_b)
    eye_b = comp.nodes[characters.eye_node_name(scene, member_b.owner)]
    assert abs(float(eye_b.inputs['EyeOpacity'].default_value) - 0.30) < 1e-4, eye_b.inputs['EyeOpacity'].default_value
    assert abs(float(eye_a.inputs['EyeOpacity'].default_value) - 0.0) < 1e-4

    # Guard 6: Eye view-layer isolation (A excludes B & stage; B excludes A & stage)
    container_a = root_a.get('zzz_member_collection')
    container_b = root_b.get('zzz_member_collection')
    stage_col = stage.find_stage_collection(scene, scene.get('zzz_owner'))
    assert container_a is not None and container_b is not None and stage_col is not None
    run_a = json.loads(root_a['zzz_run'])
    run_b = json.loads(root_b['zzz_run'])
    vl_a = scene.view_layers[run_a['eye_layer']]
    vl_b = scene.view_layers[run_b['eye_layer']]
    assert _find_layer_col(vl_a.layer_collection, container_b).exclude is True
    assert _find_layer_col(vl_a.layer_collection, stage_col).exclude is True
    assert _find_layer_col(vl_b.layer_collection, container_a).exclude is True
    assert _find_layer_col(vl_b.layer_collection, stage_col).exclude is True

    # Guard 7: Single-to-multi look_profiles eye bridge restores A's single-char __auto__ eye opacity
    scene[characters.ACTIVE] = member_a.char_id
    auto_a = json.loads(scene.get('zzz_look_profiles', '{}')).get('__auto__')
    if auto_a is not None:
        look_profiles.apply(scene, auto_a, categories={'material'})
        assert abs(float(eye_a.inputs['EyeOpacity'].default_value) - orig_eye_a) < 1e-4, (
            float(eye_a.inputs['EyeOpacity'].default_value), orig_eye_a)

    # Guard 8: Selecting Role A in viewport while form was on Role B still renders cleanly
    mmd_adapter.select_root(bpy.context, root_a)
    assert settings.scan_root == root_b
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}

    # Guard 9: Real-scene 30 -> 60fps scaling works even when Role A shares native source Scene,
    # plus incremental second-role action scaling and clean 30fps restore
    root_a.location.y = 0.0
    root_a.keyframe_insert(data_path='location', frame=1)
    root_a.location.y = 0.2
    root_a.keyframe_insert(data_path='location', frame=31)
    res1 = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=False)
    assert res1['status'] == 'scaled_to_60fps' and res1['scaled_actions'] >= 1, res1

    root_b.location.y = 0.0
    root_b.keyframe_insert(data_path='location', frame=1)
    root_b.location.y = -0.2
    root_b.keyframe_insert(data_path='location', frame=21)
    res2 = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=False)
    assert res2['status'] == 'scaled_to_60fps' and res2['scaled_actions'] >= 1, res2
    restored = motion_60fps.restore_scene_to_30fps(bpy.context, include_camera=False)
    assert restored['status'] == 'restored_to_30fps' and restored['fps'] == 30, restored

    # Guard 10: Raster fringe depth reloads on load_post / render_pre after reopen
    for _, _, core in look_profiles.material_cores(scene, member_a.owner):
        if 'Fringe Mode' in core.inputs:
            core.inputs['Fringe Mode'].default_value = 2
    saved_blend = dst / 'audit_verify.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(saved_blend), check_existing=False)
    bpy.ops.wm.open_mainfile(filepath=str(saved_blend), load_ui=False)
    scene = bpy.context.scene
    cfg = json.loads(scene.get(fringe_depth.CONFIG, '{}'))
    if cfg.get('image'):
        im = bpy.data.images.get(cfg['image'])
        assert im is not None and im.has_data, 'Fringe depth image should be populated on load_post!'

    assert validation.configured_graph_matches(scene, authored=True)
    print('AUDIT_REGRESSIONS_090_OK', len(characters.list_characters(scene)), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
