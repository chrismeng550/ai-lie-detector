"""GUI 自绘控件：指针仪表、通道卡片、时间轴。

纯 Tkinter Canvas 实现，不依赖任何第三方 UI 库。
"""
from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, List, Optional, Sequence, Tuple

# ---------------- 配色（深色，对齐参考图） ----------------
BG = "#0a0e13"
PANEL = "#111821"
PANEL2 = "#0d131b"
BORDER = "#1c2733"
TRACK = "#182230"
TEXT = "#e6edf3"
MUTED = "#738294"
DIM = "#4a5666"

CYAN = "#22d3ee"
GREEN = "#34d399"
LIME = "#a3e635"
AMBER = "#fbbf24"
ORANGE = "#fb923c"
RED = "#f87171"

ZONES = [(35, GREEN), (55, LIME), (70, AMBER), (101, RED)]
ZONE_DARK = [(35, "#123629"), (55, "#2b3818"), (70, "#453213"), (101, "#481d1d")]

_FONTS: dict = {}
_FAMILY = "Microsoft YaHei UI"


def init_fonts(root: tk.Misc) -> None:
    """挑一个系统里确实存在的中文字体。"""
    global _FAMILY
    try:
        fams = set(tkfont.families(root))
        for cand in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
                     "Noto Sans CJK SC", "SimHei", "Segoe UI"):
            if cand in fams:
                _FAMILY = cand
                break
    except Exception:
        pass


def font(size: int, bold: bool = False):
    key = (size, bold)
    if key not in _FONTS:
        _FONTS[key] = (_FAMILY, size, "bold" if bold else "normal")
    return _FONTS[key]


def level_of(v: float) -> str:
    for th, lv in ((35, "低"), (55, "中低"), (70, "中高"), (101, "高")):
        if v < th:
            return lv
    return "高"


def color_of(v: float) -> str:
    for th, c in ZONES:
        if v < th:
            return c
    return RED


def _ok(v) -> bool:
    return v is not None and v == v


# ======================================================================
class Gauge(tk.Canvas):
    """带指针的圆弧仪表，0~100。
    开发者：Mengxc
    """

    def __init__(self, master, width: int = 300, height: int = 236,
                 title: str = "综合可疑度", **kw):
        super().__init__(master, width=width, height=height, bg=PANEL,
                         highlightthickness=0, bd=0, **kw)
        self.W, self.H = width, height
        self.title = title
        self._last = None
        self._layout()
        self._build()
        self.bind("<Configure>", self._on_cfg)

    def _layout(self):
        self.cx = self.W / 2.0
        self.cy = self.H * 0.50
        self.R = min(self.W * 0.28, self.H * 0.32)

    def _on_cfg(self, e):
        if abs(e.width - self.W) < 3 and abs(e.height - self.H) < 3:
            return
        self.W, self.H = e.width, e.height
        self._layout()
        self.delete("all")
        self._build()
        self.set(self._last)

    # 角度：150° 起，逆时针扫 240°（Tk 逆时针为正，所以 150 → 390）
    def _ang(self, v: float) -> float:
        return 150.0 + 240.0 * max(0.0, min(1.0, v / 100.0))

    def _pt(self, ang: float, r: float) -> Tuple[float, float]:
        a = math.radians(ang)
        return self.cx + r * math.cos(a), self.cy - r * math.sin(a)

    def _arc(self, a0: float, a1: float, r: float, **kw):
        return self.create_arc(self.cx - r, self.cy - r, self.cx + r, self.cy + r,
                               start=a0, extent=max(a1 - a0, 0.1), style=tk.ARC, **kw)

    def _build(self):
        w = 14
        self.create_text(self.cx, 18, text=self.title, fill=MUTED, font=font(10))
        self._arc(150, 390, self.R, outline=TRACK, width=w)
        prev = 0.0
        for th, col in ZONE_DARK:
            self._arc(self._ang(prev), self._ang(min(th, 100)), self.R, outline=col, width=w)
            prev = th
        for v in range(0, 101, 5):
            a = self._ang(v)
            x0, y0 = self._pt(a, self.R - (17 if v % 10 == 0 else 13))
            x1, y1 = self._pt(a, self.R - 9)
            self.create_line(x0, y0, x1, y1, fill="#5f6f82" if v % 10 == 0 else DIM,
                             width=1.6 if v % 10 == 0 else 1)
        for v in (0, 25, 50, 75, 100):
            x, y = self._pt(self._ang(v), self.R + 16)
            self.create_text(x, y, text=str(v), fill=DIM, font=font(8))

        self._arc_dyn = self._arc(150, 150.1, self.R, outline=GREEN, width=w,
                                  state="hidden")
        self._needle = self.create_line(self.cx, self.cy, self.cx, self.cy - 60,
                                        fill=TEXT, width=3, capstyle=tk.ROUND)
        self.create_oval(self.cx - 6, self.cy - 6, self.cx + 6, self.cy + 6,
                         fill=PANEL2, outline="#415061", width=2)
        self._val_txt = self.create_text(self.cx, self.cy + self.R * 0.30, text="—",
                                         fill=MUTED, font=font(28, True))
        self._lvl_txt = self.create_text(self.cx, self.cy + self.R * 0.62, text="等待分析",
                                         fill=MUTED, font=font(9))

    def set(self, value: Optional[float], level: Optional[str] = None):
        self._last = value
        if not _ok(value):
            self.itemconfigure(self._val_txt, text="—", fill=MUTED)
            self.itemconfigure(self._lvl_txt, text="无数据", fill=MUTED)
            self.coords(self._needle, self.cx, self.cy, self.cx, self.cy - 18)
            self.itemconfigure(self._needle, fill=DIM)
            self.itemconfigure(self._arc_dyn, state="hidden")
            return
        v = max(0.0, min(100.0, float(value)))
        col = color_of(v)
        ang = self._ang(v)
        self.coords(self._needle, self.cx, self.cy, *self._pt(ang, self.R - 18))
        self.itemconfigure(self._needle, fill=col)
        if v <= 0.5:
            self.itemconfigure(self._arc_dyn, state="hidden")
        else:
            self.itemconfigure(self._arc_dyn, state="normal", outline=col,
                               extent=240.0 * v / 100.0)
        self.itemconfigure(self._val_txt, text=f"{v:.0f}", fill=col)
        self.itemconfigure(self._lvl_txt, text=f"可疑度 {level or level_of(v)}", fill=MUTED)


# ======================================================================
class ChannelCard(tk.Frame):
    """单通道卡片：标题 + 权重 + 当前值 + LED 条 + 全程曲线。
    开发者：Mengxc
    """

    def __init__(self, master, title: str, weight: str, accent: str,
                 width: int = 252, height: int = 236):
        super().__init__(master, bg=PANEL, highlightthickness=1,
                         highlightbackground=BORDER)
        self.W, self.H = width, height
        self.accent = accent
        self.title = title
        self.weight = weight
        self.cv = tk.Canvas(self, width=width, height=height, bg=PANEL,
                            highlightthickness=0, bd=0)
        self.cv.pack()
        self.series: List[Optional[float]] = []
        self.duration = 1.0
        self._seg = 22
        self._build()

    def _build(self):
        c = self.cv
        c.create_text(16, 24, text=self.title, fill=TEXT, font=font(11, True), anchor="w")
        c.create_text(16 + 78, 25, text=self.weight, fill=DIM, font=font(9), anchor="w")
        c.create_oval(self.W - 26, 19, self.W - 16, 29, fill=self.accent, outline="")
        self._val = c.create_text(16, 66, text="—", fill=TEXT, font=font(30, True), anchor="w")
        c.create_text(86, 76, text="/100", fill=DIM, font=font(9), anchor="w")

        x0, x1, y = 16, self.W - 16, 104
        seg_w = (x1 - x0) / self._seg
        self._leds = []
        for i in range(self._seg):
            self._leds.append(c.create_rectangle(
                x0 + i * seg_w + 1.2, y, x0 + (i + 1) * seg_w - 1.2, y + 7,
                fill="#1b2531", outline=""))

        top, bot = 132, self.H - 34
        self._box = (16, top, self.W - 16, bot)
        c.create_line(16, bot, self.W - 16, bot, fill=BORDER)
        c.create_line(16, top, self.W - 16, top, fill="#161f2a")
        self._cursor = c.create_line(0, top - 6, 0, bot + 6, fill="#33455a", dash=(3, 2))
        self._mark = c.create_oval(0, 0, 0, 0, fill=self.accent, outline=PANEL, width=2)
        self._hint = c.create_text(self.W - 16, self.H - 16, text="等待数据", fill=DIM,
                                   font=font(8), anchor="e")

    # ------------------------------------------------------------------
    def set_series(self, series: Sequence[Optional[float]], duration: float):
        self.series = list(series)
        self.duration = max(duration, 1e-6)
        self._redraw_spark(None)

    def _redraw_spark(self, cur_t: Optional[float]):
        c = self.cv
        c.delete("sparkseg")
        x0, y0, x1, y1 = self._box
        n = len(self.series)
        if n == 0 or all(not _ok(v) for v in self.series):
            c.itemconfigure(self._hint, text="无数据")
            c.itemconfigure(self._mark, state="hidden")
            c.itemconfigure(self._cursor, state="hidden")
            return
        c.itemconfigure(self._hint, text="")

        segs, cur = [], []
        for i, v in enumerate(self.series):
            if not _ok(v):
                if len(cur) > 1:
                    segs.append(cur)
                cur = []
                continue
            x = x0 + (i + 0.5) / n * (x1 - x0)
            y = y1 - max(0.0, min(100.0, float(v))) / 100.0 * (y1 - y0)
            cur.append((x, y))
        if len(cur) > 1:
            segs.append(cur)
        for s in segs:
            c.create_line(*[v for p in s for v in p], fill=self.accent,
                          width=1.8, tags="sparkseg")

        if cur_t is None:
            c.itemconfigure(self._mark, state="hidden")
            c.itemconfigure(self._cursor, state="hidden")
            return
        i = min(int(cur_t / self.duration * n), n - 1)
        i = max(i, 0)
        x = x0 + (i + 0.5) / n * (x1 - x0)
        c.coords(self._cursor, x, y0 - 6, x, y1 + 6)
        c.itemconfigure(self._cursor, state="normal")
        v = self.series[i] if 0 <= i < n else None
        if _ok(v):
            y = y1 - max(0.0, min(100.0, float(v))) / 100.0 * (y1 - y0)
            c.coords(self._mark, x - 4, y - 4, x + 4, y + 4)
            c.itemconfigure(self._mark, state="normal")
        else:
            c.itemconfigure(self._mark, state="hidden")

    def set(self, value: Optional[float], cur_t: Optional[float] = None):
        c = self.cv
        if not _ok(value):
            c.itemconfigure(self._val, text="—", fill=DIM)
            for r in self._leds:
                c.itemconfigure(r, fill="#1b2531")
        else:
            v = max(0.0, min(100.0, float(value)))
            col = color_of(v)
            c.itemconfigure(self._val, text=f"{v:.0f}", fill=col)
            lit = int(round(v / 100.0 * self._seg))
            for i, r in enumerate(self._leds):
                c.itemconfigure(r, fill=col if i < lit else "#1b2531")
        self._redraw_spark(cur_t)


# ======================================================================
class Scrubber(tk.Canvas):
    """时间轴：每个窗口一个色块，可点击/拖动跳转。
    开发者：Mengxc
    """

    def __init__(self, master, height: int = 38,
                 on_seek: Optional[Callable[[float], None]] = None):
        super().__init__(master, height=height, bg=BG, highlightthickness=0, bd=0)
        self.H = height
        self.on_seek = on_seek
        self.duration = 1.0
        self.windows: List[Tuple[float, float, float]] = []
        self.cur_t = 0.0
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._click)
        self.bind("<B1-Motion>", self._click)

    def set_data(self, duration: float, windows: Sequence[Tuple[float, float, float]]):
        self.duration = max(duration, 1e-6)
        self.windows = list(windows)
        self.redraw()

    def _pad(self) -> float:
        return 10.0

    def _x(self, t: float) -> float:
        w = max(self.winfo_width(), 10)
        return self._pad() + t / self.duration * (w - 2 * self._pad())

    def _t(self, x: float) -> float:
        w = max(self.winfo_width(), 10)
        return max(0.0, min(self.duration, (x - self._pad()) / (w - 2 * self._pad()) * self.duration))

    def _click(self, e):
        if self.on_seek and self.windows:
            self.on_seek(self._t(e.x))

    def set_time(self, t: float):
        self.cur_t = t
        self._draw_playhead()

    def redraw(self):
        self.delete("all")
        w = max(self.winfo_width(), 10)
        y0, y1 = 10, 28
        self.create_rectangle(self._pad(), y0, w - self._pad(), y1,
                              fill=PANEL, outline="")
        for t0, t1, sc in self.windows:
            xa, xb = self._x(t0) + 1, self._x(t1) - 1
            if xb - xa < 1:
                continue
            self.create_rectangle(xa, y0, xb, y1, fill=color_of(sc), outline="")
        self._draw_playhead()

    def _draw_playhead(self):
        self.delete("ph")
        if not self.windows:
            return
        x = self._x(self.cur_t)
        self.create_line(x, 5, x, self.H - 5, fill=TEXT, width=2, tags="ph")
        self.create_polygon(x - 5, 3, x + 5, 3, x, 10, fill=TEXT, outline="", tags="ph")
