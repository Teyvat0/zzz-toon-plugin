# SPDX-License-Identifier: GPL-3.0-or-later
"""着色器后端抽象门面：按环境能力选择激活后端，并统一表面混合与 EEVEE 配置入口。"""
from ..core import capabilities
from .backend_goo44 import Goo44Backend
from .backend_npr53 import NPR53Backend

_BACKENDS = {
    'goo44': Goo44Backend(),
    'npr53': NPR53Backend(),
}


def list_backends():
    return dict(_BACKENDS)


def get_backend(caps=None, bpy_module=None):
    rep = caps if caps is not None else capabilities.probe(bpy_module)
    for backend in (_BACKENDS['goo44'], _BACKENDS['npr53']):
        if backend.is_available(rep):
            return backend
    return None


def require_backend(caps=None, bpy_module=None):
    rep = caps if caps is not None else capabilities.probe(bpy_module)
    backend = get_backend(rep, bpy_module=bpy_module)
    if backend is not None:
        backend.ensure_available(rep)
        return backend
    capabilities.require_render_backend(bpy_module)
    raise RuntimeError('当前环境没有可用的渲染后端')


def apply_surface_render_state(mat, blend_method, backface_culling, *, screen_refraction=None):
    return Goo44Backend.apply_surface_render_state(
        mat,
        blend_method,
        backface_culling,
        screen_refraction=screen_refraction,
    )


def get_surface_blend_mode(mat):
    return Goo44Backend.get_surface_blend_mode(mat)


def configure_eevee(scene, *, fast_mode=False, init_defaults=False):
    return Goo44Backend.configure_eevee(scene, fast_mode=fast_mode, init_defaults=init_defaults)
