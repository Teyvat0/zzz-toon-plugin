# SPDX-License-Identifier: GPL-3.0-or-later
"""Run against a pre-configuration Miyabi rollback blend and a scratch directory."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import struct
import sys
from unittest.mock import patch
import zlib

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.mapping import auto_mapping, user_mapping
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import look_profiles
from zzz_mmd_toon.ui import appearance, state


def png(path, alpha):
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))

    body = (b'\x00' + bytes((128, 100, 80, alpha)) * 32) * 32
    path.write_bytes(bytes.fromhex('89504E470D0A1A0A') + chunk(b'IHDR', struct.pack('>IIBBBBB', 32, 32, 8, 6, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(body)) + chunk(b'IEND', b''))


def scene_rows():
    _, _, root, _, meshes = mmd_adapter.selected(bpy.context)
    mmd_adapter.select_root(bpy.context, root)
    return root, meshes, mmd_adapter.original_materials(meshes)


def check(mode, source, resources, output):
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False)
    context = bpy.context
    settings = context.scene.zzz_toon
    game = mode == 'GAME_JSON'
    settings.no_resource_mode = not game
    settings.resource_dir = str(resources)
    root, meshes, materials = scene_rows()

    def scan(force=False):
        result = workflow.scan(context, bpy.path.relpath(str(resources)), mode=mode, force=force)
        assert workflow._SCAN_CACHE.key is not None, 'fixture was not cacheable'
        return result

    plan = scan()
    index = next(i for i, (row, mat) in enumerate(zip(plan['rows'], materials)) if
                 row['role'] == 'body' and not row['transparent_auto']
                 and mat.node_tree.nodes.get('mmd_base_tex') and (not game or row['stem']))
    material = materials[index]
    name = plan['rows'][index]['name']
    texture = material.node_tree.nodes['mmd_base_tex']
    original_image = texture.image
    if game:
        user_mapping.save(resources, [dict(plan['rows'][index], user_selected=True, keep_original=True, stem='')],
                          plan['material_names'])
        assert scan()['rows'][index]['keep_original']
    with patch.object(auto_mapping, 'plan', wraps=auto_mapping.plan) as planner:
        untouched = scan()
        untouched['rows'][index].setdefault('choices', []).append({'stem': 'injected'})
        untouched['rows'][index]['warnings'].append('injected')
        unchanged = scan()
        assert planner.call_count == 0
        assert 'injected' not in unchanged['rows'][index]['warnings']
        assert {'stem': 'injected'} not in unchanged['rows'][index].get('choices', [])
        assert not unchanged['rows'][index]['transparent_auto']

        image = bpy.data.images.new('Maintenance painted alpha', 32, 32, alpha=True)
        image.pixels.foreach_set(np.tile(np.array([.5, .4, .3, .2], dtype=np.float32), 32 * 32))
        image.update()
        texture.image = image
        context.view_layer.update()
        swapped = scan()
        assert planner.call_count == 1
        alpha = swapped['rows'][index]['alpha_range']
        assert np.allclose(alpha, (.2, .2)) and swapped['rows'][index]['transparent_auto']
        assert bpy.ops.zzz_toon.scan() == {'FINISHED'}
        assert planner.call_count == 2 and settings.rows[index].transparent_auto
        # Mutate the current in-memory buffer without a filepath or new datablock.
        image.pixels.foreach_set(np.tile(np.array([.5, .4, .3, .4], dtype=np.float32), 32 * 32))
        image.update()
        assert np.allclose(scan()['rows'][index]['alpha_range'], (.4, .4))
        assert image.is_dirty

        tex_path = output / f'{mode}.png'
        png(tex_path, 255)
        image = bpy.data.images.load(str(tex_path), check_existing=False)
        image.filepath = bpy.path.relpath(str(tex_path))
        texture.image = image
        context.view_layer.update()
        assert np.allclose(scan()['rows'][index]['alpha_range'], (1., 1.))
        png(tex_path, 51)
        before_reload = scan()['rows'][index]['alpha_range']
        image.reload()
        context.view_layer.update()
        assert np.allclose(scan()['rows'][index]['alpha_range'], (.2, .2))
        print('MAINT_SCAN', mode, index, name, 'replace=', alpha, 'disk before reload=', before_reload, 'after=.2', flush=True)

        mesh_obj = next(obj for obj in meshes if material.name in obj.data.materials)
        mesh = mesh_obj.data
        current = planner.call_count
        uv = mesh.uv_layers.active.uv[0]
        original_uv = uv.vector.copy()
        uv.vector = (original_uv.x + .03, original_uv.y)
        assert scan()['rows'] and planner.call_count == current + 1
        uv.vector = original_uv
        face = mesh.polygons[0]
        before_material = face.material_index
        face.material_index = (before_material + 1) % len(mesh.materials)
        assert scan()['rows'] and planner.call_count == current + 2
        face.material_index = before_material
        context.view_layer.update()

    if game:
        texture.image = original_image
        # Discard this test's manual native-image decision, in the isolated fixture copy.
        user_mapping.save(resources, [], [])
        current = scan()
        assert not current['rows'][index]['keep_original']
        state.populate(settings, current)
        for value in ('FLOW', 'LEATHER', 'CLOTH_BACK', 'GLASS', 'MATCAP_ROLL', 'NONE'):
            settings.rows[index].special_surface = value
            data = user_mapping.load(resources)
            item = next((item for item in data['slots'] if item['slot'] == index), {})
            assert item.get('special_surface', 'NONE') == value
            assert 'stem' not in item
            rescan = scan()
            assert rescan['rows'][index].get('special_surface', 'NONE') == value
            state.populate(settings, rescan)
            assert settings.rows[index].special_surface == value
        settings.rows[index].special_surface = 'FLOW'
        snapshot = output / 'game-source.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(snapshot), check_existing=False, relative_remap=True)
        bpy.ops.wm.open_mainfile(filepath=str(snapshot), load_ui=False)
        settings = bpy.context.scene.zzz_toon
        root, _, _ = scene_rows()
        assert settings.rows[index].special_surface == 'FLOW'
        settings.resource_dir = str(resources)
        state.populate(settings, workflow.scan(context, str(resources), mode=mode))
    else:
        state.populate(settings, scan())
        mapping_file = user_mapping.path_for(resources)
        before = mapping_file.read_bytes() if mapping_file.exists() else None
        settings.rows[index].special_surface = 'FLOW'
        assert (mapping_file.read_bytes() if mapping_file.exists() else None) == before
        settings.rows[index].special_surface = 'NONE'
        # The UI scan -> configure path must retain the fresh inferred Alpha.
        assert workflow._mapping(scan(), state.mapping(settings))[index]['transparent_auto']

    settings.output_dir = str(output / mode)
    settings.resource_dir = str(resources)
    state.populate(settings, workflow.scan(context, str(resources), mode=mode))
    settings.unmapped_ack = True
    assert bpy.ops.zzz_toon.run(render=False) == {'FINISHED'}
    configured = bpy.data.filepath
    bpy.ops.wm.open_mainfile(filepath=configured, load_ui=False)
    scene = bpy.context.scene
    root = next(obj for obj in scene.objects if obj.get('zzz_run'))
    mmd_adapter.select_root(bpy.context, root)
    run = json.loads(root['zzz_run'])
    mapped = run['mapping'][index]
    if game:
        assert mapped['special_surface'] == 'FLOW'
        _, _, core = next(triple for triple in look_profiles.material_cores(scene)
                          if triple[0].get('zzz_source_slot') == index)
        frame = next(node for node in core.id_data.nodes if node.label == 'Frame Time')
        assert core.inputs['Emission Strength'].is_linked
        assert any(curve.data_path == frame.outputs[0].path_from_id('default_value')
                   for curve in core.id_data.animation_data.drivers)
    else:
        assert mapped['transparent_auto'] and np.allclose(mapped['alpha_range'], (.2, .2))
    assert appearance._auto_profile(scene)
    assert bpy.ops.zzz_toon.look_action(action='RESET') == {'FINISHED'}
    scene.zzz_toon.row_index = index
    assert bpy.ops.zzz_toon.look_action(action='RESET_SLOT') == {'FINISHED'}
    assert workflow.run(bpy.context, str(resources), mode=mode, render=False)['status'] == 'already_configured_noop'
    print('MAINT_SCAN', mode, 'UI scan/UV/material remap/configure/reopen/preserved output PASS', flush=True)


def main(source, output):
    mmd_tools.register()
    zzz_mmd_toon.register()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    resources = output / 'game'
    shutil.copytree(testenv.fixtures()['miyabi'][1], resources, ignore=shutil.ignore_patterns(user_mapping.FILE))
    for mode in ('PMX_STYLIZED', 'GAME_JSON'):
        check(mode, Path(source).resolve(), resources, output)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
