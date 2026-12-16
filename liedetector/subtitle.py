"""字幕解析：支持 .srt / .vtt / .txt。

.txt 没有时间轴，按句子平均分配到整段时长上。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

_TS = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


@dataclass
class Cue:
    """开发者：Mengxc"""
    start: float
    end: float
    text: str
    words: Optional[List[dict]] = field(default=None, repr=False)
    speaker: Optional[str] = field(default=None)

    @property
    def dur(self) -> float:
        return max(self.end - self.start, 1e-6)


def _sec(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def load(path: str, total_duration: float = 0.0) -> List[Cue]:
    ext = os.path.splitext(path)[1].lower()
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
        raw = f.read()

    if ext in (".srt", ".vtt", ".ass", ".ssa"):
        cues = _parse_timed(raw)
        if cues:
            return cues

    # 纯文本：按句号/问号/换行切句，平均分配时间
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    sents: List[str] = []
    for ln in lines:
        sents.extend([s.strip() for s in re.split(r"[。！？!?；;]", ln) if s.strip()])
    if not sents:
        return []
    total = total_duration if total_duration > 0 else len(sents) * 2.5
    step = total / len(sents)
    return [Cue(i * step, (i + 1) * step, s) for i, s in enumerate(sents)]


def _parse_timed(raw: str) -> List[Cue]:
    cues: List[Cue] = []
    block: List[str] = []
    for line in raw.splitlines() + [""]:
        if line.strip() == "":
            if block:
                m = _TS.search("\n".join(block))
                if m:
                    g = m.groups()
                    start = _sec(*g[0:4])
                    end = _sec(*g[4:8])
                    body = [b.strip() for b in block if not _TS.search(b)
                            and not b.strip().isdigit() and b.strip().upper() != "WEBVTT"]
                    text = " ".join(b for b in body if b)
                    text = re.sub(r"<[^>]+>", "", text).strip()
                    if text:
                        cues.append(Cue(start, end, text))
                block = []
        else:
            block.append(line)
    cues.sort(key=lambda c: c.start)
    return cues


def merge_text(cues: List[Cue]) -> str:
    return " ".join(c.text for c in cues)


def at(cues: List[Cue], t: float) -> str:
    """取某个时间点正在说的字幕文本。"""
    for c in cues:
        if c.start <= t < c.end:
            return c.text
    return ""
