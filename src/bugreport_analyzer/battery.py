"""battery.py - 电池健康模块。

数据源（主报告内，均为流式读取）：
1. `DUMP OF SERVICE android.hardware.health.IHealth/default` -> getHealthInfo 行
   包含 batteryCycleCount / batteryFullChargeUah / batteryFullChargeDesignCapacityUah
2. `DUMP OF SERVICE batterystats` 段尾部 `Statistics since last charge`
   包含 Estimated / Last / Min / Max learned battery capacity
3. `DUMP OF SERVICE battery` -> 实时 level / voltage / temperature / status / health
4. Battery History 段 -> 充放电事件时间线（plug=ac / status=charging / 电量点）
5. healthd 内核日志行（主报告前部内核段）
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .core import BugreportArchive, parse_relative_time

RE_HEALTHINFO = re.compile(r"batteryCycleCount:\s*(\d+)")
RE_LEARNED = re.compile(
    r"batteryFullChargeUah:\s*(\d+)|"
    r"batteryFullChargeDesignCapacityUah:\s*(\d+)|"
    r"batteryCycleCount:\s*(\d+)|"
    r"batteryLevel:\s*(\d+)|"
    r"batteryVoltageMillivolts:\s*(\d+)|"
    r"batteryTemperatureTenthsCelsius:\s*(\d+)|"
    r"batteryStatus:\s*(\w+)|"
    r"batteryHealth:\s*(\w+)|"
    r"batteryCurrentMicroamps:\s*(-?\d+)|"
    r"batteryChargeCounterUah:\s*(\d+)"
)

STATUS_MAP = {
    "1": "未知", "2": "充电中", "3": "放电中",
    "4": "未充电", "5": "已充满",
}
HEALTH_MAP = {
    "1": "未知", "2": "良好 GOOD", "3": "过热", "4": "损坏",
    "5": "过压", "6": "故障", "7": "过冷",
}
CHARGING = {"2", "5"}


@dataclass
class BatteryHealth:
    """电池健康核心指标。"""

    cycle_count: int | None = None
    full_charge_uah: int | None = None
    design_capacity_uah: int | None = None
    last_learned_mah: float | None = None
    min_learned_mah: float | None = None
    max_learned_mah: float | None = None
    estimated_mah: float | None = None
    level: int | None = None
    voltage_mv: int | None = None
    temperature_c: float | None = None
    status_code: str = ""
    health_code: str = ""
    current_ua: int | None = None
    charge_counter_uah: int | None = None
    technology: str = ""

    @property
    def health_pct(self) -> float | None:
        if self.full_charge_uah and self.design_capacity_uah:
            return round(self.full_charge_uah / self.design_capacity_uah * 100, 1)
        if self.last_learned_mah and self.estimated_mah:
            return round(self.last_learned_mah / self.estimated_mah * 100, 1)
        return None

    @property
    def status_text(self) -> str:
        return STATUS_MAP.get(self.status_code, self.status_code or "未知")

    @property
    def health_text(self) -> str:
        return HEALTH_MAP.get(self.health_code, self.health_code or "未知")

    @property
    def is_charging(self) -> bool:
        return self.status_code in CHARGING

    def to_dict(self) -> dict:
        return {
            "cycle_count": self.cycle_count,
            "full_charge_mah": (
                round(self.full_charge_uah / 1000, 1) if self.full_charge_uah else None
            ),
            "design_capacity_mah": (
                round(self.design_capacity_uah / 1000, 1)
                if self.design_capacity_uah else None
            ),
            "health_pct": self.health_pct,
            "last_learned_mah": self.last_learned_mah,
            "min_learned_mah": self.min_learned_mah,
            "max_learned_mah": self.max_learned_mah,
            "estimated_mah": self.estimated_mah,
            "level": self.level,
            "voltage_mv": self.voltage_mv,
            "temperature_c": self.temperature_c,
            "status_code": self.status_code,
            "status_text": self.status_text,
            "health_text": self.health_text,
            "is_charging": self.is_charging,
            "current_ua": self.current_ua,
            "charge_counter_uah": self.charge_counter_uah,
            "technology": self.technology,
        }


@dataclass
class BatteryEvent:
    """电池历史事件。"""

    t: float          # 相对统计起点的秒数
    level: int        # 电量 %
    status: str = ""  # charging / discharging / full / unknown
    plug: str = ""    # ac / usb / wireless / none
    temp_c: float | None = None
    volt_mv: int | None = None

    def to_dict(self) -> dict:
        return {
            "t": round(self.t, 1),
            "level": self.level,
            "status": self.status,
            "plug": self.plug,
            "temp_c": self.temp_c,
            "volt_mv": self.volt_mv,
        }


RE_EVENT = re.compile(
    r"^(\s*)\+?(\d+(?:\.\d+)?(?:h)?(?:\d+m)?(?:\d+s)?(?:\d+ms)?|\d+(?:\.\d+)?)\s*"
    r"\((\d+)\)\s+(\d+)\s+([0-9a-f]+)\s+(.*)$"
)
RE_LEVEL_FIELD = re.compile(r"\blevel=(\d+)")
RE_STATUS_FIELD = re.compile(r"\bstatus=(\w+)")
RE_PLUG_FIELD = re.compile(r"\bplug=(\w+)")
RE_TEMP_FIELD = re.compile(r"\btemp=(\d+)")
RE_VOLT_FIELD = re.compile(r"\bvolt=(\d+)")


def parse_battery_history(lines: Iterable[str]) -> list[BatteryEvent]:
    """解析 batterystats 的 Battery History 段为关键事件序列。

    每行形如：
       +4h36m46s100ms (6) 012 828c0021 plug=ac temp=351 volt=3662 +plugged
       首行无前缀时间：0 (1) 099 c4d00023 status=discharging ...
    第二列整数即电量百分比；行内可能带 status=/plug=/temp=/volt= 字段。

    策略：Battery History 中绝大多数行是毫秒级的 stats 增量（无新信息），
    因此只保留"关键事件"——电量发生变化、或行内出现 status/plug/temp/volt
    字段的行，从而用少量点完整覆盖整个时间线。
    """
    events: list[BatteryEvent] = []
    last_level: int | None = None
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        m = re.match(
            r"^\+?((?:\d+h)?(?:\d+m)?(?:\d+s)?(?:\d+ms)?|\d+)\s*"
            r"\(\d+\)\s+(\d+)\s+([0-9a-f]+)\s*(.*)$",
            stripped,
        )
        if not m:
            continue
        t_raw, level_str, flags, rest = m.groups()
        t = parse_relative_time(t_raw) if t_raw else 0.0
        if t is None:
            t = 0.0
        level = int(level_str)
        has_fields = bool(RE_STATUS_FIELD.search(rest) or RE_PLUG_FIELD.search(rest)
                          or RE_TEMP_FIELD.search(rest) or RE_VOLT_FIELD.search(rest))
        if last_level is not None and level == last_level and not has_fields:
            continue
        ev = BatteryEvent(t=t, level=level)
        if rm := RE_STATUS_FIELD.search(rest):
            ev.status = rm.group(1)
        if rm := RE_PLUG_FIELD.search(rest):
            ev.plug = rm.group(1)
        if rm := RE_TEMP_FIELD.search(rest):
            ev.temp_c = int(rm.group(1)) / 10.0
        if rm := RE_VOLT_FIELD.search(rest):
            ev.volt_mv = int(rm.group(1))
        events.append(ev)
        last_level = level
    return events


def analyze_battery(archive: BugreportArchive) -> BatteryHealth:
    bh = BatteryHealth()

    # 1) health HAL 的 getHealthInfo 行（最权威）
    hits = archive.grep_main(r"getHealthInfo\s*->\s*HealthInfo", limit=1)
    if hits:
        _, line = hits[0]
        if m := re.search(r"batteryCycleCount:\s*(\d+)", line):
            bh.cycle_count = int(m.group(1))
        if m := re.search(r"batteryFullChargeUah:\s*(\d+)", line):
            bh.full_charge_uah = int(m.group(1))
        if m := re.search(r"batteryFullChargeDesignCapacityUah:\s*(\d+)", line):
            bh.design_capacity_uah = int(m.group(1))
        if m := re.search(r"batteryLevel:\s*(\d+)", line):
            bh.level = int(m.group(1))
        if m := re.search(r"batteryVoltageMillivolts:\s*(\d+)", line):
            bh.voltage_mv = int(m.group(1))
        if m := re.search(r"batteryTemperatureTenthsCelsius:\s*(\d+)", line):
            bh.temperature_c = round(int(m.group(1)) / 10.0, 1)
        if m := re.search(r"batteryStatus:\s*(\w+)", line):
            bh.status_code = m.group(1).strip()
        if m := re.search(r"batteryHealth:\s*(\w+)", line):
            bh.health_code = m.group(1).strip()
        if m := re.search(r"batteryCurrentMicroamps:\s*(-?\d+)", line):
            bh.current_ua = int(m.group(1))
        if m := re.search(r"batteryChargeCounterUah:\s*(\d+)", line):
            bh.charge_counter_uah = int(m.group(1))
        if m := re.search(r"batteryTechnology:\s*([^,}]+)", line):
            bh.technology = m.group(1).strip()

    # 2) batterystats 的学习容量
    learned = archive.grep_main(
        r"(Last|Min|Max) learned battery capacity:\s*([\d.]+)\s*mAh", limit=6
    )
    learned_map: dict[str, float] = {}
    for _, line in learned:
        m = re.search(r"(Last|Min|Max) learned battery capacity:\s*([\d.]+)\s*mAh", line)
        if m:
            learned_map[m.group(1)] = float(m.group(2))
    bh.last_learned_mah = learned_map.get("Last")
    bh.min_learned_mah = learned_map.get("Min")
    bh.max_learned_mah = learned_map.get("Max")

    est = archive.grep_main(r"Estimated battery capacity:\s*([\d.]+)\s*mAh", limit=1)
    if est:
        m = re.search(r"Estimated battery capacity:\s*([\d.]+)\s*mAh", est[0][1])
        if m:
            bh.estimated_mah = float(m.group(1))

    # 3) 兜底：health HAL 行内还带 "Full charge:" 与 "cycle count:" 两行
    if bh.cycle_count is None:
        cc = archive.grep_main(r"cycle count:\s*(\d+)", limit=1)
        if cc:
            m = re.search(r"cycle count:\s*(\d+)", cc[0][1])
            if m:
                bh.cycle_count = int(m.group(1))
    if bh.full_charge_uah is None:
        fc = archive.grep_main(r"Full charge:\s*(\d+)", limit=1)
        if fc:
            m = re.search(r"Full charge:\s*(\d+)", fc[0][1])
            if m:
                bh.full_charge_uah = int(m.group(1))

    return bh


def analyze_battery_history(archive: BugreportArchive) -> list[BatteryEvent]:
    """提取 Battery History 段（batterystats dump 内）。"""
    # 定位 batterystats dump 起点与终点
    starts = archive.grep_main(r"^DUMP OF SERVICE batterystats:", limit=1)
    if not starts:
        return []
    start_ln = starts[0][0]
    # 下一个 DUMP OF SERVICE 即终点
    ends = archive.grep_main(r"^DUMP OF SERVICE ", limit=1000)
    end_ln = None
    for ln, _ in ends:
        if ln > start_ln:
            end_ln = ln
            break
    # Battery History 从 "Battery History (x% used" 开始
    hist = archive.grep_main(r"Battery History \(\d+% used", limit=1)
    if not hist:
        return []
    hist_start = hist[0][0]
    lines = archive.read_main_range(hist_start, end_ln - 1 if end_ln else None)
    events = parse_battery_history(line for _, line in lines)
    return events


def analyze_healthd_samples(archive: BugreportArchive, limit: int = 200) -> list[dict]:
    """从主报告内核日志段提取 healthd 采样点（battery l= v= t= h= st= c= chg=）。

    内核日志段位于主报告前部（前 90 万行内）。
    """
    pat = re.compile(r"healthd:\s*battery\s+l=(\d+)\s+v=(\d+)\s+t=([\d.]+)\s+h=(\d+)\s+st=(\d+)\s+c=(-?\d+)")
    out: list[dict] = []
    if archive.info.main_report_name:
        with archive.open(archive.info.main_report_name) as f:
            for lineno, line in enumerate(f, start=1):
                if lineno > 900_000:
                    break
                if m := pat.search(line):
                    out.append(_sample_from_match(m))
                    if len(out) >= limit:
                        break
    return out


def _sample_from_match(m: re.Match) -> dict:
    return {
        "level": int(m.group(1)),
        "volt_mv": int(m.group(2)),
        "temp_c": float(m.group(3)),
        "health": int(m.group(4)),
        "status": int(m.group(5)),
        "current_ua": int(m.group(6)),
    }
