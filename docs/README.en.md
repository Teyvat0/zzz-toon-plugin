# ZZZ-style rendering for MMD

[简体中文](../README.md) · English　|　v0.9.6　|　Blender 5.3 · [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools)

Render PMX models in the style of *Zenless Zone Zero* in official Blender 5.3. The add-on sets up toon materials, outlines, lighting, stages, and post-processing automatically—no manual node wiring or template `.blend` files required.

**[Download the add-on](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest) · [Watch the duet and walkthrough on Bilibili](https://www.bilibili.com/video/BV1sdC2zYEFf/) · [Release notes](https://github.com/Teyvat0/zzz-toon-plugin/releases)**

[![Belle and Wise dance together in Blender. Watch the full demo on Bilibili.](images/hero.jpg)](https://www.bilibili.com/video/BV1sdC2zYEFf/)

## From a solo to a duet

| Solo · 小挽昼 | Duet · Belle and Wise |
|:---:|:---:|
| ![A solo dance with a turn and a kick](images/wanzhou.gif) | [![Belle and Wise performing a coordinated dance](images/duet.gif)](https://www.bilibili.com/video/BV1sdC2zYEFf/) |

Import a second or third dancer straight into the configured scene. All characters share the stage, key light, camera, and post-processing, while eye visibility through hair, fringe shadows, facial fill light, outline scale, and look snapshots are controlled per character.

**Watch Belle’s forehead and Wise’s face.** Both renders show the same frame. Only Belle’s fringe shadow is darker on the right.

![Side-by-side renders with stronger shadows under Belle’s bangs on the right and unchanged lighting on Wise](images/fringe.jpg)

> **Belle (铃) and Wise (哲) require manual material adjustments.** Their game assets include many accessories. After scanning, review the red slots at the top of **材质映射** (material mapping). Pick the matching JSON file or click **保留原材质** to keep the original material. The duet above shows the result after adjustment.

<details>
<summary>Demo credits</summary>

- Solo · 小挽昼《妄想天使》 — model by miHoYo / 杏子酱Kyouko, motion by miHoYo / 岚贝贝.
- Duet · 铃与哲《娃娃脸》 — models by miHoYo / 观海子, motion by 开天的月 / 祁晴luii.
- [Video walkthrough](https://www.bilibili.com/video/BV1sdC2zYEFf/) — music by 三Z-STUDIO / HOYO-MiX (《60%的日常》), Fairy voice synthesized with GPT-SoVITS.

</details>

## Your first render

1. Use the official **Blender 5.3** build. Install and enable [MMD Tools](https://github.com/MMD-Blender/blender_mmd_tools). Uninstall any previous version of this add-on and restart Blender before upgrading.
2. Under **Assets** on the [latest release](https://github.com/Teyvat0/zzz-toon-plugin/releases/latest), download `zzz_mmd_toon_*.zip` (do not download `Source code` and keep it zipped). In **Edit → Preferences → Add-ons → Install from Disk**, select the ZIP and enable **仿ZZZ渲染 · MMD**.
3. Import a PMX with MMD Tools (scale `0.08`, enable **Physics** if you plan to animate hair/cloth). **Save the `.blend` file first.** In Object Mode, select the MMD root or armature, press `N` in the 3D Viewport, and open **仿ZZZ渲染**.
4. Choose a mode under **1 角色资源设置** using the table below, click **2 扫描材质**, and review any red slots at the top of **材质映射**.
5. Click **3 一键配置并渲染**. Your configured project, preview image, report, and recovery backups are saved in **仿ZZZ渲染输出** next to the original `.blend`.

| What you have | Mode | Setup |
|---|---|---|
| Matching game assets for the character and outfit | Game assets (default) | Select the directory containing both `Materials` and `Textures` (or click **查找资源子目录** from a parent folder). |
| A PMX and its built-in textures only | PMX only | Enable **纯 PMX 免资源（无需 JSON / 贴图目录）**. Automatically styles nine material types and smooth face shading; also works on general MMD models. |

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

## What's new in v0.9.6

- **Sharper looks & instant grading**: Resolution-adaptive screen-space rim with adjustable width (**屏幕边缘光宽度（全场）**), optional lens chromatic dispersion (**镜头色散**, off by default at `0.0`, recommended `0.12–0.20`), and the new **绝区零实机** one-click grading preset.
- **Faster rendering & smoother viewport playback**: Lightweight non-raytraced defaults, GPU compositing, and the default-on **眼透层自动提速** toggle (auto-excludes external scenes and physics and caps eye-layer sampling for faster renders with unchanged visual quality); setting eye/brow transparency to zero (or clicking **关闭**) automatically puts the eye render layer to sleep; **播放时快速预览** now also skips viewport fringe rasterization and outline welding during playback, paired with a **视口仅快速发影（F12 光栅）** toggle (final `F12` renders stay full quality).
- **15° scrolling dynamic stage & complete dance workflow**: Added the **绝区零动态斜纹** dynamic scrolling stage (keeps proportions in `9:16` / `1:1` and preserves bloom), one-click **备份并合并 NLA 为标准 Action**, special dance bone warnings, and built-in **清理物理 / 极速构建 / 烘焙缓存 / 清缓存** physics controls.

## Animate two or three dancers

1. **Add partners.** Import another PMX directly into the configured scene, position it, select its MMD root, scan materials, and click **3 配置并加入当前场景**. You can mix modes or import a second copy of the same model.
2. **Tune each character.** Click a character name under **同场角色** to adjust their eye-through opacity, fringe shadows, facial light, outline scale, or A/B look snapshots independently. In Rendered view, turn on **视口实时合成预览** to preview LUT, bloom, rim light, and lens dispersion live; press `F12` to verify final two-layer eye transparency.
3. **Import motion & convert to 60 fps.** Load each dancer's VMD and optional camera VMD (uncheck `Use NLA`; if NLA strips are present, click **备份并合并 NLA 为标准 Action** in **MMD 舞蹈 60fps**). Run **一键 30 → 60fps 倍帧** (with 1-frame hard-cut protection) before building physics, and restore to 30 fps anytime.
4. **Build & bake physics.** Use the panel's **清理物理 → 极速构建 → 烘焙缓存 / 清缓存** loop (choose **0.8流畅** for heavy 400+ rigid-body models; enable **刚体防穿透地板（可选）** to stop floor clipping). Use **PNG 序列帧** instead of MP4 whenever exporting with a transparent background.

Tested with two and three characters. Cross-character cloth collisions and merging two configured projects are unsupported. See the [Chinese quick guide](快速开始.md) for a step-by-step reference.

## Troubleshooting

- **Dark patches or extra shells** — Uncheck the affected `+` overlay in **材质映射**; for regular slots, pick the right JSON or click **保留原材质**.
- **Missing backfaces on hair or skirts** — Set **背面剔除** to **关** for that slot in **材质映射**.
- **Slow viewport playback or heavy physics** — Enable **播放时快速预览** and **视口仅快速发影（F12 光栅）**; switch physics scale to **0.8流畅**.
- **Older Goo Engine builds** — [v0.6.0](https://github.com/Teyvat0/zzz-toon-plugin/releases/tag/v0.6.0) was the last release for Goo Engine 4.4.
- **Update checks** — You can disable automatic update checks in the add-on preferences.

## License & acknowledgments

This unofficial fan project is unaffiliated with miHoYo. Supply your own authorized models and assets. The add-on does not distribute character models, game textures, or extracted game data. All characters and demo assets belong to their respective rights holders.

The add-on code is licensed under [GPL-3.0-or-later](../LICENSE). The bundled toon shader node groups are available under [CC BY 4.0](https://github.com/Teyvat0/zzz-toon-shader) ([standalone shader repository](https://github.com/Teyvat0/zzz-toon-shader)).

The 3D face shading approach for PMX-only mode draws inspiration from [Timeless0720/Anime-Face-SDF-Baker](https://github.com/Timeless0720/Anime-Face-SDF-Baker) (GPL-3.0-or-later).

The author defines the requirements, directs development, and reviews the results. [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and Antigravity (Gemini) assisted with code, tests, and documentation.
