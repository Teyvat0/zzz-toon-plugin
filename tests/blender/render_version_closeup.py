"""Render the same character close-up from one add-on version (comparison harness).

One Blender process renders one version: the add-on is imported from ZZZ_PLUGIN_ROOT,
the fixture PMX/resource folder comes from tests/fixtures.json, then the script

    import PMX -> configure (render=False) -> version's own CLOSEUP framing preset
    -> fixed main-sun direction -> render one square PNG

The framing deliberately comes from the add-on preset ("面部特写"), not from a
hand-rolled camera, so the four versions are comparable by construction.

Usage:

    <blender.exe> -b --factory-startup --python tests/blender/render_version_closeup.py \
        -- <kind> <label> <out.png>

Environment:
    ZZZ_PLUGIN_ROOT  add-on source root for this version (default: this repository)
    ZZZ_MMD_TOOLS_PARENT  folder containing mmd_tools
    ZZZ_E2E_IGNORE_SAVED_MAPPING=1  ignore saved per-slot choices when scanning

It prints one `CMP {...}` JSON line with version/engine/rows/image; the exit code is
non-zero only for a hard failure.
"""
import json
import math
import os
import sys
import traceback
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import bpy  # noqa: E402
import testenv  # noqa: E402
from mathutils import Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
KIND = ARGS[0] if len(ARGS) > 0 else 'wanzhou'
LABEL = ARGS[1] if len(ARGS) > 1 else 'dev'
OUT = (Path(ARGS[2]) if len(ARGS) > 2 else
       ROOT / 'test_outputs' / 'version_compare' / (KIND + '_' + LABEL + '.png')).resolve()
PLUGIN_ROOT = Path(os.environ.get('ZZZ_PLUGIN_ROOT') or ROOT).resolve()
RENDER_SIZE = int(os.environ.get('ZZZ_RENDER_SIZE') or 720)


def _set(settings, name, value):
    if hasattr(settings, name):
        try:
            setattr(settings, name, value)
        except (TypeError, ValueError, AttributeError):
            pass


def _head(scene):
    center = next((o for o in scene.objects if 'HeadCenter' in o.name), None)
    arm = next((o for o in scene.objects if o.type == 'ARMATURE'), None)
    if center is not None:
        return center.matrix_world.translation.copy(), arm
    if arm is not None:
        bone = next((arm.pose.bones[n] for n in ('頭', '头', 'head', 'HEAD') if arm.pose.bones.get(n)), None)
        if bone is not None:
            return arm.matrix_world @ bone.head, arm
    return None, arm


def _manual_closeup(scene):
    """Versions before v0.6 have no apply_framing operator; replicate the CLOSEUP
    preset exactly (meas: 1.6811 m in front of HeadCenter, 85 mm, 1:1)."""
    head, arm = _head(scene)
    if head is None:
        raise RuntimeError('no head reference for the fallback camera')
    forward = Vector((0, -1, 0))
    forward_obj = next((o for o in scene.objects if 'HeadForward' in o.name), None)
    if forward_obj is not None:
        delta = forward_obj.matrix_world.translation - head
        if delta.length > 1e-5:
            forward = delta.normalized()
    up = (arm.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized() if arm is not None else Vector((0, 0, 1))
    cam = scene.camera
    if cam is None:
        raise RuntimeError('configured scene has no camera')
    cam.data.lens = 85.0
    cam.data.sensor_width = 36.0
    if hasattr(cam.data, 'sensor_fit'):
        cam.data.sensor_fit = 'HORIZONTAL'
    if hasattr(cam.data, 'dof') and hasattr(cam.data.dof, 'use_dof'):
        cam.data.dof.use_dof = False
    cam.location = head + forward * 1.6811 + up * -0.002
    target = head
    cam.rotation_mode = 'QUATERNION'
    cam.rotation_quaternion = (target - cam.location).to_track_quat('-Z', 'Y')
    return 'preset-equivalent-fallback'


def apply_camera_json(scene, path):
    """Apply a full camera world matrix dumped from the newest version's CLOSEUP preset.

    Old versions compute their own framing (or none), so a fixed matrix is the only
    way to compare identical crops across the Goo era and 5.3."""
    import json as _json
    from mathutils import Matrix
    data = _json.loads(Path(path).read_text(encoding='utf-8'))
    cam = scene.camera
    if cam is None:
        raise RuntimeError('configured scene has no camera')
    rows = [data['matrix_world'][i * 4:(i + 1) * 4] for i in range(4)]
    cam.matrix_world = Matrix(rows)
    cam.data.lens = float(data.get('lens', 85.0))
    if 'sensor_width' in data:
        cam.data.sensor_width = float(data['sensor_width'])
    if hasattr(cam.data, 'dof') and hasattr(cam.data.dof, 'use_dof'):
        cam.data.dof.use_dof = False
    scene.render.resolution_x = scene.render.resolution_y = RENDER_SIZE
    scene.render.resolution_percentage = 100
    for axis in ('pixel_aspect_x', 'pixel_aspect_y'):
        if hasattr(scene.render, axis):
            setattr(scene.render, axis, 1.0)
    head, _ = _head(scene)
    dist = (cam.matrix_world.translation - head).length if head is not None else None
    return 'camera-json', dist


def apply_closeup(scene):
    camera_json = os.environ.get('ZZZ_CAMERA_JSON')
    if camera_json and Path(camera_json).is_file():
        return apply_camera_json(scene, camera_json)
    """Use the add-on's own 面部特写 preset (CLOSEUP) so versions stay comparable."""
    settings = scene.zzz_toon
    _set(settings, 'framing_preset', 'CLOSEUP')
    _set(settings, 'aspect_ratio', '1:1')
    cam = scene.camera
    before = tuple(round(v, 5) for v in cam.location) if cam is not None else None
    try:
        result = bpy.ops.zzz_toon.apply_framing(framing='CLOSEUP')
    except (RuntimeError, TypeError, AttributeError):
        result = {'CANCELLED'}
    probe_head, _ = _head(scene)
    distance = (cam.location - probe_head).length if (cam is not None and probe_head is not None) else None
    if result == {'FINISHED'} and distance is not None and distance > 0.2:
        framing = 'preset-CLOSEUP'
    else:
        framing = _manual_closeup(scene)
        probe_head, _ = _head(scene)
        distance = (cam.location - probe_head).length if (cam is not None and probe_head is not None) else None
    scene.render.resolution_x = scene.render.resolution_y = RENDER_SIZE
    scene.render.resolution_percentage = 100
    for axis in ('pixel_aspect_x', 'pixel_aspect_y'):
        if hasattr(scene.render, axis):
            setattr(scene.render, axis, 1.0)
    return framing, distance


def fixed_sun(scene):
    suns = [o for o in scene.objects if o.type == 'LIGHT' and o.data.type == 'SUN']
    if not suns:
        return None
    sun = max(suns, key=lambda o: o.data.energy)
    sun.rotation_mode = 'XYZ'
    sun.rotation_euler = (math.radians(62), 0.0, math.radians(22))
    return sun.name


def main():
    if not (PLUGIN_ROOT / 'zzz_mmd_toon' / '__init__.py').is_file():
        raise RuntimeError('plugin root missing: ' + str(PLUGIN_ROOT))
    sys.path.insert(0, str(PLUGIN_ROOT))
    sys.path.append(str(testenv.mmd_parent()))
    import mmd_tools
    mmd_tools.register()
    import zzz_mmd_toon
    assert str(Path(zzz_mmd_toon.__file__).resolve()).startswith(str(PLUGIN_ROOT)), zzz_mmd_toon.__file__
    version = '.'.join(str(v) for v in zzz_mmd_toon.bl_info.get('version', ()))
    zzz_mmd_toon.register()

    pmx, resource = testenv.fixtures()[KIND]
    resource = os.environ.get('ZZZ_RESOURCE_DIR') or resource   # e.g. a copy with an injected generic Face SDF
    out_dir = OUT.parent / (KIND + '_' + LABEL + '_work')
    out_dir.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mmd_tools.import_model(
        filepath=pmx, types={'MESH', 'ARMATURE', 'MORPHS', 'DISPLAY', 'PHYSICS'},
        scale=.08, clean_model=False, remove_doubles=False, rename_bones=False, save_log=False)

    settings = bpy.context.scene.zzz_toon
    _set(settings, 'resource_dir', resource)
    _set(settings, 'no_resource_mode', os.environ.get('ZZZ_PMX_ONLY') == '1')
    _set(settings, 'output_dir', str(out_dir))
    _set(settings, 'samples', 8)
    _set(settings, 'resolution', RENDER_SIZE)
    _set(settings, 'stage_preset', 'NONE')
    _set(settings, 'render_preset', 'PREVIEW')

    attempts = []
    for _ in range(2):
        result = bpy.ops.zzz_toon.run(render=False)
        attempts.append(sorted(result))
        if result == {'FINISHED'}:
            break
        status = getattr(settings, 'status', '') or ''
        if '再点一次' not in status:
            raise RuntimeError('configure failed: ' + (status.splitlines()[0] if status else str(result)))
    if attempts[-1] != ['FINISHED']:
        raise RuntimeError('configure cancelled: ' + str(attempts))

    scene = bpy.context.scene
    framing, distance = apply_closeup(scene)
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    if hasattr(scene.render, 'use_compositing'):
        scene.render.use_compositing = True
    sun = fixed_sun(scene)
    head, _ = _head(scene)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(OUT)
    stats = None
    if (PLUGIN_ROOT / 'zzz_mmd_toon' / 'scene' / 'render_metrics.py').is_file():
        from zzz_mmd_toon.scene import look_profiles, render_metrics
        from zzz_mmd_toon.shader import fringe_depth
        stats = render_metrics
        for _, material, core in look_profiles.material_cores(scene):
            for role, env, name in (('hair', 'ZZZ_HAIR_MODE', 'Hair Mode'),
                                    ('face', 'ZZZ_FRINGE_MODE', 'Fringe Mode')):
                if material.get('preview_role') == role and name in core.inputs and env in os.environ:
                    core.inputs[name].default_value = int(os.environ[env])
        bpy.context.view_layer.update()
        fringe_depth.refresh(scene, bpy.context.evaluated_depsgraph_get())
    started = perf_counter()
    bpy.ops.render.render(write_still=True)
    first = perf_counter() - started
    if not OUT.is_file() or OUT.stat().st_size < 1024:
        raise RuntimeError('render produced no image: ' + str(OUT))
    measurements = {'first_render_seconds': first}
    if stats is not None:
        baseline = os.environ.get('ZZZ_COMPARE_BASELINE')
        region = stats.projected_regions(scene, scene.camera, bpy.context.evaluated_depsgraph_get())
        measurements.update({'node_count': stats.node_count(scene), 'fringe_raster_seconds': scene.get('zzz_fringe_raster_seconds'),
                             'regions': stats.inspect(OUT, region, baseline=baseline)})
    if os.environ.get('ZZZ_WARM_RENDER') == '1':
        started = perf_counter()
        bpy.ops.render.render(write_still=False)
        warm = perf_counter() - started
        measurements.update({'warm_render_seconds': warm, 'cold_minus_warm_seconds': first - warm})
    OUT.with_suffix('.metrics.json').write_text(json.dumps(measurements, indent=2), encoding='utf-8')
    print('CMP ' + json.dumps({
        'label': LABEL, 'version': version, 'engine': bpy.app.version_string,
        'kind': KIND, 'attempts': attempts, 'image': str(OUT),
        'bytes': OUT.stat().st_size, 'framing': framing,
        'camera_distance': round(distance, 4) if distance else None,
        'resolution': [scene.render.resolution_x, scene.render.resolution_y],
        'head': [round(v, 4) for v in head] if head else None, 'sun': sun,
        'plugin_root': str(PLUGIN_ROOT),
    }, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        print('CMP_FAILED ' + json.dumps({'label': LABEL, 'kind': KIND, 'plugin_root': str(PLUGIN_ROOT)}, ensure_ascii=False))
        raise
