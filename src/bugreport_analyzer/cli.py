"""cli.py - 命令行入口。

用法：
    uv run bugreport-analyzer <bugreport-<时间>.zip> [-o 输出目录] [--no-anr] [--anr-limit N]

流程：打开 zip -> 穿透内嵌完整 bugreport zip -> 设备模块 -> 电池模块
      -> ANR 模块 -> 功耗模块 -> HTML 报告。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .anr import AnrSummary, analyze_anr
from .battery import (
    analyze_battery,
    analyze_battery_history,
    analyze_healthd_samples,
)
from .core import BugreportArchive
from .device import analyze_device
from .power import analyze_power
from .report import render_report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="bugreport-analyzer",
        description="小米/澎湃OS bugreport 分析工具：传入手机端生成的 bugreport-<时间>.zip，"
                    "自动解析电池健康、ANR、设备信息并生成 HTML 报告",
    )
    p.add_argument("zip", help="手机端生成的 bugreport-<时间>.zip 路径")
    p.add_argument(
        "-o", "--output", default=None,
        help="输出 HTML 路径（默认：zip 同目录下 电池健康分析报告_<时间>.html）",
    )
    p.add_argument("--no-anr", action="store_true", help="跳过 ANR 分析（文件多时更快）")
    p.add_argument("--anr-limit", type=int, default=500, help="最多解析的 ANR 文件数（默认 500）")
    p.add_argument("--no-power", action="store_true", help="跳过功耗/唤醒分析")
    p.add_argument("--no-healthd", action="store_true", help="跳过 healthd 采样分析")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    zip_path = Path(args.zip)
    t0 = time.time()

    if args.output:
        out_path = Path(args.output)
    else:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = zip_path.parent / f"电池健康分析报告_{ts}.html"

    print(f"[1/6] 打开压缩包: {zip_path}")
    outer = BugreportArchive(zip_path)
    archive = outer
    inner = None
    try:
        # 固定格式：日志收集包内嵌完整 bugreport zip，主报告在其顶层
        if archive.info.nested_zip_name:
            print(f"     穿透内嵌 zip: {archive.info.nested_zip_name}")
            inner = archive.open_nested_zip()
            if inner is not None:
                archive = inner
        print(f"     主报告: {archive.info.main_report_name}")
        print(f"     ANR 文件: {len(archive.info.anr_names)} 个")
        print(f"     battery-stats: {len(archive.info.battery_stats_names)} 个")

        print("[2/6] 解析设备与系统信息...")
        device = analyze_device(archive)

        print("[3/6] 解析电池健康数据...")
        battery = analyze_battery(archive)
        events = analyze_battery_history(archive)
        print(f"     循环次数={battery.cycle_count}, 满充={battery.full_charge_uah}, "
              f"设计={battery.design_capacity_uah}, 健康度={battery.health_pct}%")
        print(f"     电池历史事件: {len(events)} 条")

        healthd_samples: list[dict] = []
        if not args.no_healthd:
            print("[4/6] 提取 healthd 内核采样...")
            healthd_samples = analyze_healthd_samples(archive, limit=200)
            print(f"     采样点: {len(healthd_samples)} 条")

        anr_summary = None
        if not args.no_anr:
            print(f"[5/6] 解析 ANR 文件（上限 {args.anr_limit}）...")
            anr_summary = analyze_anr(archive, limit=args.anr_limit)
            print(f"     ANR 总数: {anr_summary.total}")
            for proc, cnt in anr_summary.process_dist[:5]:
                print(f"       {proc}: {cnt}")

        power = None
        if not args.no_power:
            print("[5b/6] 解析功耗/唤醒统计...")
            power = analyze_power(archive)
            print(f"     wake_reason: {len(power.wake_reasons)} 类")

        print(f"[6/6] 生成 HTML 报告 -> {out_path}")
        render_report(
            device=device,
            battery=battery,
            events=events,
            anr=anr_summary or _empty_anr(),
            power=power or _empty_power(),
            healthd_samples=healthd_samples,
            output=out_path,
            source_zip=str(zip_path.name),
        )
    finally:
        outer.close()
        if inner is not None:
            inner.close()

    elapsed = time.time() - t0
    print(f"\n完成，耗时 {elapsed:.1f}s。报告已生成: {out_path}")
    return 0


def _empty_anr() -> AnrSummary:
    return AnrSummary()


def _empty_power():
    from .power import PowerSummary

    return PowerSummary()


if __name__ == "__main__":
    sys.exit(main())
