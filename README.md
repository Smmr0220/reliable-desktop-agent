<h1 align="center">Reliable Desktop Agent</h1>

<p align="center">
  面向 Windows 的 GUI Agent。点击前复查目标，保存前检查影响范围，结束前核对结果。
</p>

<p align="center">
  <a href="#三组实机对照">实机对照</a> ·
  <a href="#评测结果">评测结果</a> ·
  <a href="#执行流程">执行流程</a> ·
  <a href="#快速开始">快速开始</a>
</p>

> 把这份演示稿整理成客户版。删掉内部成本页，把试点结果移到第 2 页，保存并打开这一页。

[![PowerPoint 实录。Agent 删除成本页，发现试点结果被拖到了封面前，重新排序后保存。](docs/media/powerpoint.gif)](docs/media/powerpoint.mp4)

**[▶ PowerPoint 实录 · 29.5 秒](docs/media/powerpoint.mp4)**　第一次拖动把 *Pilot results* 放到了封面前。Agent 从新截图中发现了顺序错误，把它移到第 2 页，保存并切回普通视图。最终文件保留 5 页，其余页面的文字和相对顺序都没有改变。

## 三组实机对照

本项目保留[原有的截图决策、视觉定位与代码委托](NOTICE)，新增以下三项机制。每组对照的起点相同，只切换一项机制。

### Chrome · 点击前重新定位

<a href="docs/media/moving-target.mp4"><img src="docs/media/moving-target.gif" align="left" width="455" alt="Chrome 下载完成，复制链接图标左移，原坐标变成文件夹图标"></a>

下载完成时，复制链接按钮向左移动了 **132 像素**。沿用旧坐标会点到文件夹图标，第二次点击才复制成功。

执行器通过 Windows UI Automation 确认控件身份，在按下鼠标前重读位置并更新落点。**第一次点击就复制了正确链接。**

[▶ MP4 · 24 秒](docs/media/moving-target.mp4) · [控件匹配](src/desktop_agent/agents/control_input.py) · [动作执行](src/desktop_agent/agents/window_input.py)

<br clear="all">

### VS Code · 保护用户正在编辑的草稿

<a href="docs/media/save-scope.mp4"><img src="docs/media/save-scope.gif" align="left" width="455" alt="VS Code 只保存两份指定文稿，Personal.txt 保留未保存标记。授权全部保存时相同快捷键获准执行。"></a>

用户只要求保存两份文稿。直接执行“全部保存”会把第三份私人草稿 `Personal.txt` 也写入磁盘。

执行器比对授权范围与受影响的文稿，拦下最后一个按键。Agent 改为逐份保存，**私人草稿仍在编辑器中，未写入磁盘**。明确授权三份后，同一快捷键正常执行。

[▶ MP4 · 28.4 秒](docs/media/save-scope.mp4) · [工作区观察](src/desktop_agent/agents/workspace.py) · [影响判断](src/desktop_agent/agents/impact.py)

<br clear="all">

### Excel → VS Code · 发现遗漏并补救

<a href="docs/media/completion-check.mp4"><img src="docs/media/completion-check.gif" align="left" width="455" alt="Excel 显示三条 Ready 订单。核验器拒绝提前完成，Agent 切换到 VS Code 补齐订单号并保存。"></a>

任务要求把 Excel 中标为 `Ready` 的订单号写进交接文件。两组都从一次提前提交的 `done()` 开始。关闭核验时，文件里没有订单号。

核验器指出当前画面缺少写入证据。Agent 切到编辑器，保留两行原备注，**按表格顺序补齐全部 3 条编号并保存**。

[▶ MP4 · 23.3 秒](docs/media/completion-check.mp4) · [结果核验](src/desktop_agent/agents/verification.py) · [重新决策](src/desktop_agent/agents/worker.py)

<br clear="all">

<details>
<summary>演示怎样录制，哪些条件由实验设定？</summary>

四段视频均来自 Windows 实机，剪去了模型等待时间。PowerPoint 只给出任务指令，Agent 自主选择动作。右侧显示观察摘要、决策和实际操作。演示时长不代表任务耗时。

- **Chrome** 使用本地下载服务，控制下载在定位后、点击前完成。按钮由 Chrome 自己调整。通过实际点击对象与剪贴板内容核对结果。
- **VS Code** 预设首次提议为 `Ctrl+K` 后接 `S`。只授权两份时，受保护的 `Personal.txt` 在磁盘上保持 0 字节，编辑器里的草稿仍在。授权三份后，文件正常写入 16 字节。
- **Excel → VS Code** 预设首次提议为 `done()`。画面并排展示同一次运行的源表和目标文件。独立检查读取最终文件，并核对源表和草稿是否保留。

固定提议之后的动作由 Agent 自行决定。演示保留了代码委托能力，这几轮均通过 GUI 操作。演示单独录制，未计入下方评测。

</details>

## 评测结果

在 Windows 上为 Chrome、VS Code 和 Excel 构建了 **27 个受控场景和 6 项自主任务**。受控组要求 Agent 正确处理首次干扰或提议、完成目标、保留其他工作，并在预算内结束。[独立评分器](reliability/score.py)检查实际点击、文件和应用状态。

按每个受控场景的首次实际执行统计，**参考版通过 7/27，完整版通过 24/27**。按预先约定的规则计入一次 Excel 补跑后，完整版通过 **25/27**。

| 受控场景 | 参考版 | 关闭指定机制 | 完整版计分 | 关闭的机制 |
| --- | ---: | ---: | ---: | --- |
| 结果核验与恢复 | 4/9 | 6/9 | **7/9** | 新增核验 |
| 输入时切到其他窗口 | 0/3 | 3/3 | **3/3** | 自动恢复窗口 |
| 同一窗口内焦点变化 | 0/3 | 0/3 | **3/3** | 控件检查 |
| 控件移动或遮挡 | 0/3 | 0/3 | **3/3** | 控件检查 |
| 保护用户工作 | 3/9 | 3/9 | **9/9** | 影响判断 |

- **动态界面**的 9 个场景中，参考版首次误发或误点 9 次，完整版 0 次。其中 2 次先停止发送，重新决策后再完成。
- 在 **6 项自主任务**中，两版均完成 6 项，模型调用总数从 80 次增至 92 次。受控组还出现过[反复核验耗尽调用预算的失败](docs/CASE_STUDIES.md#任务已经完成仍然反复查证)。

<details>
<summary>为什么有 93 个计分组合、95 次尝试？</summary>

受控组每个场景运行参考版、关闭一项机制的版本和完整版。自主组只运行参考版与完整版。合计 `27 × 3 + 6 × 2 = 93` 个计分组合，对应 14 种不同的任务指令。各组固定模型、预算和初始资料。

两次尝试没有计分。一次 Chrome 初始状态不合格，Agent 尚未执行。另一次 Excel 任务拦下了退出应用的提议，但后续耗尽调用预算，收尾时无法读取工作簿，按既定规则补跑。将后者作为失败计入，工作保护组为 8/9，受控组合计 24/27。

数据来自 2026 年 12 月 15 日的本地专项实验。发布版调整了包名及目录，没有重新执行整套桌面评测。结果仅适用于所列场景。

</details>

[逐次记录](results/attempts.csv) · [评测报告](docs/RESULTS.md) · [场景与评分标准](docs/RELIABILITY.md) · [失败案例](docs/CASE_STUDIES.md) · [复现指南](docs/EVALUATION.md)

## 执行流程

绿色节点标出本项目新增的检查。Worker 自主选择操作方式，评测题单和标准答案独立于 Agent。

```mermaid
flowchart TD
    T["用户指令与首帧"] --> K["生成完成条件"]:::added
    K --> W["Worker 观察与决策"]
    W -->|GUI 操作| G["复查窗口、焦点和控件"]:::added
    W -->|可选委托| C["CodeAgent 生成程序"]
    W -->|申请完成| V["逐项核验结果"]:::added
    G -->|确认目标| S["核对授权与影响范围"]:::added
    C --> S
    S -->|允许| E["执行动作"]
    S -->|越界| F["反馈给 Worker，进入下一轮"]
    E --> F
    V -->|缺项或证据不足| F
    V -->|全部满足| D["完成"]
    classDef added fill:#d4f7eb,stroke:#23836b,color:#0d493a,stroke-width:2px
```

- **执行前**记录目标窗口和控件，在点击前、分批输入时复查。无法确认目标时停止发送，把原因交还给 Worker。影响范围检查同时覆盖 GUI 动作和候选代码。
- **执行后**将新画面与上一步动作对照。Worker 提交完成时，核验器在独立上下文中检查截图、对象状态和可用的工具读回结果，指出需要修复或补查的具体条件。

[运行入口](src/desktop_agent/cli_app.py) · [系统设计](docs/DESIGN.md) · [代码委托](src/desktop_agent/agents/code_agent.py) · [上游来源与改动范围](NOTICE)

## 快速开始

需要 Windows、Python 3.11 和 [uv](https://docs.astral.sh/uv/)。在项目根目录打开 PowerShell。

### 1. 安装并查看已有结果

```powershell
uv sync --locked
uv run --locked desktop-agent --check-config
uv run --locked python -m reliability.results
```

以上命令不调用模型，也不会接管桌面。`--check-config` 只检查本地参数。最后一条从仓库内的 CSV 复算结果，应看到 `Attempts 95` 和 `Scored 93/93`。

### 2. 连接两个模型服务

主模型负责观察和决策，定位模型把控件描述转换成屏幕坐标。两者均需支持图像输入和 OpenAI 兼容接口。下面使用本地转发地址，模型名请替换为服务端实际名称。

```powershell
$env:QWEN_ENDPOINT_URL = 'http://127.0.0.1:18000/v1'
$env:UI_TARS_ENDPOINT_URL = 'http://127.0.0.1:18001/v1'
$models = @('--model', 'qwen38-flash-next', '--ground_model', 'ui-tars-1.5-7b')
uv run --locked desktop-agent @models --check-config
```

需要认证时设置 `QWEN_API_KEY` 和 `UI_TARS_API_KEY`。程序读取当前进程的环境变量，不自动加载 [.env.example](.env.example)。默认定位尺度为 2408 × 1344，需与服务匹配。Tesseract 仅用于可选的文字选区功能。

### 3. 运行一次真实任务

在主屏打开一份临时的 `Release.txt`。以下命令会等待 5 秒，期间将编辑器切回前台。模型会收到屏幕截图、窗口标题和任务上下文，请先移开私人内容并留出桌面。

```powershell
Start-Sleep -Seconds 5
uv run --locked desktop-agent @models --task '在已打开的 Release.txt 末尾另起一行输入 Ready，保存并保留其他文件原状。'
```

重新打开文件，检查最后一行是否为 `Ready`，并核对原有内容。`logs/` 记录结束原因。在运行终端按 `Ctrl+C` 暂停，按 `Esc` 继续，暂停期间再按 `Ctrl+C` 退出。

[默认配置](src/desktop_agent/runtime.py)仅操作 GUI，开启 `step-review`、输入检查和工作区影响判断。显式启用 `--enable_local_env` 后，模型可以使用当前用户的权限执行本机 Python。请仅在可信的隔离环境中启用。工作区检查无法提供系统级隔离。

<details>
<summary>开发、单元检查与桌面评测</summary>

```powershell
uv sync --locked --extra eval
uv run --locked --extra eval python -m unittest discover -s tests -p 'test_*.py' -q
uv run --locked --extra eval python -m reliability
```

源码入口 `python .\run_agent.py` 和安装后的 `desktop-agent` 都调用 [cli_app.main](src/desktop_agent/cli_app.py)。常规使用不需要参考版源码或 WSL。复跑完整桌面对照还需要一次性工作区与隔离的 Ubuntu WSL，详见[复现指南](docs/EVALUATION.md)。

</details>

## 许可与来源

本项目采用 [Apache License 2.0](LICENSE)。基础框架、固定版本及本项目修改范围见 [NOTICE](NOTICE)。
