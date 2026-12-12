# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with a configured test blend as the sole argument after --."""
import json
from pathlib import Path
import sys
import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import testenv

sys.path.append(str(testenv.mmd_parent()))
import mmd_tools
import zzz_mmd_toon
from zzz_mmd_toon.core import dependencies, validation
from zzz_mmd_toon.shader import viewport_preview


def main(path):
    mmd_tools.register()
    zzz_mmd_toon.register()
    bpy.ops.wm.open_mainfile(filepath=str(Path(path).resolve()), load_ui=False)
    scene = bpy.context.scene
    settings = scene.zzz_toon
    root = next(ob for ob in scene.objects if ob.get('zzz_run'))
    baseline = json.loads(root['zzz_run'])
    parts = {int(ob['zzz_slot']): ob for ob in scene.objects if ob.type == 'MESH' and 'zzz_slot' in ob}
    skin = [ob for ob in parts.values() if any(
        mod.type == 'NODES' and mod.node_group and mod.node_group.get('zzz_role') == 'skin_smooth'
        for mod in ob.modifiers)]
    hair = next(ob for ob in parts.values() if ob.get('zzz_outline') and any(
        mat and mat.get('preview_role') == 'hair' for mat in ob.data.materials))

    def evaluated(ob):
        return ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data

    def eye_flag():
        return evaluated(hair).attributes[viewport_preview.EYE_ENABLED].data[0].value

    def skin_vertices():
        return sum(len(evaluated(ob).vertices) for ob in skin)

    images_before = {im.name_full for im in dependencies.active_images(parts)}
    settings.viewport_eye_preview = False
    assert eye_flag() == 0.
    settings.viewport_eye_preview = True
    assert eye_flag() == 1.
    settings.skin_smooth = True
    settings.fast_preview = True
    before = skin_vertices()
    viewport_preview.playback_begin(scene)
    during = skin_vertices()
    viewport_preview.playback_end(scene)
    after = skin_vertices()
    assert before > during and after == before, (before, during, after)
    assert validation.mesh_state(parts) == baseline['mesh']
    assert validation.shader_state(parts) == baseline['shader']
    assert images_before == {im.name_full for im in dependencies._active_images(parts)}

    # 重复配置必须原地替换视口眼区写入器，不得叠加节点或节点组。
    tree = bpy.data.node_groups['ZZZ_LightHead']
    keeper = {name: bpy.data.objects[name] for name in ('HeadCenter', 'HeadForward', 'HeadRight')}
    eye_parts = [ob for ob in parts.values() if not ob.hide_render and any(
        mat and mat.get('preview_role') == 'eye' for mat in ob.data.materials)]

    def eye_writers():
        return [node for node in tree.nodes
                if node.type == 'GROUP' and node.label == viewport_preview.EYE_NODE_LABEL]

    def eye_groups():
        return [group for group in bpy.data.node_groups
                if group.name.startswith(viewport_preview.EYE_GROUP_NAME)]

    assert len(eye_writers()) == 1 and len(eye_groups()) == 1, (len(eye_writers()), len(eye_groups()))
    assert viewport_preview.configure_eye_attributes(tree, scene, keeper, eye_parts) is True
    bpy.context.view_layer.update()
    assert len(eye_writers()) == 1 and len(eye_groups()) == 1, (len(eye_writers()), len(eye_groups()))
    assert eye_flag() == 1.
    print('PREVIEW_OK', baseline['mode'], before, during, after)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])

