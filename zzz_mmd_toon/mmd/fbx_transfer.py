# SPDX-License-Identifier: GPL-3.0-or-later
"""参考 FBX → PMX 空间投射（可选配置前预处理工具）。

将原版参考 FBX 中的平滑描边法线、UV2/UV3 与逐顶点描边粗细/深度偏移（顶点色 R/G）
通过最近面插值（DATA_TRANSFER / POLYINTERP_NEAREST）投射到 PMX 源网格，并把平滑法线
编码到每个面的局部正交标架中存入 `ZZZ_OutlineSmoothLocal`，使描边法线可随骨骼与
Morph 实时变形。须在「一键配置并渲染」建立基线之前执行；结束后彻底清理全部临时数据块。
"""
from pathlib import Path
import logging
import numpy as np
import bpy
from mathutils import Vector

from ..core.constants import (
    FBX_OUTLINE_WIDTH_MASK_ATTR as ATTR_WIDTH_MASK,
    FBX_OUTLINE_ZOFFSET_MASK_ATTR as ATTR_ZOFFSET_MASK,
    FBX_SMOOTH_NORMAL_LOCAL_ATTR as ATTR_SMOOTH_LOCAL,
)
from . import mmd_adapter

LOG = logging.getLogger(__name__)

REF_UV2_NAME = 'ZZZ_RefUV2'
REF_UV3_NAME = 'ZZZ_RefUV3'

_TEMP_ID_BANKS = ('objects', 'meshes', 'armatures', 'materials', 'images', 'actions', 'collections')
_EXCLUDE_TOKENS = ('hairshadow', 'weapon', 'phone', 'effect', 'shadow', 'collider', 'outline')


def _is_excluded_ref_name(name):
    low = (name or '').lower()
    return any(tok in low for tok in _EXCLUDE_TOKENS)


def _world_bounds(objects):
    """计算一组 MESH 对象在世界空间中的包围盒 (min_v, max_v)。"""
    mins = Vector((float('inf'), float('inf'), float('inf')))
    maxs = Vector((float('-inf'), float('-inf'), float('-inf')))
    found = False
    for ob in objects:
        if getattr(ob, 'type', None) != 'MESH' or not getattr(ob, 'data', None) or not len(ob.data.vertices):
            continue
        mw = ob.matrix_world
        for corner in ob.bound_box:
            p = mw @ Vector(corner)
            mins.x, mins.y, mins.z = min(mins.x, p.x), min(mins.y, p.y), min(mins.z, p.z)
            maxs.x, maxs.y, maxs.z = max(maxs.x, p.x), max(maxs.y, p.y), max(maxs.z, p.z)
            found = True
    if not found:
        return None, None
    return mins, maxs


def _select_only(context, objects, active=None):
    for ob in list(context.scene.objects):
        ob.select_set(False)
    for ob in objects:
        ob.select_set(True)
    context.view_layer.objects.active = active or (objects[0] if objects else None)


def _build_welded_smooth_normals(ref_ob):
    """为参考网格生成焊缝平滑法线并写入自定义法线，避免 UV 接缝导致描边开裂。"""
    me = ref_ob.data
    n_v = len(me.vertices)
    if n_v == 0 or len(me.polygons) == 0:
        return
    # 用临时 bmesh 焊缝并重算统一平滑顶点法线，再按空间坐标映射回参考网格每个顶点
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
    bm.normal_update()
    # 按量化坐标建立平滑法线查找表（精度 1e-4）
    lut = {}
    for v in bm.verts:
        key = (round(v.co.x, 4), round(v.co.y, 4), round(v.co.z, 4))
        n = v.normal.copy()
        if n.length > 1e-6:
            n.normalize()
        lut[key] = n
    bm.free()

    # 若参考 FBX 已带 UV2/UV3 切线空间烘焙平滑法线可后续扩展；这里将焊缝后的统一平滑法线设为自定义法线
    me.polygons.foreach_set('use_smooth', [True] * len(me.polygons))
    loop_normals = []
    for lp in me.loops:
        v = me.vertices[lp.vertex_index]
        key = (round(v.co.x, 4), round(v.co.y, 4), round(v.co.z, 4))
        n = lut.get(key)
        if n is None or n.length < 1e-6:
            n = v.normal
        loop_normals.append((float(n.x), float(n.y), float(n.z)))
    me.normals_split_custom_set(loop_normals)


def _project_normals_to_local_frame(v_co, lv, ls, lt, f_nrm, ref_nrm):
    """纯 NumPy 向量化：把参考平滑法线编码到每面右手正交标架 (e1, e2, nf) 坐标。"""
    v_co = np.asarray(v_co, dtype=np.float32)
    lv = np.asarray(lv, dtype=np.int32)
    ls = np.asarray(ls, dtype=np.int32)
    lt = np.asarray(lt, dtype=np.int32)
    f_nrm = np.asarray(f_nrm, dtype=np.float32)
    ref_nrm = np.asarray(ref_nrm, dtype=np.float32)

    n_l = len(ref_nrm)
    n_p = len(ls)
    local_coords = np.zeros((n_l, 3), dtype=np.float32)
    local_coords[:, 2] = 1.0  # 默认退化兜底：沿面法线 (0, 0, 1)
    if n_l == 0 or n_p == 0:
        return local_coords

    has_tri = lt >= 3
    safe_ls = np.where(has_tri, ls, 0)
    safe_ls1 = np.where(has_tri, ls + 1, 0)
    p0 = v_co[lv[safe_ls]]
    p1 = v_co[lv[safe_ls1]]
    e1_raw = p1 - p0
    e1_len = np.linalg.norm(e1_raw, axis=1)
    nf_len = np.linalg.norm(f_nrm, axis=1)

    valid_f = has_tri & (e1_len >= 1e-7) & (nf_len >= 1e-7) & np.isfinite(e1_len) & np.isfinite(nf_len)
    safe_e1_len = np.where(valid_f, e1_len, 1.0)[:, None]
    safe_nf_len = np.where(valid_f, nf_len, 1.0)[:, None]
    e1_unit = e1_raw / safe_e1_len
    nf_unit = f_nrm / safe_nf_len

    # 与 GN 一致：正交化 e2 = normalize(cross(nf, e1))，再修正 e1 = cross(e2, nf) 确保严格右手正交基
    e2_raw = np.cross(nf_unit, e1_unit)
    e2_len = np.linalg.norm(e2_raw, axis=1)
    valid_f &= (e2_len >= 1e-7) & np.isfinite(e2_len)
    safe_e2_len = np.where(valid_f, e2_len, 1.0)[:, None]
    e2_unit = e2_raw / safe_e2_len
    e1_ortho = np.cross(e2_unit, nf_unit)

    is_contig = (
        ls[0] == 0
        and int(lt.sum()) == n_l
        and (n_p == 1 or bool(np.array_equal(ls[1:], ls[:-1] + lt[:-1])))
    )
    if is_contig:
        e1_l = np.repeat(e1_ortho, lt, axis=0)
        e2_l = np.repeat(e2_unit, lt, axis=0)
        nf_l = np.repeat(nf_unit, lt, axis=0)
        valid_l = np.repeat(valid_f, lt, axis=0)
    else:
        poly_of_loop = np.full(n_l, -1, dtype=np.int32)
        for pi in range(n_p):
            s = int(ls[pi])
            t = int(lt[pi])
            if t > 0:
                poly_of_loop[s:s + t] = pi
        safe_pi = np.maximum(poly_of_loop, 0)
        in_range = poly_of_loop >= 0
        e1_l = e1_ortho[safe_pi]
        e2_l = e2_unit[safe_pi]
        nf_l = nf_unit[safe_pi]
        valid_l = in_range & valid_f[safe_pi]

    r_len = np.linalg.norm(ref_nrm, axis=1)
    valid_l &= (r_len > 1e-6) & np.isfinite(r_len)
    safe_r_len = np.where(valid_l, r_len, 1.0)[:, None]
    unit = ref_nrm / safe_r_len

    c1 = np.einsum('ij,ij->i', unit, e1_l)
    c2 = np.einsum('ij,ij->i', unit, e2_l)
    c3 = np.einsum('ij,ij->i', unit, nf_l)
    local_coords[valid_l, 0] = c1[valid_l]
    local_coords[valid_l, 1] = c2[valid_l]
    local_coords[valid_l, 2] = c3[valid_l]
    return local_coords


def _encode_smooth_normals_to_local_frame(pmx_ob, ref_ob):
    """将参考网格的平滑法线投射到 PMX，并编码为每面局部正交标架坐标存入 CORNER 属性。"""
    me = pmx_ob.data
    n_l = len(me.loops)
    n_v = len(me.vertices)
    n_p = len(me.polygons)
    if n_l == 0 or n_p == 0:
        return False

    # 在临时副本上用 DATA_TRANSFER 接收参考平滑法线，绝不覆盖 PMX 源网格原有自定义渲染法线！
    tmp_me = me.copy()
    tmp_ob = bpy.data.objects.new('_ZZZ_FBX_NormalProbe', tmp_me)
    tmp_ob.matrix_world = pmx_ob.matrix_world.copy()
    bpy.context.collection.objects.link(tmp_ob)
    try:
        mod = tmp_ob.modifiers.new('_ZZZ_DT_NRM', 'DATA_TRANSFER')
        mod.object = ref_ob
        mod.use_loop_data = True
        mod.data_types_loops = {'CUSTOM_NORMAL'}
        mod.loop_mapping = 'POLYINTERP_NEAREST'

        deps = bpy.context.evaluated_depsgraph_get()
        eval_ob = tmp_ob.evaluated_get(deps)
        eval_me = eval_ob.to_mesh()
        try:
            if len(eval_me.loops) != n_l:
                return False
            ref_nrm = np.empty(n_l * 3, dtype=np.float32)
            eval_me.loops.foreach_get('normal', ref_nrm)
            ref_nrm = ref_nrm.reshape(n_l, 3)
        finally:
            eval_ob.to_mesh_clear()
    finally:
        bpy.data.objects.remove(tmp_ob, do_unlink=True)
        if tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)

    # 读取 PMX 静态坐标与每个面的首条边，建立与 outline_geometry GN 严格一致的局部正交标架 (e1, e2, n_face)
    v_co = np.empty(n_v * 3, dtype=np.float32)
    me.vertices.foreach_get('co', v_co)
    v_co = v_co.reshape(n_v, 3)

    lv = np.empty(n_l, dtype=np.int32)
    me.loops.foreach_get('vertex_index', lv)

    ls = np.empty(n_p, dtype=np.int32)
    lt = np.empty(n_p, dtype=np.int32)
    f_nrm = np.empty(n_p * 3, dtype=np.float32)
    me.polygons.foreach_get('loop_start', ls)
    me.polygons.foreach_get('loop_total', lt)
    me.polygons.foreach_get('normal', f_nrm)
    f_nrm = f_nrm.reshape(n_p, 3)

    local_coords = _project_normals_to_local_frame(v_co, lv, ls, lt, f_nrm, ref_nrm)

    attr = me.attributes.get(ATTR_SMOOTH_LOCAL)
    if attr is not None:
        me.attributes.remove(attr)
    attr = me.attributes.new(name=ATTR_SMOOTH_LOCAL, type='FLOAT_VECTOR', domain='CORNER')
    attr.data.foreach_set('vector', local_coords.reshape(-1))
    return True


def _decode_outline_vertex_colors(rgba):
    """解码绝区零参考 FBX 顶点色：R=0.5→1.0× 描边粗细，G=0.5 中性基准→深度偏移（全 1 常量归零）。"""
    arr = np.asarray(rgba, dtype=np.float32)
    r = np.clip(arr[:, 0], 0.0, 1.0)
    g = np.clip(arr[:, 1], 0.0, 1.0)
    width_mask = np.clip(r * 2.0, 0.0, 2.0).astype(np.float32)
    if len(g) > 0 and np.isfinite(g).all() and float(g.min()) > 0.95:
        zoff_mask = np.zeros(len(g), dtype=np.float32)
    else:
        zoff_mask = np.clip((g - 0.5) * 2.0, 0.0, 1.0).astype(np.float32)
    return width_mask, zoff_mask


def _transfer_vertex_colors(pmx_ob, ref_ob):
    """若参考 FBX 含颜色属性（顶点色），投射 R→描边粗细倍率、G→深度偏移因子到 PMX POINT 属性。"""
    ref_me = ref_ob.data
    ref_colors = getattr(ref_me, 'color_attributes', None)
    if not ref_colors or len(ref_colors) == 0:
        return False

    me = pmx_ob.data
    n_v = len(me.vertices)
    n_l = len(me.loops)
    if n_v == 0 or n_l == 0:
        return False

    tmp_me = me.copy()
    tmp_ob = bpy.data.objects.new('_ZZZ_FBX_ColorProbe', tmp_me)
    tmp_ob.matrix_world = pmx_ob.matrix_world.copy()
    bpy.context.collection.objects.link(tmp_ob)
    try:
        # 兼容参考 FBX 顶点色落在 CORNER 域或 POINT 域两种情况；用 ALL + NAME 规避 5.3 动态枚举缺失
        src_col = ref_colors.active_color or ref_colors[0]
        src_domain = getattr(src_col, 'domain', 'CORNER')
        if src_domain not in {'CORNER', 'POINT'}:
            return False
        dst_name = src_col.name
        src_dtype = getattr(src_col, 'data_type', 'BYTE_COLOR')
        dst_attr = tmp_me.color_attributes.get(dst_name)
        if dst_attr is not None:
            tmp_me.color_attributes.remove(dst_attr)
        tmp_me.color_attributes.new(name=dst_name, type=src_dtype, domain=src_domain)

        mod = tmp_ob.modifiers.new('_ZZZ_DT_COL', 'DATA_TRANSFER')
        mod.object = ref_ob
        if src_domain == 'POINT':
            mod.use_vert_data = True
            mod.data_types_verts = {'COLOR_VERTEX'}
            mod.vert_mapping = 'POLYINTERP_NEAREST'
            mod.layers_vcol_vert_select_src = 'ALL'
            mod.layers_vcol_vert_select_dst = 'NAME'
        else:
            mod.use_loop_data = True
            mod.data_types_loops = {'COLOR_CORNER'}
            mod.loop_mapping = 'POLYINTERP_NEAREST'
            mod.layers_vcol_loop_select_src = 'ALL'
            mod.layers_vcol_loop_select_dst = 'NAME'

        deps = bpy.context.evaluated_depsgraph_get()
        eval_ob = tmp_ob.evaluated_get(deps)
        eval_me = eval_ob.to_mesh()
        try:
            col_attr = eval_me.color_attributes.get(dst_name)
            expected_len = n_v if src_domain == 'POINT' else n_l
            if col_attr is None or len(col_attr.data) != expected_len:
                return False
            buf = np.empty(expected_len * 4, dtype=np.float32)
            # BYTE_COLOR 存的是原始字节（FBX 顶点色数据通道），读 color_srgb 避免被 sRGB->Linear 暗压
            if getattr(col_attr, 'data_type', '') == 'BYTE_COLOR' and expected_len > 0 and hasattr(col_attr.data[0], 'color_srgb'):
                col_attr.data.foreach_get('color_srgb', buf)
            else:
                col_attr.data.foreach_get('color', buf)
            rgba = buf.reshape(expected_len, 4)
        finally:
            eval_ob.to_mesh_clear()
    finally:
        bpy.data.objects.remove(tmp_ob, do_unlink=True)
        if tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)

    # 提取 R→逐顶点描边粗细（绝区零/米家约定 0.5=1.0×，映射 2*R 限幅 [0, 2]）、G→深度偏移因子（0.5 中性归零，全 1 常量归零）
    if src_domain == 'POINT':
        width_mask, zoff_mask = _decode_outline_vertex_colors(rgba)
    else:
        lv = np.empty(n_l, dtype=np.int32)
        me.loops.foreach_get('vertex_index', lv)
        counts = np.bincount(lv, minlength=n_v).astype(np.float32)
        safe_counts = np.where(counts > 0, counts, 1.0)
        r_sum = np.bincount(lv, weights=np.clip(rgba[:, 0], 0.0, 1.0), minlength=n_v).astype(np.float32)
        g_sum = np.bincount(lv, weights=np.clip(rgba[:, 1], 0.0, 1.0), minlength=n_v).astype(np.float32)
        mean_rg = np.column_stack([r_sum / safe_counts, g_sum / safe_counts])
        width_mask, zoff_mask = _decode_outline_vertex_colors(mean_rg)
        width_mask = np.where(counts > 0, width_mask, 1.0).astype(np.float32)
        zoff_mask = np.where(counts > 0, zoff_mask, 0.0).astype(np.float32)

    for attr_name, vals in ((ATTR_WIDTH_MASK, width_mask), (ATTR_ZOFFSET_MASK, zoff_mask)):
        old = me.attributes.get(attr_name)
        if old is not None:
            me.attributes.remove(old)
        a = me.attributes.new(name=attr_name, type='FLOAT', domain='POINT')
        a.data.foreach_set('value', vals)
    return True


def _transfer_extra_uvs(pmx_ob, ref_ob):
    """把参考 FBX 的第 2/3 套 UV 打包进临时 FLOAT_COLOR 属性，经单次 COLOR_CORNER 投射为 ZZZ_RefUV2 / ZZZ_RefUV3。

    规避 Blender 5.3 DATA_TRANSFER 对 {'UV'} 的多 UV 岛慢匹配（会阻塞主线程数十秒以上）。
    """
    ref_me = ref_ob.data
    ref_uvs = list(getattr(ref_me, 'uv_layers', ()))
    if len(ref_uvs) < 2:
        return []
    me = pmx_ob.data
    n_l = len(me.loops)
    ref_n_l = len(ref_me.loops)
    if n_l == 0 or ref_n_l == 0:
        return []

    has_uv3 = len(ref_uvs) >= 3
    pack = np.zeros((ref_n_l, 4), dtype=np.float32)
    uv2_buf = np.empty(ref_n_l * 2, dtype=np.float32)
    ref_uvs[1].data.foreach_get('uv', uv2_buf)
    pack[:, 0:2] = uv2_buf.reshape(ref_n_l, 2)
    if has_uv3:
        uv3_buf = np.empty(ref_n_l * 2, dtype=np.float32)
        ref_uvs[2].data.foreach_get('uv', uv3_buf)
        pack[:, 2:4] = uv3_buf.reshape(ref_n_l, 2)

    pack_name = '_ZZZ_UVPack'
    old_ref_attr = ref_me.color_attributes.get(pack_name)
    if old_ref_attr is not None:
        ref_me.color_attributes.remove(old_ref_attr)
    ref_attr = ref_me.color_attributes.new(name=pack_name, type='FLOAT_COLOR', domain='CORNER')
    ref_attr.data.foreach_set('color', pack.reshape(-1))

    tmp_me = me.copy()
    tmp_ob = bpy.data.objects.new('_ZZZ_FBX_UVPackProbe', tmp_me)
    tmp_ob.matrix_world = pmx_ob.matrix_world.copy()
    bpy.context.collection.objects.link(tmp_ob)
    rgba = None
    try:
        old_dst_attr = tmp_me.color_attributes.get(pack_name)
        if old_dst_attr is not None:
            tmp_me.color_attributes.remove(old_dst_attr)
        tmp_me.color_attributes.new(name=pack_name, type='FLOAT_COLOR', domain='CORNER')

        mod = tmp_ob.modifiers.new('_ZZZ_DT_UVPACK', 'DATA_TRANSFER')
        mod.object = ref_ob
        mod.use_loop_data = True
        mod.data_types_loops = {'COLOR_CORNER'}
        mod.loop_mapping = 'POLYINTERP_NEAREST'
        mod.layers_vcol_loop_select_src = 'ALL'
        mod.layers_vcol_loop_select_dst = 'NAME'

        deps = bpy.context.evaluated_depsgraph_get()
        eval_ob = tmp_ob.evaluated_get(deps)
        eval_me = eval_ob.to_mesh()
        try:
            ev_attr = eval_me.color_attributes.get(pack_name)
            if ev_attr is not None and len(ev_attr.data) == n_l:
                out_buf = np.empty(n_l * 4, dtype=np.float32)
                ev_attr.data.foreach_get('color', out_buf)
                rgba = out_buf.reshape(n_l, 4)
        finally:
            eval_ob.to_mesh_clear()
    finally:
        bpy.data.objects.remove(tmp_ob, do_unlink=True)
        if tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)
        stale_ref = ref_me.color_attributes.get(pack_name)
        if stale_ref is not None:
            ref_me.color_attributes.remove(stale_ref)

    if rgba is None:
        return []
    transferred = []
    uv2_out = np.ascontiguousarray(rgba[:, 0:2], dtype=np.float32).reshape(-1)
    real_uv2 = me.uv_layers.get(REF_UV2_NAME) or me.uv_layers.new(name=REF_UV2_NAME)
    real_uv2.data.foreach_set('uv', uv2_out)
    transferred.append(REF_UV2_NAME)
    if has_uv3:
        uv3_out = np.ascontiguousarray(rgba[:, 2:4], dtype=np.float32).reshape(-1)
        real_uv3 = me.uv_layers.get(REF_UV3_NAME) or me.uv_layers.new(name=REF_UV3_NAME)
        real_uv3.data.foreach_set('uv', uv3_out)
        transferred.append(REF_UV3_NAME)
    return transferred


def transfer_from_fbx(context, root, fbx_path):
    """从参考 FBX 向未配置的 PMX 角色投射平滑描边法线、顶点色粗细与额外 UV。

    严禁在已配置完成的模型上运行，以保护 authored-mesh 基线守卫。
    """
    if root is None or getattr(root, 'mmd_type', '') != 'ROOT':
        raise RuntimeError('请先选中要预处理的 MMD 根节点')
    if root.get('zzz_run') or root.get('zzz_phase'):
        raise RuntimeError('该模型已经配置过仿ZZZ渲染；请先回退到配置前再执行参考 FBX 空间投射')

    path = Path(str(fbx_path or '')).expanduser()
    if not path.is_file():
        raise FileNotFoundError('参考 FBX 文件不存在: ' + str(fbx_path))
    if not hasattr(bpy.ops, 'import_scene') or not hasattr(bpy.ops.import_scene, 'fbx'):
        raise RuntimeError('当前 Blender 环境缺少 FBX 导入插件（import_scene.fbx）')

    _, Model = mmd_adapter.native()
    rig = Model(root)
    pmx_meshes = list(rig.meshes())
    if not pmx_meshes:
        raise RuntimeError('选中的 MMD 模型下未找到网格对象')

    pmx_min, pmx_max = _world_bounds(pmx_meshes)
    if pmx_min is None or (pmx_max.z - pmx_min.z) <= 1e-5:
        raise RuntimeError('无法计算 PMX 角色包围盒高度')
    pmx_height = pmx_max.z - pmx_min.z
    pmx_foot = Vector(((pmx_min.x + pmx_max.x) * 0.5, (pmx_min.y + pmx_max.y) * 0.5, pmx_min.z))

    # 快照导入前的全部数据块，确保 finally 块 100% 回收临时 FBX 残留
    before_ids = {bank: set(getattr(bpy.data, bank)) for bank in _TEMP_ID_BANKS}
    prev_active = context.view_layer.objects.active
    prev_selected = [o for o in context.scene.objects if o.select_get()]

    try:
        bpy.ops.import_scene.fbx(filepath=str(path.resolve()))
        new_objects = [ob for ob in bpy.data.objects if ob not in before_ids['objects']]
        imported_meshes = [ob for ob in new_objects if ob.type == 'MESH' and ob.data and len(ob.data.vertices) > 0]
        if not imported_meshes:
            raise RuntimeError('参考 FBX 中未找到任何有效网格')

        filtered = [ob for ob in imported_meshes if not _is_excluded_ref_name(ob.name)]
        ref_parts = filtered if filtered else imported_meshes

        # 将参考部件应用当前变换并合并为单一参考网格
        bpy.context.view_layer.update()
        _select_only(context, ref_parts, active=ref_parts[0])
        if len(ref_parts) > 1:
            bpy.ops.object.join()
        ref_ob = context.view_layer.objects.active
        # 断开父级并烘焙世界矩阵，方便统一按脚底中心与身高对齐
        mw = ref_ob.matrix_world.copy()
        ref_ob.parent = None
        ref_ob.matrix_world = mw
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

        ref_min, ref_max = _world_bounds([ref_ob])
        if ref_min is None or (ref_max.z - ref_min.z) <= 1e-5:
            raise RuntimeError('参考 FBX 网格高度无效，无法对齐')
        ref_height = ref_max.z - ref_min.z
        ref_foot = Vector(((ref_min.x + ref_max.x) * 0.5, (ref_min.y + ref_max.y) * 0.5, ref_min.z))
        scale_ratio = pmx_height / ref_height

        # 先把脚底移至原点 -> 按身高比缩放 -> 平移至 PMX 脚底中心
        ref_ob.location = -ref_foot
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
        ref_ob.scale = (scale_ratio, scale_ratio, scale_ratio)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        ref_ob.location = pmx_foot
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

        _build_welded_smooth_normals(ref_ob)
        bpy.context.view_layer.update()

        normal_count = 0
        color_count = 0
        uv_names = set()
        for pmx_ob in pmx_meshes:
            if _encode_smooth_normals_to_local_frame(pmx_ob, ref_ob):
                normal_count += 1
            if _transfer_vertex_colors(pmx_ob, ref_ob):
                color_count += 1
            uv_names.update(_transfer_extra_uvs(pmx_ob, ref_ob))

        root['zzz_fbx_transfer'] = str(path.name)
        return {
            'fbx': str(path.resolve()),
            'pmx_meshes': len(pmx_meshes),
            'ref_parts_used': len(ref_parts),
            'scale_ratio': round(float(scale_ratio), 5),
            'smooth_normal_meshes': normal_count,
            'vertex_color_meshes': color_count,
            'extra_uvs': sorted(uv_names),
        }
    finally:
        # 彻底清理全部临时 FBX 数据块，保证零数据块泄漏
        transient = set()
        for bank in _TEMP_ID_BANKS:
            transient.update(set(getattr(bpy.data, bank)) - before_ids[bank])
        if transient:
            try:
                bpy.data.batch_remove(ids=transient)
            except Exception:
                LOG.warning('清理参考 FBX 临时数据块时出现异常', exc_info=True)
        # 恢复原先选中状态
        for ob in list(context.scene.objects):
            ob.select_set(ob in prev_selected)
        if prev_active and prev_active.name in bpy.data.objects:
            context.view_layer.objects.active = prev_active
