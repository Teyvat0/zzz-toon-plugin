# 仿ZZZ渲染 · MMD 迭代路线图（v0.7 → v1.0）

> **路线调整（2026-12）**：自 v0.8 起产品只面向 Blender 5.3，Goo Engine 4.4 不再维护；本文档中 Goo 相关条目仅作历史规划保留，Goo 用户请使用 [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0)。

> 本文档是插件从 **v0.6.0（Goo Engine 4.4）** 演进至 **v1.0（官方普通分支 Blender 5.3）** 的工程总纲，基于当前 `zzz_mmd_toon/` 代码库（35 个模块、13,180 行）的真实耦合点与硬约束编写，供后续版本拆解任务与验收使用。

---

## 一、演进愿景与总体路线

**核心目标**：通过 `v0.7 → v1.0` 四个大版本的渐进式重构与能力迁移，将《仿ZZZ渲染 · MMD》全面转向 **官方普通分支 Blender 5.3**，彻底摆脱对 Goo Engine 4.4 的依赖，覆盖更广泛的 MMD 与 Blender 创作者。

```mermaid
flowchart LR
    V06["v0.6.0 基线<br/>35 平铺模块 / Goo 4.4 硬锁<br/>单角色 Scene / 4 处 Goo 节点"]
    V07["v0.7 模块化 & 解锁<br/>6 大子包分层 / 消除循环导入<br/>能力探测 + 后端抽象 / 放开版本锁"]
    V08["v0.8 5.3 原生 NPR & 质感校准<br/>替换 ShaderInfo/ScreenspaceInfo<br/>校准丝袜 / 武器 / 粒子与特效"]
    V09["v0.9 多人同场渲染<br/>Scene 多角色注册表 / 独立 HeadFrame<br/>分层防眼透串扰 / 多人构图"]
    V10["v1.0 Blender 5.3 正式版<br/>唯一主线目标 / 脱离 Goo Engine<br/>5.3 Extension 规范 + 全量回归"]

    V06 --> V07 --> V08 --> V09 --> V10
```

### 两大战略约定

1. **v0.7 过渡策略（不写临时降级着色器）**：`v0.7` 放开 Goo 4.4 硬性版本锁后，允许插件在普通 Blender 中正常安装、加载面板、扫描 PMX / 游戏资源、编辑映射与输出环境能力诊断矩阵（明确提示缺失的渲染后端能力），**不额外编写一套 `ShaderToRGB` 临时降级着色器**，集中精力在 `v0.8` 一步到位接入 Blender 5.3 原生 NPR 节点。
2. **v1.0 引擎收敛策略（专注 Blender 5.3）**：`v1.0` 定稿后将官方普通分支 **Blender 5.3** 作为唯一主线发行目标；Goo Engine 4.4 冻结在 `v0.6.x / v0.7.x` 历史分支，不在 `v1.0` 中长期维护双引擎两套渲染管线，避免背负持续技术债。

### 里程碑总览表

| 版本 | 定位 | 关键改造 | 对应着色器仓 (`ZZZ_Toon`) | 验收主标准 |
|---|---|---|---|---|
| **v0.6.0** | 当前基线 | 游戏资源/纯 PMX 双模式、舞台、16:9 构图、60fps 倍帧 | `v0.4.1`（Goo 4.4） | 已交付（194 单测 + E2E） |
| **v0.7** | 模块化与版本锁解耦 | 6 大子包拆分、消除循环导入、能力探测与后端接口抽象 | `v0.4.1`（冻结） | 零循环依赖；Goo 4.4 零退化；普通 Blender 可加载扫描 |
| **v0.8** | 5.3 原生 NPR 与质感校准 | 接入 5.3 原生 NPR 节点；校准丝袜、武器、粒子与特效 | `v0.5.0`（5.3 原生） | 5.3 出图对齐 v0.6.0 基准；丝袜/武器/特效回归通过 |
| **v0.9** | 多人同场渲染 | Scene 多角色注册表、独立坐标系与守卫、分层眼透隔离 | `v0.5.x`（无单例状态） | 双人/三人同台出图、眼透/Morph/60fps/物理互不干扰 |
| **v1.0** | Blender 5.3 正式版定稿 | 正式脱离 Goo；5.3 Extension 清单；全矩阵回归闭环 | `v1.0.0`（5.3 定稿） | 官方 Blender 5.3 开箱即用，全量回归矩阵 PASS |

---

## 二、当前 `v0.6.0` 代码库基线与技术债诊断

以下是后续重构需要直接面对的真实代码热点：

1. **平铺目录与大文件耦合**
   - 35 个 `.py` 文件全部平铺在 `zzz_mmd_toon/` 根目录（共 13,180 行）。
   - 核心高耦合热点：`ui.py`（1551 行，直接依赖 12 个模块）、`auto_mapping.py`（1116 行）、`toon_build.py`（963 行）、`resources.py`（869 行）、`validation.py`（793 行）、`stage.py`（740 行）、`pmx_materials.py`（707 行）、`materials.py`（665 行）、`workflow.py`（589 行，直接协调 17 个模块）。
   - 存在 **3 组循环导入**：`auto_mapping ↔ pmx_classify`、`lighting ↔ stage`、`mmd_adapter ↔ native_split`。
2. **5 处 Goo 4.4 硬编码版本锁与 Legacy EEVEE 依赖**
   - 版本硬锁：`renderer_scene.py:16`（`bpy.app.version[:2] != (4, 4) or 'Goo' not in ...`）、`materials.py:79`（`bpy.app.version[:2] != (4, 4)`）、`toon_build.py:18-22`（`ensure_goo_nodes()`）、`ui.py:947, 992`（UI 面板版本报错）。
   - Legacy EEVEE 专属属性：`Material.blend_method`（`materials.py:352`、`pmx_materials.py:645`、`game_bridge.py:161`）及 `eevee.use_ssr / use_gtao / use_bloom`（`renderer_scene.py:27-31`）。
3. **Goo 专属节点高度收敛（全仓仅 4 处实例化）**
   - `toon_build.py:245, 254`：`ShaderNodeShaderInfo`（读取 Blended Normal / Mesh Normal 光照与阴影采样）。
   - `toon_build.py:191, 578`：`ShaderNodeScreenspaceInfo`（接触阴影深度差 & 屏幕空间轮廓 Rim 深度差）。
4. **三大材质与特效短板**
   - **丝袜**：当前仅内置 `Eff_Matcap_Socks.png` 与通用 `leather` 预设，缺乏视角菲涅尔透肉、丝袜织物微高光与皮肤底色透出曲线。
   - **武器**：`auto_mapping.py:149, 247` 将 `weapon / halo / back / part / item` 显式降权排除，缺乏武器金属/能量槽与挂点适配。
   - **粒子与特效（FX）**：`fx` 通道同样被降权排除，当前仅支持 `MME_DUPLICATE_OFF` 或基础 `HASHED` 混合，未对 Unity `_SrcBlend/_DstBlend` 加色/透明粒子与能量光效做针对性校准。
5. **单角色绑定硬约束**
   - `renderer_scene.py:72-90`：每次配置新建独立 `Scene`，写死单一 `scene['zzz_owner']`、固定 `Collection / Eye / Hair` 集合与单一 `ZZZ_LightHead`。
   - `stage.py:23`、`lighting.py:17`、`workflow.py:239-267`：均默认从单一 `scene['zzz_owner']` 定位角色、舞台灯光与校验基线。

---

## 三、v0.7｜全模块重构与放开版本锁

**目标**：在不改变 Goo Engine 4.4 渲染画面与数据守卫行为的前提下，完成代码分层解耦并解除硬编码版本锁。

### 1. 目标子包架构

```text
zzz_mmd_toon/
├── __init__.py          # 插件入口与注册转发
├── core/                # 能力探测 (capabilities)、配置、事务 (transaction)、守卫 (validation/dependencies)
├── mapping/             # 资源解析 (resources)、自动映射 (auto_mapping)、PMX 分类、用户映射
├── shader/              # 后端抽象 (backend)、Goo 4.4 后端 (toon_*)、5.3 NPR 插槽、描边 (outline_geometry)
├── scene/               # 场景构建、灯光 (lighting/light_head)、舞台 (stage/stage_presets)、后期 (compositor_post/renderer_rim)
├── mmd/                 # MMD Tools 适配、原生分离 (native_split)、桥接 (game_bridge)、法线审计、60fps 倍帧
└── ui/                  # 按功能拆分子面板（主流程、映射列表、外观微调、舞台出图、60fps 舞蹈、文本工具）
```

### 2. 任务清单（Checklist）

- [x] **消除 3 组循环依赖**：抽离 `mapping/common.py`（解开 `auto_mapping ↔ pmx_classify`）、`scene/light_rig.py`（解开 `lighting ↔ stage`）、`mmd/mesh_ops.py`（解开 `mmd_adapter ↔ native_split`）。
- [x] **拆分巨型模块**：将 `ui.py`（1551L）按子面板拆入 `ui/`；将 `workflow.py`（589L）解耦为分阶段编排器；拆分 `auto_mapping.py` 的规则评分与几何叠层证明。
- [x] **引入 `core/capabilities.py` 能力探测**：替换 `renderer_scene.py:16`、`materials.py:79`、`toon_build.py:18`、`ui.py:947, 992` 的硬编码版本锁，输出结构化能力报告（`blender_version`、`has_goo_nodes`、`has_npr_nodes_53`、`has_mmd_tools`）。
- [x] **建立 `shader/backend.py` 抽象层**：把 `ShaderNodeShaderInfo` / `ShaderNodeScreenspaceInfo` 与 `Material.blend_method` 等 Goo/Legacy EEVEE 专属实现收口到 `shader/backend_goo44.py`。
- [x] **升级打包器 `build_release.py`**：支持递归扫描受控子包白名单，保持禁止外部绝对路径、禁止角色表、禁止旧模块回归检查不变。

### 3. 验收门禁（DoD）
- 内部依赖图零循环导入（静态 AST 检测通过）。
- `python -m unittest discover -s tests/unit` 全部通过（覆盖重构后的新包结构）。
- `build_release.py --check` 通过且在 Goo Engine 4.4 下端到端出图与 `v0.6.0` 零退化。
- 在普通 Blender（4.4 / 5.x）可正常安装、打开侧栏、执行材质扫描与映射编辑，并清晰提示能力缺失项而不闪退。

---

## 四、v0.8｜接入 Blender 5.3 原生 NPR 节点与丝袜/武器/粒子校准

**目标**：正式打通 Blender 5.3 原生 NPR 渲染后端，并趁着色器重构同步补齐丝袜、武器、粒子与特效三大视觉短板。

### 1. Goo 节点与 5.x API 替换矩阵

| v0.6.0 / Goo 4.4 实现 | 位置 | Blender 5.3 目标方案 |
|---|---|---|
| `ShaderNodeShaderInfo`（Blended / Mesh Normal） | `toon_build.py:245, 254` | Blender 5.3 原生 Material Lighting / NPR 光照提取节点 |
| `ShaderNodeScreenspaceInfo`（接触阴影 / 轮廓 Rim 深度差） | `toon_build.py:191, 578` | Blender 5.3 原生屏空间 / 射线 / 滤镜管线 |
| `Material.blend_method`（`OPAQUE/HASHED/BLEND`） | `materials.py:352` 等 | Blender 5.x `Material.surface_render_method`（`DITHERED` / `BLENDED`） |
| Legacy EEVEE（`use_ssr/use_gtao/use_bloom`） | `renderer_scene.py:27-31` | Blender 5.3 EEVEE 光追/AO 属性与合成器 `ZZZ_MultiBloom` 接管 |

### 2. 三大材质与特效校准方案

- **丝袜质感校准**：
  - 在 `pmx_classify` / `auto_mapping` 新增 `stocking`（丝袜）独立识别类别与质感参数；
  - 在着色器加入**视角菲涅尔透肉曲线**（边缘加厚变深、正面依密度透出底层肤色）、丝袜织物微高光与边缘染色，同时兼容游戏资源 `_M/_A` 与纯 PMX 免资源模式。
- **武器材质校准**：
  - 解除 `auto_mapping.py:149, 247` 对 `weapon` token 的硬降权排除，新增 `weapon` 独立材质域；
  - 校准高对比金属、刃口/能量条自发光（`_Emission`）与独立描边系数，兼容持握武器网格与独立道具根对象。
- **粒子与特效（FX）校准**：
  - 解除 `fx` 硬降权，识别 Unity `_SrcBlend / _DstBlend` 加色（Additive）与透明混合状态；
  - 接入 Blender 5.3 粒子/网格光效的 HDR 自发光输出与 `ZZZ_MultiBloom` 线性光晕协同，区分“MME 重复叠层”与“真实有效粒子/光效槽”。

### 3. 任务清单（Checklist）

- [x] 实现 `shader/backend_npr53.py`，完成 5.3 原生 NPR 节点构建与表面连线，同步升级独立仓库 `ZZZ_Toon` 至 `v0.5.0`。
- [x] 适配 Blender 5.3 合成器（`compositing_node_group` / 节点树 API、`ZZZ_EyeThrough`、`ZZZ_ScreenSpaceRim`、3D LUT、线性 HDR `ZZZ_MultiBloom`）。
- [x] 实现丝袜 `stocking` 材质模型与双模式识别规则。
- [x] 开放 `weapon` 与 `fx` 独立映射域，完成武器金属/能量与加色粒子/特效校准。
- [x] 更新 `render_policy` 标识（`mmd-npr53.v1`）与对应白名单及版本号（`0.8.0`）。

### 4. 验收门禁（DoD）
- 在 Blender 5.3 下，基准角色（伊芙琳、耀嘉音、维琳娜）三段明暗、脸部 SDF/椭球、眼透、描边与 Bloom 视觉对齐 `v0.6.0` 基线。
- 含丝袜、手持武器与粒子/FX 的测试模型验收通过，无全黑、误隐藏或过曝问题。

---

## 五、v0.9｜多人同场渲染支持

**目标**：解除“单工程单角色”历史限制，实现多角色同台配置、独立控制与合拍出图。

### 1. 多角色隔离架构

- **Scene 级角色注册表**：用 `scene['zzz_characters']` 列表（按 `char_id / owner` 索引）替代单一 `scene['zzz_owner']`；每个角色拥有独立的：
  - `ZZZ_HeadFrame_<id>`（`HeadCenter / HeadForward / HeadRight`）与 `ZZZ_LightHead_<id>`；
  - `authored-mesh` 守卫基线、材质映射与回退元数据；
  - 独立 60fps 倍帧状态（`zzz_scaled_60fps`）与物理构建提示。
- **共享环境与防眼透串扰**：
  - 全场共享同一套舞台（`ZZZ_舞台`）、主光方向、相机与后期链；
  - 渲染层改为按角色子集合挂入共享 `ZZZ_Body / ZZZ_Eye / ZZZ_Hair` 语义容器，确保 A 角色的头发不会错误遮挡 B 角色的眼透，且每位角色各自的前刘海仍准确遮挡自身眼球。

### 2. 任务清单（Checklist）

- [x] 重构 `scene/` 与 `workflow.py` 支持「新建渲染场景」或「加入当前已配置渲染场景」。
- [x] 为 `ZZZ_LightHead_<id>` 与 `ZZZ_HeadFrame_<id>` 实施按角色 ID 隔离，支持共享主光或分角色独立面部补光。
- [x] 扩展 `ui/`：新增当前场景角色列表切换器、单角色移出/恢复、多人包围盒自动构图（全场/当前/所选）、整批 60fps 往返与共享物理入口。
- [x] 升级 `validation` 与 `core/characters.py` 按 `char_id` 独立校验与共享合成摘要校验，互不锁死。

### 3. 验收门禁（DoD）
- 同场景配置 2~3 名角色（支持混合「游戏资源」与「纯 PMX」模式）正常出图，眼透、描边、独立面部光、各自 VMD 动作与 60fps 倍帧互不串扰。

---

## 六、v1.0｜Blender 5.3 正式版完美适配与正式脱离 Goo Engine

**目标**：完成全流程兼容、性能与回归验证闭环，正式以官方普通分支 Blender 5.3 作为唯一主线支持平台发布 `v1.0.0`。

### 1. 任务清单（Checklist）

- [ ] **正式脱离 Goo Engine**：主线移除 `backend_goo44` 运行时依赖（Goo 4.4 冻结于 `v0.6.x / v0.7.x` 维护分支），清理所有 Goo 专用兼容分支与提示文案。
- [ ] **适配 Blender 5.3 Extension 规范**：完善 `zzz_mmd_toon/blender_manifest.toml`（`blender_version_min = "5.3.0"`、权限声明、GPL-3.0-or-later 合规）。
- [ ] **全矩阵自动化回归**：
  - 游戏资源模式 & 纯 PMX 免资源模式；
  - 丝袜、武器、粒子/FX 专项用例；
  - 多人同场 + 5 套程序化舞台 + 透明底 PNG + 60fps 舞蹈 + MMD Tools 物理兼容；
  - `--factory-startup` 全新环境隔离 ZIP 安装测试。
- [ ] **性能与文档定稿**：优化大图集解码与多角色着色器编译耗时；更新 `docs/CONTRACT.md`、`docs/快速开始.md`、`README.md` 与独立着色器仓 `ZZZ_Toon v1.0.0`。

### 2. 验收门禁（DoD）
- 官方 Blender 5.3 发行版零修改开箱安装、配置并出图；全量单元测试与 E2E 回归矩阵 100% PASS。

---

## 七、跨版本风险台账与应对策略

| 风险 | 影响阶段 | 应对策略 |
|---|---|---|
| **Blender 5.3 原生 NPR 节点接口调整** | v0.8 / v1.0 | 在 `v0.7` 先落稳 `shader/backend.py` 抽象层，把 5.3 节点构建全部隔离在 `backend_npr53.py` 与 `ZZZ_Toon` 内，不扩散到映射与 UI 层。 |
| **MMD Tools 对 Blender 5.3 兼容性滞后** | v0.8 / v1.0 | `compat.py` 保留启动预检与 `separate_by_materials` 参数探测，必要时对 `custom_normal` / 材质分离做版本化兼容包装。 |
| **多人同场显存与 EEVEE 编译时间暴涨** | v0.9 / v1.0 | 同一场景内所有角色共享同一份 `ZZZ_Toon_Core` / `ZZZ_Toon_Maps` / `ZZZ_Toon_Outline` 节点树实例，仅按角色隔离几何点属性与材质参数。 |
| **旧工程跨大版本升级破坏数据守卫** | v0.7 ~ v1.0 | 延续不可变 `render_policy` 与 `mesh_guard_schema` 原则：跨渲染后端大版本的工程不强行热升级，统一引导从原 PMX 或 `00` 回退点重建。 |

---

## 八、迭代工作流约定

1. **分支规范**：每个里程碑在独立特性分支开发（`feat/v0.7-modular`、`feat/v0.8-npr53`、`feat/v0.9-multi-char`、`feat/v1.0-release`），验收通过后合入 `main`。
2. **双仓联动**：凡涉及 `ZZZ_Toon_Core / Maps / Outline` 拓扑或输入端口变更，须同步更新独立着色器仓 [zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader) 并运行 `export.py` 自检。
3. **发版底线**：每次合并前必须通过 `python -m unittest discover -s tests/unit`、`python build_release.py --check` 与 `release.py` 正则校验，并保留对应版本的实测 E2E 报告。

## 十五、v0.9.6 已落地（2027-01）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 屏幕边缘光 v5 与镜头色散 /「绝区零实机」预设 | 已完成 | `ZZZ_ScreenSpaceRim` v5（高度归一化 3-tap + 描边壳补偿 + 可调 `Width`），`ZZZ_ArtGrade` v2 新增默认关闭的 `Chromatic` 色散与「绝区零实机」预设 |
| 关眼透自动休眠眼部视图层与精确放行校验 | 已完成 | 眼/眉透归零且满足 5 项安全约束时自动休眠受管眼层（不越权改动用户手工关闭层），UI 显示休眠提速提示 |
| 播放性能提速与视口仅快速发影 | 已完成 | 播放期间短路 CPU 光栅发影与描边焊缝/碎面剔除，新增 `fringe_viewport_fast` 开关，静止帧与 F12 维持完整画质 |
| 纯程序化 15° 动态滚动背景（`ZZZ_SCROLLING_BG`） | 已完成 | 宽高比等比缩放 + 正反向斜纹滚动 World 节点树，支持热调底色/点缀色与切换自动清理 |
| NLA 一键备份合并、特殊舞蹈骨提示与物理闭环 | 已完成 | 支持无损提升/采样烘焙合并 NLA、特殊舞蹈骨只读预警及面板「清理物理 / 极速构建 / 烘焙缓存 / 清缓存」闭环 |
| 独立着色器仓同步与资产来源说明 | 已完成 | 独立仓 `zzz-toon-shader` 对齐 v0.9.4 核心纯渲染升级，更新 `docs/CONTRACT.md` 并新增 `docs/ASSET_ATTRIBUTION.md` |

## 十四、v0.9.0 已落地（2026-12-13）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 场景角色注册表与旧档副本升级（W1） | 已完成 | 新增 `core/characters.py`（上限 3 人，稳定 UUID），只读兼容 `0.8.29/0.8.39/0.8.40` 旧档并支持另存副本迁移 |
| 同场加入、移出与恢复闭环（W2） | 已完成 | 支持新建或加入已有渲染场景，保留共享相机/舞台/世界/时基；支持安全移出与 `rejoin_character` 恢复 |
| 角色外观、发影、灯光与专属眼层隔离（W3–W4） | 已完成 | 按角色隔离头骨控制器、面部补光、光栅发影缓存、外观预设与独立眼透视图层，交叉遮挡零串眼 |
| 多人构图、72 帧转台与输出保护（W5） | 已完成 | 支持 `ALL / ACTIVE / SELECTED` 取景，16:9/9:16/1:1 全身投影零越界，普通静帧与展示共用临时输出保护 |
| 整批 60fps 往返、VMD 与共享物理（W6） | 已完成 | 拒绝非标准时基、部分降速与未支持 NLA；三人独立 VMD 48 帧与共享刚体世界 120 帧连续求值通过 |
| 维护缺陷与安全加固（D01–D15） | 已完成 | 覆盖跨场景色相/舞台/灯光隔离、预览分辨率校准、保留目录保护、保存回调 `.INVALID_SAVE.json` 与 D15 严格归档不入缓存 |

## 十三、v0.8.30 → v0.8.40 已落地（2026-12-12）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 头发高光重构与发丝光照（0.8.30–0.8.31） | 已完成 | 四档模式、逐段游戏参数、M.B 手绘条裁切球面、冷暖发色、球心/半径/椭球、描边亮度 |
| 刘海发影（0.8.32） | 已完成 | 关闭/快速/光栅三档，自动或手动来源，PMX 仅投影代理，缓存签名与回退提示 |
| 脸部与眼透增强（0.8.33） | 已完成 | SDF 偏移/柔和、鼻部高光、脸颊提亮、双色阴影、眼透角度/距离/眼白保护/独立衰减 |
| 描边与边缘光（0.8.34） | 已完成 | 像素线宽、严格视平面、按槽倍率、柔和/硬/主光/双侧四种边缘光 |
| 特殊材质（0.8.35） | 已完成 | 织物背面 UV、方向性皮革、折射玻璃、饰物流光、滚动 MatCap |
| 后期调色、外观预设与展示（0.8.36–0.8.39） | 已完成 | ArtGrade、look profile、A/B 快照、四/八视图、72 帧转台与 render.json 指标 |
| 整合与回归（0.8.40） | 已完成 | 0840 图/性能/扫描脚本；338 单测、75 模块 0 循环、双角色 23 项 E2E |

## 十二、v0.8.26 → v0.8.29 状态（2026-12-12）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 视口近似眼透 / 播放时快速预览（0.8.28） | 已完成 | 两项默认关闭；F12 仍走双层眼透与完整细分 |
| 材质槽高亮、定位、外观子目录选择（0.8.27） | 已完成 | 高亮在 0.8.29 改为复用 GPU 批次（实测 55 ms → 0.6 ms） |
| 按槽 UV 像素匹配（0.8.27） | 已完成（准入已修） | 0.8.29 起不再跳过"已有最近图集但没有相容 JSON"的槽 |
| 图集语义域反推（0.8.29） | 已完成 | 名字无角色证据时按贴图来源借用该域数据；诺姆「扣」槽不再判未解析 |
| 注销崩溃 / 载入不清高亮（0.8.28 回归） | 已修复 | 处理器改 persistent + 判重 + 判存在移除；新增生命周期回归 |
| 重复配置叠加眼区写入器（0.8.28 回归） | 已修复 | 原地替换，并撤销无眼部时的旧写入器 |
| 回归基线 | 通过 | 336 项单测、预检 67 模块 0 循环、星见雅与诺姆各 23 项 E2E |

## 十一、v0.8.22 待发（2026-12-10）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 原生分离等价检查过严（8 个角色被整次拒绝） | 已修 | 拆分后按角映射回写 `custom_normal` / `UV1`，再走严格校验；本机 24 个绝区零模型从 15/24 → **23/24** |
| 退化角法线（0 长度） | 已修 | 原作者数据里的退化角跳过；新出现的仍判损坏 |
| 全角色回归图 | 已出 | `全角色测试/contact_sheet.png`（25 格，23 通过） |
| 铃（单独版）贴图 `S3.png` 缺失 | 未修 | 模型/资源包本身缺文件 |

## 十、v0.8.21 已完成项（2026-12-10）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 眼透在已配置场景失效 | 已修复 | 新增 `renderer.sync_eye_layer`，渲染前把叠层集合从 `Eye` 视图层排除；旧场景免重配 |
| 头发类加法叠层遮眼 / 发黑 | 已修复 | `髮+`/`后发+` 不参与渲染，其余 `+` 层行为不变 |
| 版本对比图 | 已发布 | 12 版本竖排（挽昼 / 星见雅，全身 + 特写） |
| 免资源 vs 有资源对比 | 已发布 | 挽昼 / 星见雅 / 蕾米埃尔，各 4 格 |
| 丝袜分区域上色 | **未做** | 游戏 JSON 无皮肤遮罩、贴图颜色聚类不可靠（挽昼无丝袜也被判 70%），需手绘遮罩方案，暂缓 |
| R1–R3（中文注释、拆分 auto_mapping.plan、节点标签与布局） | 已完成 | v0.8.24 |

## 九、v0.8.20 已完成项（2026-12-10）

| 项 | 状态 | 备注 |
| --- | --- | --- |
| 审计 B1–B6（分类器、静默异常、法线朝内槽、E2E 判定、release 脚本） | 已完成 | 见主仓库 `审计报告_v0.8.18.md` §6 |
| 审计 P1–P6（磁盘、校验、原生分离、节点复制、缩略图、可达贴图） | 已完成（P2/P5 为部分） | P2 摘要格式保持不变，未做去 JSON 化 |
| 加法叠层策略 | 已定案 | 一律渲染 + `show_unproven_overlays` 一键关闭 |
| 头发描边自适应 / 镀铬 HSV 可调 | 已完成 | — |
| R1–R3 可读性（中文注释、拆 `auto_mapping.plan`、节点中文 label 与排版） | 已完成 | v0.8.24 |
| 多角色同场（v0.9） | 未开始 | 见 §五 |

