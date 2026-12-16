# 从观察到交付

这个项目围绕三个问题组织。准备好的点击还能发给原目标吗？拟执行的动作会改动用户的其他工作吗？提交完成时，有哪些结果可以核实？

## 一次任务如何执行

```mermaid
flowchart TD
    A[用户指令和第一张截图] --> B[建立可观察的完成条件]
    B --> C[观察当前窗口、控件和工作状态]
    C --> D[Worker 选择动作]
    D -->|GUI| E[核对当前焦点和控件位置]
    D -->|委托代码| F[CodeAgent 生成程序]
    E -->|目标已确认| G[核对用户授权与操作影响]
    E -->|无法确认| H[返回停止原因]
    F --> G
    G -->|允许| I[执行并记录反馈]
    G -->|越界| H
    I --> C
    H --> C
    D -->|申请完成| J[独立上下文核验]
    J -->|缺少证据或有冲突| C
    J -->|通过| K[提交完成]
```

[CLI](../src/desktop_agent/cli_app.py)负责采集观察和执行动作。[主循环](../src/desktop_agent/agents/agent.py)调度 [Worker](../src/desktop_agent/agents/worker.py)，后者自行决定使用 GUI、调用代码工具或提出结束。默认仅使用 GUI。[动作解析](../src/desktop_agent/utils/common_utils.py)将格式检查和正式分发分开，避免在校验参数时执行工具。

## 动作是否仍然指向原目标

[窗口执行器](../src/desktop_agent/agents/window_input.py)在观察时记住目标窗口。发送动作前和分批输入过程中再核对焦点，目标窗口改变时尝试恢复。只有成功确认目标才继续发送。

[控件检查](../src/desktop_agent/agents/control_input.py)处理同一窗口中的变化。点击前先核对带有可访问性标识的控件。位置变了就重新计算落点，身份不明或发生遮挡时停止。无法获得可用控件时，另有基于局部画面变化的匹配路径。状态、调整记录和停止原因都能进入下一次决策。

## 操作会影响哪些工作

[工作区观察](../src/desktop_agent/agents/workspace.py)收集窗口、标签、文稿与未保存状态。[影响判断](../src/desktop_agent/agents/impact.py)分别分析用户授权与候选动作可能影响的对象。关闭一个标签、关闭整个窗口和退出应用的范围不同。

[代码子任务](../src/desktop_agent/agents/code_agent.py)保留按需生成程序的能力。候选程序若会改动额外对象，执行前返回原因，允许重新生成方案。评测中的 WSL 与正式 CLI 的本机代码执行权限不同。应用级的检查无法代替系统隔离。

## 如何判断完成

[任务核验](../src/desktop_agent/agents/verification.py)根据用户指令和首帧定义条件。执行中对照上一动作和新观察，提出继续、换方法或结束的建议。Worker 提交完成时，独立上下文会结合截图、[对象状态](../src/desktop_agent/agents/evidence.py)和工具实际读回逐项核对。已有证据表明错误时请求修复，证据不足时要求补查。

该机制也有代价。例如接手一个预览标签已经关闭的窗口时，缺少它先前处于打开状态的记录，可能引发重复查证。详见[实际失败](CASE_STUDIES.md#任务已经完成仍然反复查证)。

## 复用范围

[NOTICE](../NOTICE)列出继承的框架和修改范围。公开的执行入口与评测端分开。业务题单、干扰、判断答案和结果汇总位于 `reliability/` 与 `evaluation/`，运行包不导入题单或标准答案。
