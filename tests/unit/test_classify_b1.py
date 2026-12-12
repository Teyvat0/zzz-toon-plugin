# SPDX-License-Identifier: GPL-3.0-or-later
"""B1/B2：材质名分类不能被复合词里的单字/英文子串误导，且游戏路径与 PMX 路径结论一致。"""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if 'zzz_mmd_toon' not in sys.modules:
    _pkg = types.ModuleType('zzz_mmd_toon')
    _pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = _pkg
if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0')
    _bpy.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.mapping import auto_mapping, pmx_classify  # noqa: E402

# 名字里含角色关键字，但并不是该部位：期望 role 取自 PMX 分类器的结论
FALSE_POSITIVES = {
    '袖口': 'body', '领口': 'body', '齿轮': 'body', '项目': 'body', '口袋': 'body',
    '眼镜': 'body', '眼镜片': 'body', '面具': 'body', '面料': 'body',
    'brown_coat': 'body', 'flash': 'body', 'chair': 'body', 'surface': 'body',
    'interface': 'body', 'MI_Surface': 'body',
}
# 必须保持原有结论的真实部位名
TRUE_POSITIVES = {
    '口': 'mouth', '舌': 'mouth', '歯': 'mouth', 'Mouth': 'mouth', 'Teeth': 'mouth',
    '目': 'eye', '眼': 'eye', '瞳': 'eye', 'Eye': 'eye', 'EyeWhite': 'eye',
    '眉': 'eyebrow', '睫毛': 'eyebrow', 'Brow': 'eyebrow', 'Eyebrow': 'eyebrow',
    'Eyelash': 'eyebrow', 'Brow_L': 'eyebrow', 'Decal': 'eyebrow', '口线': 'eyebrow',
    'Hair': 'hair', '前髪': 'hair', '髮': 'hair', 'Bangs': 'hair',
    '脸': 'face', '顔': 'face', 'Face': 'face', '面': 'face',
    '发带': 'body', 'Hairband': 'body', '发光': 'body',
    '丝袜': 'stocking', 'Socks': 'stocking',
}


class ClassifierFalsePositiveTests(unittest.TestCase):
    def test_head_accessories_and_lips(self):
        for role, names in {
            'body': ('发卡', '发夹+', '髮夾', '髪留め', 'hairclip', 'Hair_Clip.001',
                     'Eye_Frame', '眼鏡', '镜片', 'slip', 'clip', '唇膏', '帽嘴'),
            'face_decal': ('唇', '嘴唇', '上唇', 'Lip', 'Lips', 'MI_Lip_01', '唇彩'),
            'mouth': ('嘴', '嘴巴', '口舌', 'Teeth'),
            'hair': ('前发', '后发', 'Hair', 'Bangs'),
        }.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(pmx_classify.classify_slot_name(name), role)
                    self.assertEqual(auto_mapping.classify_name(name), role)

    def test_accessory_precedes_generic_hair_hint(self):
        self.assertEqual(pmx_classify.classify_slot_name('发夹', 'Hair', base_tex_name='Hair_D.png'), 'body')
        self.assertEqual(pmx_classify.classify_slot_name('眼镜框', 'Eye'), 'body')

    def test_compound_words_are_not_misclassified(self):
        for name, role in FALSE_POSITIVES.items():
            with self.subTest(name=name):
                self.assertEqual(pmx_classify.classify_slot_name(name), role)
                self.assertEqual(auto_mapping.classify_name(name), role)

    def test_true_part_names_keep_their_role(self):
        for name, role in TRUE_POSITIVES.items():
            with self.subTest(name=name):
                self.assertEqual(pmx_classify.classify_slot_name(name), role)

    def test_game_and_pmx_paths_agree(self):
        # 游戏路径只把 PMX 专用的 face_decal 并入 face，其余结论逐项相同
        for name in list(FALSE_POSITIVES) + list(TRUE_POSITIVES) + ['表情', 'Particle_FX_Glow', 'MAT_Weapon_Sword']:
            with self.subTest(name=name):
                pmx = pmx_classify.classify_slot_name(name)
                expected = 'face' if pmx == 'face_decal' else pmx
                self.assertEqual(auto_mapping.classify_name(name), expected)

    def test_real_model_names_found_by_scanning_56_pmx_files(self):
        # 扫描 56 个角色 PMX 后，新旧分类器唯一不同的真实名字（游戏路径旧版漏判）
        cases = {'刘海': 'hair', 'MAT_Claret_FX.003': 'fx', 'MAT_Claret_FX2.003': 'fx',
                 '目星': 'eye_highlight', '目下': 'face', '眼角痣': 'eyebrow', '痣': 'eyebrow',
                 '面纱': 'body'}
        for name, role in cases.items():
            with self.subTest(name=name):
                self.assertEqual(auto_mapping.classify_name(name), role)

    def test_glow_hair_name_is_not_hair(self):
        self.assertNotEqual(auto_mapping.classify_name('发光'), 'hair')
        self.assertNotEqual(auto_mapping.classify_name('衣服发光'), 'hair')


if __name__ == '__main__':
    unittest.main()
