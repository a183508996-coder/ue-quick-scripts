# 仓库维护约定

- 这是 UE 编辑器工具，不是运行时游戏脚本。实际 UE API 操作在 Slate 回调中执行。
- 修改 `src/`，运行 `python scripts/build.py` 生成 `dist/UE材质工具箱.py`。不要只改 dist。
- 新增功能先读 `docs/ADDING_FEATURES.md`。新增业务模块、HTML、tools.json 登记项，保持既有功能隔离。
- 保持单文件交付、本机界面、无第三方 Python 包的使用方式，除非用户明确改变要求。
- 用户明确取消自制插件，接受调用引擎自带 Geometry Script 的单文件 Python 方案。不要依赖 UEQuickPivot 自制模块，也不要把 `pivot_offset` 冒充真实网格枢轴；不能宣称 Geometry Script 等同于启动截图中的编辑枢轴点按钮。
- 使用 `python scripts/build.py --check` 和 `python -m unittest discover -s tests -v` 验证。
- 改动 UE 材质逻辑时，增加有意义的回归验证；新增引擎 API 调用需在对应 UE 版本验证。
- UE 原生测试使用独立临时资产，记录并只清理本次创建的资产；不保存或覆盖用户正式资产。
- 不按材质槽序号强行配对，除非用户明确要求这种模式。保留数字编号校验、歧义提示和失败恢复。
- 区分材质引用撤销、资产保存和参数保存。不要宣称写入磁盘的内容都能用一次撤销恢复。
- 不能确定的贴图通道或槽位关系保留并说明，不为提高成功数静默猜测。
- 发布前更新 CHANGELOG 和相关文档，检查仓库中没有凭据、用户项目资产、私有本机路径或测试日志。
