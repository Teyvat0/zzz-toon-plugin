# 构建与测试

[返回中文主页](../../README.md) · [English](../../docs/README.en.md) · [技术约定](../../docs/CONTRACT.md)

以下命令都从仓库根目录运行。主线使用官方 **Blender 5.3**。如果只改了文档或 Python 逻辑，先运行打包预检和单元测试，改动渲染流程时再选对应的 Blender 脚本。

## 打包与单元测试

```bash
python build_release.py --check
python -m compileall -q zzz_mmd_toon tests build_release.py release.py
python -m unittest discover -s tests/unit -p "test_*.py"
```

这三步对应 [GitHub Actions](../../.github/workflows/unit-tests.yml) 的检查。要生成安装包，再运行 `python build_release.py`。部分依赖本机素材的测试会根据环境跳过。

## 在 Blender 5.3 里运行

确保命令中的 `blender` 指向官方 5.3 可执行文件。下面的注册和注销测试无需模型、游戏资源或 MMD Tools。

```bash
blender -b --factory-startup --python-exit-code 1 --python tests/blender/blender_53_plugin_lifecycle.py
```

### 使用真实模型

1. 安装 MMD Tools。若自动检测失败，把 `ZZZ_MMD_TOOLS_PARENT` 指向**包含** `mmd_tools` 目录的上级文件夹。
2. 把 [fixtures.example.json](../fixtures.example.json) 复制到本机的 `tests/fixtures.json`。每个键对应一个 PMX 路径和一个外观资源目录。下面的命令使用 `astra`。本地清单已被 Git 忽略。
3. 可用 `ZZZ_FIXTURES` 指定另一份清单。单测从清单向上查找 `ZZZ-Characters`，也可用 `ZZZ_ASSETS_DIR` 指定。双仓测试优先使用 `ZZZ_SHADER_REPO`，也会查找相邻的 `zzz-toon-shader` 或项目的 `8_新着色器/zzz-toon-shader`。

```bash
blender -b --factory-startup --python-exit-code 1 --python tests/blender/blender_53_e2e.py -- astra --res 480 --samples 8
```

### 复现双人动作与材质回归

下表给出脚本名称和需要追加在脚本路径后的参数。把尖括号中的内容换成本地路径。两个脚本会自行创建输出目录，请分别指定**尚不存在**的目录，例如 `test_outputs/duet-01` 和 `test_outputs/audit-01`。

| 脚本 | 参数 | 检查内容 |
|---|---|---|
| `blender_53_090_motion_multi.py` | `-- <A.pmx> <B.pmx> <A.vmd> <B.vmd> <camera.vmd> <新目录>` | 两名角色各自的动作、相机同步倍帧与还原 |
| `blender_53_090_audit_regressions.py` | `-- <base.blend> <新目录>` | 从已配置的星见雅单人工程开始，检查加入角色、材质映射草稿隔离、舞台与预设 |

## Blender 5.3 脚本索引

| 脚本 | 作用 |
|---|---|
| `blender_53_e2e.py` | 导入 PMX → 配置 → 真渲染 → 校验报告 / AOV / 合成器 / Core 端口 / AO 节点。未解析槽按 `--max-unresolved N` 显式预算判定（默认 0），并要求每个未解析槽都带诊断 |
| `render_version_closeup.py` | 同一角色同一机位出特写，`ZZZ_PLUGIN_ROOT` 指向任意版本源码树，用于跨版本对比 |
| `blender_53_rescan.py` | 用含“镜片”的月城柳样本测试两次重扫、常量 Alpha 0.30、保存重开与重复配置。参数为 `-- yanagi GAME_JSON` 或 `-- yanagi PMX_STYLIZED` |
| `blender_53_mapping_tools.py` | Blender 内验证星见雅材质定位、切换高亮、按槽 UV 采样、外观目录选择和场景数据计数，并断言高亮重绘复用 GPU 批次（打印冷/热刷新耗时） |
| `blender_53_preview.py` | 对已配置的测试工程验证眼透视口属性、播放时跳过皮肤细分、停止后恢复、重复配置幂等（不叠加眼区节点/节点组）及渲染守卫。参数为 `-- <已配置工程.blend>` |
| `blender_53_plugin_lifecycle.py` | 插件注册 → 载入文件 → 注销 → 再注册，载入后处理器仍在、槽高亮被清空、`unregister()` 不抛异常。不需要模型、资源与 MMD Tools |
| `blender_53_090_maintenance.py` | v0.9 维护回归覆盖 D01–D05、D08–D12、D14（60fps 批次/NLA/备用相机、预览尺寸与 EXR32 恢复、坏发影 JSON 回退、共享舞台与非活动场景灯光路由） |
| `blender_53_090_native.py` | W0/D06/D07/D13，双根独立导入含原生材质 Morph 保存重开、注入回退写盘失败不触发删目录、切人不串草稿、跨场景镀铬色相隔离 |
| `blender_53_090_occlusion.py` | W0/W4 眼透交叉遮挡原型验证自身刘海透出而他人头发、手、他人眼睛与前景道具零泄漏 |
| `blender_53_090_migrate.py` | T01 旧档迁移验证 `0.8.29` / `0.8.39` / `0.8.40` 原文件哈希不变、另存副本升级、两次重开与根改名解析 |
| `blender_53_090_members.py` | T02 三人同场，两份星见雅（`GAME_JSON`）+ 一份月城柳（`PMX_STYLIZED`）同场加入、保留共享设置、重开并合照出图 |
| `blender_53_090_same_scene_join.py` | 同场景直接导入多人，在已配置渲染场景内直接用 MMD Tools 导入第二角色，直接调用 `zzz_toon.run` 加入当前场景、验证顶层集合零残留、出图、重开与移出/恢复闭环 |
| `blender_53_090_edit.py` | T03 成员切换、独立发影/眼透/预设、三角色转头交叉渲染与移出中间成员后重开出图 |
| `blender_53_090_vmd.py` | T05/W6 三人各自导入独立 VMD 与表情关键帧，完成 48 帧交叉走位渲染与重开守卫校验 |
| `blender_53_090_physics.py` | T06/W6 三人共享刚体世界统一构建、120 帧连续求值有限性、重开与重复构建 no-op 校验 |
| `blender_53_090_studio.py` | T07/W5 多人 16:9/9:16/1:1 全身投影零越界、`ACTIVE` 取景、取消恢复 EXR32 与完整 72 帧转台 MP4 |
| `blender_53_090_failures.py` | T08 故障注入，D13 保留上限 0/1/3 与占用保护、重复原生 ID 拦截、模拟 `save_pre` 篡改写 `.INVALID_SAVE.json`、坏预设原子拒收、成员损坏阻断与 D15 严格归档不入缓存 |
| `blender_53_090_perf.py` | T09 性能与生命周期，1/2/3 人发影冷热更新与选择性失效、配置图校验、快照、渲染耗时、工作集内存及多轮移出/恢复零泄漏校验 |
| `blender_53_0840.py` | 维护版本的图像、独立场景和旧档回归 |
| `blender_53_0840_scan.py` | 用星见雅配置前的回退文件验证扫描流程 |
| `blender_53_0840_perf.py` | 用独立的 Blender 进程对比不同源码版本的性能 |

## 固定机位对比渲染

用 `render_version_closeup.py` 做跨版本对比。两次运行时保持相同的机位和分辨率。

| 环境变量 | 用途 |
|---|---|
| `ZZZ_PLUGIN_ROOT` | 指向待测版本源码根目录 |
| `ZZZ_CAMERA_JSON`、`ZZZ_RENDER_SIZE` | 锁定相机矩阵、焦距和方形图像边长 |
| `ZZZ_COMPARE_BASELINE` | 指向同分辨率基线，输出像素对照图、局部裁切和 JSON 指标 |
| `ZZZ_HAIR_MODE`、`ZZZ_FRINGE_MODE` | 单独切换头发高光或刘海发影 |
| `ZZZ_PMX_ONLY=1` | 只验证免资源路径 |
| `ZZZ_WARM_RENDER=1` | 额外渲染一次同帧并记录热渲染耗时 |

## 历史套件 · Goo Engine 4.4.3

以下脚本只用于复现早期版本的行为，需要 Goo Engine 4.4.3 和对应的 MMD Tools 4.4。它们会检查 Blender 版本和 Goo 标识，直接在官方 Blender 5.3 上运行会触发版本检查。

- `blender_universal.py`
- `blender_zip_install.py`
- `blender_motion_physics.py`
- `blender_authored_guards.py` / `blender_authored_workflow.py` / `blender_guard_mutations.py`
- `blender_material_morph.py` / `blender_native_split_synthetic.py` / `blender_normal_guards.py`
- `blender_retained_images.py` / `blender_save_safety.py` / `blender_shader_policy.py` / `blender_stage_and_60fps.py`
