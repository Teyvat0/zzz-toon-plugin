# ZZZ-style rendering for MMD

[简体中文](../README.md) · English　|　v0.9.4.1　|　Blender 5.3 · [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)

Render PMX models in the style of *Zenless Zone Zero*. The Blender add-on sets up toon materials, outlines, lighting and compositing. You can start with the textures that came with your model.

**[Download the add-on](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest) · [Watch the duet and walkthrough on Bilibili](https://www.bilibili.com/video/BV1sdC2zYEFf/) · [Release notes](https://github.com/Teyvat0/zzz-toon-plugin/releases)**

[![Belle and Wise dance together in Blender. Watch the full demo on Bilibili.](images/hero.jpg)](https://www.bilibili.com/video/BV1sdC2zYEFf/)

## From a solo to a duet

| Solo · 小挽昼 | Duet · Belle and Wise |
|:---:|:---:|
| ![A solo dance with a turn and a kick](images/wanzhou.gif) | [![Belle and Wise performing a coordinated dance](images/duet.gif)](https://www.bilibili.com/video/BV1sdC2zYEFf/) |

Import a second dancer into the scene you just set up. The dancers share a stage, key light, camera and compositor. Each character has separate controls for eye visibility through hair, fringe shadows, facial fill light and outlines.

**Watch Belle’s forehead and Wise’s face.** Both renders show the same frame. Only Belle’s fringe shadow is darker on the right.

![Side-by-side renders with stronger shadows under Belle’s bangs on the right and unchanged lighting on Wise](images/fringe.jpg)

> **Belle (铃) and Wise (哲) require manual material adjustments.** Their game assets include many accessories. After scanning, check the red slots at the top of 材质映射 (material mapping). Pick the matching JSON file or select 保留 MMD 原材质 to keep the original material. The duet shows the result after adjustment.

<details>
<summary>Demo credits</summary>

- Solo · 小挽昼《妄想天使》 — model by miHoYo / 杏子酱Kyouko, motion by miHoYo / 岚贝贝.
- Duet · 铃与哲《娃娃脸》 — models by miHoYo / 观海子, motion by 开天的月 / 祁晴luii.
- [Video walkthrough](https://www.bilibili.com/video/BV1sdC2zYEFf/) — music by 三Z-STUDIO / HOYO-MiX (《60%的日常》), Fairy voice synthesized with GPT-SoVITS.

</details>

## Your first render

1. Use the official **Blender 5.3** build. Install and enable [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools). Remove any previous version of this add-on before upgrading.
2. Under **Assets** on the [latest release](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest), download `zzz_mmd_toon_*.zip`. Keep it zipped. In **Edit → Preferences → Add-ons → Install from Disk**, select the ZIP and enable **仿ZZZ渲染 · MMD**.
3. Import a PMX with MMD Tools. Save the `.blend` file. In Object Mode, select the MMD root or armature. Press `N` in the 3D Viewport and open **仿ZZZ渲染**.
4. Choose a mode under **1 角色资源设置** using the table below. Click **2 扫描材质** to scan materials and review any red slots.
5. Click **3 一键配置并渲染**. Look in **仿ZZZ渲染输出** next to the original file for your configured project, preview image, validation report and any recovery files.

| What you have | Mode | Setup |
|---|---|---|
| A PMX and its textures | PMX only | Enable **纯 PMX 免资源**. The add-on uses the model’s textures and UVs to style nine material types. You can also try this mode with other MMD models. |
| Matching game assets for the character and outfit | Game assets (default) | Select the directory containing both `Materials` and `Textures`. Game parameters refine face shading, hair and clothing. |

<details>
<summary>Compare modes and see more renders</summary>

Each comparison shows PMX only on the left and game assets on the right.

| 挽昼 | 星见雅 | 蕾米埃尔 |
|:---:|:---:|:---:|
| ![挽昼 comparison](images/mode_wanzhou.jpg) | ![星见雅 comparison](images/mode_miyabi.jpg) | ![蕾米埃尔 comparison](images/mode_remielle.jpg) |

| 伊芙琳 | 克拉蕾 | 挽昼 |
|:---:|:---:|:---:|
| ![伊芙琳 portrait](images/evelyn.jpg) | ![克拉蕾 portrait](images/claret.jpg) | ![挽昼 portrait](images/eldreda.jpg) |

</details>

## Animate two dancers

1. **Add a partner.** Import another PMX directly into the configured scene. Position it, select its MMD root, choose its resources and scan the materials. Click **3 配置并加入当前场景**. You can mix modes or import a second copy of the same model.
2. **Adjust each dancer.** Select a name under **同场角色** before editing that character’s appearance. In Rendered view, enable **视口实时合成预览** to preview the LUT, bloom and rim light. Press `F12` to check the final two-layer eye composite.
3. **Import motion.** Load a VMD for each dancer and optionally a camera VMD. Disable `Use NLA` on import. Check the motion counts in **MMD 舞蹈 60fps**. For 60 fps, run **一键 30 → 60fps 倍帧** before building physics. You can restore the whole batch to 30 fps.
4. **Build physics.** Use **构建全场角色物理并另存** for multiple dancers or MMD Tools’ **Build** for one. Bake the cache last and test a few frames. Clear any existing bake before changing frame rate.

Tested with two and three characters. Cross-character cloth collisions and merging two configured projects are unsupported. The [Chinese guide](快速开始.md) covers project upgrades, recovery files and turntable exports.

## Troubleshooting

- **Dark patches or extra layers** — Disable the affected `+` overlay in 材质映射. For other slots, check the JSON assignment or choose 保留 MMD 原材质.
- **Slow physics setup** — Rigid bodies and constraints can take tens of seconds to build. Check Blender’s console for progress.
- **Older Blender builds** — [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0) was the last release for Goo Engine 4.4.
- **Update checks** — You can turn off automatic checks in the add-on preferences.

## Development and licensing

[Source](../zzz_mmd_toon/) · [Build and test instructions](../tests/blender/README.md) · [Technical notes](CONTRACT.md) · [Shader repository](https://github.com/Teyvat0/zzz-toon-shader)

This unofficial fan project is unaffiliated with miHoYo. Supply your own authorized models and assets. The add-on does not distribute character models, game textures or extracted game data. The characters and demo assets belong to their respective rights holders.

The add-on code is licensed under [GPL-3.0-or-later](../LICENSE). The bundled `ZZZ_Toon_Core`, `ZZZ_Toon_Maps` and `ZZZ_Toon_Outline` node groups are available under [CC BY 4.0](https://github.com/Teyvat0/zzz-toon-shader).

The built-in 3D JFA 16-bit Face SDF baker for PMX-only mode draws algorithm inspiration from [Timeless0720/Anime-Face-SDF-Baker](https://github.com/Timeless0720/Anime-Face-SDF-Baker) (GPL-3.0-or-later).

The author defines the requirements, directs development and reviews the results. [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and Antigravity (Gemini) assisted with code, tests and documentation.
