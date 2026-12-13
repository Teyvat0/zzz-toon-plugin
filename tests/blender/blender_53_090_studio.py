# SPDX-License-Identifier: GPL-3.0-or-later
"""Real multi-character framing, temporary EXR state, and a full 72-frame turntable."""
import json
import os
from pathlib import Path
import re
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
from zzz_mmd_toon.core import characters, queries
from zzz_mmd_toon.scene import preview_studio as studio, renderer


def main(input_file, output):
    mmd_tools.register()
    zzz_mmd_toon.register()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.open_mainfile(filepath=str(Path(input_file).resolve()), load_ui=False)
    ctx, scene = bpy.context, bpy.context.scene
    assert len(characters.list_characters(scene)) == 3
    sizes = ((1280, 720), (720, 1280), (768, 768))
    points = renderer.evaluated_vertices(studio._render_subjects(scene), ctx.evaluated_depsgraph_get())
    count = len(bpy.data.cameras)
    with studio.render_camera(scene) as camera:
        for width, height in sizes:
            scene.render.resolution_x, scene.render.resolution_y = width, height
            for kind in ('FULL', 'BACK'):
                poses = studio.render_poses(ctx, camera, kind, 72)
                for location, orientation in poses:
                    camera.location, camera.rotation_euler = location, orientation
                    ctx.view_layer.update()
                    mat = camera.calc_matrix_camera(ctx.evaluated_depsgraph_get(), x=width, y=height)
                    combined = np.asarray(mat @ camera.matrix_world.inverted())
                    clip = points @ combined[:, :3].T + combined[:, 3]
                    assert (clip[:, 3] > 0.).all()
                    assert (np.abs(clip[:, :2]) < clip[:, 3, None]).all(), (width, height, kind)
    print('W5_PROJECTION', len(points), 'visible vertices, zero outside all 432 projections', flush=True)
    assert len(bpy.data.cameras) == count
    original = scene.camera
    queries.set_image_format(scene.render.image_settings, 'OPEN_EXR', 'RGBA')
    scene.render.image_settings.color_depth = '32'
    scene.render.resolution_x, scene.render.resolution_y = 144, 256
    scene.eevee.taa_render_samples = 1
    still = studio.render_views(ctx, output / 'four', 'FULL', 4)
    assert len(still['image_statistics']) == 4
    active_only = studio.render_views(ctx, output / 'active', 'FULL', 1, scope='ACTIVE')
    assert active_only['scope'] == 'ACTIVE' and len(active_only['times_seconds']) == 1
    class _CancelRenderOps:
        class render:
            @staticmethod
            def render(**_kw):
                return {'CANCELLED'}

    class _CancelBpy:
        ops = _CancelRenderOps()

        def __getattr__(self, name):
            return getattr(bpy, name)

    with patch.object(studio, 'bpy', _CancelBpy()):
        try:
            studio.render_views(ctx, output / 'cancelled', 'FULL', 1)
        except RuntimeError:
            pass
        else:
            raise AssertionError('cancelled showcase render did not raise')
    assert len(bpy.data.cameras) == count and scene.camera == original
    assert scene.render.image_settings.file_format == 'OPEN_EXR' and scene.render.image_settings.color_depth == '32'
    scene.render.resolution_x, scene.render.resolution_y = 224, 126
    result = studio.render_views(ctx, output / 'turntable', 'FULL', 72, video=True)
    assert result['video_status'] == 'MP4 saved'
    frames = sorted(p for p in (output / 'turntable').glob('*.png') if re.fullmatch(r'\d{4}\.png', p.name))
    assert len(frames) == 72, len(frames)
    assert (output / 'turntable' / 'turntable.mp4').stat().st_size > 1024
    assert len(bpy.data.cameras) == count and scene.camera == original
    assert scene.render.image_settings.file_format == 'OPEN_EXR' and scene.render.image_settings.color_depth == '32'
    print('W5_TURNTABLE', len(result['times_seconds']), 'PNG + MP4; ACTIVE, cancel, EXR32 and camera restored', flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
