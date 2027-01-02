# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a unique local package from a closed runtime allow-list.

No models/game files/MMD Tools/obsolete backends. Integrity-only manifest is not a
regression certificate. Existing packages and manifests are never overwritten.
"""
import argparse
import ast
import hashlib
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'zzz_mmd_toon'
DIST = ROOT / 'dist'


def _source_version():
    # Single source of truth: bl_info['version'] in zzz_mmd_toon/__init__.py.
    tree = ast.parse((SOURCE / '__init__.py').read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'bl_info' for t in node.targets):
            return tuple(ast.literal_eval(node.value)['version'])
    raise RuntimeError('bl_info missing in zzz_mmd_toon/__init__.py')


def manifest_version(version):
    """Blender 清单要求 SemVer，第四段热修号使用数字构建标识。"""
    if len(version) not in (3, 4):
        raise ValueError('Expected X.Y.Z or X.Y.Z.N')
    base = '.'.join(map(str, version[:3]))
    return base if len(version) == 3 else f'{base}+{version[3]}'


VERSION = _source_version()
MODULES = (
    '__init__',
    'application',
    'workflow',
    'workflow_helpers',
    'workflow_members',
    'core/__init__',
    'core/capabilities',
    'core/compat',
    'core/constants',
    'core/dependencies',
    'core/hashing',
    'core/node_layout',
    'core/queries',
    'core/characters',
    'core/scan_cache',
    'core/transaction',
    'core/ui_hooks',
    'core/update_check',
    'core/validation',
    'mapping/__init__',
    'mapping/auto_mapping',
    'mapping/texture_fingerprint',
    'mapping/common',
    'mapping/dir_memory',
    'mapping/overlay_proof',
    'mapping/pmx_classify',
    'mapping/pmx_surface_detect',
    'mapping/resources',
    'mapping/user_mapping',
    'shader/__init__',
    'shader/backend',
    'shader/backend_npr53',
    'shader/face_sdf_baker',
    'shader/materials',
    'shader/outline_geometry',
    'shader/pmx_materials',
    'shader/skin_smooth_gn',
    'shader/viewport_preview',
    'shader/toon_build_npr53',
    'shader/hair_shadow',
    'shader/hair_veil',
    'shader/fringe_depth',
    'shader/special_surfaces',
    'shader/toon_core',
    'shader/toon_lib',
    'shader/toon_maps',
    'shader/toon_outline',
    'shader/toon_surface',
    'mmd/__init__',
    'mmd/fbx_transfer',
    'mmd/game_bridge',
    'mmd/mesh_ops',
    'mmd/mmd_adapter',
    'mmd/motion_60fps',
    'mmd/native_split',
    'mmd/normal_audit',
    'scene/__init__',
    'scene/compositor_post',
    'scene/art_grade',
    'scene/look_profiles',
    'scene/preview_studio',
    'scene/render_metrics',
    'scene/light_head',
    'scene/light_rig',
    'scene/lighting',
    'scene/renderer',
    'scene/renderer_rim',
    'scene/renderer_scene',
    'scene/stage',
    'scene/stage_presets',
    'ui/__init__',
    'ui/live_tune',
    'ui/appearance',
    'ui/operators_main',
    'ui/operators_stage',
    'ui/panels_main',
    'ui/panels_mapping',
    'ui/panels_stage',
    'ui/state',
    'ui/slot_highlight',
    'ui/ui_text',
)
MODULE_SET = frozenset(MODULES)
BUILTIN_ASSETS = (
    'assets/face_sdf/Female_Face_Lightmap.png',
    'assets/face_sdf/Female_Face_Lightmap_02.png',
    'assets/face_sdf/Female_Face_Lightmap_03.png',
    'assets/face_sdf/Male_Face_01_Lightmap.png',
    'assets/matcap/Eff_MatCap_019.png',
    'assets/matcap/Eff_MatCap_021.png',
    'assets/matcap/Eff_MatCap_007.png',
    'assets/matcap/Eff_MatCap_073.png',
    'assets/matcap/Eff_MatCap_008.png',
    'assets/matcap/Eff_MatCap_015.png',
    'assets/matcap/Eff_MatCap_011.png',
    'assets/matcap/Eff_MatCap_017.png',
    'assets/matcap/Eff_MatCap_076.png',
    'assets/matcap/Eff_MatCap_091.png',
    'assets/matcap/Eff_Matcap_047.png',
    'assets/matcap/Eff_MatCap_027.png',
    'assets/matcap/Eff_Matcap_092.png',
    'assets/matcap/Eff_Matcap_Evelyn_WhiskeyGlass_1.png',
    'assets/matcap/Eff_Matcap_Socks.png',
    'assets/matcap/Eff_MatCap_025.png',
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _resolve_relative_import(cur_mod, level, mod_str, alias_name=None):
    parts = cur_mod.split('/')[:-1]
    if level < 1 or level - 1 > len(parts):
        return None
    if level > 1:
        parts = parts[:len(parts) - (level - 1)]
    if mod_str:
        parts = parts + mod_str.split('.')
    cand = '/'.join(parts)
    if alias_name:
        sub = f'{cand}/{alias_name}' if cand else alias_name
        if sub in MODULE_SET:
            return sub
        if f'{sub}/__init__' in MODULE_SET:
            return f'{sub}/__init__'
    if cand in MODULE_SET:
        return cand
    if f'{cand}/__init__' in MODULE_SET:
        return f'{cand}/__init__'
    return None


def _tarjan_sccs(graph):
    idx = [0]
    stack = []
    onstack = set()
    indices = {}
    low = {}
    sccs = []

    def strongconnect(node):
        indices[node] = low[node] = idx[0]
        idx[0] += 1
        stack.append(node)
        onstack.add(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in indices:
                strongconnect(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in onstack:
                low[node] = min(low[node], indices[nxt])
        if low[node] == indices[node]:
            comp = []
            while True:
                w = stack.pop()
                onstack.remove(w)
                comp.append(w)
                if w == node:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for key in sorted(graph):
        if key not in indices:
            strongconnect(key)
    return sccs


def _pkg_layer(mod_name):
    if mod_name == '__init__':
        return 'entry'
    return mod_name.split('/')[0] if '/' in mod_name else 'root'


def checked_sources():
    paths = [SOURCE / (m + '.py') for m in MODULES]
    paths += [SOURCE / rel for rel in BUILTIN_ASSETS]
    paths += [SOURCE / 'README.md', SOURCE / 'LICENSE', SOURCE / 'blender_manifest.toml']
    for path in paths:
        if not path.is_file():
            raise RuntimeError('Required release input missing: ' + str(path))
    trees = {}
    file_edges = {m: set() for m in MODULES}
    pkg_edges = {}
    for m in MODULES:
        path = SOURCE / (m + '.py')
        text = path.read_text(encoding='utf-8')
        tree = ast.parse(text, filename=str(path))
        compile(tree, str(path), 'exec')
        trees[m] = tree
        pkg = _pkg_layer(m)
        pkg_edges.setdefault(pkg, set())
        if re.search(r'[A-Z]:[\\/]', text):
            raise RuntimeError('Machine path in runtime ' + str(path))
        if any(name in text for name in ('MAT_Remielle', 'MAT_Zhenzhen', 'MAT_Evelyn', 'MAT_Astra', 'MAT_Velina',
                                          'REMIELLE_PROFILE', 'YE_SHUNGUANG_PROFILE')):
            raise RuntimeError('Character table in runtime ' + str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [n.name for n in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ''] + [n.name for n in node.names]
                if node.level:
                    if node.module:
                        target = _resolve_relative_import(m, node.level, node.module)
                        if target is None:
                            raise RuntimeError(f'Runtime allow-list is not closed: {path} / {node.level}{node.module}')
                        if target != m:
                            file_edges[m].add(target)
                            tp = _pkg_layer(target)
                            if tp != pkg:
                                pkg_edges[pkg].add(tp)
                    else:
                        for alias in node.names:
                            target = _resolve_relative_import(m, node.level, '', alias.name)
                            if target is None:
                                raise RuntimeError(f'Runtime allow-list is not closed: {path} / {alias.name}')
                            if target != m:
                                file_edges[m].add(target)
                                tp = _pkg_layer(target)
                                if tp != pkg:
                                    pkg_edges[pkg].add(tp)
            else:
                continue
            if any(n.split('.')[0] in ('profiles', 'generic_materials') for n in names):
                raise RuntimeError('Obsolete runtime import in ' + str(path))

    # Allow-list must be closed over the real source tree: a new module that is
    # imported but not listed would otherwise ship as an unimportable add-on.
    tracked = {m + '.py' for m in MODULES}
    for path in SOURCE.rglob('*.py'):
        rel = path.relative_to(SOURCE).as_posix()
        if any(part == '__pycache__' for part in path.parts):
            continue
        if rel not in tracked:
            raise RuntimeError('Runtime module missing from allow-list: ' + rel)

    file_cycles = _tarjan_sccs(file_edges)
    if file_cycles:
        raise RuntimeError('Circular module dependencies detected: ' + str(file_cycles))
    pkg_cycles = _tarjan_sccs(pkg_edges)
    if pkg_cycles:
        raise RuntimeError('Circular package dependencies detected: ' + str(pkg_cycles))

    def assignment(tree, key):
        values = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == key for t in n.targets)]
        if len(values) != 1:
            raise RuntimeError('Missing/ambiguous version: ' + key)
        return values[0]

    version_str = '.'.join(map(str, VERSION))
    if assignment(trees['__init__'], 'bl_info')['version'] != VERSION or any(
            assignment(trees[module], 'VERSION') != version_str for module in ('workflow', 'workflow_helpers')):
        raise RuntimeError('Release version disagrees with runtime')
    import tomllib
    manifest_data = tomllib.loads((SOURCE / 'blender_manifest.toml').read_text(encoding='utf-8'))
    if manifest_data.get('version') != manifest_version(VERSION):
        raise RuntimeError('blender_manifest.toml version disagrees with bl_info: ' + str(manifest_data.get('version')))
    policy = assignment(trees['core/constants'], 'RENDER_POLICY')
    if policy != 'mmd-npr53.v1':
        raise RuntimeError('Unexpected renderer policy: ' + str(policy))
    schema = assignment(trees['core/constants'], 'MESH_GUARD_SCHEMA')
    return paths, schema, policy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', default=datetime.now().strftime('%Y%m%d_%H%M%S_%f'), help='Unique build label, never overwrite')
    parser.add_argument('--check', action='store_true', help='Validate inputs without creating a package')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.label):
        parser.error('label must contain only ASCII letters/digits/underscore/dash')
    paths, schema, render_policy = checked_sources()
    if args.check:
        print(json.dumps({'status': 'pass_build_preflight', 'modules': len(MODULES), 'mesh_guard_schema': schema,
                          'render_policy': render_policy, 'cyclic_dependencies': 0}))
        return
    DIST.mkdir(parents=True, exist_ok=True)
    basename = 'zzz_mmd_toon_v%s_%s' % ('.'.join(map(str, VERSION)), args.label)
    zip_path, manifest = DIST / (basename + '.zip'), DIST / (basename + '.manifest.json')
    if zip_path.exists() or manifest.exists():
        raise RuntimeError('Refuse to overwrite release artifact or manifest: ' + basename)
    frozen = {path: path.read_bytes() for path in paths}
    with zipfile.ZipFile(zip_path, 'x', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, content in frozen.items():
            archive.writestr('zzz_mmd_toon/' + path.relative_to(SOURCE).as_posix(), content)
    with zipfile.ZipFile(zip_path) as archive:
        if len(archive.namelist()) != len(paths):
            raise RuntimeError('Unexpected ZIP entry count')
        for path, content in frozen.items():
            entry = 'zzz_mmd_toon/' + path.relative_to(SOURCE).as_posix()
            if archive.read(entry) != content or path.read_bytes() != content:
                raise RuntimeError('Source changed during build or ZIP readback differs: ' + str(path))
    record = {
        'schema': 'zzz-mmd-universal-release.v021', 'built_at': datetime.now(timezone.utc).isoformat(),
        'version': '.'.join(map(str, VERSION)), 'mesh_guard_schema': schema, 'render_policy': render_policy,
        'artifact': {'path': zip_path.relative_to(ROOT).as_posix(), 'bytes': zip_path.stat().st_size, 'sha256': sha(zip_path),
                     'md5': hashlib.md5(zip_path.read_bytes()).hexdigest()},
        'files': [{'path': p.relative_to(ROOT).as_posix(), 'entry': 'zzz_mmd_toon/' + p.relative_to(SOURCE).as_posix(),
                   'bytes': len(frozen[p]), 'sha256': hashlib.sha256(frozen[p]).hexdigest()} for p in paths],
        'runtime_modules': list(MODULES), 'builtin_face_sdf_assets': list(BUILTIN_ASSETS),
        'character_assets_in_zip': False,
        'character_profile_module_in_zip': False, 'no_json_backend_in_zip': False,
        'pmx_stylized_backend_in_zip': True,
        'validation': 'build integrity only; actual installation/render/guard/motion regressions require separate evidence',
        'distribution': 'Scene, shaders, outline and compositor are generated by code; no .blend asset is bundled',
    }
    with manifest.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
    print(json.dumps({'zip': str(zip_path), 'manifest': str(manifest), 'bytes': zip_path.stat().st_size,
                      'sha256': sha(zip_path), 'entries': len(paths)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
