# 服务配置与运行选项

[快速开始](../README.md#快速开始) · [默认参数](../src/desktop_agent/runtime.py) · [命令行入口](../src/desktop_agent/cli_app.py) · [评测复现](EVALUATION.md)

## 模型服务

运行环境为 Windows 和 Python 3.11。在仓库根目录用 PowerShell 执行 `uv sync --locked`。模型权重和服务凭据需要另行准备。

| 参数 | 主决策模型 | 界面定位模型 |
| --- | --- | --- |
| 默认服务地址 | `http://127.0.0.1:18000/v1` | `http://127.0.0.1:18001/v1` |
| 服务地址变量 | `QWEN_ENDPOINT_URL` | `UI_TARS_ENDPOINT_URL` |
| 认证变量 | `QWEN_API_KEY` | `UI_TARS_API_KEY` |
| 模型参数 | `--model` | `--ground_model` |
| 默认模型名 | `qwen38-flash-next` | `ui-tars-1.5-7b` |

服务需支持图像输入。模型名与部署服务的别名一致时可省略相应参数。程序读取进程环境变量，[.env.example](../.env.example) 仅提供示例，程序不会自动加载该文件。

默认定位坐标尺度为 2408 × 1344。使用其他尺度时，按定位服务的坐标约定设置 `--grounding_width` 和 `--grounding_height`。可选文字选区功能依赖 Tesseract。

```powershell
uv run --locked desktop-agent --check-config
uv run --locked desktop-agent --help
```

`--check-config` 输出本地模型名、屏幕尺度、执行模式和预算，不向模型发送请求。`desktop-agent` 与 `python .\run_agent.py` 使用同一个入口。

## 桌面执行

- 先保存个人工作，移开敏感窗口。运行时需保持主屏解锁、键鼠可用。模型服务会接收任务上下文、截图和窗口标题。
- 默认启用 `step-review`、输入检查和影响判断。默认只操作 GUI。显式传入 `--enable_local_env` 会允许模型以当前用户的权限执行本机 Python。仅在可信的隔离环境中启用，工作区检查无法提供系统级隔离。
- 在运行终端按 `Ctrl+C` 暂停，按 `Esc` 继续，暂停期间再次按 `Ctrl+C` 退出。结束原因记录在 `logs/`。
- 运行[首页示例](../README.md#快速开始)后，重新打开 `Release.txt`，确认原内容仍在，最后一行为 `Ready`。

## 本地开发

```powershell
uv sync --locked --extra eval
uv run --locked --extra eval python -m unittest discover -s tests -p 'test_*.py' -q
uv run --locked --extra eval python -m reliability
```

查看题单和复算已发布成绩均不需要参考版源码或 WSL。真实桌面对照使用一次性工作区和隔离的 Ubuntu WSL，环境要求见[复现指南](EVALUATION.md)。
