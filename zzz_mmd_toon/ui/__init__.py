# SPDX-License-Identifier: GPL-3.0-or-later
"""UI 子包聚合入口：统一注册 Blender 类并挂接 workflow 回调。"""
import bpy
from bpy.props import PointerProperty
from ..core import ui_hooks
from ..core.ui_hooks import _POPULATING
from . import operators_main, operators_stage, panels_main, panels_mapping, panels_stage, state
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
    operators_main.ZZZ_OT_run,
    operators_main.ZZZ_OT_choice,
    operators_main.ZZZ_OT_restore,
    operators_main.ZZZ_OT_load_lut,
    operators_main.ZZZ_OT_toggle_viewport_compositor,
    operators_main.ZZZ_OT_transfer_ref_fbx,
    operators_stage.ZZZ_OT_apply_stage,
    operators_stage.ZZZ_OT_clear_stage,
    operators_stage.ZZZ_OT_apply_framing,
    operators_stage.ZZZ_OT_apply_light_preset,
    operators_stage.ZZZ_OT_apply_render_preset,
    operators_stage.ZZZ_OT_scale_60fps,
    operators_stage.ZZZ_OT_restore_30fps,
    panels_mapping.ZZZ_UL_mapping,
    panels_main.ZZZ_PT_panel,
    panels_stage.ZZZ_PT_stage,
    panels_stage.ZZZ_PT_motion_60fps,
    panels_mapping.ZZZ_PT_mapping,
    panels_mapping.ZZZ_PT_live_tune,
    panels_main.ZZZ_PT_advanced,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.zzz_toon = PointerProperty(type=ZZZ_Settings)
    ui_hooks.register_populate(populate)


def unregister():
    ui_hooks.register_populate(None)
    if hasattr(bpy.types.Scene, 'zzz_toon'):
        del bpy.types.Scene.zzz_toon
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
