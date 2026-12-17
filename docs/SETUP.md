# 服务配置与运行选项

[快速开始](../README.md#快速开始) · [命令行入口](../src/desktop_agent/cli_app.py) · [评测复现](EVALUATION.md)

## 模型服务

主模型读取截图并选择操作。定位模型根据截图和目标描述返回一个整数坐标对 `(x, y)`。两种角色可以共用同一服务，也可以使用不同的服务和密钥。

| 配置项 | 主模型 | 定位模型 |
| --- | --- | --- |
| 服务类型 | `--provider` | `--ground_provider` |
| 模型名 | `--model` | `--ground_model` |
| 自定义 API 地址 | `--model_url` | `--ground_url` |
| 单独指定密钥 | `--model_api_key` | `--ground_api_key` |

### 共用 OpenAI 兼容服务

[首页示例](../README.md#快速开始)使用一个支持图像输入的 Chat Completions 服务。两个角色都选择 `openai`，均使用同一 API 地址和 `OPENAI_API_KEY`。服务地址填写提供方给出的 API 基础路径，模型名称填写服务实际提供的 ID。

### 分别配置模型

主模型还可使用 `anthropic`、`qwen` 或 `vllm` 等适配器。可用模型取决于服务的图像输入和输出能力。以下示例分别使用 Anthropic 主模型和 OpenAI 兼容的定位服务。

```powershell
$env:ANTHROPIC_API_KEY = '<YOUR_ANTHROPIC_API_KEY>'
$env:UI_TARS_ENDPOINT_URL = '<YOUR_GROUNDING_BASE_URL>'
$env:UI_TARS_API_KEY = '<YOUR_GROUNDING_API_KEY>'
$models = @(
    '--provider', 'anthropic', '--model', '<VISION_MODEL_ID>',
    '--ground_provider', 'openai', '--ground_model', '<GROUNDING_MODEL_ID>'
)
uv run --locked desktop-agent @models --check-config
```

`UI_TARS_ENDPOINT_URL` 和 `UI_TARS_API_KEY` 是定位服务的环境变量名。需要独立密钥时同时设置这两项，避免定位服务回退到 `OPENAI_API_KEY`。Qwen 适配器使用 `QWEN_ENDPOINT_URL` 和 `QWEN_API_KEY`。程序读取当前进程的环境变量，不自动加载 [.env.example](../.env.example)。

用 `--grounding_width` 和 `--grounding_height` 指定定位模型返回坐标所用的尺度。例如，模型将两个轴都归一化到 0–1000 时，传入 `--grounding_width 1000 --grounding_height 1000`。可选文字选区功能依赖 Tesseract。

`--check-config` 仅打印本地参数，不请求模型服务。使用 `uv run --locked desktop-agent --help` 查看所有参数。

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
