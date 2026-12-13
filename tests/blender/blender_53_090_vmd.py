# SPDX-License-Identifier: GPL-3.0-or-later
"""Named real MMD bones and ShapeKeys driven by independent generated VMD files."""
import os
from pathlib import Path
import sys

import bpy
from mathutils import Quaternion

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
from mmd_tools.core import vmd
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, queries, validation
from zzz_mmd_toon.mmd import mmd_adapter, motion_60fps
from zzz_mmd_toon.scene import preview_studio


def apply_vmd(scene, member, index, output):
    _, model = mmd_adapter.native()
    rig = model(member.root)
    arm = rig.armature()
    head = queries.head_bone(arm)
    bone = arm.pose.bones[head.name]
    native_bone = bone.mmd_bone.name_j
    blink_names = {'まばたき', '瞬き', 'blink', 'Blink', '眨眼', '闭眼', '閉眼'}
    blocks = [obj.data.shape_keys.key_blocks for obj in rig.meshes() if obj.data.shape_keys]
    blink = next((key.name for keys in blocks for key in keys if key.name in blink_names), None)
    assert blink and native_bone and head.name
    v = vmd.File()
    v.header = vmd.Header()
    v.header.model_name = 'ZZZ test'
    v.boneAnimation, v.shapeKeyAnimation = vmd.BoneAnimation(), vmd.ShapeKeyAnimation()
    for frame, amount in ((0, .0), (23, (index + 1) * .12), (47, -.08)):
        src = vmd.BoneFrameKey()
        src.frame_number, src.location = frame, (0., 0., 0.)
        q = Quaternion((0., 0., 1.), amount)
        src.rotation = q.x, q.y, q.z, q.w
        src.interp = [20, 20, 0, 0, 20, 20, 0, 0, 107, 107, 127, 127, 107, 107, 127, 127] * 4
        v.boneAnimation[native_bone].append(src)
        key = vmd.ShapeKeyFrameKey()
        key.frame_number, key.weight = frame, abs(amount)
        v.shapeKeyAnimation[blink].append(key)
    path = output / f'role-{index+1}.vmd'
    v.save(filepath=str(path))
    mmd_adapter.select_root(bpy.context, member.root)
    assert bpy.ops.mmd_tools.import_vmd(directory=str(output) + os.sep, files=[{'name': path.name}],
                                        scale=.08, margin=0, bone_mapper='PMX', use_pose_mode=False,
                                        update_scene_settings=False, use_nla=False, save_log=False) == {'FINISHED'}
    return bone, [keys[blink] for keys in blocks if blink in keys]


def main(source, dst, sequence=None):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    bpy.ops.wm.open_mainfile(filepath=str(Path(source).resolve()), load_ui=False)
    scene = bpy.context.scene
    members = characters.list_characters(scene)
    assert len(members) == 3
    animated = [apply_vmd(scene, member, index, dst) for index, member in enumerate(members)]
    for index, member in enumerate(members):
        for frame, factor in ((1, -1.), (24, 0.), (48, 1.)):
            member.root.location.x = (index - 1) * factor * .9
            member.root.location.y = .19 * index
            member.root.keyframe_insert(data_path='location', frame=frame)
    assert validation.configured_graph_matches(scene, authored=True)
    scene.frame_set(24)
    weights = [max(key.value for key in keys) for _, keys in animated]
    assert weights[0] < weights[1] < weights[2] and weights[0] > .09, weights
    scene.frame_set(1)
    assert all(max(key.value for key in keys) < .001 for _, keys in animated)
    scene.frame_end = 48
    scene.render.resolution_x, scene.render.resolution_y = 384, 216
    scene.eevee.taa_render_samples = 4

    ctx = bpy.context
    with preview_studio.render_camera(scene) as cam:
        loc, rot = preview_studio.render_poses(ctx, cam, 'FULL', 1)[0]
        cam.location, cam.rotation_euler = loc, rot
        for frame in (range(1, 49) if sequence == 'FULL' else (1, 24, 48)):
            scene.frame_set(frame)
            path = dst / f'crossing-{frame:03}.png'
            scene.render.filepath = str(path)
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'} and path.stat().st_size > 1024
    scene.frame_set(1)
    output = dst / '三人同场_VMD合拍.blend'
    workflow._save_new(output)
    bpy.ops.wm.open_mainfile(filepath=str(output), load_ui=False)
    scene = bpy.context.scene
    assert validation.configured_graph_matches(scene, authored=True)
    assert len(characters.list_characters(scene)) == 3
    for member in characters.list_characters(scene):
        assert len(motion_60fps.collect_mmd_actions(scene, member.root)) >= 2
    print('W6_VMD', len(list(dst.glob('crossing-*.png'))), 'frames', weights, str(output), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
