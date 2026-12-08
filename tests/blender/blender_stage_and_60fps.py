# SPDX-License-Identifier: GPL-3.0-or-later
"""Goo 4.4.3 end-to-end verification for v0.6.0 stages, framing, lighting, alpha, collider, and 60fps."""
import json
import sys
import time
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import testenv  # noqa: E402


def require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _find_layer_col(lc, target_col):
    if lc.collection == target_col:
        return lc
    for child in lc.children:
        found = _find_layer_col(child, target_col)
        if found is not None:
            return found
    return None


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    kind = argv[0] if len(argv) >= 1 else 'evelyn'
    out_dir = Path(argv[1]) if len(argv) >= 2 else (ROOT / 'test_outputs' / 'v06_stage_60fps')
    out_dir.mkdir(parents=True, exist_ok=True)

    pmx_path, res_dir = testenv.fixtures()[kind]
    require(bpy.app.version[:2] == (4, 4) and 'Goo' in bpy.app.version_string,
            'Expected Goo Engine 4.4, got ' + bpy.app.version_string)

    import zzz_mmd_toon
    zzz_mmd_toon.register()
    from zzz_mmd_toon import workflow
    from zzz_mmd_toon.core import validation
    from zzz_mmd_toon.mmd import mmd_adapter, motion_60fps
    from zzz_mmd_toon.scene import lighting, stage, stage_presets

    mmd_parent = testenv.mmd_parent()
    sys.path.insert(0, str(mmd_parent))
    wheels_dir = mmd_parent / 'mmd_tools' / 'wheels'
    if wheels_dir.is_dir():
        import zipfile
        wheel_site = out_dir / '_mmd_wheels'
        wheel_site.mkdir(parents=True, exist_ok=True)
        for whl in sorted(wheels_dir.glob('*.whl')):
            with zipfile.ZipFile(whl) as zf:
                zf.extractall(wheel_site)
        sys.path.insert(0, str(wheel_site))
    import mmd_tools
    mmd_tools.register()

    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    require(bpy.ops.mmd_tools.import_model(
        filepath=str(pmx_path),
        types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        scale=0.08, clean_model=False, remove_doubles=False, rename_bones=False, save_log=False,
    ) == {'FINISHED'}, 'Failed to import PMX')

    _, rig, root, arm, meshes = mmd_adapter.selected(bpy.context)
    mmd_adapter.select_root(bpy.context, root)

    run_dir = out_dir / 'workspace_run'
    res = workflow.run(
        bpy.context,
        resource_dir=res_dir,
        output_dir=str(run_dir),
        render=False,
        samples=16,
        resolution=480,
        stage_preset='NONE',
        aspect_ratio='16:9',
    )
    scene = bpy.context.scene
    owner = scene['zzz_owner']
    require(scene.render.resolution_x == 854 and scene.render.resolution_y == 480,
            f'Expected 16:9 854x480, got {scene.render.resolution_x}x{scene.render.resolution_y}')

    # 1. Switch all 5 stage presets x 5 light presets x 4 framings
    for s_key in stage_presets.STAGE_PRESET_ORDER:
        stage.apply_stage(bpy.context, scene, s_key, floor_collider=False)
        stage_obs = [o for o in scene.objects if o.get('zzz_stage_owner') == owner]
        require(all('zzz_owner' not in o for o in stage_obs), f'Stage object leaked zzz_owner in {s_key}')
        if s_key in ('NONE', 'TRANSPARENT'):
            require(len(stage_obs) == 0, f'Expected 0 stage objects in {s_key}, got {len(stage_obs)}')
        else:
            require(len(stage_obs) >= 2, f'Expected >=2 stage objects in {s_key}')
            col = stage.find_stage_collection(scene, owner)
            require(col is not None, 'Missing stage collection')
            eye_lc = _find_layer_col(scene.view_layers['Eye'].layer_collection, col)
            require(eye_lc is not None and eye_lc.exclude, 'Eye view layer MUST exclude stage collection')

    # Check orphan cleanup after cycling back to NONE
    orphan_stage_data = [
        db.name for store in (bpy.data.meshes, bpy.data.materials, bpy.data.lights)
        for db in store if db.get('zzz_stage_owner') == owner and db.users == 0
    ]
    require(not orphan_stage_data, 'Orphan stage datablocks remained: ' + str(orphan_stage_data))

    for l_key in stage_presets.LIGHT_PRESET_ORDER:
        info = stage.apply_light_preset(scene, l_key)
        az, el = stage.get_sun_angles(scene)
        diff_az = abs(((az - info['azimuth_deg'] + 180.0) % 360.0) - 180.0)
        require(diff_az < 0.05 and abs(el - info['elevation_deg']) < 0.05,
                f'Sun angle readback mismatch for {l_key}: {(az, el)} vs {info}')

    for f_key in stage_presets.FRAMING_PRESET_ORDER:
        fr_res = stage.apply_camera_framing(bpy.context, scene, framing=f_key, aspect_ratio='16:9')
        require(fr_res['framing'] == f_key, f'Unexpected framing result {fr_res}')

    # Verify ZZZ_StageShadowSun constraint sync when switching main light
    stage.apply_stage(bpy.context, scene, 'STUDIO_CYC', floor_collider=False)
    shadow_sun = next(o for o in scene.objects if o.get('zzz_stage_role') == 'shadow_sun')
    custom_sun_data = bpy.data.lights.new('TestCustomSun', 'SUN')
    custom_sun = bpy.data.objects.new('TestCustomSun', custom_sun_data)
    scene.collection.objects.link(custom_sun)
    gn = lighting.group_for(scene)
    lighting.set_main_light(gn, custom_sun)
    require(shadow_sun.constraints['ZZZ_FollowMainSun'].target == custom_sun,
            'Shadow sun constraint did not retarget on set_main_light')
    default_sun = next(o for o in scene.objects
                       if o.type == 'LIGHT' and o.data.type == 'SUN'
                       and o.get('zzz_owner') == owner and not o.get('zzz_stage_role'))
    lighting.set_main_light(gn, default_sun)
    bpy.data.objects.remove(custom_sun, do_unlink=True)

    # Verify floor collider on/off
    collider = stage.sync_floor_collider(scene, owner, True)
    require(collider is not None and collider.hide_render is True and collider.rigid_body.type == 'PASSIVE',
            'Floor collider missing or not PASSIVE')
    require(scene.rigidbody_world and scene.rigidbody_world.collection and collider.name in scene.rigidbody_world.collection.objects,
            'Floor collider not linked into rigidbody_world.collection')
    stage.sync_floor_collider(scene, owner, False)
    require(not any(o.get('zzz_stage_role') == 'collider' for o in scene.objects),
            'Floor collider was not cleanly removed')

    # Verify scene_gate and workflow.run noop stay green with stage active
    stage.apply_stage(bpy.context, scene, 'ZZZ_PEDESTAL', floor_collider=True)
    mmd_adapter.select_root(bpy.context, root)
    noop_res = workflow.run(bpy.context, resource_dir=res_dir, output_dir=str(run_dir), render=False,
                            samples=16, resolution=480, aspect_ratio='16:9')
    require(noop_res['status'] == 'already_configured_noop', 'Expected noop with active stage')

    # 2. Render 4 visual test shots
    stage.sync_floor_collider(scene, owner, False)
    renders = {}

    def render_shot(filename, stage_key, light_key, framing_key, aspect, *,
                    render_preset='PREVIEW', dof=False):
        stage.apply_render_preset(scene, render_preset, aspect_ratio=aspect)
        stage.apply_stage(bpy.context, scene, stage_key, floor_collider=False)
        stage.apply_light_preset(scene, light_key)
        stage.apply_camera_framing(bpy.context, scene, framing=framing_key, aspect_ratio=aspect,
                                   dof_enabled=dof, dof_fstop=2.4)
        target = out_dir / filename
        scene.render.filepath = str(target)
        t0 = time.perf_counter()
        require(bpy.ops.render.render(write_still=True, scene=scene.name) == {'FINISHED'},
                'Render failed: ' + filename)
        dt = time.perf_counter() - t0
        require(target.is_file() and target.stat().st_size > 1000, 'Empty render: ' + filename)
        renders[filename] = {
            'path': str(target),
            'resolution': [scene.render.resolution_x, scene.render.resolution_y],
            'samples': scene.eevee.taa_render_samples,
            'seconds': round(dt, 3),
        }
        return target

    render_shot('01_studio_cyc_full_16x9.png', 'STUDIO_CYC', 'SUNSET', 'FULL', '16:9', render_preset='PREVIEW')
    render_shot('02_zzz_pedestal_hero45_16x9.png', 'ZZZ_PEDESTAL', 'NEON_NIGHT', 'HERO_45', '16:9', render_preset='PREVIEW')
    alpha_png = render_shot('03_transparent_alpha_1x1.png', 'TRANSPARENT', 'STUDIO_SOFT', 'FULL', '1:1', render_preset='PREVIEW')
    render_shot('04_closeup_dof_backlit_16x9.png', 'ZZZ_PEDESTAL', 'BACKLIT', 'CLOSEUP', '16:9', render_preset='PREVIEW', dof=True)

    # Pixel-check TRANSPARENT PNG alpha channel
    img = bpy.data.images.load(str(alpha_png))
    try:
        w, h = img.size
        px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
        corners = [float(px[0, 0, 3]), float(px[0, -1, 3]), float(px[-1, 0, 3]), float(px[-1, -1, 3])]
        require(all(c <= 0.01 for c in corners), f'Transparent stage corners not alpha=0: {corners}')
        center_max_alpha = float(px[h // 4:3 * h // 4, w // 4:3 * w // 4, 3].max())
        require(center_max_alpha >= 0.98, f'Character center alpha missing: {center_max_alpha}')
    finally:
        bpy.data.images.remove(img)

    # Measure timing of STILL_HD and DANCE_60FPS single frame (PNG format test for fast frame timing check)
    perf_timings = {}
    stage.apply_stage(bpy.context, scene, 'STUDIO_CYC', floor_collider=False)
    stage.apply_camera_framing(bpy.context, scene, framing='FULL', aspect_ratio='16:9')
    for rp in ('PREVIEW', 'STILL_HD', 'DANCE_60FPS'):
        rp_info = stage.apply_render_preset(scene, rp, aspect_ratio='16:9', video_format='PNG_SEQ')
        tmp_png = out_dir / f'perf_{rp.lower()}.png'
        scene.render.filepath = str(tmp_png)
        t0 = time.perf_counter()
        require(bpy.ops.render.render(write_still=True, scene=scene.name) == {'FINISHED'}, 'Perf render failed: ' + rp)
        perf_timings[rp] = {**rp_info, 'render_seconds': round(time.perf_counter() - t0, 3)}
    # Also verify MP4 configuration for DANCE_60FPS without calling animation render
    mp4_info = stage.apply_render_preset(scene, 'DANCE_60FPS', aspect_ratio='16:9', video_format='MP4')
    require(mp4_info['file_format'] == 'FFMPEG' and mp4_info['fps'] == 60, f'MP4 preset failed: {mp4_info}')

    # 3. Verify 30->60fps motion scaling, camera hard-cut protection, lock, restore, and physics warning
    scene.render.fps = 30
    scene.frame_start, scene.frame_end = 1, 120
    # Add armature fcurve
    arm_act = bpy.data.actions.new('TestDanceArm')
    arm.animation_data_create()
    arm.animation_data.action = arm_act
    fc_bone = arm_act.fcurves.new('location', index=0)
    fc_bone.keyframe_points.insert(1.0, 0.0)
    fc_bone.keyframe_points.insert(31.0, 1.5)
    fc_bone.keyframe_points[0].handle_right_type = 'FREE'
    fc_bone.keyframe_points[1].handle_left_type = 'FREE'
    fc_bone.keyframe_points[0].handle_right = (5.0, 0.2)
    fc_bone.keyframe_points[1].handle_left = (25.0, 1.2)
    # Add ShapeKey fcurve
    first_sk_ob = next(o for o in scene.objects if o.get('zzz_owner') == owner and o.type == 'MESH' and o.data.shape_keys)
    sk = first_sk_ob.data.shape_keys
    sk_act = bpy.data.actions.new('TestDanceMorph')
    sk.animation_data_create()
    sk.animation_data.action = sk_act
    fc_sk = sk_act.fcurves.new('eval_time')
    fc_sk.keyframe_points.insert(11.0, 0.0)
    fc_sk.keyframe_points.insert(41.0, 1.0)
    # Add Camera parent empty fcurve with 1-frame hard cut (frame 20 -> 21)
    cam_parent = bpy.data.objects.new('TestMMD_CamParent', None)
    scene.collection.objects.link(cam_parent)
    scene.camera.parent = cam_parent
    cam_act = bpy.data.actions.new('TestDanceCamera')
    cam_parent.animation_data_create()
    cam_parent.animation_data.action = cam_act
    fc_cam = cam_act.fcurves.new('location', index=1)
    fc_cam.keyframe_points.insert(1.0, -2.0)
    fc_cam.keyframe_points.insert(20.0, -2.0)
    fc_cam.keyframe_points.insert(21.0, -4.5)
    fc_cam.keyframe_points.insert(50.0, -5.0)
    for ck in fc_cam.keyframe_points:
        ck.interpolation = 'BEZIER'

    mmd_adapter.select_root(bpy.context, root)
    status_before = motion_60fps.inspect_motion_status(bpy.context, include_camera=True)
    require(status_before['total_actions'] == 3 and status_before['unscaled_actions'] == 3, status_before)

    root.mmd_root.is_built = True
    try:
        s_res = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    finally:
        root.mmd_root.is_built = False

    require(s_res['status'] == 'scaled_to_60fps' and s_res['scaled_actions'] == 3
            and s_res['hard_cuts_protected'] == 1 and s_res['fps'] == 60
            and s_res['frame_end'] == 239 and s_res['physics_rebuild_required'] is True, s_res)
    require(abs(fc_bone.keyframe_points[1].co[0] - 61.0) < 1e-4, 'Bone keyframe x not doubled')
    require(abs(fc_bone.keyframe_points[0].handle_right[0] - 9.0) < 1e-4, 'Bone handle_right not doubled')
    require(abs(fc_sk.keyframe_points[1].co[0] - 81.0) < 1e-4, 'ShapeKey keyframe x not doubled')
    require(fc_cam.keyframe_points[1].interpolation == 'CONSTANT', 'Camera 1-frame hard cut not protected')
    require(abs(fc_cam.keyframe_points[2].co[0] - 41.0) < 1e-4, 'Camera post-cut frame not doubled')

    # Anti-double-scaling guard
    s_again = motion_60fps.scale_scene_to_60fps(bpy.context, include_camera=True)
    require(s_again['status'] == 'already_scaled_60fps' and s_again['scaled_actions'] == 0, s_again)
    require(abs(fc_bone.keyframe_points[1].co[0] - 61.0) < 1e-4, 'Double scale guard failed!')

    # Restore back to 30fps
    r_res = motion_60fps.restore_scene_to_30fps(bpy.context, include_camera=True)
    require(r_res['restored_actions'] == 3 and r_res['fps'] == 30 and r_res['frame_end'] == 120, r_res)
    require(abs(fc_bone.keyframe_points[1].co[0] - 31.0) < 1e-4, 'Bone restore failed')
    require(fc_cam.keyframe_points[1].interpolation == 'BEZIER', 'Camera hard-cut original interpolation not restored')
    require(motion_60fps.SCALED_FLAG not in arm_act, 'Scale lock flag not cleaned')

    report = {
        'status': 'PASS',
        'kind': kind,
        'renders': renders,
        'alpha_check': {'corners': corners, 'center_max_alpha': center_max_alpha},
        'perf_timings': perf_timings,
        'motion_60fps': {'scaled': s_res, 'repeat_guard': s_again, 'restored': r_res},
    }
    report_path = out_dir / 'v06_e2e_report.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('ZZZ_V06_E2E_PASS', json.dumps({'report': str(report_path), 'perf_timings': perf_timings}, ensure_ascii=False))


if __name__ == '__main__':
    main()
