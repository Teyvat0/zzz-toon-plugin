# SPDX-License-Identifier: GPL-3.0-or-later
"""T09: 1/2/3-character performance metrics, selective fringe-cache isolation, and remove/rejoin lifecycle."""
import ctypes
import json
import os
from pathlib import Path
import statistics
import sys
from time import perf_counter

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, queries, validation
from zzz_mmd_toon.mmd import mmd_adapter
from zzz_mmd_toon.scene import look_profiles, preview_studio, render_metrics
from zzz_mmd_toon.shader import fringe_depth


def process_working_set_mib():
    if os.name != 'nt':
        return None
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ('cb', ctypes.c_ulong),
                ('PageFaultCount', ctypes.c_ulong),
                ('PeakWorkingSetSize', ctypes.c_size_t),
                ('WorkingSetSize', ctypes.c_size_t),
                ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                ('PagefileUsage', ctypes.c_size_t),
                ('PeakPagefileUsage', ctypes.c_size_t),
            ]
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024 * 1024), 2)
    except Exception:
        return None
    return None


def _fringe_mode_set(scene, owner, mode_val):
    for _, _, core in look_profiles.material_cores(scene, owner):
        sock = core.inputs.get('Fringe Mode')
        if sock is not None and not sock.is_linked:
            sock.default_value = mode_val


def measure_scene(blend_path, out_dir, label):
    bpy.ops.wm.open_mainfile(filepath=str(Path(blend_path).resolve()), load_ui=False)
    ctx = bpy.context
    scene = ctx.scene
    members = characters.list_characters(scene)
    assert members and all(not m.error for m in members)

    # Geometry & graph counts.
    meshes = [o for o in scene.objects if o.type == 'MESH' and o.get('zzz_owner')]
    triangles = sum(len(o.data.polygons) for o in meshes)
    view_layers = len(scene.view_layers)
    node_count = render_metrics.node_count(scene)

    # Enable raster fringe for all members to measure cold & cache hit timings.
    for m in members:
        _fringe_mode_set(scene, m.owner, 2)
    fringe_depth.clear()
    deps = ctx.evaluated_depsgraph_get()
    t0 = perf_counter()
    fringe_depth.update(scene, deps)
    fringe_cold_ms = round((perf_counter() - t0) * 1000.0, 2)

    hit_times = []
    for _ in range(5):
        t0 = perf_counter()
        fringe_depth.update(scene, deps)
        hit_times.append((perf_counter() - t0) * 1000.0)
    fringe_hit_ms = round(statistics.median(hit_times), 2)

    # Selective invalidation: rotating only member 0 head must not recompute other members' raster images.
    other_recomputed = None
    if len(members) > 1:
        _, model = mmd_adapter.native()
        arm0 = model(members[0].root).armature()
        head0 = queries.head_bone(arm0)
        pose0 = arm0.pose.bones[head0.name]
        pose0.rotation_mode = 'XYZ'
        orig_rot = tuple(pose0.rotation_euler)
        def member_key(m):
            return scene.as_pointer() if m.owner == scene.get('zzz_owner') else (scene.as_pointer(), m.char_id)
        before_tokens = {m.char_id: fringe_depth._last.get(member_key(m)) for m in members}
        pose0.rotation_euler.z += 0.25
        ctx.view_layer.update()
        deps = ctx.evaluated_depsgraph_get()
        fringe_depth.update(scene, deps)
        after_tokens = {m.char_id: fringe_depth._last.get(member_key(m)) for m in members}
        pose0.rotation_euler = orig_rot
        ctx.view_layer.update()
        other_recomputed = sum(1 for m in members[1:] if after_tokens[m.char_id] != before_tokens[m.char_id])
        assert other_recomputed == 0, f'other members recomputed fringe: before={before_tokens}, after={after_tokens}'

    # Validation timing (3 warm runs median).
    val_times = []
    for _ in range(3):
        t0 = perf_counter()
        assert validation.configured_graph_matches(scene, authored=True)
        val_times.append((perf_counter() - t0) * 1000.0)
    validation_ms = round(statistics.median(val_times), 2)

    # Single-member look snapshot timing (5 runs median).
    snap_times = []
    for _ in range(5):
        t0 = perf_counter()
        snap = look_profiles.capture(scene, owner=members[0].owner)
        assert snap['owner'] == members[0].owner
        snap_times.append((perf_counter() - t0) * 1000.0)
    snapshot_ms = round(statistics.median(snap_times), 2)

    # Render cold + hot frame at uniform 640x360, 3 samples.
    scene.render.resolution_x, scene.render.resolution_y = 640, 360
    scene.render.resolution_percentage = 100
    scene.eevee.taa_render_samples = 3
    render_times = []
    render_dir = out_dir / f'render_{label}'
    render_dir.mkdir(parents=True, exist_ok=False)
    for idx in range(2):
        path = render_dir / f'frame_{idx}.png'
        scene.render.filepath = str(path)
        t0 = perf_counter()
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
        render_times.append(round(perf_counter() - t0, 3))

    return {
        'label': label,
        'members': len(members),
        'mesh_objects': len(meshes),
        'polygons': triangles,
        'view_layers': view_layers,
        'node_count': node_count,
        'fringe_cold_ms': fringe_cold_ms,
        'fringe_hit_ms': fringe_hit_ms,
        'other_members_fringe_recomputed': other_recomputed,
        'validation_ms': validation_ms,
        'snapshot_ms': snapshot_ms,
        'render_first_s': render_times[0],
        'render_second_s': render_times[1],
        'working_set_mib': process_working_set_mib(),
        'vram_mib': None,
    }


def check_remove_rejoin_lifecycle(three_blend, out_dir, rounds=5):
    """Repeatedly remove and rejoin middle character; verify zero leak of cameras/images/layers/handlers."""
    bpy.ops.wm.open_mainfile(filepath=str(Path(three_blend).resolve()), load_ui=False)
    ctx = bpy.context
    scene = ctx.scene
    a, b, c = characters.list_characters(scene)
    b_id = b.char_id
    b_root_name = b.root.name

    def snapshot_counts():
        sc = bpy.context.scene
        comp = queries.scene_compositor_tree(sc)
        dyn_imgs = [img.name for img in bpy.data.images if img.get('zzz_dynamic_fringe_depth')]
        return {
            'members': len(characters.list_characters(sc)),
            'cameras': len(bpy.data.cameras),
            'view_layers': len(sc.view_layers),
            'comp_nodes': len(comp.nodes) if comp else 0,
            'dynamic_fringe_images': len(dyn_imgs),
            'depsgraph_handlers': len(bpy.app.handlers.depsgraph_update_post),
            'frame_handlers': len(bpy.app.handlers.frame_change_post),
            'render_pre_handlers': len(bpy.app.handlers.render_pre),
        }

    baseline = snapshot_counts()
    assert bpy.ops.zzz_toon.select_member(char_id=b_id) == {'FINISHED'}
    scene.zzz_toon.eye_opacity = 0.57
    cycle_dir = out_dir / 'lifecycle_cycles'
    cycle_dir.mkdir(parents=True, exist_ok=False)

    for idx in range(rounds):
        rem_out = cycle_dir / f'r{idx}_remove'
        workflow.remove_character(ctx, b_id, str(rem_out))
        assert len(characters.list_characters(ctx.scene)) == 2
        assert validation.configured_graph_matches(ctx.scene, authored=True)

        rejoin_out = cycle_dir / f'r{idx}_rejoin'
        root_b = bpy.data.objects[b_root_name]
        workflow.rejoin_character(ctx, ctx.scene, root_b, str(rejoin_out))
        assert len(characters.list_characters(ctx.scene)) == 3
        assert validation.configured_graph_matches(ctx.scene, authored=True)
        # Verify eye_opacity value survived remove -> rejoin roundtrip.
        comp = queries.scene_compositor_tree(ctx.scene)
        eye_node = comp.nodes[characters.eye_node_name(ctx.scene, root_b['zzz_char_id'])]
        assert abs(eye_node.inputs['EyeOpacity'].default_value - 0.57) < 1e-5

    after = snapshot_counts()
    assert after == baseline, f'resource leak detected: before={baseline}, after={after}'
    return {'rounds': rounds, 'baseline': baseline, 'after': after}


def main(single_blend, two_blend, three_blend, dst):
    dst = Path(dst).resolve()
    dst.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()

    metrics = [
        measure_scene(single_blend, dst, '1p'),
        measure_scene(two_blend, dst, '2p'),
        measure_scene(three_blend, dst, '3p'),
    ]
    lifecycle = check_remove_rejoin_lifecycle(three_blend, dst, rounds=5)
    summary = {'blender': bpy.app.version_string, 'metrics': metrics, 'lifecycle': lifecycle}
    (dst / 'perf_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print('T09_PERF', json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
