"""终端实时进度面板：把"分析到哪一步了"直接画在下面。

效果：
    多模态陈述可信度分析
    ──────────────────────────────────────────────
    总进度  ████████████░░░░░░░░  58%

    ✓ ① 读取视频      12.4s · 640×480 · 30fps · 有音轨
    ✓ ② 抽取音轨      16kHz 单声道 · 1.9 MB
    ⟳ ③ 画面分析      58%  已处理 214 帧 · 人脸检出 100%
    ○ ④ 语音韵律      —
    ○ ⑤ 语音转文字    —
    ○ ⑥ 文本特征      —
    ○ ⑦ 融合判定      —

非终端环境（重定向到文件）自动退化成逐行日志。
"""
from __future__ import annotations

import contextlib
import os
import shutil
import sys
import time
import unicodedata
from typing import Dict, List, Optional

_SYM = {"wait": "○", "run": "⟳", "done": "✓", "skip": "–", "fail": "✗"}
_SPIN = "|/-\\"


def _wlen(s: str) -> int:
    """显示宽度：中日韩全角字符算 2 列。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in s)


def _pad(s: str, width: int) -> str:
    return s + " " * max(width - _wlen(s), 1)


def _cut(s: str, width: int) -> str:
    out, w = [], 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if w + cw > width:
            break
        out.append(ch)
        w += cw
    return "".join(out)


def _enable_vt() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
            return True
    except Exception:
        pass
    return False


def bar(pct: float, width: int = 24) -> str:
    pct = max(0.0, min(1.0, pct))
    n = int(round(pct * width))
    return "█" * n + "░" * (width - n)


@contextlib.contextmanager
def quiet_stderr(enabled: bool = True):
    """临时把 stderr 丢进黑洞。

    MediaPipe / LiteRT 在 C++ 层直接往 stderr 打 INFO 日志，
    Python 的 logging 设置拦不住，会冲乱进度面板。
    异常仍然会正常抛出来（finally 里已恢复 stderr）。
    """
    if not enabled:
        yield
        return
    try:
        sys.stderr.flush()
        fd = sys.stderr.fileno()
        saved = os.dup(fd)
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, fd)
    except Exception:
        yield
        return
    try:
        yield
    finally:
        try:
            sys.stderr.flush()
            os.dup2(saved, fd)
            os.close(null)
            os.close(saved)
        except Exception:
            pass


class Stage:
    """开发者：Mengxc"""
    def __init__(self, key: str, title: str, hint: str = ""):
        self.key = key
        self.title = title
        self.status = "wait"
        self.pct = 0.0
        self.detail = hint
        self.summary = ""

    @property
    def line_detail(self) -> str:
        if self.status == "wait":
            return "—"
        if self.status == "run":
            if self.pct > 0:
                return f"{self.pct * 100:3.0f}%  {self.detail}".rstrip()
            return self.detail or "…"
        return self.summary or self.detail


class Panel:
    """开发者：Mengxc"""
    def __init__(self, stages: List[Stage], title: str = "多模态陈述可信度分析",
                 enabled: bool = True):
        self.stages = stages
        self.by_key: Dict[str, Stage] = {s.key: s for s in stages}
        self.title = title
        self.tty = enabled and sys.stdout.isatty()
        self.vt = _enable_vt() if self.tty else False
        self._drawn = 0
        self._t0 = time.time()
        self._spin_i = 0

    # ------------------------------------------------------------------
    def _width(self) -> int:
        try:
            return max(shutil.get_terminal_size((100, 24)).columns, 60)
        except Exception:
            return 100

    def _render_lines(self) -> List[str]:
        w = self._width()
        total = sum(1 for s in self.stages if s.status in ("done", "skip")) / max(len(self.stages), 1)
        run = [s for s in self.stages if s.status == "run"]
        if run:
            total = (sum(1 for s in self.stages if s.status in ("done", "skip"))
                     + run[0].pct) / max(len(self.stages), 1)
        lines = [
            f" {self.title}",
            " " + "─" * (w - 2),
            f" 总进度  {bar(total)}  {total * 100:3.0f}%",
            "",
        ]
        for i, s in enumerate(self.stages, 1):
            sym = _SYM[s.status]
            if s.status == "run":
                sym = _SPIN[self._spin_i % len(_SPIN)]
            head = _pad(f" {sym} {i}·{s.title}", 26)
            lines.append(_cut(head + s.line_detail, w))
        return lines

    def _draw(self):
        if not self.tty:
            return
        lines = self._render_lines()
        if self.vt:
            if self._drawn:
                sys.stdout.write(f"\033[{self._drawn}A")
            for ln in lines:
                sys.stdout.write("\033[2K" + ln + "\n")
            self._drawn = len(lines)
        else:
            # 没有 VT 支持：只重画最后一行
            sys.stdout.write("\r" + lines[-1][:self._width() - 1])
        sys.stdout.flush()

    # ------------------------------------------------------------------
    def start(self):
        if self.tty:
            print()
            self._draw()

    def update(self, key: str, pct: Optional[float] = None, detail: Optional[str] = None):
        s = self.by_key[key]
        if s.status == "wait":
            s.status = "run"
        if pct is not None:
            s.pct = max(0.0, min(1.0, pct))
        if detail is not None:
            s.detail = detail
        self._spin_i += 1
        if self.tty:
            self._draw()
        elif detail and self._spin_i % 20 == 0:
            print(f"  {s.title} … {detail}")

    def done(self, key: str, summary: str = ""):
        s = self.by_key[key]
        s.status = "done"
        s.pct = 1.0
        s.summary = summary
        if self.tty:
            self._draw()
        else:
            print(f"  ✓ {s.title}  {summary}")

    def skip(self, key: str, reason: str = ""):
        s = self.by_key[key]
        s.status = "skip"
        s.summary = reason or "跳过"
        if self.tty:
            self._draw()
        else:
            print(f"  – {s.title}  {s.summary}")

    def fail(self, key: str, reason: str = ""):
        s = self.by_key[key]
        s.status = "fail"
        s.summary = reason or "失败"
        if self.tty:
            self._draw()
        else:
            print(f"  ✗ {s.title}  {s.summary}")

    def finish(self):
        if self.tty:
            self._draw()
            print(f"\n 用时 {time.time() - self._t0:.1f}s\n")
