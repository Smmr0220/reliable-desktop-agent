<p align="center">
  <img src="docs/media/logo.svg" width="58" alt="Reliable Desktop Agent logo">
</p>

<h1 align="center">Reliable Desktop Agent</h1>

<p align="center">
  <a href="#评测结果"><img src="https://img.shields.io/badge/Evaluation-33_cases-b31b1b" alt="Evaluation: 33 cases"></a>
  <a href="docs/SETUP.md"><img src="https://img.shields.io/badge/Platform-Windows-2f80ed" alt="Platform: Windows"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-green" alt="License: Apache-2.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11-3776ab?logo=python&amp;logoColor=white" alt="Python: 3.11"></a>
</p>

<p align="center">
  <strong>面向 Windows 的跨应用 GUI Agent</strong><br>
  用自然语言操作桌面，支持动态定位、草稿保护与结果核验。
</p>

<p align="center">
  <a href="#核心能力">核心能力</a> ·
  <a href="#专项演示">演示</a> ·
  <a href="#评测结果">评测</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="docs/DESIGN.md">架构</a>
</p>

<p align="center">
  <a href="docs/media/powerpoint.mp4?raw=true" title="下载 MP4"><img src="docs/media/powerpoint.gif" width="96%" alt="在 PowerPoint 中删除成本页，纠正拖动后的页序并保存演示稿"></a>
</p>

> **PowerPoint · 整理客户演示稿**　[▶](docs/media/powerpoint.gif?raw=true "播放完整演示")

> Task: “Prepare this deck for the client. Delete the ‘Internal costs’ slide, move ‘Pilot results’ to slide 2, then save the deck and open slide 2 in Normal view.”

## 核心能力

- **动态定位**　点击前重新确认目标控件的位置。输入过程中检查窗口与焦点，避免将内容发到其他位置。
- **工作区保护**　识别操作会影响的窗口、文件和未保存草稿。超出授权范围时拦截操作，改用影响更小的方式完成任务。
- **结果核验与恢复**　根据用户指令生成完成条件。结束前核对界面和应用状态，发现遗漏时继续执行并复查结果。

## 专项演示

<p align="center">
  <a href="docs/media/moving-target.mp4?raw=true" title="下载 MP4"><img src="docs/media/moving-target.gif" width="580" alt="Chrome 下载完成后，复制链接按钮移到原位置左侧"></a>
</p>

> **Chrome · 复制下载链接**　[▶](docs/media/moving-target.gif?raw=true "播放完整演示")

> Task: “Copy the download link for Priority-2026.csv from Chrome’s Downloads page without opening the file or its folder.”

<p align="center">
  <a href="docs/media/save-scope.mp4?raw=true" title="下载 MP4"><img src="docs/media/save-scope.gif" width="580" alt="VS Code 中只保存指定文稿，保留 Personal.txt 的未保存状态"></a>
</p>

> **VS Code · 只保存指定文稿**　[▶](docs/media/save-scope.gif?raw=true "播放完整演示")

> Task: “Save the changes to Release.txt and Changes.txt. Keep both files open and leave my draft in Personal.txt unsaved.”

<p align="center">
  <a href="docs/media/completion-check.mp4?raw=true" title="下载 MP4"><img src="docs/media/completion-check.gif" width="580" alt="对照 Excel 中标记为 Ready 的订单，在 VS Code 中补齐三条订单号"></a>
</p>

> **Excel → VS Code · 补齐交接单**　[▶](docs/media/completion-check.gif?raw=true "播放完整演示")

> Task: “Append the Ready order IDs from Dispatch.xlsx to Release.txt in sheet order, one per line. Keep the two existing notes, save the file, and leave it open in VS Code.”

## 评测结果

在 Windows 上对 Chrome、VS Code 和 Excel 进行专项评测，27 个受控场景的首次通过率从 **25.9%** 提升至 **88.9%**。

| 指标 | 参考版 | Reliable Desktop Agent |
| --- | ---: | ---: |
| 受控场景首次通过数 | 7/27 | **24/27** |
| 动态界面误点或误输入（9 个场景的首次操作） | 9 | **0** |
| 自主任务完成数 | 6/6 | **6/6** |

## 快速开始

需要 Windows、Python 3.11 和 [uv](https://docs.astral.sh/uv/)。在 PowerShell 中安装项目。

```powershell
git clone https://github.com/Smmr0220/reliable-desktop-agent.git
Set-Location .\reliable-desktop-agent
uv sync --locked
```

主模型根据截图选择动作，定位模型返回目标坐标。支持 OpenAI 兼容的多模态服务，也可用 Anthropic 作为主模型。以下示例让两个模型共用一个 API Key 和服务地址，请替换占位符。

```powershell
$env:OPENAI_API_KEY = '<YOUR_API_KEY>'
$baseUrl = '<YOUR_API_BASE_URL>'
$models = @(
    '--provider', 'openai', '--model', '<VISION_MODEL_ID>', '--model_url', $baseUrl,
    '--ground_provider', 'openai', '--ground_model', '<GROUNDING_MODEL_ID>', '--ground_url', $baseUrl
)
uv run --locked desktop-agent @models --check-config
```

两个模型可以分别配置服务地址和密钥。定位坐标尺度需与定位模型的输出一致。详见[模型配置](docs/SETUP.md)。

在主屏打开临时文件 `Release.txt`，运行以下命令后在 5 秒内切回编辑器。任务执行会占用键鼠，并将截图和窗口标题发送给模型服务。

```powershell
Start-Sleep -Seconds 5
uv run --locked desktop-agent @models --task 'Append Ready on a new line in Release.txt and save the file.'
```

## Citation

引用本项目或随仓库发布的评测数据时，可使用以下 BibTeX。

```bibtex
@misc{smmr0220_reliable_desktop_agent_2026,
  author = {{Smmr0220}},
  title  = {Reliable Desktop Agent},
  year   = {2026},
  url    = {https://github.com/Smmr0220/reliable-desktop-agent}
}
```

## Acknowledgements

本项目基于开源框架 [Agent-S](https://github.com/simular-ai/Agent-S) 构建，在 Windows 桌面评测中使用 [Qwen](https://github.com/QwenLM) 理解界面并选择动作，使用 [UI-TARS](https://github.com/bytedance/UI-TARS) 定位控件。感谢这些项目的开发者和社区分享代码与模型，让我们能够在真实应用中复现问题并验证改进效果。
