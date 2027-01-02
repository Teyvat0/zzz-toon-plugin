# 资产来源与合规说明（ASSET_ATTRIBUTION）

本文档透明记录 `zzz_mmd_toon/assets/` 目录下全部既有内置回退贴图清单、映射用途、体积统计与后续合规替换规划。

## 原创性声明

- 本项目（`zzz-toon-plugin` 与配套着色器库 `zzz-toon-shader`）**零复制**任何无授权竞品插件源码、节点组 `.blend` 文件或竞品私有资产；所有渲染管线、节点拓扑、排版工具、后期合成链、映射逻辑与验证框架均基于公开图形学原理与只读参考设计思路独立原创实现。
- 本项目不内嵌任何角色模型、动作文件、`.blend` 模板或完整角色贴图包；「绝区零游戏资源」模式下所需的角色目录、材质 JSON 与自有贴图均由用户本地自行提供。
- 「纯 PMX 免资源」模式与内置 3D LUT、自适应纯数学 Face SDF、工作室程序化 MatCap、`ZZZ_SCROLLING_BG` 动态背景均为纯程序化生成，不依赖下列任何内置回退 PNG 文件。

## 内置回退贴图清单（共 20 张）

统计基线：`zzz_mmd_toon/assets/` 全部文件，均为 `256×256` PNG，合计 **701,049 字节（约 684.6 KB）**。

> [!NOTE]
> 以下 20 张贴图来源于历史版本（v0.6.0 及之前）为兼容跨包公共引用而保留的回退资产，仅在「绝区零游戏资源」模式下用户本地目录缺失对应公共 `_LightTex` 或 `_MatCapTex` 时按名称/PathID 兜底读取。其原始版权归相应权利方所有，本项目**不**对其主张任何所有权或再分发许可，并已列入后续纯程序化/自绘替换计划。

### 1. 脸部 SDF 光照图（`zzz_mmd_toon/assets/face_sdf/`，4 张，共 95,957 字节）

映射入口：`zzz_mmd_toon/mapping/resources.py`（`BUILTIN_FACE_SDF_MAP` / `BUILTIN_FACE_SDF_BY_PATHID` / `match_builtin_face_sdf`）。

| 文件路径 | 分辨率 | 字节数 | 关联 PathID | 当前映射用途 |
|---|---:|---:|---|---|
| `zzz_mmd_toon/assets/face_sdf/Female_Face_Lightmap.png` | 256×256 | 25,452 | `-5674503330485877568` | `BUILTIN_FEMALE_01`：常规女角色 Face JSON 缺失 `_LightTex` 时的公共 SDF 回退 |
| `zzz_mmd_toon/assets/face_sdf/Female_Face_Lightmap_02.png` | 256×256 | 26,007 | `6820996180836908343` | `BUILTIN_FEMALE_02`：女脸 02 型 Face JSON 缺失 `_LightTex` 时的公共 SDF 回退 |
| `zzz_mmd_toon/assets/face_sdf/Female_Face_Lightmap_03.png` | 256×256 | 23,675 | `5130697274677093675` | `BUILTIN_FEMALE_03`：无腮颊高光女脸 03 型缺失 `_LightTex` 时的公共 SDF 回退 |
| `zzz_mmd_toon/assets/face_sdf/Male_Face_01_Lightmap.png` | 256×256 | 20,823 | `-308020157019319713` | `BUILTIN_MALE_01`：常规男角色 Face JSON 缺失 `_LightTex` 时的公共 SDF 回退 |

### 2. 环境球 MatCap 贴图（`zzz_mmd_toon/assets/matcap/`，16 张，共 605,092 字节）

映射入口：`zzz_mmd_toon/mapping/resources.py`（`BUILTIN_MATCAP_FILES` / `BUILTIN_MATCAP_PATHID_TO_NAME` / `match_builtin_matcap`）。

| 文件路径 | 分辨率 | 字节数 | 关联 PathID | 当前映射用途 |
|---|---:|---:|---|---|
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_007.png` | 256×256 | 28,403 | `-9139840526936460063` | 公共 MatCap 回退（目录缺失对应 `_MatCapTex` 时按名/PathID 命中） |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_008.png` | 256×256 | 35,794 | `-7678717654992888628` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_011.png` | 256×256 | 19,388 | `-568194216987135` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_015.png` | 256×256 | 24,778 | `9218523422233139444` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_017.png` | 256×256 | 19,726 | `2015017380376013716` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_019.png` | 256×256 | 77,585 | `-807226201400800218` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_021.png` | 256×256 | 22,196 | `5075943231653877846` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_025.png` | 256×256 | 22,089 | `-2401745554373494259` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_027.png` | 256×256 | 22,750 | `-75756483562472139` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_Matcap_047.png` | 256×256 | 86,924 | `6032497980576422551` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_073.png` | 256×256 | 63,922 | `-8079687462892883805` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_076.png` | 256×256 | 25,230 | `3933624682994064574` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_MatCap_091.png` | 256×256 | 62,837 | `135499068365944479` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_Matcap_092.png` | 256×256 | 36,692 | `4116637714984099291` | 公共 MatCap 回退 |
| `zzz_mmd_toon/assets/matcap/Eff_Matcap_Evelyn_WhiskeyGlass_1.png` | 256×256 | 29,682 | `-6831393057048828346` | 玻璃/高光类材质公共 MatCap 回退（待优先替换为纯程序化玻璃球反射图） |
| `zzz_mmd_toon/assets/matcap/Eff_Matcap_Socks.png` | 256×256 | 27,096 | `-7930673654048135894` | 丝袜/织物高光类公共 MatCap 回退（待优先替换为纯程序化丝绒球反射图） |

## 待替换与合规规划

1. **脸部 SDF（4 张）**：插件已具备 `face_sdf_baker.py` 自适应纯数学 512×512 Face SDF 生成能力与 `Face Normal Mix` 3D 头部椭球平滑法线兜底。后续将把 4 组常见脸型特征参数化为纯程序化 SDF 模板或自绘原创 SDF，并逐步移除仓库内预置 PNG 文件，保留用户自选本地自定义 SDF 贴图入口。
2. **环境球 MatCap（16 张）**：计划基于各编号的亮度分布、主副高光瓣角度与对比度参数，用纯 NumPy/程序化BRDF 合成原创 256×256 工作室 MatCap（或由作者自绘），重点优先替换带特定材质语义命名的 `Eff_Matcap_Evelyn_WhiskeyGlass_1.png` 与 `Eff_Matcap_Socks.png`，实现发行包内零外部预置位图贴图。
3. **验证与分发原则**：在完成上述替换前，若进行公开发布或商业分发，应先剔除 `zzz_mmd_toon/assets/` 下既有 PNG 并改为运行时纯程序化回退或由用户自行提供本地资产目录。
