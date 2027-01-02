# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 5.3 实测金属遮罩写入、打包和保存重开。以出厂设置运行。"""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import bpy
import numpy as np

sys.path.insert(0, os.environ.get('ZZZ_PLUGIN_ROOT') or str(Path(__file__).resolve().parents[2]))
from zzz_mmd_toon.mapping import pmx_surface_detect as detect


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    mat = bpy.data.materials.new('test')
    mat.use_nodes = True
    cube.data.materials.append(mat)
    tex = mat.node_tree.nodes.new('ShaderNodeTexImage')
    tex.image = bpy.data.images.new('source', width=32, height=32)
    expected = np.zeros((32, 32), dtype=np.float32)
    expected[4:12, 2:15] = 1
    expected[12:16, 2:15] = .5
    with patch.object(detect, 'detect_metal_islands_numpy', return_value=(expected, {})):
        image, stats = detect.build_pmx_metal_mask_image([cube], mat, 'test')
    assert image is not None and image.packed_file and image.packed_file.size, stats
    name = image.name
    image.use_fake_user = True
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / 'mask.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False)
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
        loaded = bpy.data.images[name]
        assert loaded.packed_file and loaded.colorspace_settings.name == 'Non-Color'
        pixels, _, _ = detect._image_pixels_rgba(loaded)
        np.testing.assert_allclose(pixels[..., 0], expected, atol=1 / 255)
    print('METAL_MASK_PACK_REOPEN_OK', flush=True)


if __name__ == '__main__':
    main()
