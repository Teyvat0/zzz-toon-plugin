# SPDX-License-Identifier: GPL-3.0-or-later
"""回归测试：防止渲染工作线程与后台线程违规触碰 Blender 全局上下文导致闪退。"""
from __future__ import annotations

import contextlib
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.__path__ = []
    bpy_stub.types = types.SimpleNamespace(
        NodeSocket=type('NodeSocket', (), {}),
        Operator=type('Operator', (), {}),
        Panel=type('Panel', (), {}),
        PropertyGroup=type('PropertyGroup', (), {}),
        AddonPreferences=type('AddonPreferences', (), {}),
        UIList=type('UIList', (), {}),
        Object=type('Object', (), {}),
        Scene=type('Scene', (), {}),
        Material=type('Material', (), {}),
        Image=type('Image', (), {}),
    )
    props_mod = types.ModuleType('bpy.props')
    for _pname in (
        'PointerProperty', 'BoolProperty', 'IntProperty', 'FloatProperty',
        'StringProperty', 'EnumProperty', 'FloatVectorProperty', 'CollectionProperty',
    ):
        setattr(props_mod, _pname, lambda **_k: None)
    bpy_stub.props = props_mod
    bpy_stub.app = types.SimpleNamespace(
        handlers=types.SimpleNamespace(persistent=lambda fn: fn),
        background=True,
        online_access=True,
    )
    sys.modules['bpy'] = bpy_stub
    sys.modules['bpy.props'] = props_mod
for _mod in ('bmesh', 'mathutils', 'bpy_extras', 'bpy_extras.object_utils'):
    if _mod not in sys.modules:
        m = types.ModuleType(_mod)
        if _mod == 'mathutils':
            m.Matrix = object
            m.Vector = object
            m.Quaternion = object
        elif _mod == 'bpy_extras.object_utils':
            m.world_to_camera_view = lambda *a, **k: None
        sys.modules[_mod] = m


class _FakeScene(dict):
    def __init__(self, view_layers=None):
        super().__init__()
        self.view_layers = view_layers or {}


class TestRenderThreadSafety(unittest.TestCase):
    def test_fringe_has_config_and_view_layer_guard(self):
        from zzz_mmd_toon.shader import fringe_depth

        empty = _FakeScene({'ViewLayer': object(), 'Eye': object()})
        self.assertFalse(fringe_depth.has_config(empty))
        self.assertFalse(fringe_depth.has_config(None))

        configured = _FakeScene({'ViewLayer': object(), 'Eye': object()})
        configured[fringe_depth.CONFIG] = '{"image": "x"}'
        self.assertTrue(fringe_depth.has_config(configured))

        called = []
        with patch.object(fringe_depth, '_update_one', side_effect=lambda sc, dg, **kw: called.append(dg)):
            eye_dg = types.SimpleNamespace(view_layer=types.SimpleNamespace(name='Eye'))
            main_dg = types.SimpleNamespace(view_layer=types.SimpleNamespace(name='ViewLayer'))
            # 副视图层 Eye 必须跳过，避免覆盖主视图层光栅深度
            fringe_depth.update(configured, eye_dg)
            self.assertEqual(called, [])
            # 主视图层 ViewLayer 正常更新
            fringe_depth.update(configured, main_dg)
            self.assertEqual(called, [main_dg])

    def test_render_pre_never_calls_temp_override_off_main_thread_or_without_config(self):
        import bpy
        from zzz_mmd_toon.shader import fringe_depth
        from zzz_mmd_toon import ui as zzz_ui

        events = []

        @contextlib.contextmanager
        def fake_override(**kwargs):
            events.append(('temp_override', kwargs))
            yield

        def fake_eval_dg():
            events.append(('eval_dg', None))
            return 'EVAL_DG'

        orig_ctx = getattr(bpy, 'context', None)
        bpy.context = types.SimpleNamespace(
            temp_override=fake_override,
            evaluated_depsgraph_get=fake_eval_dg,
        )
        try:
            # 1) 未配置光栅刘海的场景：即使在主线程也不得调用 temp_override 或 eval_dg
            empty = _FakeScene({'ViewLayer': object()})
            with patch.object(fringe_depth, 'update', side_effect=lambda s, d: events.append(('update', d))):
                zzz_ui._refresh_fringe_in_main_layer(empty, None)
            self.assertEqual(events, [])

            # 2) 已配置光栅刘海的场景在后台渲染线程：严禁调用 temp_override 或 eval_dg
            configured = _FakeScene({'ViewLayer': object()})
            configured[fringe_depth.CONFIG] = '{"image": "x"}'
            worker_exc = []

            def worker():
                try:
                    with patch.object(fringe_depth, 'update', side_effect=lambda s, d: events.append(('worker_update', d))):
                        zzz_ui._refresh_fringe_in_main_layer(configured, None)
                        zzz_ui._refresh_fringe_in_main_layer(configured, 'PASSED_DG')
                except BaseException as exc:
                    worker_exc.append(exc)

            t = threading.Thread(target=worker)
            t.start()
            t.join(2.0)
            self.assertEqual(worker_exc, [])
            self.assertEqual(events, [('worker_update', 'PASSED_DG')])

            # 3) 主线程（如 load_post）+ 有配置：仍正常切到 ViewLayer 更新
            events.clear()
            with patch.object(fringe_depth, 'update', side_effect=lambda s, d: events.append(('main_update', d))):
                zzz_ui._refresh_fringe_in_main_layer(configured, None)
            self.assertEqual([e[0] for e in events], ['temp_override', 'eval_dg', 'main_update'])
            self.assertEqual(events[2], ('main_update', 'EVAL_DG'))
        finally:
            if orig_ctx is None:
                if hasattr(bpy, 'context'):
                    delattr(bpy, 'context')
            else:
                bpy.context = orig_ctx

    def test_update_check_worker_never_registers_timer_off_main_thread(self):
        from zzz_mmd_toon.core import update_check

        src = (ROOT / 'zzz_mmd_toon' / 'core' / 'update_check.py').read_text(encoding='utf-8')
        worker_src = src[src.index('def _worker():'):src.index('_schedule_poll_redraw(gen)')]
        self.assertNotIn('bpy.app.timers', worker_src)
        self.assertNotIn('import bpy', worker_src)


if __name__ == '__main__':
    unittest.main()
