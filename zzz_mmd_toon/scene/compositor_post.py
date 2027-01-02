# SPDX-License-Identifier: GPL-3.0-or-later
"""合成后期链（Blender 5.3）：纯数学程序化 3D LUT（1024×32）与 4 层宽核 / 经典 3 级多尺度金字塔 Bloom。"""
from __future__ import annotations

import json
import struct
from pathlib import Path
import bpy
from ..core import node_layout

try:
    import numpy as np
except ImportError:
    np = None

LUT_GROUP = 'ZZZ_ToneLUT'
BLOOM_GROUP = 'ZZZ_MultiBloom'
LUT_SIZE = 32
LUT_WIDTH = LUT_SIZE * LUT_SIZE
LUT_HEIGHT = LUT_SIZE
LOG_MIN = -8.0
LOG_MAX = 4.5
VERSION = '11'

_EDITABLE_LUT = json.dumps({
    'Strength': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    'Exposure': {'type': 'FLOAT', 'min': 0.1, 'max': 4.0},
    'Contrast': {'type': 'FLOAT', 'min': 0.5, 'max': 2.0},
    'Mode': {'type': 'FLOAT', 'min': 0.0, 'max': 2.0},
}, sort_keys=True)

_EDITABLE_BLOOM = json.dumps({
    'Enabled': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    'Mode': {'type': 'FLOAT', 'min': 0.0, 'max': 1.0},
    'Threshold': {'type': 'FLOAT', 'min': 0.0, 'max': 10.0},
    'Intensity': {'type': 'FLOAT', 'min': 0.0, 'max': 3.0},
    'Radius': {'type': 'FLOAT', 'min': 0.25, 'max': 2.5},
    'SoftGlow': {'type': 'FLOAT', 'min': 0.0, 'max': 2.0},
    'Tint': {'type': 'RGBA', 'min': 0.0, 'max': 1.0},
}, sort_keys=True)


def builtin_lut_rgba(size=LUT_SIZE):
    """纯 NumPy 生成 1024×32 浮点 RGBA LUT，柔和肩部保留高光与 HDR 自发光空间。"""
    if np is None:
        raise RuntimeError('内置 3D LUT 生成需要 NumPy 支持')
    axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
    g_grid, b_grid, r_grid = np.meshgrid(axis, axis, axis, indexing='ij')

    def _decode_log2(u):
        return np.where(u <= 1e-6, 0.0, np.power(2.0, LOG_MIN + u * (LOG_MAX - LOG_MIN))).astype(np.float32)

    r_lin = _decode_log2(r_grid)
    g_lin = _decode_log2(g_grid)
    b_lin = _decode_log2(b_grid)

    # 独立标定的无色偏 Filmic 分式主曲线（适配 Standard 视图变换 + 合成器 Contrast=1.12 + 4 层 Bloom）：
    # 暗部清澈(0.05->0.050, +C1.12=0.043)、18%中灰锚定(0.18->0.184)、亮部肤色通透防死白(0.85->0.728, +C=0.861)、
    # 纯白漫反射留出 Bloom 裕量不硬裁切(1.0->0.807, +C=0.966)、高光肩部保留 HDR 空间供 4 层 Bloom(2.0->1.11, 22.6->1.44)
    def _filmic(x):
        return (x * (1.46 * x + 0.96)) / (x * (1.00 * x + 1.02) + 0.98)

    r_out = _filmic(r_lin)
    g_out = _filmic(g_lin)
    b_out = _filmic(b_lin)

    # 中灰适度通透提纯 + 暗部零噪点保护 + 高光柔和向白消色（避免高 HDR 高光/自发光偏黄断层）
    lum = 0.2126 * r_out + 0.7152 * g_out + 0.0722 * b_out
    mid_env = np.clip((lum - 0.03) / 0.12, 0.0, 1.0) * np.clip((0.92 - lum) / 0.55, 0.0, 1.0)
    hi_desat = np.clip((lum - 0.85) / 1.40, 0.0, 0.35)
    sat_boost = 1.0 + 0.055 * mid_env - hi_desat
    r_sat = np.maximum(0.0, lum + (r_out - lum) * sat_boost)
    g_sat = np.maximum(0.0, lum + (g_out - lum) * sat_boost)
    b_sat = np.maximum(0.0, lum + (b_out - lum) * sat_boost)

    # 肤色亮部清透度微校：仅在暖调亮肤色区(R > G 且中亮区)微收闷黄感，严格保持中性灰轴 R==G==B 无偏色
    warm_gap = np.clip((r_sat - g_sat) / np.maximum(lum, 1e-4), 0.0, 0.6)
    skin_lum_gate = np.clip((lum - 0.22) / 0.18, 0.0, 1.0) * np.clip((0.92 - lum) / 0.25, 0.0, 1.0)
    skin_clean = warm_gap * skin_lum_gate
    b_fin = b_sat + 0.035 * skin_clean * np.maximum(0.0, r_sat - b_sat)
    r_fin = r_sat
    g_fin = g_sat

    rgba = np.ones((size, size, size, 4), dtype=np.float32)
    rgba[..., 0] = r_fin
    rgba[..., 1] = g_fin
    rgba[..., 2] = b_fin
    return rgba.reshape(size, size * size, 4)


def read_dds_rgba(filepath):
    """纯 Python 解析 1024×32 非压缩 DDS (RGBA16F / RGBA32F / RGBA8)，返回底向顶 float32 数组。"""
    if np is None:
        raise RuntimeError('读取 DDS 需要 NumPy 支持')
    data = Path(filepath).read_bytes()
    if len(data) < 128 or data[:4] != b'DDS ':
        raise ValueError('不是有效的 DDS 文件: ' + str(filepath))
    dw_size, _flags, height, width = struct.unpack_from('<4I', data, 4)
    if dw_size != 124:
        raise ValueError('DDS 头大小异常: ' + str(dw_size))
    if (width, height) != (LUT_WIDTH, LUT_HEIGHT):
        raise ValueError(f'LUT 尺寸必须是 {LUT_WIDTH}×{LUT_HEIGHT}，当前为 {width}×{height}')
    pf_flags, pf_fourcc, pf_bitcount = struct.unpack_from('<I4sI', data, 80)
    pf_rmask, _pf_gmask, pf_bmask, _pf_amask = struct.unpack_from('<4I', data, 92)
    offset = 128
    pixel_fmt = None
    swap_rb = False
    if pf_fourcc == b'DX10':
        if len(data) < 148:
            raise ValueError('DDS DX10 扩展头不完整')
        dxgi_format = struct.unpack_from('<I', data, 128)[0]
        offset = 148
        if dxgi_format == 10:
            pixel_fmt = ('<f2', 8)
        elif dxgi_format == 2:
            pixel_fmt = ('<f4', 16)
        elif dxgi_format == 28:
            pixel_fmt = ('u1', 4)
        elif dxgi_format == 87:
            pixel_fmt = ('u1', 4)
            swap_rb = True
        else:
            raise ValueError(f'不支持的 DXGI 格式 ({dxgi_format})，仅支持 RGBA16F/RGBA32F/RGBA8/BGRA8')
    elif pf_flags & 0x4:  # DDPF_FOURCC
        fourcc_int = struct.unpack('<I', pf_fourcc)[0]
        if fourcc_int == 113:
            pixel_fmt = ('<f2', 8)
        elif fourcc_int == 116:
            pixel_fmt = ('<f4', 16)
        else:
            raise ValueError('不支持的压缩/FourCC DDS 格式: ' + repr(pf_fourcc))
    elif (pf_flags & 0x40) and pf_bitcount == 32:  # DDPF_RGB + 32bit
        pixel_fmt = ('u1', 4)
        if pf_rmask == 0x00FF0000 and pf_bmask == 0x000000FF:
            swap_rb = True
    else:
        raise ValueError('不支持的未压缩 DDS 像素格式')

    dtype_str, bpp = pixel_fmt
    expected_bytes = width * height * bpp
    if len(data) < offset + expected_bytes:
        raise ValueError('DDS 像素数据截断')
    raw = data[offset:offset + expected_bytes]
    if dtype_str == 'u1':
        arr = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 255.0
    else:
        arr = np.frombuffer(raw, dtype=dtype_str).astype(np.float32)
    arr = arr.reshape(height, width, 4)
    if swap_rb:
        arr = arr[:, :, [2, 1, 0, 3]]
    # DirectX/Unity 1024×32 3D LUT DDS 的第 0 行对应 Green=0.0，与 Blender v=0 采样坐标直接对齐，不能翻转 Y 轴
    return np.ascontiguousarray(arr)


def _mark_lut_image(im, owner):
    im.colorspace_settings.name = 'Non-Color'
    im.alpha_mode = 'CHANNEL_PACKED'
    if owner:
        im['zzz_owner'] = owner
    im['zzz_owned'] = True


def builtin_lut_image(owner, size=LUT_SIZE):
    """获取或实时生成当前 owner 的打包程序化 EXR 3D LUT 图像。"""
    target_name = f'ZZZ_Builtin_LUT_{owner[:8]}' if owner else 'ZZZ_Builtin_LUT'
    for im in bpy.data.images:
        if (im.get('zzz_lut_builtin') and im.get('zzz_owner') == (owner or None)
                and im.get('zzz_lut_version') == VERSION
                and tuple(im.size) == (size * size, size) and im.packed_file):
            return im
    rgba = builtin_lut_rgba(size)
    im = bpy.data.images.new(target_name, size * size, size, alpha=True, float_buffer=True, is_data=True)
    im.file_format = 'OPEN_EXR'
    im.use_half_precision = False
    _mark_lut_image(im, owner)
    im['zzz_lut_builtin'] = True
    im['zzz_lut_version'] = VERSION
    im.pixels.foreach_set(rgba.ravel())
    im.update()
    im.pack()
    im.use_fake_user = True
    return im


def load_external_lut(filepath, owner):
    """安全加载并打包外部 1024×32 LUT（支持 .dds RGBA16F/32F/8、.exr、.png）。"""
    raw_path = str(filepath or '').strip()
    if raw_path and bpy is not None and hasattr(bpy, 'path'):
        raw_path = bpy.path.abspath(raw_path)
    path = Path(raw_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError('找不到自定义 LUT 文件: ' + str(path))
    ext = path.suffix.casefold()
    if ext == '.dds':
        rgba = read_dds_rgba(path)
        im = bpy.data.images.new('ZZZ_External_LUT_' + path.stem, LUT_WIDTH, LUT_HEIGHT,
                                 alpha=True, float_buffer=True, is_data=True)
        im.file_format = 'OPEN_EXR'
        im.use_half_precision = False
        _mark_lut_image(im, owner)
        im.pixels.foreach_set(rgba.ravel())
        im.update()
        im.pack()
    else:
        im = bpy.data.images.load(str(path), check_existing=False)
        if tuple(im.size) != (LUT_WIDTH, LUT_HEIGHT):
            w, h = im.size[0], im.size[1]
            bpy.data.images.remove(im)
            raise ValueError(f'自定义 LUT 尺寸必须是 {LUT_WIDTH}×{LUT_HEIGHT}，当前为 {w}×{h}')
        _mark_lut_image(im, owner)
        im.pack()
    im['zzz_lut_external'] = True
    im.use_fake_user = True
    return im


def is_comp_v5():
    """检测是否处于 Blender 5.x 合成器节点体系（CompositorNodeMath 已移除）。"""
    return not hasattr(bpy.types, 'CompositorNodeMath')


def math_node(tree, op, a=None, b=None, c=None, clamp=False):
    node = tree.nodes.new('ShaderNodeMath' if is_comp_v5() else 'CompositorNodeMath')
    node.operation = op
    node.use_clamp = clamp
    for idx, val in enumerate((a, b, c)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            node.inputs[idx].default_value = val
        else:
            tree.links.new(val, node.inputs[idx])
    return node.outputs[0]


def _m(tree, op, a=None, b=None, c=None, clamp=False):
    return math_node(tree, op, a=a, b=b, c=c, clamp=clamp)


def mix_rgb_node(tree, blend_type, fac, a, b):
    if is_comp_v5():
        node = tree.nodes.new('ShaderNodeMix')
        node.data_type = 'RGBA'
        node.blend_type = blend_type
        fac_idx, a_idx, b_idx, out_idx = 0, 6, 7, 2
    else:
        node = tree.nodes.new('CompositorNodeMixRGB')
        node.blend_type = blend_type
        fac_idx, a_idx, b_idx, out_idx = 0, 1, 2, 0
    if isinstance(fac, (int, float)):
        node.inputs[fac_idx].default_value = float(fac)
    else:
        tree.links.new(fac, node.inputs[fac_idx])
    for idx, val in ((a_idx, a), (b_idx, b)):
        if isinstance(val, (int, float)):
            f = float(val)
            node.inputs[idx].default_value = (f, f, f, 1.0)
        elif isinstance(val, tuple):
            node.inputs[idx].default_value = val
        else:
            tree.links.new(val, node.inputs[idx])
    return node.outputs[out_idx]


def _mix_rgb(tree, blend_type, fac, a, b):
    return mix_rgb_node(tree, blend_type, fac, a, b)


def separate_xyz_node(tree):
    return tree.nodes.new('ShaderNodeSeparateXYZ' if is_comp_v5() else 'CompositorNodeSeparateXYZ')


def combine_xyz_node(tree):
    return tree.nodes.new('ShaderNodeCombineXYZ' if is_comp_v5() else 'CompositorNodeCombineXYZ')


def map_uv_node(tree, image_sock, uv_sock):
    mp = tree.nodes.new('CompositorNodeMapUV')
    if is_comp_v5():
        if 'Interpolation' in mp.inputs:
            mp.inputs['Interpolation'].default_value = 'Nearest'
    else:
        mp.filter_type = 'NEAREST'
    tree.links.new(image_sock, mp.inputs['Image'])
    tree.links.new(uv_sock, mp.inputs['UV'])
    return mp.outputs[0]


def scale_relative_node(tree, src_sock, scale_xy):
    sc = tree.nodes.new('CompositorNodeScale')
    if is_comp_v5():
        if 'Type' in sc.inputs:
            sc.inputs['Type'].default_value = 'Relative'
    else:
        sc.space = 'RELATIVE'
    sc.inputs['X'].default_value = scale_xy
    sc.inputs['Y'].default_value = scale_xy
    tree.links.new(src_sock, sc.inputs[0])
    return sc.outputs[0]


def blur_relative_node(tree, src_sock, factor_xy):
    blur = tree.nodes.new('CompositorNodeBlur')
    if is_comp_v5():
        if 'Type' in blur.inputs:
            blur.inputs['Type'].default_value = 'Fast Gaussian'
        rtp = tree.nodes.new('CompositorNodeRelativeToPixel')
        rtp.data_type = 'VECTOR'
        rtp.reference_dimension = 'PER_DIMENSION'
        dv = rtp.inputs[0].default_value
        vec_dim = len(dv) if hasattr(dv, '__len__') else 2
        val = float(factor_xy) * 0.01
        rtp.inputs[0].default_value = (val, val) if vec_dim == 2 else (val, val, 0.0)
        tree.links.new(src_sock, rtp.inputs[2])
        tree.links.new(rtp.outputs[1], blur.inputs['Size'])
    else:
        blur.filter_type = 'FAST_GAUSS'
        blur.use_relative = True
        blur.factor_x = factor_xy
        blur.factor_y = factor_xy
    tree.links.new(src_sock, blur.inputs[0])
    return blur.outputs[0]


def switch_color_node(tree, cond_sock, off_sock, on_sock, label=None):
    """Blender 5.3 真惰性条件切换节点（关闭分支零求值开销），旧版回退 Mix。"""
    if is_comp_v5() and hasattr(bpy.types, 'CompositorNodeSwitch'):
        sw = tree.nodes.new('CompositorNodeSwitch')
        if label:
            sw.label = label
        if isinstance(cond_sock, (int, float, bool)):
            sw.inputs['Switch'].default_value = bool(cond_sock)
        else:
            tree.links.new(cond_sock, sw.inputs['Switch'])
        for sock_name, val in (('Off', off_sock), ('On', on_sock)):
            if isinstance(val, tuple):
                sw.inputs[sock_name].default_value = val
            elif isinstance(val, (int, float)):
                f = float(val)
                sw.inputs[sock_name].default_value = (f, f, f, 1.0)
            else:
                tree.links.new(val, sw.inputs[sock_name])
        return sw.outputs['Image']
    return mix_rgb_node(tree, 'MIX', cond_sock, off_sock, on_sock)


def set_alpha_replace_node(tree, image_sock, alpha_sock, name='ZZZ_PreserveAlpha'):
    set_alpha = tree.nodes.new('CompositorNodeSetAlpha')
    set_alpha.name = name
    if is_comp_v5():
        if 'Type' in set_alpha.inputs:
            set_alpha.inputs['Type'].default_value = 'Replace Alpha'
    else:
        set_alpha.mode = 'REPLACE_ALPHA'
    tree.links.new(image_sock, set_alpha.inputs['Image'])
    tree.links.new(alpha_sock, set_alpha.inputs['Alpha'])
    return set_alpha


def _find_or_create_group(role, owner, version):
    if owner:
        for tree in bpy.data.node_groups:
            if (tree.bl_idname == 'CompositorNodeTree' and tree.get('zzz_role') == role
                    and tree.get('zzz_owner') == owner and tree.get('zzz_version') == version):
                return tree, True
    tree = bpy.data.node_groups.new(role, 'CompositorNodeTree')
    tree['zzz_version'] = version
    tree['zzz_role'] = role
    if owner:
        tree['zzz_owner'] = owner
    return tree, False


def external_lut_image(node):
    """Return the bound LUT only when the compositor can sample it."""
    external = node.node_tree.nodes.get('ZZZ_ExternalLUT') if node and node.node_tree else None
    image = getattr(external, 'image', None)
    if image is None or image.source not in {'FILE', 'GENERATED'}:
        return None
    if (tuple(image.size) != (LUT_WIDTH, LUT_HEIGHT) or not image.has_data
            or image.colorspace_settings.name != 'Non-Color'):
        return None
    if image.source == 'FILE' and not image.packed_file:
        if not Path(bpy.path.abspath(image.filepath, library=image.library)).is_file():
            return None
    return image


def _parent_new(tree, before, frame):
    for node in tree.nodes:
        if node not in before and node is not frame and node.bl_idname not in ('NodeFrame', 'NodeGroupOutput'):
            node.parent = frame


def build_lut_group(owner=None):
    """构建 Blender 5.3 精确三线性 3D LUT 合成器节点组。"""
    tree, cached = _find_or_create_group(LUT_GROUP, owner, VERSION)
    if cached:
        return tree
    tree['zzz_editable_inputs'] = _EDITABLE_LUT
    tree['zzz_editable_image_nodes'] = json.dumps(['ZZZ_ExternalLUT'])
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    for name, kind, dv, lo, hi in (
        ('Image', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('Strength', 'NodeSocketFloat', 1.0, 0.0, 1.0),
        ('Exposure', 'NodeSocketFloat', 1.0, 0.1, 4.0),
        ('Contrast', 'NodeSocketFloat', 1.12, 0.5, 2.0),
        ('Mode', 'NodeSocketFloat', 1.0, 0.0, 2.0),
    ):
        sock = tree.interface.new_socket(name=name, in_out='INPUT', socket_type=kind)
        sock.default_value = dv
        if lo is not None:
            sock.min_value, sock.max_value = lo, hi

    N, L = tree.nodes, tree.links
    f1 = node_layout.make_frame(tree, '1. Log2 色彩空间编码', (0.20, 0.30, 0.42))
    before = set(N)
    gin, gout = N.new('NodeGroupInput'), N.new('NodeGroupOutput')
    I = gin.outputs

    builtin_im = builtin_lut_image(owner)
    n_builtin = N.new('CompositorNodeImage')
    n_builtin.name = 'ZZZ_BuiltinLUT'
    n_builtin.image = builtin_im

    n_external = N.new('CompositorNodeImage')
    n_external.name = 'ZZZ_ExternalLUT'
    n_external.image = None

    use_ext = _m(tree, 'GREATER_THAN', I['Mode'], 1.5)
    lut_src = _mix_rgb(tree, 'MIX', use_ext, n_builtin.outputs['Image'], n_external.outputs['Image'])

    # 曝光调整 + Log2 编码到 [0, 1]
    exposed = _mix_rgb(tree, 'MULTIPLY', 1.0, I['Image'], I['Exposure'])
    sep = separate_xyz_node(tree)
    L.new(exposed, sep.inputs[0])

    min_lin = 2.0 ** LOG_MIN
    inv_span = 1.0 / (LOG_MAX - LOG_MIN)
    use_builtin = _m(tree, 'SUBTRACT', 1.0, use_ext)

    def _encode_builtin(sock):
        safe = _m(tree, 'MAXIMUM', sock, min_lin)
        lg = _m(tree, 'LOGARITHM', safe, 2.0)
        return _m(tree, 'MULTIPLY', _m(tree, 'SUBTRACT', lg, LOG_MIN), inv_span, clamp=True)

    def _encode_ps26(sock):
        # 绝区零实机 PS26 Log 编码（供 Mode == 2 外部游戏 1024×32 .dds LUT 使用）
        lin = _m(tree, 'MAXIMUM', _m(tree, 'MULTIPLY_ADD', sock, 5.55555582, 0.0479959995), 1e-30)
        lg = _m(tree, 'LOGARITHM', lin, 2.0)
        return _m(tree, 'MULTIPLY_ADD', lg, 0.0734997839, 0.386036009, clamp=True)

    def _encode_ch(sock):
        u_bi = _encode_builtin(sock)
        u_ex = _encode_ps26(sock)
        return _m(tree, 'ADD', _m(tree, 'MULTIPLY', u_bi, use_builtin), _m(tree, 'MULTIPLY', u_ex, use_ext), clamp=True)

    r_u = _encode_ch(sep.outputs[0])
    g_u = _encode_ch(sep.outputs[1])
    b_u = _encode_ch(sep.outputs[2])
    _parent_new(tree, before, f1)

    f2 = node_layout.make_frame(tree, '2. 八角三线性 LUT 采样', (0.28, 0.36, 0.24))
    before = set(N)
    rf = _m(tree, 'MULTIPLY', r_u, LUT_SIZE - 1.0)
    gf = _m(tree, 'MULTIPLY', g_u, LUT_SIZE - 1.0)
    bf = _m(tree, 'MULTIPLY', b_u, LUT_SIZE - 1.0)

    r0 = _m(tree, 'FLOOR', rf)
    r1 = _m(tree, 'MINIMUM', _m(tree, 'ADD', r0, 1.0), LUT_SIZE - 1.0)
    r_frac = _m(tree, 'SUBTRACT', rf, r0)

    g0 = _m(tree, 'FLOOR', gf)
    g1 = _m(tree, 'MINIMUM', _m(tree, 'ADD', g0, 1.0), LUT_SIZE - 1.0)
    g_frac = _m(tree, 'SUBTRACT', gf, g0)

    b0 = _m(tree, 'FLOOR', bf)
    b1 = _m(tree, 'MINIMUM', _m(tree, 'ADD', b0, 1.0), LUT_SIZE - 1.0)
    b_frac = _m(tree, 'SUBTRACT', bf, b0)

    v0 = _m(tree, 'DIVIDE', _m(tree, 'ADD', g0, 0.5), float(LUT_HEIGHT))
    v1 = _m(tree, 'DIVIDE', _m(tree, 'ADD', g1, 0.5), float(LUT_HEIGHT))

    def _sample(rx_idx, bx_idx, v_sock):
        col = _m(tree, 'MULTIPLY_ADD', bx_idx, float(LUT_SIZE), _m(tree, 'ADD', rx_idx, 0.5))
        u = _m(tree, 'DIVIDE', col, float(LUT_WIDTH))
        uv = combine_xyz_node(tree)
        L.new(u, uv.inputs[0])
        L.new(v_sock, uv.inputs[1])
        uv.inputs[2].default_value = 1.0
        return map_uv_node(tree, lut_src, uv.outputs[0])

    c000 = _sample(r0, b0, v0)
    c100 = _sample(r1, b0, v0)
    c010 = _sample(r0, b0, v1)
    c110 = _sample(r1, b0, v1)
    c001 = _sample(r0, b1, v0)
    c101 = _sample(r1, b1, v0)
    c011 = _sample(r0, b1, v1)
    c111 = _sample(r1, b1, v1)

    c00 = _mix_rgb(tree, 'MIX', r_frac, c000, c100)
    c10 = _mix_rgb(tree, 'MIX', r_frac, c010, c110)
    c01 = _mix_rgb(tree, 'MIX', r_frac, c001, c101)
    c11 = _mix_rgb(tree, 'MIX', r_frac, c011, c111)

    c0 = _mix_rgb(tree, 'MIX', g_frac, c00, c10)
    c1 = _mix_rgb(tree, 'MIX', g_frac, c01, c11)
    lut_rgb = _mix_rgb(tree, 'MIX', b_frac, c0, c1)
    _parent_new(tree, before, f2)

    f3 = node_layout.make_frame(tree, '3. 曝光对比与强弱混合', (0.42, 0.30, 0.22))
    before = set(N)
    active = _m(tree, 'GREATER_THAN', I['Mode'], 0.5)
    eff_strength = _m(tree, 'MULTIPLY', I['Strength'], active, clamp=True)
    lut_on = _m(tree, 'MULTIPLY', active, _m(tree, 'GREATER_THAN', I['Strength'], 1e-4))
    lut_mixed = _mix_rgb(tree, 'MIX', eff_strength, I['Image'], lut_rgb)
    final = switch_color_node(tree, lut_on, I['Image'], lut_mixed, label='关闭 LUT 时短路 8 角采样')
    c_sep = separate_xyz_node(tree)
    L.new(final, c_sep.inputs[0])
    c_comb = combine_xyz_node(tree)
    for ch in range(3):
        c_safe = _m(tree, 'MAXIMUM', c_sep.outputs[ch], 1e-5)
        c_norm = _m(tree, 'DIVIDE', c_safe, 0.18)
        c_pow = _m(tree, 'POWER', c_norm, I['Contrast'])
        c_out = _m(tree, 'MULTIPLY', c_pow, 0.18)
        L.new(c_out, c_comb.inputs[ch])
    contrast_on = _m(tree, 'GREATER_THAN', _m(tree, 'ABSOLUTE', _m(tree, 'SUBTRACT', I['Contrast'], 1.0)), 1e-4)
    out_img = switch_color_node(tree, contrast_on, final, c_comb.outputs[0], label='Contrast=1 时短路幂次')
    L.new(out_img, gout.inputs['Image'])
    _parent_new(tree, before, f3)
    node_layout.layout_tree(tree, frame_order=[f1, f2, f3], x_gap=100.0, y_pad=64.0)
    return tree


def _blur_level(tree, src, factor_xy, scale_factor=1.0):
    cur = src
    if abs(scale_factor - 1.0) > 1e-6:
        cur = scale_relative_node(tree, cur, scale_factor)
    cur = blur_relative_node(tree, cur, factor_xy)
    if abs(scale_factor - 1.0) > 1e-6:
        cur = scale_relative_node(tree, cur, 1.0 / scale_factor)
    return cur


def _blur_height_scaled(tree, src_sock, factor_pct, radius_sock=None, ref_sock=None):
    """按画面高度归一化半径的高斯模糊（确保 16:9 / 9:16 / 1:1 与 1080p / 4K 光晕比例一致）。

    ref_sock 传入原始全分辨率图像时，会以全画幅高度为基准计算像素半径（需已乘 down_scale）。
    """
    blur = tree.nodes.new('CompositorNodeBlur')
    if is_comp_v5():
        if 'Type' in blur.inputs:
            blur.inputs['Type'].default_value = 'Fast Gaussian'
        rtp = tree.nodes.new('CompositorNodeRelativeToPixel')
        rtp.data_type = 'VECTOR'
        rtp.reference_dimension = 'Y'
        dv = rtp.inputs[0].default_value
        vec_dim = len(dv) if hasattr(dv, '__len__') else 2
        val = float(factor_pct) * 0.01
        rtp.inputs[0].default_value = (val, val) if vec_dim == 2 else (val, val, 0.0)
        tree.links.new(ref_sock if ref_sock is not None else src_sock, rtp.inputs[2])
        if radius_sock is not None:
            vm = tree.nodes.new('ShaderNodeVectorMath')
            vm.operation = 'SCALE'
            tree.links.new(rtp.outputs[1], vm.inputs[0])
            tree.links.new(radius_sock, vm.inputs['Scale'])
            tree.links.new(vm.outputs['Vector'], blur.inputs['Size'])
        else:
            tree.links.new(rtp.outputs[1], blur.inputs['Size'])
    else:
        blur.filter_type = 'FAST_GAUSS'
        blur.use_relative = True
        blur.factor_x = factor_pct
        blur.factor_y = factor_pct
    tree.links.new(src_sock, blur.inputs[0])
    return blur.outputs[0]


def _bloom_level(tree, src, down_scale, screen_height_pct, radius_sock, ref_sock):
    """独立从高亮输入下采样 -> 以原图高度百分比计算真实像素模糊核 -> 等比上采样。"""
    cur = scale_relative_node(tree, src, down_scale) if abs(down_scale - 1.0) > 1e-6 else src
    cur = _blur_height_scaled(tree, cur, screen_height_pct * down_scale, radius_sock, ref_sock=ref_sock)
    if abs(down_scale - 1.0) > 1e-6:
        cur = scale_relative_node(tree, cur, 1.0 / down_scale)
    return cur


def build_bloom_group(owner=None):
    """构建支持「游戏 4 层宽核（NAP 风格）」与「经典 3 级金字塔」切换的高度归一化 Bloom 节点组。"""
    tree, cached = _find_or_create_group(BLOOM_GROUP, owner, VERSION)
    if cached:
        return tree
    tree['zzz_editable_inputs'] = _EDITABLE_BLOOM
    tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    tree.interface.new_socket(name='Glow', in_out='OUTPUT', socket_type='NodeSocketColor')
    for name, kind, dv, lo, hi in (
        ('Image', 'NodeSocketColor', (0., 0., 0., 1.), None, None),
        ('Enabled', 'NodeSocketFloat', 1.0, 0.0, 1.0),
        ('Mode', 'NodeSocketFloat', 1.0, 0.0, 1.0),
        ('Threshold', 'NodeSocketFloat', 0.58, 0.0, 10.0),
        ('Intensity', 'NodeSocketFloat', 0.72, 0.0, 3.0),
        ('Radius', 'NodeSocketFloat', 1.0, 0.25, 2.5),
        ('SoftGlow', 'NodeSocketFloat', 1.0, 0.0, 2.0),
        ('Tint', 'NodeSocketColor', (1.0, 1.0, 1.0, 1.0), None, None),
    ):
        sock = tree.interface.new_socket(name=name, in_out='INPUT', socket_type=kind)
        sock.default_value = dv
        if lo is not None:
            sock.min_value, sock.max_value = lo, hi

    N, L = tree.nodes, tree.links
    f1 = node_layout.make_frame(tree, '1. 亮部提取与软膝', (0.20, 0.30, 0.42))
    before = set(N)
    gin, gout = N.new('NodeGroupInput'), N.new('NodeGroupOutput')
    I = gin.outputs

    # 显式 HDR 亮度计算 + 二次软膝阈值提取（默认 0.55 让白衣/发丝/边缘光自然泛出柔光）
    sep = separate_xyz_node(tree)
    L.new(I['Image'], sep.inputs[0])
    lum = _m(
        tree, 'ADD',
        _m(tree, 'MULTIPLY', sep.outputs[0], 0.2126),
        _m(
            tree, 'ADD',
            _m(tree, 'MULTIPLY', sep.outputs[1], 0.7152),
            _m(tree, 'MULTIPLY', sep.outputs[2], 0.0722),
        ),
    )
    knee = _m(tree, 'MULTIPLY_ADD', I['Threshold'], 0.25, 1e-4)
    soft_raw = _m(tree, 'SUBTRACT', _m(tree, 'ADD', lum, knee), I['Threshold'])
    soft = _m(tree, 'MINIMUM', _m(tree, 'MAXIMUM', soft_raw, 0.0), _m(tree, 'MULTIPLY', knee, 2.0))
    soft_term = _m(tree, 'DIVIDE', _m(tree, 'MULTIPLY', soft, soft), _m(tree, 'MULTIPLY', knee, 4.0))
    contrib = _m(tree, 'MAXIMUM', _m(tree, 'SUBTRACT', lum, I['Threshold']), soft_term)
    weight = _m(tree, 'DIVIDE', _m(tree, 'MAXIMUM', contrib, 0.0), _m(tree, 'MAXIMUM', lum, 1e-4))
    bright = _mix_rgb(tree, 'MULTIPLY', 1.0, I['Image'], weight)
    _parent_new(tree, before, f1)

    f2 = node_layout.make_frame(tree, '2. 四层/三级模糊金字塔', (0.28, 0.36, 0.24))
    before = set(N)
    radius = I['Radius']
    ref_img = I['Image']
    # 链式 1/2 逐级下采样金字塔，保持以原图高度为基准的等效模糊半径，大幅降低 4K 带宽
    d1 = scale_relative_node(tree, bright, 0.5)
    b1 = _blur_height_scaled(tree, d1, 0.85 * 0.5, radius, ref_sock=ref_img)
    d2 = scale_relative_node(tree, d1, 0.5)
    b2 = _blur_height_scaled(tree, d2, 2.20 * 0.25, radius, ref_sock=ref_img)
    d3 = scale_relative_node(tree, d2, 0.5)
    b3 = _blur_height_scaled(tree, d3, 5.20 * 0.125, radius, ref_sock=ref_img)
    d4 = scale_relative_node(tree, d3, 0.5)
    b4 = _blur_height_scaled(tree, d4, 11.50 * 0.0625, radius, ref_sock=ref_img)
    _parent_new(tree, before, f2)

    f3 = node_layout.make_frame(tree, '3. 权重融合与着色输出', (0.42, 0.30, 0.22))
    before = set(N)
    # 低分辨率自底向上合并，最终仅执行 1 次 ×2 上采样回全分辨率
    c3 = _mix_rgb(tree, 'MULTIPLY', 1.0, b3, 0.20)
    cls_d2 = _mix_rgb(tree, 'ADD', 1.0, _mix_rgb(tree, 'MULTIPLY', 1.0, b2, 0.35), scale_relative_node(tree, c3, 2.0))
    cls_d1 = _mix_rgb(tree, 'ADD', 1.0, _mix_rgb(tree, 'MULTIPLY', 1.0, b1, 0.50), scale_relative_node(tree, cls_d2, 2.0))

    n4 = _mix_rgb(tree, 'MULTIPLY', 1.0, b4, 0.26)
    tail_d3 = _mix_rgb(
        tree, 'MULTIPLY', 1.0,
        _mix_rgb(tree, 'ADD', 1.0, _mix_rgb(tree, 'MULTIPLY', 1.0, b3, 0.32), scale_relative_node(tree, n4, 2.0)),
        I['SoftGlow'],
    )
    mid_d2 = _mix_rgb(tree, 'ADD', 1.0, _mix_rgb(tree, 'MULTIPLY', 1.0, b2, 0.24), scale_relative_node(tree, tail_d3, 2.0))
    nap_d1 = _mix_rgb(tree, 'ADD', 1.0, _mix_rgb(tree, 'MULTIPLY', 1.0, b1, 0.18), scale_relative_node(tree, mid_d2, 2.0))

    is_game = _m(tree, 'GREATER_THAN', I['Mode'], 0.5)
    merged_d1 = switch_color_node(tree, is_game, cls_d1, nap_d1, label='切换 3/4 层金字塔')
    pyramid_raw = scale_relative_node(tree, merged_d1, 2.0)
    pyramid = _mix_rgb(tree, 'MULTIPLY', 1.0, pyramid_raw, I['Tint'])

    # 绝区零实机 Bloom 高光软压（x < 0.3 线性，x >= 0.3 立方根柔和压缩，在 0.3 处 C0 连续防高 HDR 死白）
    p_sep = separate_xyz_node(tree)
    L.new(pyramid, p_sep.inputs[0])
    p_comb = combine_xyz_node(tree)
    for ch in range(3):
        x_pos = _m(tree, 'MAXIMUM', p_sep.outputs[ch], 0.0)
        x_cbrt = _m(tree, 'POWER', x_pos, 1.0 / 3.0)
        comp = _m(tree, 'MULTIPLY_ADD', x_cbrt, 1.49380159, -0.699999988)
        is_hi = _m(tree, 'GREATER_THAN', x_pos, 0.300000012)
        is_lo = _m(tree, 'SUBTRACT', 1.0, is_hi)
        mapped = _m(tree, 'ADD', _m(tree, 'MULTIPLY', x_pos, is_lo), _m(tree, 'MULTIPLY', comp, is_hi))
        L.new(mapped, p_comb.inputs[ch])
    soft_pyramid = p_comb.outputs[0]

    bloom_active = _m(tree, 'MULTIPLY', _m(tree, 'GREATER_THAN', I['Enabled'], 0.5), _m(tree, 'GREATER_THAN', I['Intensity'], 1e-4))
    scaled = _mix_rgb(tree, 'MULTIPLY', 1.0, soft_pyramid, I['Intensity'])
    glow_out = switch_color_node(tree, bloom_active, (0.0, 0.0, 0.0, 1.0), scaled, label='关闭 Bloom 时短路金字塔')
    lit = _mix_rgb(tree, 'ADD', 1.0, I['Image'], glow_out)
    img_out = switch_color_node(tree, bloom_active, I['Image'], lit, label='关闭 Bloom 时直通原图')
    L.new(img_out, gout.inputs['Image'])
    L.new(glow_out, gout.inputs['Glow'])
    _parent_new(tree, before, f3)
    node_layout.layout_tree(tree, frame_order=[f1, f2, f3], x_gap=110.0, y_pad=64.0)
    return tree
