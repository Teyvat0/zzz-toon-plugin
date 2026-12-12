# SPDX-License-Identifier: GPL-3.0-or-later
"""两个仓库共享着色器源码的同步校验。

插件内置一份运行时构建器，独立着色器仓也有一份。两份必须逐字节一致，
否则「Release 里的 .blend」和「插件运行时生成的节点树」会悄悄分叉。

着色器仓不在同一磁盘时跳过（CI 里通常没有），并可用 ZZZ_SHADER_REPO 指定。
"""
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PAIRS = (
    ('zzz_mmd_toon/shader/toon_build_npr53.py', 'zzz_toon/toon_build.py'),
    ('zzz_mmd_toon/shader/toon_maps.py', 'zzz_toon/toon_maps.py'),
    ('zzz_mmd_toon/shader/toon_outline.py', 'zzz_toon/toon_outline.py'),
)


def shader_repo():
    env = os.environ.get('ZZZ_SHADER_REPO')
    if env:
        return Path(env)
    for sibling in (ROOT.parent / 'zzz-toon-shader',
                    ROOT.parents[1] / '8_新着色器' / 'zzz-toon-shader'):
        if (sibling / 'zzz_toon').is_dir():
            return sibling
    return None


def _inputs(path):
    text = Path(path).read_text(encoding='utf-8')
    body = re.search(r'INPUTS = \[(.*?)\n\]', text, re.S).group(1)
    return re.findall(r"\('([^']+)', '([^']+)', '([^']+)', ([^,]+), ([^,]+), ([^,)]+)", body)


@unittest.skipUnless(shader_repo() is not None, 'shader repo not available (set ZZZ_SHADER_REPO)')
class ShaderSync(unittest.TestCase):
    def test_shared_files_are_byte_identical(self):
        repo = shader_repo()
        for plugin_rel, shader_rel in PAIRS:
            plugin = (ROOT / plugin_rel).read_bytes()
            shader = (repo / shader_rel).read_bytes()
            self.assertEqual(plugin, shader, f'{plugin_rel} 与着色器仓 {shader_rel} 已分叉')

    def test_core_public_contract_matches(self):
        repo = shader_repo()
        self.assertEqual(_inputs(ROOT / 'zzz_mmd_toon/shader/toon_core.py'),
                         _inputs(repo / 'zzz_toon/toon_core.py'))


if __name__ == '__main__':
    unittest.main()
