# SPDX-License-Identifier: GPL-3.0-or-later
"""仿ZZZ渲染: user imports PMX, chooses material folder, clicks render."""
bl_info = {
    'name': '仿ZZZ渲染 · MMD',
    'author': 'Teyvat0',
    'version': (0, 7, 0),
    'blender': (4, 4, 0),
    'location': '3D View > Sidebar > 仿ZZZ渲染',
    'description': '无角色白名单：游戏资源/纯PMX双模式，一键配置可选低面数舞台、16:9构图/景深、灯光氛围与MMD 60fps舞蹈倍帧',
    'category': 'Material',
    'warning': 'Requires MMD Tools; Goo 4.4 backend active now, Blender 5.3 native NPR arrives in v0.8 (other versions can scan & edit mappings)',
}


def register():
    from . import ui
    ui.register()


def unregister():
    from . import ui
    ui.unregister()
