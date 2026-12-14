# SPDX-License-Identifier: GPL-3.0-or-later
"""舞台阴影日光同步辅助，消除 lighting 与 stage 之间的循环导入。"""


def sync_shadow_sun_target(scene, main_sun, *, previous_sun=None, create_constraint=True):
    """Keep stage shadow sun rotation and Blender 5.3 diffuse_factor synced when the main light changes."""
    if not scene or main_sun is None:
        return
    has_shadow_sun = False
    active_shadow_sun = False
    for ob in scene.objects:
        if ob.get('zzz_stage_role') == 'shadow_sun' and ob.type == 'LIGHT':
            has_shadow_sun = True
            if (not getattr(ob, 'hide_render', False)
                    and float(getattr(getattr(ob, 'data', None), 'energy', 1.0)) > 0.001):
                active_shadow_sun = True
            con = ob.constraints.get('ZZZ_FollowMainSun')
            if con is None and create_constraint:
                con = ob.constraints.new('COPY_ROTATION')
                con.name = 'ZZZ_FollowMainSun'
            if con is not None:
                con.target = main_sun
            ob.rotation_euler = tuple(main_sun.rotation_euler)
    if not has_shadow_sun or previous_sun is None or previous_sun == main_sun:
        return
    # 有舞台阴影太阳时切换主光：先恢复旧主光 diffuse_factor；仅当阴影太阳实际启用时才压低新主光避免双太阳叠光。
    if 'zzz_prev_diffuse_factor' in previous_sun:
        if getattr(previous_sun, 'data', None) is not None and hasattr(previous_sun.data, 'diffuse_factor'):
            previous_sun.data.diffuse_factor = float(previous_sun['zzz_prev_diffuse_factor'])
        del previous_sun['zzz_prev_diffuse_factor']
    if active_shadow_sun and getattr(main_sun, 'data', None) is not None and hasattr(main_sun.data, 'diffuse_factor'):
        if 'zzz_prev_diffuse_factor' not in main_sun:
            main_sun['zzz_prev_diffuse_factor'] = float(main_sun.data.diffuse_factor)
        main_sun.data.diffuse_factor = 0.0
