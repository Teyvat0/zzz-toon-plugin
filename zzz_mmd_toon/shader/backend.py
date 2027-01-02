# SPDX-License-Identifier: GPL-3.0-or-later
"""着色器后端门面：统一转发至 Blender 5.3 原生 NPR 后端（`NPR53Backend`）。"""
from ..core import capabilities
from .backend_npr53 import NPR53Backend

_BACKENDS = {
    'npr53': NPR53Backend(),
}


def list_backends():
    return dict(_BACKENDS)


def get_backend(caps=None, bpy_module=None):
    rep = caps if caps is not None else capabilities.probe(bpy_module)
    backend = _BACKENDS['npr53']
    return backend if backend.is_available(rep) else None


def require_backend(caps=None, bpy_module=None):
    rep = caps if caps is not None else capabilities.probe(bpy_module)
    backend = get_backend(rep, bpy_module=bpy_module)
    if backend is not None:
        backend.ensure_available(rep, bpy_module=bpy_module)
        return backend
    capabilities.require_render_backend(bpy_module)
    raise RuntimeError('当前环境没有可用的渲染后端')


def apply_surface_render_state(
    mat,
    blend_method,
    backface_culling,
    *,
    screen_refraction=None,
    transparency_overlap=None,
):
    return NPR53Backend.apply_surface_render_state(
        mat,
        blend_method,
        backface_culling,
        screen_refraction=screen_refraction,
        transparency_overlap=transparency_overlap,
    )


def get_surface_blend_mode(mat):
    return NPR53Backend.get_surface_blend_mode(mat)


def configure_eevee(scene, *, fast_mode=False, init_defaults=False, enable_raytracing=False):
    return NPR53Backend.configure_eevee(
        scene,
        fast_mode=fast_mode,
        init_defaults=init_defaults,
        enable_raytracing=enable_raytracing,
    )
