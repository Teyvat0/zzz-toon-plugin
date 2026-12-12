# SPDX-License-Identifier: GPL-3.0-or-later
"""按分组保留最近 N 次运行，删掉 test_outputs/ 里的过期产物。

用法（默认只打印计划，不动磁盘）::

    python tests/tools/prune_test_outputs.py
    python tests/tools/prune_test_outputs.py --keep 2 --yes
    python tests/tools/prune_test_outputs.py --root "D:/project/test_outputs"

识别两类运行目录名（其余目录不动）：

    <kind>_<YYYYmmdd>_<HHMMSS>       端到端运行，按 <kind> 分组
    GAME_JSON_<8位随机>             重扫运行，按模式分组
    PMX_STYLIZED_<8位随机>

每次端到端都会留下 30–56 MB（含 00/01 回退 .blend），长期不清理会到 GB 级。
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MB = 1 << 20
RUN_PATTERNS = (
    re.compile(r'^(?P<group>.+)_\d{8}_\d{6}$'),
    re.compile(r'^(?P<group>GAME_JSON|PMX_STYLIZED)_[a-z0-9]{8}$'),
)


def group_of(name):
    for pattern in RUN_PATTERNS:
        found = pattern.match(name)
        if found:
            return found.group('group')
    return None


def directory_size(path):
    total = 0
    for item in path.rglob('*'):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def plan(root, keep):
    groups = {}
    for path in sorted(p for p in root.rglob('*') if p.is_dir()):
        group = group_of(path.name)
        if group is None:
            continue
        # 只收最外层运行目录：父目录本身不是运行目录。
        if group_of(path.parent.name) is not None:
            continue
        key = '%s/%s' % (path.parent.name, group)
        groups.setdefault(key, []).append(path)
    doomed = []
    for key, paths in sorted(groups.items()):
        paths.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        for path in paths[keep:]:
            doomed.append((key, path))
    return doomed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', default=str(ROOT / 'test_outputs'))
    parser.add_argument('--keep', type=int, default=3, help='每组保留最近 N 次（默认 3）')
    parser.add_argument('--yes', action='store_true', help='真正删除；缺省只打印')
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        raise SystemExit('not a directory: %s' % root)
    doomed = plan(root, max(0, args.keep))
    if not doomed:
        print('nothing to prune under %s' % root)
        return 0
    freed = 0
    for key, path in doomed:
        size = directory_size(path)
        freed += size
        print('%s  %8.1f MB  %s' % ('delete' if args.yes else 'would delete', size / MB, path))
        if args.yes:
            shutil.rmtree(path, ignore_errors=True)
    print('%s %d director(ies), %.1f MB' % ('deleted' if args.yes else 'would free',
                                            len(doomed), freed / MB))
    return 0


if __name__ == '__main__':
    sys.exit(main())
