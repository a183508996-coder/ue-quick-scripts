# 新增一个功能

## 1. 业务模块

新建 `src/engines/example.py`。模块需要提供入口类，初始化 `html`，并提供生成器形式的 `dispatch(action, data)`：

```python
class ExampleTool:
    def __init__(self):
        self.html = INTERFACE.encode('utf-8')

    def dispatch(self, action, data):
        if action == 'info':
            return {'ready': True}
        if action == 'run':
            yield '正在处理…'
            # 在这里调用 UE API；必要时每批 yield 一次进度。
            return {'updated': 0}
        raise RuntimeError('未知操作')
```

`INTERFACE` 由构建器注入，不要在模块顶层启动服务、打开页面或执行资产修改。不要自行开线程操作 UE。返回值必须能序列化为 JSON。`dispatch` 必须始终是生成器函数，即使只有立即返回的 info 分支，也要在函数中保留 yield 分支。

## 2. 功能界面

新建 `src/ui/example.html`，可参考已有功能的 api 函数：

- 从 `location.hash.slice(1)` 读取令牌。
- 用 `fetch('/api/'+action, ...)` 发送 POST；构建器自动补上功能 ID。
- 请求头带 `X-Tool-Token`，数据为 JSON 对象。
- 获得 job 后轮询 `/job/<id>`，同样带令牌。
- 任务失败显示 error，完成读取 result。任务互斥冲突会返回 HTTP 409。
- 用 `textContent` 等安全方法显示资产名和反馈，避免把资产文本当 HTML 执行。

## 3. 登记

在 `src/tools.json` 末尾加一项：

```json
{
  "id": "example",
  "title": "新功能",
  "description": "这个功能的用途",
  "engine": "engines/example.py",
  "interface": "ui/example.html",
  "entry_class": "ExampleTool",
  "actions": ["info", "run"]
}
```

ID 使用小写字母、数字、下划线或短横线，并以字母开头。入口类必须存在，源文件路径必须在 src 内。操作名需登记后才能调用。

## 4. 验证与交付

```sh
python scripts/build.py
python scripts/build.py --check
python -m unittest discover -s tests -v
```

补充与新逻辑有关的测试，不测试实现细节。涉及 UE API 和资产修改的改动，用独立临时资产做对应版本的实际验证。检查已有三个功能仍然可用，再更新 CHANGELOG。Python 功能交付仍是 dist 下的一个文件。用户已取消自制插件：pivot 原地真实归轴，不创建网格资产副本；须检查新 Location、世界几何和旋转/缩放保持、共享引用补偿，并跑真实网格数据、部分写入回退、GUI 与新进程重载验证。
