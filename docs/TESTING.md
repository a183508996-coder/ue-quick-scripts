# 验证方式

普通 Python 测试不依赖 UE 或第三方包：

```sh
python scripts/build.py --check
python -m unittest discover -s tests -v
```

目前 24 项测试覆盖构建、登记扩展、实际 loopback 服务、模块状态隔离、任务调度，以及 A→B 匹配/写入/恢复。测试中的 Unreal 对象是最小替身，不替代真正的 UE 验证。

## UE 原生 smoke 测试

`tests/ue_smoke.py` 须在有测试素材的 UE 5.8 项目中运行。它需要两项环境变量：

- `UE_TEST_SOURCE_MATERIAL`：可解析出至少一张通道贴图的材质实例资产路径。
- `UE_TEST_MOTHER_MATERIAL`：本工具可识别的目标 PBR 母材质资产路径，例如有 `T_BaseColor` 等参数。

测试只读取这两个素材，复制引擎 Cube 创建独立的测试模型，生成独立测试实例；场景写回禁用材质参数保存。测试会在 finally 中清理本次创建的模型、实例及 Actor，不修改或保存原素材。

在配置好环境变量后启动 UE，通过“执行 Python 脚本”运行 `tests/ue_smoke.py`。也可由 UnrealEditor-Cmd 配合 PythonScript Commandlet 执行。结果写入仓库 `test-results/`，该目录不提交。

此测试覆盖三个引擎加载、场景材质写回、A→B 覆盖、PBR 图解析、材质实例创建和贴图回读。仍需人工在实际使用项目中检查 GUI 选择、预览显示、GPU 编译和操作体验。不要把 NullRHI 的成功解释为完整渲染验证。

## 界面回归要点

切换三个功能后，已填内容和结果应保留；A 与 B 的方向明确；场景参数保存选项默认开启；运行一个任务时，另一个任务应提示等待；没有明确对应关系的槽位不应静默覆盖。
