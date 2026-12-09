# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.7.0 模块化架构、零循环依赖、能力探测矩阵与渲染后端抽象单元测试。"""
from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_pkg_stubs():
    if 'zzz_mmd_toon' not in sys.modules:
        pkg = types.ModuleType('zzz_mmd_toon')
        pkg.__path__ = [str(ROOT / 'zzz_mmd_toon')]
        sys.modules['zzz_mmd_toon'] = pkg
    if 'bpy' not in sys.modules:
        bpy_stub = types.ModuleType('bpy')
        bpy_stub.types = types.SimpleNamespace(NodeSocket=type('NodeSocket', (), {}))
        sys.modules['bpy'] = bpy_stub


_ensure_pkg_stubs()

from zzz_mmd_toon.core import capabilities, queries, ui_hooks  # noqa: E402
from zzz_mmd_toon.mapping import resources  # noqa: E402
from zzz_mmd_toon.shader import backend as shader_backend  # noqa: E402


def _fake_bpy(version=(5, 3, 0), version_string='5.3.0', *, goo_nodes=False, npr53_nodes=False,
              legacy_blend=True, surface_method=False, mmd_tools=True):
    mat_props = {}
    if legacy_blend:
        mat_props['blend_method'] = object()
    if surface_method:
        mat_props['surface_render_method'] = object()

    types_ns = types.SimpleNamespace(
        Material=types.SimpleNamespace(bl_rna=types.SimpleNamespace(properties=mat_props)),
        PoseBone=types.SimpleNamespace(mmd_bone=object()) if mmd_tools else types.SimpleNamespace(),
        NodeSocket=type('NodeSocket', (), {}),
    )
    if goo_nodes:
        for t in capabilities.GOO_REQUIRED_NODES:
            setattr(types_ns, t, object)
    if npr53_nodes:
        for t in capabilities.NPR53_REQUIRED_NODES:
            setattr(types_ns, t, object)
    return types.SimpleNamespace(
        app=types.SimpleNamespace(version=version, version_string=version_string),
        types=types_ns,
    )


class ArchitectureTests(unittest.TestCase):
    def test_release_preflight_zero_cycles(self):
        import build_release
        paths, schema, policy = build_release.checked_sources()
        self.assertGreaterEqual(len(paths), 59)
        self.assertEqual(policy, 'mmd-npr53.v1')
        self.assertEqual(schema, 'authored-mesh.v3-shape-attribute-uv-structure')

    def test_builtin_assets_resolve_from_mapping_subpackage(self):
        sdf = resources.builtin_face_sdf_path('BUILTIN_FEMALE_01')
        self.assertIsNotNone(sdf)
        self.assertTrue(Path(sdf).is_file())
        self.assertTrue(resources.is_builtin_face_sdf_path(sdf))

    def test_ui_hooks_decoupled(self):
        called = []
        ui_hooks.set_populating(True)
        self.assertTrue(ui_hooks.is_populating())
        ui_hooks.set_populating(False)
        self.assertFalse(ui_hooks.is_populating())
        ui_hooks.register_populate(lambda s, p: called.append((s, p)))
        try:
            ui_hooks.populate('S', {'rows': []})
            self.assertEqual(called, [('S', {'rows': []})])
        finally:
            ui_hooks.register_populate(None)

    def test_scene_compositor_tree_compat(self):
        self.assertIsNone(queries.scene_compositor_tree(None))
        sentinel_5x = object()
        scene_5x = types.SimpleNamespace(compositing_node_group=sentinel_5x)
        self.assertIs(queries.scene_compositor_tree(scene_5x), sentinel_5x)

        sentinel_4x = object()
        scene_4x_off = types.SimpleNamespace(use_nodes=False, node_tree=sentinel_4x)
        self.assertIsNone(queries.scene_compositor_tree(scene_4x_off))
        scene_4x_on = types.SimpleNamespace(use_nodes=True, node_tree=sentinel_4x)
        self.assertIs(queries.scene_compositor_tree(scene_4x_on), sentinel_4x)

    def test_all_runtime_modules_have_no_undefined_names(self):
        import ast
        import builtins
        builtin_names = set(dir(builtins)) | {
            '__name__', '__file__', '__package__', '__doc__', '__spec__', '__annotations__', '__builtins__',
        }

        def collect_targets(t, s):
            if isinstance(t, ast.Name):
                s.add(t.id)
            elif isinstance(t, (ast.Tuple, ast.List)):
                for e in t.elts:
                    collect_targets(e, s)
            elif isinstance(t, ast.Starred):
                collect_targets(t.value, s)

        def collect_defs(stmts, s):
            for n in stmts:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    s.add(n.name)
                elif isinstance(n, ast.Assign):
                    for t in n.targets:
                        collect_targets(t, s)
                elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
                    collect_targets(n.target, s)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        s.add(a.asname or a.name.split('.')[0])
                elif isinstance(n, (ast.For, ast.AsyncFor)):
                    collect_targets(n.target, s)
                    collect_defs(n.body, s)
                    collect_defs(n.orelse, s)
                elif isinstance(n, (ast.With, ast.AsyncWith)):
                    for item in n.items:
                        if item.optional_vars:
                            collect_targets(item.optional_vars, s)
                    collect_defs(n.body, s)
                elif isinstance(n, ast.If):
                    collect_defs(n.body, s)
                    collect_defs(n.orelse, s)
                elif isinstance(n, ast.Try):
                    collect_defs(n.body, s)
                    collect_defs(n.orelse, s)
                    collect_defs(n.finalbody, s)
                    for h in n.handlers:
                        if h.name:
                            s.add(h.name)
                        collect_defs(h.body, s)
                elif isinstance(n, ast.While):
                    collect_defs(n.body, s)
                    collect_defs(n.orelse, s)

        issues = []
        for path in sorted((ROOT / 'zzz_mmd_toon').rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            mod_names = set(builtin_names)
            collect_defs(tree.body, mod_names)

            def visit_expr(node, env):
                if node is None:
                    return
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    if node.id not in env:
                        issues.append((path.name, node.lineno, node.id))
                    return
                if isinstance(node, ast.Lambda):
                    sub = set(env)
                    for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                        sub.add(a.arg)
                    if node.args.vararg:
                        sub.add(node.args.vararg.arg)
                    if node.args.kwarg:
                        sub.add(node.args.kwarg.arg)
                    for d in node.args.defaults + node.args.kw_defaults:
                        visit_expr(d, env)
                    visit_expr(node.body, sub)
                    return
                if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                    sub = set(env)
                    for g in node.generators:
                        visit_expr(g.iter, sub)
                        collect_targets(g.target, sub)
                        for c in g.ifs:
                            visit_expr(c, sub)
                    if isinstance(node, ast.DictComp):
                        visit_expr(node.key, sub)
                        visit_expr(node.value, sub)
                    else:
                        visit_expr(node.elt, sub)
                    return
                if isinstance(node, ast.NamedExpr):
                    visit_expr(node.value, env)
                    collect_targets(node.target, env)
                    return
                for child in ast.iter_child_nodes(node):
                    visit_expr(child, env)

            def visit_stmts(stmts, env):
                for n in stmts:
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        for d in n.decorator_list:
                            visit_expr(d, env)
                        for d in n.args.defaults + n.args.kw_defaults:
                            visit_expr(d, env)
                        sub = set(env)
                        for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs:
                            sub.add(a.arg)
                        if n.args.vararg:
                            sub.add(n.args.vararg.arg)
                        if n.args.kwarg:
                            sub.add(n.args.kwarg.arg)
                        collect_defs(n.body, sub)
                        visit_stmts(n.body, sub)
                    elif isinstance(n, ast.ClassDef):
                        for b in n.bases:
                            visit_expr(b, env)
                        for k in n.keywords:
                            visit_expr(k.value, env)
                        for d in n.decorator_list:
                            visit_expr(d, env)
                        sub = set(env)
                        collect_defs(n.body, sub)
                        visit_stmts(n.body, sub)
                    elif isinstance(n, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Pass, ast.Break, ast.Continue)):
                        pass
                    elif isinstance(n, ast.Assign):
                        visit_expr(n.value, env)
                        for t in n.targets:
                            if not isinstance(t, ast.Name):
                                visit_expr(t, env)
                    elif isinstance(n, ast.AnnAssign):
                        visit_expr(n.value, env)
                    elif isinstance(n, ast.If):
                        visit_expr(n.test, env)
                        visit_stmts(n.body, env)
                        visit_stmts(n.orelse, env)
                    elif isinstance(n, (ast.For, ast.AsyncFor)):
                        visit_expr(n.iter, env)
                        visit_stmts(n.body, env)
                        visit_stmts(n.orelse, env)
                    elif isinstance(n, ast.While):
                        visit_expr(n.test, env)
                        visit_stmts(n.body, env)
                        visit_stmts(n.orelse, env)
                    elif isinstance(n, (ast.With, ast.AsyncWith)):
                        for item in n.items:
                            visit_expr(item.context_expr, env)
                        visit_stmts(n.body, env)
                    elif isinstance(n, ast.Try):
                        visit_stmts(n.body, env)
                        for h in n.handlers:
                            visit_expr(h.type, env)
                            visit_stmts(h.body, env)
                        visit_stmts(n.orelse, env)
                        visit_stmts(n.finalbody, env)
                    else:
                        visit_expr(n, env)

            visit_stmts(tree.body, mod_names)
        self.assertEqual(issues, [])


class CapabilitiesMatrixTests(unittest.TestCase):
    def test_goo44_ready(self):
        fake = _fake_bpy((4, 4, 3), '4.4.3 Goo Engine', goo_nodes=True, mmd_tools=True)
        rep = capabilities.probe(fake)
        self.assertTrue(rep['is_goo_engine'])
        self.assertTrue(rep['has_goo_nodes'])
        self.assertEqual(rep['active_backend'], 'goo44')
        self.assertTrue(rep['can_scan'])
        self.assertTrue(rep['can_render'])
        self.assertEqual(capabilities.require_render_backend(fake)['active_backend'], 'goo44')

    def test_vanilla_44_can_scan_cannot_render(self):
        fake = _fake_bpy((4, 4, 3), '4.4.3', goo_nodes=False, npr53_nodes=False, mmd_tools=True)
        rep = capabilities.probe(fake)
        self.assertFalse(rep['has_goo_nodes'])
        self.assertIsNone(rep['active_backend'])
        self.assertTrue(rep['can_scan'])
        self.assertFalse(rep['can_render'])
        with self.assertRaises(RuntimeError):
            capabilities.require_render_backend(fake)

    def test_blender_53_detects_and_activates_npr53(self):
        fake = _fake_bpy(
            (5, 3, 0), '5.3.0',
            goo_nodes=False, npr53_nodes=True,
            legacy_blend=False, surface_method=True, mmd_tools=True,
        )
        rep = capabilities.probe(fake)
        self.assertTrue(rep['has_npr_nodes_53'])
        self.assertTrue(rep['has_surface_render_method'])
        self.assertFalse(rep['has_legacy_blend_method'])
        self.assertEqual(rep['active_backend'], 'npr53')
        self.assertTrue(rep['can_scan'])
        self.assertTrue(rep['can_render'])
        diag = '\n'.join(capabilities.format_diagnostics(rep))
        self.assertIn('npr53', diag)
        backend = shader_backend.require_backend(rep, bpy_module=fake)
        self.assertEqual(backend.name, 'npr53')

    def test_missing_mmd_tools_blocks_scan_and_render(self):
        fake = _fake_bpy((4, 4, 3), '4.4.3 Goo Engine', goo_nodes=True, mmd_tools=False)
        rep = capabilities.probe(fake)
        self.assertFalse(rep['can_scan'])
        self.assertFalse(rep['can_render'])
        self.assertTrue(any('MMD Tools' in m for m in rep['missing_capabilities']))


class ShaderBackendTests(unittest.TestCase):
    def test_apply_surface_render_state_legacy_and_5x(self):
        legacy_mat = types.SimpleNamespace(blend_method='OPAQUE', use_backface_culling=False, use_screen_refraction=True)
        mode = shader_backend.apply_surface_render_state(legacy_mat, 'HASHED', True, screen_refraction=False)
        self.assertEqual(mode, 'HASHED')
        self.assertTrue(legacy_mat.use_backface_culling)
        self.assertFalse(legacy_mat.use_screen_refraction)
        self.assertEqual(shader_backend.get_surface_blend_mode(legacy_mat), 'HASHED')

        mat_5x = types.SimpleNamespace(surface_render_method='DITHERED', use_backface_culling=False)
        mode_5x = shader_backend.apply_surface_render_state(mat_5x, 'BLEND', True)
        self.assertEqual(mode_5x, 'BLENDED')
        self.assertEqual(mat_5x.surface_render_method, 'BLENDED')
        self.assertEqual(shader_backend.get_surface_blend_mode(mat_5x), 'BLENDED')

    def test_configure_eevee_handles_5x_without_legacy_flags(self):
        scene_53 = types.SimpleNamespace(eevee=types.SimpleNamespace(use_fast_gi=False, use_shadows=False, use_raytracing=False))
        shader_backend.configure_eevee(scene_53, init_defaults=True)
        self.assertTrue(scene_53.eevee.use_fast_gi)
        self.assertTrue(scene_53.eevee.use_shadows)
        self.assertTrue(scene_53.eevee.use_raytracing)
        shader_backend.configure_eevee(scene_53, fast_mode=True)
        self.assertFalse(scene_53.eevee.use_fast_gi)
        self.assertFalse(scene_53.eevee.use_raytracing)

    def test_ui_preferences_bl_idname_is_root_package(self):
        stub_props = types.ModuleType('bpy.props')
        for fn_name in ('StringProperty', 'BoolProperty', 'IntProperty', 'FloatProperty',
                        'FloatVectorProperty', 'EnumProperty', 'CollectionProperty', 'PointerProperty'):
            setattr(stub_props, fn_name, lambda *a, **k: None)
        bpy_mod = sys.modules['bpy']
        orig_props = getattr(bpy_mod, 'props', None)
        orig_types = bpy_mod.types
        bpy_mod.props = stub_props
        bpy_mod.types = types.SimpleNamespace(
            NodeSocket=getattr(orig_types, 'NodeSocket', object),
            AddonPreferences=type('AddonPreferences', (), {}),
            PropertyGroup=type('PropertyGroup', (), {}),
            Operator=type('Operator', (), {}),
            UIList=type('UIList', (), {}),
            Panel=type('Panel', (), {}),
            Scene=type('Scene', (), {}),
            Object=type('Object', (), {}),
        )
        saved = {k: sys.modules.get(k) for k in ('bpy.props', 'mathutils', 'bmesh', 'bpy_extras', 'bpy_extras.object_utils')}
        sys.modules['bpy.props'] = stub_props
        sys.modules.setdefault('mathutils', types.SimpleNamespace(Matrix=object, Vector=object))
        sys.modules.setdefault('bmesh', types.ModuleType('bmesh'))
        obj_utils = types.SimpleNamespace(world_to_camera_view=lambda *a, **k: (0.5, 0.5, 1.0))
        sys.modules.setdefault('bpy_extras', types.SimpleNamespace(object_utils=obj_utils))
        sys.modules.setdefault('bpy_extras.object_utils', obj_utils)
        try:
            for key in list(sys.modules):
                if key == 'zzz_mmd_toon.ui' or key.startswith('zzz_mmd_toon.ui.'):
                    sys.modules.pop(key, None)
            ui_mod = importlib.import_module('zzz_mmd_toon.ui')
            self.assertEqual(ui_mod.ZZZ_Preferences.bl_idname, 'zzz_mmd_toon')
        finally:
            bpy_mod.types = orig_types
            if orig_props is None and hasattr(bpy_mod, 'props'):
                delattr(bpy_mod, 'props')
            elif orig_props is not None:
                bpy_mod.props = orig_props
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


if __name__ == '__main__':
    unittest.main()
