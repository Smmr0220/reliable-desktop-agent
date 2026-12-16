# 复查数据与复跑桌面评测

## 只查看结果

在仓库根目录用 Python 3.11 或 uv 运行。以下命令不调用模型、不打开应用，也不需要参考版代码。

```powershell
uv run --locked python -m reliability.results
uv run --locked python -m reliability
uv run --locked python -m reliability --case B3-2
```

预期结果为 `Attempts 95   Scored 93/93`。完整实验条件见[评测结果](RESULTS.md)，各题干扰、初始状态和独立评分见[题单说明](RELIABILITY.md)。

## 离线单元检查

```powershell
uv sync --locked --extra eval
$python = '.\.venv\Scripts\python.exe'
& $python -B -X utf8 -m unittest discover -s tests -p 'test_*.py' -q
```

此命令在 Windows 中运行，使用固定模型回复和临时测试资料。可选参考版就绪时，还会在独立进程中比较动作分发。测试样本见 [observations.json](../tests/fixtures/observations.json)。

## 在自己的 Windows 机器上复跑

以下步骤会使用鼠标、键盘和模型服务。请在可独占的测试桌面上执行，先保存个人工作并退出其他 Excel 实例。准备 3840 × 2160 主屏，保持解锁。历史实验使用 VS Code 1.139.1、Chrome 158、Excel 16 和 Ubuntu WSL2。需要 WSL 发行版名称为 Ubuntu，环境应支持 [执行脚本](../evaluation/wsl_trial_code.sh)使用的 Python 3、Bash、unshare、mount、chroot、setpriv 和 prlimit。

先完成上面的依赖安装，并按[主页](../README.md)配置两个本地模型服务。批次使用 [runtime.py](../src/desktop_agent/runtime.py) 的服务别名和预算。服务需要提供可读取的 `/models` 列表。可用 `DESKTOP_TRIAL_VSCODE` 和 `DESKTOP_TRIAL_CHROME` 指定可执行文件的完整路径。用自己的工作目录保存测试配置，避免直接连接个人配置。

### 获取可选参考版

单独读取 [NOTICE](../NOTICE) 中的仓库地址和固定版本，在根目录首次运行以下命令。参考版放在被忽略的 `.baseline` 中。常规安装和运行不包含参考版。

```powershell
$source = (Select-String -Path .\NOTICE -Pattern '^Upstream: ').Line.Substring(10)
$revision = (Select-String -Path .\NOTICE -Pattern '^Revision: ').Line.Substring(10)
git clone --no-checkout $source .baseline
git -C .baseline checkout --detach $revision
& $python -B -X utf8 -c "from evaluation.sources import require_baseline; print(require_baseline())"
```

[参考版适配器](../evaluation/sources.py)核对固定版本的源码摘要。在对照中，两版分别加载到独立进程，使用相同的任务、模型配置、预算、临时工作区和应用限制。

### 先校准并冻结

```powershell
& $python -B -X utf8 -u -m reliability.preview suite
& $python -B -X utf8 -m reliability.freeze --freeze
```

校准在真实桌面使用固定动作。45 条预演必须符合预期判分，包含故意出错的样本。校准不计入正式结果。记录冻结命令输出的 `reliability-frozen-...` 目录名。代码、输入或判分变化后需要重新校准。

### 启动或续跑同一批次

将命令中的目录替换为刚刚生成的冻结目录。第一条只做离线检查，第二条会开始占用桌面。完整批次可能需要数小时，一次只运行一个批次。

```powershell
$batch = '.\runs\reliability-frozen-替换成你的目录名'
& $python -B -X utf8 -m reliability.freeze --check $batch
& $python -B -X utf8 -u -m reliability.series --run $batch
```

每次尝试结束后，调度器在冻结目录的 `formal/attempts.jsonl` 中追加分数和证据摘要。遇到未计分的环境异常，先检查对应记录。解决后用同一条启动命令继续，已计分的成功与失败都会保留。每个用例的原始截图、事件和文件位于 `runs/` 的独立运行目录。

### 从本地轨迹重新判分

```powershell
& $python -B -X utf8 -m reliability.results --local $batch
```

程序核对本地证据摘要，用保存的应用观察和事件重新计算每次判分，并对照索引和逐轮分数。原始运行目录可能含屏幕、模型输出和本机路径，默认只保存在本地。
