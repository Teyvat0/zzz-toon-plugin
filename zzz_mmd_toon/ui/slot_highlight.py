# SPDX-License-Identifier: GPL-3.0-or-later
"""视口材质槽两遍透视面高亮 + 2D 四角取景框 + 自动避让面板的浮动槽名条。

仅使用视口叠加层绘制，不创建任何场景数据块，渲染期间自动跳过。
"""
import bpy
from bpy.props import BoolProperty
from ..mmd import mmd_adapter

_handle_view = None
_handle_pixel = None
_target = None
_cache = None
_dirty = False

_COLOR_XRAY = (1.0, 0.48, 0.08, 0.14)
_COLOR_FACE = (1.0, 0.42, 0.06, 0.42)
_COLOR_CORNER = (1.0, 0.62, 0.12, 0.95)
_COLOR_TAG_BG = (0.08, 0.09, 0.12, 0.84)
_COLOR_TAG_TEXT = (1.0, 0.95, 0.86, 1.0)


def _redraw():
    wm = getattr(bpy.context, 'window_manager', None)
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def mark_dirty(_scene=None, _depsgraph=None):
    """在依赖图更新后标记缓存失效（仅在高亮开启时生效，避免多余开销）。"""
    global _dirty
    if _target is not None:
        _dirty = True


def redraw_on_row_change(_settings, _context):
    global _dirty
    if _target is not None:
        _dirty = True
        _redraw()


def _safe_remove(handle):
    if handle is None:
        return
    try:
        bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
    except (ValueError, ReferenceError):
        pass


def clear():
    global _handle_view, _handle_pixel, _target, _cache, _dirty
    hv, hp = _handle_view, _handle_pixel
    _handle_view = _handle_pixel = None
    _safe_remove(hv)
    _safe_remove(hp)
    _target = _cache = None
    _dirty = False


def active(context):
    return bool(context.area and _target == (context.scene.as_pointer(), context.area.as_pointer()))


def slot_edges(mesh, material):
    """只收集这个材质 ID 的面边，合并同一网格中重复的边。"""
    slots = {i for i, mat in enumerate(mesh.materials) if mat == material}
    if not slots:
        return set()
    return {tuple(sorted(edge)) for poly in mesh.polygons if poly.material_index in slots
            for edge in poly.edge_keys}


def slot_triangles(mesh, material):
    """收集目标材质槽的三角面顶点索引元组，用于透视半透明面填充。"""
    slots = {i for i, mat in enumerate(mesh.materials) if mat == material}
    if not slots:
        return []
    if hasattr(mesh, 'calc_loop_triangles'):
        mesh.calc_loop_triangles()
    tris = []
    for tri in getattr(mesh, 'loop_triangles', ()):
        if tri.material_index in slots:
            tris.append((int(tri.vertices[0]), int(tri.vertices[1]), int(tri.vertices[2])))
    if tris:
        return tris
    # 兼容轻量测试 mock：无 loop_triangles 时做扇形三角化
    for poly in getattr(mesh, 'polygons', ()):
        if poly.material_index not in slots:
            continue
        verts = list(getattr(poly, 'vertices', ()))
        if len(verts) >= 3:
            v0 = int(verts[0])
            for k in range(1, len(verts) - 1):
                tris.append((v0, int(verts[k]), int(verts[k + 1])))
    return tris


def _current(context):
    settings = context.scene.zzz_toon
    if not 0 <= settings.row_index < len(settings.rows):
        raise RuntimeError('请先扫描材质并选择一行')
    row = settings.rows[settings.row_index]
    _, _, root, _, meshes = mmd_adapter.selected(context, for_display=True)
    if settings.scan_root is not None and root != settings.scan_root:
        raise RuntimeError('当前模型与材质清单不一致，请重新扫描')
    materials = mmd_adapter.original_materials(meshes)
    mat = next((m for m in materials if m.get('zzz_source_slot') == row.slot), None)
    if mat is None and row.slot < len(materials):
        mat = materials[row.slot]
    if mat is None or mmd_adapter.material_name(mat) != row.source_name:
        raise RuntimeError('当前模型与材质清单不一致，请重新扫描')
    matching = [ob for ob in meshes if any(m == mat for m in ob.data.materials)]
    visible = [ob for ob in matching if ob.visible_get(view_layer=context.view_layer)]
    hidden_count = len(matching) - len(visible)
    return root, row, mat, visible, hidden_count


def _frame(context, mat, meshes):
    from mathutils import Vector
    vertices = (ob.matrix_world @ ob.data.vertices[i].co for ob in meshes
                for i in {v for edge in slot_edges(ob.data, mat) for v in edge})
    first = next(vertices, None)
    if first is None:
        raise RuntimeError('当前视图中没有此材质的可见面')
    low, high = list(first), list(first)
    for point in vertices:
        for axis in range(3):
            low[axis] = min(low[axis], point[axis])
            high[axis] = max(high[axis], point[axis])
    view = context.space_data.region_3d
    view.view_location = (Vector(low) + Vector(high)) * .5
    view.view_distance = max((Vector(high) - Vector(low)).length * 1.8, .12)


def _bbox_corners(points):
    if not points:
        return ()
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    zs = [float(p[2]) for p in points]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    z0, z1 = min(zs), max(zs)
    return (
        (x0, y0, z0), (x1, y0, z0), (x0, y1, z0), (x1, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x0, y1, z1), (x1, y1, z1),
    )


def _safe_panel_margins(area):
    """计算 Tools / UI 侧边栏宽度，避免浮动槽名条被面板遮挡。"""
    left_margin = 16.0
    right_margin = 16.0
    if area is None:
        return left_margin, right_margin
    for reg in getattr(area, 'regions', ()):
        w = float(getattr(reg, 'width', 0) or 0)
        if w <= 1.0:
            continue
        if reg.type == 'TOOLS':
            left_margin = max(left_margin, w + 12.0)
        elif reg.type == 'UI':
            right_margin = max(right_margin, w + 12.0)
    return left_margin, right_margin


def compute_corner_bracket_lines(min_x, min_y, max_x, max_y, *, pad=8.0):
    """计算 2D 四角 L 型取景框的线段顶点对（纯数学，便于单测）。"""
    x0, y0 = float(min_x) - pad, float(min_y) - pad
    x1, y1 = float(max_x) + pad, float(max_y) + pad
    w, h = max(0.0, x1 - x0), max(0.0, y1 - y0)
    arm = min(18.0, 0.25 * min(w, h))
    if arm < 3.0:
        arm = 6.0
    return [
        (x0, y0), (x0 + arm, y0), (x0, y0), (x0, y0 + arm),
        (x1, y0), (x1 - arm, y0), (x1, y0), (x1, y0 + arm),
        (x0, y1), (x0 + arm, y1), (x0, y1), (x0, y1 - arm),
        (x1, y1), (x1 - arm, y1), (x1, y1), (x1, y1 - arm),
    ]


def _refresh(context):
    """按需重建材质槽的三角面与包围盒缓存；未脏且拓扑未变时直接复用。"""
    global _cache, _dirty
    if _cache is None:
        return None
    try:
        root, row, mat, meshes, hidden_count = _current(context)
    except (RuntimeError, ReferenceError, ValueError):
        _cache.update(key=None, label='')
        return None
    if root.as_pointer() != _cache['root']:
        _cache.update(key=None, label='')
        return None
    import gpu
    from gpu_extras.batch import batch_for_shader
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = [(ob, ob.evaluated_get(depsgraph)) for ob in meshes]
    scene = context.scene
    frame_sig = (getattr(scene, 'frame_current', 0), round(float(getattr(scene, 'frame_subframe', 0.0)), 4))
    key = (mat.as_pointer(), frame_sig, hidden_count, tuple(
        (
            ob.as_pointer(),
            ob.data.as_pointer(),
            len(ob.data.polygons),
            len(ev.data.vertices),
            tuple(round(float(v), 5) for r in ev.matrix_world for v in r),
            tuple(round(float(v), 5) for corner in ev.bound_box for v in corner),
        )
        for ob, ev in evaluated))
    if _dirty or _cache['key'] != key:
        _dirty = False
        tri_coords = []
        edge_coords = []
        used_pts = []
        for ob, ev in evaluated:
            tris = slot_triangles(ob.data, mat)
            edges = slot_edges(ob.data, mat)
            mesh = ev.data if len(ev.data.vertices) == len(ob.data.vertices) else ob.data
            mw = ev.matrix_world
            verts = mesh.vertices
            if tris:
                for i0, i1, i2 in tris:
                    p0, p1, p2 = mw @ verts[i0].co, mw @ verts[i1].co, mw @ verts[i2].co
                    tri_coords.extend((p0, p1, p2))
                used_pts.extend(tri_coords[-len(tris) * 3:])
            if edges:
                for a, b in edges:
                    edge_coords.append(mw @ verts[a].co)
                    edge_coords.append(mw @ verts[b].co)
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        batch_tris = batch_for_shader(shader, 'TRIS', {'pos': tri_coords}) if tri_coords else None
        batch_edges = batch_for_shader(shader, 'LINES', {'pos': edge_coords}) if edge_coords else None
        status = 'ok'
        if not tri_coords and not edge_coords:
            status = 'hidden' if hidden_count > 0 else 'empty'
        label_base = f'{int(row.slot):02d} {row.source_name}'
        _cache.update(
            key=key,
            shader=shader,
            batch_tris=batch_tris,
            batch_edges=batch_edges,
            bbox_corners=_bbox_corners(used_pts),
            label=label_base,
            status=status,
        )
    return _cache


def _is_rendering():
    return bool(hasattr(bpy.app, 'is_job_running') and bpy.app.is_job_running('RENDER'))


def _draw_view():
    if _is_rendering():
        return
    context = bpy.context
    space = getattr(context, 'space_data', None)
    if not context.area or space is None or not active(context):
        return
    if not space.overlay.show_overlays:
        return
    import gpu
    try:
        cache = _refresh(context)
        if cache is None or cache.get('batch_tris') is None:
            return
        shader = cache['shader']
        batch_tris = cache['batch_tris']
        batch_edges = cache.get('batch_edges')
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_mask_set(False)
        gpu.state.face_culling_set('NONE')
        shader.bind()
        # 第一遍：忽略深度半透明透视，定位被遮挡或极小配件
        gpu.state.depth_test_set('NONE')
        shader.uniform_float('color', _COLOR_XRAY)
        batch_tris.draw(shader)
        # 第二遍：正常深度遮挡面高亮，轮廓清晰
        gpu.state.depth_test_set('LESS_EQUAL')
        shader.uniform_float('color', _COLOR_FACE)
        batch_tris.draw(shader)
        if batch_edges is not None:
            shader.uniform_float('color', (1.0, 0.56, 0.14, 0.65))
            batch_edges.draw(shader)
    except (RuntimeError, ReferenceError, ValueError):
        return
    finally:
        try:
            gpu.state.depth_test_set('LESS_EQUAL')
            gpu.state.depth_mask_set(True)
            gpu.state.blend_set('NONE')
        except Exception:
            pass


def _draw_pixel():
    if _is_rendering():
        return
    context = bpy.context
    space = getattr(context, 'space_data', None)
    region = getattr(context, 'region', None)
    rv3d = getattr(context, 'region_data', None)
    if not context.area or space is None or region is None or rv3d is None or not active(context):
        return
    if not space.overlay.show_overlays:
        return
    if _cache is None or not _cache.get('label'):
        return
    import blf
    import gpu
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from gpu_extras.batch import batch_for_shader

    rw, rh = float(region.width), float(region.height)
    left_m, right_m = _safe_panel_margins(context.area)
    status = _cache.get('status', 'ok')
    label = _cache['label']
    corners_3d = _cache.get('bbox_corners') or ()

    pts_2d = []
    for co in corners_3d:
        p = location_3d_to_region_2d(region, rv3d, co)
        if p is not None:
            pts_2d.append((float(p.x), float(p.y)))

    in_view = False
    box_bounds = None
    if pts_2d:
        xs = [p[0] for p in pts_2d]
        ys = [p[1] for p in pts_2d]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        in_view = (max_x >= 0 and min_x <= rw and max_y >= 0 and min_y <= rh)
        box_bounds = (min_x, min_y, max_x, max_y)

    if status == 'hidden':
        text = f'{label}（默认隐藏）'
    elif status == 'empty':
        text = f'{label}（无对应面）'
    elif not in_view:
        text = f'{label}（视野外）'
    else:
        text = label

    try:
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('NONE')
        shader.bind()

        # 四角 L 型取景框
        if box_bounds is not None and in_view:
            line_pts = compute_corner_bracket_lines(*box_bounds)
            batch_box = batch_for_shader(shader, 'LINES', {'pos': line_pts})
            gpu.state.line_width_set(2.0)
            shader.uniform_float('color', _COLOR_CORNER)
            batch_box.draw(shader)
            gpu.state.line_width_set(1.0)

        # 浮动槽名条（自动避让 Tools / UI 面板）
        font_id = 0
        blf.size(font_id, 13)
        tw, th = blf.dimensions(font_id, text)
        pad_x, pad_y = 8.0, 5.0
        tag_w, tag_h = tw + pad_x * 2.0, th + pad_y * 2.0
        if box_bounds is not None and in_view:
            tx = box_bounds[0]
            ty = box_bounds[3] + 14.0
            if ty + tag_h > rh - 28.0:
                ty = max(16.0, box_bounds[1] - tag_h - 14.0)
        else:
            tx = left_m + 12.0
            ty = max(16.0, rh - tag_h - 56.0)
        tx = max(left_m, min(tx, max(left_m, rw - right_m - tag_w)))
        ty = max(12.0, min(ty, max(12.0, rh - tag_h - 12.0)))

        quad = [
            (tx, ty), (tx + tag_w, ty), (tx + tag_w, ty + tag_h),
            (tx, ty), (tx + tag_w, ty + tag_h), (tx, ty + tag_h),
        ]
        batch_bg = batch_for_shader(shader, 'TRIS', {'pos': quad})
        shader.uniform_float('color', _COLOR_TAG_BG)
        batch_bg.draw(shader)

        blf.color(font_id, *_COLOR_TAG_TEXT)
        blf.position(font_id, tx + pad_x, ty + pad_y, 0.0)
        blf.draw(font_id, text)
    except (RuntimeError, ReferenceError, ValueError):
        return
    finally:
        try:
            gpu.state.line_width_set(1.0)
            gpu.state.depth_test_set('LESS_EQUAL')
            gpu.state.blend_set('NONE')
        except Exception:
            pass


def clear_on_load(_):
    clear()


class ZZZ_OT_slot_highlight(bpy.types.Operator):
    bl_idname = 'zzz_toon.slot_highlight'
    bl_label = '高亮材质槽'
    bl_description = '在当前视口用半透明透视面和屏幕四角框高亮所选材质，切换映射行时跟随更新（简单说：一眼看清材质在模型哪块，藏在里面也能定位）'
    frame: BoolProperty(default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.type == 'VIEW_3D')

    def execute(self, context):
        global _target, _handle_view, _handle_pixel, _cache, _dirty
        if active(context) and not self.frame:
            clear()
            _redraw()
            return {'FINISHED'}
        try:
            root, _row, mat, meshes, _hidden = _current(context)
            if self.frame:
                _frame(context, mat, meshes)
        except (RuntimeError, ReferenceError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        clear()
        _target = (context.scene.as_pointer(), context.area.as_pointer())
        _cache = {'root': root.as_pointer(), 'key': None, 'batch_tris': None, 'batch_edges': None,
                  'bbox_corners': (), 'label': '', 'status': 'ok'}
        _dirty = True
        _handle_view = bpy.types.SpaceView3D.draw_handler_add(_draw_view, (), 'WINDOW', 'POST_VIEW')
        _handle_pixel = bpy.types.SpaceView3D.draw_handler_add(_draw_pixel, (), 'WINDOW', 'POST_PIXEL')
        _redraw()
        return {'FINISHED'}
