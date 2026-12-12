# SPDX-License-Identifier: GPL-3.0-or-later
"""Use separate Blender processes and ZZZ_PLUGIN_ROOT to compare both builds."""
import ctypes
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from unittest.mock import patch

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon.core import queries, validation
from zzz_mmd_toon.mapping import common
from zzz_mmd_toon.scene import look_profiles
from zzz_mmd_toon.shader import fringe_depth


def timed(fn, n):
    values = []
    for _ in range(n):
        start = perf_counter()
        fn()
        values.append((perf_counter() - start) * 1000)
    return median(values)


def memory():
    if sys.platform != 'win32':
        return {}
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD)] + [
            (key, ctypes.c_size_t) for key in ('peak', 'resident', 'q_peak_paged', 'q_paged',
                                              'q_peak_nonpaged', 'q_nonpaged', 'pagefile', 'peak_pagefile')]

    pc = Counters()
    pc.cb = ctypes.sizeof(pc)
    current = ctypes.windll.kernel32.GetCurrentProcess
    current.restype = wintypes.HANDLE
    get_info = ctypes.windll.psapi.GetProcessMemoryInfo
    get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    assert get_info(current(), ctypes.byref(pc), pc.cb)
    return {key: getattr(pc, key) for key in ('resident', 'peak', 'pagefile', 'peak_pagefile')}


def main(path, output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    mmd_tools.register()
    zzz_mmd_toon.register()
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 1280, 720, 100
    scene.eevee.taa_render_samples = 3
    data = {'build': zzz_mmd_toon.bl_info['version']}
    assert validation.configured_graph_matches(scene)
    data['guard_ms'] = timed(lambda: validation.configured_graph_matches(scene), 3)
    data['capture_ms'] = timed(lambda: look_profiles.capture(scene), 5)
    comp = queries.scene_compositor_tree(scene)
    link = next(link for link in comp.links if link.to_node.type == 'GROUP_OUTPUT')
    source, target = link.from_socket, link.to_socket
    comp.links.remove(link)
    assert not validation.configured_graph_matches(scene)
    comp.links.new(source, target)
    assert validation.configured_graph_matches(scene)
    for _, mat, core in look_profiles.material_cores(scene):
        if mat.get('preview_role') == 'face':
            core.inputs['Fringe Mode'].default_value = 2

    def refresh():
        fringe_depth.refresh(scene, bpy.context.evaluated_depsgraph_get())

    def cold():
        fringe_depth.clear()
        refresh()

    def read(image):
        rgba = np.empty(len(image.pixels), dtype=np.float32)
        image.pixels.foreach_get(rgba)
        return rgba.reshape(-1, 4)

    image = bpy.data.images[json.loads(scene[fringe_depth.CONFIG])['image']]
    data['raster_cold_ms'] = timed(cold, 3)
    data['raster_hit_ms'] = timed(refresh, 5)
    graph = bpy.context.evaluated_depsgraph_get()
    data['triangles'] = sum(len(fringe_depth._triangles(obj, graph)[1]) for obj in fringe_depth._sources(scene))
    rgba = read(image)
    np.save(output / 'depth.npy', rgba)
    data['coverage'] = float(rgba[:, 1].mean())
    data['active_values'] = np.unique(rgba[:, 2]).tolist()
    scene.render.filepath = str(output / 'raster.png')
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    rendered = bpy.data.images.load(scene.render.filepath, check_existing=False)
    np.save(output / 'render.npy', read(rendered))
    bpy.data.images.remove(rendered)
    image = bpy.data.images.new('4096 alpha benchmark', 4096, 4096, alpha=True, float_buffer=True)
    image.generated_color = (.5, .25, .75, .2)
    _ = image.pixels[0]
    data['memory_before'] = memory()
    cache = {}
    obj = next(obj for obj in look_profiles.owned_meshes(scene) if obj.data.materials and obj.data.uv_layers)
    started = perf_counter()
    stats = common.slot_uv_alpha_stats([obj], obj.data.materials[0].as_pointer(), image, alpha_cache=cache)
    data['alpha_read_ms'] = (perf_counter() - started) * 1000
    data['memory_after'] = memory()
    layer = next(iter(cache.values()))
    data['alpha_retained_buffer_bytes'] = layer.base.nbytes if layer.base is not None else layer.nbytes
    data['alpha_stats'] = stats
    assert stats and abs(stats['mean'] - .2) < 1e-5
    if zzz_mmd_toon.bl_info['version'] >= (0, 8, 40):
        image = bpy.data.images[json.loads(scene[fringe_depth.CONFIG])['image']]
        token = fringe_depth._last[scene.as_pointer()]
        scene.frame_set(scene.frame_current + 1)
        refresh()
        assert token == fringe_depth._last[scene.as_pointer()] and np.array_equal(rgba, read(image))
        binding = json.loads(scene[fringe_depth.CONFIG])
        pivot = scene.objects[binding['center']]
        pivot.location.x += .04
        bpy.context.view_layer.update()
        refresh()
        assert token != fringe_depth._last[scene.as_pointer()] and not np.array_equal(rgba, read(image))
        sun = scene.objects[binding['sun']]
        light_token = fringe_depth._last[scene.as_pointer()]
        sun.rotation_euler.x += .15
        bpy.context.view_layer.update()
        refresh()
        assert light_token != fringe_depth._last[scene.as_pointer()]
        hair = next(iter(fringe_depth._sources(scene)))
        if hair.data.shape_keys is None:
            hair.shape_key_add(name='Basis')
        deform = hair.shape_key_add(name='Maintenance fringe deformation', from_mix=False)
        vertices = np.empty(len(deform.data) * 3, dtype=np.float32)
        deform.data.foreach_get('co', vertices)
        previous_geometry = fringe_depth._triangles(hair, bpy.context.evaluated_depsgraph_get())[0]
        prior = read(image)
        vertices[0::3] += .045
        deform.data.foreach_set('co', vertices)
        deform.value = 1.
        hair.data.update()
        bpy.context.view_layer.update()
        refresh()
        new_geometry = fringe_depth._triangles(hair, bpy.context.evaluated_depsgraph_get())[0]
        assert not np.array_equal(previous_geometry, new_geometry), 'deformation did not reach the evaluated mesh'
        assert not np.array_equal(prior, read(image))

        target = bpy.data.images.new('Maintenance replacement raster', *image.size, float_buffer=True, is_data=True)
        binding['image'] = target.name
        scene[fringe_depth.CONFIG] = json.dumps(binding)
        refresh()
        assert np.array_equal(read(image)[:, :3], read(target)[:, :3])
        with patch.object(fringe_depth, '_sources', return_value=()):
            refresh()
            assert (read(target)[:, :3] == 0).all()

        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
        scene = bpy.context.scene
        for _, mat, core in look_profiles.material_cores(scene):
            if mat.get('preview_role') == 'face':
                core.inputs['Fringe Mode'].default_value = 2
        refresh()
        target = bpy.data.images[json.loads(scene[fringe_depth.CONFIG])['image']]
        assert (read(target)[:, 1] > 0).any()
        data['raster_regressions'] = ['unchanged frame', 'head motion', 'light direction',
                                      'hair deformation', 'target image', 'empty source', 'load']

    (output / 'metrics.json').write_text(json.dumps(data, indent=2), encoding='utf-8')
    print('MAINT_PERF', json.dumps(data), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
