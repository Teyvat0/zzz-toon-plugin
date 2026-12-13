# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 real-rig regression: dual characters with distinct VMDs + camera 60fps scaling & restore."""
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
from zzz_mmd_toon.core import queries, validation
from zzz_mmd_toon.mmd import mmd_adapter, motion_60fps


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.render.fps_base = 1.0
    cam_data = bpy.data.cameras.new('Camera')
    cam_obj = bpy.data.objects.new('Camera', cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    return scene


def _import_pmx(filepath):
    before = {o.as_pointer() for o in bpy.context.scene.objects if getattr(o, 'mmd_type', None) == 'ROOT'}
    bpy.ops.object.select_all(action='DESELECT')
    assert bpy.ops.mmd_tools.import_model(
        filepath=filepath, scale=0.08, clean_model=False,
        remove_doubles=False, rename_bones=False, save_log=False,
        types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
    ) == {'FINISHED'}
    after = [o for o in bpy.context.scene.objects
             if getattr(o, 'mmd_type', None) == 'ROOT' and o.as_pointer() not in before]
    return after[0]


def _import_vmd(target_obj, filepath, **kwargs):
    bpy.ops.object.select_all(action='DESELECT')
    target_obj.select_set(True)
    bpy.context.view_layer.objects.active = target_obj
    assert bpy.ops.mmd_tools.import_vmd(filepath=filepath, **kwargs) == {'FINISHED'}


def _max_x(act):
    vals = [kp.co[0] for fc in queries.action_fcurves(act) for kp in fc.keyframe_points]
    return max(vals) if vals else 0.0


def main(pmx_a, pmx_b, vmd_a, vmd_b, vmd_cam, dst):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()

    # Path A: Configure A + join B in render scene -> import A VMD, B VMD, Camera VMD -> single-click 60fps scale & restore
    scene0 = _reset_scene()
    root_a = _import_pmx(pmx_a)
    mmd_adapter.select_root(bpy.context, root_a)
    scene0.zzz_toon.no_resource_mode = True
    scene0.zzz_toon.output_dir = str(dst / 'path_a_char1')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}

    rscene = bpy.context.scene
    root_b = _import_pmx(pmx_b)
    root_b.location.x = 1.0
    mmd_adapter.select_root(bpy.context, root_b)
    rscene.zzz_toon.no_resource_mode = True
    rscene.zzz_toon.output_dir = str(dst / 'path_a_char2')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}

    _import_vmd(root_a, vmd_a)
    _import_vmd(root_b, vmd_b)
    _import_vmd(rscene.camera, vmd_cam)

    st_before = motion_60fps.inspect_motion_status(bpy.context, include_camera=True)
    assert st_before['role_count'] == 2, st_before
    assert st_before['role_actions'] >= 4 and st_before['camera_actions'] >= 2, st_before
    assert st_before['unscaled_actions'] == st_before['total_actions'], st_before

    arm_a = next(c for c in root_a.children if c.type == 'ARMATURE')
    arm_b = next(c for c in root_b.children if c.type == 'ARMATURE')
    mmd_cam = next(o for o in rscene.objects if getattr(o, 'mmd_type', None) == 'CAMERA')
    orig_max_a = _max_x(arm_a.animation_data.action)
    orig_max_b = _max_x(arm_b.animation_data.action)
    orig_max_cam = _max_x(mmd_cam.animation_data.action)
    start = float(rscene.frame_start)

    res = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    assert res['status'] == 'scaled_to_60fps' and res['fps'] == 60, res
    assert res['scaled_actions'] == st_before['total_actions'], (res, st_before)
    assert str(rscene[motion_60fps.BATCH]).startswith(motion_60fps._BATCH_ZLIB_PREFIX)
    assert abs(_max_x(arm_a.animation_data.action) - (start + (orig_max_a - start) * 2.0)) < 1e-3
    assert abs(_max_x(arm_b.animation_data.action) - (start + (orig_max_b - start) * 2.0)) < 1e-3
    assert abs(_max_x(mmd_cam.animation_data.action) - (start + (orig_max_cam - start) * 2.0)) < 1e-3
    assert rscene.frame_end >= int(start + (max(orig_max_a, orig_max_b, orig_max_cam) - start) * 2.0)

    # Repeat click is a clean no-op
    again = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    assert again['status'] == 'already_scaled_60fps' and again['fps'] == 60, again

    # Restore brings all 3 back to exact 30fps positions
    restored = motion_60fps.restore_scene_to_30fps(bpy.context, include_camera=True)
    assert restored['status'] == 'restored_to_30fps' and restored['fps'] == 30, restored
    assert abs(_max_x(arm_a.animation_data.action) - orig_max_a) < 1e-3
    assert abs(_max_x(arm_b.animation_data.action) - orig_max_b) < 1e-3
    assert abs(_max_x(mmd_cam.animation_data.action) - orig_max_cam) < 1e-3
    assert validation.configured_graph_matches(rscene, authored=True)

    # Path B: Source scene has A VMD + B VMD + MMD_Camera VMD BEFORE configuring -> auto-carries MMD_Camera & range
    scene1 = _reset_scene()
    s_root_a = _import_pmx(pmx_a)
    s_root_b = _import_pmx(pmx_b)
    s_root_b.location.x = 1.0
    _import_vmd(s_root_a, vmd_a)
    _import_vmd(s_root_b, vmd_b)
    _import_vmd(scene1.camera, vmd_cam)
    src_end = int(scene1.frame_end)

    mmd_adapter.select_root(bpy.context, s_root_a)
    scene1.zzz_toon.no_resource_mode = True
    scene1.zzz_toon.output_dir = str(dst / 'path_b_char1')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}
    rscene_b = bpy.context.scene
    assert rscene_b.camera is not None and rscene_b.camera.parent is not None
    assert getattr(rscene_b.camera.parent, 'mmd_type', None) == 'CAMERA'
    assert rscene_b.frame_end == src_end

    bpy.context.window.scene = scene1
    mmd_adapter.select_root(bpy.context, s_root_b)
    scene1.zzz_toon.no_resource_mode = True
    scene1.zzz_toon.output_dir = str(dst / 'path_b_char2')
    assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
    assert bpy.ops.zzz_toon.join_scene(scene_name=rscene_b.name) == {'FINISHED'}

    st_b = motion_60fps.inspect_motion_status(bpy.context, include_camera=True)
    assert st_b['role_count'] == 2 and st_b['camera_actions'] >= 2, st_b
    res_b = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    assert res_b['status'] == 'scaled_to_60fps' and res_b['fps'] == 60, res_b
    assert res_b['frame_end'] == motion_60fps.estimate_scaled_frame_end(1, src_end, 2.0), res_b

    # Path C: Incremental VMD import resets fps=30 -> re-clicking 60fps restores fps=60 and full frame_end
    rscene_b.render.fps = 30
    rscene_b.frame_end = 500
    repaired = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    assert repaired['status'] == 'scaled_to_60fps' and repaired['fps'] == 60, repaired
    assert repaired.get('timebase_repaired') is True, repaired
    assert rscene_b.render.fps == 60 and rscene_b.frame_end >= motion_60fps.estimate_scaled_frame_end(1, src_end, 2.0)

    print('MOTION_MULTI_090_OK', res['scaled_actions'], res_b['scaled_actions'], len(rscene_b[motion_60fps.BATCH]), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
