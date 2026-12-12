# SPDX-License-Identifier: GPL-3.0-or-later
"""Maintenance image and scene regression. Arguments: output, independent blends A/B, legacy blend."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import queries, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import compositor_post, look_profiles as lp, preview_studio as ps, renderer, stage
from zzz_mmd_toon.ui import appearance


def log(*args):
    print('MAINT', *args, flush=True)


def opened(path):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    return bpy.context.scene


def render(scene, path):
    scene.render.filepath = str(path)
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    return pixels(path)


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        data = np.empty(len(image.pixels), dtype=np.float32)
        image.pixels.foreach_get(data)
        return data
    finally:
        bpy.data.images.remove(image)


def lut_profile(mode, **resources):
    return {'schema': 1, 'resources': resources,
            'values': [{'address': ['post', '', 'ZZZ_ToneLUT', 'Mode'], 'value': mode}]}


def check_lut(scene, output):
    scene.render.resolution_x = scene.render.resolution_y = 384
    scene.render.resolution_percentage, scene.eevee.taa_render_samples = 100, 3
    lut = queries.scene_compositor_tree(scene).nodes['ZZZ_ToneLUT']
    mode = lut.inputs['Mode']
    ext = lut.node_tree.nodes['ZZZ_ExternalLUT']
    assert mode.default_value == 1 and ext.image is None
    before = render(scene, output / 'lut_normal.png')
    for profile in (lut_profile(2, external_lut='missing.png'), lut_profile(2)):
        assert lp.apply(scene, profile)[0][-1] == '外部 LUT 缺失或无法读取'
        assert mode.default_value == 1
    missing = render(scene, output / 'lut_missing_safe.png')
    delta = np.abs(before - missing)
    assert float(delta.max()) <= 1 / 255 and float(delta.mean()) < 1e-5
    mode.default_value = 2
    assert lp.apply(scene, lut_profile(2)) and mode.default_value == 0
    assert lp.apply(scene, lut_profile(2), ('material',)) == [] and mode.default_value == 0
    image = compositor_post.builtin_lut_image(scene['zzz_owner']).copy()
    image.name = 'Maintenance external LUT'
    ext.image = image
    assert lp.apply(scene, lut_profile(2, external_lut='different.png')) and mode.default_value == 0
    assert lp.apply(scene, lut_profile(2)) == [] and mode.default_value == 2
    assert lp.apply(scene, lut_profile(1, external_lut='different.png')) == [] and mode.default_value == 1
    assert lp.apply(scene, lut_profile(2, **lp._resources(scene))) == [] and mode.default_value == 2
    assert lp.apply(scene, lut_profile(1)) == []
    ext.image = None
    log('01 LUT', 'peak', float(delta.max()), 'mean', float(delta.mean()))


def check_light(scene):
    view = scene.view_settings
    sun = stage._current_sun(scene)
    settings = scene.zzz_toon
    user_sun = bpy.data.objects.new('Maintenance external Sun', bpy.data.lights.new('Maintenance external Sun', 'SUN'))
    scene.collection.objects.link(user_sun)
    for chosen in (sun, user_sun):
        if chosen == user_sun:
            settings.main_light = chosen
        assert stage._current_sun(scene) == chosen
        for enabled in (False, True):
            view.white_balance_temperature, view.white_balance_tint, view.use_white_balance = 7123, 7.75, enabled
            a = lp.capture(scene)
            actual = (chosen.data.energy, *chosen.data.color, *stage.get_sun_angles(scene))
            stage.apply_light_preset(scene, 'NEON_NIGHT')
            b = lp.capture(scene)
            assert any(row['address'][-1] == 'sun_energy' for row in lp.differences(a, b))
            view.white_balance_temperature, view.white_balance_tint, view.use_white_balance = 6800, -5, not enabled
            assert not lp.apply(scene, a, ('light',))
            assert view.use_white_balance != enabled and abs(view.white_balance_tint + 5) < 1e-5
            assert np.allclose(actual, (chosen.data.energy, *chosen.data.color, *stage.get_sun_angles(scene)), atol=1e-5)
            assert stage._current_sun(scene) == chosen
            chosen.data.energy = 3.25
            assert not lp.apply(scene, a, ('look',))
            assert abs(chosen.data.energy - 3.25) < 1e-5
            assert (view.white_balance_temperature, view.white_balance_tint, view.use_white_balance) == (7123, 7.75, enabled)
            legacy = deepcopy(a)
            legacy['values'] = [r for r in a['values'] if r['address'][-1] != 'use_white_balance']
            view.use_white_balance = not enabled
            lp.apply(scene, legacy, ('look',))
            assert view.use_white_balance != enabled
    a = lp.capture(scene)
    temp = view.white_balance_temperature
    for row in a['values']:
        if row['address'][-1] == 'view_temperature':
            row['value'] = 7350
    original_set = lp._set

    def reject_tint_once(target, attr, value):
        if attr == 'white_balance_tint' and not reject_tint_once.failed:
            reject_tint_once.failed = True
            raise RuntimeError('simulated tint write failure')
        original_set(target, attr, value)

    reject_tint_once.failed = False
    with patch.object(lp, '_set', side_effect=reject_tint_once):
        try:
            lp.apply(scene, a, ('look',))
        except RuntimeError as exc:
            assert 'simulated' in str(exc)
        else:
            raise AssertionError('write failure did not propagate')
    assert view.white_balance_temperature == temp
    log('05 light/white balance/rollback', 'default and custom Sun')


def check_output_and_framing(scene, output):
    settings = scene.render.image_settings
    assert scene.camera is not None

    def snapshot():
        return scene.camera, scene.render.filepath, [(name, value) for _, name, value in ps._output_settings(scene.render)]

    for file_format, depth, channels in (('OPEN_EXR', '32', 'RGBA'), ('OPEN_EXR', '16', 'RGBA'),
                                          ('PNG', '8', 'RGBA'), ('JPEG', '8', 'RGB')):
        settings.file_format, settings.color_mode, settings.color_depth = file_format, channels, depth
        before, counts = snapshot(), (len(bpy.data.cameras), len(bpy.data.objects))
        for sentinel in (None, RuntimeError('intentional failure'), KeyboardInterrupt('simulated cancellation')):
            try:
                with ps.render_camera(scene):
                    assert settings.file_format == 'PNG'
                    if sentinel:
                        raise sentinel
            except (RuntimeError, KeyboardInterrupt) as exc:
                assert exc is sentinel
            assert before == snapshot() and counts == (len(bpy.data.cameras), len(bpy.data.objects))
        log('03 output', file_format, depth, channels)
    if hasattr(settings, 'media_type'):
        settings.media_type = 'VIDEO'
        scene.render.ffmpeg.format = 'MPEG4'
        scene.render.ffmpeg.codec = 'H264'
        before = snapshot()
        with ps.render_camera(scene):
            assert settings.media_type == 'IMAGE'
        assert before == snapshot()
        settings.media_type = 'IMAGE'
        log('03 video MPEG4 H264 restored')
    context = bpy.context
    with ps.render_camera(scene) as cam:
        points = renderer.evaluated_vertices(ps._render_subjects(scene), context.evaluated_depsgraph_get())
        for w, h in ((1080, 1920), (1080, 1080), (1920, 1080)):
            scene.render.resolution_x, scene.render.resolution_y = w, h
            for kind in ('FULL', 'BACK'):
                for views in (4, 8, 72):
                    locations = []
                    for location, rotation in ps.render_poses(context, cam, kind, views):
                        locations.append(np.asarray(location))
                        cam.location, cam.rotation_euler = location, rotation
                        context.view_layer.update()
                        projection = cam.calc_matrix_camera(context.evaluated_depsgraph_get(), x=w, y=h,
                                                            scale_x=scene.render.pixel_aspect_x,
                                                            scale_y=scene.render.pixel_aspect_y)
                        matrix = np.asarray(projection @ cam.matrix_world.inverted())
                        clip = points @ matrix[:, :3].T + matrix[:, 3]
                        assert (clip[:, 3] > 0).all()
                        assert (np.abs(clip[:, :2]) < clip[:, 3, None]).all(), (w, h, kind, views)
                    radii = np.linalg.norm(np.asarray(locations) - np.mean(locations, axis=0), axis=1)
                    assert np.ptp(radii) < 1e-5
                log('06 projected', w, h, kind, len(points), 'vertices / 4, 8, 72 views / 0 clipped')
    scene.render.resolution_x, scene.render.resolution_y = 360, 640
    scene.eevee.taa_render_samples = 3
    settings.file_format, settings.color_depth = 'OPEN_EXR', '32'
    before = snapshot()
    counts = (len(bpy.data.cameras), len(bpy.data.objects))
    result = ps.render_views(context, output / 'portrait', 'FULL', 4)
    assert len(result['image_statistics']) == 4
    assert all((output / 'portrait' / f'{i:04}.png').read_bytes().startswith(bytes.fromhex('89504e470d0a1a0a'))
               for i in range(1, 5))
    assert before == snapshot() and counts == (len(bpy.data.cameras), len(bpy.data.objects))
    log('03/06 render PNG, project kept', settings.file_format, settings.color_depth)


def check_transfer(a, b):
    scene = opened(a)
    hairs = [(str(obj['zzz_source_slot']), core) for obj, mat, core in lp.material_cores(scene)
             if mat.get('preview_role') == 'hair' and not core.inputs['Hair Width'].is_linked]
    assert len(hairs) >= 2
    expected = {}
    for (slot, core), width in zip(hairs, (.23, .72)):
        core.inputs['Hair Width'].default_value = width
        expected[slot] = width
    profile = lp.capture(scene)
    scene = opened(b)
    targets = {str(obj['zzz_source_slot']): core for obj, mat, core in lp.material_cores(scene)
               if mat.get('preview_role') == 'hair'}
    assert profile['owner'] != scene['zzz_owner']
    assert not lp.apply(scene, profile, ('material',))
    actual = {slot: targets[slot].inputs['Hair Width'].default_value for slot in expected}
    assert all(abs(expected[slot] - value) < 1e-5 for slot, value in actual.items())
    log('04 transfer', sum(r['address'][0] == 'material' for r in profile['values']), 'applied / 0 missing', actual)
    old = {k: v for k, v in profile.items() if k != 'layout'}
    assert lp.apply(scene, old, ('material',))
    altered = deepcopy(profile)
    for parts in altered['layout'].values():
        for part in parts:
            part[3] = 'foreign layout'
    assert lp.apply(scene, altered, ('material',))
    # A reordered but unique slot can migrate its shader controls by identity.
    original_slot = next(iter(expected))
    moved_slot = '9999'
    reordered = deepcopy(profile)
    reordered['layout'][moved_slot] = reordered['layout'].pop(original_slot)
    parameter = next(r for r in reordered['values'] if r['address'] == ['material', 'hair', original_slot, 'Hair Width'])
    parameter['address'][2], parameter['value'] = moved_slot, .35
    reordered['values'] = [parameter]
    assert not lp.apply(scene, reordered, ('material',))
    assert abs(targets[original_slot].inputs['Hair Width'].default_value - .35) < 1e-5
    # A deleted or duplicated source identity must not lead to a guessed write.
    for layout in ({}, {**reordered['layout'], 'duplicate': reordered['layout'][moved_slot]}):
        assert lp.apply(scene, dict(reordered, layout=layout), ('material',))
    # A later illegal integer must not commit an earlier legal float.
    width = targets[original_slot].inputs['Hair Width']
    mode = targets[original_slot].inputs['Hair Mode']
    before = width.default_value, mode.default_value
    for bad in (1.9, -1, 99, True, '1', float('nan'), float('inf')):
        p = {'schema': 1, 'owner': scene['zzz_owner'], 'values': [
            {'address': ['material', 'hair', original_slot, 'Hair Width'], 'value': .65},
            {'address': ['material', 'hair', original_slot, 'Hair Mode'], 'value': bad}]}
        try:
            lp.apply(scene, p, ('material',))
        except RuntimeError:
            pass
        else:
            raise AssertionError(bad)
        assert before == (width.default_value, mode.default_value)
    p['values'][-1]['value'] = 1.
    assert not lp.apply(scene, p, ('material',))
    assert abs(width.default_value - .65) < 1e-5 and mode.default_value == 1
    log('11 rejected invalid INT, no partial write, accepted 1.0 and FLOAT .65')


def check_overlay():
    a, b, source = [bpy.data.scenes.new(name) for name in ('Overlay A', 'Overlay B', 'Source')]
    a['zzz_owner'], b['zzz_owner'] = 'aaaa1111', 'bbbb2222'
    x, y, unrelated = [bpy.data.collections.new(renderer.UNPROVEN_OVERLAY_COLLECTION + suffix)
                       for suffix in ('aaaa1111', 'bbbb2222', 'irrelevant')]
    a.collection.children.link(x)
    a.collection.children.link(unrelated)
    b.collection.children.link(y)
    a.zzz_toon.show_unproven_overlays = False
    assert x.hide_render and not y.hide_render and not unrelated.hide_render
    b.zzz_toon.show_unproven_overlays = False
    a.zzz_toon.show_unproven_overlays = True
    assert not x.hide_render and y.hide_render
    source.collection.children.link(x)
    a.zzz_toon.show_unproven_overlays = False
    assert not x.hide_render and a.zzz_toon.status_kind == 'warn'
    source.zzz_toon.show_unproven_overlays = False
    assert not x.hide_render
    log('08 scenes isolated, shared collection protected')


def check_old(path, output):
    scene = opened(path)
    assert appearance._auto_profile(scene) is None
    try:
        appearance._require_auto_profile(scene)
    except ValueError as exc:
        assert '没有自动参数快照' in str(exc)
    else:
        raise AssertionError('missing baseline accepted')
    assert bpy.ops.zzz_toon.look_action(action='SAVE', name='A') == {'FINISHED'}
    assert bpy.ops.zzz_toon.look_action(action='LOAD', name='A') == {'FINISHED'}
    root = next(obj for obj in scene.objects if obj.get('zzz_run'))
    mmd_adapter.select_root(bpy.context, root)
    run = json.loads(root['zzz_run'])
    assert run['version'] == '0.8.29'
    assert workflow._existing(bpy.context, root, run['resource_dir'], run['outline_scale'], mode=run['mode'])
    scene.render.resolution_x = scene.render.resolution_y = 240
    scene.render.resolution_percentage, scene.eevee.taa_render_samples = 100, 3
    image = render(scene, output / 'legacy_0829.png')
    assert image.max() > .5 and image[0::4].std() > .02
    log('10 legacy rendered, save/load A works, automatic baseline missing')


def main(output, a, b, old):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    mmd_tools.register()
    zzz_mmd_toon.register()
    scene = opened(a)
    check_lut(scene, output)
    assert appearance._auto_profile(scene) is not None
    check_output_and_framing(scene, output)
    check_light(scene)
    check_transfer(a, b)
    check_overlay()
    check_old(old, output)
    log('IMAGE AND SCENE REGRESSION PASSED')


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
