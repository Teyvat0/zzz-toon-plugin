# 仿ZZZ渲染 · MMD

把 MMD Tools 导入的《绝区零》PMX 模型，在 Goo Engine 4.4 里一键配置成接近游戏的卡通渲染。

支持「绝区零游戏资源」与「纯 PMX 免资源」双模式：默认提供模型对应的游戏材质 JSON 和贴图目录即可按材质精准匹配，或勾选「纯 PMX 免资源」直接对无解包资源的模型一键出图；配置完成后得到可继续编辑的 `.blend` 工程与预览图，后续导入动作、烘焙物理、摆相机、渲染视频均按常规 MMD 流程进行。

![仿ZZZ渲染 · MMD 效果封面](docs/images/banner.jpg)

| 伊芙琳 | 耀嘉音 | 维琳娜 |
|:---:|:---:|:---:|
| ![伊芙琳](docs/images/evelyn.jpg) | ![耀嘉音](docs/images/astra.jpg) | ![维琳娜](docs/images/velina.jpg) |

> 本项目是同人性质的非官方项目，与米哈游无关。仓库不含任何角色模型、游戏贴图或游戏数据。

当前版本 **0.6.0**（新增可选程序化舞台、默认 16:9 横屏多构图/景深相机、灯光氛围与方位/仰角滑块、3 档性能预设、可选全碰撞层刚体防穿透地板、独立「MMD 舞蹈 60fps」倍帧子面板、内置 4 张通用脸部 SDF 与 16 张高频公共 MatCap、线性 HDR 多级 Bloom、前刘海眼透修复及 GUI 防闪退加固；基于纯 PMX 免资源后端与 `ZZZ_Toon v0.4.1`），下载见 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases)。着色器部分单独开源：[zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。

## v0.6.0 更新亮点

- **可选程序化舞台与地面投影（「舞台与出图」子面板）**：主面板配置前即可下拉自选舞台，配置后支持一键热切换：`无舞台（纯背景）`、`极简纯色 + 接触影`、`无边弧形影棚`、`仿绝区零展示圆台`（斜切工业圆台 + Bloom 霓虹光环）与 `透明背景（Alpha 抠图 PNG）`；支持主色/光环色/阴影浓度实时调节，且 `Eye` 渲染层自动排除舞台避免遮挡眼透。
- **相机默认 16:9 横屏 + 构图 / 焦距 / 头部景深**：UI 默认采用 `16:9` 横屏，支持 `16:9 / 9:16 / 4:3 / 1:1` 随时切换；一键自动套用「全身 / 半身 / 面部特写 / 侧 45°」与 `35 / 50 / 85mm` 焦距（滑块调焦/景深轻量实时更新，不重算网格），支持锚定 `HeadCenter` 自动景深与「保留 VMD 相机（自动让位）」。
- **灯光氛围 & 方位/仰角滑块**：内置 `棚拍柔光 / 晴朗日光 / 黄昏暖阳 / 霓虹夜景 / 逆光轮廓` 5 套氛围（按线性 HDR Bloom 标度校准），并提供实时「主光方位角 / 主光仰角」滑块，地面投影太阳灯同步联动转向而不破坏角色自身卡通明暗。
- **3 档性能预设 + 全碰撞层刚体防穿透地板**：内置 `快速预览 (720p·16采样)`、`高清静帧 (1080p·64采样)`、`60fps 舞蹈 (1080p·60fps·24采样 轻量化 EEVEE)`，支持 MP4 (H.264) / PNG 序列；选 MP4 时一键静帧出图自动临时切回 PNG；可选开启 `刚体防穿透地板`（勾选全部碰撞层，适配不同 PMX 碰撞组的裙摆/长发）。
- **独立「MMD 舞蹈 60fps」倍帧子面板**：针对 MMD Tools 默认 30fps 导入的 VMD 动作，以场景起始帧为中心一键将骨骼、表情 ShapeKey、材质动画与可选相机动作安全倍帧至 60fps（带相机 1 帧硬切 `CONSTANT` 保护、防二次误倍帧与预设帧率隔离锁、可逆「还原 30fps」）。
- **内置 4 张通用脸部 SDF + 16 张高频公共 MatCap + 自定义外挂**：当角色目录缺少公共脸部光照图或无 `Name` 公共 MatCap 时，按 `Name / PathID` 自动匹配内置 4 张脸部 SDF（未知脸型数学自适应兜底）及 16 张高频公共 MatCap（99 条 PathID 映射），亦支持单槽自选内置 SDF 或本地贴图（兼容 `//` 相对路径）。
- **质感、线性 HDR Bloom 与眼透修复**：修复 `_HighlightShape` 误连高光归零、`Skin Mask` 按 `_SkinMatId` 分段写反与无 MatCap 金属发暗；将 3 级金字塔 Bloom 移至 3D LUT 前线性 HDR 空间并外溢叠加；修复游戏模式 `Hair` AOV 错乘 `1 - D.alpha` 导致眼透失效的问题，将默认眼透/眉透微调为 `0.30 / 0.20`；为外观面板（眼透、边缘光、3D LUT、Bloom）补全中文简介与鼠标悬停说明。
- **GUI 防闪退与边界加固**：移除配置中引发渲染线程竞态的 `redraw_timer`，舞台/防穿透地板/构图/实时描边改用定时器延迟防抖，动态 JSON 下拉菜单改用持久化缓存彻底避免悬空指针崩溃，未加载外部 LUT 时保持原色不黑屏。

## 开发路线图（v0.7 → v1.0）

主线目标：**通过 v0.7 到 v1.0 的迭代，将插件全面迁移至官方普通分支 Blender 5.3**，摆脱对 Goo Engine 的依赖以覆盖更广泛的创作者：

- **v0.7｜全模块重构与版本锁解耦**：全面模块化拆解着色器、材质映射、渲染管线、舞台与 UI，确立跨版本适配边界并放开 Goo Engine 4.4 硬性版本锁。
- **v0.8｜接入 Blender 5.3 原生 NPR 节点与质感校准**：接入 Blender 5.3 原生 NPR 节点，将 `ZZZ_Toon` 核心着色器、描边与后期链完整适配至 5.3，同时借机系统校准并补齐**丝袜质感、武器材质与粒子/特效**表现。
- **v0.9｜多人同场渲染支持**：解除“单工程单角色”限制，支持多角色同台独立配置、数据隔离与统一打光/合拍渲染。
- **v1.0｜Blender 5.3 正式版完美适配**：完成全流程兼容、性能与回归验证闭环，正式脱离 Goo Engine 依赖，在官方普通分支 Blender 5.3 上开箱即用。

完整的架构解耦清单、Goo 节点替换方案与各版本验收标准见 [详细迭代路线图（docs/ROADMAP.md）](docs/ROADMAP.md)。

## 特性

- **双模式支持（游戏资源 / 纯 PMX 免资源）**：默认按材质匹配游戏 JSON 与贴图，证据不足的槽在「材质映射」列表顶部标红并保留 MMD 原材质（手选结果保存于 `zzz_mapping.json`）；无解包资源时可勾选「纯 PMX 免资源」，自动识别 6 类质感与数学 Face SDF / 3D 椭球光照（兼容绝区零、原神、星铁、鸣潮及通用 MMD 模型）。
- **代码生成 Toon 着色器与后期链**：三段明暗、脸部 SDF / 3D 椭球阴影、鼻尖线、MatCap 金属、头发高光、屏幕空间边缘光、前刘海眼/眉分离透出、纯 NumPy 3D LUT 与线性 HDR 3 级金字塔 Bloom，全部由代码生成，不内嵌 `.blend` 模板。
- **自带描边、透明材质与逐槽剔除**：逐面背面壳随相机距离和焦距缩放，深色衣料自动压暗，细小零件不描边；镜片/玻璃/薄纱支持半透明并自动关闭描边；每个槽可单独切换背面剔除（自动 / 开 / 关），法线朝内槽自动改用几何法线渲染。
- **可选舞台、灯光氛围与 60fps 倍帧**：内置 5 套程序化舞台、4 种画幅、4 种自动构图与景深、5 套灯光氛围、3 档性能预设、可选全碰撞层防穿透地板，以及可逆 30→60fps 舞蹈倍帧工具。
- **回退点与兼容预检**：配置前预检 MMD Tools 兼容性并调用原生「按材质分离」（保留 `custom_normal`），核对顶点、权重、形态键、UV 与自定义法线；每个阶段写完整回退 `.blend`，原骨骼、动作入口与材质 Morph 保持可用。

![面部 SDF、鼻线与屏幕空间边缘光细节](docs/images/closeup.jpg)

## 环境要求

- Goo Engine 4.4（当前 v0.6.0 依赖 Goo 专用节点，版本不符时插件会中止；普通 Blender 5.3 适配将在 v0.7–v1.0 推进）。
- 已启用的 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)。
- 你有权使用的 PMX 模型；使用默认游戏资源模式时还需对应角色/外观的 `Materials` 与 `Textures` 目录。
- 插件本身不带角色模型、游戏贴图、游戏 JSON，也不会替你安装 MMD Tools。

## 安装

1. 从 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases) 下载 `zzz_mmd_toon_*.zip`，不要解压。
2. 用 Goo Engine 打开 `编辑 → 偏好设置 → 插件 → 从磁盘安装`，选择该 ZIP，勾选启用「仿ZZZ渲染 · MMD」。
3. 如果装过旧版，先卸载旧版再安装，避免两个版本冲突。

## 使用

1. 用 MMD Tools 导入 PMX（常用导入比例 `0.08`），先保存一次 `.blend` 工程，切到对象模式并选中 MMD 根物体。
2. 在 3D 视图按 `N` 打开侧栏，进入「仿ZZZ渲染」页签。
3. 在「**1 角色资源设置**」选择角色的游戏 JSON 与贴图目录（或勾选「**纯 PMX 免资源**」），点「**2 扫描材质**」。
4. 展开「材质映射」查看列表顶部标红的未映射槽：可手动选择 JSON、切换透明材质 / 背面剔除 / 脸部 SDF，或保留 MMD 原材质；在「**舞台与出图**」按需选择舞台、构图比例、灯光氛围与性能预设。
5. 点「**3 一键配置并渲染**」（或在「高级与回退」里点「仅配置，不渲染」）。若仍有未映射槽，第一次点击只提示，再点一次才继续。
6. 输出自动存放在 `.blend` 同目录的 `仿ZZZ渲染输出`（未保存工程则在系统临时目录），内含新工程、PNG 预览、配置验证报告和各阶段回退点。

配置完成后，舞台、构图、景深、主光方位/仰角、独立面部主光、目影透射颜色均可实时调节；**眼透、3D LUT、多级 Bloom、屏幕边缘光**属于合成器后期，按 `F12` 渲染后查看，或出过一帧图后拖动滑块实时刷新。如需物理，请在确认材质后使用 **MMD Tools 自带的物理面板（Build / Clean）**；使用「MMD 舞蹈 60fps」倍帧前请先 Clean Physics，倍帧后再在 60fps 下 Rebuild 并烘焙缓存。

更详细的说明见 [快速开始](docs/快速开始.md) 和 [插件说明](zzz_mmd_toon/README.md)。

## 常见问题

- **某个材质渲染成纯黑**：多半是法线朝内。保留原材质的槽插件会自动改用几何法线并提示，也可在游戏资源模式下为它指定对应 JSON。
- **头发或裙摆背面消失 / 多出一层**：在该槽的「背面剔除」里切换「开」或「关」。
- **拉满眼透或调 LUT/Bloom 在 3D 视口没变化**：双层眼透、`3D LUT` 与 `Bloom` 属于合成器后期，3D 视口不支持跨层显示；请按 `F12` 渲染查看，出过一帧后拖动滑块即可实时刷新。
- **缺少角色 JSON / 贴图资源**：直接勾选顶部的「**纯 PMX 免资源（无需 JSON / 贴图目录）**」一键渲染。

## 已知限制

- 当前（v0.6.0）仍需 Goo Engine 4.4；脱离 Goo 迁移至普通 Blender 5.3 的计划见上方路线图。
- 一次只处理一个角色，暂不支持同场景多角色配置（计划于 v0.9 支持）。
- 丝袜细节、部分武器/特殊特效与粒子尚未完整校准，计划于 v0.8 集中补齐。
- 主流程针对《绝区零》角色设计与验证；「纯 PMX 免资源」模式兼容原神、星铁、鸣潮及通用 MMD 模型，但不保证所有第三方改模效果完全一致。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `zzz_mmd_toon/` | 插件运行时代码与内置通用资产（4 脸部 SDF + 16 公共 MatCap） |
| `build_release.py` | 打包脚本，按封闭白名单生成安装包与 manifest 到 `dist/` |
| `release.py` | 版本号同步与 GitHub 发布辅助脚本 |
| `docs/` | `CONTRACT.md` 设计约定，`ROADMAP.md` v0.7–v1.0 迭代路线图，`快速开始.md` 使用说明 |
| `tests/unit/` | 纯 Python 单元测试 |
| `tests/blender/` | 需要 Goo Engine 的集成测试 |
| `tests/tools/` | 辅助诊断与性能采样脚本 |

## 实现概览

| 部分 | 做法 |
|---|---|
| 着色 | `toon_build.py` 运行时构建 `ZZZ_Toon_Core`，`toon_surface.py` 接入材质；三个节点组由所有材质共享 |
| 描边 | `outline_geometry.py` 生成壳，`toon_outline.py` 的 `WIDTH_K` 决定粗细，宽度由 `Frame Scale` 驱动 |
| 边缘光 & 后期 | `ZZZ_Toon_Core` 写 `Rim`/`Eye`/`Eyebrow`/`Hair` AOV，`compositor_post.py` 与 `renderer_rim.py` 组合眼透、3D LUT、屏幕边缘光与多级 Bloom |
| 光与头部朝向 | `light_head.py` 的 `ZZZ_LightHead` 将光向、光色与头部坐标系写成点属性供着色器读取 |
| 舞台与倍帧 | `stage.py` / `stage_presets.py` 生成程序化舞台、构图相机与灯光氛围；`motion_60fps.py` 执行可逆 30→60fps 倍帧 |
| 渲染场景 | `renderer*.py` 纯代码建立相机、Sun、头部空物体、World、双 ViewLayer 与合成器，不内嵌 `.blend` |

## 开发与测试

```bash
# 单元测试
python -m unittest discover -s tests/unit -p "test_*.py"

# 检查打包清单，然后构建 ZIP
python build_release.py --check
python build_release.py
```

集成测试需要 Goo Engine，并配置 `tests/fixtures.json`：

```bash
cp tests/fixtures.example.json tests/fixtures.json
export ZZZ_MMD_TOOLS_PARENT=/path/to/extensions/blender_org
export ZZZ_GOO_EXE=/path/to/blender

blender --factory-startup -b --python tests/blender/blender_universal.py -- evelyn
blender --factory-startup -b --python tests/blender/blender_zip_install.py -- /绝对路径/发行.zip evelyn
```

运行 Blender 测试时需加 `--factory-startup`，避免已安装插件与源码冲突。

## 许可

- 插件代码（`zzz_mmd_toon/`、`build_release.py`、`tests/`）以 **GPL-3.0-or-later** 发布，全文见 [LICENSE](LICENSE)。
- Toon 着色器节点组（`ZZZ_Toon_Core`、`ZZZ_Toon_Maps`、`ZZZ_Toon_Outline`）另以 **CC BY 4.0** 发布，见 [zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。插件里的 `toon_*.py` 是其代码生成版本，随插件按 GPL 分发。
- 「绝区零」及相关名称、角色和美术资源的权利归其权利人所有。

## 开发方式

本插件的代码、测试与文档由 [dsh（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness) 及 Antigravity（Gemini）驱动的 AI 编程代理完成，作者负责需求、方向与验收。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
