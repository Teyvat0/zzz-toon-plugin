# SPDX-License-Identifier: GPL-3.0-or-later
"""运行时环境能力探测：检查官方 Blender 5.3+ 原生 NPR 节点与 MMD Tools 就绪状态。"""
import logging
import sys

_log = logging.getLogger(__name__)

NPR53_REQUIRED_NODES = (
    'ShaderNodeLightInfo',
    'ShaderNodeLightAccumulation',
    'ShaderNodeLightEvaluation',
    'ShaderNodeShadowRaycast',
)


def _material_has_property(types_obj, prop_name, default=True):
    mat_type = getattr(types_obj, 'Material', None)
    rna = getattr(mat_type, 'bl_rna', None)
    props = getattr(rna, 'properties', None)
    if props is not None:
        try:
            return prop_name in props
        except Exception:
            _log.warning('探测 Material.%s 失败，按默认值 %s 处理', prop_name, default, exc_info=True)
    return default


def probe(bpy_module=None) -> dict:
    """探测当前 Blender 宿主环境的能力矩阵。"""
    bpy_mod = bpy_module if bpy_module is not None else sys.modules.get('bpy')
    app = getattr(bpy_mod, 'app', None) if bpy_mod is not None else None
    types_obj = getattr(bpy_mod, 'types', None) if bpy_mod is not None else None

    raw_ver = getattr(app, 'version', (0, 0, 0)) if app is not None else (0, 0, 0)
    blender_version = tuple(int(x) for x in raw_ver[:3])
    version_string = str(getattr(app, 'version_string', '') or '') if app is not None else ''

    missing_npr53 = [t for t in NPR53_REQUIRED_NODES if types_obj is None or not hasattr(types_obj, t)]
    has_npr_nodes_53 = len(missing_npr53) == 0

    has_legacy_blend_method = _material_has_property(types_obj, 'blend_method', default=True)
    has_surface_render_method = _material_has_property(types_obj, 'surface_render_method', default=False)
    pose_bone = getattr(types_obj, 'PoseBone', None) if types_obj is not None else None
    has_mmd_tools = bool(pose_bone is not None and hasattr(pose_bone, 'mmd_bone'))

    active_backend = 'npr53' if has_npr_nodes_53 else None
    can_scan = has_mmd_tools
    can_render = bool(active_backend and has_mmd_tools)

    missing_capabilities = []
    if not has_mmd_tools:
        missing_capabilities.append('未检测到已启用的 MMD Tools（扫描、分离与配置均需要）。')
    if active_backend is None:
        missing_capabilities.append(
            '当前环境未检测到 Blender 5.3 原生 NPR 节点（%s）；可正常扫描与编辑映射，渲染需官方 Blender 5.3+。'
            % ', '.join(missing_npr53)
        )

    return {
        'blender_version': blender_version,
        'version_string': version_string or '.'.join(str(x) for x in blender_version),
        'has_npr_nodes_53': has_npr_nodes_53,
        'missing_npr_nodes_53': tuple(missing_npr53),
        'has_legacy_blend_method': has_legacy_blend_method,
        'has_surface_render_method': has_surface_render_method,
        'has_mmd_tools': has_mmd_tools,
        'active_backend': active_backend,
        'can_scan': can_scan,
        'can_render': can_render,
        'missing_capabilities': tuple(missing_capabilities),
    }


def format_diagnostics(report=None) -> list[str]:
    """将能力探测结果格式化为简洁的中文状态行。"""
    rep = report if report is not None else probe()
    ver = rep.get('version_string') or '.'.join(str(x) for x in rep.get('blender_version', ()))
    backend = rep.get('active_backend') or '未就绪（仅支持扫描与映射编辑）'
    lines = [
        f'Blender 版本：{ver}',
        f'渲染后端：{backend}',
        '5.3 NPR 节点：%s | MMD Tools：%s' % (
            '可用' if rep.get('has_npr_nodes_53') else '未检测到',
            '已启用' if rep.get('has_mmd_tools') else '未启用',
        ),
    ]
    for msg in rep.get('missing_capabilities', ()):
        lines.append(msg)
    return lines


def require_render_backend(bpy_module=None) -> dict:
    """在执行渲染或构建着色器前确认存在可用的渲染后端。"""
    rep = probe(bpy_module)
    if rep['active_backend'] is None:
        detail = '；'.join(rep['missing_capabilities']) or '缺少可用的渲染后端'
        raise RuntimeError(f'当前环境暂不支持直接渲染：{detail}')
    return rep
