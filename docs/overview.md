# 整体流程

本文档说明 `bugreport-analyzer` 的整体执行流程、模块依赖关系，以及 `src/bugreport_analyzer/` 下每个源码文件的功能职责。

## 执行流程

手机端生成的 `bugreport-<时间>.zip` 实际是一个「日志收集包」，内部**内嵌**一个完整的 bugreport zip（主报告 `bugreport-*.txt` 在其中）。工具先穿透到内层读取主报告，再分模块流式解析，最后由 `report.py` 渲染为单文件 HTML。

```mermaid
flowchart TD
    A[手机生成的 bugreport-*.zip<br/>日志收集包] --> B[cli.main<br/>参数解析 + 流程编排]
    B --> C[core.BugreportArchive<br/>定位关键文件]
    C -->|穿透内嵌 zip| D[主报告 bugreport-*.txt<br/>逐行流式读取]
    D --> E[device.analyze_device<br/>设备/系统信息]
    D --> F[battery.analyze_battery<br/>电池健康]
    D --> G[battery.analyze_battery_history<br/>充放电时间线]
    D --> H[battery.analyze_healthd_samples<br/>healthd 内核采样]
    D --> I[anr.analyze_anr<br/>ANR 统计]
    D --> J[power.analyze_power<br/>功耗/唤醒]
    E --> K[report.render_report<br/>单文件 HTML]
    F --> K
    G --> K
    H --> K
    I --> K
    J --> K
    K --> L[电池健康分析报告_&lt;时间&gt;.html<br/>内嵌 Chart.js 曲线/条形图]
```

流程对应的命令行步骤（`cli.main`）：

1. 打开压缩包 → 定位主报告、ANR、battery-stats 文件
2. 解析**设备与系统信息**（`device`）
3. 解析**电池健康**（`battery.analyze_battery`）+ 充放电时间线（`battery.analyze_battery_history`）
4. 提取 **healthd 内核采样**（可 `--no-healthd` 跳过）
5. 解析 **ANR**（可 `--no-anr` / `--anr-limit` 控制）
5b. 解析 **功耗/唤醒**（可 `--no-power` 跳过）
6. 渲染 HTML 报告并写出

## 模块依赖关系

```mermaid
flowchart LR
    cli --> core
    cli --> device
    cli --> battery
    cli --> anr
    cli --> power
    cli --> report
    device --> core
    battery --> core
    anr --> core
    power --> core
    report --> device
    report --> battery
    report --> anr
    report --> power
```

- `core` 是所有分析模块的底层依赖，提供压缩包定位与流式检索工具。
- 各分析模块（`device` / `battery` / `anr` / `power`）只产出 dataclass，互不依赖。
- `report` 依赖全部分析模块的 dataclass，只做渲染。
- `cli` 负责编排，串联上述全部模块。

## 源码文件功能概述

源码位于 `src/bugreport_analyzer/`，包名为 `bugreport_analyzer`（通过 `pyproject.toml` 的 `[project.scripts]` 暴露 `bugreport-analyzer` 命令）。

| 文件 | 职责 | 关键导出 |
|---|---|---|
| `__init__.py` | 包标识，仅声明 `__version__` | `__version__` |
| `cli.py` | 命令行入口：`argparse` 参数解析 + 6 步流程编排；打开归档、调用各 `analyze_*`、最后渲染报告 | `main()` / `parse_args()` |
| `core.py` | **底层工具**：`BugreportArchive` 定位主报告 / 内嵌 zip / ANR / battery-stats；提供 `grep_lines`、`read_range` 等「逐行流式 + 行号定位 + 区间读取」能力；`open_nested_zip` 穿透内嵌 zip；`parse_relative_time` 解析 batterystats 相对时间 | `BugreportArchive` / `ArchiveInfo` / `parse_relative_time` |
| `device.py` | 设备与系统信息：从主报告头部与 `bootconfig` 提取 Build、澎湃OS 版本、Android 版本、机型代号→中文名、内核、序列号、硬件版本 | `analyze_device()` / `DeviceInfo` |
| `battery.py` | 电池健康：① `analyze_battery`（health HAL 的 `getHealthInfo` + batterystats 学习容量）② `analyze_battery_history`（Battery History 充放电时间线）③ `analyze_healthd_samples`（内核 `healthd:` 采样） | `analyze_battery()` / `analyze_battery_history()` / `analyze_healthd_samples()` / `BatteryHealth` / `BatteryEvent` |
| `anr.py` | ANR 统计：读取 `FS/data/anr/*.txt`，按文件头 `Cmd line:` / `Subject:` / `ANR in` 识别进程，统计分布 TOP | `analyze_anr()` / `AnrSummary` / `AnrFile` |
| `power.py` | 功耗与唤醒：battery-stats 文件清单 + 从 Battery History 提取 `wake_reason` 与 wakelock 关键词 | `analyze_power()` / `PowerSummary` |
| `report.py` | 报告生成：单文件 HTML（内嵌 CSS + Chart.js CDN），含电量时间线折线图、ANR 进程分布条形图、可折叠明细表、健康度解读 | `render_report()` / `build_timeline_series()` |

## 设计要点回顾

- **零第三方依赖**：仅用 Python 标准库（`zipfile` / `re` / `dataclasses`），图表走 Chart.js CDN。
- **大文件流式读取**：主报告可达数百 MB，全部「逐行流式 + 行号定位 + 区间读取」，不整体载入内存。
- **自动穿透内嵌 zip**：日志收集包内嵌完整 bugreport zip，工具自动穿透到内层读取主报告。
- **模块化**：每个分析模块返回 dataclass，`report.py` 只做渲染，便于扩展新模块（如 thermal、camera）。

> 文档索引见 [README](../README.md) 末尾的「📚 文档」小节。
