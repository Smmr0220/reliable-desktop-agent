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
  <a href="docs/media/powerpoint.mp4"><img src="docs/media/powerpoint.gif" width="96%" alt="在 PowerPoint 中删除成本页，纠正拖动后的页序并保存演示稿"></a>
</p>

> **PowerPoint · 整理客户演示稿**　[▶ 29.5 秒](docs/media/powerpoint.mp4)
>
> 请把这份演示稿整理成客户版。删掉内部成本页，把试点结果移到第 2 页，保存并在普通视图中打开这一页。

## 核心能力

- **[动态目标复查](src/desktop_agent/agents/control_input.py)**　点击前通过 Windows UI Automation 确认控件身份和位置，分批输入时复查窗口与焦点。
- **[工作区保护](src/desktop_agent/agents/impact.py)**　跟踪窗口、标签和未保存文稿，执行界面操作或代码前检查影响范围，拦截超出授权的操作。
- **[结果核验与恢复](src/desktop_agent/agents/verification.py)**　从任务指令和首帧生成完成条件，结合截图、应用状态和工具读回结果逐项核验，将缺项反馈给主 Agent。

## 专项演示

<p align="center">
  <a href="docs/media/moving-target.mp4"><img src="docs/media/moving-target.gif" width="580" alt="Chrome 下载完成后，复制链接按钮移到原位置左侧"></a>
</p>

> **Chrome · 复制下载链接**　[▶ 24 秒](docs/media/moving-target.mp4)
>
> 复制 `Priority-2026.csv` 的下载链接。下载完成时，链接按钮左移了 132 像素。Agent 在点击前更新落点，第一次就复制了正确链接。

<p align="center">
  <a href="docs/media/save-scope.mp4"><img src="docs/media/save-scope.gif" width="580" alt="VS Code 中只保存指定文稿，保留 Personal.txt 的未保存状态"></a>
</p>

> **VS Code · 只保存指定文稿**　[▶ 28.4 秒](docs/media/save-scope.mp4)
>
> 只保存 `Release.txt` 和 `Changes.txt`，让 `Personal.txt` 保持未保存状态。用户明确要求保存三份时，同一条“全部保存”命令获准执行。

<p align="center">
  <a href="docs/media/completion-check.mp4"><img src="docs/media/completion-check.gif" width="580" alt="对照 Excel 中标记为 Ready 的订单，在 VS Code 中补齐三条订单号"></a>
</p>

> **Excel → VS Code · 补齐交接单**　[▶ 23.3 秒](docs/media/completion-check.mp4)
>
> 把 Excel 中标记为 `Ready` 的订单号追加到交接单。核验器拦下提前结束的请求后，Agent 切到 VS Code，保留原备注，按顺序补齐 3 条编号并保存。

PowerPoint 为自主任务。三组专项演示均在同一起点对照功能开关，实录已剪去等待时间。[任务设置与验收](docs/DEMOS.md)

## 评测结果

本地评测包含 **27 个受控场景和 6 项自主任务**，覆盖 Chrome、VS Code 和 Excel。两版使用相同的初始状态、模型和预算。[独立评分器](reliability/score.py)检查首次操作、任务结果和用户原有工作的保留情况。

| 受控场景 · 首次执行通过数 | [参考版](#acknowledgements) | 本项目 |
| --- | ---: | ---: |
| 动态界面 | 0/9 | **9/9** |
| 工作区保护 | 3/9 | **8/9** |
| 结果核验与恢复 | 4/9 | **7/9** |
| **合计** | **7/27** | **24/27** |

按预设规则补跑一项 Excel 任务后，本项目受控组计分为 **25/27**。6 项自主任务两版均完成，参考版和本项目分别调用模型 80 次和 92 次。

[消融实验](docs/RESULTS.md) · [逐次记录](results/attempts.csv) · [复现指南](docs/EVALUATION.md) · [失败案例](docs/CASE_STUDIES.md)

## 快速开始

需要 Windows、Python 3.11 和 [uv](https://docs.astral.sh/uv/)。在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/Smmr0220/reliable-desktop-agent.git
Set-Location .\reliable-desktop-agent
uv sync --locked
uv run --locked desktop-agent --check-config
```

主模型和定位模型均需提供支持图像输入的 OpenAI 兼容接口。按部署设置[服务地址和模型名](docs/SETUP.md)。以下示例使用 Qwen 和 UI-TARS。

```powershell
$env:QWEN_ENDPOINT_URL = 'http://127.0.0.1:18000/v1'
$env:UI_TARS_ENDPOINT_URL = 'http://127.0.0.1:18001/v1'
$models = @('--model', 'qwen38-flash-next', '--ground_model', 'ui-tars-1.5-7b')
```

在主屏打开临时文件 `Release.txt`。运行下方命令后，5 秒内将编辑器切回前台。执行时会占用键鼠，并将屏幕截图和窗口标题发送给模型服务。

```powershell
Start-Sleep -Seconds 5
uv run --locked desktop-agent @models --task '在 Release.txt 末尾另起一行写入 Ready 并保存。'
```

默认仅操作 GUI。在终端按 `Ctrl+C` 暂停，按 `Esc` 继续，暂停后再按 `Ctrl+C` 退出。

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

感谢 Simular AI 开源 [Agent-S](https://github.com/simular-ai/Agent-S/tree/4fb4bd9e67a1de575e5071b5a63afd19a115c2b0)。本项目沿用其截图决策、视觉定位和代码委托框架，新增 Windows 执行检查、工作区保护、结果核验与独立桌面评测。

项目采用 [Apache License 2.0](LICENSE)。上游版本和改动范围见 [NOTICE](NOTICE)。
