# SPDX-License-Identifier: GPL-3.0-or-later
"""UI 子包聚合入口：统一注册 Blender 类并挂接 workflow 回调。"""
import threading
import bpy
from bpy.props import PointerProperty
from .. import workflow
from ..core import dependencies, ui_hooks, update_check
from ..core.ui_hooks import _POPULATING
from ..mapping import pmx_surface_detect
from ..mmd import motion_60fps
from ..shader import fringe_depth, viewport_preview
from ..scene import lighting, preview_studio
from . import appearance
from . import live_tune, operators_main, operators_stage, panels_main, panels_mapping, panels_stage, state
from . import slot_highlight
from .panels_mapping import pending
from .state import (
    ZZZ_MappingRow,
    ZZZ_Preferences,
    ZZZ_Settings,
    _choice_items,
    clear_scan,
    mapping,
    populate,
)

CLASSES = (
    ZZZ_Preferences,
    ZZZ_MappingRow,
    ZZZ_Settings,
    operators_main.ZZZ_OT_scan,
    operators_main.ZZZ_OT_join_scene,
    operators_main.ZZZ_OT_select_member,
    operators_main.ZZZ_OT_remove_member,
    operators_main.ZZZ_OT_rejoin_member,
    operators_main.ZZZ_OT_scene_physics,
    operators_main.ZZZ_OT_set_ncc_scale,
    operators_main.ZZZ_OT_fast_build_physics,
    operators_main.ZZZ_OT_find_resources,
    slot_highlight.ZZZ_OT_slot_highlight,
    operators_main.ZZZ_OT_run,
    operators_main.ZZZ_OT_choice,
    operators_main.ZZZ_OT_restore,
    operators_main.ZZZ_OT_load_lut,
    operators_main.ZZZ_OT_toggle_viewport_compositor,
    operators_main.ZZZ_OT_transfer_ref_fbx,
    operators_main.ZZZ_OT_check_update,
    operators_main.ZZZ_OT_dismiss_update,
    operators_stage.ZZZ_OT_apply_stage,
    operators_stage.ZZZ_OT_clear_stage,
    operators_stage.ZZZ_OT_apply_framing,
    operators_stage.ZZZ_OT_apply_light_preset,
    operators_stage.ZZZ_OT_apply_render_preset,
    operators_stage.ZZZ_OT_optimize_render,
    operators_stage.ZZZ_OT_scale_60fps,
    operators_stage.ZZZ_OT_restore_30fps,
    operators_stage.ZZZ_OT_merge_nla_to_actions,
    operators_stage.ZZZ_OT_clean_physics,
    operators_stage.ZZZ_OT_bake_physics,
    operators_stage.ZZZ_OT_free_physics_bake,
    operators_stage.ZZZ_OT_isolate_scene_lights,
    operators_stage.ZZZ_OT_restore_scene_lights,
    operators_stage.ZZZ_OT_sync_outline_camera,
    panels_mapping.ZZZ_UL_mapping,
    panels_main.ZZZ_PT_panel,
    panels_stage.ZZZ_PT_stage,
    panels_stage.ZZZ_PT_motion_60fps,
    panels_mapping.ZZZ_PT_mapping,
    panels_mapping.ZZZ_PT_live_tune,
    panels_main.ZZZ_PT_advanced,
    *appearance.CLASSES,
)


def _hook(handlers, function):
    """以持久方式挂接处理器，且不会重复挂同一个函数。

    Blender 打开文件时会丢掉所有非 persistent 的 load 处理器，所以 0.8.28
    的槽高亮清理钩子在第一次载入后就消失，注销时 remove 还会抛 ValueError。
    统一用 persistent 包装可以同时解决这两个问题。
    """
    function = bpy.app.handlers.persistent(function)
    if function not in handlers:
        handlers.append(function)
    return function


def _unhook(handlers, function):
    """注销前先判存在：处理器可能已被 Blender 或其它调用方移除。"""
    if function in handlers:
        handlers.remove(function)


def _clear_caches_on_load(_unused=None):
    live_tune.clear_deferred()
    state.clear_choice_cache()
    workflow._scan_cache_clear()
    motion_60fps.clear_inspect_cache()
    lighting.clear_cache()
    appearance.clear_cache()
    pmx_surface_detect.clear_cache()
    dependencies.invalidate_image_cache()


def _refresh_fringe_in_main_layer(scene, depsgraph=None):
    if scene is None or not fringe_depth.has_config(scene):
        return
    # 禁止在非主线程（如 GUI 后台渲染线程触发的 render_pre）中调用
    # bpy.context.temp_override 或 bpy.context.evaluated_depsgraph_get：
    # temp_override 会无锁修改全局 bContext->data.py_context，与主线程 WM_main
    # 并发访问时会导致 python313.dll (BPY_context_member_get) 访问冲突闪退。
    if threading.current_thread() is not threading.main_thread():
        if depsgraph is not None:
            fringe_depth.update(scene, depsgraph)
        return
    main_layer = scene.view_layers.get('ViewLayer')
    if main_layer is not None:
        try:
            with bpy.context.temp_override(scene=scene, view_layer=main_layer):
                dg = bpy.context.evaluated_depsgraph_get()
                fringe_depth.update(scene, dg)
            return
        except (AttributeError, RuntimeError):
            pass
    if depsgraph is None:
        try:
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except (AttributeError, RuntimeError):
            depsgraph = None
    fringe_depth.update(scene, depsgraph)


def _refresh_fringe_on_load(_unused=None):
    scene = getattr(bpy.context, 'scene', None)
    _refresh_fringe_in_main_layer(scene, None)


def _refresh_fringe_on_render_pre(scene, depsgraph=None):
    _refresh_fringe_in_main_layer(scene, depsgraph)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.zzz_toon = PointerProperty(type=ZZZ_Settings)
    ui_hooks.register_populate(populate)
    _hook(bpy.app.handlers.load_pre, slot_highlight.clear_on_load)
    _hook(bpy.app.handlers.load_pre, preview_studio.stop_all)
    _hook(bpy.app.handlers.load_pre, fringe_depth.clear)
    _hook(bpy.app.handlers.load_pre, _clear_caches_on_load)
    _hook(bpy.app.handlers.undo_post, motion_60fps.clear_inspect_cache)
    _hook(bpy.app.handlers.redo_post, motion_60fps.clear_inspect_cache)
    _hook(bpy.app.handlers.depsgraph_update_post, fringe_depth.update_preview)
    _hook(bpy.app.handlers.depsgraph_update_post, slot_highlight.mark_dirty)
    _hook(bpy.app.handlers.frame_change_post, fringe_depth.update_preview)
    _hook(bpy.app.handlers.load_post, _refresh_fringe_on_load)
    _hook(bpy.app.handlers.render_pre, _refresh_fringe_on_render_pre)
    _hook(bpy.app.handlers.animation_playback_pre, viewport_preview.playback_begin)
    _hook(bpy.app.handlers.animation_playback_post, viewport_preview.playback_end)
    _hook(bpy.app.handlers.load_post, viewport_preview.reset_playback)
    update_check.schedule_startup_check()


def unregister():
    update_check.reset()
    live_tune.clear_deferred()
    state.clear_choice_cache()
    workflow._scan_cache_clear()
    motion_60fps.clear_inspect_cache()
    lighting.clear_cache()
    appearance.clear_cache()
    pmx_surface_detect.clear_cache()
    dependencies.invalidate_image_cache()
    slot_highlight.clear()
    _unhook(bpy.app.handlers.load_pre, slot_highlight.clear_on_load)
    preview_studio.stop_all()
    _unhook(bpy.app.handlers.load_pre, preview_studio.stop_all)
    _unhook(bpy.app.handlers.load_pre, fringe_depth.clear)
    _unhook(bpy.app.handlers.load_pre, _clear_caches_on_load)
    _unhook(bpy.app.handlers.undo_post, motion_60fps.clear_inspect_cache)
    _unhook(bpy.app.handlers.redo_post, motion_60fps.clear_inspect_cache)
    _unhook(bpy.app.handlers.depsgraph_update_post, fringe_depth.update_preview)
    _unhook(bpy.app.handlers.depsgraph_update_post, slot_highlight.mark_dirty)
    _unhook(bpy.app.handlers.frame_change_post, fringe_depth.update_preview)
    _unhook(bpy.app.handlers.load_post, _refresh_fringe_on_load)
    _unhook(bpy.app.handlers.render_pre, _refresh_fringe_on_render_pre)
    fringe_depth.clear()
    _unhook(bpy.app.handlers.animation_playback_pre, viewport_preview.playback_begin)
    _unhook(bpy.app.handlers.animation_playback_post, viewport_preview.playback_end)
    _unhook(bpy.app.handlers.load_post, viewport_preview.reset_playback)
    ui_hooks.register_populate(None)
    if hasattr(bpy.types.Scene, 'zzz_toon'):
        del bpy.types.Scene.zzz_toon
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
