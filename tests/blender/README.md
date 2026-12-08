# Blender 端测试

这里有两套东西，**不要混着用**：

## 1. 5.3 端到端（当前主线）

| 脚本 | 作用 |
|---|---|
| `blender_53_e2e.py` | 导入 PMX → 配置 → 真渲染 → 校验报告 / AOV / 合成器 / Core 端口 / AO 节点，共 21 项断言 |
| `render_version_closeup.py` | 同一角色同一机位出特写，`ZZZ_PLUGIN_ROOT` 指向任意版本源码树，用于跨版本对比 |

跑法见仓库根目录 README 的「开发与测试」。需要 Blender 5.3、MMD Tools，以及 `tests/fixtures.json`。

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
