# 验证方式

普通 Python 测试不依赖 UE 或第三方包：

```sh
python scripts/build.py --check
python -m unittest discover -s tests -v
```

目前 57 项测试覆盖构建、登记扩展、实际 loopback 服务、四模块状态隔离、任务调度、材质读取、枢轴顶部/底部预览/切换/递归去重/重复/选择变化/失败恢复，以及 A→B 匹配/写入/恢复。测试中的 Unreal 对象是最小替身，不替代真正的 UE 验证。开发环境可另运行 `node tests/test_pivot_ui.cjs` 检查实际页面脚本的选择、请求参数和处理中禁用状态，只需 Node 标准库，运行工具箱不需要 Node。

## UE 原生 smoke 测试

`tests/ue_smoke.py` 须在有测试素材的 UE 5.8 项目中运行。它需要两项环境变量：

- `UE_TEST_SOURCE_MATERIAL`：可解析出至少一张通道贴图的材质实例资产路径。
- `UE_TEST_MOTHER_MATERIAL`：本工具可识别的目标 PBR 母材质资产路径，例如有 `T_BaseColor` 等参数。

测试只读取这两个素材，复制引擎 Cube 创建独立的测试模型，生成独立测试实例；场景写回禁用材质参数保存。测试会在 finally 中清理本次创建的模型、实例及 Actor，不修改或保存原素材。

在配置好环境变量后启动 UE，通过“执行 Python 脚本”运行 `tests/ue_smoke.py`。也可由 UnrealEditor-Cmd 配合 PythonScript Commandlet 执行。结果写入仓库 `test-results/`，该目录不提交。

此测试覆盖四个引擎加载和既有三个材质功能。完整 FBX 流程见 tests/ue_fbx_workflow.py 与 tests/ue_fbx_reload.py。仍需人工在实际使用项目中检查 GUI 选择、预览显示、GPU 编译和操作体验。不要把 NullRHI 的成功解释为完整渲染验证。

## 枢轴原生检查

在隔离的 UE 5.7 / 5.8 工程执行 tests/ue_pivot_workflow.py，再用另一个编辑器进程执行 tests/ue_pivot_reload.py。测试创建独立命名的关卡，检查 700 个 Actor 的平移、旋转、非均匀和负缩放、非法选择、20 次重复操作、附加父级递归处理、世界与相对变换保持、网格包围盒与材质保持、保存重载。结果位于工程 Saved/PivotRegression。

Commandlet 不提供真实大纲选择，测试只注入选择边界，其余 Actor/资产/事务/关卡 API 均由 UE 执行。此测试不验证实时 GUI 的操作轴显示或人工撤销快捷键。测试工程保留此次生成的关卡便于复核，不触碰正式资产。

## 界面回归要点

切换四个功能后，已填内容和结果应保留；A 与 B 的方向明确；场景参数保存选项默认开启；运行一个任务时，另一个任务应提示等待；没有明确对应关系的槽位不应静默覆盖。底部枢轴需在选择模式检查，设置后 Location/Rotation/Scale 应保持原值。
