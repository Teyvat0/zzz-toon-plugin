# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeatable, camera-only showcase framing for a configured character."""
from contextlib import contextmanager
import json
import shutil
import subprocess
import math
import sys
from pathlib import Path
from time import perf_counter

import bpy
import numpy as np
from mathutils import Vector

from . import renderer, stage
from ..core.validation import configured_graph_matches

FRAMINGS = {
    'FACE': ('面部特写', .90, .26),
    'HALF': ('半身', .72, .63),
    'FULL': ('全身', .50, 1.12),
    'BACK': ('背面', .50, 1.12),
}
_ORBITS = {}


def framing(scene, kind, azimuth=0., elevation=0., magnification=1., shift=(0., 0.), bounds=None):
    from mathutils import Quaternion, Vector

    if bounds is None:
        minimum, maximum, xy, _, height = stage.character_bounds(scene, scene.get('zzz_owner'))
    else:
        minimum, maximum = bounds
        xy = ((minimum.x + maximum.x) / 2, (minimum.y + maximum.y) / 2)
        height = max(.001, maximum.z - minimum.z)
    _, target_height, size = FRAMINGS[kind]
    center = Vector((*xy, minimum.z + height * target_height))
    run = json.loads(scene.get('zzz_run', '{}'))
    keep = run.get('keep', {})
    head = scene.objects.get(keep.get('HeadCenter', ''))
    head_fwd = scene.objects.get(keep.get('HeadForward', ''))
    heading = Vector((0., -1., 0.))
    if head and head_fwd:
        if kind == 'FACE':
            center = head.matrix_world.translation.copy()
        heading = head_fwd.matrix_world.translation - head.matrix_world.translation
        heading.z = 0.
        if heading.length < 1e-5:
            heading = Vector((0., -1., 0.))
        heading.normalize()
    turn = azimuth + (math.pi if kind == 'BACK' else 0.)
    direction = Quaternion((0., 0., 1.), turn) @ heading
    right = Vector((-direction.y, direction.x, 0.))
    center += right * (shift[0] * size * height)
    center.z += shift[1] * size * height
    direction = direction * math.cos(elevation) + Vector((0., 0., math.sin(elevation)))
    height_span = height * size / magnification
    width_span = max(maximum.x - minimum.x, maximum.y - minimum.y) / magnification
    span = max(height_span, width_span * .65) if kind in ('FULL', 'BACK') else height_span
    return center, direction, span


def set_view(context, kind, azimuth, elevation, zoom, shift=(0., 0.)):
    center, direction, span = framing(context.scene, kind, azimuth, elevation, zoom, shift)
    region = context.space_data.region_3d
    region.view_rotation = (-direction).to_track_quat('-Z', 'Y')
    region.view_location = center
    region.view_distance = span * 1.25
    region.view_perspective = 'ORTHO'
    context.area.tag_redraw()


def start_orbit(context):
    region = context.space_data.region_3d
    key = context.area.as_pointer()
    if key in _ORBITS:
        raise RuntimeError('此视口已在展示模式')
    _ORBITS[key] = (region, region.view_location.copy(), region.view_rotation.copy(),
                    region.view_distance, region.view_perspective)
    return key


def stop_orbit(key):
    state = _ORBITS.pop(key, None)
    if state is None:
        return
    region, location, rotation, distance, perspective = state
    try:
        region.view_location = location
        region.view_rotation = rotation
        region.view_distance = distance
        region.view_perspective = perspective
    except ReferenceError:
        pass


def stop_all(_unused=None):
    for key in list(_ORBITS):
        stop_orbit(key)


def _output_settings(render):
    # RNA order restores media and format before channels and depth, and video
    # container and codec before their dependent settings.
    blocks = [render.image_settings]
    if (getattr(render, 'ffmpeg', None) is not None
            and (getattr(render.image_settings, 'media_type', None) == 'VIDEO'
                 or render.image_settings.file_format == 'FFMPEG')):
        blocks.append(render.ffmpeg)
    return [(block, prop.identifier, getattr(block, prop.identifier))
            for block in blocks for prop in block.bl_rna.properties
            if not prop.is_readonly and prop.type in {'ENUM', 'BOOLEAN', 'INT', 'FLOAT', 'STRING'}]


@contextmanager
def render_camera(scene):
    original, filepath = scene.camera, scene.render.filepath
    previous = _output_settings(scene.render)
    camera = bpy.data.cameras.new('ZZZ Showcase Camera')
    obj = None
    try:
        obj = bpy.data.objects.new(camera.name, camera)
        scene.collection.objects.link(obj)
        scene.camera = obj
        scene.render.image_settings.media_type = 'IMAGE'
        scene.render.image_settings.file_format = 'PNG'
        camera.type, camera.lens = 'PERSP', 50.
        yield obj
    finally:
        primary = sys.exc_info()[1]
        failures = []
        try:
            for target, name, value in [(scene, 'camera', original),
                                        (scene.render, 'filepath', filepath), *previous]:
                try:
                    if getattr(target, name) != value:
                        setattr(target, name, value)
                except Exception as exc:
                    failures.append((name, exc))
        finally:
            try:
                if obj is not None:
                    bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as exc:
                failures.append(('临时相机对象', exc))
            finally:
                try:
                    bpy.data.cameras.remove(camera)
                except Exception as exc:
                    failures.append(('临时相机数据', exc))
        if failures:
            error = primary or RuntimeError('部分展示输出设置恢复失败')
            for name, exc in failures:
                error.add_note(f'{name} · {exc}')
            if primary is None:
                raise error from failures[0][1]


def _render_subjects(scene):
    def visit(layer):
        if layer.exclude or layer.collection.hide_render:
            return
        yield from layer.collection.objects
        for child in layer.children:
            yield from visit(child)

    objects = set()
    owner = scene.get('zzz_owner')
    for layer in scene.view_layers:
        if layer.use:
            objects.update(obj for obj in visit(layer.layer_collection) if obj.type == 'MESH'
                           and obj.get('zzz_owner') == owner and not obj.hide_render)
    return objects


def render_poses(context, camera, kind, views):
    """Fit the frozen pose in the actual camera frustum at every planned angle."""
    scene = context.scene
    angles = [math.tau * index / views for index in range(views)]
    if kind not in ('FULL', 'BACK'):
        aspect = (scene.render.resolution_x * scene.render.pixel_aspect_x /
                  max(1., scene.render.resolution_y * scene.render.pixel_aspect_y))
        return [(center + direction * (max(aspect, 1.) * span * camera.data.lens / camera.data.sensor_width),
                 (-direction).to_track_quat('-Z', 'Y').to_euler())
                for angle in angles for center, direction, span in [framing(scene, kind, angle)]]
    context.view_layer.update()
    points = renderer.evaluated_vertices(_render_subjects(scene), context.evaluated_depsgraph_get())
    if not len(points):
        raise RuntimeError('没有可用于展示取景的角色顶点')
    bounds = (Vector(points.min(axis=0)), Vector(points.max(axis=0)))
    frame = np.asarray([corner / -corner.z for corner in camera.data.view_frame(scene=scene)])
    left, bottom = frame[:, :2].min(axis=0)
    right, top = frame[:, :2].max(axis=0)
    margin = .06
    inner_left, inner_right = left + (right - left) * margin, right - (right - left) * margin
    inner_bottom, inner_top = bottom + (top - bottom) * margin, top - (top - bottom) * margin
    poses = []
    distance = 0.
    for angle in angles:
        center, direction, _ = framing(scene, kind, angle, bounds=bounds)
        rotation = (-direction).to_track_quat('-Z', 'Y')
        x, y, z = ((points - np.asarray(center)) @ np.asarray(rotation.to_matrix())).T
        required = np.maximum.reduce([x / inner_left, x / inner_right, y / inner_bottom,
                                      y / inner_top, np.full_like(z, camera.data.clip_start * 2)])
        distance = max(distance, float((z + required).max()))
        poses.append((center, direction, rotation.to_euler()))
    return [(center + direction * distance, rotation) for center, direction, rotation in poses]


def render_views(context, folder, kind, views, *, video=False):
    """Render one unchanged pose from equally spaced azimuths."""
    scene = context.scene
    if not configured_graph_matches(scene):
        raise RuntimeError('场景着色图与配置签名不符，请先使用插件校验')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    from . import render_metrics

    elapsed = []
    statistics = []
    with render_camera(scene) as camera:
        for index, (location, rotation) in enumerate(render_poses(context, camera, kind, views)):
            camera.location = location
            camera.rotation_euler = rotation
            scene.render.filepath = str(folder / f'{index + 1:04}.png')
            started = perf_counter()
            result = bpy.ops.render.render(write_still=True)
            if result != {'FINISHED'}:
                raise RuntimeError(f'展示渲染中断，第 {index + 1} 帧')
            elapsed.append(perf_counter() - started)
            if index == 0 or views <= 8:
                context.view_layer.update()
                regions = render_metrics.projected_regions(scene, camera, context.evaluated_depsgraph_get())
                statistics.append(render_metrics.inspect(scene.render.filepath, regions))
    metadata = {'frame': scene.frame_current, 'fps': scene.render.fps / scene.render.fps_base,
                'framing': kind, 'views': views, 'times_seconds': elapsed,
                'resolution': [scene.render.resolution_x, scene.render.resolution_y],
                'render_percentage': scene.render.resolution_percentage}
    metadata['node_count'] = render_metrics.node_count(scene)
    metadata['first_render_seconds'] = elapsed[0]
    metadata['image_statistics'] = statistics
    if video:
        encoder = shutil.which('ffmpeg')
        if encoder is None:
            metadata['video_status'] = 'PNG sequence saved; ffmpeg is unavailable'
        else:
            video_path = folder / 'turntable.mp4'
            result = subprocess.run([encoder, '-nostdin', '-hide_banner', '-loglevel', 'error',
                                     '-framerate', str(metadata['fps']), '-i', str(folder / '%04d.png'),
                                     '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2',
                                     '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(video_path)],
                                    capture_output=True, text=True, check=False)
            metadata['video_status'] = 'MP4 saved' if result.returncode == 0 else result.stderr.strip()
    render_metrics.write(folder / 'render.json', metadata)
    return metadata
