# SPDX-License-Identifier: GPL-3.0-or-later
"""Safety regression for the 0.8.40 maintenance stage.

Pass a configured Blender 5.3 fixture and a new output directory after --.
"""
import json
import os
from pathlib import Path
import struct
import sys
from unittest.mock import patch

import bpy

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(REPO)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow, workflow_helpers
from zzz_mmd_toon.core import queries, validation
from zzz_mmd_toon.mmd import motion_60fps as motion
from zzz_mmd_toon.scene import stage, lighting
from zzz_mmd_toon.shader import fringe_depth

def check_motion():
    scene = bpy.context.scene

    def add_keys(obj):
        for frame, x in ((1, 0.), (16, 1.), (31, 0.)):
            obj.location.x = x
            obj.keyframe_insert(data_path='location', frame=frame)

    def last(obj):
        return queries.action_fcurves(obj.animation_data.action)[0].keyframe_points[-1].co.x

    a, b = [bpy.data.objects.new(name, None) for name in ('Actor A', 'Actor B')]
    for obj in (a, b):
        scene.collection.objects.link(obj)
        obj.mmd_type = 'ROOT'
        add_keys(obj)
    camera = scene.camera
    spare = bpy.data.objects.new('Spare shot', camera.data.copy())
    scene.collection.objects.link(spare)
    add_keys(camera)
    add_keys(spare)
    scene.render.fps, scene.frame_end = 24, 100
    assert motion.restore_scene_to_30fps(bpy.context)['status'] == 'no_motion_batch'
    assert scene.render.fps == 24 and scene.frame_end == 100
    scene.render.fps, scene.render.fps_base = 30, 1.001
    try:
        motion.scale_scene_to_60fps(bpy.context)
    except RuntimeError:
        pass
    else:
        raise AssertionError('nonstandard source timebase accepted')
    assert scene.render.fps == 30 and abs(scene.render.fps_base - 1.001) < .0001
    assert [last(obj) for obj in (a, b, camera, spare)] == [31] * 4
    scene.render.fps_base = 1.
    scene.frame_set(16)
    assert motion._selected_root(bpy.context) is None
    assert motion.scale_scene_to_60fps(bpy.context)['scaled_actions'] == 3
    assert [last(obj) for obj in (a, b, camera, spare)] == [61, 61, 61, 31]
    assert (scene.render.fps, scene.frame_current, scene.frame_end) == (60, 31, 199)
    bpy.context.view_layer.objects.active = a
    assert motion.restore_scene_to_30fps(bpy.context, include_camera=False)['restored_actions'] == 3
    assert [last(obj) for obj in (a, b, camera, spare)] == [31] * 4
    assert (scene.render.fps, scene.frame_current, scene.frame_end) == (30, 16, 100)
    ad = b.animation_data
    action = ad.action
    ad.action = None
    strip = ad.nla_tracks.new().strips.new('clip', 11, action)
    before = strip.frame_start, strip.frame_end, strip.action_frame_end
    try:
        motion.scale_scene_to_60fps(bpy.context)
    except RuntimeError as exc:
        assert 'NLA' in str(exc)
    else:
        raise AssertionError('unsupported NLA changed the action')
    assert before == (strip.frame_start, strip.frame_end, strip.action_frame_end) and last(a) == 31
    print('MAINT090 D01 D02 D03 D05 D12 motion batch, spare camera, unsupported NLA protected', flush=True)


def check_output(scene, out):
    render = scene.render
    queries.set_image_format(render.image_settings, 'OPEN_EXR', 'RGBA')
    render.image_settings.color_depth = '32'
    render.filepath = str(out / 'original.exr')
    before = render.filepath, render.resolution_x, render.resolution_y, render.image_settings.color_depth
    image = workflow._render(scene, out, 3, 128, aspect_ratio='16:9')
    with open(image, 'rb') as f:
        assert struct.unpack('>II', f.read(24)[16:24]) == (228, 128)
    assert before == (render.filepath, render.resolution_x, render.resolution_y, render.image_settings.color_depth)
    # _render 在 workflow_helpers 定义，workflow 只重导出函数。
    with patch.object(workflow_helpers, 'bpy') as fake:
        fake.context = bpy.context
        fake.ops.render.render.return_value = {'CANCELLED'}
        try:
            workflow._render(scene, out, 3, 128, aspect_ratio='16:9')
        except RuntimeError as exc:
            assert '渲染未完成' in str(exc), exc
            fake.ops.render.render.assert_called_once_with(write_still=True, scene=scene.name)
        else:
            raise AssertionError('cancelled render claimed success')
    assert before == (render.filepath, render.resolution_x, render.resolution_y, render.image_settings.color_depth)
    assert render.image_settings.file_format == 'OPEN_EXR'
    print('MAINT090 D09 D10 PNG measured, EXR 32/path restored after success and cancellation', flush=True)


def check_fast_guard(scene):
    assert validation.configured_graph_matches(scene, authored=True)
    scene.render.use_compositing = False
    assert not validation.configured_graph_matches(scene)
    scene.render.use_compositing = True
    scene.view_layers['Eye'].use = False
    assert not validation.configured_graph_matches(scene)
    scene.view_layers['Eye'].use = True
    original = next(o for o in scene.objects if 'zzz_slot' in o and o.type == 'MESH')
    clone = original.copy()
    scene.collection.objects.link(clone)
    assert not validation.configured_graph_matches(scene)
    bpy.data.objects.remove(clone, do_unlink=True)
    assert validation.configured_graph_matches(scene)
    print('MAINT090 D11 rejects disabled compositing, Eye and duplicate slot', flush=True)


def check_fringe(scene):
    raw = scene[fringe_depth.CONFIG]
    binding = json.loads(raw)
    tree = bpy.data.node_groups[binding['materials'][0]]
    tree.nodes['ZZZ_Toon'].inputs['Fringe Mode'].default_value = 2
    deps = bpy.context.evaluated_depsgraph_get
    image = bpy.data.images[binding['image']]
    foreign = bpy.data.images.new('Other raster', 2, 2, float_buffer=True)
    foreign['zzz_owner'] = 'OTHER'
    foreign['zzz_dynamic_fringe_depth'] = True
    foreign.pixels[2] = 1.
    # 旧名称失效仍可从 LightHead 节点找回控制器。错误类型的现存对象则必须拒绝。
    scene[fringe_depth.CONFIG] = json.dumps({**binding, 'center': 'Missing control'})
    fringe_depth.refresh(scene, deps())
    assert image.pixels[2] == 1. and foreign.pixels[2] == 1.
    scene[fringe_depth.CONFIG] = raw
    for broken in ('{', '{}', json.dumps({**binding, 'center': scene.camera.name})):
        fringe_depth.refresh(scene, deps())
        assert image.pixels[2] == 1.
        scene[fringe_depth.CONFIG] = broken
        fringe_depth.update(scene, deps())
        assert image.pixels[2] == 0. and foreign.pixels[2] == 1.
        scene[fringe_depth.CONFIG] = raw
    fringe_depth.refresh(scene, deps())
    assert image.pixels[2] == 1.
    print('MAINT090 D04 broken JSON and controller safely fall back and recover', flush=True)


def check_shared_stage(scene):
    stage.apply_stage(bpy.context, scene, 'SOLID_SHADOW')
    col = stage.find_stage_collection(scene)
    other = bpy.data.scenes.new('Other scene')
    other.collection.children.link(col)
    before = tuple(other.objects)
    try:
        stage.apply_stage(bpy.context, scene, 'NONE')
    except RuntimeError as exc:
        assert '共用' in str(exc)
    else:
        raise AssertionError('removed a shared stage')
    assert tuple(other.objects) == before and before
    sun = next(o for o in scene.objects if o.type == 'LIGHT' and o.data.type == 'SUN')
    data = bpy.data.lights.new('Wrong scene Sun', 'SUN')
    foreign = bpy.data.objects.new(data.name, data)
    other.collection.objects.link(foreign)
    group = lighting.group_for(scene)
    previous = lighting.current(group, sun)
    scene.zzz_toon.main_light = foreign
    assert lighting.current(group, sun) == previous
    assert scene.zzz_toon.status_kind == 'warn'
    bpy.context.window.scene = other
    scene.zzz_toon.main_light = sun
    assert lighting.current(group, None) == sun
    bpy.context.window.scene = scene
    print('MAINT090 D08 D14 shared stage protected and non-active light routed to owner', flush=True)


if __name__ == '__main__':
    fixture, output = sys.argv[sys.argv.index('--') + 1:]
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    check_motion()
    bpy.ops.wm.open_mainfile(filepath=str(Path(fixture).resolve()), load_ui=False)
    scene = bpy.context.scene
    check_output(scene, output)
    check_fast_guard(scene)
    check_fringe(scene)
    check_shared_stage(scene)
