# SPDX-License-Identifier: GPL-3.0-or-later
"""仿ZZZ渲染: user imports PMX, chooses material folder, clicks render."""
bl_info = {
    'name': '仿ZZZ渲染 · MMD',
    'author': 'Teyvat0',
    'version': (0, 9, 7, 1),
    'blender': (5, 3, 0),
    'location': '3D View > Sidebar > 仿ZZZ渲染',
    'description': '无角色白名单：Blender 5.3 原生 NPR，游戏资源/纯PMX双模式，含丝袜/武器/特效校准、舞台构图与60fps倍帧',
    'category': 'Material',
    'warning': '需要已启用的 MMD Tools；基于 Blender 5.3 原生 NPR 管线构建',
}


def register():
    from . import ui
    ui.register()


def unregister():
    from . import ui
    ui.unregister()
