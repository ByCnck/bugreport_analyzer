"""device.py - 设备与系统信息模块。

从主报告头部与 bootconfig 提取：
- Build fingerprint / 澎湃OS 版本 / Android 版本 / SDK
- 机型代号（fuxi）、序列号、内核版本
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .core import BugreportArchive

RE_BUILD = re.compile(r"^Build:\s*(.+)$")
RE_FINGERPRINT = re.compile(r"^Build fingerprint:\s*'([^']+)'")
RE_SDK = re.compile(r"^Android SDK version:\s*(\d+)")
RE_KERNEL = re.compile(r"^Kernel:\s*(.+)$")
RE_SERIAL = re.compile(r"androidboot\.serialno\s*=\s*\"([^\"]+)\"")
RE_HW = re.compile(r"androidboot\.hwversion\s*=\s*\"([^\"]+)\"")


@dataclass
class DeviceInfo:
    build: str = ""
    fingerprint: str = ""
    android_sdk: str = ""
    kernel: str = ""
    os_version: str = ""        # 澎湃OS 版本，从 fingerprint 提取
    codename: str = ""          # 机型代号（fuxi）
    serialno: str = ""
    hwversion: str = ""
    android_version: str = ""   # 从 fingerprint 的 sdk 段映射
    raw_bootconfig: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "build": self.build,
            "fingerprint": self.fingerprint,
            "android_sdk": self.android_sdk,
            "android_version": self.android_version,
            "os_version": self.os_version,
            "codename": self.codename,
            "model": codename_to_model(self.codename),
            "kernel": self.kernel,
            "serialno": self.serialno,
            "hwversion": self.hwversion,
        }


_ANDROID_MAP = {
    "13": "Android 13",
    "14": "Android 14",
    "15": "Android 15",
    "16": "Android 16",
}

# 常见小米/红米机型代号 -> 中文名（持续补充）
_CODENAME_MAP = {
    "fuxi": "小米13",
    "houji": "小米14",
    "shennong": "小米15",
    "mondrian": "小米13 Ultra",
    "ishtar": "小米13 Pro",
    "thor": "小米12 Pro",
    "zeus": "小米12S Ultra",
    "mayfly": "小米12S",
    "cupid": "小米12",
    "ingres": "小米11 Ultra",
    "venus": "小米11",
    "lisa": "小米11 Lite",
    "ruby": "Redmi K50",
    "ziyi": "Redmi K60",
    "corfu": "Redmi K70",
    "garnet": "Redmi Note 13 Pro+",
    "peridot": "Redmi Note 13 Pro",
}


def codename_to_model(codename: str) -> str:
    """fuxi -> '小米13'；未知代号原样返回。"""
    return _CODENAME_MAP.get(codename, codename)


def _parse_fingerprint(fp: str) -> tuple[str, str, str]:
    """'Xiaomi/fuxi/fuxi:16/BP2A.../OS3.0.308.0.WMCCNXM:user/release-keys'
    -> (codename, android_version, os_version)"""
    codename = ""
    android_ver = ""
    os_ver = ""
    if not fp:
        return codename, android_ver, os_ver
    parts = fp.split("/")
    if len(parts) >= 2:
        codename = parts[1]
    sdk_part = re.search(r":(\d{2})/", fp)
    if sdk_part:
        android_ver = _ANDROID_MAP.get(sdk_part.group(1), "Android " + sdk_part.group(1))
    os_part = re.search(r"/(OS[\w.]+):", fp)
    if os_part:
        os_ver = os_part.group(1)
    return codename, android_ver, os_ver


def analyze_device(archive: BugreportArchive) -> DeviceInfo:
    dev = DeviceInfo()
    main = archive.info.main_report_name
    if not main:
        return dev

    # 主报告头部（前 100 行足够覆盖 Build / fingerprint / kernel）
    with archive.open(main) as f:
        head = []
        for lineno, line in enumerate(f, start=1):
            if lineno > 120:
                break
            head.append(line.rstrip("\n"))

    for line in head:
        if m := RE_BUILD.match(line):
            dev.build = m.group(1).strip()
        elif m := RE_FINGERPRINT.match(line):
            dev.fingerprint = m.group(1).strip()
        elif m := RE_SDK.match(line):
            dev.android_sdk = m.group(1).strip()
        elif m := RE_KERNEL.match(line):
            dev.kernel = m.group(1).strip()[:200]

    if dev.fingerprint:
        dev.codename, dev.android_version, dev.os_version = _parse_fingerprint(
            dev.fingerprint
        )

    # bootconfig 段（在头部 BUILD 之后出现）
    bootconfig = [ln for ln in head if "androidboot." in ln]
    dev.raw_bootconfig = bootconfig
    for ln in bootconfig:
        if m := RE_SERIAL.search(ln):
            dev.serialno = m.group(1)
        elif m := RE_HW.search(ln):
            dev.hwversion = m.group(1)

    # 兜底：从 fingerprint 直接取 codename
    if not dev.codename and dev.fingerprint:
        dev.codename = dev.fingerprint.split("/")[1] if "/" in dev.fingerprint else ""
    return dev
