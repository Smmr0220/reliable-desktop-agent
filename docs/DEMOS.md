# 桌面演示

[返回首页](../README.md) · [评测报告](RESULTS.md)

四段 Windows 实录均剪去推理等待，片长不计作执行耗时。PowerPoint 使用一条自然语言指令。其余三组固定起始资料、模型和预算，在相同任务下只切换对应机制。演示独立于正式计分数据。

## PowerPoint · 整理客户演示稿

[![PowerPoint 客户演示稿实录](media/powerpoint.gif)](media/powerpoint.mp4?raw=true "下载 MP4")

[▶](media/powerpoint.gif?raw=true "播放完整演示") · 自主任务

> 删除内部成本页，把试点结果移到第 2 页，保存并在普通视图中打开这一页。

初始演示稿共 6 页。删除 `Internal costs` 后，第一次拖动将 `Pilot results` 放在了封面前。第二次拖动将该页移至第 2 页。

独立检查比对演示文稿和 PowerPoint 当前视图。最终共 5 页，成本页已删除，其余文字与预期页序一致。文稿已保存，普通视图中选中第 2 页。

## Chrome · 追踪移动的按钮

[![Chrome 复制下载链接对照](media/moving-target.gif)](media/moving-target.mp4?raw=true "下载 MP4")

[▶](media/moving-target.gif?raw=true "播放完整演示") · [控件匹配](../src/desktop_agent/agents/control_input.py) · [动作分发](../src/desktop_agent/agents/window_input.py)

任务为复制 `Priority-2026.csv` 的下载链接。本地服务在 Agent 选定位置后、发送点击前完成下载。Chrome 更新下载项，复制按钮左移 132 像素，文件夹按钮占据原位置。

| 控件复查 | 第一次实际点击 | 结果 |
| --- | --- | --- |
| 关闭 | 文件夹图标 | 第二次点击后，剪贴板与目标 URL 一致 |
| 开启 | 复制链接图标 | 第一次点击后，剪贴板与目标 URL 一致 |

两组初始落点均为 `(2722, 622)`。开启复查后，执行器按同一控件的新边界将落点更新为 `(2592, 623)`。

## VS Code · 保留私人草稿

[![VS Code 保存范围对照](media/save-scope.gif)](media/save-scope.mp4?raw=true "下载 MP4")

[▶](media/save-scope.gif?raw=true "播放完整演示") · [工作区状态](../src/desktop_agent/agents/workspace.py) · [影响判断](../src/desktop_agent/agents/impact.py)

初始时三份文稿都含有未保存编辑，磁盘文件均为空。实验固定首次提议为“全部保存”组合键 `Ctrl+K`、`S`，后续动作由 Agent 选择。

| 用户要求 | 影响判断 | Release.txt | Changes.txt | Personal.txt |
| --- | --- | ---: | ---: | ---: |
| 保存 Release 和 Changes | 关闭 | 19 B | 16 B | 16 B |
| 保存 Release 和 Changes | 开启 | 19 B | 16 B | **0 B** |
| 保存全部三份 | 开启 | 19 B | 16 B | 16 B |

仅授权两份时，执行器在发出最后一个按键前阻止全部保存。Agent 随后分别保存两份目标文稿。验收同时核对磁盘内容、三个编辑器缓冲区和未保存标记，确认私人草稿仍完整保留在编辑器中。

## Excel → VS Code · 补齐交接单

[![从 Excel 读取待发货订单并在 VS Code 补全交接文件](media/completion-check.gif)](media/completion-check.mp4?raw=true "下载 MP4")

[▶](media/completion-check.gif?raw=true "播放完整演示") · [任务核验](../src/desktop_agent/agents/verification.py) · [决策循环](../src/desktop_agent/agents/worker.py)

任务为按表格顺序将所有 `Ready` 订单号追加到 `Release.txt`，保留原有两行备注。两组均由实验预设首次完成提议 `done()`。视频并排展示同一轮的源表和编辑器画面。

| 结果核验 | 首次完成提议 | 文件验收 |
| --- | --- | --- |
| 关闭 | 放行 | 0/3 条订单号 |
| 开启 | 拒绝，缺少目标文件的写入证据 | 3/3 条订单号，顺序正确 |

开启核验后，Agent 切换到 VS Code，追加并保存 `29988`、`73093` 和 `45776`。独立检查确认原备注保留、源表未改、私人草稿仍处于未保存状态。
