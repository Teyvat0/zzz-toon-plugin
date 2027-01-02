# SPDX-License-Identifier: GPL-3.0-or-later
"""MMD Tools 运行时探测辅助，解除 mmd_adapter 与 native_split 之间的循环导入。"""
import importlib
import sys
import bpy


def indexed_children():
    """一次性建立父子索引。Object.children 每次都会遍历整个文件，不能在递归中读取。"""
    objects = getattr(getattr(bpy, 'data', None), 'objects', None)
    if not objects:
        return None
    by_parent = {}
    for obj in objects:
        parent = obj.parent
        if parent is not None:
            by_parent.setdefault(parent.as_pointer(), []).append(obj)
    # 只在本次查询内使用，禁止跨撤销或文件加载持有 RNA 引用。
    return lambda obj: by_parent.get(obj.as_pointer(), ())


def native():
    names = [n for n in sys.modules if n == 'mmd_tools' or n.endswith('.mmd_tools')]
    names += [n for n in bpy.context.preferences.addons.keys() if n == 'mmd_tools' or n.endswith('.mmd_tools')]
    for name in dict.fromkeys(names):
        mod = importlib.import_module(name)
        if hasattr(bpy.types.PoseBone, 'mmd_bone'):
            model_cls = importlib.import_module(name + '.core.model').Model
            try:
                fn_mat = importlib.import_module(name + '.core.material').FnMaterial
                utils_mod = importlib.import_module(name + '.utils')
                has_ops = hasattr(bpy.ops, 'mmd_tools') and hasattr(bpy.ops.mmd_tools, 'separate_by_materials')
            except Exception as exc:
                raise RuntimeError('当前 MMD Tools 版本接口不兼容，请更新至 Blender 4.x 适配版: ' + str(exc)) from exc
            if not (hasattr(model_cls, 'findRoot') and hasattr(utils_mod, 'separateByMaterials') and fn_mat and has_ops):
                raise RuntimeError('当前 MMD Tools 缺少必需接口（findRoot / FnMaterial / separate_by_materials）')
            return mod, model_cls
    raise RuntimeError('请先安装并启用 MMD Tools，再自行导入 PMX（推荐保留日文骨名、DISPLAY、PHYSICS）')
