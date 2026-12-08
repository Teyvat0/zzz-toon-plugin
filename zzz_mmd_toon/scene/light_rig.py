# SPDX-License-Identifier: GPL-3.0-or-later
"""舞台阴影日光同步辅助，消除 lighting 与 stage 之间的循环导入。"""


def sync_shadow_sun_target(scene, main_sun, *, create_constraint=True):
    """Keep stage shadow sun rotation synced when the main light changes."""
    if not scene or main_sun is None:
        return
    for ob in scene.objects:
        if ob.get('zzz_stage_role') == 'shadow_sun' and ob.type == 'LIGHT':
            con = ob.constraints.get('ZZZ_FollowMainSun')
            if con is None and create_constraint:
                con = ob.constraints.new('COPY_ROTATION')
                con.name = 'ZZZ_FollowMainSun'
            if con is not None:
                con.target = main_sun
            ob.rotation_euler = tuple(main_sun.rotation_euler)
