# SPDX-License-Identifier: GPL-3.0-or-later
"""全仓代码审计 P0/P1 修复回归测试。"""
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0')
    _bpy.types = types.SimpleNamespace()
    sys.modules['bpy'] = _bpy

from zzz_mmd_toon.mapping import user_mapping
from zzz_mmd_toon.scene import compositor_post, light_rig
from zzz_mmd_toon.shader.backend_npr53 import NPR53Backend


class AuditP0P1RegressionTests(unittest.TestCase):
    def test_apply_surface_render_state_roundtrips_blended(self):
        mat = types.SimpleNamespace(surface_render_method='BLENDED', use_backface_culling=False, use_transparency_overlap=True)
        prev = NPR53Backend.get_surface_blend_mode(mat)
        self.assertEqual(prev, 'BLENDED')
        applied = NPR53Backend.apply_surface_render_state(mat, prev, False, transparency_overlap=False)
        self.assertEqual(applied, 'BLENDED')
        self.assertEqual(mat.surface_render_method, 'BLENDED')
        self.assertFalse(mat.use_transparency_overlap)

    def test_user_choose_preserves_source_texture_for_additive_overlay(self):
        row = {
            'slot': 5,
            'name': '髮+',
            'choices': [{'stem': 'MAT_Hair_UI', 'texture_overrides': {}}],
        }
        user_mapping.choose(row, 'MAT_Hair_UI')
        self.assertTrue(row['preserve_source_texture'])

        plain = {
            'slot': 6,
            'name': '体',
            'choices': [{'stem': 'MAT_Body_UI', 'texture_overrides': {}}],
        }
        user_mapping.choose(plain, 'MAT_Body_UI')
        self.assertFalse(plain['preserve_source_texture'])

    def test_sync_shadow_sun_target_swaps_diffuse_factor_cleanly(self):
        class _FakeObj(dict):
            def __init__(self, obj_type, role=None, diffuse=1.0):
                super().__init__()
                self.type = obj_type
                if role:
                    self['zzz_stage_role'] = role
                self.rotation_euler = (0.1, 0.2, 0.3)
                self.data = types.SimpleNamespace(diffuse_factor=diffuse)
                self._cons = {}
                self.constraints = types.SimpleNamespace(
                    get=lambda k: self._cons.get(k),
                    new=lambda t: self._new_con(),
                )

            def _new_con(self):
                c = types.SimpleNamespace(name='', target=None)
                self._cons['ZZZ_FollowMainSun'] = c
                return c

        old_sun = _FakeObj('LIGHT', diffuse=0.0)
        old_sun['zzz_prev_diffuse_factor'] = 0.85
        new_sun = _FakeObj('LIGHT', diffuse=1.0)
        shadow_sun = _FakeObj('LIGHT', role='shadow_sun')
        scene = types.SimpleNamespace(objects=[old_sun, new_sun, shadow_sun])

        light_rig.sync_shadow_sun_target(scene, new_sun, previous_sun=old_sun)
        self.assertAlmostEqual(old_sun.data.diffuse_factor, 0.85)
        self.assertNotIn('zzz_prev_diffuse_factor', old_sun)
        self.assertAlmostEqual(new_sun.data.diffuse_factor, 0.0)
        self.assertAlmostEqual(new_sun['zzz_prev_diffuse_factor'], 1.0)

    def test_read_dds_rgba_swaps_bgra_bitmasks(self):
        # 构造最小 1024x32 32-bit BGRA DDS（dwRBitMask=0x00FF0000, dwBBitMask=0x000000FF）
        header = bytearray(128)
        header[0:4] = b'DDS '
        struct.pack_into('<4I', header, 4, 124, 0, 32, 1024)
        struct.pack_into('<I4sI', header, 80, 0x40, b'\x00\x00\x00\x00', 32)
        struct.pack_into('<4I', header, 92, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
        # B=10, G=20, R=200, A=255
        pixels = bytes([10, 20, 200, 255]) * (1024 * 32)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'bgra.dds'
            p.write_bytes(bytes(header) + pixels)
            arr = compositor_post.read_dds_rgba(p)
            self.assertEqual(arr.shape, (32, 1024, 4))
            self.assertAlmostEqual(float(arr[0, 0, 0]), 200.0 / 255.0, places=4)
            self.assertAlmostEqual(float(arr[0, 0, 1]), 20.0 / 255.0, places=4)
            self.assertAlmostEqual(float(arr[0, 0, 2]), 10.0 / 255.0, places=4)

    def test_source_contracts_for_p0_p1_fixes(self):
        ts_src = (ROOT / 'zzz_mmd_toon/shader/toon_surface.py').read_text(encoding='utf-8')
        self.assertIn("for sock_name, val in (('Metal', 0.85), ('Spec Mask', 0.85), ('Spec Soft', 0.06)):", ts_src)

        wf_src = ((ROOT / 'zzz_mmd_toon/workflow.py').read_text(encoding='utf-8')
                  + '\n' + (ROOT / 'zzz_mmd_toon/workflow_helpers.py').read_text(encoding='utf-8'))
        self.assertIn('chrome_hsv=None, show_unproven_overlays=None', wf_src)
        self.assertIn('_chrome_hsv(context)', wf_src)
        self.assertIn("camera=keep['Camera']", wf_src)

        pm_src = (ROOT / 'zzz_mmd_toon/ui/panels_mapping.py').read_text(encoding='utf-8')
        self.assertIn("('body', 'hair', 'wing', 'stocking', 'weapon', 'fx')", pm_src)
        self.assertIn("ob.get('zzz_source_slot', ob.get('zzz_slot', -1))", pm_src)

        og_src = (ROOT / 'zzz_mmd_toon/shader/outline_geometry.py').read_text(encoding='utf-8')
        self.assertIn('def attach(ob, slot_specs, light_group, owner, camera=None, *, scene=None):', og_src)

        ns_src = (ROOT / 'zzz_mmd_toon/mmd/native_split.py').read_text(encoding='utf-8')
        self.assertIn("if name == 'custom_normal' and typ == 'INT16_2D'", ns_src)


if __name__ == '__main__':
    unittest.main()
