# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.7 多人角色不互投阴影与轻眼透（零 ViewLayer 肤色析出）单测。"""
import ast
import unittest
from pathlib import Path

from zzz_mmd_toon.core import characters, constants

ROOT = Path(__file__).resolve().parents[2]


class TestV097ShadowIsoAndVeil(unittest.TestCase):
    def test_version_bumped_to_097(self):
        self.assertIn('0.9.7', characters._RUN_VERSIONS)
        init_src = (ROOT / 'zzz_mmd_toon' / '__init__.py').read_text(encoding='utf-8')
        self.assertIn("'version': (0, 9, 7)", init_src)
        manifest = (ROOT / 'zzz_mmd_toon' / 'blender_manifest.toml').read_text(encoding='utf-8')
        self.assertIn('version = "0.9.7"', manifest)

    def test_character_shadow_isolation_api_and_custom_ll_guard(self):
        src = (ROOT / 'zzz_mmd_toon' / 'scene' / 'lighting.py').read_text(encoding='utf-8')
        self.assertIn('def sync_character_shadow_isolation(', src)
        self.assertIn('def character_shadow_isolation_status(', src)
        self.assertIn('skipped_custom_ll', src)
        self.assertIn('char_env_projector', src)
        self.assertIn('blocker_collection', src)
        ast.parse(src)

    def test_hair_veil_module_contracts(self):
        self.assertEqual(constants.LIGHT_VEIL_NODE, 'ZZZ_LightVeil')
        src = (ROOT / 'zzz_mmd_toon' / 'shader' / 'hair_veil.py').read_text(encoding='utf-8')
        self.assertIn('def apply_light_veil(', src)
        self.assertIn('def set_light_veil_strength(', src)
        self.assertIn('zzz_veil_prev_state', src)
        self.assertIn('transparency_overlap=False', src)
        self.assertNotIn("'ShaderNodeShaderToRGB'", src)  # 严禁依赖 ShaderToRGB 节点导致覆盖率异常
        ast.parse(src)

    def test_eye_through_mode_ui_options(self):
        src = (ROOT / 'zzz_mmd_toon' / 'ui' / 'state.py').read_text(encoding='utf-8')
        for token in ('HIGH_PRECISION', 'LIGHTWEIGHT', 'OFF', 'prevent_inter_char_shadow', 'carry_slot_tweaks'):
            self.assertIn(token, src)


if __name__ == '__main__':
    unittest.main()
