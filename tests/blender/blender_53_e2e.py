"""Blender 5.3 E2E: import PMX -> scan -> configure -> render -> verify.

This is the 5.3 counterpart of the Goo-era suites. Those scripts hard-gate on
Goo Engine 4.4 (explicit_goo_4_4); this one hard-gates on 5.3 native NPR nodes.

Usage (from the repository root):

    "C:/MMD/blender/blender-5.3.0-windows-x64/blender.exe" -b --factory-startup \
        --python tests/blender/blender_53_e2e.py -- astra [--res 480] [--samples 8]

Environment:
    ZZZ_PLUGIN_ROOT   import the add-on from this directory (default: the repository)
    ZZZ_MMD_TOOLS_PARENT  folder containing mmd_tools (default: detected per Blender version)
    ZZZ_FIXTURES      fixture JSON (default: tests/fixtures.json)

Exit code: 0 only when every check passes; any failure raises (Blender exits 1).
"""
import json
import os
import struct
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import bpy  # noqa: E402
import testenv  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []


def _arg(name, default):
    if name in ARGS:
        return ARGS[ARGS.index(name) + 1]
    return default


KIND = next((a for a in ARGS if not a.startswith('--') and a not in ('480', '8', '16')), 'astra')
RESOLUTION = int(_arg('--res', 480))
SAMPLES = int(_arg('--samples', 8))
PLUGIN_ROOT = Path(os.environ.get('ZZZ_PLUGIN_ROOT') or ROOT).resolve()
CHECKS = []


def check(name, value, detail=None):
    CHECKS.append({'name': name, 'pass': bool(value), 'detail': detail})
    if not value:
        raise AssertionError(name + (': ' + str(detail) if detail is not None else ''))


def main():
    check('blender_5_3', bpy.app.version[:2] == (5, 3), bpy.app.version_string)
    check('plugin_source', (PLUGIN_ROOT / 'zzz_mmd_toon' / '__init__.py').is_file(), str(PLUGIN_ROOT))
    sys.path.insert(0, str(PLUGIN_ROOT))
    sys.path.append(str(testenv.mmd_parent()))
    import mmd_tools
    mmd_tools.register()
    import zzz_mmd_toon
    check('plugin_import', str(Path(zzz_mmd_toon.__file__).resolve()).startswith(str(PLUGIN_ROOT)),
          zzz_mmd_toon.__file__)
    zzz_mmd_toon.register()
    from zzz_mmd_toon import workflow
    from zzz_mmd_toon.core.constants import is_additive_overlay
    from zzz_mmd_toon.mmd import mmd_adapter
    from zzz_mmd_toon.shader import toon_build_npr53

    toon_build_npr53.ensure_npr53_nodes()

    pmx, resource = testenv.fixtures()[KIND]
    stamp = time.strftime('%Y%m%d_%H%M%S')
    out = ROOT / 'test_outputs' / 'e2e53' / (KIND + '_' + stamp)
    out.mkdir(parents=True, exist_ok=True)

    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    imported = bpy.ops.mmd_tools.import_model(
        filepath=pmx, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        scale=.08, clean_model=False, remove_doubles=False, rename_bones=False, save_log=False)
    check('pmx_imported', imported == {'FINISHED'}, sorted(imported))
    _, _, root, arm, meshes = mmd_adapter.selected(bpy.context)
    mmd_adapter.select_root(bpy.context, root)

    settings = bpy.context.scene.zzz_toon
    settings.resource_dir = resource
    settings.output_dir = str(out)
    settings.samples = SAMPLES
    settings.resolution = RESOLUTION
    settings.render_preset = 'PREVIEW'
    settings.stage_preset = 'NONE'
    settings.no_resource_mode = False

    attempts = []
    for _ in range(2):
        result = bpy.ops.zzz_toon.run(render=True)
        attempts.append(list(result))
        if result == {'FINISHED'}:
            break
        if '再点一次' not in (settings.status or ''):
            break
    check('configure_finished', attempts[-1] == ['FINISHED'], attempts)

    raw = root.get('zzz_run')
    check('run_record', bool(raw))
    data = json.loads(raw)
    scene = bpy.context.scene
    check('render_scene_active', scene.get('zzz_owner') == data.get('owner'), scene.name)
    rows = data.get('mapping') or []
    check('mapping_rows', bool(rows) and all(r.get('slot') is not None and r.get('name') for r in rows), len(rows))
    # 名字以 '+' 结尾的加法叠层不参与 '未解析' 判定：0.8.21 起头发类（髮+/后发+）
    # 默认不渲染，其余 '+' 层照常渲染但归入可一键关闭的集合。
    missing = [{'name': r.get('name'), 'stem': r.get('stem'), 'keep': r.get('keep_original'),
               'preserve': r.get('preserve_source_texture')} for r in rows if not r.get('stem')
               and not is_additive_overlay(r.get('name'))
               and not r.get('reversed_normals')]   # B6: 法线朝内的槽已自动改用几何法线渲染，不算未解析
    # 未解析槽按设计保留 MMD 原材质并在映射表/报告里标出，只有 fatal 资源错误才阻止配置
    # （configure_finished 已覆盖）。这里改成显式预算，并要求每个未解析槽都带诊断，不是静默放过。
    budget = int(_arg('--max-unresolved', '0'))
    check('unresolved_within_budget', len(missing) <= budget, {'budget': budget, 'unresolved': missing})
    unreported = [r.get('name') for r in rows
                  if not r.get('stem') and not r.get('reversed_normals')
                  and not is_additive_overlay(r.get('name'))
                  and not r.get('unresolved_reason')
                  and not (r.get('binding_evidence') or {}).get('blockers')]
    check('unresolved_are_reported', not unreported, unreported)

    output = Path(data['output'])
    report_path = output / '配置验证报告.json'
    check('validation_report', report_path.is_file(), str(report_path))
    report = json.loads(report_path.read_text(encoding='utf-8'))
    gate = report.get('gate') or {}
    check('scene_gate_present', bool(gate), list(report))
    check('scene_gate_verdict', gate.get('verdict') in (None, 'pass'), gate.get('verdict'))

    pngs = [p for p in output.rglob('*.png') if p.stat().st_size > 1024]
    check('render_png', bool(pngs), [str(p) for p in pngs][:3])
    image = pngs[0]
    with image.open('rb') as file:
        header = file.read(24)
    png_size = struct.unpack('>II', header[16:24])
    expected_size = scene.render.resolution_x, scene.render.resolution_y
    percentage = scene.render.resolution_percentage
    expected_pixels = tuple(value * percentage // 100 for value in expected_size)
    check('actual_png_dimensions', png_size == expected_pixels, (png_size, expected_pixels))
    preset = report.get('render_preset')
    if preset is not None:
        check('reported_preset_dimensions', tuple(preset['resolution']) == expected_size, preset)

    main = scene.view_layers.get('ViewLayer')
    eye = scene.view_layers.get('Eye')
    check('main_layer', main is not None)
    check('eye_layer', eye is not None)
    main_aovs = {(a.name, a.type) for a in main.aovs}
    eye_aovs = {(a.name, a.type) for a in eye.aovs}
    check('main_aovs', {('Normal', 'COLOR'), ('Rim', 'COLOR'), ('Hair', 'VALUE'), ('Avatar', 'VALUE')} <= main_aovs, sorted(map(list, main_aovs)))
    check('eye_aovs', {('Eye', 'VALUE'), ('Eyebrow', 'VALUE')} <= eye_aovs, sorted(map(list, eye_aovs)))
    # 0.8.21 修复：叠层集合若留在 Eye 通道里，眼透叠回来的是「头发盖眼的自己」，效果等于没有。
    leaked = [lc.collection.name for lc in eye.layer_collection.children
              if lc.collection.name.startswith('ZZZ_加法叠层_未证明_') and not lc.exclude]
    check('eye_layer_excludes_overlays', not leaked, leaked)
    comp = getattr(scene, 'compositing_node_group', None)
    check('compositor_group', comp is not None, getattr(comp, 'name', None))

    core = bpy.data.node_groups.get('ZZZ_Toon_Core')
    check('core_group', core is not None)
    from zzz_mmd_toon.shader.toon_core import INPUTS, NPR_EXTENSION_INPUTS
    expected_inputs = {name for _, name, *_ in INPUTS + NPR_EXTENSION_INPUTS}
    active_inputs = {i.name for i in core.interface.items_tree if i.item_type == 'SOCKET' and i.in_out == 'INPUT'}
    check('core_input_contract', active_inputs == expected_inputs, sorted(active_inputs ^ expected_inputs))
    ao = [n for n in bpy.data.node_groups['_ZZZ53_03_ContactShadow'].nodes if n.bl_idname == 'ShaderNodeAmbientOcclusion'] if bpy.data.node_groups.get('_ZZZ53_03_ContactShadow') else []
    check('contact_ao_node', len(ao) == 1)

    summary = {'kind': KIND, 'attempts': attempts, 'rows': len(rows), 'output': str(output),
               'image': str(image), 'image_bytes': image.stat().st_size,
               'checks': len(CHECKS), 'blender': bpy.app.version_string,
               'plugin': str(PLUGIN_ROOT)}
    (out / 'e2e_summary.json').write_text(json.dumps({'summary': summary, 'checks': CHECKS}, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    print('E2E53 ' + json.dumps(summary, ensure_ascii=False, default=str))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        print('E2E53_FAILED ' + json.dumps({'kind': KIND, 'checks': CHECKS}, ensure_ascii=False, default=str))
        raise
