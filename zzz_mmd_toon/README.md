# 仿ZZZ渲染 · MMD 0.9.4.2

用 Blender 5.3 把 PMX 模型渲染成《绝区零》风格。可以先配好一位角色，再把舞伴加入同一场景。

[中文主页与效果图](https://github.com/Teyvat0/zzz-toon-plugin) · [English](https://github.com/Teyvat0/zzz-toon-plugin/blob/main/docs/README.en.md) · [双人舞与操作演示](https://www.bilibili.com/video/BV1sdC2zYEFf/) · [下载更新](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest)

## 安装与第一张图

1. 使用官方 **Blender 5.3**。安装并启用 [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)。升级时先卸载旧版渲染插件。
2. 在「编辑 → 偏好设置 → 插件 → 从磁盘安装」选择整个 `zzz_mmd_toon_*.zip`，无需解压。启用「仿ZZZ渲染 · MMD」。
3. 用 MMD Tools 导入 PMX（常用比例 `0.08`），保存一次 `.blend`。在物体模式选中 MMD 根物体或骨架，在 3D 视图按 `N` 打开「仿ZZZ渲染」。
4. 在「1 角色资源设置」选择对应外观的资源目录，里面应有 `Materials` 和 `Textures`。只有模型和自带贴图时勾选「纯 PMX 免资源」。
5. 点「2 扫描材质」，处理「材质映射」顶部标红的槽，再点「3 一键配置并渲染」。新工程、预览图、报告和启用的回退点都在原工程旁的 **仿ZZZ渲染输出** 目录。

> **铃和哲需要手动调整材质。** 游戏资源里的装饰件很多，部分槽位无法自动匹配。选中标红的槽，手动选择对应 JSON，或选择「保留 MMD 原材质」。

## 和舞伴一起跳

1. 在配好的渲染场景中直接导入第二个 PMX，调好站位。选中新角色的根物体，设置资源并扫描，点击「3 配置并加入当前场景」。
2. 在「同场角色」点击名字，分别调眼透、刘海发影、面部补光和描边。两人共用相机、舞台、主光和后期。
3. 分别导入角色 VMD，再按需导入相机 VMD。取消勾选 `Use NLA`。如需 60 fps，在「MMD 舞蹈 60fps」检查动作数，建议先整批倍帧，再构建物理，最后烘焙。已有烘焙时先清理缓存。
4. 多人用「构建全场角色物理并另存」，单人用 MMD Tools 的 Build。复杂模型可能需要等待数十秒。已验证 2–3 人同场，暂不支持跨角色布料碰撞或直接合并两个已配置工程。

## 检查画面

- **发黑或多出一层**　在「材质映射」单独取消异常的 `+` 叠层，例如 `髮+`。普通槽位请核对 JSON 或选择「保留 MMD 原材质」。
- **预览后期**　切换到 Rendered 视图并打开「视口实时合成预览」，查看 LUT、Bloom 和边缘光。按 `F12` 确认最终双层眼透。
- **导出展示**　「角色展示与转台」支持全场、当前或所选角色，可输出四视图、八视图和 72 帧转台。

[快速开始](https://github.com/Teyvat0/zzz-toon-plugin/blob/main/docs/快速开始.md) 介绍旧档升级、回退点和常见问题。插件会在启用时检查更新，可在偏好设置关闭。使用 Goo Engine 4.4 请下载 [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0)。

本插件为非官方同人工具，与米哈游无关。请自行准备有权使用的模型和素材。安装包不含角色模型、游戏贴图或解包数据。代码按 [GPL-3.0-or-later](https://github.com/Teyvat0/zzz-toon-plugin/blob/main/LICENSE) 开源，内置 Toon 节点组按 [CC BY 4.0](https://github.com/Teyvat0/zzz-toon-shader) 开源。纯 PMX 模式内置 3D 几何 JFA 脸部 SDF 烘焙内核的算法思路参考并致谢 [Timeless0720/Anime-Face-SDF-Baker](https://github.com/Timeless0720/Anime-Face-SDF-Baker)（GPL-3.0-or-later）。
