# UE 快捷脚本

UE 编辑器快捷工具箱。一个本机界面，通过四个选项卡切换。四个功能都使用单个 Python 文件，不需要安装自制插件；归轴使用引擎自带 Geometry Script。

| 功能 | 用途 |
| --- | --- |
| 批量换母材质 | 指定母材质，迁移可识别的六个 PBR 通道贴图，处理模型资产或场景覆盖 |
| 场景同步到资产 | 以世界大纲当前材质为准写回静态网格资产，支持参数保存和动态材质固化 |
| A → B 材质覆盖 | 将正确资产 A 的材质按槽名匹配到修改后的模型 B，支持槽位增减和错序 |
| 批量归轴与恢复 | 使用 UE 自带 Geometry Script，支持场景副本和原资产模式，顶部/底部归轴，补偿已加载实例并可恢复 |

## 在 UE 中使用

1. 下载 [dist/UE材质工具箱.py](dist/UE材质工具箱.py) 到本机。
2. UE 启用 **Python Editor Script Plugin** 和 **Editor Scripting Utilities**；使用归轴时再启用引擎自带的 **Geometry Script**，必要时重启。
3. **工具 → 执行 Python 脚本**，选择下载的文件。
4. 在打开的界面选择对应选项卡。检查处理结果后保存资产或关卡。

只需 dist 下的一个脚本，无额外 Python 包。归轴请启用 UE 自带的 Geometry Script，见[归轴与恢复](docs/GEOMETRY_PIVOT.md)。网页只连接本机 `127.0.0.1`，无需外网，UE 需保持运行。详见[操作说明](docs/使用说明.txt)。

## 源码与构建

```text
src/
  tools.json            功能登记表：标签、模块、界面、允许的操作
  runtime.py            公共本机服务、任务调度、模块加载
  engines/              四个功能的 UE 业务逻辑，分别维护
  ui/                   各功能 HTML 与自动生成选项卡的主界面
scripts/build.py        将 Python 源码打包成单脚本
dist/UE材质工具箱.py     已构建版本，直接在 UE 运行
tests/                  不需要 UE 的构建与调度测试
docs/                   使用、架构、扩展约定与审核记录
```

构建和测试需要 Python 3.11 或更新版本，使用标准库：

```sh
python scripts/build.py
python scripts/build.py --check
python -m unittest discover -s tests -v
```

在普通 Python 中运行的是构建和测试；实际材质操作须在 UE 编辑器 Python 中执行。

## 后续增加功能

新增功能按“业务模块 + 界面 + tools.json 登记项”接入。选项卡、路由和打包自动生成，各功能独立维护。详见[新增功能说明](docs/ADDING_FEATURES.md)和[架构说明](docs/ARCHITECTURE.md)。

维护时修改 `src/`，然后重建 `dist/`；不要只修改生成的单脚本。后续需求、修复和版本记录统一维护在这个仓库。

## 验证与边界

- 构建、材质匹配、材质图/FBX 参数读取、原生归轴调度与失败恢复等 Python 测试，以及界面请求测试。Geometry Script 的执行另在真实 UE 编辑器测试，不能由 Python 模拟测试代替。
- 浏览器测试覆盖三个功能流程、选项卡切换、输入和结果保留。
- UE 5.8.3 Commandlet + NullRHI 实测覆盖贴图迁移、材质实例创建、场景写回和 A→B 覆盖；不包含 GPU 显示和实时 GUI 选择验证。
- 支持已验证的 Interchange FBX Phong/Lambert、PBR MR 模板，以及普通材质的简单函数、开关和基础色乘色。禁用的默认贴图不会迁移；光泽贴图不会被误当作粗糙度图。测试使用独立资产，正式模型和材质不修改。详见[材质兼容范围](docs/MATERIAL_COMPATIBILITY.md)。

常用的“FBX 导入 → 换母材质 → 场景调整 → 写回资产 → 新模型 A→B”流程和原生验证结果见[流程验证说明](docs/FBX_WORKFLOW.md)。

原资产模式在内容浏览器选择静态网格，直接写入同一个资产，并补偿已加载关卡中的普通 StaticMeshActor；请先加载相关关卡。共享资产只烘焙一次；特殊引用整项跳过。

纯脚本归轴、首次状态恢复和引擎内置功能的启用方法见[归轴与恢复](docs/GEOMETRY_PIVOT.md)。旧版 0.2.x 操作轴偏移和 0.3.0 自制插件的测试数据不适用于 0.4.0。

完全重名且材质不同的槽位不能只靠名称可靠推断；复杂材质图、临时纹理和部分动态效果也存在限制。[审核记录](docs/REVIEW.md)列出了具体行为和后续验证要求。
