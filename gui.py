"""AI 陈述分析 · 图形界面（Tkinter）。

流程：选视频 -> 分析（带步骤进度）-> 回放，视频下方实时显示
      「综合可疑度」指针 + 画面/声音/文字三张通道卡片。

启动：双击 run_gui.bat，或  .venv\\Scripts\\python gui.py
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2
from PIL import Image, ImageTk

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from liedetector import gui_widgets as W                      # noqa: E402
from liedetector.gui_widgets import (BG, BORDER, CYAN, DIM, GREEN,   # noqa: E402
                                     LIME, MUTED, PANEL, PANEL2, RED,
                                     TEXT, AMBER, ChannelCard, Gauge,
                                     Scrubber, color_of, font, init_fonts,
                                     level_of)
from liedetector.audio_player import Player                 # noqa: E402
from liedetector.overlay import MESH_GROUP_POS, MESH_SUBSET   # noqa: E402
from liedetector.pipeline import STAGES, run_statement        # noqa: E402

APP_W, APP_H = 1180, 860
VIDEO_MAX_W, VIDEO_MAX_H = 1120, 400


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


class VolumeSlider(tk.Canvas):
    """音量滑块（0~100），深色风格，支持点击与拖动。
    开发者：Mengxc
    """

    def __init__(self, master, value: float = 80, on_change=None,
                 width: int = 108, height: int = 22):
        super().__init__(master, width=width, height=height, bg=BG,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._vw, self._vh = width, height
        self._value = float(value)
        self._on_change = on_change
        self._enabled = True
        cy = height // 2
        self._track = self.create_line(8, cy, width - 8, cy, width=4,
                                       capstyle="round", fill="#1b2733")
        self._fill = self.create_line(8, cy, 8, cy, width=4,
                                      capstyle="round", fill=CYAN)
        self._knob = self.create_oval(0, 0, 0, 0, fill="#dff8fd",
                                      outline=CYAN, width=2)
        self._redraw()
        self.bind("<Button-1>", self._on_drag)
        self.bind("<B1-Motion>", self._on_drag)

    def _redraw(self):
        x0, x1 = 8, self._vw - 8
        x = x0 + (x1 - x0) * self._value / 100.0
        cy = self._vh // 2
        self.coords(self._fill, x0, cy, max(x, x0 + 0.1), cy)
        self.coords(self._knob, x - 6, cy - 6, x + 6, cy + 6)
        if self._enabled:
            self.itemconfigure(self._fill, fill=CYAN)
            self.itemconfigure(self._knob, fill="#dff8fd", outline=CYAN)
        else:
            self.itemconfigure(self._fill, fill="#33404f")
            self.itemconfigure(self._knob, fill="#4b5a6b", outline="#33404f")

    def _on_drag(self, e):
        if not self._enabled:
            return
        x0, x1 = 8, self._vw - 8
        x = max(x0, min(x1, e.x))
        self.set_value((x - x0) / (x1 - x0) * 100.0, notify=True)

    def set_value(self, v: float, notify: bool = False):
        self._value = max(0.0, min(100.0, float(v)))
        self._redraw()
        if notify and self._on_change:
            self._on_change(self._value)

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._redraw()


class App(tk.Frame):
    """陈述分析页面。既可嵌入主程序，也可独立运行（main()）。
    开发者：Mengxc
    """

    # ------------------------------------------------------------------
    def __init__(self, master=None, standalone: bool = False):
        super().__init__(master)
        self.standalone = standalone
        self.configure(bg=BG)
        init_fonts(self)

        self.video_path: str | None = None
        self.sub_path: str | None = None
        self.asr_var = tk.StringVar(value="small")
        self.use_asr_var = tk.BooleanVar(value=True)
        self.diarize_var = tk.BooleanVar(value=False)
        self.lipmotion_var = tk.BooleanVar(value=False)

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.worker: threading.Thread | None = None
        self.out: dict | None = None
        self.res = None
        self.vres = None
        self.stage_state = {k: {"status": "wait", "detail": "", "pct": 0.0} for k, _ in STAGES}

        # 回放
        self.cap: cv2.VideoCapture | None = None
        self.fps = 25.0
        self.n_frames = 0
        self.duration = 1.0
        self.cur_idx = 0
        self.playing = False
        self.speed = 1.0
        self._t0 = 0.0
        self._start_idx = 0
        self._photo = None
        self.disp_w = self.disp_h = 0
        self.cur_win = -1

        # 音频回放 + 字幕
        self.player = Player()
        self.player.set_volume(0.8)
        self.cues: list = []
        self._sub_key = None

        self._build_ui()
        # 内嵌到主窗口时由主窗口统一处理关闭；独立运行时单独绑定
        self.bind("<space>", lambda e: self._toggle_play())
        self.bind("<Left>", lambda e: self._seek_rel(-2))
        self.bind("<Right>", lambda e: self._seek_rel(2))
        self.after(60, self._poll_queue)

    # ==================================================================
    # 界面搭建
    # ==================================================================
    def _build_ui(self):
        self._build_topbar()

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(10, 12))

        # ---------- 视频区 ----------
        self.stage = tk.Frame(body, bg="#05070a", highlightthickness=1,
                              highlightbackground=BORDER)
        self.stage.pack(fill="x")
        self.stage.pack_propagate(False)
        self.stage.configure(height=VIDEO_MAX_H + 2)

        self.vcanvas = tk.Canvas(self.stage, bg="#05070a", highlightthickness=0, bd=0)
        self.vcanvas.place(relx=0.5, rely=0.5, anchor="center",
                           width=VIDEO_MAX_W, height=VIDEO_MAX_H)
        self._img_item = self.vcanvas.create_image(VIDEO_MAX_W // 2, VIDEO_MAX_H // 2,
                                                   anchor="center")
        self._hud_bg = self.vcanvas.create_rectangle(14, 14, 150, 52, fill="#0d131b",
                                                     outline="", state="hidden")
        self._hud_tx = self.vcanvas.create_text(24, 26, text="", anchor="w",
                                                fill=TEXT, font=font(10), state="hidden")
        self._hud_v = self.vcanvas.create_text(24, 41, text="", anchor="w",
                                               fill=CYAN, font=font(11, True), state="hidden")
        self._idle_txt = self.vcanvas.create_text(
            VIDEO_MAX_W // 2, VIDEO_MAX_H // 2 - 16,
            text="选择一段视频，点击右上角「开始分析」", fill="#4b5a6b", font=font(13))
        self._idle_sub = self.vcanvas.create_text(
            VIDEO_MAX_W // 2, VIDEO_MAX_H // 2 + 18,
            text="支持 mp4 / mov / mkv；有同名 .srt 字幕会自动使用",
            fill="#33404f", font=font(10))

        # ---------- 字幕叠加层（画在最上层） ----------
        self._sub_bg = self.vcanvas.create_rectangle(
            0, 0, 0, 0, fill="#070b10", outline="", state="hidden")
        self._sub_tx = self.vcanvas.create_text(
            VIDEO_MAX_W // 2, VIDEO_MAX_H - 30, text="", width=VIDEO_MAX_W - 120,
            anchor="s", justify="center", fill="#f5f9fc", font=font(12, True),
            state="hidden")

        # ---------- 分析进度面板（盖在视频区上） ----------
        self.apanel = tk.Frame(self.stage, bg="#080c11")
        self._ap_title = tk.Label(self.apanel, text="", bg="#080c11", fg=TEXT, font=font(13, True))
        self._ap_title.pack(pady=(26, 4))
        self._ap_sub = tk.Label(self.apanel, text="", bg="#080c11", fg=MUTED, font=font(9))
        self._ap_sub.pack()
        self._ap_bar = tk.Canvas(self.apanel, width=560, height=12, bg="#080c11",
                                 highlightthickness=0, bd=0)
        self._ap_bar.pack(pady=(14, 16))
        self._ap_bar_bg = self._ap_bar.create_rectangle(0, 2, 560, 10, fill="#16202b", outline="")
        self._ap_bar_fg = self._ap_bar.create_rectangle(0, 2, 0, 10, fill=CYAN, outline="")
        self._ap_rows = tk.Frame(self.apanel, bg="#080c11")
        self._ap_rows.pack()
        self._ap_labels = []
        for i, (k, t) in enumerate(STAGES):
            sym = tk.Label(self._ap_rows, text="○", bg="#080c11", fg=DIM, font=font(11),
                           width=2)
            ttl = tk.Label(self._ap_rows, text=t, bg="#080c11", fg="#93a3b5", font=font(10),
                           width=12, anchor="w")
            det = tk.Label(self._ap_rows, text="—", bg="#080c11", fg=DIM, font=font(10),
                           width=46, anchor="w")
            sym.grid(row=i, column=0, pady=2, sticky="w")
            ttl.grid(row=i, column=1, pady=2, sticky="w")
            det.grid(row=i, column=2, pady=2, sticky="w", padx=(6, 0))
            self._ap_labels.append((k, sym, ttl, det))

        # ---------- 信息条 ----------
        strip = tk.Frame(body, bg=BG)
        strip.pack(fill="x", pady=(8, 2))
        self.btn_play = tk.Button(strip, text="▶ 播放", command=self._toggle_play,
                                  bg=CYAN, fg="#04202a", activebackground="#67e8f9",
                                  activeforeground="#04202a", bd=0, relief="flat",
                                  font=font(10, True), padx=12, cursor="hand2")
        self.btn_play.pack(side="left", padx=(0, 10))
        self.lb_time = tk.Label(strip, text="00:00.0 / 00:00.0", bg=BG, fg=TEXT, font=font(10, True))
        self.lb_time.pack(side="left")
        self.lb_win = tk.Label(strip, text="", bg=BG, fg=MUTED, font=font(10))
        self.lb_win.pack(side="left", padx=(14, 0))

        # 音量控制
        tk.Label(strip, text="音量", bg=BG, fg=MUTED, font=font(9)).pack(
            side="left", padx=(18, 4))
        self.vol_slider = VolumeSlider(strip, value=80, on_change=self._on_volume)
        self.vol_slider.pack(side="left")
        self.lb_vol = tk.Label(strip, text="80%", bg=BG, fg="#9fb0c2",
                               font=font(9), width=5, anchor="w")
        self.lb_vol.pack(side="left", padx=(4, 0))

        # 字幕开关
        self.show_sub_var = tk.BooleanVar(value=True)
        tk.Checkbutton(strip, text="显示字幕", variable=self.show_sub_var,
                       command=self._refresh_subtitle, bg=BG, fg="#9fb0c2",
                       activebackground=BG, activeforeground=TEXT,
                       selectcolor="#1b2531", highlightthickness=0, bd=0,
                       font=font(9)).pack(side="left", padx=(12, 0))

        self.lb_reason = tk.Label(strip, text="", bg=BG, fg="#9fb0c2", font=font(10), anchor="e")
        self.lb_reason.pack(side="right")

        # ---------- 时间轴 ----------
        self.scrub = Scrubber(body, on_seek=self._seek_to)
        self.scrub.pack(fill="x", pady=(2, 8))

        # ---------- 仪表盘 ----------
        dash = tk.Frame(body, bg=BG)
        dash.pack(fill="x")
        self.card_vis = ChannelCard(dash, "画面", "40%", CYAN)
        self.card_pro = ChannelCard(dash, "声音", "35%", LIME)
        self.card_txt = ChannelCard(dash, "文字", "25%", AMBER)
        for c in (self.card_vis, self.card_pro, self.card_txt):
            c.pack(side="left", padx=(0, 10))
        self.gauge_wrap = tk.Frame(dash, bg=PANEL, highlightthickness=1,
                                   highlightbackground=BORDER)
        self.gauge_wrap.pack(side="left", fill="both", expand=True)
        self.gauge = Gauge(self.gauge_wrap, width=300, height=236)
        self.gauge.pack(fill="both", expand=True)

    def _build_topbar(self):
        bar = tk.Frame(self, bg=PANEL, height=56)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        tk.Label(bar, text="AI 陈述分析", bg=PANEL, fg=TEXT, font=font(13, True)).pack(
            side="left", padx=(16, 8), pady=14)
        tk.Label(bar, text="多模态 · 画面 / 语音 / 文字", bg=PANEL, fg=DIM,
                 font=font(9)).pack(side="left", pady=18)

        self.btn_report = self._btn(bar, "打开报告", self._open_report, primary=False)
        self.btn_report.pack(side="right", padx=(0, 14), pady=11)
        self.btn_run = self._btn(bar, "开始分析", self._start, primary=True)
        self.btn_run.pack(side="right", padx=(0, 8), pady=11)

        # 右半区：选项
        opt = tk.Frame(bar, bg=PANEL)
        opt.pack(side="right", padx=(0, 18))
        tk.Checkbutton(opt, text="语音识别", variable=self.use_asr_var, bg=PANEL, fg="#9fb0c2",
                       activebackground=PANEL, activeforeground=TEXT, selectcolor="#1b2531",
                       highlightthickness=0, bd=0, font=font(9)).pack(side="right", padx=(6, 0))
        tk.Checkbutton(opt, text="说话人分离", variable=self.diarize_var, bg=PANEL, fg="#9fb0c2",
                       activebackground=PANEL, activeforeground=TEXT, selectcolor="#1b2531",
                       highlightthickness=0, bd=0, font=font(9)).pack(side="right", padx=(6, 0))
        tk.Checkbutton(opt, text="嘴动检测", variable=self.lipmotion_var, bg=PANEL, fg="#9fb0c2",
                       activebackground=PANEL, activeforeground=TEXT, selectcolor="#1b2531",
                       highlightthickness=0, bd=0, font=font(9)).pack(side="right", padx=(6, 0))
        cb = ttk.Combobox(opt, textvariable=self.asr_var, values=("tiny", "base", "small", "medium"),
                          width=7, state="readonly", font=font(9))
        cb.pack(side="right")
        self.lb_sub = tk.Label(opt, text="字幕：无", bg=PANEL, fg=DIM, font=font(9))
        self.lb_sub.pack(side="right", padx=(0, 16))
        self._btn(opt, "选字幕", self._pick_sub, primary=False, small=True).pack(side="right", padx=(0, 6))

        # 左半区：文件
        left = tk.Frame(bar, bg=PANEL)
        left.pack(side="left", padx=(18, 0))
        self.lb_file = tk.Label(left, text="未选择视频", bg=PANEL, fg="#9fb0c2", font=font(9))
        self.lb_file.pack(side="left", padx=(0, 10))
        self._btn(left, "选择视频", self._pick_video, primary=False, small=True).pack(side="left")

    def _btn(self, parent, text, cmd, primary=False, small=False):
        bg = CYAN if primary else "#18222e"
        fg = "#04202a" if primary else "#c7d3e0"
        hover = "#67e8f9" if primary else "#22303f"
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg,
                      activebackground=hover, activeforeground=fg,
                      relief="flat", bd=0, highlightthickness=0,
                      font=font(9 if small else 10, primary),
                      padx=10 if small else 18, pady=3 if small else 7,
                      cursor="hand2")
        b.bind("<Enter>", lambda e: b.configure(bg=hover) if b["state"] != "disabled" else None)
        b.bind("<Leave>", lambda e: b.configure(bg=bg) if b["state"] != "disabled" else None)
        return b

    # ==================================================================
    # 选择文件
    # ==================================================================
    def _pick_video(self):
        p = filedialog.askopenfilename(
            title="选择视频",
            filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi *.m4v *.flv *.webm"), ("所有文件", "*.*")])
        if not p:
            return
        self.video_path = p
        self.lb_file.configure(text=os.path.basename(p), fg=TEXT)
        # 自动发现同名字幕
        stem = os.path.splitext(p)[0]
        sub = None
        for ext in (".srt", ".vtt"):
            if os.path.isfile(stem + ext):
                sub = stem + ext
                break
        self.sub_path = sub
        self.lb_sub.configure(text=f"字幕：{os.path.basename(sub)}" if sub else "字幕：无（将用语音识别）",
                              fg="#8fd3a0" if sub else DIM)
        self._show_idle(f"已选择：{os.path.basename(p)}", "点击右上角「开始分析」")

    def _pick_sub(self):
        p = filedialog.askopenfilename(
            title="选择字幕", filetypes=[("字幕文件", "*.srt *.vtt *.txt"), ("所有文件", "*.*")])
        if p:
            self.sub_path = p
            self.lb_sub.configure(text=f"字幕：{os.path.basename(p)}", fg="#8fd3a0")

    # ==================================================================
    # 分析
    # ==================================================================
    def _start(self):
        if self.worker and self.worker.is_alive():
            return
        if not self.video_path or not os.path.isfile(self.video_path):
            messagebox.showinfo("提示", "请先选择一段视频")
            return
        self._stop_play()
        self.player.stop()
        self.player.unload()
        self.cues = []
        self._hide_subtitle()
        self.vol_slider.set_enabled(False)
        self.lb_vol.configure(text="—", fg=DIM)
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.out = None
        self.btn_run.configure(state="disabled", bg="#1b2531", fg=DIM)
        self.btn_report.configure(state="disabled")

        # 重置面板
        for k, sym, ttl, det in self._ap_labels:
            sym.configure(text="○", fg=DIM)
            ttl.configure(fg="#93a3b5")
            det.configure(text="—", fg=DIM)
        self.stage_state = {k: {"status": "wait", "detail": "", "pct": 0.0} for k, _ in STAGES}
        self._ap_title.configure(text=f"正在分析：{os.path.basename(self.video_path)}")
        self._ap_sub.configure(text="正在读取视频信息 …")
        self._ap_bar.coords(self._ap_bar_fg, 0, 2, 0, 10)

        self.vcanvas.place_forget()
        self.vcanvas.itemconfigure(self._idle_txt, state="hidden")
        self.vcanvas.itemconfigure(self._idle_sub, state="hidden")
        self.apanel.place(relx=0.5, rely=0.5, anchor="center", width=VIDEO_MAX_W, height=VIDEO_MAX_H)

        out_dir = os.path.join(ROOT, "output", "gui_" + time.strftime("%Y%m%d_%H%M%S"))
        use_asr = True if self.use_asr_var.get() else False
        args = dict(subtitle_path=self.sub_path, use_asr=use_asr, asr_model=self.asr_var.get(),
                    window=2.0, calib=8.0, out_dir=out_dir, capture_mesh=True, cb=self._cb,
                    diarize=bool(self.diarize_var.get()),
                    lipmotion=bool(self.lipmotion_var.get()))
        self.worker = threading.Thread(target=self._work, args=(self.video_path, args), daemon=True)
        self.worker.start()

    def _work(self, video, args):
        try:
            out = run_statement(video, **args)
            self.q.put(("done", out))
        except Exception as e:  # noqa: BLE001
            self.q.put(("error", str(e)))

    def _cb(self, key, event, data):
        self.q.put(("stage", key, event, data))

    # ------------------------------------------------------------------
    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "stage":
                    self._on_stage(msg[1], msg[2], msg[3])
                elif kind == "done":
                    self._on_done(msg[1])
                elif kind == "error":
                    self._on_error(msg[1])
        except queue.Empty:
            pass
        self.after(60, self._poll_queue)

    _SYM = {"wait": "○", "run": "⟳", "done": "✓", "skip": "–", "fail": "✗"}
    _COL = {"wait": DIM, "run": CYAN, "done": GREEN, "skip": "#6b7a8c", "fail": RED}

    def _on_stage(self, key, event, data):
        st = self.stage_state[key]
        if event == "start":
            st["status"] = "run"
            st["detail"] = data or ""
        elif event == "update":
            st["status"] = "run"
            st["pct"] = (data or {}).get("pct", 0.0)
            st["detail"] = (data or {}).get("detail", "")
        elif event == "done":
            st["status"] = "done"
            st["pct"] = 1.0
            st["detail"] = data or ""
        elif event == "skip":
            st["status"] = "skip"
            st["detail"] = data or "跳过"
        elif event == "fail":
            st["status"] = "fail"
            st["detail"] = data or "失败"

        for k, sym, ttl, det in self._ap_labels:
            s = self.stage_state[k]
            sym.configure(text=self._SYM[s["status"]], fg=self._COL[s["status"]])
            ttl.configure(fg=TEXT if s["status"] in ("run", "done") else "#93a3b5")
            txt = s["detail"]
            if s["status"] == "run" and s["pct"] > 0:
                txt = f"{s['pct'] * 100:3.0f}%  {txt}"
            det.configure(text=txt or "—", fg="#b6c4d4" if s["status"] == "run" else "#7f8ea0")

        # 总进度 = 已完成步数 + 当前步进度
        done = sum(1 for s in self.stage_state.values() if s["status"] in ("done", "skip", "fail"))
        run = [s for s in self.stage_state.values() if s["status"] == "run"]
        total = (done + (run[0]["pct"] if run else 0.0)) / len(STAGES)
        self._ap_bar.coords(self._ap_bar_fg, 0, 2, int(560 * total), 10)
        self._ap_sub.configure(text=f"总进度 {total * 100:.0f}%")

    def _on_error(self, msg):
        self.apanel.place_forget()
        self.vcanvas.place(relx=0.5, rely=0.5, anchor="center",
                           width=VIDEO_MAX_W, height=VIDEO_MAX_H)
        self.btn_run.configure(state="normal", bg=CYAN, fg="#04202a")
        messagebox.showerror("分析失败", msg)
        self._show_idle("分析失败", msg[:60])

    # ------------------------------------------------------------------
    def _on_done(self, out: dict):
        self.out = out
        self.res = out["res"]
        self.vres = out["vres"]
        self.apanel.place_forget()
        self.vcanvas.itemconfigure(self._idle_txt, state="hidden")
        self.vcanvas.itemconfigure(self._idle_sub, state="hidden")
        self.vcanvas.place(relx=0.5, rely=0.5, anchor="center",
                           width=VIDEO_MAX_W, height=VIDEO_MAX_H)
        self.btn_run.configure(state="normal", bg=CYAN, fg="#04202a")
        self.btn_report.configure(state="normal")
        self.btn_play.configure(state="normal", bg=CYAN, fg="#04202a")

        # 打开视频准备回放
        cap = cv2.VideoCapture(self.video_path)
        if not cap.isOpened():
            messagebox.showerror("错误", "无法重新打开视频")
            return
        self.cap = cap
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        if self.fps <= 1 or self.fps != self.fps:
            self.fps = 25.0
        self.n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.duration = max(out["duration"], 0.1)
        self.frame_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        scale = min(VIDEO_MAX_W / self.frame_w, VIDEO_MAX_H / self.frame_h)
        self.disp_w = int(self.frame_w * scale) // 2 * 2
        self.disp_h = int(self.frame_h * scale) // 2 * 2

        # 数据装填
        res = self.res
        wins = [(w.t0, w.t1, w.score) for w in res.windows]
        self.scrub.set_data(self.duration, wins)
        self.card_vis.set_series([w.visual for w in res.windows], self.duration)
        self.card_pro.set_series([w.prosody for w in res.windows], self.duration)
        self.card_txt.set_series([w.text for w in res.windows], self.duration)

        # 字幕（外部字幕文件 / 语音识别结果）
        self.cues = list(out.get("cues") or [])
        self._sub_key = None
        src = str(out.get("src_label") or "无")
        if self.cues:
            short = src.split(" ")[-1] if src.startswith(("语音识别", "字幕文件")) else src
            self.lb_sub.configure(text=f"字幕：{short} · {len(self.cues)} 句", fg="#8fd3a0")

        # 音轨：用分析时抽出的 audio.wav 回放，带音量控制
        wav = os.path.join(out.get("out_dir", ""), "audio.wav")
        audio_ok = bool(out.get("has_audio")) and os.path.isfile(wav) and self.player.load(wav)
        if audio_ok:
            self.player.set_volume(self.vol_slider._value / 100.0)
            self.vol_slider.set_enabled(True)
            self.lb_vol.configure(text=f"{int(round(self.vol_slider._value))}%", fg="#9fb0c2")
        else:
            self.vol_slider.set_enabled(False)
            if not out.get("has_audio"):
                self.lb_vol.configure(text="无音轨", fg=DIM)
            else:
                self.lb_vol.configure(text="不可用", fg=DIM)

        self.vcanvas.coords(self._img_item, VIDEO_MAX_W // 2, VIDEO_MAX_H // 2)
        # 分析完成后让本页获得焦点，空格 / 左右键才生效
        self.focus_set()
        self.cur_idx = 0
        self.cur_win = -1
        self._seek_to(0.0, autoplay=True)

    # ==================================================================
    # 回放
    # ==================================================================
    def _seek_to(self, t: float, autoplay: bool = False):
        if self.cap is None or not getattr(self, "out", None):
            return
        idx = int(max(0.0, min(self.duration - 0.02, t)) * self.fps)
        idx = min(idx, max(self.n_frames - 1, 0))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        self.cur_idx = idx
        self._start_idx = idx
        self._t0 = time.perf_counter()
        ok, frame = self.cap.read()
        if not ok:
            return
        self.cur_idx += 1
        self._render(frame, idx)
        self._update_panel(t)
        self.scrub.set_time(t)
        if autoplay:
            self.playing = True
            try:
                self.btn_play.configure(text="❚❚ 暂停")
            except Exception:
                pass
            self.player.play(t)   # 音频从同一时间点开始
            self._tick()   # 必须启动帧循环，否则画面卡住不动
        elif self.playing:
            self.player.play(t)   # 播放中拖动进度条：音频跟着跳
        else:
            self.player.pause()
            self.player.seek(t)

    def _toggle_play(self):
        if self.cap is None:
            return
        if self.playing:
            self._stop_play()
        else:
            if self.cur_idx >= self.n_frames - 2:
                self._seek_to(0.0)
            self._start_idx = self.cur_idx
            self._t0 = time.perf_counter()
            self.playing = True
            self.btn_play.configure(text="❚❚ 暂停")
            self.player.play(max(self.cur_idx - 1, 0) / self.fps)
            self._tick()

    def _stop_play(self):
        self.playing = False
        self.player.pause()
        try:
            self.btn_play.configure(text="▶ 播放")
        except Exception:
            pass

    def _finish_play(self):
        """播到结尾：停在最后一帧并刷新面板。"""
        self._stop_play()
        self.cur_idx = max(self.n_frames - 1, 0)
        self._update_panel(self.duration)
        self.scrub.set_time(self.duration)

    def _seek_rel(self, dt: float):
        if self.cap is None or not getattr(self, "out", None):
            return
        t = max(0.0, min(self.duration - 0.05, self.cur_idx / self.fps + dt))
        self._seek_to(t, autoplay=self.playing)
        if self.playing:
            self._t0 = time.perf_counter()

    def _tick(self):
        if not self.playing or self.cap is None:
            return
        # 有音频在播时以音频时钟为准，画面与声音保持同步；否则用系统时钟
        if self.player.playing and abs(self.speed - 1.0) < 1e-6:
            target = int(self.player.position() * self.fps)
        else:
            target = self._start_idx + int((time.perf_counter() - self._t0) * self.fps * self.speed)
        if target >= self.n_frames - 1:
            self._finish_play()
            return
        if target < self.cur_idx:
            # 还没到下一帧的时间，稍后再检查（避免画面快放）
            self.after(8, self._tick)
            return
        while self.cur_idx < target:
            if not self.cap.grab():
                self._finish_play()
                return
            self.cur_idx += 1
        ok, frame = self.cap.read()
        if not ok:
            self._finish_play()
            return
        idx = self.cur_idx
        self.cur_idx += 1
        t = idx / self.fps
        self._render(frame, idx)
        self._update_panel(t)
        self.scrub.set_time(t)
        self.after(8, self._tick)

    # ------------------------------------------------------------------
    def _on_volume(self, v: float):
        self.player.set_volume(v / 100.0)
        self.lb_vol.configure(text=f"{int(round(v))}%", fg="#9fb0c2")

    # ------------------------------------------------------------------
    # 字幕叠加显示
    # ------------------------------------------------------------------
    def _cue_at(self, t: float):
        for c in self.cues:
            if c.start - 0.05 <= t <= c.end + 0.15:
                return c
        return None

    def _hide_subtitle(self):
        self._sub_key = None
        try:
            self.vcanvas.itemconfigure(self._sub_bg, state="hidden")
            self.vcanvas.itemconfigure(self._sub_tx, state="hidden")
        except Exception:
            pass

    def _refresh_subtitle(self):
        self._sub_key = None
        if not self.show_sub_var.get():
            self._hide_subtitle()
            return
        if self.cap is not None and getattr(self, "out", None):
            t = self.cur_idx / self.fps
            self._update_subtitle(t)
        else:
            self._hide_subtitle()

    def _update_subtitle(self, t: float):
        cue = self._cue_at(t) if self.show_sub_var.get() else None
        if cue is None:
            if self._sub_key is not None:
                self._hide_subtitle()
            return
        txt = cue.text.strip()
        spk = getattr(cue, "speaker", None)
        if spk:
            txt = f"【{spk}】{txt}"
        key = (id(cue), txt, self.disp_w, self.disp_h)
        if key == self._sub_key:
            return
        self._sub_key = key

        cx = VIDEO_MAX_W // 2
        by = VIDEO_MAX_H // 2 + max(self.disp_h, 200) // 2 - 14
        wrap = max(240, min(self.disp_w - 36, VIDEO_MAX_W - 120))
        self.vcanvas.coords(self._sub_tx, cx, by)
        self.vcanvas.itemconfigure(self._sub_tx, text=txt, width=wrap, state="normal")
        bbox = self.vcanvas.bbox(self._sub_tx)
        if bbox:
            x0, y0, x1, y1 = bbox
            self.vcanvas.coords(self._sub_bg, x0 - 12, y0 - 7, x1 + 12, y1 + 7)
            self.vcanvas.itemconfigure(self._sub_bg, state="normal")
            self.vcanvas.tag_raise(self._sub_bg)
            self.vcanvas.tag_raise(self._sub_tx)

    # ------------------------------------------------------------------
    def _render(self, frame, idx: int):
        disp = cv2.resize(frame, (self.disp_w, self.disp_h), interpolation=cv2.INTER_AREA)
        sx = self.disp_w / frame.shape[1]
        sy = self.disp_h / frame.shape[0]

        mesh = None
        if self.vres is not None and idx < len(self.vres.mesh):
            mesh = self.vres.mesh[idx]

        score = None
        if self.vres is not None and idx < len(self.vres.series):
            score = self.vres.series[idx].get("score")

        if mesh is not None:
            pts = (mesh * (sx, sy)).astype("int32")
            col = (238, 211, 34) if (score is not None and score >= 55) else (238, 211, 34)
            for grp in MESH_GROUP_POS:
                if len(grp) >= 2:
                    cv2.polylines(disp, [pts[grp].reshape(-1, 1, 2)], False, (34, 211, 238),
                                  1, cv2.LINE_AA)
            # 关键点
            for p in pts:
                cv2.circle(disp, (int(p[0]), int(p[1])), 1, (238, 211, 34), -1)

        rgb = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.vcanvas.itemconfigure(self._img_item, image=self._photo)

        # HUD 徽标
        if score is not None:
            col = color_of(score)
            self.vcanvas.coords(self._hud_bg, 14, 14, 148, 54)
            self.vcanvas.itemconfigure(self._hud_bg, state="normal", fill="#0d131b", outline=col)
            self.vcanvas.itemconfigure(self._hud_tx, state="normal", text="画面压力")
            self.vcanvas.itemconfigure(self._hud_v, state="normal", text=f"{score:.0f}  {level_of(score)}",
                                       fill=col)
        else:
            for it in (self._hud_bg, self._hud_tx, self._hud_v):
                self.vcanvas.itemconfigure(it, state="hidden")

    # ------------------------------------------------------------------
    def _win_index(self, t: float) -> int:
        wins = self.res.windows
        for i, w in enumerate(wins):
            if w.t0 <= t < w.t1:
                return i
        return len(wins) - 1 if t >= wins[-1].t0 else 0

    def _update_panel(self, t: float):
        res = self.res
        i = self._win_index(t)
        w = res.windows[i]
        self.cur_win = i

        self.card_vis.set(w.visual, t)
        self.card_pro.set(w.prosody, t)
        self.card_txt.set(w.text, t)
        self.gauge.set(w.score, level_of(w.score))

        self.lb_time.configure(text=f"{fmt_time(t)} / {fmt_time(self.duration)}")
        self.lb_win.configure(text=f"窗口 {w.t0:.1f}–{w.t1:.1f}s  综合 {w.score:.0f}")
        if w.reasons:
            txt = "依据：" + "；".join(w.reasons[:2])
        elif w.warming:
            txt = "基线校准期（画面通道暂不打分）"
        else:
            txt = "未发现明显异常"
        self.lb_reason.configure(text=txt)
        self._update_subtitle(t)

    # ==================================================================
    def _show_idle(self, main: str, sub: str = ""):
        self.vcanvas.itemconfigure(self._idle_txt, text=main, state="normal")
        self.vcanvas.itemconfigure(self._idle_sub, text=sub, state="normal")
        self.vcanvas.itemconfigure(self._img_item, image="")
        for it in (self._hud_bg, self._hud_tx, self._hud_v):
            self.vcanvas.itemconfigure(it, state="hidden")
        self._hide_subtitle()

    def _open_report(self):
        from liedetector.report_view import open_report
        path = self.out["files"]["html"] if self.out else ""
        open_report(path, "陈述分析报告 · 多模态", self)

    def _on_close(self):
        """释放资源；是否销毁窗口交给主程序决定。"""
        self.playing = False
        try:
            self.player.close()
        except Exception:
            pass
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        if self.standalone:
            self.master.destroy()


def main():
    root = tk.Tk()
    root.title("AI 陈述分析 · 多模态（画面 / 语音 / 文字）")
    root.configure(bg=BG)
    root.geometry(f"{APP_W}x{APP_H}")
    root.minsize(1060, 800)
    app = App(root, standalone=True)
    app.pack(fill="both", expand=True)
    root.protocol("WM_DELETE_WINDOW", app._on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
