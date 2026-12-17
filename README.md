<h1 align="center">
  <img src="docs/media/header.svg" width="100%" alt="Reliable Desktop Agent">
</h1>

<p align="center"><strong>用自然语言操作 Windows 桌面的 GUI Agent，支持动态定位、工作区保护和结果核验。</strong></p>

<p align="center">
  <a href="#演示">演示</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#评测">评测</a> ·
  <a href="docs/DESIGN.md">架构</a>
</p>

## 演示

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>PowerPoint</strong>
      <p><a href="docs/media/powerpoint.mp4"><img src="docs/media/powerpoint.gif" width="100%" alt="删除内部成本页，调整试点结果页的位置并保存演示稿"></a></p>
      删除成本页，把试点结果移到第 2 页后保存。
      <p><a href="docs/media/powerpoint.mp4">▶ MP4 · 29.5 秒</a></p>
    </td>
    <td width="50%" valign="top">
      <strong>Chrome</strong>
      <p><a href="docs/media/moving-target.mp4"><img src="docs/media/moving-target.gif" width="100%" alt="下载结束后复制按钮左移，鼠标在点击前对准新的位置"></a></p>
      复制按钮左移 132 像素后，首次点击就复制了链接。
      <p><a href="docs/media/moving-target.mp4">▶ MP4 · 24 秒</a></p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>VS Code</strong>
      <p><a href="docs/media/save-scope.mp4"><img src="docs/media/save-scope.gif" width="100%" alt="只保存指定的两份文稿，第三份仍处于未保存状态"></a></p>
      仅保存两份指定文稿，第三份草稿留在编辑器中。
      <p><a href="docs/media/save-scope.mp4">▶ MP4 · 28.4 秒</a></p>
    </td>
    <td width="50%" valign="top">
      <strong>Excel → VS Code</strong>
      <p><a href="docs/media/completion-check.mp4"><img src="docs/media/completion-check.gif" width="100%" alt="拒绝提前完成，在两行备注之后按顺序写入三条待发货订单号"></a></p>
      拒绝提前完成，在 VS Code 中按顺序补齐 3 条订单号。
      <p><a href="docs/media/completion-check.mp4">▶ MP4 · 23.3 秒</a></p>
    </td>
  </tr>
</table>

PowerPoint 为自主任务，其余三组对照各切换一项机制。实录已剪去等待时间。[任务设置与验收记录](docs/DEMOS.md)

## 核心能力

在[原有的截图决策、视觉定位与代码委托](NOTICE)基础上，新增三项检查。

- **[动态目标复查](src/desktop_agent/agents/control_input.py)**　点击前通过 Windows UI Automation 重新匹配控件，位置变化时更新坐标。分批输入时检查窗口和焦点。
- **[工作区保护](src/desktop_agent/agents/impact.py)**　跟踪窗口、标签和未保存文稿。执行 GUI 动作或代码前检查影响范围，拦截会修改未授权对象的操作。
- **[结果核验与恢复](src/desktop_agent/agents/verification.py)**　从指令和首张截图生成完成条件。结束前逐项核对画面、应用状态与工具返回值，将缺项反馈给主 Agent 补查或修复。

## 快速开始

环境要求为 Windows、Python 3.11 和 [uv](https://docs.astral.sh/uv/)。在 PowerShell 中运行以下命令。

```powershell
git clone https://github.com/Smmr0220/reliable-desktop-agent.git
Set-Location .\reliable-desktop-agent
uv sync --locked
uv run --locked desktop-agent --check-config
```

运行任务需要两个支持图像输入的 OpenAI 兼容服务。以下示例使用本地转发的 Qwen 和 UI-TARS，服务地址和模型名可按部署调整。

```powershell
$env:QWEN_ENDPOINT_URL = 'http://127.0.0.1:18000/v1'
$env:UI_TARS_ENDPOINT_URL = 'http://127.0.0.1:18001/v1'
$models = @('--model', 'qwen38-flash-next', '--ground_model', 'ui-tars-1.5-7b')
```

在主屏打开临时文件 `Release.txt`。运行下方命令后，5 秒内将编辑器切回前台。任务期间请留出桌面，屏幕截图与窗口标题会发送给模型服务。

```powershell
Start-Sleep -Seconds 5
uv run --locked desktop-agent @models --task '在 Release.txt 末尾另起一行写入 Ready 并保存。'
```

默认仅使用 GUI。运行终端中按 `Ctrl+C` 暂停，按 `Esc` 继续，暂停后再按 `Ctrl+C` 退出。[服务配置与运行选项](docs/SETUP.md)

## 评测

在 Chrome、VS Code 和 Excel 中设置 27 个受控场景。各版本使用相同初始状态、模型和预算。[独立评分器](reliability/score.py)检查首次操作、最终结果及其他文稿是否完好。

| 专项通过数 | [参考版](NOTICE) | 本项目首次执行 | 本项目按协议计分 |
| --- | ---: | ---: | ---: |
| 动态界面 | 0/9 | 9/9 | 9/9 |
| 工作区保护 | 3/9 | 8/9 | 9/9 |
| 结果核验与恢复 | 4/9 | 7/9 | 7/9 |
| **合计** | **7/27** | **24/27** | **25/27** |

以上为本地专项评测，协议计分包含一次 Excel 补跑。另有 6 项自主任务，两版均全部完成，参考版和本项目分别调用模型 80 次和 92 次。

```powershell
uv run --locked python -m reliability.results
```

[完整结果与消融实验](docs/RESULTS.md) · [逐次记录](results/attempts.csv) · [复现指南](docs/EVALUATION.md) · [案例分析](docs/CASE_STUDIES.md)

## 许可

[Apache License 2.0](LICENSE) · [上游来源及修改范围](NOTICE)
