# Blender 端测试

这里有两套东西，**不要混着用**：

## 1. 5.3 端到端（当前主线）

| 脚本 | 作用 |
|---|---|
| `blender_53_e2e.py` | 导入 PMX → 配置 → 真渲染 → 校验报告 / AOV / 合成器 / Core 端口 / AO 节点，共 23 项断言。未解析槽按 `--max-unresolved N` 显式预算判定（默认 0），并要求每个未解析槽都带诊断 |
| `render_version_closeup.py` | 同一角色同一机位出特写，`ZZZ_PLUGIN_ROOT` 指向任意版本源码树，用于跨版本对比 |
| `blender_53_rescan.py` | 用含“镜片”的月城柳样本测试两次重扫、常量 Alpha 0.30、保存重开与重复配置。参数为 `-- yanagi GAME_JSON` 或 `-- yanagi PMX_STYLIZED` |
| `blender_53_mapping_tools.py` | Blender 内验证星见雅材质定位、切换高亮、按槽 UV 采样、外观目录选择和场景数据计数；并断言高亮重绘复用 GPU 批次（打印冷/热刷新耗时） |
| `blender_53_preview.py` | 对已配置的测试工程验证眼透视口属性、播放时跳过皮肤细分、停止后恢复、重复配置幂等（不叠加眼区节点/节点组）及渲染守卫。参数为 `-- <已配置工程.blend>` |
| `blender_53_plugin_lifecycle.py` | 插件注册 → 载入文件 → 注销 → 再注册：载入后处理器仍在、槽高亮被清空、`unregister()` 不抛异常。不需要模型、资源与 MMD Tools |

跑法见仓库根目录 README 的「开发与测试」。需要 Blender 5.3、MMD Tools，以及 `tests/fixtures.json`。输出统一写到 `test_outputs/`（已 gitignore）；不再使用系统临时目录，因为受限机器上 `TEMP` 可能不可写且 `mkdtemp` 目录不允许再建子目录。

从 `tests/fixtures.example.json` 复制本机配置，每个键对应一个 PMX 文件和一套外观的资源目录。可用 `ZZZ_FIXTURES` 指定其他清单。单测从清单向上查找 `ZZZ-Characters`，也可用 `ZZZ_ASSETS_DIR` 指定。双仓测试自动查找相邻的 `zzz-toon-shader` 或项目的 `8_新着色器/zzz-toon-shader`，环境变量 `ZZZ_SHADER_REPO` 优先。特写脚本设置 `ZZZ_PMX_ONLY=1` 可以单独验证免资源路径。

## 2. Goo Engine 4.4.3 时代套件（历史，保留仅作复现）

下面这些脚本开头都会检查 `bpy.app.version[:2] == (4, 4)` 且版本串包含 `Goo`；在 Blender 5.3 上会**直接失败**，这是设计如此，不是坏了：

- `blender_universal.py`
- `blender_zip_install.py`
- `blender_motion_physics.py`
- `blender_authored_guards.py` / `blender_authored_workflow.py` / `blender_guard_mutations.py`
- `blender_material_morph.py` / `blender_native_split_synthetic.py` / `blender_normal_guards.py`
- `blender_retained_images.py` / `blender_save_safety.py` / `blender_shader_policy.py` / `blender_stage_and_60fps.py`

要跑它们需要：

- Goo Engine 4.4.3（本机 `C:/MMD/blender/goo-engine-experimental-4_4`）
- MMD Tools 4.4（`%APPDATA%/Blender Foundation/Blender/4.4/extensions/user_default`）

用途：复现 v0.6 / v0.7 的 Goo 行为。插件从 v0.8 起要求 Blender ≥ 5.3，Goo 后端冻结在 v0.7，所以这些脚本不再维护、也不再代表当前行为。

## 0.8.39 验收工具

用 render_version_closeup.py 读取 ZZZ_CAMERA_JSON 锁定相机矩阵和焦距，使用 ZZZ_RENDER_SIZE 指定方形输出大小。新版本可用 ZZZ_COMPARE_BASELINE 指向同分辨率基线，输出像素对照图、自动局部裁切和 JSON 指标。设置 ZZZ_HAIR_MODE 或 ZZZ_FRINGE_MODE 可单独改变头发高光或刘海发影。设置 ZZZ_WARM_RENDER=1 会额外渲染一次同帧并记录热渲染耗时。
