# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 原生 NPR 渲染后端预留插槽（v0.8 正式接入，v0.7 不做降级着色）。"""
from ..core import capabilities


class NPR53Backend:
    name = 'npr53'
    implemented = False

    def nodes_detected(self, caps=None) -> bool:
        rep = caps if caps is not None else capabilities.probe()
        return bool(rep.get('has_npr_nodes_53'))

    def is_available(self, caps=None) -> bool:
        # v0.7 战略约定：不写临时 ShaderToRGB 降级着色器，等待 v0.8 一步到位接入 5.3 原生 NPR。
        return False

    def ensure_available(self, caps=None):
        rep = caps if caps is not None else capabilities.probe()
        if self.nodes_detected(rep):
            raise RuntimeError(
                '已检测到 Blender 5.3 原生 NPR 节点，将在 v0.8 正式接入渲染管线；'
                '当前 v0.7 开放安装、扫描与映射编辑，暂不执行渲染。'
            )
        raise RuntimeError(
            '当前环境未检测到 Blender 5.3 原生 NPR 节点，且 v0.8 原生 NPR 后端尚未启用。'
        )
