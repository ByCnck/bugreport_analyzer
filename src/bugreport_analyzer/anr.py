"""anr.py - ANR（应用无响应）统计模块。

数据源：zip 内 `FS/data/anr/*.txt`（temp_anr_*.txt / trace_* / anr_*）。
通过读取每个文件头部的 `Cmd line:` 或 `Subject:` 统计进程分布。
"""
from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field

from .core import BugreportArchive

RE_CMD = re.compile(r"^Cmd line:\s*(\S+)")
RE_SUBJECT = re.compile(r"^Subject:\s*(.+?)(?:\s+is not responding|\s+timed out|$)")
RE_ANR_IN = re.compile(r"ANR in\s+(\S+)")


@dataclass
class AnrFile:
    name: str
    process: str
    date: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "process": self.process, "date": self.date}


@dataclass
class AnrSummary:
    total: int = 0
    files: list[AnrFile] = field(default_factory=list)
    process_dist: list[tuple[str, int]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "top_processes": [
                {"process": p, "count": c} for p, c in self.process_dist[:15]
            ],
            "sample_files": [f.to_dict() for f in self.files[:10]],
        }


def _detect_process(head_lines: list[str]) -> str:
    for line in head_lines:
        if m := RE_CMD.match(line):
            return m.group(1)
        if m := RE_ANR_IN.search(line):
            return m.group(1)
        if m := RE_SUBJECT.match(line):
            # 输入事件超时格式： "Input dispatching timed out (xxx pkg/activity ...)"
            if "(" in m.group(1):
                inner = m.group(1).split("(", 1)[1]
                pkg = inner.strip().split("/")[0].split()[0]
                if pkg:
                    return pkg
            return m.group(1).strip().split()[0] if m.group(1).strip() else "unknown"
    return "unknown"


def _read_head(stream: io.TextIOBase, n: int = 25) -> list[str]:
    out = []
    for lineno, line in enumerate(stream, start=1):
        if lineno > n:
            break
        out.append(line.rstrip("\n"))
    return out


def analyze_anr(archive: BugreportArchive, limit: int = 500) -> AnrSummary:
    summary = AnrSummary()
    names = archive.info.anr_names
    if not names:
        return summary

    date_pat = re.compile(r"(\d{4}-\d{2}-\d{2})")
    for name in names[:limit]:
        try:
            with archive.open(name) as f:
                head = _read_head(f)
        except Exception:
            continue
        proc = _detect_process(head)
        dm = date_pat.search(name)
        date = dm.group(1) if dm else ""
        summary.files.append(AnrFile(name=name.split("/")[-1], process=proc, date=date))

    summary.total = len(summary.files)
    counter = Counter(f.process for f in summary.files)
    summary.process_dist = counter.most_common()
    return summary
