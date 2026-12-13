# SPDX-License-Identifier: GPL-3.0-or-later
"""Legacy source remains unchanged, and a registered copy retains stable identity."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT)]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon import workflow
from zzz_mmd_toon.core import characters, validation


def opened(path):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    return bpy.context.scene


def main(destination, *sources):
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    mmd_tools.register()
    zzz_mmd_toon.register()
    for input_name in sources:
        source = Path(input_name).resolve()
        original_sha = sha256(source.read_bytes()).hexdigest()
        scene = opened(source)
        assert characters.REGISTRY not in scene
        member, = characters.list_characters(scene)
        assert not member.error and characters.REGISTRY not in scene
        old_run = json.loads(member.root['zzz_run'])
        auto = scene.get('zzz_look_profiles')
        target = destination / (old_run['version'] + '.blend')
        result = workflow.upgrade_character_scene(bpy.context, target)
        assert Path(result['checkpoint']['path']).is_file()
        assert result['char_id'] == member.char_id
        for _ in range(2):
            scene = opened(target)
            after, = characters.list_characters(scene)
            assert (after.char_id, after.owner, after.revision, after.error) == (old_run['owner'], old_run['owner'], 1, '')
            assert json.loads(after.root['zzz_run']) == old_run and scene.get('zzz_look_profiles') == auto
            assert validation.configured_graph_matches(scene, authored=True)
        after.root.name = 'Renamed after migration'
        assert characters.resolve_character(scene, after.char_id).root == after.root
        assert sha256(source.read_bytes()).hexdigest() == original_sha
        print('W1_MIGRATION', old_run['version'], after.char_id, 'source intact; two reopens; renamed root resolved', flush=True)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
