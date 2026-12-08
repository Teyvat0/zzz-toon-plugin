# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pkg = sys.modules.get('zzz_mmd_toon')
if pkg is None:
    pkg = types.ModuleType('zzz_mmd_toon')
    pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
    sys.modules['zzz_mmd_toon'] = pkg

_ADDED_NUMPY_STUB = False
if 'numpy' not in sys.modules:
    try:
        import numpy  # noqa: F401
    except ImportError:
        sys.modules['numpy'] = types.ModuleType('numpy')
        _ADDED_NUMPY_STUB = True

from zzz_mmd_toon.mmd import normal_audit  # noqa: E402

if _ADDED_NUMPY_STUB:
    sys.modules.pop('numpy', None)

from zzz_mmd_toon.core import validation  # noqa: E402


class _FakeSocket:
    def __init__(self, ident, name, is_output, default_value=None, sock_type='VALUE', path_attr=None):
        self.identifier = ident
        self.name = name
        self.is_output = is_output
        self.default_value = default_value
        self.type = sock_type
        self.path_attr = path_attr
        self.node = None

    def path_from_id(self, attr):
        kind = 'outputs' if self.is_output else 'inputs'
        return self.path_attr or f'nodes["{self.node.name}"].{kind}[0].{attr}'


class _FakeNode:
    def __init__(self, name, bl_idname, inputs=(), outputs=()):
        self.name = name
        self.bl_idname = bl_idname
        self.type = 'GROUP' if 'Group' in bl_idname else 'OTHER'
        self.inputs = list(inputs)
        self.outputs = list(outputs)
        for s in self.inputs + self.outputs:
            s.node = self


class _FakeTree(dict):
    def __init__(self, name, nodes, drivers, bl_idname='GeometryNodeTree', **attrs):
        super().__init__(attrs)
        self.name = name
        self.bl_idname = bl_idname
        self.nodes = nodes
        self.links = []
        self.animation_data = types.SimpleNamespace(drivers=drivers)

    def as_pointer(self):
        return id(self)


def _make_light_head(sun_name, head_name='HeadCenter', energy_val=1.0):
    sun = types.SimpleNamespace(name=sun_name, type='LIGHT', data=types.SimpleNamespace(name=sun_name + '_data', type='SUN'))
    head = types.SimpleNamespace(name=head_name, type='EMPTY')
    n_sun = _FakeNode('ObjSun', 'GeometryNodeObjectInfo', inputs=[_FakeSocket('Object', 'Object', False, sun, 'OBJECT')])
    n_head = _FakeNode('ObjHead', 'GeometryNodeObjectInfo', inputs=[_FakeSocket('Object', 'Object', False, head, 'OBJECT')])
    n_val = _FakeNode('Value', 'ShaderNodeValue', outputs=[_FakeSocket('Value', 'Value', True, energy_val, 'VALUE', 'nodes["Value"].outputs[0].default_value')])
    n_val.type = 'VALUE'
    drivers = []
    for ch, dp in (('color.r', 'nodes["Combine"].inputs[0].default_value'),
                   ('color.g', 'nodes["Combine"].inputs[0].default_value'),
                   ('color.b', 'nodes["Combine"].inputs[0].default_value'),
                   ('energy', 'nodes["Value"].outputs[0].default_value')):
        tgt = types.SimpleNamespace(id=sun.data, data_path=ch)
        var = types.SimpleNamespace(name='v', type='SINGLE_PROP', targets=[tgt])
        drv = types.SimpleNamespace(type='AVERAGE', expression='', variables=[var])
        drivers.append(types.SimpleNamespace(data_path=dp, array_index=0, driver=drv))
    return _FakeTree('ZZZ_LightHead', [n_sun, n_head, n_val], drivers, zzz_owner='owner1234', zzz_role='light_head')


class GuardsAndAuditTests(unittest.TestCase):
    def test_light_head_allows_sun_switch_and_rejects_non_sun_or_tamper(self):
        h1 = validation.digest(validation.graph_state(_make_light_head('SunA', energy_val=1.0)))
        h2 = validation.digest(validation.graph_state(_make_light_head('SunB', energy_val=2.5)))
        self.assertEqual(h1, h2)

        # Changing HeadCenter object must invalidate hash
        h_head = validation.digest(validation.graph_state(_make_light_head('SunA', head_name='TamperedHead')))
        self.assertNotEqual(h1, h_head)

        # Swapping SUN to POINT light must invalidate hash
        bad_tree = _make_light_head('PointLight')
        bad_tree.nodes[0].inputs[0].default_value.data.type = 'POINT'
        h_point = validation.digest(validation.graph_state(bad_tree))
        self.assertNotEqual(h1, h_point)

    def test_normal_audit_includes_user_selected_keep_original(self):
        fake_mat = types.SimpleNamespace(as_pointer=lambda: 12345)
        rows = [{'slot': 0, 'name': 'inner_cloth', 'keep_original': True, 'user_selected': True, 'warnings': []}]
        with patch.object(normal_audit, 'reversed_fractions', return_value={12345: (90, 100)}):
            lines = normal_audit.audit([], [fake_mat], rows)
        self.assertEqual(len(lines), 1)
        self.assertGreater(rows[0].get('reversed_normals', 0), 0.5)
        self.assertTrue(any('法线朝内' in w for w in rows[0]['warnings']))


if __name__ == '__main__':
    unittest.main()
