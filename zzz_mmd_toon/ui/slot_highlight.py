# SPDX-License-Identifier: GPL-3.0-or-later
"""绘制当前材质槽轮廓，使用视口叠加层，不创建场景数据。"""
import bpy
from bpy.props import BoolProperty
from ..mmd import mmd_adapter

_handle = None
_target = None
_cache = None


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def redraw_on_row_change(_settings, _context):
    if _target is not None:
        _redraw()


def clear():
    global _handle, _target, _cache
    handle, _handle = _handle, None
    if handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        except (ValueError, ReferenceError):
            pass   # 空间/类型已注销时处理器可能已被移除，清理不应打断注销流程
    _target = _cache = None


def active(context):
    return bool(context.area and _target == (context.scene.as_pointer(), context.area.as_pointer()))


def slot_edges(mesh, material):
    """只收集这个材质 ID 的面边，合并同一网格中重复的边。"""
    slots = {i for i, mat in enumerate(mesh.materials) if mat == material}
    return {tuple(sorted(edge)) for poly in mesh.polygons if poly.material_index in slots
            for edge in poly.edge_keys}


def _current(context):
    settings = context.scene.zzz_toon
    if not 0 <= settings.row_index < len(settings.rows):
        raise RuntimeError('请先扫描材质并选择一行')
    row = settings.rows[settings.row_index]
    _, _, root, _, meshes = mmd_adapter.selected(context)
    materials = mmd_adapter.original_materials(meshes)
    mat = next((m for m in materials if m.get('zzz_source_slot') == row.slot), None)
    if mat is None and row.slot < len(materials):
        mat = materials[row.slot]
    if mat is None or mmd_adapter.material_name(mat) != row.source_name:
        raise RuntimeError('当前模型与材质清单不一致，请重新扫描')
    return root, mat, [ob for ob in meshes if ob.visible_get(view_layer=context.view_layer)]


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


def _refresh(context):
    """按需重建材质槽的边集与批处理；拓扑/材质没变时直接复用上一帧的 batch。

    视口每次重绘都会调用这里，所以逐边坐标收集和 batch 构建必须只在
    "材质槽或求值拓扑发生变化"时发生，不能每帧重算（大模型上是几万条边的
    Python 循环 + GPU 缓冲重建）。
    """
    global _cache
    if _cache is None:
        return None
    root, mat, meshes = _current(context)
    if root.as_pointer() != _cache['root']:
        return None
    import gpu
    from gpu_extras.batch import batch_for_shader
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = [(ob, ob.evaluated_get(depsgraph)) for ob in meshes]
    scene = context.scene
    frame_sig = (getattr(scene, 'frame_current', 0), round(float(getattr(scene, 'frame_subframe', 0.0)), 4))
    key = (mat.as_pointer(), frame_sig, tuple(
        (
            ob.as_pointer(),
            ob.data.as_pointer(),
            len(ob.data.polygons),
            len(ev.data.vertices),
            tuple(round(float(v), 5) for row in ev.matrix_world for v in row),
            tuple(round(float(v), 5) for corner in ev.bound_box for v in corner),
        )
        for ob, ev in evaluated))
    if _cache['key'] != key:
        entries = [(ob, slot_edges(ob.data, mat)) for ob in meshes]
        coords = []
        for (ob, ev), (_, edges) in zip(evaluated, entries):
            # 描边和细分可能改变拓扑，只有顶点数一致时才取求值坐标。
            mesh = ev.data if len(ev.data.vertices) == len(ob.data.vertices) else ob.data
            coords.extend(ev.matrix_world @ mesh.vertices[i].co for edge in edges for i in edge)
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        _cache.update(key=key, entries=entries, shader=shader,
                      batch=batch_for_shader(shader, 'LINES', {'pos': coords}) if coords else None)
    if _cache['batch'] is None:
        return None
    return _cache['shader'], _cache['batch']


def _draw():
    context = bpy.context
    space = getattr(context, 'space_data', None)
    if not context.area or space is None or not active(context):
        return
    if not space.overlay.show_overlays:
        return
    try:
        prepared = _refresh(context)
        if prepared is None:
            return
        shader, batch = prepared
        shader.bind()
        shader.uniform_float('color', (1.0, 0.37, 0.04, 1.0))
        batch.draw(shader)
    except (RuntimeError, ReferenceError, ValueError):
        return


def clear_on_load(_):
    clear()


class ZZZ_OT_slot_highlight(bpy.types.Operator):
    bl_idname = 'zzz_toon.slot_highlight'
    bl_label = '高亮材质槽'
    bl_description = '在当前视口高亮所选材质的面边，切换映射行时跟随更新'
    frame: BoolProperty(default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.type == 'VIEW_3D')

    def execute(self, context):
        global _target, _handle, _cache
        if active(context) and not self.frame:
            clear()
            _redraw()
            return {'FINISHED'}
        try:
            root, mat, meshes = _current(context)
            if self.frame:
                _frame(context, mat, meshes)
        except RuntimeError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        clear()
        _target = (context.scene.as_pointer(), context.area.as_pointer())
        _cache = {'root': root.as_pointer(), 'key': None, 'entries': [],
                  'shader': None, 'batch': None}
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
        _redraw()
        return {'FINISHED'}

