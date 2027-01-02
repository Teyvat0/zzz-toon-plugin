# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.6 无损性能优化单测：EEVEE 默认去 RT/GI、眼透层自动提速、合成器短路、单槽描边零拷贝。"""
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zzz_mmd_toon.core import constants  # noqa: E402
from zzz_mmd_toon.scene import art_grade, compositor_post, renderer, renderer_rim, renderer_scene  # noqa: E402
from zzz_mmd_toon.shader import backend, backend_npr53, outline_geometry  # noqa: E402


class _FakeCol:
    def __init__(self, name, objects=(), children=(), **props):
        self.name = name
        self.objects = list(objects)
        self.children = list(children)
        self._props = dict(props)

    def get(self, k, default=None):
        return self._props.get(k, default)


class _FakeLC:
    def __init__(self, col, children=(), exclude=False):
        self.collection = col
        self.children = list(children)
        self.exclude = exclude


class _FakeVL:
    def __init__(self, name, children=(), samples=0):
        self.name = name
        self.use = True
        self.use_pass_z = True
        self.samples = samples
        self.layer_collection = _FakeLC(_FakeCol('SceneCollection'), children=children)
        self._props = {}

    def get(self, k, default=None):
        return self._props.get(k, default)

    def __contains__(self, k):
        return k in self._props

    def __getitem__(self, k):
        return self._props[k]

    def __setitem__(self, k, v):
        self._props[k] = v

    def __delitem__(self, k):
        del self._props[k]


class _FakeScene:
    def __init__(self, vls, *, samples=64, optimize=True, owner='own1', rbw=None):
        self.view_layers = types.SimpleNamespace(
            _map={vl.name: vl for vl in vls},
            get=lambda n: self.view_layers._map.get(n),
            __iter__=lambda s: iter(vls),
        )
        # 兼容 for vl in scene.view_layers
        self.view_layers = _FakeVLList(vls)
        self.eevee = types.SimpleNamespace(taa_render_samples=samples)
        self.zzz_toon = types.SimpleNamespace(eye_layer_optimize=optimize)
        self.rigidbody_world = rbw
        self._props = {'zzz_owner': owner}

    def get(self, k, default=None):
        return self._props.get(k, default)

    def __contains__(self, k):
        return k in self._props

    def __getitem__(self, k):
        return self._props[k]

    def __setitem__(self, k, v):
        self._props[k] = v

    def __delitem__(self, k):
        del self._props[k]


class _FakeVLList:
    def __init__(self, vls):
        self._map = {vl.name: vl for vl in vls}
        self._list = list(vls)

    def get(self, name):
        return self._map.get(name)

    def __iter__(self):
        return iter(self._list)


class _FakeObj:
    def __init__(self, name, **props):
        self.name = name
        self._props = dict(props)

    def get(self, k, default=None):
        return self._props.get(k, default)

    def as_pointer(self):
        return id(self)


class TestPerfOptimizations(unittest.TestCase):
    def test_eevee_defaults_disable_rt_gi_and_set_gpu_compositor(self):
        scene = types.SimpleNamespace(
            eevee=types.SimpleNamespace(
                use_raytracing=True,
                use_fast_gi=True,
                use_shadows=False,
                use_volume_custom_range=False,
                use_taa_reprojection=False,
                shadow_ray_count=4,
                shadow_step_count=16,
                use_shadow_jitter_viewport=True,
            ),
            render=types.SimpleNamespace(compositor_device='CPU'),
        )
        backend.configure_eevee(scene, init_defaults=True)
        self.assertFalse(scene.eevee.use_raytracing)
        self.assertFalse(scene.eevee.use_fast_gi)
        self.assertTrue(scene.eevee.use_shadows)
        self.assertTrue(scene.eevee.use_taa_reprojection)
        self.assertEqual(scene.eevee.shadow_ray_count, 1)
        self.assertEqual(scene.eevee.shadow_step_count, 8)
        self.assertFalse(scene.eevee.use_shadow_jitter_viewport)

        # 显式传入 enable_raytracing=True 可按需开启
        backend_npr53.NPR53Backend.configure_eevee(scene, init_defaults=True, enable_raytracing=True)
        self.assertTrue(scene.eevee.use_raytracing)
        self.assertTrue(scene.eevee.use_fast_gi)

        # fast_mode 仍保持关闭 RT/GI 且降阴影步数
        backend.configure_eevee(scene, fast_mode=True, enable_raytracing=True)
        self.assertFalse(scene.eevee.use_raytracing)
        self.assertFalse(scene.eevee.use_fast_gi)
        self.assertEqual(scene.eevee.shadow_step_count, 6)

    def test_eye_layer_auto_excludes_external_and_bullet_and_restores_cleanly(self):
        char_col = _FakeCol('ZZZ_角色_own1', objects=[_FakeObj('CharMesh', zzz_owner='own1')],
                            children=[
                                _FakeCol('ZZZ_MMD物理_own1', zzz_owner='own1', zzz_collection_role='physics'),
                                _FakeCol('ZZZ_MME重复叠层_保留关闭_own1', zzz_owner='own1', zzz_collection_role='archive'),
                            ],
                            zzz_owner='own1', zzz_collection_role='member')
        bullet_col = _FakeCol('ZZZ_Bullet刚体_own1')
        ext_room = _FakeCol('模型', objects=[_FakeObj('Wall')])
        ext_locked = _FakeCol('灯光', objects=[_FakeObj('Lamp')])
        lc_char = _FakeLC(char_col, children=[_FakeLC(c) for c in char_col.children])
        lc_bullet = _FakeLC(bullet_col)
        lc_room = _FakeLC(ext_room)
        lc_locked = _FakeLC(ext_locked)
        eye_vl = _FakeVL('Eye', children=[lc_char, lc_bullet, lc_room, lc_locked], samples=0)
        scene = _FakeScene([eye_vl], samples=64, optimize=True)
        scene['zzz_eye_excluded_cols'] = json.dumps({'Eye': ['灯光']})

        with patch.object(renderer, 'bpy', types.SimpleNamespace(data=types.SimpleNamespace(node_groups=()))), \
             patch.object(renderer, 'sync_eye_layer_sleep', lambda s: {'paused': [], 'resumed': []}):
            renderer.sync_eye_layer(scene)

        self.assertTrue(lc_bullet.exclude)
        self.assertTrue(lc_room.exclude)
        self.assertTrue(lc_locked.exclude)
        self.assertTrue(all(c.exclude for c in lc_char.children))
        self.assertFalse(lc_char.exclude)
        self.assertEqual(eye_vl.samples, constants.EYE_LAYER_MAX_SAMPLES)
        self.assertEqual(eye_vl.get(constants.MANAGED_EYE_SAMPLES_PROP), constants.EYE_LAYER_MAX_SAMPLES)

        # 关闭眼透层自动提速：仅恢复自动排除且未被手动排除锁定的集合与受管采样
        scene.zzz_toon.eye_layer_optimize = False
        with patch.object(renderer, 'bpy', types.SimpleNamespace(data=types.SimpleNamespace(node_groups=()))), \
             patch.object(renderer, 'sync_eye_layer_sleep', lambda s: {'paused': [], 'resumed': []}):
            renderer.sync_eye_layer(scene)

        self.assertFalse(lc_room.exclude)
        self.assertTrue(lc_locked.exclude)
        self.assertTrue(lc_bullet.exclude)
        self.assertEqual(eye_vl.samples, 0)
        self.assertIsNone(eye_vl.get(constants.MANAGED_EYE_SAMPLES_PROP))

    def test_eye_layer_samples_do_not_override_user_custom_value(self):
        eye_vl = _FakeVL('Eye', samples=24)
        scene = _FakeScene([eye_vl], samples=64, optimize=True)
        changed = renderer.sync_eye_layer_samples(scene)
        self.assertEqual(changed, 0)
        self.assertEqual(eye_vl.samples, 24)
        self.assertIsNone(eye_vl.get(constants.MANAGED_EYE_SAMPLES_PROP))

    def test_compositor_versions_bumped_and_switch_helper_fallback(self):
        self.assertEqual(compositor_post.VERSION, '11')
        self.assertEqual(art_grade.VERSION, '3')
        self.assertEqual(renderer_rim.EYE_VERSION, '6')
        self.assertEqual(renderer_rim.VERSION, '5')
        self.assertTrue(callable(compositor_post.switch_color_node))

    def test_outline_single_slot_zero_copy_source_contract(self):
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'outline_geometry.py').read_text(encoding='utf-8')
        self.assertIn('is_single_slot', src)
        self.assertIn('shell_geo = original', src)


if __name__ == '__main__':
    unittest.main()
