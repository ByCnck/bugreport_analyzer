# bugreport-analyzer

小米 / 澎湃OS bugreport 一键分析工具：传入手机端生成的 `bugreport-<时间>.zip`，自动解析**电池健康**、**ANR**、**设备信息**、**功耗/唤醒**，生成美观的 HTML 报告（含电量时间线曲线图）。

## 快速开始

```bash
# 1. 安装依赖（uv 管理，创建 .venv）
uv sync

# 2. 分析一个 bugreport zip（输出到 zip 同目录）
uv run bugreport-analyzer bugreports/bugreport-2026-08-25-125649.zip

# 指定输出路径
uv run bugreport-analyzer bugreports/bugreport-2026-08-25-125649.zip -o ./report.html

# 跳过 ANR（文件多时更快）或限制解析数量
uv run bugreport-analyzer bugreports/bugreport-2026-08-25-125649.zip --no-anr
uv run bugreport-analyzer bugreports/bugreport-2026-08-25-125649.zip --anr-limit 200
```

> **输入目录 `bugreports/`**：把手机端生成的 `bugreport-<时间>.zip` 放进去即可。该目录已加入 `.gitignore`，**样本数据不会提交到仓库**（仅提交代码与文档）。

## 分析内容

| 模块 | 文件 | 说明 |
|---|---|---|
| 设备与系统 | `device.py` | Build、澎湃OS 版本、Android 版本、机型中文名、内核、序列号 |
| 电池健康 | `battery.py` | 循环次数、满充容量、设计容量、健康度、学习容量（Last/Min/Max）、实时状态、充放电历史、healthd 采样 |
| ANR | `anr.py` | ANR 文件总数、进程分布 TOP |
| 功耗/唤醒 | `power.py` | battery-stats 清单、Battery History 的 wake_reason 统计 |
| 报告生成 | `report.py` | 单文件 HTML（内嵌 CSS + Chart.js），含电量时间线折线图、ANR 条形图 |

## 技术要点

- **零第三方依赖**：仅用 Python 标准库（`zipfile`/`re`/`dataclasses`），图表用 Chart.js CDN。
- **大文件流式读取**：主报告可达数百 MB（样本 228MB/219 万行），全部按"逐行流式 + 行号定位 + 区间读取"，不整体载入内存。
- **自动穿透内嵌 zip**：手机端生成的 `bugreport-<时间>.zip` 内嵌一个完整 bugreport zip（主报告 txt 在其中），工具自动穿透到内层读取主报告。
- **模块化**：每个分析模块返回 dataclass，`report.py` 只做渲染，便于扩展新模块（如 thermal、camera）。

## 电池健康字段来源

- `dumpsys android.hardware.health.IHealth/default` 的 `getHealthInfo` 行：
  `batteryCycleCount`（循环）、`batteryFullChargeUah`（满充，µAh）、`batteryFullChargeDesignCapacityUah`（设计容量）
- `dumpsys batterystats` 段尾部：`Estimated / Last / Min / Max learned battery capacity`
- 健康度 = 满充容量 ÷ 设计容量 × 100%

## 开发

```bash
uv run python -m bugreport_analyzer.cli --help   # 查看参数
```

## 📚 文档

| 文档 | 说明 |
|---|---|
| [docs/overview.md](docs/overview.md) | 整体流程：mermaid 流程图、模块依赖、各源码文件功能概述 |
