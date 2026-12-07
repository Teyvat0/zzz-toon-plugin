# 仿ZZZ渲染 · MMD

把 MMD Tools 导入的《绝区零》PMX 模型，在 Goo Engine 4.4 里一键配置成接近游戏的卡通渲染。

你只需要提供模型对应的游戏材质 JSON 和贴图目录，点「扫描」，再点「一键配置并渲染」，就能得到一个可以继续编辑的 .blend 工程和一张预览图。之后导入动作、烘焙物理、摆相机、渲染视频，都按平常的 MMD 流程来。

![仿ZZZ渲染 · MMD 效果封面](docs/images/banner.jpg)

| 伊芙琳 | 耀嘉音 | 维琳娜 |
|:---:|:---:|:---:|
| ![伊芙琳](docs/images/evelyn.jpg) | ![耀嘉音](docs/images/astra.jpg) | ![维琳娜](docs/images/velina.jpg) |

> 本项目是同人性质的非官方项目，与米哈游无关。仓库不含任何角色模型、游戏贴图或游戏数据。

当前版本 **0.6.0**（新增可选程序化舞台、默认 16:9 横屏多构图/景深相机、灯光氛围与方位/仰角滑块、3 档性能预设、可选全碰撞层刚体防穿透地板、独立「MMD 舞蹈 60fps」倍帧子面板、内置 4 张通用脸部 SDF 与 16 张高频公共 MatCap、线性 HDR 多级 Bloom、前刘海眼透修复及 GUI 防闪退加固；基于 `0.5.0` 纯 PMX 免资源与 `ZZZ_Toon v0.4.0`），下载见 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases)。着色器部分单独开源：[zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。

## v0.6.0 更新亮点

- **可选程序化舞台与地面投影（「舞台与出图」子面板）**：主面板配置前即可下拉自选舞台，配置后支持一键热切换：`无舞台（纯背景）`、`极简纯色 + 接触影`、`无边弧形影棚`、`仿绝区零展示圆台`（斜切工业圆台 + Bloom 霓虹光环）与 `透明背景（Alpha 抠图 PNG）`；支持主色/光环色/阴影浓度实时调节，且 `Eye` 渲染层自动排除舞台避免遮挡眼透。
- **相机默认 16:9 横屏 + 构图 / 焦距 / 头部景深**：UI 默认采用 `16:9` 横屏，支持 `16:9 / 9:16 / 4:3 / 1:1` 随时切换；一键自动套用「全身 / 半身 / 面部特写 / 侧 45°」与 `35 / 50 / 85mm` 焦距（滑块调焦/景深轻量实时更新，不重算网格），支持锚定 `HeadCenter` 自动景深与「保留 VMD 相机（自动让位）」。
- **灯光氛围 & 方位/仰角滑块**：内置 `棚拍柔光 / 晴朗日光 / 黄昏暖阳 / 霓虹夜景 / 逆光轮廓` 5 套氛围（按线性 HDR Bloom 标度校准），并提供实时「主光方位角 / 主光仰角」滑块，地面投影太阳灯同步联动转向而不破坏角色自身卡通明暗。
- **3 档性能预设 + 全碰撞层刚体防穿透地板**：内置 `快速预览 (720p·16采样)`、`高清静帧 (1080p·64采样)`、`60fps 舞蹈 (1080p·60fps·24采样 轻量化 EEVEE)`，支持 MP4 (H.264) / PNG 序列；选 MP4 时一键静帧出图自动临时切回 PNG；可选开启 `刚体防穿透地板`（勾选全部碰撞层，适配不同 PMX 碰撞组的裙摆/长发）。
- **独立「MMD 舞蹈 60fps」倍帧子面板**：针对 MMD Tools 默认 30fps 导入的 VMD 动作，以场景起始帧为中心一键将骨骼、表情 ShapeKey、材质动画与可选相机动作安全倍帧至 60fps（带相机 1 帧硬切 `CONSTANT` 保护、防二次误倍帧与与预设帧率隔离锁、可逆「还原 30fps」）。
- **内置 4 张通用脸部 SDF + 16 张高频公共 MatCap + 自定义外挂**：当角色目录缺少公共脸部光照图或无 `Name` 公共 MatCap 时，按 `Name / PathID` 自动匹配内置 4 张脸部 SDF（未知脸型数学自适应兜底）及 16 张高频公共 MatCap（99 条 PathID 映射），亦支持单槽自选内置 SDF 或本地贴图（兼容 `//` 相对路径）。
- **质感、线性 HDR Bloom 与眼透修复**：修复 `_HighlightShape` 误连高光归零、`Skin Mask` 按 `_SkinMatId` 分段写反与无 MatCap 金属发暗；将 3 级金字塔 Bloom 移至 3D LUT 前线性 HDR 空间并外溢叠加；修复游戏模式 `Hair` AOV 错乘 `1 - D.alpha` 导致眼透失效的问题，将默认眼透/眉透微调为 `0.30 / 0.20`；为外观面板（眼透、边缘光、3D LUT、Bloom）补全中文简介与鼠标悬停说明。
- **GUI 防闪退与边界加固**：移除配置中引发渲染线程竞态的 `redraw_timer`，舞台/防穿透地板/构图/实时描边改用定时器延迟防抖，动态 JSON 下拉菜单改用持久化缓存彻底避免悬空指针崩溃，未加载外部 LUT 时保持原色不黑屏。

## v0.5.0 更新亮点

- **纯 PMX 免资源渲染模式（可选勾选开启）**：侧边栏默认保持原有「绝区零游戏资源」模式；勾选 **「纯 PMX 免资源（无需 JSON / 贴图目录）」** 后，无需准备任何游戏解包 JSON 或 DNMA 贴图，直接导入 PMX 即可一键出图。主要针对无资源绝区零 PMX 优化，同时兼容原神、崩坏：星穹铁道、鸣潮（支持 UE 前缀与拼音材质名）及 TDA / 通用 MMD 模型。
- **自适应数学 Face SDF + 3D 头部椭球兜底（同步 `ZZZ_Toon v0.4.0`）**：扫描时自动定位脸部 UV 中心与鼻尖锚点，在对称 UV 模型上实时生成纯数学 512×512 Face SDF（自动对齐男女不同 UV 纵向比例）；遇到非对称/非常规脸部 UV 自动切换 `ZZZ_Toon_Core` 内置 3D 头部椭球平滑法线彻底消除眼窝/鼻梁脏影；亦支持在 `face` 槽手动切换或外挂自定义 SDF 贴图。
- **6 类质感预设 & 跨游戏精确抠图**：自动匹配 `布料 / 皮肤 / 皮革丝袜 / 金属 / 头发 / 自发光`，金属自动使用纯数学工作室反射球 MatCap（并智能复用 PMX 自带 Sphere），头发支持程序化发丝高光，`*AL` 自发光槽联动多级 Bloom；按材质实际 UV 落区精准检测 Alpha（防止共用图集上的实心衣服误判透明），新增 `脸部贴花（face_decal）` 域隔离腮红/表情防穿刘海，完整保留原生 Morph 与前刘海眼透。

## v0.4.1 更新说明

- **着色器节点库全面整理（同步 ZZZ_Toon v0.3.1）**：将 `ZZZ_Toon_Core` 从 329 节点单图拆分为 4 大阶段彩色 Frame 与 13 个清晰子节点组，配合局部精简入口与拓扑无重叠排版（`ZZZ_Toon_Maps` / `ZZZ_Toon_Outline` 同步整理），提升节点可读性与维护性；渲染公式与输出结果 100% 保持不变。

## v0.4.0 更新亮点

- **外观与眼透实时微调面板**：侧边栏默认展开「外观与眼透微调」，支持配置前后调节「眼睛透刘海 / 眉毛透刘海」（`ZZZ_EyeThrough` 眼/眉分离透出）、可选独立面部主光、实时描边倍率、屏幕边缘光强度、3D LUT 模式与多级 Bloom，均走守卫白名单热调，不破坏校验。
- **内置纯数学 3D LUT 与 3 级金字塔 Bloom**：纯 NumPy 实时生成并打包 `1024×32` 浮点 EXR 3D LUT（8 角三线性插值），同时支持加载外部 `.dds` / `.exr` / `.png` 自定义 LUT；采用 Goo 原生 3 级金字塔 `ZZZ_MultiBloom`。
- **游戏材质质感升级**：接入自发光（`_Emission` / `_EmissionColor[1..5]`）、材质平滑度与高光形状（`_AlbedoSmoothness` / `_Glossiness` / `_HighlightShape` / `_ShapeSoftness`）、非皮肤反照率提纯与金属漫反射压暗、面部柔和中心高光，并支持 `_EyeColorMap`（`Eye_E`）乘法染色。
- **映射与诊断增强**：新增 Tier-0 SHA-256 精确图集匹配与零误差并列拦截、贴图三态诊断（`missing` / `ambiguous` / `outside`）、多外观前缀提示及通用词 `表情` 分类。

## v0.3.1 vs v0.4.0 高清对比

| 伊芙琳（特写：v0.3.1 vs v0.4.0） | 耀嘉音（特写：v0.3.1 vs v0.4.0） |
|:---:|:---:|
| ![伊芙琳 v0.3.1 vs v0.4.0 特写对比](docs/images/compare_evelyn_closeup.jpg) | ![耀嘉音 v0.3.1 vs v0.4.0 特写对比](docs/images/compare_astra_closeup.jpg) |

| 伊芙琳（全身：v0.3.1 vs v0.4.0） | 耀嘉音（全身：v0.3.1 vs v0.4.0） |
|:---:|:---:|
| ![伊芙琳 v0.3.1 vs v0.4.0 全身对比](docs/images/compare_evelyn_full.jpg) | ![耀嘉音 v0.3.1 vs v0.4.0 全身对比](docs/images/compare_astra_full.jpg) |

![克拉蕾 v0.4.0 46/46 全自动绑定实拍](docs/images/claret_v040_hd.jpg)

## 特性

- **按材质匹配，没有角色名单。** 每个 PMX 材质单独关联游戏 JSON 与贴图。证据不足的槽不会硬配：它们在「材质映射」列表顶部标红并默认保留 MMD 原材质，你可以手动选择 JSON，选择会保存在资源目录的 `zzz_mapping.json`，下次扫描自动沿用。
- **自带 Toon 着色器。** 三段明暗、脸部 SDF 阴影、鼻尖线、MatCap 金属、头发高光、屏幕空间边缘光，节点组在运行时由代码生成。
- **自带描边与透明材质支持。** 逐面背面壳，线宽随相机距离和焦距缩放，深色衣料上自动压暗，细小零件不描边；镜片/玻璃/薄纱可按「材质 Alpha × 贴图 Alpha」半透明显示（`自动 / 透明 / 不透明` 可调）并自动关闭描边。
- **可选主光。** 在面板里选一盏日光灯作为主光，着色器实时读取它的方向和颜色。
- **逐槽背面剔除。** 每个槽可设自动 / 开 / 关，用来处理双面的头发、裙摆和内衬。
- **法线朝内检测。** 对保留原材质的槽，如果法线整体朝内（原材质会渲染成黑色），会提示并自动改用几何法线渲染。
- **回退点与兼容预检。** 配置前预检 MMD Tools 兼容性并调用原生「按材质分离」（支持 MMD Tools 4.5.x 保留原始 `custom_normal`），核对顶点、权重、形态键、UV 与自定义法线是否一致；每个阶段都会写一个完整的回退 .blend。原骨骼、动作入口和材质 Morph 保持可用。

![面部 SDF、鼻线与屏幕空间边缘光细节](docs/images/closeup.jpg)

## 环境要求

- Goo Engine 4.4（普通 Blender 没有等效降级，版本不符时插件会中止）。
- 已启用的 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)。
- 你有权使用的《绝区零》PMX 模型。
- 与该角色、该外观对应的游戏资源目录，里面要有 `Materials`（材质 JSON）和 `Textures`（贴图）两个子目录。
- 插件本身不带模型、贴图、JSON，也不会替你安装 MMD Tools。
## 安装

1. 从 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases) 下载 `zzz_mmd_toon_*.zip`，不要解压。
2. 用 Goo Engine 打开 编辑 → 偏好设置 → 插件 → 从磁盘安装，选择这个 ZIP，勾选启用「仿ZZZ渲染 · MMD」。
3. 如果装过旧版，先卸载旧版再安装，否则两个版本会冲突。

## 使用

1. 用 MMD Tools 导入 PMX（常用导入比例 0.08），先保存一次 `.blend` 工程，切到对象模式并选中 MMD 根物体。
2. 在 3D 视图按 `N` 打开侧栏，进入「仿ZZZ渲染」页签。
3. 在「**1 角色资源设置**」选择角色的游戏 JSON 与贴图目录（或勾选「**纯 PMX 免资源**」），点「**2 扫描材质**」。
4. 展开「材质映射」看一眼列表顶部标红的未映射槽：可以为它们选 JSON，或切「背面剔除」「透明材质」；也可以不管，它们会默认保留 MMD 原材质。
5. 点「**3 一键配置并渲染**」（或先在「高级与回退」里点「仅配置，不渲染」）。如果还有未映射的槽，第一次点击只给提示，再点一次才会继续。
6. 输出自动存放在 `.blend` 同目录的 `仿ZZZ渲染输出`（未保存工程则在系统临时目录），内含新工程、PNG 预览、配置验证报告和各阶段回退点。

配置完成后，主光、独立面部主光、目影透射颜色可以继续实时调；**眼透、3D LUT、多级 Bloom、屏幕边缘光**属于合成器后期，按 `F12` 渲染后查看，或出过一帧图后拖动滑块实时刷新（按 Ctrl+Z 或从 `00` 回退点可重配映射与全局描边倍率）。如需模拟物理，请在确认材质后使用 **MMD Tools 自带的物理面板（Build / Clean）**；若使用 60fps 倍帧，请先 Clean Physics，倍帧后再在 60fps 下 Rebuild 并烘焙缓存。

更详细的说明见 [快速开始](docs/快速开始.md) 和 [插件说明](zzz_mmd_toon/README.md)。

## 常见问题

**某个材质渲染成纯黑。** 多半是该材质的法线朝内。如果它是保留原材质的槽，插件会自动改用几何法线并在列表里提示；更好的做法是为它选一个对应的游戏 JSON。

**头发或裙摆的背面不见了 / 多出一层。** 这是背面剔除的问题。游戏数据里很多材质是双面的，插件按数据自动决定；个别槽不对时，在该槽的「背面剔除」里改成「开」或「关」。

**描边偏粗或偏细。** 每个槽有自己的描边宽度，面板里还有整体的描边倍率。

**换角色或换外观。** 一个工程一次只配置一个角色。换角色请新开工程。

**为什么拉满「眼睛/眉毛透刘海」或调 LUT/Bloom 在 3D 视口里没变化？** 「眼睛/眉毛透刘海」需要合成 `ViewLayer` 与 `Eye` 双渲染层，3D 视口不支持跨层显示；`3D LUT` 与 `Bloom` 也是合成器后期。请按 `F12`（或点一键配置并渲染）在渲染窗口查看；渲过一帧后，再在面板拖动滑块就会实时刷新渲染结果。

**缺少角色 JSON / 贴图资源。** 可以勾选面板顶部的「**纯 PMX 免资源（无需 JSON / 贴图目录）**」直接一键渲染；若仍想准备游戏资源，第三方小众站点如 [HJT 工作室](https://hjtstudio.com/zzz) 有部分整理资源，质量与完整度参差不齐，请自行甄别并遵守相关使用条款。

## 已知限制

- 部分特殊金属/特效槽的 MatCap 质感仍依赖原生贴图完整度；内置 16 张高频公共 MatCap 已覆盖常见共用资源，但冷门专属 MatCap 仍需角色目录自带或保持原样。
- 部分衣料的色调与游戏有差别，比如维琳娜的蓝色裙子偏亮。
- 一次只处理一个角色，不支持同一场景里配置多个角色。
- 不是逐像素复现。物理透射、变身与部分复杂武器/特效尚未实现。
- 主流程针对《绝区零》角色设计与验证；「纯 PMX 免资源」模式对原神、星铁、鸣潮及通用 MMD 做了兼容，但不保证所有第三方改造模型的材质效果一致。
## 仓库结构

| 路径 | 内容 |
|---|---|
| `zzz_mmd_toon/` | 插件运行时代码 |
| `build_release.py` | 打包脚本，只打包白名单里的模块，输出到 `dist/` |
| `docs/` | `CONTRACT.md` 设计约定，`快速开始.md` 使用说明 |
| `tests/unit/` | 纯 Python 单元测试 |
| `tests/blender/` | 需要 Goo Engine 的集成测试 |
| `tests/tools/` | 辅助脚本 |

## 实现概览

| 部分 | 做法 |
|---|---|
| 着色 | `toon_build.py` 在运行时构建 `ZZZ_Toon_Core`，`toon_surface.py` 把它接到每个材质；三个节点组被所有材质共享 |
| 描边 | `outline_geometry.py` 生成壳，`toon_outline.py` 的 `WIDTH_K` 决定整体粗细，宽度由修改器输入 `Frame Scale`（传感器宽度 / 焦距）驱动 |
| 边缘光 | Core 内置屏幕空间边缘光，同时写 `Rim` AOV 给合成器节点组 `ZZZ_ScreenSpaceRim` |
| 光与头部朝向 | `light_head.py` 的几何节点组 `ZZZ_LightHead` 把光向、光色、头部中心 / 朝向 / 右向写成点属性，着色器直接读取 |
| 渲染场景 | `renderer*.py` 用代码建立相机、Sun、头部空物体、World、双 ViewLayer 与合成器，不内嵌任何 .blend 资产 |

## 开发与测试

```bash
# 单元测试
python -m unittest discover -s tests/unit -p "test_*.py"

# 检查打包清单，然后构建 ZIP
python build_release.py --check
python build_release.py
```

集成测试需要 Goo Engine，并且要告诉测试在哪里找依赖和你自己的模型：

```bash
cp tests/fixtures.example.json tests/fixtures.json   # 填入自己的 PMX 与资源目录，该文件已被 .gitignore 忽略
export ZZZ_MMD_TOOLS_PARENT=/path/to/extensions/blender_org   # 包含 mmd_tools 的目录，可省略（会尝试 Blender 4.4 默认位置）
export ZZZ_GOO_EXE=/path/to/blender   # Goo 可执行文件，可省略（在 Goo 内运行时自动取当前程序）

# 端到端：导入 PMX、配置、渲染并校验（kind 为 fixtures.json 里的键）
blender --factory-startup -b --python tests/blender/blender_universal.py -- astra

# 隔离安装测试（BLENDER_USER_SCRIPTS 需指向一个全新目录）
blender --factory-startup -b --python tests/blender/blender_zip_install.py -- /绝对路径/发行.zip astra
```

运行 Blender 测试时要加 `--factory-startup`，否则已安装的同名插件会和源码版冲突。测试输出写在 `test_outputs/`，可随时删除。

`blender_normal_guards.py` 里有一个用例依赖 MMD Tools 导入的结果：同一个模型每次导入得到的特定法线对数量在 0 到 4 之间波动，用例要求至少 4 个，所以偶尔会失败。这与插件本身无关。

## 许可

- 插件代码（`zzz_mmd_toon/`、`build_release.py`、`tests/`）以 **GPL-3.0-or-later** 发布，全文见 [LICENSE](LICENSE)。
- Toon 着色器的节点组（`ZZZ_Toon_Core`、`ZZZ_Toon_Maps`、`ZZZ_Toon_Outline`）另以 **CC BY 4.0** 发布，见 [zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。插件里的 `toon_*.py` 是它的代码生成版本，随插件按 GPL 分发。
- 「绝区零」及相关名称、角色和美术资源的权利归其权利人所有。本仓库不授予这些内容的再分发权，使用时请遵守模型、游戏资源和 MMD Tools 各自的条款。

## 开发方式

本插件的代码、测试与文档由 [dsh（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness) 及 Antigravity（Gemini）驱动的 AI 编程代理完成，使用的模型有 Opus 5.5、Sonnet 5.5、GPT 6.1 Sol、DeepSeek V4.1 Flash 和 Gemini。作者负责需求、方向与验收。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
