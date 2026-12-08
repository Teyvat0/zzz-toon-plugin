# 仿ZZZ渲染 · MMD

把 MMD Tools 导入的《绝区零》PMX 模型，在 **Blender 5.3 原生 NPR 管线**里一键配置成接近游戏的卡通渲染。

![仿ZZZ渲染 · MMD 效果封面](docs/images/banner.jpg)

| 伊芙琳 | 克拉蕾 | 挽昼 |
|:---:|:---:|:---:|
| ![伊芙琳](docs/images/evelyn.jpg) | ![克拉蕾](docs/images/claret.jpg) | ![挽昼](docs/images/eldreda.jpg) |

> 本项目是同人性质的非官方项目，与米哈游无关。仓库不含任何角色模型、游戏贴图或游戏数据。

当前版本 **0.8.1**，下载见 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases)。着色器部分单独开源：[zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。

## 路线说明

**本项目从 v0.8 起只面向 Blender 5.3（官方普通分支）。** Goo Engine 4.4 不再维护：旧后端代码暂时保留在仓库里，但不再开发、不再测试，也不保证可用；需要 Goo 的请使用 [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0)。

- **v0.7（已完成）**：全模块重构，拆成 6 个子包，放开版本锁。
- **v0.8（已完成）**：接入 Blender 5.3 原生 NPR 节点，合成器全链适配，丝袜 / 武器 / 特效三类材质校准。
- **v0.9（计划）**：多角色同场渲染。
- **v1.0（计划）**：Blender 5.3 正式版收口，彻底移除 Goo 旧后端。

详细拆解见 [docs/ROADMAP.md](docs/ROADMAP.md)（该文档写于路线调整前，Goo 相关部分以本节为准）。

## v0.8 更新亮点

- **5.3 原生 NPR 后端**：基于 `LightEvaluation`、`ShadowRaycast`、`LightInfo`、`LightAccumulation`，用「基底层 + 逐灯增量」两路组合出三段明暗。
- **阴影更干净**：Sun 阴影开启过滤半径与抖动抗锯齿；角色自身投影默认关闭，避免头发和披风上出现杂乱块影；舞台地面的脚底投影保持柔和。描边壳只对相机光线可见，不再污染阴影。
- **画面可调**：合成器输出新增「对比度」滑块，在侧边栏「角色 3D LUT 调色」里实时调节；默认描边比旧版粗约 1.5 倍。
- **丝袜 / 武器 / 特效**：新增 `stocking`（视角菲涅尔透肉）、`weapon`（高对比金属与自发光）、`fx`（加色与透明混合，自动关闭投影与描边）三类材质预设。
- **5.3 兼容修复**：适配 5.3 的 Slotted Actions、节点端口改名、渲染格式切换等变化，修复动作分离、60fps 倍帧与视频预设崩溃。

## 特性

- **双模式（游戏资源 / 纯 PMX 免资源）**：默认按材质匹配游戏 JSON 与贴图，证据不足的槽在「材质映射」列表顶部标红并保留 MMD 原材质；没有解包资源时勾选「纯 PMX 免资源」，自动识别 6 类质感，并用数学 Face SDF / 3D 椭球做脸部光照（兼容绝区零、原神、星铁、鸣潮及通用 MMD 模型）。
- **代码生成着色器与后期链**：三段明暗、脸部 SDF / 3D 椭球阴影、鼻尖线、MatCap 金属、头发高光、屏幕空间边缘光、前刘海眼 / 眉透出、3D LUT 与线性 HDR 多级 Bloom，全部由代码生成，不内嵌 `.blend` 模板。
- **自带描边、透明材质与逐槽剔除**：背面壳描边随相机距离和焦距缩放；镜片 / 玻璃 / 薄纱支持半透明并自动关闭描边；每个槽可单独切换背面剔除。
- **舞台、灯光与 60fps 倍帧**：5 套程序化舞台、4 种画幅、4 种自动构图与景深、5 套灯光氛围、3 档性能预设，以及可逆的 30→60fps 舞蹈倍帧工具。
- **回退点与兼容预检**：配置前预检 MMD Tools 兼容性，调用原生「按材质分离」并核对顶点、权重、形态键、UV 与自定义法线；每个阶段写完整回退 `.blend`，原骨骼、动作入口与材质 Morph 保持可用。

![面部 SDF、鼻线与屏幕空间边缘光细节](docs/images/closeup.jpg)

## 环境要求

- **Blender 5.3**（官方普通分支）。
- 已启用的 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)。
- 你有权使用的 PMX 模型；使用游戏资源模式时还需对应角色 / 外观的 `Materials` 与 `Textures` 目录。
- 插件本身不带角色模型、游戏贴图、游戏 JSON，也不会替你安装 MMD Tools。

## 安装

1. 从 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases) 下载 `zzz_mmd_toon_*.zip`，不要解压。
2. 在 Blender 5.3 打开 `编辑 → 偏好设置 → 插件 → 从磁盘安装`，选择该 ZIP，勾选启用「仿ZZZ渲染 · MMD」。
3. 如果装过旧版，先卸载旧版再安装，避免两个版本冲突。

## 使用

1. 用 MMD Tools 导入 PMX（常用导入比例 `0.08`），先保存一次 `.blend` 工程，切到对象模式并选中 MMD 根物体。
2. 在 3D 视图按 `N` 打开侧栏，进入「仿ZZZ渲染」页签。
3. 在「**1 角色资源设置**」选择角色的游戏 JSON 与贴图目录（或勾选「**纯 PMX 免资源**」），点「**2 扫描材质**」。
4. 展开「材质映射」查看列表顶部标红的未映射槽：可手动选择 JSON、切换透明材质 / 背面剔除 / 脸部 SDF，或保留 MMD 原材质；在「**舞台与出图**」按需选择舞台、构图比例、灯光氛围与性能预设。
5. 点「**3 一键配置并渲染**」（或在「高级与回退」里点「仅配置，不渲染」）。若仍有未映射槽，第一次点击只提示，再点一次才继续。
6. 输出自动存放在 `.blend` 同目录的 `仿ZZZ渲染输出`（未保存工程则在系统临时目录），内含新工程、PNG 预览、配置验证报告和各阶段回退点。

配置完成后，舞台、构图、景深、主光方位 / 仰角、独立面部主光、目影透射颜色以及 3D LUT 的曝光 / 对比度均可实时调节；**眼透、3D LUT、多级 Bloom、屏幕边缘光**属于合成器后期，按 `F12` 渲染后查看，或出过一帧图后拖动滑块实时刷新。如需物理，请在确认材质后使用 **MMD Tools 自带的物理面板（Build / Clean）**；使用「MMD 舞蹈 60fps」倍帧前请先 Clean Physics，倍帧后再在 60fps 下 Rebuild 并烘焙缓存。

更详细的说明见 [快速开始](docs/快速开始.md) 和 [插件说明](zzz_mmd_toon/README.md)。

## 常见问题

- **某个材质渲染成纯黑**：多半是法线朝内。保留原材质的槽插件会自动改用几何法线并提示，也可在游戏资源模式下为它指定对应 JSON。
- **头发或裙摆背面消失 / 多出一层**：在该槽的「背面剔除」里切换「开」或「关」。
- **调眼透 / LUT / Bloom 在 3D 视口没变化**：这些属于合成器后期，3D 视口不支持，请按 `F12` 渲染查看，出过一帧后拖动滑块即可实时刷新。
- **缺少角色 JSON / 贴图资源**：直接勾选顶部的「**纯 PMX 免资源**」一键渲染。
- **觉得画面不够有对比度 / 描边太细**：对比度在「角色 3D LUT 调色」里调；描边粗细用「描边倍率」。

## 已知限制

- 只支持 Blender 5.3；Goo Engine 4.4 已停止维护（见上方「路线说明」）。
- 一次只处理一个角色，同场景多角色计划在 v0.9 支持。
- **部分角色的头发在 5.3 下仍有透明度问题**：已在耀嘉音（`Scarlet Rock` 外观）上复现，头发整体偏黑、发箍与耳饰缺失，原因仍在排查，修复前遇到可先保留该槽的 MMD 原材质。
- 丝袜、武器与粒子 / FX 已完成接口与参数校准，实际视觉仍会随测试反馈继续微调。
- 主流程针对《绝区零》角色设计与验证；「纯 PMX 免资源」模式兼容原神、星铁、鸣潮及通用 MMD 模型，但不保证所有第三方改模效果一致。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `zzz_mmd_toon/` | 插件运行时代码与内置通用资产（4 脸部 SDF + 16 公共 MatCap） |
| `build_release.py` | 打包脚本，按封闭白名单生成安装包与 manifest 到 `dist/` |
| `release.py` | 版本号同步与 GitHub 发布辅助脚本 |
| `docs/` | `CONTRACT.md` 设计约定，`ROADMAP.md` 迭代路线图，`快速开始.md` 使用说明 |
| `tests/unit/` | 纯 Python 单元测试 |
| `tests/blender/` | 需要 Blender 的集成测试 |
| `tests/tools/` | 辅助诊断与性能采样脚本 |

## 实现概览

| 部分 | 做法 |
|---|---|
| 着色 | `toon_build_npr53.py` 运行时构建 `ZZZ_Toon_Core`，`toon_surface.py` 接入材质；三个节点组由所有材质共享 |
| 描边 | `outline_geometry.py` 生成壳，`toon_outline.py` 的 `WIDTH_K` 决定粗细，宽度由 `Frame Scale` 驱动 |
| 边缘光与后期 | `ZZZ_Toon_Core` 写 `Rim` / `Eye` / `Eyebrow` / `Hair` AOV，`compositor_post.py` 与 `renderer_rim.py` 组合眼透、3D LUT、屏幕边缘光与多级 Bloom |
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

集成测试需要 Blender 5.3，并配置 `tests/fixtures.json`：

```bash
cp tests/fixtures.example.json tests/fixtures.json
export ZZZ_MMD_TOOLS_PARENT=/path/to/extensions/user_default   # 含 mmd_tools 的目录
export ZZZ_E2E_IGNORE_SAVED_MAPPING=1   # 忽略机器上已保存的手动映射，按自动解析验收

# v0.8+ 的 5.3 端到端：导入 PMX → 配置 → 真渲染 → 校验报告 / AOV / 节点端口
blender --factory-startup -b --python tests/blender/blender_53_e2e.py -- astra

# 版本对比特写（同一角色同一机位，仅替换插件版本；ZZZ_PLUGIN_ROOT 指向该版本源码树）
blender --factory-startup -b --python tests/blender/render_version_closeup.py -- wanzhou v0.8.1 out.png
```

`tests/blender/` 里其余脚本（`blender_universal.py`、`blender_zip_install.py` 等）是 **Goo Engine 4.4.3 时代**的集成套件，会硬性检查 `'Goo' in bpy.app.version_string`；在 5.3 上运行会直接失败，请改用上面的 `blender_53_e2e.py`。

运行 Blender 测试时需加 `--factory-startup`，避免已安装插件与源码冲突。

## 许可

- 插件代码（`zzz_mmd_toon/`、`build_release.py`、`tests/`）以 **GPL-3.0-or-later** 发布，全文见 [LICENSE](LICENSE)。
- Toon 着色器节点组（`ZZZ_Toon_Core`、`ZZZ_Toon_Maps`、`ZZZ_Toon_Outline`）另以 **CC BY 4.0** 发布，见 [zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。插件里的 `toon_*.py` 是其代码生成版本，随插件按 GPL 分发。
- 「绝区零」及相关名称、角色和美术资源的权利归其权利人所有。

## 开发方式

本插件的代码、测试与文档由 [dsh（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness) 及 Antigravity（Gemini）驱动的 AI 编程代理完成，作者负责需求、方向与验收。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
