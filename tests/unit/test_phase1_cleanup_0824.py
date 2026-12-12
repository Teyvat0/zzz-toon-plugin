"""第一批遗留缺陷清零与边界加固单元测试。"""
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if 'bpy' not in sys.modules:
    _bpy = types.ModuleType('bpy')
    _bpy.app = types.SimpleNamespace(version=(5, 3, 0), version_string='5.3.0')
    _bpy.types = types.SimpleNamespace()
    sys.modules['bpy'] = _bpy
_bpy_mod = sys.modules['bpy']
if not hasattr(_bpy_mod, 'types'):
    _bpy_mod.types = types.SimpleNamespace()
for _cls_name in ('Operator', 'Panel', 'UIList', 'PropertyGroup', 'AddonPreferences', 'Object'):
    if not hasattr(_bpy_mod.types, _cls_name):
        setattr(_bpy_mod.types, _cls_name, type(_cls_name, (), {}))
if 'bpy.props' not in sys.modules:
    _props = types.ModuleType('bpy.props')
    for _fn in ('BoolProperty', 'StringProperty', 'FloatProperty', 'IntProperty',
                'EnumProperty', 'FloatVectorProperty', 'CollectionProperty', 'PointerProperty'):
        setattr(_props, _fn, lambda **kw: kw)
    sys.modules['bpy.props'] = _props
if 'mathutils' not in sys.modules:
    _mu = types.ModuleType('mathutils')
    _mu.Vector = lambda v=(0, 0, 0): tuple(v)
    _mu.Matrix = type('Matrix', (), {})
    _mu.Euler = lambda v=(0, 0, 0): tuple(v)
    sys.modules['mathutils'] = _mu
if 'bmesh' not in sys.modules:
    sys.modules['bmesh'] = types.ModuleType('bmesh')
if 'bpy_extras' not in sys.modules:
    _be = types.ModuleType('bpy_extras')
    _be_obj = types.ModuleType('bpy_extras.object_utils')
    _be_obj.world_to_camera_view = lambda *a, **k: (0.5, 0.5, 1.0)
    _be.object_utils = _be_obj
    sys.modules['bpy_extras'] = _be
    sys.modules['bpy_extras.object_utils'] = _be_obj

from zzz_mmd_toon.mapping import overlay_proof, resources
from zzz_mmd_toon.scene import renderer_scene
from zzz_mmd_toon.shader import pmx_materials, toon_build_npr53
from zzz_mmd_toon.ui import live_tune


class TestPhase1Cleanup0824(unittest.TestCase):
    def test_rim_pure_wired_in_npr53_build(self):
        src = Path(toon_build_npr53.__file__).read_text(encoding='utf-8')
        self.assertIn(
            "wire_from_map(gi3.outputs, n_rim_lit, ('Metal', 'Metal Diffuse Darken', 'MatCap Alpha', 'Rim Strength', 'Rim Width', 'Rim Color', 'Rim Pure'))",
            src,
        )
        self.assertIn(
            "wire_from_map(gi3.outputs, n_rim_base, ('Metal', 'Metal Diffuse Darken', 'MatCap Alpha', 'Rim Width', 'Rim Color', 'Rim Pure'))",
            src,
        )

    def test_renderer_scene_rollback_includes_images(self):
        self.assertIn('images', renderer_scene._IDS)

    def test_live_tune_white_balance_missing_attrs_safe(self):
        fake_scene = types.SimpleNamespace(view_settings=types.SimpleNamespace())
        with mock.patch.object(live_tune, '_owner_scene', return_value=fake_scene):
            self.assertEqual(live_tune._get_view_temperature(None), 6500.0)
            self.assertEqual(live_tune._get_view_tint(None), 0.0)
            live_tune._set_view_temperature(None, 7200.0)
            live_tune._set_view_tint(None, 5.0)

    def test_live_tune_callbacks_safe_when_scene_is_none(self):
        dummy_props = types.SimpleNamespace(
            stage_color=(1.0, 1.0, 1.0),
            stage_accent_color=(1.0, 1.0, 1.0),
            stage_shadow_strength=0.5,
            camera_lens=50.0,
            dof_enabled=False,
            dof_fstop=2.8,
            light_preset='ZZZ_STUDIO',
            render_preset='PREVIEW',
            aspect_ratio='16:9',
            video_format='PNG',
            samples=16,
            resolution=720,
            status='',
            status_kind='',
        )
        with mock.patch.object(live_tune, '_owner_scene', return_value=None):
            with mock.patch.object(live_tune.lighting, 'group_for', side_effect=AssertionError('不应在 scene=None 时调用')):
                live_tune._on_stage_look_change(dummy_props, None)
                live_tune._on_camera_lens_change(dummy_props, None)
                live_tune._on_camera_dof_change(dummy_props, None)
                live_tune._on_light_preset_change(dummy_props, None)
                live_tune._on_render_preset_change(dummy_props, None)

    def test_overlay_proof_single_weight_validation(self):
        class _FakeGrp:
            def __init__(self, group, weight):
                self.group = group
                self.weight = weight

        class _FakeVert:
            def __init__(self, co, groups):
                self.co = co
                self.groups = groups

        class _FakePoly:
            def __init__(self, material_index, loop_start, loop_total):
                self.material_index = material_index
                self.loop_start = loop_start
                self.loop_total = loop_total

        class _FakeCollection(list):
            def foreach_get(self, attr, buf):
                if attr == 'co':
                    vals = [c for v in self for c in v.co]
                    buf[:] = vals
                elif attr == 'vertex_index':
                    buf[:] = list(self)
                elif attr == 'material_index':
                    buf[:] = [p.material_index for p in self]
                elif attr == 'loop_start':
                    buf[:] = [p.loop_start for p in self]
                elif attr == 'loop_total':
                    buf[:] = [p.loop_total for p in self]

        class _FakeUVList(list):
            active_index = 0

        class _FakeUVData(list):
            def foreach_get(self, attr, buf):
                buf[:] = [0.0] * (len(self) * 2)

        class _FakeMat:
            name = 'M0'
            def as_pointer(self):
                return 1001

        for bad_w in (float('nan'), -0.1, 1.5):
            verts = _FakeCollection([
                _FakeVert((0.0, 0.0, 0.0), [_FakeGrp(0, bad_w)]),
                _FakeVert((1.0, 0.0, 0.0), []),
                _FakeVert((0.0, 1.0, 0.0), []),
            ])
            uv = types.SimpleNamespace(name='UVMap', active_render=True, data=_FakeUVData([0, 1, 2]))
            mesh = types.SimpleNamespace(
                vertices=verts,
                loops=_FakeCollection([0, 1, 2]),
                polygons=_FakeCollection([_FakePoly(0, 0, 3)]),
                shape_keys=None,
                uv_layers=_FakeUVList([uv]),
                materials=[_FakeMat()],
            )
            ob = types.SimpleNamespace(
                data=mesh,
                modifiers=[],
                vertex_groups=[types.SimpleNamespace(name='Bone0')],
            )
            res = overlay_proof._material_geometry([ob], binding_only=False)
            self.assertIn('invalid vertex-group weight', res[1001]['blockers'])

    def test_validate_role_textures_stocking_and_weapon(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            files = {}
            for name in ('main.png', 'light.png', 'data1.png', 'data2.png'):
                fp = p / name
                fp.write_bytes(b'x')
                files[name] = str(fp)

            class _Idx:
                def find(self, ref):
                    return files.get(ref)

            mat_only_main = types.SimpleNamespace(stem='Wep', textures={'_MainTex': 'main.png'})
            # weapon 仅强制 _MainTex
            res_wep = resources.validate_role_textures(mat_only_main, _Idx(), 'weapon')
            self.assertEqual(set(res_wep.keys()), {'_MainTex'})

            # stocking 与 body 一样需要 4 张贴图
            with self.assertRaises(resources.MaterialFormatError):
                resources.validate_role_textures(mat_only_main, _Idx(), 'stocking')

            mat_full = types.SimpleNamespace(
                stem='Sock',
                textures={
                    '_MainTex': 'main.png',
                    '_LightTex': 'light.png',
                    '_OtherDataTex': 'data1.png',
                    '_OtherDataTex2': 'data2.png',
                },
            )
            res_sock = resources.validate_role_textures(mat_full, _Idx(), 'stocking')
            self.assertEqual(set(res_sock.keys()), {'_MainTex', '_LightTex', '_OtherDataTex', '_OtherDataTex2'})

    def test_custom_sdf_image_cached_and_cleaned_on_error(self):
        src = Path(pmx_materials.__file__).read_text(encoding='utf-8')
        self.assertIn("existing.get('zzz_custom_sdf_path') == resolved", src)
        self.assertIn('created_images.append(sdf_img)', src)
        self.assertIn('bpy.data.images.remove(img, do_unlink=True)', src)


if __name__ == '__main__':
    unittest.main()
