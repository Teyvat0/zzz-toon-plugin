# 仿 ZZZ 渲染 · MMD

简体中文 · [English](docs/README.en.md)　|　当前版本 **0.9.4.1**　|　Blender 5.3 · [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)

在 Blender 里把 PMX 模型渲染成《绝区零》风格。插件自动配置材质、描边、灯光和后期，无需手动连节点或下载 `.blend` 模板。

**[下载最新版 ZIP](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest)　·　[快速开始](docs/快速开始.md)　·　[看双人舞和功能演示](https://www.bilibili.com/video/BV1sdC2zYEFf/)　·　[更新日志](https://github.com/Teyvat0/zzz-toon-plugin/releases)**

[![这次可以一起跳了！铃与哲的双人同场渲染，点击观看 B 站完整演示](docs/images/hero.jpg)](https://www.bilibili.com/video/BV1sdC2zYEFf/)

## 从独舞到双人同场

| 小挽昼 ·《妄想天使》 | 铃与哲 ·《娃娃脸》 |
|:---:|:---:|
| ![小挽昼转身、抬手和踢腿的单人渲染片段](docs/images/wanzhou.gif) | [![铃与哲面对面配合的双人渲染片段](docs/images/duet.gif)](https://www.bilibili.com/video/BV1sdC2zYEFf/) |

第一位角色配好后，直接在渲染场景里导入第二位。两人共用舞台、主光、相机和后期，眼透、刘海发影、面部补光和描边可以分开调。

**只调铃的刘海，看看哲的脸。** 左右两张图取自同一帧，右图只加深了铃的刘海发影。

![同一机位的发影对比，铃的额头阴影加深，哲的面部光照保持不变](docs/images/fringe.jpg)

> **铃和哲需要手动调整材质。** 游戏资源中有大量装饰件，部分材质槽无法自动匹配。扫描后检查「材质映射」顶部标红的槽，手动选择对应 JSON，或选择「保留 MMD 原材质」。上面的双人舞展示了调整后的效果。

<details>
<summary>演示素材与借物表</summary>

- 小挽昼《妄想天使》 模型 miHoYo / 杏子酱Kyouko，动作 miHoYo / 岚贝贝。
- 铃与哲《娃娃脸》 模型 miHoYo / 观海子，动作 开天的月 / 祁晴luii。
- [完整视频](https://www.bilibili.com/video/BV1sdC2zYEFf/) 的讲解配乐为三Z-STUDIO / HOYO-MiX《60%的日常》，Fairy 配音由 GPT-SoVITS 合成。

</details>

## 第一次出图

1. 使用 **官方 Blender 5.3**，安装并启用 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)。升级插件时先卸载旧版。
2. 在 [最新发行版](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest) 的 **Assets** 下载 `zzz_mmd_toon_*.zip`，不要下载 `Source code`，也不用解压。在「编辑 → 偏好设置 → 插件 → 从磁盘安装」选择 ZIP 并启用插件。
3. 用 MMD Tools 导入 PMX，先保存一次 `.blend`。在物体模式选中 MMD 根物体或骨架，按 `N` 打开「仿ZZZ渲染」。
4. 在「1 角色资源设置」按下表选择模式，点击「2 扫描材质」，检查标红的材质槽。
5. 点击「3 一键配置并渲染」。工程、预览图、验证报告和已启用的回退点都在原工程旁的 **仿ZZZ渲染输出** 文件夹。

| 手里的素材 | 选择模式 | 怎么设置 |
|---|---|---|
| PMX 和模型自带贴图 | 纯 PMX 免资源 | 勾选「纯 PMX 免资源」。插件按模型贴图和 UV 识别九类质感，其他游戏和通用 MMD 模型也可尝试。 |
| 另有对应角色和外观的游戏资源 | 游戏资源（默认） | 选择同时包含 `Materials` 和 `Textures` 的目录，用游戏参数细化脸部阴影、头发和服装材质。 |

<details>
<summary>看两种模式的同机位对比，以及更多角色效果图</summary>

每张图左侧为纯 PMX，右侧为游戏资源模式。点击图片可查看大图。

| 挽昼（艾尔妲） | 星见雅 | 蕾米埃尔 |
|:---:|:---:|:---:|
| ![挽昼模式对比](docs/images/mode_wanzhou.jpg) | ![星见雅模式对比](docs/images/mode_miyabi.jpg) | ![蕾米埃尔模式对比](docs/images/mode_remielle.jpg) |

| 伊芙琳 | 克拉蕾 | 挽昼 |
|:---:|:---:|:---:|
| ![伊芙琳](docs/images/evelyn.jpg) | ![克拉蕾](docs/images/claret.jpg) | ![挽昼](docs/images/eldreda.jpg) |

</details>

## 做一段双人舞

1. **加入舞伴**　在配好的渲染场景里导入第二个 PMX，调整站位，选中新角色的根物体。确认资源、扫描材质，点击「3 配置并加入当前场景」。支持两种模式混用，也能重复导入同一个模型。
2. **分别调外观**　在「同场角色」里点击角色名，再调发影、眼透、补光或描边。打开渲染视图的「视口实时合成预览」可调整 LUT、Bloom 和边缘光，双层眼透以 `F12` 为准。
3. **导入动作**　分别导入角色 VMD，需要运镜时再导入相机 VMD。在「MMD 舞蹈 60fps」核对角色和相机动作数。要输出 60 fps，建议在构建物理前点「一键 30 → 60fps 倍帧」。可整批还原至 30 fps。
4. **构建物理**　多人使用「构建全场角色物理并另存」，单人使用 MMD Tools 的 Build。最后烘焙缓存并试渲染几帧。

已验证 2–3 人同场。暂不支持跨角色布料碰撞，也不能直接合并两个已配置的工程。[动作与物理、旧档升级、回退和转台导出](docs/快速开始.md)

## 常见问题

- **局部发黑或多出一层**　在「材质映射」中单独取消异常的 `+` 叠层。普通槽位请核对 JSON，或切换到「保留 MMD 原材质」。
- **倍帧时检测到 NLA 或已烘焙物理**　导入 VMD 时取消勾选 `Use NLA`。已烘焙的工程先清理物理缓存，倍帧后按新帧率重新构建和烘焙。
- **构建物理很慢**　复杂模型的刚体和约束可能需要数十秒来生成。可查看 Blender 控制台进度，报错时请保留日志和配置报告。
- **使用旧版 Goo Engine**　Goo Engine 4.4 的最后支持版本是 [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0)。当前主线使用官方 Blender 5.3。
- **检查更新**　插件启用时会在后台检查新版本，可在偏好设置中关闭。

## 开发与许可

[插件源码](zzz_mmd_toon/) · [构建与测试](tests/blender/README.md) · [技术约定](docs/CONTRACT.md) · [独立着色器仓库](https://github.com/Teyvat0/zzz-toon-shader)

这是非官方同人工具，与米哈游无关。请自行准备有权使用的模型和素材。安装包不分发角色模型、游戏贴图或解包数据。角色及演示素材的权利归各自权利人所有。

插件代码按 [GPL-3.0-or-later](LICENSE) 开源。内置节点组 `ZZZ_Toon_Core`、`ZZZ_Toon_Maps`、`ZZZ_Toon_Outline` 按 [CC BY 4.0](https://github.com/Teyvat0/zzz-toon-shader) 开源。

纯 PMX 模式内置 3D 几何 JFA 脸部 SDF 烘焙内核的算法思路参考并致谢 [Timeless0720/Anime-Face-SDF-Baker](https://github.com/Timeless0720/Anime-Face-SDF-Baker)（GPL-3.0-or-later）。

作者负责需求、方向和验收，代码、测试与文档由 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 和 Antigravity（Gemini）协助完成。
