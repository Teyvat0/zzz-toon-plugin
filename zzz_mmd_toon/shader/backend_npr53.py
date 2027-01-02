# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 原生 NPR 渲染后端实现：使用 EEVEE 5.3 原生光照求值与 LightAccumulation。"""
from ..core import capabilities
from . import toon_build_npr53, toon_maps, toon_outline, toon_surface

_EEVEE53_DEFAULT_TRUE = (
    'use_shadows',
    'use_volume_custom_range',
    'use_taa_reprojection',
)
_EEVEE53_FAST_TOGGLES = ('use_raytracing', 'use_fast_gi')


class NPR53Backend:
    name = 'npr53'
    implemented = True

    def is_available(self, caps=None) -> bool:
        rep = caps if caps is not None else capabilities.probe()
        return bool(rep.get('has_npr_nodes_53'))

    def ensure_available(self, caps=None, bpy_module=None):
        rep = caps if caps is not None else capabilities.probe(bpy_module)
        if not self.is_available(rep):
            missing = ', '.join(rep.get('missing_npr_nodes_53') or capabilities.NPR53_REQUIRED_NODES)
            raise RuntimeError(f'Blender 5.3 原生 NPR 渲染后端不可用，缺少节点类型: {missing}')
        toon_build_npr53.ensure_npr53_nodes(bpy_module)
        return rep

    def build_core(self, name=None, reuse_existing=True):
        if name is None:
            return toon_build_npr53.build(reuse_existing=reuse_existing)
        return toon_build_npr53.build(name=name, reuse_existing=reuse_existing)

    def build_maps(self, name=None, reuse_existing=True):
        if name is None:
            return toon_maps.build(reuse_existing=reuse_existing)
        return toon_maps.build(name=name, reuse_existing=reuse_existing)

    def build_outline(self, owner, name=None):
        if name is None:
            return toon_outline.shader_group(owner)
        return toon_outline.shader_group(owner, name=name)

    def ensure_groups(self, owner):
        return toon_surface.core_groups(
            owner,
            core_builder=toon_build_npr53.build,
            backend_tag=self.name,
        )

    @staticmethod
    def apply_surface_render_state(
        mat,
        blend_method,
        backface_culling,
        *,
        screen_refraction=None,
        transparency_overlap=None,
    ):
        """Blender 5.3 优先使用 surface_render_method，同时兼容旧 blend_method 属性。"""
        mat.use_backface_culling = bool(backface_culling)
        if hasattr(mat, 'surface_render_method'):
            mat.surface_render_method = 'BLENDED' if blend_method in ('BLEND', 'BLENDED') else 'DITHERED'
            applied = mat.surface_render_method
        elif hasattr(mat, 'blend_method'):
            mat.blend_method = blend_method
            applied = mat.blend_method
        else:
            applied = str(blend_method)
        if screen_refraction is not None and hasattr(mat, 'use_screen_refraction'):
            mat.use_screen_refraction = bool(screen_refraction)
        if transparency_overlap is not None and hasattr(mat, 'use_transparency_overlap'):
            mat.use_transparency_overlap = bool(transparency_overlap)
        return applied

    @staticmethod
    def get_surface_blend_mode(mat):
        if hasattr(mat, 'surface_render_method'):
            return mat.surface_render_method
        if hasattr(mat, 'blend_method'):
            return mat.blend_method
        return 'DITHERED'

    @staticmethod
    def configure_sun_shadow(sun_data, *, angle=0.055):
        """为 Blender 5.3 Sun 光源开启 PCF + 抖动抗锯齿阴影。"""
        if sun_data is None:
            return
        if angle is not None and hasattr(sun_data, 'angle'):
            sun_data.angle = float(angle)
        for attr, val in (
            ('shadow_filter_radius', 2.5),
            ('shadow_maximum_resolution', 0.0005),
            ('use_shadow_jitter', True),
            ('shadow_jitter_overblur', 25.0),
        ):
            if hasattr(sun_data, attr):
                setattr(sun_data, attr, val)

    @staticmethod
    def configure_eevee(scene, *, fast_mode=False, init_defaults=False, enable_raytracing=False):
        """配置 Blender 5.3 EEVEE（仅操作 5.3 存在的属性，纯卡通 Emission 默认关闭高开销 RT/GI）。"""
        e = scene.eevee
        if init_defaults:
            for attr in _EEVEE53_DEFAULT_TRUE:
                if hasattr(e, attr):
                    setattr(e, attr, True)
            for attr in _EEVEE53_FAST_TOGGLES:
                if hasattr(e, attr):
                    setattr(e, attr, bool(enable_raytracing))
            if hasattr(e, 'fast_gi_quality'):
                e.fast_gi_quality = 0.0
            for attr, val in (
                ('shadow_pool_size', '1024'),
                ('shadow_ray_count', 1),
                ('shadow_step_count', 8),
                ('shadow_resolution_scale', 1.0),
                ('use_shadow_jitter_viewport', False),
            ):
                if hasattr(e, attr):
                    setattr(e, attr, val)
            return
        flag = bool(enable_raytracing) and not bool(fast_mode)
        for attr in _EEVEE53_FAST_TOGGLES:
            if hasattr(e, attr):
                setattr(e, attr, flag)
        if hasattr(e, 'shadow_ray_count'):
            e.shadow_ray_count = 1
        if hasattr(e, 'shadow_step_count'):
            e.shadow_step_count = 6 if fast_mode else 8
