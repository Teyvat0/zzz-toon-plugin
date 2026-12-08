# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.5.0 纯 PMX 免资源分类、SDF 数学生成与双模式不退化单元测试。"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

if 'bpy' not in sys.modules:
    bpy_stub = types.ModuleType('bpy')
    bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = bpy_stub

from zzz_mmd_toon.mapping import auto_mapping, pmx_classify  # noqa: E402
from zzz_mmd_toon.shader import pmx_materials  # noqa: E402


def _fake_mat(name_j, *, name_e='', alpha=1.0, edge=True, sphere_type='0',
              base_tex='', sphere_tex='', toon_tex='', alpha_vals=None):
    nodes = {}
    if base_tex or alpha_vals is not None:
        if alpha_vals is None:
            px = [0.5, 0.5, 0.5, 1.0] * 16
        else:
            px = []
            for a in alpha_vals:
                px.extend([0.5, 0.5, 0.5, float(a)])
        img = types.SimpleNamespace(
            filepath=base_tex or 'tex.png',
            name=Path(base_tex or 'tex.png').name,
            size=(len(px) // 4, 1),
            channels=4,
            pixels=px,
            source='FILE',
            animation_data=None,
            as_pointer=lambda: id(px),
        )
        nodes['mmd_base_tex'] = types.SimpleNamespace(image=img)
    if sphere_tex:
        nodes['mmd_sphere_tex'] = types.SimpleNamespace(
            image=types.SimpleNamespace(filepath=sphere_tex, name=Path(sphere_tex).name, size=(32, 32)),
        )
    if toon_tex:
        nodes['mmd_toon_tex'] = types.SimpleNamespace(
            image=types.SimpleNamespace(filepath=toon_tex, name=Path(toon_tex).name, size=(16, 16)),
        )
    mmd_mat = types.SimpleNamespace(
        name_j=name_j,
        name_e=name_e,
        alpha=alpha,
        enabled_toon_edge=edge,
        is_double_sided=True,
        sphere_texture_type=sphere_type,
    )
    mat = types.SimpleNamespace(
        name=name_j,
        mmd_material=mmd_mat,
        node_tree=types.SimpleNamespace(nodes=nodes),
    )
    mat.as_pointer = lambda: id(mat)
    return mat


class PmxClassifyTests(unittest.TestCase):
    def test_zzz_slots_and_plus_overlay(self):
        mats = [
            _fake_mat('颜', edge=True, base_tex='tex/颜.png'),
            _fake_mat('肌-脖', edge=True, base_tex='tex/体.png'),
            _fake_mat('衣', edge=True, base_tex='tex/体.png'),
            _fake_mat('发', edge=True, base_tex='tex/发.png'),
            _fake_mat('目光', edge=False, base_tex='tex/颜.png'),
            _fake_mat('目下', edge=False, base_tex='tex/颜.png'),
            _fake_mat('肌+', edge=False, sphere_type='2', base_tex='tex/肌.png', alpha_vals=[0.0, 0.25]),
            _fake_mat('发+', edge=False, sphere_type='2', base_tex='tex/发+.png', alpha_vals=[0.0, 0.35]),
        ]
        arm = types.SimpleNamespace(data=types.SimpleNamespace(bones=[1, 2]))
        plan = auto_mapping.plan(mats, [], arm, '', mode='PMX_STYLIZED')
        self.assertEqual(plan['mode'], 'PMX_STYLIZED')
        self.assertEqual(plan['errors'], [])
        roles = [r['role'] for r in plan['rows']]
        presets = [r['pmx_preset'] for r in plan['rows']]
        self.assertEqual(roles, ['face', 'body', 'body', 'hair', 'eye_highlight', 'face_decal', 'body', 'hair'])
        self.assertEqual(presets[:4], ['skin', 'skin', 'cloth', 'hair'])
        self.assertTrue(plan['rows'][6]['transparent_auto'])
        self.assertEqual(plan['rows'][6]['outline'], 0.0)
        self.assertEqual(plan['rows'][7]['outline'], 0.0)

    def test_cross_game_genshin_hsr_wuwa_and_tda(self):
        # 原神
        self.assertEqual(pmx_classify.classify_slot_name('面'), 'face')
        self.assertEqual(pmx_classify.classify_slot_name('目星', enabled_edge=False), 'eye_highlight')
        self.assertEqual(pmx_classify.infer_preset('神之眼AL', role='body'), 'emissive')
        self.assertEqual(pmx_classify.infer_preset('外套', role='body'), 'cloth')  # 确保 Metal/Material 不误命中 AL
        self.assertEqual(pmx_classify.infer_preset('Material', role='body'), 'cloth')
        # 崩坏：星穹铁道
        self.assertEqual(pmx_classify.classify_slot_name('表情', enabled_edge=False), 'face_decal')
        self.assertEqual(pmx_classify.infer_preset('外套铁', role='body', sphere_tex_name='mc1.png'), 'metal')
        self.assertEqual(pmx_classify.infer_preset('锁链', role='body'), 'metal')
        self.assertEqual(pmx_classify.infer_preset('长筒袜', role='body'), 'stocking')
        self.assertEqual(pmx_classify.classify_slot_name('黑丝'), 'stocking')
        self.assertEqual(pmx_classify.classify_slot_name('武器剑'), 'weapon')
        self.assertEqual(pmx_classify.infer_preset('武器剑', role='weapon'), 'weapon')
        self.assertEqual(pmx_classify.classify_slot_name('粒子特效FX', enabled_edge=False), 'fx')
        self.assertEqual(pmx_classify.infer_preset('粒子特效FX', role='fx'), 'fx')
        # 鸣潮 UE + 拼音
        self.assertEqual(pmx_classify.classify_slot_name('MI_Bangs'), 'hair')
        self.assertEqual(pmx_classify.classify_slot_name('mei', base_tex_name='T_YangyangFace_D.png', enabled_edge=False), 'eyebrow')
        self.assertEqual(pmx_classify.classify_slot_name('jie', base_tex_name='T_YangyangFace_D.png', enabled_edge=False), 'eyebrow')
        self.assertEqual(pmx_classify.classify_slot_name('kou', base_tex_name='T_YangyangFace_D.png', enabled_edge=False), 'mouth')
        self.assertEqual(pmx_classify.classify_slot_name('she', base_tex_name='T_YangyangFace_D.png', enabled_edge=False), 'mouth')
        self.assertEqual(pmx_classify.classify_slot_name('bai', base_tex_name='T_YangyangEye_D2.png', enabled_edge=False), 'eye')
        self.assertEqual(pmx_classify.classify_slot_name('hi', base_tex_name='高光 公用.png', enabled_edge=False), 'eye_highlight')
        self.assertEqual(pmx_classify.classify_slot_name('nose', base_tex_name='Face_D.png', enabled_edge=False), 'face_decal')
        # TDA / Vocaloid 无意义槽名回退到贴图提示
        self.assertEqual(pmx_classify.classify_slot_name('cheek', enabled_edge=False), 'face_decal')
        self.assertEqual(pmx_classify.classify_slot_name('hairshadow', enabled_edge=False), 'face_decal')
        self.assertEqual(pmx_classify.classify_slot_name('新規材質2', toon_tex_name='toon_hair.bmp'), 'hair')
        self.assertEqual(pmx_classify.infer_preset('新規材質1', toon_tex_name='toon_skin.bmp', role='body'), 'skin')

    def test_dual_face_slot_demotion(self):
        mats = [
            _fake_mat('MI_Face', edge=False, base_tex='Face_D.png'),
            _fake_mat('face', edge=True, base_tex='Face_D.png'),
        ]
        arm = types.SimpleNamespace(data=types.SimpleNamespace(bones=[1]))
        plan = pmx_classify.plan_pmx(mats, [], arm)
        self.assertEqual([r['role'] for r in plan['rows']], ['face_decal', 'face'])

    def test_game_json_mode_strict_no_fallback(self):
        arm = types.SimpleNamespace(data=types.SimpleNamespace(bones=[1]))
        res = auto_mapping.plan([_fake_mat('颜')], [], arm, '', mode='GAME_JSON')
        self.assertTrue(res['errors'])
        self.assertEqual(res['rows'], [])


class PmxProceduralGeneratorsTests(unittest.TestCase):
    def test_generate_face_sdf_rgba_polarity_and_bounds(self):
        arr = pmx_materials.generate_face_sdf_rgba(
            {'mid_u': 0.5, 'nose_v': 0.30, 'u_min': 0.02, 'u_max': 0.98, 'v_min': 0.01, 'v_max': 0.70},
            size=128,
        )
        self.assertEqual(arr.shape, (128, 128, 4))
        self.assertEqual(arr.dtype, np.float32)
        self.assertTrue(np.isfinite(arr).all())
        self.assertTrue((arr >= 0.0).all() and (arr <= 1.0).all())
        # 与 Female_Face_Lightmap 同极性：右半 (U > mid_u) R 均值 > 左半
        self.assertGreater(float(arr[:, 64:, 0].mean()), float(arr[:, :64, 0].mean()) + 0.35)
        # 鼻侧 G 通道在 nose_v 附近存在有效锐化峰，远离额顶较低
        nose_row = int(0.30 * 127)
        top_row = int(0.95 * 127)
        self.assertGreater(float(arr[nose_row, 60:68, 1].max()), 0.3)
        self.assertLess(float(arr[top_row, :, 1].max()), 0.1)

    def test_studio_matcap_rgba_properties(self):
        arr = pmx_materials.studio_matcap_rgba(size=64)
        self.assertEqual(arr.shape, (64, 64, 4))
        self.assertEqual(arr.dtype, np.float32)
        self.assertTrue(np.isfinite(arr).all())
        self.assertTrue((arr >= 0.0).all() and (arr <= 1.0).all())
        self.assertTrue(np.allclose(arr[..., 3], 1.0))


if __name__ == '__main__':
    unittest.main()
