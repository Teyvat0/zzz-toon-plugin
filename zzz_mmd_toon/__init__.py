# SPDX-License-Identifier: GPL-3.0-or-later
"""仿ZZZ渲染: user imports PMX, chooses material folder, clicks render."""
bl_info = {
    'name': '仿ZZZ渲染 · MMD',
    'author': 'Teyvat0',
    'version': (0, 8, 0),
    'blender': (4, 4, 0),
    'location': '3D View > Sidebar > 仿ZZZ渲染',
    'description': '无角色白名单：Blender 5.3 原生 NPR，游戏资源/纯PMX双模式，含丝袜/武器/特效校准、舞台构图与60fps倍帧',
    'category': 'Material',
    'warning': 'Requires MMD Tools; built for Blender 5.3 native NPR (Goo 4.4 backend frozen at v0.7; other versions can scan & edit mappings)',
}


def register():
    from . import ui
    ui.register()


def unregister():
    from . import ui
    ui.unregister()
