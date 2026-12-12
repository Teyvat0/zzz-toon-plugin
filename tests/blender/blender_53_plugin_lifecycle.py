# SPDX-License-Identifier: GPL-3.0-or-later
"""Add-on lifecycle: register -> load a file -> unregister -> register again.

Run from the repository root with::

    "C:/MMD/blender/blender-5.3.0-windows-x64/blender.exe" -b --factory-startup \
        --python tests/blender/blender_53_plugin_lifecycle.py

No MMD model, resource folder or MMD Tools registration is needed. Blender drops
every non-persistent load handler when a file is opened, so this script proves
the slot-highlight clear hook survives a load, actually clears the highlight,
and that unregister() still succeeds afterwards.
"""
import os
import sys
import tempfile
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [os.environ.get('ZZZ_PLUGIN_ROOT') or str(ROOT), str(ROOT / 'tests')]
import zzz_mmd_toon  # noqa: E402
from zzz_mmd_toon.ui import slot_highlight, _hook, _unhook  # noqa: E402
from zzz_mmd_toon.shader import viewport_preview  # noqa: E402


def hooks():
    return {
        'load_pre': slot_highlight.clear_on_load in bpy.app.handlers.load_pre,
        'anim_pre': viewport_preview.playback_begin in bpy.app.handlers.animation_playback_pre,
        'anim_post': viewport_preview.playback_end in bpy.app.handlers.animation_playback_post,
        'load_post': viewport_preview.reset_playback in bpy.app.handlers.load_post,
    }


def counts():
    return {
        'load_pre': bpy.app.handlers.load_pre.count(slot_highlight.clear_on_load),
        'anim_pre': bpy.app.handlers.animation_playback_pre.count(viewport_preview.playback_begin),
        'anim_post': bpy.app.handlers.animation_playback_post.count(viewport_preview.playback_end),
        'load_post': bpy.app.handlers.load_post.count(viewport_preview.reset_playback),
    }


def main():
    # The hook helper itself must be idempotent and tolerant of a second removal.
    probe = lambda *_args: None  # noqa: E731
    scratch = []
    _hook(scratch, probe)
    _hook(scratch, probe)
    assert scratch == [probe], scratch
    _unhook(scratch, probe)
    _unhook(scratch, probe)
    assert scratch == [], scratch

    zzz_mmd_toon.register()
    assert all(hooks().values()), hooks()
    assert set(counts().values()) == {1}, counts()
    assert hasattr(bpy.types.Scene, 'zzz_toon')

    # test_outputs/ is gitignored; a sandboxed TEMP is not always writable.
    scratch = ROOT / 'test_outputs' / 'lifecycle'
    scratch.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=scratch)) / 'lifecycle.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False)
    # Pretend the user highlighted a slot in the old file.
    slot_highlight._target = (bpy.context.scene.as_pointer(), 12345)
    slot_highlight._cache = (1, None, [])
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)

    state = hooks()
    assert all(state.values()), state
    assert set(counts().values()) == {1}, counts()
    assert slot_highlight._target is None, slot_highlight._target
    assert slot_highlight._cache is None, slot_highlight._cache

    zzz_mmd_toon.unregister()
    assert not hasattr(bpy.types.Scene, 'zzz_toon')
    assert not any(hooks().values()), hooks()

    zzz_mmd_toon.register()
    assert all(hooks().values()), hooks()
    assert set(counts().values()) == {1}, counts()
    zzz_mmd_toon.unregister()
    print('LIFECYCLE_OK', state)


if __name__ == '__main__':
    main()
