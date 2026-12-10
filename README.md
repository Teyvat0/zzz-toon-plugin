# 仿ZZZ渲染 · MMD

用 MMD Tools 导入《绝区零》模型，点几下就得到接近游戏里的卡通渲染——不用自己连那几百个节点，也不用一个材质一个材质地调。

> [!IMPORTANT]
> **请务必使用最新版本。** 这个插件更新非常频繁（经常一天一个版本），你遇到的问题很可能在最新版已经修好了。
> 下载前先确认 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest) 上的版本号是最新的；反馈 bug 时也请先用最新版复现一次。

![仿ZZZ渲染 · MMD 效果封面](docs/images/banner.jpg)

| 伊芙琳 | 克拉蕾 | 挽昼 |
|:---:|:---:|:---:|
| ![伊芙琳](docs/images/evelyn.jpg) | ![克拉蕾](docs/images/claret.jpg) | ![挽昼](docs/images/eldreda.jpg) |

> 同人性质的非官方项目，与米哈游无关。仓库里不含任何角色模型、游戏贴图或游戏数据，这些需要你自己准备。

当前版本 **0.8.21**，下载见 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases)。着色器部分单独开源：[zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。

## 这个插件是干什么的

MMD 模型导进 Blender 以后，材质是 MMD 自带的简单卡通材质，想变成绝区零那种「三段明暗 + 脸部阴影 + 发丝高光 + 描边」的效果，通常要手搭上百个节点、再逐个材质调参数。

插件替你做完这三件事：

1. **认材质**：读你提供的游戏材质 JSON 和贴图，把 MMD 材质自动对到绝区零的材质上；
2. **搭场景**：用代码现场生成整套 Toon 着色器、描边、灯光、舞台和后期合成，不需要额外的 `.blend` 模板；
3. **出图**：配完直接渲一张预览图；之后还可以在生成好的工程里继续调构图、灯光、LUT。

## 两种模式，先选一种

| 模式 | 适合谁 | 需要准备什么 |
|---|---|---|
| **游戏资源**（默认） | 有解包资源的人 | 角色对应外观的 `Materials` 和 `Textures` |
| **纯 PMX 免资源** | 只有 PMX 的人 | 一个 PMX 就行，靠材质名和贴图特征分成 9 类质感（布料、皮肤、皮革、丝袜、金属、武器、头发、自发光、特效） |

游戏资源模式最准；纯 PMX 模式是「猜」，准头差一些（绝区零、原神、星铁、鸣潮、通用 MMD 模型都能用）。

## 环境要求

- **Blender 5.3**（官方普通版；Goo Engine 4.4 已停止维护，需要 Goo 请用 [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0)）
- 已启用的 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)
- 一个你有权使用的 PMX 模型

插件本身不带模型、贴图、游戏 JSON，也不会替你安装 MMD Tools。

## 安装

1. 从 [Releases](https://github.com/Teyvat0/zzz-toon-plugin/releases) 下载 `zzz_mmd_toon_*.zip`，**不要解压**。
2. Blender 5.3 里打开「编辑 → 偏好设置 → 插件 → 从磁盘安装」，选中这个 ZIP，勾选启用「仿ZZZ渲染 · MMD」。
3. 装过旧版的话，先卸载旧版再装，避免两个版本打架。

## 第一次使用

1. 用 MMD Tools 导入 PMX（常用比例 `0.08`），先保存一次 `.blend`。切到**物体模式**，选中模型最外层的 MMD 根物体（或者选中骨架也行）。
2. 在 3D 视图里按 `N` 打开侧栏，切到「仿ZZZ渲染」页签。
3. 在「**1 角色资源设置**」里选这个角色、这套外观的资源目录；没有资源就勾「**纯 PMX 免资源**」。然后点「**2 扫描材质**」。
4. 看一下「材质映射」：**顶部红色的**是没认出来的槽，可以手动选 JSON，或者直接「保留 MMD 原材质」。舞台、画幅、灯光在「舞台与出图」里调。
5. 点「**3 一键配置并渲染**」。如果还有红色槽，第一次点只会提醒你，再点一次才继续。

输出在 `.blend` 同目录的「仿ZZZ渲染输出」文件夹里：新工程、预览 PNG、配置验证报告，以及 `00/01/02` 几个回退点。出了问题随时能回到配置前。

## 效果在哪儿看

- **3D 视图**看到的是基础着色；**眼透、LUT、Bloom、屏幕边缘光**属于合成器后期，要按 `F12` 渲染才能看到。出过一帧以后，拖滑块会实时刷新。
- 描边粗细用「描边倍率」；画面反差不够用「角色 3D LUT 调色」里的对比度。
- 要用物理：用 **MMD Tools 自带的物理面板**（Build / Clean），插件不接管物理。
- 想给舞蹈上 60fps 倍帧：先用插件里的「MMD 舞蹈 60fps」工具，倍帧前先 Clean Physics。

## 版本对比

同一个角色、同一台相机、同一套灯光，只换插件版本：

**挽昼（艾尔妲）**

![挽昼 12 版本对比](docs/images/versions_wanzhou.jpg)

竖排：每行一个版本，从上往下就是迭代顺序。左边全身（50 mm），右边面部特写（85 mm，与插件「面部特写」同机位、同灯光）。12 个版本全部由本机按同一机位重渲：Goo 时代跑在 Goo Engine 4.4.3，v0.8 起跑在 Blender 5.3。挽昼的资源包缺面部 SDF，早期版本会把脸糊成黑块，统一指定了标准女性 SDF 补正。最后一行是当前版本 **0.8.21**。

**星见雅**

![星见雅 12 版本对比](docs/images/versions_miyabi.jpg)

同样是竖排、每行一个版本。星见雅这条线最能看出黑丝的打磨过程：v0.6.0 给袜子接上 MatCap、v0.8.9 把袜子改成 UV 采样（去掉纵向条纹）、v0.8.17 修正加法叠层、v0.8.21 是当前的黑丝特化 + 眼透修复。前 7 行是 Goo Engine 4.4.3 时代（v0.2.1–v0.7.0），后 5 行是 Blender 5.3 原生 NPR。

## 0.8.21 修了什么

- **眼透（眼睛透刘海）在旧场景失效**：渲染前自动把「未证明的加法叠层」集合从 `Eye` 视图层排除，之前配置好的工程不用重新配置就能恢复。
- **头发类加法叠层不再渲染**（`髮+` / `后发+`）：它们是不透明的重复壳，会遮住眼睛并让头发发黑；其他 `+` 层（`衣肌+` / `体肌+` 等）照旧渲染。
- 版本对比图重制为 12 个版本（v0.2.1 → v0.8.21），全身 + 面部特写同机位。

## 0.8.20 修了什么（自 0.8.15）

- **材质名分类**：`袖口`/`领口`/`项目`/`面具`、`chair`/`surface`/`brown_coat` 之类不再被误判成语义域；游戏路径与纯 PMX 路径共用一套规则。
- **法线朝内的槽**（如星见雅 `衣内`）：自动改用几何法线渲染，不再计入「待映射」红字。
- **加法叠层（名字以 `+` 结尾）**：一律渲染，不再按名字自动丢弃；统一放进 `ZZZ_加法叠层_未证明_*` 集合，「高级与回退 → 显示未证明的加法叠层」可一键关闭（比如爱丽丝的 `髮+` 让头发发黑时，取消勾选即恢复）。
- **回退点与磁盘**：新增「保留最近输出」（默认 3）与「回退点存档」（完整 / 仅配置前 / 不保存）；选择不保存回退点时，单次写盘 61.4 MB → 45.9 MB。
- **镀铬金色可调**：面板新增色相 / 饱和 / 明度三个滑块，默认值与旧版完全一致。
- **头发描边自适应**：按该材质基础贴图 32px 均值 × 0.35 取色，黑发近黑、金发偏暖，不再统一写死近黑。
- **性能**：首次配置 14.87 → 13.50 s，重复点击 3.21 → 2.88 s（克拉蕾 46 槽）。
- 更早的三项修复也在这一版里：星见雅黑丝（0.8.18）、加法叠层盖黑头发（0.8.17）、原生 `custom_normal` 守卫（0.8.16）。

## 常见问题

**「扫描」报错 / 选错目录？**
目录要选到角色那套外观，里面通常有 `Materials` 和 `Textures` 两个文件夹；也可以直接选 `Materials`，插件会自动用上一级。不要选 PMX 自带的 `tex` 文件夹，也不要把多个角色混在一个目录里。

**点一键配置，提示还有未映射的槽？**
红色槽可以「保留 MMD 原材质」，也可以手动给它选 JSON。选过一次会记在资源目录的 `zzz_mapping.json` 里，下次扫描自动沿用。

**某个槽一块纯黑？**
多半是法线朝内。保留原材质的槽插件会自动改用几何法线；如果还黑，就在那一行指定对应 JSON，或者先保留原材质。

**头发或裙摆背面消失 / 多出一层？**
在那一行的「背面剔除」里切开关。

**耀嘉音头发发黑、发箍消失？**
0.8.1 已修（`髮+` 现在走加法叠层）。如果你在旧版本里手动把「髮+」设成过「保留 MMD 原材质」，这个选择会被记住，回映射表把它改回自动就好。

**调了滑块，3D 视图没变化？**
眼透、LUT、Bloom、边缘光都是合成器后期，3D 视图不显示，按 `F12` 看；出过一帧后拖滑块会实时刷新。

**描边太细 / 太粗？**
用「高级与回退」里的描边倍率。第一次配置前调好；配置完再改需要从 `00` 回退点重做。

**没有资源，能用吗？**
勾「纯 PMX 免资源」一键出图，效果比游戏资源模式弱，但能看。

## 已知限制

- 只支持 Blender 5.3，Goo Engine 4.4 不再维护。
- 一次只能配一个角色；同场多角色在 v0.9 计划里。
- 主流程按《绝区零》角色设计；纯 PMX 模式兼容其它游戏和通用模型，但不保证每个第三方改模都完美——认不出的槽会保留 MMD 原材质并标红，不会乱配。
- 丝袜、武器、粒子 / FX 的接口已经做好并校准过，实际观感还会随反馈继续调。

## 版本路线

- **v0.8（已完成）**：切到 Blender 5.3 原生 NPR 管线，合成器全链适配，新增丝袜 / 武器 / FX 三类材质。
- **v0.8.1（当前）**：接触阴影、投影软化、加法叠层修复、配置提速。
- **v0.9（计划）**：多角色同场。
- **v1.0（计划）**：Blender 5.3 正式版收口，彻底移除 Goo 旧后端代码。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `zzz_mmd_toon/` | 插件运行时代码与内置资产（4 张通用脸部 SDF、16 张公共 MatCap） |
| `build_release.py` | 打包脚本，按白名单生成安装包到 `dist/` |
| `release.py` | 版本号同步与发布辅助 |
| `docs/` | 设计约定、路线图、快速开始 |
| `tests/unit/` | 纯 Python 单元测试 |
| `tests/blender/` | 需要 Blender 的集成测试与版本对比渲染 |

## 开发与测试

```bash
# 单元测试
python -m unittest discover -s tests/unit -p "test_*.py"

# 检查打包清单并生成安装包
python build_release.py --check
python build_release.py
```

Blender 端的集成测试需要先配好 `tests/fixtures.json`：

```bash
cp tests/fixtures.example.json tests/fixtures.json
export ZZZ_MMD_TOOLS_PARENT=/path/to/extensions/user_default
export ZZZ_E2E_IGNORE_SAVED_MAPPING=1

# 5.3 端到端：导入 PMX → 配置 → 真渲染 → 校验报告 / AOV / 节点端口
blender --factory-startup -b --python tests/blender/blender_53_e2e.py -- astra
```

`tests/blender/` 里其余脚本是 Goo Engine 4.4.3 时代的套件（会检查 Goo 版本串），在 5.3 上跑不了，请用上面的 `blender_53_e2e.py`。

## 许可

- 插件代码（`zzz_mmd_toon/`、`build_release.py`、`tests/`）按 **GPL-3.0-or-later** 发布，全文见 [LICENSE](LICENSE)。
- Toon 着色器节点组（`ZZZ_Toon_Core` / `ZZZ_Toon_Maps` / `ZZZ_Toon_Outline`）另以 **CC BY 4.0** 发布，见 [zzz-toon-shader](https://github.com/Teyvat0/zzz-toon-shader)。
- 「绝区零」及相关名称、角色、美术资源归其权利人所有。

## 开发方式

代码、测试与文档由 [dsh（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness) 和 Antigravity（Gemini）驱动的 AI 编程代理协助完成，作者负责需求、方向与验收。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
