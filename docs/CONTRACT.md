# v0.9.7.1 通用绝区零、纯 PMX、Blender 5.3 原生 NPR 与多人同场渲染合同

## v0.9.6 契约变更摘要

- **高度归一化 3-tap 屏幕边缘光 v5**：合成器屏幕边缘光（`ZZZ_ScreenSpaceRim`）按输出高度归一化偏移，并采用 3-tap 邻域深度差采样，避免不同分辨率与画幅比例下边缘光粗细不一致或单侧偏移。
- **可选镜头色散（`Chromatic`）**：后期合成链支持可选镜头色散强度参数 `Chromatic`，默认 `0.0`（关闭），保持既有渲染结果零变化；仅在用户显式开启时生效。
- **关眼透自动休眠眼部视图层与精确放行校验**：当场景关闭眼透时，眼部专属视图层（`ZZZ_Eye_*`）自动休眠（跳过额外渲染开销）；校验层仅对受控状态做精确放行，不放宽拓扑与非白名单属性哈希。
- **播放加速发影短路与视口临时跳过描边焊接**：视口播放加速期间自动短路实时光栅发影重算，并临时跳过描边几何焊接以提升播放帧率；停止播放与 F12 正式渲染仍恢复完整发影与描边焊接。
- **纯程序化 15° 动态背景（`ZZZ_SCROLLING_BG`）**：新增纯程序化生成的 15° 倾斜滚动背景预设 `ZZZ_SCROLLING_BG`，不依赖任何外部图片或游戏解包资产。
- **NLA 合并倍帧与物理闭环**：60fps 倍帧流程兼容 NLA 轨道合并缩放，并与场景物理构建/清理流程形成闭环校验，避免倍帧与刚体解算时基错位。

## v0.8.28 视口预览

- 默认关闭两种预览开关。近似眼透以配置时的眼部边界为范围，跟随头部姿态、视角和前向深度，仅影响已着色的头发本体。
- 播放加速只跳过视口皮肤细分。停止播放或重新打开工程后退出播放状态。F12 保持原有双层眼透、描边与皮肤细分设置。
- 贴图依赖遍历在一次检查内共享组输出和 AOV 索引，并保留实例路径。网格摘要格式和正式材质端口保持一致。

## v0.8.27 映射与视口检查

- UV 只处理游戏资源模式中没有图集证据、没有几何绑定、没有有效关联的普通槽位。像素匹配使用有效源 Alpha、纹理变化和候选分差，并要求有相容 JSON。命中后保留原图与透明度，只借用游戏数据贴图。
- 无源图时，UV 边界结合贴图变化和可用的材质 ID 通道给出候选。低分差或超出候选数量上限时保留原材质。保存的手动映射优先。
- 材质槽高亮是当前视口的临时叠加绘制。定位只调整视角，保存工程或正式渲染无需处理额外对象。

## v0.8.26 材质分类和重扫

- 发饰复合词优先于头发关键词。独立唇部贴花使用 `face_decal`、Domain 2、无描边，不写 Eye / Eyebrow AOV。游戏模式按脸部图集证据匹配 Face JSON，纯 PMX 使用模型贴图。口腔仍为 `mouth`。
- 扫描缓存纳入原生材质中英文名、透明度、描边开关、双面标记及球面贴图类型。重扫时读取当前 MMD Alpha，最终透明度仍通过原生 Morph 桥接。
- 本次不改变 SDF 插值、着色器公共端口或网格与着色器摘要格式。

## 用户要求与范围
- 用户自行用 MMD Tools 导入 PMX，侧边栏**默认仍为「绝区零游戏资源」模式**（需选择对应角色的游戏 JSON / 贴图目录）；勾选「**纯 PMX 免资源**」后无需任何解包 JSON / DNMA 贴图，可直接对无解包资源的绝区零 PMX 及原神 / 星铁 / 鸣潮 / 通用 MMD 模型一键生成仿绝区零风格化渲染。
- 两种模式共用同一套原生分材质（`native_split`）、原 Material ID / Diffuse & Alpha Morph 桥接（`game_bridge`）、屏幕等宽动态描边（`outline_geometry`）、前刘海眼/眉分离透出与 Blender 5.3 原生 NPR 后期链（`ZZZ_EyeThrough` / 3D LUT / 屏幕 Rim v5 / 3 级金字塔 MultiBloom / 可选 `Chromatic` 色散）以及 `00/01/02` 完整文件回退和物理兼容。运行时代码依然**不包含**任何角色名白名单、专用 profile、模型路径或版权资产。
- **有资源模式（`GAME_JSON`）边界零退化**：API 默认 `mode='GAME_JSON'`，资源目录缺失/无效仍整体阻断，单个材质槽证据不足保留 MMD 原材质（`keep_original`），`zzz_mapping.json` 手选机制不变。
- **纯 PMX 免资源模式（`PMX_STYLIZED`）边界**：按材质名（中/日/英/UE `MI_`/鸣潮拼音）、贴图/`mmd_sphere_tex`/`mmd_toon_tex` 及该槽实际 UV 落区的源贴图 Alpha 分布自动识别语义域（含不写眼透 AOV 的 `face_decal` 贴花域）与 9 类质感预设（`cloth`/`skin`/`leather`/`stocking`/`metal`/`weapon`/`hair`/`emissive`/`fx`）；脸部支持自适应纯数学 SDF（按当前模型鼻尖/UV 锚点实时合成 512×512 Non-Color 图像）、UV 无关 3D 头部椭球平滑法线（`ZZZ_Toon_Core.Face Normal Mix`）及可选自定义 SDF 外挂。该模式用于免资源快速风格化近似，不声称等同于对应游戏原 Shader 或游戏解包参数的逐项还原。

## 原生数据、Morph 与事务
- **实际调用** `bpy.ops.mmd_tools.separate_by_materials(clean_shape_keys=False)`，在渲染场景创建与着色之前执行；环境预检可以在先。Object / Mesh 身份、名称、局部顶点 / 材质槽 / 面索引允许改变，不承诺“不拆网格”或原 Object / Mesh ID 不变。逐面原 Material 数据块与已初始化的原生 Material ID 保留，不按 MainTex 合并、不用新渲染 Material 重定向目标，不重绑 / 自动权重。
- **exact provenance 是分离准入证据。** 临时原 POINT / EDGE / CORNER / FACE 索引核对坐标、全部命名权重（含零权重、unused 组与锁）、全部形态键坐标及元数据、UV active / render / clone 与默认颜色层结构、边 / 角 / 绕序、逐面原 Material / smooth 与作者属性原始存储；原 FACE / CORNER 恰好一次，POINT / EDGE 全覆盖并允许材质边界复制。原骨名称、rest / 父级不变。作者法线保护 signed-short2、sharp / smooth 与边 / 角拓扑，不以四舍五入语义哈希或运行时 `corner_normals` 替代；只在原层存在且来源子集全 False 时按原索引恢复分离省略的 sharp / 现有 UV pin BOOLEAN 存储，记计数与字节哈希，其它缺失阻断、不重算法线。
- **直接迁移** 材质 Morph `related_mesh_data` 至含同一原 Material 的分部 Mesh，保留 `material_data` 与数值 `material_id`；“全部材质”无专属 Mesh，使用 `None`。记录迁移及初始化证据，不删除 / 重建 Morph、不要求用户手绑。负值未初始化 Material ID 仅通过 MMD Tools 原生 API 在 `00` 后初始化，不把重复 ID 或不唯一 legacy 目标当可自动修复的输入。
- provenance、Morph 与骨架检查后清理临时标记 / 原生 SDEF 运行时缓存，建立分离后严格作者数据基线；场景 / 材质挂接须匹配该基线。旧式 UV Morph `DATA`、`_temp` 材质预览、`__uv.` 预览、特定 Mesh-only drivers、以原网格为目标的外部约束 / 修改器等按 `native_split` 诊断阻断。空网格、共享 / 只读数据与不唯一目标不隐式迁就；建议在干净导入副本配置后再加动作 / 物理，复杂自定义动画需独立验证。
- 原生 MMD shader 节点保留。私有节点组暴露实例 Diffuse / Alpha 输入，使之后正常材质 Morph 绑定仍可驱动游戏表面和描边；不保证所有 Ambient / Specular / Sphere 参数与原游戏或全部 MME 效果等效。
- 原材质 Alpha 通过同一原 Material 同时控制表面与生成描边。shell 仅存在于**分部**的修改器求值，以 FACE 属性区分原面 / shell、屏蔽 shell 的 AOV 写入，不写回分部 Mesh、不插入替代材质槽；这不否认原生分离已改变网格布局。
- 顺序为：输入预检 → **`00_配置前完整回退.blend`** → 原生分离 / provenance / Morph 迁移 → **`01_原生分材质_着色前回退.blend`** → 渲染场景 → 材质 → 严格检查与保存。`00` 是恢复原布局、重新配置的权威起点，成功配置面板默认指向它；`01` 是已分离但未着色的中间文件，报告 `separated_checkpoint` 定位它，不是半完成状态重跑入口。
- 原生物理独立显式构建已有刚体 / 关节；构建前另存最近 **`02_原生物理构建前回退.blend`**（可带序号，含新增动作），物理失败使用最新 `02`。构建不代表缓存烘焙、无穿模、任意跳帧一致或任意舞蹈认证，不清理用户缓存。
- 唯一输出目录、禁止覆盖输入 / 既有工程 / 回退点。重复配置严格验证后才 no-op，不叠加节点 / 修改器 / 物理，不重算基线掩盖改动；旧版本必须从原工程或 `00` 开始。源 / 渲染场景共享分部模型数据，切场景不撤销分离或桥接；打开完整文件回退会放弃未保存状态。

## 可验证的 Blender 5.3 原生 NPR 视觉策略
- 新 `render_policy = mmd-npr53.v1` 与 mesh schema 分开验证；旧 0.2.1 ~ 0.7.0 配置不得自动重采样 shader 基线。必须从原 PMX / `00` 重新配置。
- **Blender 5.3 原生 NPR 与丝袜/武器/FX 合同**：主线统一运行于官方 Blender 5.3+ EEVEE 原生 NPR（`LightEvaluation` / `ShadowRaycast` / `LightInfo` / `LightAccumulation` + `compositing_node_group`）；旧 Goo Engine 4.4 架构已自 v0.8 起冻结、仅作历史归档参考（不再维护或纳入现行主线）。新增 `stocking`（视角菲涅尔透肉曲线，默认在游戏资源模式关闭透肉、纯 PMX 预设按需开启）、`weapon`（高对比金属与刃口自发光）、`fx`（加色与透明混合路径协同 HDR Bloom、自动关闭投影与描边）三大独立域与预设。
- **v0.8.1 修复口径**：5.3 接触阴影改由近场 `AmbientOcclusion`（`only_local`，距离 `0.02 × Model Scale`）提供，强度由新输入 `Contact Strength` 控制（0 = 关闭，回到旧的无接触阴影行为）；`ShadowRaycast.Softness` 提升为输入 `Shadow Softness`（默认 2.0）。`ZZZ_Toon_Core` 对外基础端口 78 个（另附插件专属 `NPR_EXTENSION_INPUTS` 35 个扩展端口）。
- **v0.6.0（历史归档）舞台与透明通道合同**：合成器末尾通过 `CompositorNodeSetAlpha`（`ZZZ_PreserveAlpha`, `REPLACE_ALPHA`）从渲染层回传 Alpha 通道，使 `TRANSPARENT` 舞台仅靠切换 `scene.render.film_transparent = True` 即可输出纯净透明底 PNG，不破坏 `validation.scene_gate` 合成器拓扑哈希。所有程序化舞台地面/背景/展示台/独立投影灯与可选防穿透碰撞地板统一使用 `zzz_stage_owner` 与 `zzz_stage_role` 属性，收口于 `ZZZ_舞台_<owner[:8]>`（且对 `Eye` ViewLayer `exclude = True`），严禁携带 `zzz_owner`。
- **v0.6.0（历史归档）MMD 30→60fps 安全倍帧合同**：同步 ×2 缩放骨架、`ShapeKey`、根/材质 Morph 与可选相机/父级空物体 `Action`（含 1 帧硬切镜自动 `CONSTANT` 保护与可逆 30fps 还原），标记 `zzz_scaled_60fps` 防止二次误倍帧；若角色已构建物理则显式提示用户先 Clean Physics 再于 60fps 下重 Build。
- **v0.6.0（历史归档）公共脸部 SDF 兜底与自选支持**：插件 `assets/face_sdf/` 内置 4 张既有公共脸部 SDF 回退贴图（`Female_Face_Lightmap` / `_02` / `_03`、`Male_Face_01_Lightmap`）。角色目录优先使用自身贴图；若 Face JSON 仅引用跨包公共资产而本地缺 `_LightTex`，自动按 `Name` / `m_PathID` 命中对应内置回退贴图（未命中的未知特殊脸型回退自适应纯数学 Face SDF），且允许在「材质映射」中手动切换内置预设或指定本地自定义 SDF 文件。资产清单与替换规划见[资产来源说明](ASSET_ATTRIBUTION.md)。
- 背面剔除保留原材质已开启值与 PMX 单面要求；直接 JSON 表面的明确 `_Cull=2` 不被 `_DoubleSided=1` 取消，眼 / 口 / 贴花域仍用其双面预览策略；借参数的独立叠层保留自己的原生剔除。不是角色 / 槽位特例，也不声称原游戏或所有 Unity pass 剔除等效。
- `eye_shadow` / `eye_shadow_texture` 改为有色 Transparent BSDF，分别保留常量覆盖 / 独立解析 atlas Alpha，再乘原生实例 Alpha；不执行黑色 Forward、描边或 AOV。原 Diffuse Morph 继续以比值驱动透射色；Alpha=0 白色透射。
- **声明式受控热调白名单（`zzz_editable_inputs` / `zzz_editable_image_nodes`）**：仅放行白名单中**未连接且有有限安全上下界**的控件数值调节——覆盖 `EyeShadowTint`（RGBA 0..1）、几何描边 `Global Scale`（0.05..5.0）、合成器 `EyeOpacity`/`BrowOpacity`（0..1）、`Brightness`（边缘光 0..10）、3D LUT `Strength`/`Exposure`/`Mode`（及打包验证过的 `ZZZ_ExternalLUT` 1024×32 Non-Color 槽）、多级 Bloom `Enabled`/`Threshold`/`Intensity`；白名单元数据本身与所有节点/连线/非白名单输入仍由 `validation` 严格哈希锁死。

## 自带 Toon 着色器、后期链、描边与主光
- 渲染不内嵌模板 `.blend`。运行时由 `toon_surface`（v8）与 `toon_outline`（v6）构建：`ZZZ_Toon_Core`（四阶段 13 子模块 + 3D 头部椭球兜底）、`ZZZ_Toon_Maps`、`ZZZ_BaseTint`、`ZZZ_AlphaMul`、`ZZZ_Toon_Outline`，全部带 `zzz_owner` 多角色隔离。
- 新增仿游戏着色通道：`Albedo Purify` 非皮肤反照率色彩提纯、JSON `_AlbedoSmoothness` / `_Glossiness` / `_HighlightShape[1..5]` / `_ShapeSoftness[1..5]`、金属漫反射能量压暗（默认 `0.96`）、`_Emission` 与 `_EmissionColor[1..5]`（配合 `_UseMatCapMask` 复用 `_OtherDataTex2.b` 分段映射）、面部中心高光 `Face Spec`、可选 `Eye_E` / `_EyeColorMap` 叠加与受光动态描边因子。
- **前刘海定向眼透与眼/眉分离**：`ZZZ_Toon_Core` 计算 `Hair Front` 遮罩（前刘海前方为 1、后脑勺/马尾归 0，零代理网格实时跟随头部骨）；`renderer.attach_model` 按语义域将眼/眉分部入 `Eye` 集合、头发入 `Hair` 集合（`Eye` ViewLayer 排除头发与描边壳遮挡，并输出 `Eye` 与 `Eyebrow` 双 VALUE AOV）；`renderer_rim.ZZZ_EyeThrough` 分别控制 `EyeOpacity` 与 `BrowOpacity`。
- **Blender 5.3 原生后期链（`compositor_post.py`）**：链路顺序为 `眼/眉透 → 角色 3D LUT → 屏幕 Rim v5 → 多级 Bloom → 可选镜头色散（Chromatic，默认 0.0）→ Avatar 合成`（仅对角色 Avatar 掩码区域生效）。3D LUT 支持关闭、纯 NumPy 实时生成的 `1024×32` 浮点 EXR 内置 LUT（零游戏版权文件）、以及外部 `1024×32` `.dds` (RGBA16F/32F/8) / `.exr` / `.png`；采样采用 8 角 `CompositorNodeMapUV(NEAREST)` 精确三线性插值避免边界导数串色。停用 EEVEE 单层 Bloom，改用 `ZZZ_MultiBloom` 软膝 3 级金字塔。
- 描边：`toon_outline.ZZZ_Toon_Outline` 结合受光半兰伯特与 `DARK_K` (0.35)；`outline_geometry` 保留 `WIDTH_K` / `SMALL_ISLAND` / `WELD` 及焊后壳体平滑法线（不修改源网格自定义法线），并暴露 `Global Scale`。
- 主光与独立面部主光：`ZZZ_LightHead` 实时输出 `LightDirectionWS` 与 `FaceLightDirectionWS`（默认跟随主光，可在侧栏或「实时外观微调」单独指定面部 `Sun`）。
- 逐槽背面剔除覆盖与 `normal_audit` 保留原材质法线审计保持不变。

## 证据式 MME 重复效果层边界
- **参数关联不等于安全隐藏。** 同源叠层在 100% exact 有向位置 + 全部 UV + 三角 multiplicity 覆盖、独立语义约束及所有排名前兼容 JSON 完整路径 / 数据族唯一时才借参数，保留源色、Alpha 与可见性，不声称动画重复。`MME_DUPLICATE_OFF` 另须完整 weights / 全部 ShapeKey / 作者法线空间等精确证明、无独有三角、无相关 Morph / 动画风险、供体 / 效果层双面一致、可解码 sphere **ADD（`sphere_texture_type == '2'`）** 和源主图全部像素 **Alpha max `<= 0.35`**；主图 / sphere 必须是无 Image 动画的静态 `FILE` / `GENERATED`，序列 / 影片当前帧不能证明时间范围。独立 smooth fan 不能证明、权重不同或任何隐藏证据不足则保留；关联不唯一则阻断。禁用旧 `> 0.995` / round-6 无向位置集合判据，名字、发色与固定角色不能替代证明。
- 命中分部归入 `ZZZ_MME重复叠层_保留关闭_...`、前缀 `MME_OFF_`，默认 `hide_render=True`；保留网格、原 Material 与 Morph，不删除、不硬改发色、不改写源贴图或输入。保留 `zzz_effect_was_hide_render` 与报告 / `zzz_effect_parts` 判据，可在该分部 Outliner 相机开关恢复**当前游戏 Forward 叠层显示**，不是恢复原 MME 原样效果。
- 需要未挂接游戏着色的原生材质状态，应打开 `00`（原布局）或 `01`（已分离、未着色）完整文件；不是取消隐藏或切回旧 Scene。源数据保留不等于所有 MME、加算 / 混合状态已等效实现；工程携带贴图也不允许删除资源目录，重复运行仍校验原资源哈希。

## 0.8.22 契约变更（未发版）
- **原生分离属性回写**：拆分后若 `custom_normal`（INT16_2D）或额外 UV 属性（`UV1` 等）字节与拆分前不一致，插件按已证明等价的角映射**把作者原值写回**（法线走 `normals_split_custom_set`，其余按 data_type 对应字段 `foreach_set`），再走原有严格校验。此前这类模型会被整次拒绝。
- **退化角法线**：原数据本身为零长度的角（退化面）允许跳过；拆分后**新出现**的零长度仍判损坏，但占比 ≤0.05% 时按退化面容忍并记入诊断。

## 0.8.21 契约变更
- **眼透渲染前同步**：新增 `renderer.sync_eye_layer(scene)`，每次 `workflow._render` 前把 `ZZZ_加法叠层_未证明_*` 集合从 `Eye` 视图层排除；旧场景无需重新配置即可恢复眼透。
- **头发类加法叠层不参与渲染**：role 为 `hair` 的 `+` 层设 `hide_render=True`、进保留关闭集合，策略标记 `ADDITIVE_HAIR_OVERLAY_OFF`；其余 `+` 层行为不变。
- **校验摘要不变**：`mesh_state` / `shader_state` 与 0.8.20 逐字节一致。

## 0.8.19–0.8.20 契约变更
- **加法叠层不再按名称丢弃。** 名字以 `+` 结尾的分部一律参与渲染，归入 `ZZZ_加法叠层_未证明_<owner>` 集合，并以场景属性 `show_unproven_overlays`（默认 True）联动整组 `hide_render`。不再生成 `DROPPED_` 前缀对象，不写 `ADDITIVE_OVERLAY_DROPPED` 策略。已绑定底槽的叠层仍走 `_inherit_additive_overlay`（`preserve_source_texture=True` + Additive Mode）。
- **法线朝内的槽**：`normal_audit.repair` 仍插 `ZZZ_TrueNormal`，但 `ui.state.pending` 不再把它计入待映射；E2E 判定同步放宽。
- **磁盘策略**：新增场景属性 `keep_runs`（默认 3，0 = 不清理）与 `rollback_archives`（`FULL`/`PRE_ONLY`/`NONE`）。`transaction.prune_runs` 只删除严格匹配 `仿ZZZ渲染_YYYYMMDD_HHMMSS_xxxxxxxx` 的目录，并保护 `bpy.data.filepath`、各场景 `zzz_checkpoint` 与 `zzz_run.output`。
- **可调项**：`chrome_hue`/`chrome_sat`/`chrome_val`（镀铬金色 HSV，默认 0.49/1.45/0.87，构建前写入 `toon_build_npr53.CHROME_HSV`，并在核心组复用时就地改写节点）；头发描边按基础贴图均值 ×0.35 自适应（`mapping.common.hair_outline_color`）。
- **校验摘要不变**：`mesh_state`/`shader_state` 的计算结果与 0.8.18 逐字节一致，旧工程可继续幂等校验。`core/validation.py` 仅新增 `_graph_cached`（同一次校验内同树只摘要一次，输出不变）。

## 模块、许可与验证
- `resources.resolve_catalog`：显式引用优先；保留原始 Name / FileID / PathID；输出 `missing / ambiguous / outside` 三态未解析诊断与 `summarize_switches` 开关摘要。仅唯一结构关系或独立 PMX 图像证据可标记 `inferred`；这不是 PathID 解码或游戏原绑定确证，多候选 MatCap 不猜。
- `pmx_classify.plan_pmx` 与 `pmx_materials.build_material`：零解包资产分类与材质构建后端；支持跨语种/拼音词典、`face_decal` 域、按槽 UV 落区精准 Alpha 检测（防共用图集连坐误判透明）、纯数学自适应 512×512 Face SDF、3D 头部椭球平滑光照、256×256 工作室 MatCap、原生 Sphere 复用与程序化发丝高光。
- `stage_presets`、`stage` 与 `motion_60fps`：提供 5 套可选程序化舞台、4 种画幅比例（UI 默认 `16:9` 横屏）、4 种自动构图（全身/半身/面部特写/侧 45°）与 `HeadCenter` 自动景深、5 套灯光氛围与主光方位/仰角滑块、3 档性能预设（快速预览/高清静帧/60fps 舞蹈）、可选 `PASSIVE` 刚体防穿透地板及独立「MMD 舞蹈 60fps」子面板。打包白名单共 35 个运行时模块，依然不含任何角色资源、角色表或 `generic_materials`。
- `native_split.separate`：实际原生分离、exact provenance、Morph 引用迁移、临时标记 / SDEF 缓存清理和分离后基线；`workflow.run` 按 `00` → 分离 → `01` → 渲染场景 / 着色执行，不能以旧的无分离入口替代。
- `application.apply`：全部选中 JSON / 图像解码与文件哈希先于任何原材质提交。`game_bridge.attach` / `outline_geometry.attach` 保留原 Material 身份，在已分离分部挂桥 / GN，独立描边色 / 宽度、动态原生 Alpha、shell AOV 屏蔽；不再承诺原 Object / Mesh ID 或原槽布局不变。
- `validation`：v3 `authored-mesh.v3-shape-attribute-uv-structure` 守护稳定 typed attrs（含 crease / 自定义名 / UV pin）、全组及权重、UV 结构、ShapeKey 相对关系 / 分组 / use_relative / reference / frame / interpolation / lock_shape / 坐标，以及原骨、Material / Morph 目标、桥、游戏节点与 GN；正常 value / eval_time、原生 slider / mute、实例 Diffuse / Alpha 与动作不冻结。未知类型阻断，旧基线不重采样，不把局部 gate 当碰撞 / 全动画认证。
- `dependencies`：当前可见依赖须有效；隐藏分部 / 断开原生节点 / 嵌套组中所有有效保留图另打包并存实际 packed bytes 哈希，重开复验。无效且不参与渲染的旧 Toon 仅诊断，不升级成必需；有效 retained pack 失败阻断。
- `transaction`：只读全文件原生 ID / Morph 预检在 `00` 前拒绝重复非负 ID、无指针数值目标与不一致；保存后比对 handler 改动。异常写出的文件旁记 `.INVALID_SAVE.json`、`trusted_checkpoint=False`，保留诊断但绝不宣称可信回退或自动回滚。
- 不内嵌任何模板 .blend；角色资产由用户提供，本地集成不授予公开配布、商业分发或角色资产再分发权。原始和已交付版本不覆盖。
- 验证仅用绝区零模型；伊芙琳、耀嘉音为用户指定无预设测试，维琳娜和旧角色为额外回归目标。**这是测试范围要求，不是已完成 / 全通过声明。** 实测记录必须区分静态检查、mock 单测、真实配置渲染、保存重开、Morph / VMD、连续物理、隔离 ZIP 安装；不把其中一项代替其它项，结论以实际记录为准。
- 用户操作细节见[完整说明](<../README.md>)与[快速开始](<快速开始.md>)；链接相对目录可移植，文档不以本机绝对路径或角色预设代替合同。

## 0.8.39–0.8.40 扩展契约

- Blender 5.3 NPR 保留共享的基础端口，并有一组插件专用的发色、脸部和特殊材质端口。球面参数只有在 M 图和对应段的真实字段齐备时参与自动分支。未覆盖的段回退程序化丝带。
- 光栅发影用当前求值网格和主光正交投影，基于被选中的不透明发片生成深度图。分辨率、头部变换、主光方向和求值网格进入缓存签名。找不到有效遮挡源时使用快速发影。动态深度图在运行时再生，外观预设引用原有参数和资源。
- 眼透使用主层与眼层的深度差和可见发片 AOV 共同约束。参考 FBX 导入器目前定义了描边用 R/G 和额外 UV。眼部 LUT 继续用原眼图 UV 采样，需要独立顶点色通道约定和样本验证。
- 外观热调仅接受范围明确的白名单端口。原工程的材质绑定、动画和物理保留。预览加速依据保存的着色和合成签名启用。展示使用独立取景，转台每帧使用同一源姿态。
- 输出对比区间内的高光、阴影、眼白和描边指标是画面代理值。冷、热渲染耗时分别记录，其中差值包含首帧编译及其他初始化开销。

## 0.9.0 多人同场与事务契约

- **角色注册表与身份稳定**：`core/characters.py` 以 `Scene['zzz_characters']`（schema 1，成员上限 3）与稳定 UUID（`zzz_scene_id` / `zzz_char_id` / `zzz_owner`）管理归属，持久化引用使用 `zzz_member_root_<char_id>`，不依赖对象名或 `.001` 后缀。单人旧档（`0.8.29` / `0.8.39` / `0.8.40`）打开时仅构造只读视图，主动升级前另存独立副本并写入升级前回退点，原文件哈希不变。
- **共享与私有隔离**：舞台、主光、世界、相机、时间轴与后期合成链为场景共享资源；每名角色的网格、头骨控制器、面部补光、光栅发影配置与深度图、外观快照、映射草稿及专属眼透视图层（`ZZZ_Eye_<owner>`）按成员严格隔离。镀铬 HSV 仅作用于本次构建的节点组，不再按名称前缀全文件遍历。
- **移出、恢复与共享保护**：`remove_character` 写入全文件回退点后解除目标渲染成员关系与专属眼层并保留其源模型、动作和眼透参数；`rejoin_character` 可按原身份无损恢复。多场景共用舞台集合时阻止破坏性清空；输出目录清理（`prune_runs`）仅在提交校验完成后执行并校验路径归属与存在性。
- **严格归档缓存与输出恢复**：扫描计划中一旦包含严格证明的 `MME_DUPLICATE_OFF` 槽，不写入 `ScanCache`，避免权重、形态键或非活动 UV 变更后沿用旧隐藏结论。普通静帧与角色展示统一通过 `temporary_render_output` 保护并在成功、取消或异常路径恢复活动相机、输出路径、格式与 EXR 32 位深度。
- **整批 60fps 与共享物理**：`motion_60fps` 以批次清单记录参与动作与相机，禁止对非标准时基、未验证 NLA 条带或未记录场景做破坏性改写，禁止在仍有其他角色依赖 60fps 时单独把场景降回 30fps；多人刚体世界通过 `build_scene_physics` 统一构建并写入 `02_全场原生物理构建前.blend`。
