"""power.py - 功耗与唤醒统计模块。

数据源：
1. `FS/data/miuilog/power/battery-stats/*.xm`（batterystats 二进制快照，UTF-16 字符串）
2. 主报告 batterystats 段的 Battery History（含 wake_reason）
3. 可选：`FS/data/miuilog/power/dfs_debug_data/` 下的 wakelock_suspend_control.csv
"""
from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field

from .core import BugreportArchive

RE_WAKE_REASON = re.compile(r"wake_reason=\d+:\"([^\"]+)\"")
RE_WAKELOCK = re.compile(r"[\w./*@:+-]+WakeLock|[\w./*@:+-]+wakelock")


@dataclass
class PowerSummary:
    battery_stats_files: list[dict] = field(default_factory=list)
    wake_reasons: list[tuple[str, int]] = field(default_factory=list)
    wakelocks: list[tuple[str, int]] = field(default_factory=list)
    battery_stats_entries: int = 0

    def to_dict(self) -> dict:
        return {
            "battery_stats_files": self.battery_stats_files,
            "wake_reasons": [
                {"reason": r, "count": c} for r, c in self.wake_reasons[:12]
            ],
            "wakelocks": [
                {"name": w, "count": c} for w, c in self.wakelocks[:15]
            ],
            "battery_stats_entries": self.battery_stats_entries,
        }


def analyze_power(archive: BugreportArchive) -> PowerSummary:
    summary = PowerSummary()

    # battery-stats 文件清单（名称即时间戳，如 20950240168.xm）
    for n in archive.info.battery_stats_names:
        summary.battery_stats_files.append({"name": n.split("/")[-1]})
    summary.battery_stats_entries = len(summary.battery_stats_files)

    # 从 Battery History 提取 wake_reason 与 wakelock 关键词
    hist = archive.grep_main(r"Battery History \(\d+% used", limit=1)
    if hist:
        hist_start = hist[0][0]
        ends = archive.grep_main(r"^DUMP OF SERVICE ", limit=1000)
        end_ln = next((ln for ln, _ in ends if ln > hist_start), None)
        lines = archive.read_main_range(hist_start, end_ln - 1 if end_ln else None)
        reasons: Counter[str] = Counter()
        locks: Counter[str] = Counter()
        for _, line in lines:
            for m in RE_WAKE_REASON.finditer(line):
                reasons[m.group(1)] += 1
            # wakelock 名：取形如 xxxWakeLock 或 xxx_wakelock 的长 token
            for token in line.split():
                if ("WakeLock" in token or "wakelock" in token) and len(token) > 8:
                    locks[token] += 1
        summary.wake_reasons = reasons.most_common()
        summary.wakelocks = locks.most_common()

    return summary
