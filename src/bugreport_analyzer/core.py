"""core.py - bugreport 压缩包关键文件定位与流式检索工具。

输入格式（手机自动生成，固定一种）：
    bugreport-<时间戳>.zip  —— 日志收集包，内含：
      - 内嵌完整 bugreport zip（bugreport-<机型> <时间>.zip，主报告 txt 在其中）
      - anr/、各 appLog 等
工具默认穿透内嵌 zip 读取主报告后做全部分析。

设计原则：
- 主报告可达数百 MB（样本 228MB / 219 万行），禁止整体读入内存，
  全部采用"逐行流式 + 行号定位 + 区间读取"的方式。
- 所有 grep 都返回 (行号, 行内容)，便于后续区间读取上下文。
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# 主报告 txt（位于内嵌的完整 bugreport zip 顶层）
MAIN_REPORT_PATTERN = re.compile(r"^bugreport-.*\.txt$")
# 内嵌的完整 bugreport zip（位于日志收集包顶层）
NESTED_ZIP_PATTERN = re.compile(r"^bugreport-.*\.zip$")
# 完整 bugreport zip 内 ANR 文件路径前缀
ANR_PREFIX = "FS/data/anr/"
BATTERY_STATS_PREFIX = "FS/data/miuilog/power/battery-stats/"


@dataclass
class ArchiveInfo:
    """压缩包内的关键文件定位结果。"""

    zip_path: Path
    main_report_name: str | None = None
    nested_zip_name: str | None = None
    anr_names: list[str] = field(default_factory=list)
    battery_stats_names: list[str] = field(default_factory=list)
    total_files: int = 0


class BugreportArchive:
    """打开手机端生成的 bugreport zip 并定位关键文件（不实际解压，直接流式读取）。"""

    def __init__(self, zip_path: str | os.PathLike):
        self.zip_path = Path(zip_path)
        if not self.zip_path.exists():
            raise FileNotFoundError(f"zip 不存在: {self.zip_path}")
        self._zf: zipfile.ZipFile | None = None
        self.info = self._locate()

    def _locate(self) -> ArchiveInfo:
        with zipfile.ZipFile(self.zip_path) as zf:
            names = zf.namelist()
        info = ArchiveInfo(zip_path=self.zip_path, total_files=len(names))
        for n in names:
            if n.endswith("/"):
                continue
            base = Path(n).name
            if info.nested_zip_name is None and NESTED_ZIP_PATTERN.match(base) and n.count("/") <= 1:
                info.nested_zip_name = n
            elif info.main_report_name is None and MAIN_REPORT_PATTERN.match(n):
                info.main_report_name = n
            elif n.startswith(ANR_PREFIX) and n.endswith(".txt"):
                info.anr_names.append(n)
            elif n.startswith(BATTERY_STATS_PREFIX):
                info.battery_stats_names.append(n)
        info.anr_names.sort()
        info.battery_stats_names.sort()
        return info

    def open_nested_zip(self) -> "BugreportArchive | None":
        """返回内嵌的完整 bugreport zip archive（主报告 txt 所在层）。

        内层 zip 提取到临时文件后打开，由调用方负责 close（会清理临时文件）。
        """
        if not self.info.nested_zip_name:
            return None
        import tempfile

        tmp_path = Path(tempfile.mktemp(suffix=".zip"))
        with self.zf.open(self.info.nested_zip_name) as src, open(tmp_path, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        try:
            inner = BugreportArchive(tmp_path)
            inner._tmp_path = tmp_path
            return inner
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    # ---------- 文件句柄 ----------
    @property
    def zf(self) -> zipfile.ZipFile:
        if self._zf is None:
            self._zf = zipfile.ZipFile(self.zip_path)
        return self._zf

    def open(self, name: str) -> io.TextIOWrapper:
        """以文本模式流式打开 zip 内文件。"""
        raw = self.zf.open(name)
        return io.TextIOWrapper(raw, encoding="utf-8", errors="replace")

    def close(self):
        if self._zf is not None:
            self._zf.close()
            self._zf = None
        tmp = getattr(self, "_tmp_path", None)
        if tmp is not None:
            Path(tmp).unlink(missing_ok=True)
            self._tmp_path = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- 流式检索工具 ----------
    @staticmethod
    def grep_lines(
        stream: io.TextIOBase,
        pattern: re.Pattern | str,
        limit: int | None = None,
    ) -> list[tuple[int, str]]:
        """流式返回所有匹配 (行号, 行)。line 从 1 开始。"""
        pat = re.compile(pattern) if isinstance(pattern, str) else pattern
        out: list[tuple[int, str]] = []
        for lineno, line in enumerate(stream, start=1):
            if pat.search(line):
                out.append((lineno, line.rstrip("\n")))
                if limit and len(out) >= limit:
                    break
        return out

    @staticmethod
    def read_range(
        stream: io.TextIOBase, start: int, end: int | None = None
    ) -> list[tuple[int, str]]:
        """读取 [start, end] 区间的行（含端点）。行号 1 起。"""
        out: list[tuple[int, str]] = []
        for lineno, line in enumerate(stream, start=1):
            if lineno < start:
                continue
            if end is not None and lineno > end:
                break
            out.append((lineno, line.rstrip("\n")))
        return out

    # ---------- 主报告便捷方法 ----------
    def grep_main(self, pattern: str, limit: int | None = None) -> list[tuple[int, str]]:
        if not self.info.main_report_name:
            return []
        with self.open(self.info.main_report_name) as f:
            return self.grep_lines(f, pattern, limit=limit)

    def read_main_range(self, start: int, end: int | None = None) -> list[tuple[int, str]]:
        if not self.info.main_report_name:
            return []
        with self.open(self.info.main_report_name) as f:
            return self.read_range(f, start, end)


def parse_relative_time(s: str) -> float | None:
    """解析 batterystats 相对时间，如 '+4h36m45s722ms' -> 秒。"""
    m = re.fullmatch(
        r"\+?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?(?:(\d+)ms)?", s.strip()
    )
    if not m:
        return None
    h, mi, sec, ms = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mi * 60 + sec + ms / 1000.0
