# SPDX-License-Identifier: GPL-3.0-or-later
"""通用节点树自动防重叠排版与中文语义标签引擎。

适用于 ShaderNodeTree、GeometryNodeTree 与 CompositorNodeTree：
- 基于节点实际端口与预览区域估算包围盒，按拓扑列严格分栏排布，确保打开节点编辑器无重叠；
- 支持 `skip_nodes`（例如 game_bridge 包装时保持原 MMD 节点不动，仅将新增节点整齐排在右侧）；
- 为未写自定义 label 的运算节点自动补充清晰中文意图标签（绝不改动 node.name，保护既有查找契约）。
"""

# 含内置预览或大面板控件的节点最小宽高估算（无头模式 node.dimensions 恒为 0）
_WIDE_TALL_NODES = {
    'ShaderNodeTexImage': (248.0, 260.0),
    'CompositorNodeImage': (248.0, 250.0),
    'GeometryNodeImageTexture': (248.0, 250.0),
    'ShaderNodeValToRGB': (248.0, 210.0),
    'CompositorNodeValToRGB': (248.0, 210.0),
    'CompositorNodeRLayers': (248.0, 290.0),
    'CompositorNodeComposite': (180.0, 130.0),
    'CompositorNodeViewer': (180.0, 130.0),
    'ShaderNodeMapping': (180.0, 230.0),
    'ShaderNodeTexNoise': (180.0, 220.0),
    'ShaderNodeHueSaturation': (180.0, 170.0),
    'ShaderNodeMapRange': (180.0, 210.0),
}

_TALL_BASE_NODES = {
    'ShaderNodeMix', 'ShaderNodeMixRGB', 'ShaderNodeBsdfGlossy',
    'ShaderNodeBsdfPrincipled', 'ShaderNodeNormalMap', 'ShaderNodeVectorTransform',
    'ShaderNodeAmbientOcclusion', 'ShaderNodeLayerWeight', 'ShaderNodeLightEvaluation',
    'ShaderNodeLightInfo', 'ShaderNodeShadowRaycast', 'ShaderNodeLightAccumulation',
    'GeometryNodeCaptureAttribute',
    'GeometryNodeObjectInfo', 'GeometryNodeSampleIndex', 'GeometryNodeSeparateGeometry',
    'GeometryNodeStoreNamedAttribute', 'CompositorNodeMixRGB', 'CompositorNodeBlur',
    'CompositorNodeGlare', 'CompositorNodeFilter', 'CompositorNodeTransform',
}

_MATH_OP_LABELS = {
    'ADD': '相加', 'SUBTRACT': '相减', 'MULTIPLY': '相乘', 'DIVIDE': '相除',
    'MULTIPLY_ADD': '乘加', 'POWER': '幂运算', 'LOGARITHM': '对数', 'SQRT': '开平方',
    'INVERSE_SQRT': '平方根倒数', 'ABSOLUTE': '绝对值', 'MINIMUM': '取较小值',
    'MAXIMUM': '取较大值', 'LESS_THAN': '小于判定', 'GREATER_THAN': '大于判定',
    'SIGN': '取符号', 'COMPARE': '近似相等', 'SMOOTH_MIN': '平滑较小值',
    'SMOOTH_MAX': '平滑较大值', 'ROUND': '四舍五入', 'FLOOR': '向下取整',
    'CEIL': '向上取整', 'TRUNC': '截断取整', 'FRACT': '取小数部分', 'MODULO': '取余',
    'FLOORED_MODULO': '循环取余', 'SINE': '正弦', 'COSINE': '余弦',
    'ARCCOSINE': '反余弦', 'ARCSINE': '反正弦', 'ARCTAN2': '反正切',
}

_VMATH_OP_LABELS = {
    'ADD': '向量相加', 'SUBTRACT': '向量相减', 'MULTIPLY': '向量逐项相乘',
    'DIVIDE': '向量逐项相除', 'MULTIPLY_ADD': '向量乘加', 'CROSS_PRODUCT': '叉积',
    'PROJECT': '向量投影', 'REFLECT': '向量反射', 'DOT_PRODUCT': '点积',
    'DISTANCE': '距离计算', 'LENGTH': '向量长度', 'SCALE': '向量缩放',
    'NORMALIZE': '向量归一化', 'ABSOLUTE': '向量绝对值', 'MINIMUM': '向量取较小',
    'MAXIMUM': '向量取较大', 'FLOOR': '向量取整', 'FRACTION': '向量小数',
}

_BLEND_LABELS = {
    'MIX': '线性混合', 'ADD': '相加混合', 'MULTIPLY': '正片叠底',
    'SCREEN': '滤色叠加', 'OVERLAY': '叠加混合', 'LIGHTEN': '变亮混合',
    'DARKEN': '变暗混合', 'SUBTRACT': '相减混合', 'DIFFERENCE': '差值混合',
}

_NODE_TYPE_LABELS = {
    'ShaderNodeNewGeometry': '几何表面信息',
    'ShaderNodeTexCoord': '纹理坐标',
    'ShaderNodeUVMap': 'UV 贴图坐标',
    'ShaderNodeAttribute': '读取几何属性',
    'ShaderNodeOutputMaterial': '材质最终输出',
    'ShaderNodeOutputAOV': '写入自定义 AOV',
    'ShaderNodeMixShader': '着色器混合',
    'ShaderNodeAddShader': '着色器叠加',
    'ShaderNodeBsdfTransparent': '透明着色器',
    'ShaderNodeBsdfDiffuse': '漫反射着色器',
    'ShaderNodeBsdfGlossy': '光泽高光采样',
    'ShaderNodeEmission': '自发光着色器',
    'ShaderNodeShaderToRGB': '着色转 RGB',
    'ShaderNodeRGBToBW': '色彩转灰度',
    'ShaderNodeSeparateColor': '拆解色彩通道',
    'ShaderNodeCombineColor': '合成色彩通道',
    'ShaderNodeSeparateXYZ': '拆解 XYZ 分量',
    'ShaderNodeCombineXYZ': '合成 XYZ 向量',
    'ShaderNodeValToRGB': '颜色渐变映射',
    'ShaderNodeMapRange': '数值范围重映射',
    'ShaderNodeClamp': '数值范围限幅',
    'ShaderNodeGamma': '伽马校正',
    'ShaderNodeHueSaturation': '色相/饱和度/明度',
    'ShaderNodeRGB': '常量颜色',
    'ShaderNodeValue': '常量数值',
    'ShaderNodeTexImage': '图像纹理采样',
    'ShaderNodeTexNoise': '程序化噪声纹理',
    'ShaderNodeTexVoronoi': '泰森多边形噪声',
    'ShaderNodeLightPath': '光线路径判定',
    'ShaderNodeMapping': '纹理坐标变换',
    'ShaderNodeNormalMap': '切线法线贴图',
    'ShaderNodeVectorTransform': '向量空间变换',
    'ShaderNodeLightEvaluation': 'NPR 光照求值',
    'ShaderNodeLightInfo': '灯光信息读取',
    'ShaderNodeShadowRaycast': '阴影射线追踪',
    'ShaderNodeLightAccumulation': '逐灯光累加循环',
    'ShaderNodeAmbientOcclusion': '环境光遮蔽 (AO)',
    'ShaderNodeLayerWeight': '视角菲涅尔权重',
    'GeometryNodeJoinGeometry': '合并几何体',
    'GeometryNodeSetPosition': '设置顶点位置',
    'GeometryNodeSetMeshNormal': '写入自定义法线',
    'GeometryNodeFlipFaces': '翻转面朝向',
    'GeometryNodeMergeByDistance': '按距离合并焊缝',
    'GeometryNodeDeleteGeometry': '删除选定几何',
    'GeometryNodeSeparateGeometry': '分离选定几何',
    'GeometryNodeSetShadeSmooth': '设置平滑着色',
    'GeometryNodeSubdivideMesh': '网格细分',
    'GeometryNodeCaptureAttribute': '捕获几何属性',
    'GeometryNodeStoreNamedAttribute': '写入命名属性',
    'GeometryNodeInputNamedAttribute': '读取命名属性',
    'GeometryNodeInputPosition': '顶点位置',
    'GeometryNodeInputNormal': '几何法线',
    'GeometryNodeInputMaterialIndex': '材质槽索引',
    'GeometryNodeInputMeshIsland': '网格连通岛索引',
    'GeometryNodeInputMeshFaceArea': '多边形面积',
    'GeometryNodeAccumulateField': '按组累加场值',
    'GeometryNodeObjectInfo': '物体变换信息',
    'GeometryNodeSampleNearest': '采样最近点索引',
    'GeometryNodeSampleIndex': '按索引采样属性',
    'GeometryNodeSwitch': '条件分支切换',
    'GeometryNodeFaceOfCorner': '拐角所属面索引',
    'GeometryNodeCornersOfFace': '面的拐角索引',
    'GeometryNodeVertexOfCorner': '拐角对应顶点',
    'GeometryNodeFieldAtIndex': '按索引求值场',
    'GeometryNodeImageTexture': '几何图像采样',
    'FunctionNodeCompare': '条件比较',
    'FunctionNodeRotateVector': '按旋转四元数转向量',
    'FunctionNodeSeparateColor': '拆解色彩通道',
    'FunctionNodeCombineColor': '合成色彩通道',
    'CompositorNodeRLayers': '渲染层输入',
    'CompositorNodeComposite': '合成最终输出',
    'CompositorNodeViewer': '查看器输出',
    'CompositorNodeImage': '合成图像源',
    'CompositorNodeAlphaOver': 'Alpha 叠层合成',
    'CompositorNodeBlur': '高斯模糊',
    'CompositorNodeScale': '画面缩放',
    'CompositorNodeTranslate': '画面平移',
    'CompositorNodeSetAlpha': '重写 Alpha 通道',
    'CompositorNodeSeparateColor': '拆解色彩通道',
    'CompositorNodeCombineColor': '合成色彩通道',
    'CompositorNodeMath': '数值运算',
    'CompositorNodeMapRange': '数值范围重映射',
    'CompositorNodeColorBalance': '色彩平衡',
    'CompositorNodeGlare': '辉光滤镜',
    'CompositorNodeDisplace': '像素偏移位移',
    'CompositorNodeMapUV': '按 UV 采样贴图',
    'CompositorNodeRelativeToPixel': '相对尺寸转像素',
    'CompositorNodeSwitch': '条件开关',
    'CompositorNodeValue': '常量数值',
    'CompositorNodeRGB': '常量颜色',
    'CompositorNodeValToRGB': '渐变映射',
    'CompositorNodeInvert': '反相',
    'CompositorNodeImageInfo': '图像尺寸信息',
    'CompositorNodeLensdist': '镜头色散',
    'CompositorNodeEllipseMask': '椭圆暗角遮罩',
    'CompositorNodeNormal': '法线点乘',
    'GeometryNodeIsViewport': '仅视口求值',
    'GeometryNodeInputActiveCamera': '读取活动相机',
    'ShaderNodeVectorRotate': '向量旋转',
    'ShaderNodeTexWave': '程序化条纹波',
    'ShaderNodeTexChecker': '棋盘格纹理',
    'ShaderNodeBackground': '世界背景着色',
    'ShaderNodeOutputWorld': '世界背景输出',
}


def make_frame(tree, label, color=None):
    """创建中文分区 NodeFrame，配合 layout_tree(..., frame_order=...) 分阶段防重叠排布。"""
    fr = tree.nodes.new('NodeFrame')
    fr.location = (0.0, 0.0)
    fr.shrink = True
    fr.label = label
    if color is not None:
        fr.use_custom_color = True
        fr.color = color
    return fr


def estimate_node_size(node):
    """估算节点在节点编辑器中的像素宽高 (width, height)，兼容无头模式。"""
    idn = getattr(node, 'bl_idname', '')
    if idn == 'NodeReroute':
        return (28.0, 28.0)
    vis_in = sum(1 for s in getattr(node, 'inputs', ()) if not getattr(s, 'hide', False) and getattr(s, 'enabled', True))
    vis_out = sum(1 for s in getattr(node, 'outputs', ()) if not getattr(s, 'hide', False) and getattr(s, 'enabled', True))
    raw_w = float(getattr(node, 'width', 140.0) or 140.0)
    if idn in _WIDE_TALL_NODES:
        mw, mh = _WIDE_TALL_NODES[idn]
        w = max(raw_w, mw)
        h = max(mh, 56.0 + 24.0 * max(vis_in, vis_out, 1))
        return (w, h)
    w = max(raw_w, 165.0)
    if idn.endswith('Group'):
        w = max(w, 210.0)
        base_h = 112.0
    elif idn in _TALL_BASE_NODES:
        base_h = 128.0
    else:
        base_h = 92.0
    h = max(base_h, 54.0 + 24.0 * max(vis_in, vis_out, 1))
    return (w, h)


def infer_node_label(node):
    """根据节点类型与操作模式推断直观中文标签，供未标注节点自动补全。"""
    idn = getattr(node, 'bl_idname', '')
    if idn in ('ShaderNodeMath', 'CompositorNodeMath'):
        op = getattr(node, 'operation', '')
        lbl = _MATH_OP_LABELS.get(op, op or '数学运算')
        return lbl + '（限幅）' if getattr(node, 'use_clamp', False) else lbl
    if idn == 'ShaderNodeVectorMath':
        op = getattr(node, 'operation', '')
        return _VMATH_OP_LABELS.get(op, op or '向量运算')
    if idn in ('ShaderNodeMix', 'ShaderNodeMixRGB', 'CompositorNodeMixRGB'):
        bt = getattr(node, 'blend_type', 'MIX')
        return _BLEND_LABELS.get(bt, '混合')
    if idn == 'FunctionNodeCompare':
        op = getattr(node, 'operation', '')
        return {'EQUAL': '等于判定', 'NOT_EQUAL': '不等判定', 'GREATER_THAN': '大于判定',
                'LESS_THAN': '小于判定'}.get(op, '条件比较')
    if idn.endswith('Group') and getattr(node, 'node_tree', None):
        return f'节点组：{node.node_tree.name}'
    if idn == 'ShaderNodeOutputAOV':
        aov = getattr(node, 'aov_name', '') or getattr(node, 'name', '')
        return f'输出 AOV：{aov}' if aov else '写入自定义 AOV'
    if idn == 'ShaderNodeAttribute':
        an = getattr(node, 'attribute_name', '')
        return f'读取属性：{an}' if an else '读取几何属性'
    if idn == 'GeometryNodeInputNamedAttribute':
        inp = node.inputs.get('Name') if hasattr(node, 'inputs') else None
        an = getattr(inp, 'default_value', '') if inp is not None else ''
        return f'读取属性：{an}' if an else '读取命名属性'
    if idn == 'GeometryNodeStoreNamedAttribute':
        inp = node.inputs.get('Name') if hasattr(node, 'inputs') else None
        an = getattr(inp, 'default_value', '') if inp is not None else ''
        return f'写入属性：{an}' if an else '写入命名属性'
    if idn in ('ShaderNodeTexImage', 'CompositorNodeImage', 'GeometryNodeImageTexture'):
        im = getattr(node, 'image', None)
        if im is not None and getattr(im, 'name', ''):
            return f'贴图：{im.name}'
    return _NODE_TYPE_LABELS.get(idn, '')


def auto_label_nodes(tree, *, skip_nodes=None):
    """为节点树中缺失 label 的节点补充中文功能标签（保留既有自定义标签，不改动 node.name）。"""
    skip = set(skip_nodes) if skip_nodes else set()
    for n in tree.nodes:
        if n in skip or n.bl_idname in ('NodeFrame', 'NodeGroupInput', 'NodeGroupOutput', 'NodeReroute'):
            continue
        if not (getattr(n, 'label', '') or '').strip():
            lbl = infer_node_label(n)
            if lbl:
                n.label = lbl


def hide_unused_group_inputs(tree):
    """隐藏 NodeGroupInput 上未连线的冗余插座，减少视觉杂乱。"""
    inputs = [n for n in tree.nodes if n.bl_idname == 'NodeGroupInput']
    linked = [n for n in inputs if any(s.is_linked for s in n.outputs)]
    for node in inputs:
        if node not in linked and len(linked) > 0:
            tree.nodes.remove(node)
            continue
        for sock in node.outputs:
            if sock.bl_idname == 'NodeSocketVirtual':
                continue
            sock.hide = not sock.is_linked
        node.width = max(float(getattr(node, 'width', 140.0) or 140.0), 175.0)


def layout_tree(
    tree,
    *,
    frame_order=None,
    x_gap=110.0,
    y_pad=64.0,
    frame_gap=160.0,
    origin_x=0.0,
    origin_y=0.0,
    auto_label=True,
    skip_nodes=None,
    hide_unused_inputs=True,
):
    """确定性拓扑分列防重叠排版引擎。

    - 若提供 `skip_nodes`，跳过这些节点（如原生 MMD 节点）不改其位置与标签；
    - 若提供 `frame_order`，各阶段 Frame 占据互不相交的 X 列区间，确保 Frame 框绝不交叠；
    - 节点之间保证水平间距 `>= x_gap`、垂直间距 `>= y_pad`，打开节点编辑器即可清晰阅读。
    """
    if tree is None:
        return
    skip = set(skip_nodes) if skip_nodes else set()
    if hide_unused_inputs and not skip:
        hide_unused_group_inputs(tree)
    if auto_label:
        auto_label_nodes(tree, skip_nodes=skip)

    for fr in tree.nodes:
        if fr.bl_idname == 'NodeFrame' and fr not in skip:
            fr.location = (0.0, 0.0)
            fr.shrink = True

    nodes = [n for n in tree.nodes if n.bl_idname != 'NodeFrame' and n not in skip]
    if not nodes:
        return

    node_set = set(nodes)
    index_of = {n: idx for idx, n in enumerate(nodes)}
    preds = {n: [] for n in nodes}
    succs = {n: [] for n in nodes}
    for link in tree.links:
        fn, tn = link.from_node, link.to_node
        if fn in node_set and tn in node_set and fn is not tn:
            if fn not in preds[tn]:
                preds[tn].append(fn)
                succs[fn].append(tn)

    frame_rank = {}
    if frame_order:
        for r, fr in enumerate(frame_order):
            if fr is not None:
                frame_rank[fr] = r

    _END_TYPES = ('NodeGroupOutput', 'ShaderNodeOutputMaterial', 'ShaderNodeOutputWorld',
                  'CompositorNodeComposite', 'CompositorNodeViewer')

    def stage_of(n):
        if n.bl_idname in _END_TYPES:
            return (len(frame_order) if frame_order else 0) + 1
        p = n.parent
        while p is not None and p not in frame_rank:
            p = p.parent
        if p in frame_rank:
            return frame_rank[p]
        return len(frame_order) if frame_order else 0

    # Kahn 拓扑排序（同层按创建顺序稳定打破平局）
    in_deg = {n: len(preds[n]) for n in nodes}
    queue = sorted([n for n, d in in_deg.items() if d == 0], key=lambda n: index_of[n])
    topo = []
    while queue:
        cur = queue.pop(0)
        topo.append(cur)
        for nxt in succs[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)
                queue.sort(key=lambda n: index_of[n])
    for n in nodes:
        if n not in topo:
            topo.append(n)

    # 按阶段分别计算相对列号，再全局依次拼列
    stage_groups = {}
    for n in topo:
        stage_groups.setdefault(stage_of(n), []).append(n)

    col = {}
    global_col_offset = 0
    for st in sorted(stage_groups):
        st_nodes = stage_groups[st]
        local_col = {}
        for n in st_nodes:
            same_preds = [p for p in preds[n] if stage_of(p) == st]
            if not same_preds or n.bl_idname == 'NodeGroupInput':
                local_col[n] = 0
            else:
                local_col[n] = max(local_col[p] for p in same_preds) + 1
        max_lc = max(local_col.values()) if local_col else 0
        for n, lc in local_col.items():
            col[n] = global_col_offset + lc
        global_col_offset += max_lc + 1

    cols = {}
    for n, c in col.items():
        cols.setdefault(c, []).append(n)

    col_x = {}
    cur_x = float(origin_x)
    sorted_cols = sorted(cols)
    prev_stage = None
    for c in sorted_cols:
        st = stage_of(cols[c][0])
        if prev_stage is not None and st != prev_stage:
            cur_x += frame_gap
        col_x[c] = cur_x
        max_w = max(estimate_node_size(n)[0] for n in cols[c])
        cur_x += max_w + x_gap
        prev_stage = st

    node_y = {}
    for c in sorted_cols:
        c_nodes = cols[c]

        def sort_key(n):
            p_ys = [node_y[p] for p in preds[n] if p in node_y]
            if p_ys:
                return (-sum(p_ys) / len(p_ys), index_of[n])
            return (-float(n.location.y), index_of[n])

        c_nodes.sort(key=sort_key)
        sizes = [estimate_node_size(n) for n in c_nodes]
        total_h = sum(h for _, h in sizes) + y_pad * max(len(c_nodes) - 1, 0)
        cur_y = float(origin_y) + total_h * 0.5
        for n, (_, h) in zip(c_nodes, sizes):
            n.location = (col_x[c], cur_y)
            node_y[n] = cur_y - h * 0.5
            cur_y -= (h + y_pad)
