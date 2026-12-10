# SPDX-License-Identifier: GPL-3.0-or-later
"""Goo Engine 4.4 渲染后端实现：集中封装 Goo 专属节点与 Legacy EEVEE 属性。"""
from ..core import capabilities
from . import toon_build, toon_maps, toon_outline, toon_surface

_EEVEE_DEFAULT_TRUE = (
    'use_ssr',
    'use_gtao',
    'use_fast_gi',
    'use_shadows',
    'use_raytracing',
    'use_volume_custom_range',
)
_EEVEE_FAST_TOGGLES = ('use_raytracing', 'use_gtao', 'use_fast_gi', 'use_ssr')


class Goo44Backend:
    name = 'goo44'
    implemented = True

    def is_available(self, caps=None) -> bool:
        rep = caps if caps is not None else capabilities.probe()
        return bool(rep.get('has_goo_nodes'))

    def ensure_available(self, caps=None):
        rep = caps if caps is not None else capabilities.probe()
        if not self.is_available(rep):
            missing = ', '.join(rep.get('missing_goo_nodes') or capabilities.GOO_REQUIRED_NODES)
            raise RuntimeError(f'Goo 4.4 渲染后端不可用，当前 Blender 缺少节点类型: {missing}')
        toon_build.ensure_goo_nodes()
        return rep

    def build_core(self, name=None, reuse_existing=True):
        if name is None:
            return toon_build.build(reuse_existing=reuse_existing)
        return toon_build.build(name=name, reuse_existing=reuse_existing)

    def build_maps(self, name=None, reuse_existing=True):
        if name is None:
            return toon_maps.build(reuse_existing=reuse_existing)
        return toon_maps.build(name=name, reuse_existing=reuse_existing)

    def build_outline(self, owner, name=None):
        if name is None:
            return toon_outline.shader_group(owner)
        return toon_outline.shader_group(owner, name=name)

    def ensure_groups(self, owner):
        return toon_surface.core_groups(owner)

    @staticmethod
    def apply_surface_render_state(mat, blend_method, backface_culling, *, screen_refraction=None):
        """统一写入材质剔除与混合模式，兼容 Legacy EEVEE 与 Blender 5.x。"""
        mat.use_backface_culling = bool(backface_culling)
        if hasattr(mat, 'blend_method'):
            mat.blend_method = blend_method
            applied = mat.blend_method
        elif hasattr(mat, 'surface_render_method'):
            mat.surface_render_method = 'BLENDED' if blend_method in ('BLEND', 'BLENDED') else 'DITHERED'
            applied = mat.surface_render_method
        else:
            applied = str(blend_method)
        if screen_refraction is not None and hasattr(mat, 'use_screen_refraction'):
            mat.use_screen_refraction = bool(screen_refraction)
        return applied

    @staticmethod
    def get_surface_blend_mode(mat):
        if hasattr(mat, 'blend_method'):
            return mat.blend_method
        if hasattr(mat, 'surface_render_method'):
            return mat.surface_render_method
        return 'OPAQUE'

    @staticmethod
    def configure_eevee(scene, *, fast_mode=False, init_defaults=False):
        """安全配置 EEVEE 选项，对已移除的 Legacy 属性自动跳过。"""
        e = scene.eevee
        if init_defaults:
            for attr in _EEVEE_DEFAULT_TRUE:
                if hasattr(e, attr):
                    setattr(e, attr, True)
            if hasattr(e, 'use_bloom'):
                e.use_bloom = False
            if hasattr(e, 'fast_gi_quality'):
                e.fast_gi_quality = 0.0
            return
        flag = not bool(fast_mode)
        for attr in _EEVEE_FAST_TOGGLES:
            if hasattr(e, attr):
                setattr(e, attr, flag)
