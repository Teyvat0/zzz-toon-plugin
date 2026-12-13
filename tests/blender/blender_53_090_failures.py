# SPDX-License-Identifier: GPL-3.0-or-later
"""T08: Fault injection, retention guards (D13), save-callback tampering, bad presets, and D15 strict archive cache."""
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, transaction, validation
from zzz_mmd_toon.mapping import auto_mapping, user_mapping
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import look_profiles


def check_d13_retention(dst):
    base = dst / 'd13_runs'
    base.mkdir(parents=True, exist_ok=False)
    names = [
        '仿ZZZ渲染_20261213_010001_aaaaaaaa',
        '仿ZZZ渲染_20261213_010002_bbbbbbbb',
        '仿ZZZ渲染_20261213_010003_cccccccc',
        '仿ZZZ渲染_20261213_010004_dddddddd',
    ]
    dirs = []
    for name in names:
        d = base / name
        d.mkdir()
        (d / 'marker.txt').write_text(name, encoding='utf-8')
        dirs.append(d)
    unrelated = base / 'keep_unrelated_folder'
    unrelated.mkdir()

    # keep=0 must delete nothing.
    assert transaction.prune_runs(base, 0) == []
    assert all(d.is_dir() for d in dirs)

    # keep=3 with protected oldest must delete nothing.
    assert transaction.prune_runs(base, 3, protected=[dirs[0] / '00_回退.blend']) == []
    assert all(d.is_dir() for d in dirs)

    # Occupied / failed rmtree must not be reported as removed.
    with patch.object(transaction.shutil, 'rmtree', return_value=None):
        removed = transaction.prune_runs(base, 1)
    assert removed == [] and all(d.is_dir() for d in dirs)

    # keep=1 with dirs[1] protected removes dirs[0] and dirs[2], keeps dirs[1], dirs[3] and unrelated.
    removed = transaction.prune_runs(base, 1, protected=[str(dirs[1] / '00_回退.blend')])
    assert {Path(p).name for p in removed} == {names[0], names[2]}
    assert not dirs[0].exists() and dirs[1].exists() and not dirs[2].exists() and dirs[3].exists()
    assert unrelated.is_dir()
    print('T08_D13 retention keep=0/1/3, protected checkpoint, and occupied-dir safety passed', flush=True)


def check_save_tamper_and_duplicate_id(input_file, dst):
    bpy.ops.wm.open_mainfile(filepath=str(Path(input_file).resolve()), load_ui=False)
    mats = [m for m in bpy.data.materials if hasattr(m, 'mmd_material') and int(m.mmd_material.material_id) >= 0]
    assert len(mats) >= 2
    # 1) Duplicate non-negative native Material ID must block checkpoint before save.
    orig_id = int(mats[1].mmd_material.material_id)
    mats[1].mmd_material.material_id = int(mats[0].mmd_material.material_id)
    dup_path = dst / 'dup_blocked.blend'
    try:
        transaction.checkpoint(dup_path)
    except RuntimeError as exc:
        assert '重复原生Material ID' in str(exc)
    else:
        raise AssertionError('duplicate native Material ID was not rejected')
    assert not dup_path.exists()
    mats[1].mmd_material.material_id = orig_id

    # 2) Simulated save_pre callback mutation must create .INVALID_SAVE.json with trusted_checkpoint=False.
    tamper_path = dst / 'tampered_save.blend'
    before = transaction.material_save_state()
    def fake_save(**_kwargs):
        tamper_path.write_bytes(b'BLENDER_FAKE_TAMPER_PAYLOAD')
        mats[0].mmd_material.material_id = orig_id + 9999
        return {'FINISHED'}

    class _TamperWmOps:
        class wm:
            save_as_mainfile = staticmethod(fake_save)

    class _TamperBpy:
        ops = _TamperWmOps()

        def __getattr__(self, name):
            return getattr(bpy, name)

    try:
        with patch.object(transaction, 'bpy', _TamperBpy()):
            try:
                transaction.checkpoint(tamper_path)
            except RuntimeError as exc:
                assert '保存回调意外改变' in str(exc)
            else:
                raise AssertionError('tampered save callback did not raise')
        invalid_json = Path(str(tamper_path) + '.INVALID_SAVE.json')
        assert invalid_json.is_file()
        payload = json.loads(invalid_json.read_text(encoding='utf-8'))
        assert payload['status'] == 'invalid_save_do_not_use' and payload['trusted_checkpoint'] is False
    finally:
        mats[0].mmd_material.material_id = before[0][0][2]
    print('T08_SAVE duplicate ID pre-check and tampered save_pre .INVALID_SAVE.json passed', flush=True)


def check_bad_presets_and_member_faults(input_file):
    bpy.ops.wm.open_mainfile(filepath=str(Path(input_file).resolve()), load_ui=False)
    scene = bpy.context.scene
    a, b, c = characters.list_characters(scene)
    assert validation.configured_graph_matches(scene, authored=True)

    # 1) Bad mapping rows (negative slot, duplicate slot, mismatched name) safely ignored.
    fake_plan = {
        'rows': [{'slot': 0, 'name': 'Body', 'stem': '', 'choices': [], 'warnings': [], 'evidence': []}],
        'material_names': ['Body'],
        'warnings': [],
    }
    user_mapping.apply_saved(fake_plan, data={
        'schema': user_mapping.SCHEMA,
        'slots': [
            {'slot': -1, 'name': 'BadNeg'},
            {'slot': 99, 'name': 'OutOfRange'},
            {'slot': 0, 'name': 'WrongName', 'keep_original': True},
            'not-a-dict',
        ],
    })
    assert fake_plan['rows'][0]['stem'] == '' and len(fake_plan['warnings']) >= 3

    # 2) Non-integer mode (1.9) and NaN in look profile must reject whole batch without partial writes.
    assert bpy.ops.zzz_toon.select_member(char_id=a.char_id) == {'FINISHED'}
    profile = look_profiles.capture(scene, owner=a.owner)
    profile_b_before = look_profiles.capture(scene, owner=b.owner)
    hair_entry = next(
        row for row in profile['values']
        if row['address'][0] == 'material' and row['address'][3] == 'Hair Mode'
    )
    orig_hair_mode = hair_entry['value']
    exposure_entry = next(
        row for row in profile['values']
        if row['address'] == ['look', '', '', 'view_exposure']
    )
    orig_exposure = exposure_entry['value']

    bad_int = json.loads(json.dumps(profile))
    for row in bad_int['values']:
        if row['address'] == ['look', '', '', 'view_exposure']:
            row['value'] = orig_exposure + 0.5
        if row['address'] == hair_entry['address']:
            row['value'] = 1.9
    try:
        look_profiles.apply(scene, bad_int)
    except (ValueError, RuntimeError):
        pass
    else:
        raise AssertionError('fractional INT Hair Mode 1.9 was accepted')
    assert abs(scene.zzz_toon.view_exposure - orig_exposure) < 1e-6
    assert look_profiles.capture(scene, owner=b.owner) == profile_b_before

    bad_nan = json.loads(json.dumps(profile))
    for row in bad_nan['values']:
        if row['address'] == hair_entry['address']:
            row['value'] = float('nan')
    try:
        look_profiles.apply(scene, bad_nan)
    except (ValueError, RuntimeError):
        pass
    else:
        raise AssertionError('NaN value in profile was accepted')
    assert look_profiles.capture(scene, owner=b.owner) == profile_b_before

    # 3) Missing / broken member run record marks B with error and blocks configured_graph_matches,
    #    while A remains readable/editable.
    saved_b_run = b.root['zzz_run']
    b.root['zzz_run'] = '{broken_json'
    listed = characters.list_characters(scene)
    assert not listed[0].error and listed[1].error and not listed[2].error
    assert not validation.configured_graph_matches(scene, authored=True)
    b.root['zzz_run'] = saved_b_run
    assert validation.configured_graph_matches(scene, authored=True)

    # 4) Unlinking one slot mesh of B breaks graph validation and is caught.
    b_mesh = next(o for o in scene.objects if o.type == 'MESH' and o.get('zzz_owner') == b.owner)
    linked_cols = [col for col in bpy.data.collections if b_mesh.name in col.objects]
    for col in linked_cols:
        col.objects.unlink(b_mesh)
    assert not validation.configured_graph_matches(scene, authored=True)
    for col in linked_cols:
        col.objects.link(b_mesh)
    assert validation.configured_graph_matches(scene, authored=True)
    print('T08_FAULTS bad mapping, INT 1.9/NaN atomic reject, broken member and missing mesh caught', flush=True)


def check_d15_strict_archive_cache(dst):
    """Positive + negative proof for D15: strict MME_DUPLICATE_OFF is never served from stale cache."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    res_dir = dst / 'd15_resources'
    (res_dir / 'Materials').mkdir(parents=True)
    (res_dir / 'Textures').mkdir(parents=True)

    # Build minimal game resource JSON + textures for donor slot 0 (Body).
    def save_png(path, rgba, *, gradient=False):
        img = bpy.data.images.new(path.name, 8, 8, alpha=True)
        px = []
        for y in range(8):
            for x in range(8):
                if gradient:
                    px.extend((min(1.0, rgba[0] * (0.5 + x / 14.0)),
                               min(1.0, rgba[1] * (0.5 + y / 14.0)),
                               rgba[2], rgba[3]))
                else:
                    px.extend(rgba)
        img.pixels.foreach_set(px)
        img.filepath_raw = str(path)
        img.file_format = 'PNG'
        img.save()
        bpy.data.images.remove(img)

    d_tex = res_dir / 'Textures' / 'Hero_Body_D.png'
    n_tex = res_dir / 'Textures' / 'Hero_Body_N.png'
    m_tex = res_dir / 'Textures' / 'Hero_Body_M.png'
    a_tex = res_dir / 'Textures' / 'Hero_Body_A.png'
    overlay_tex = dst / 'overlay_low_alpha.png'
    sphere_tex = dst / 'sphere_add.png'
    save_png(d_tex, (0.8, 0.7, 0.6, 1.0), gradient=True)
    save_png(n_tex, (0.5, 0.5, 1.0, 1.0))
    save_png(m_tex, (0.0, 0.0, 0.5, 1.0))
    save_png(a_tex, (1.0, 0.5, 0.0, 1.0))
    save_png(overlay_tex, (0.15, 0.85, 0.95, 0.2), gradient=True)
    save_png(sphere_tex, (0.5, 0.5, 0.5, 1.0))

    mat_json = {
        'm_Name': 'MAT_Hero_Body',
        'm_SavedProperties': {
            'm_TexEnvs': {
                '_MainTex': {'m_Texture': {'Name': 'Hero_Body_D'}},
                '_LightTex': {'m_Texture': {'Name': 'Hero_Body_N'}},
                '_OtherDataTex': {'m_Texture': {'Name': 'Hero_Body_M'}},
                '_OtherDataTex2': {'m_Texture': {'Name': 'Hero_Body_A'}},
            },
            'm_Floats': {},
            'm_Colors': {},
        },
    }
    (res_dir / 'Materials' / 'MAT_Hero_Body.json').write_text(json.dumps(mat_json), encoding='utf-8')

    # Construct minimal MMD hierarchy: ROOT -> ARMATURE -> MESH with identical donor + overlay triangle.
    root = bpy.data.objects.new('D15_Root', None)
    root.mmd_type = 'ROOT'
    scene.collection.objects.link(root)

    arm_data = bpy.data.armatures.new('D15_Arm')
    arm = bpy.data.objects.new('D15_Arm', arm_data)
    scene.collection.objects.link(arm)
    arm.parent = root
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    bone = arm_data.edit_bones.new('BoneA')
    bone.head = (0.0, 0.0, 0.0)
    bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode='OBJECT')

    mesh_data = bpy.data.meshes.new('D15_Mesh')
    # Triangle 0 (donor, verts 0,1,2) and Triangle 1 (exact duplicate overlay, verts 3,4,5).
    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)] * 2
    faces = [(0, 1, 2), (3, 4, 5)]
    mesh_data.from_pydata(verts, [], faces)
    uv1 = mesh_data.uv_layers.new(name='UVMap')
    uv2 = mesh_data.uv_layers.new(name='UVMap_Secondary')
    uv_coords = [(0.1, 0.1), (0.9, 0.1), (0.1, 0.9)] * 2
    for i, coord in enumerate(uv_coords):
        uv1.data[i].uv = coord
        uv2.data[i].uv = coord
    mesh_data.uv_layers.active = uv1
    mesh_data.update()

    mesh_obj = bpy.data.objects.new('D15_Mesh', mesh_data)
    scene.collection.objects.link(mesh_obj)
    mesh_obj.parent = arm
    mod = mesh_obj.modifiers.new('mmd_bone_order_override', 'ARMATURE')
    mod.object = arm

    vg = mesh_obj.vertex_groups.new(name='BoneA')
    vg.add([0, 1, 2, 3, 4, 5], 1.0, 'REPLACE')

    mesh_obj.shape_key_add(name='Basis', from_mix=False)
    sk = mesh_obj.shape_key_add(name='MorphA', from_mix=False)
    sk.data[0].co = (0.0, 0.0, 0.1)
    sk.data[3].co = (0.0, 0.0, 0.1)

    def make_mmd_mat(name, base_path, *, sphere_path=None):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        mat.mmd_material.name_j = name
        mat.mmd_material.is_double_sided = False
        nodes = mat.node_tree.nodes
        tex = nodes.new('ShaderNodeTexImage')
        tex.name = 'mmd_base_tex'
        tex.image = bpy.data.images.load(str(base_path), check_existing=True)
        if sphere_path is not None:
            mat.mmd_material.sphere_texture_type = '2'
            stex = nodes.new('ShaderNodeTexImage')
            stex.name = 'mmd_sphere_tex'
            stex.image = bpy.data.images.load(str(sphere_path), check_existing=True)
        return mat

    mat_donor = make_mmd_mat('Body', d_tex)
    mat_overlay = make_mmd_mat('OverlaySpecial', overlay_tex, sphere_path=sphere_tex)
    mesh_data.materials.append(mat_donor)
    mesh_data.materials.append(mat_overlay)
    mesh_data.polygons[0].material_index = 0
    mesh_data.polygons[1].material_index = 1
    mesh_data.update()

    mmd_adapter.select_root(bpy.context, root)
    os.environ['ZZZ_E2E_IGNORE_SAVED_MAPPING'] = '1'
    workflow._scan_cache_clear()

    # Positive case: identical geometry/UV/weights/ShapeKeys + low-alpha ADD sphere -> MME_DUPLICATE_OFF.
    plan1 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=False)
    row1 = plan1['rows'][1]
    assert row1.get('effect_policy') == 'MME_DUPLICATE_OFF' and row1.get('archive') is True, row1
    # Strict archive result must NOT stay in scan cache.
    assert workflow._SCAN_CACHE.plan is None

    # Negative case 1: alter vertex weight on overlay triangle only, re-scan with force=False.
    vg.add([3], 0.4, 'REPLACE')
    plan2 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=False)
    row2 = plan2['rows'][1]
    assert row2.get('effect_policy') != 'MME_DUPLICATE_OFF' and not row2.get('archive'), row2

    # Restore weight -> verify MME_DUPLICATE_OFF comes back; then alter non-active UV2.
    vg.add([3], 1.0, 'REPLACE')
    plan3 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=True)
    assert plan3['rows'][1].get('effect_policy') == 'MME_DUPLICATE_OFF'
    uv2.data[3].uv = (0.42, 0.77)
    plan4 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=False)
    assert plan4['rows'][1].get('effect_policy') != 'MME_DUPLICATE_OFF' and not plan4['rows'][1].get('archive')

    # Restore UV2 -> verify MME_DUPLICATE_OFF comes back; then alter ShapeKey delta on overlay vertex.
    uv2.data[3].uv = (0.1, 0.1)
    plan5 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=True)
    assert plan5['rows'][1].get('effect_policy') == 'MME_DUPLICATE_OFF'
    sk.data[3].co = (0.0, 0.0, 0.35)
    plan6 = workflow.scan(bpy.context, str(res_dir), mode='GAME_JSON', force=False)
    assert plan6['rows'][1].get('effect_policy') != 'MME_DUPLICATE_OFF' and not plan6['rows'][1].get('archive')

    print('T08_D15 strict MME_DUPLICATE_OFF positive + weight/UV2/ShapeKey invalidation passed', flush=True)


def main(input_file, dst):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    check_d13_retention(dst)
    check_save_tamper_and_duplicate_id(input_file, dst)
    check_bad_presets_and_member_faults(input_file)
    check_d15_strict_archive_cache(dst)
    print('T08_ALL_PASSED', str(dst), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
