"""考试异常行为检测 · 图形界面。

两种场景：
  1) 实时监控：打开摄像头，实时显示风险指针和预警事件，可同步分段录像。
  2) 录像分析上报：选择录像或最近自动录制的片段，分析后生成报告并预警上报。

注意：输出为异常行为风险线索，不是作弊结论，必须人工复核。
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

from cheatdetect import identity as face_identity                 # noqa: E402
from cheatdetect.analysis import (analyze_video, level_of,        # noqa: E402
                                  save_reference_descriptor)
from cheatdetect.camera import CameraStream, SegmentRecorder      # noqa: E402
from cheatdetect.core import (CheatConfig, RiskEngine, annotate,  # noqa: E402
                              condition_label)
from cheatdetect.uploader import UploadConfig, Uploader           # noqa: E402
from liedetector.face import FaceTracker                          # noqa: E402
from liedetector.gui_widgets import (BG, BORDER, CYAN, DIM, GREEN,  # noqa: E402
                                     MUTED, PANEL, PANEL2, RED, TEXT,
                                     Gauge, font, init_fonts)

APP_W, APP_H = 1180, 820
VIDEO_W, VIDEO_H = 720, 420


def fmt(t: float) -> str:
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


class App(tk.Frame):
    """考试异常行为检测页面。既可嵌入主程序，也可独立运行（main()）。"""

    def __init__(self, master=None, standalone: bool = False):
        super().__init__(master)
        self.standalone = standalone
        self.configure(bg=BG)
        init_fonts(self)

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.stream: CameraStream | None = None
        self.tracker: FaceTracker | None = None
        self.engine: RiskEngine | None = None
        self.monitoring = False
        self.monitor_start = 0.0
        self.last_detect = 0.0
        self.rt_state = None
        self.snap_dir = ""
        self._last_frame = None
        self._last_face = None
        self.live_ref_desc = None

        self.recording = False
        self.recorder: SegmentRecorder | None = None
        self.recent_videos: list[str] = []

        self.result: dict | None = None
        self.an_report = ""
        self.an_video_var = tk.StringVar()
        self.ref_var = tk.StringVar()
        self.cam_var = tk.StringVar(value="0")
        self.seg_var = tk.StringVar(value="300")
        self.auto_alert_var = tk.BooleanVar(value=True)
        self.auto_upload_var = tk.BooleanVar(value=False)
        self.auto_upload_an_var = tk.BooleanVar(value=False)
        self.endpoint_var = tk.StringVar()
        self.token_var = tk.StringVar()

        self.upload_cfg = UploadConfig()
        self.uploader = Uploader(self.upload_cfg)
        self._photo_rt = None
        self._photo_an = None

        self._build_style()
        self._build_ui()
        self.after(40, self._tick_realtime)
        self.after(80, self._poll_queue)

    # ==================================================================
    def _build_style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("default")
        except Exception:
            pass
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED,
                     padding=(16, 8), font=font(10))
        st.map("TNotebook.Tab",
               background=[("selected", "#18222e")],
               foreground=[("selected", TEXT)])
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                     foreground=TEXT, bordercolor=BORDER, font=font(9),
                     rowheight=24)
        st.configure("Treeview.Heading", background="#18222e", foreground=MUTED,
                     font=font(9, True), relief="flat")
        st.map("Treeview", background=[("selected", "#243447")])

    def _btn(self, parent, text, cmd, primary=False, width=None):
        bg = CYAN if primary else "#18222e"
        fg = "#04202a" if primary else "#c7d3e0"
        hover = "#67e8f9" if primary else "#22303f"
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg,
                      activebackground=hover, activeforeground=fg,
                      relief="flat", bd=0, highlightthickness=0,
                      font=font(9, primary), padx=12, pady=6,
                      cursor="hand2", width=width)
        b.bind("<Enter>", lambda e: b.configure(bg=hover) if b["state"] != "disabled" else None)
        b.bind("<Leave>", lambda e: b.configure(bg=bg) if b["state"] != "disabled" else None)
        return b

    def _tree(self, parent, height=9):
        frame = tk.Frame(parent, bg=PANEL)
        tree = ttk.Treeview(frame, height=height,
                            columns=("time", "level", "type", "score", "detail"),
                            show="headings")
        for key, title, w in (("time", "时间", 44), ("level", "级别", 38),
                              ("type", "类型", 122), ("score", "分值", 34),
                              ("detail", "依据", 140)):
            tree.heading(key, text=title)
            tree.column(key, width=w, anchor="w", stretch=(key == "detail"))
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("sev1", foreground="#fbbf24")
        tree.tag_configure("sev2", foreground="#fb923c")
        tree.tag_configure("sev3", foreground=RED)
        return frame, tree

    def _video_canvas(self, parent):
        wrap = tk.Frame(parent, bg="#05070a", highlightthickness=1,
                        highlightbackground=BORDER)
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, bg="#05070a", highlightthickness=0, bd=0)
        cv.place(relx=0.5, rely=0.5, anchor="center", width=VIDEO_W, height=VIDEO_H)
        item = cv.create_image(VIDEO_W // 2, VIDEO_H // 2, anchor="center")
        txt = cv.create_text(VIDEO_W // 2, VIDEO_H // 2,
                             text="等待摄像头 / 视频画面", fill="#4b5a6b", font=font(13))
        return wrap, cv, item, txt

    def _show_frame(self, canvas, item, txt, frame):
        if frame is None:
            return
        img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        img.thumbnail((VIDEO_W, VIDEO_H))
        photo = ImageTk.PhotoImage(img)
        if canvas is self.rt_canvas:
            self._photo_rt = photo
        else:
            self._photo_an = photo
        canvas.itemconfigure(item, image=photo)
        canvas.itemconfigure(txt, state="hidden")
        canvas.coords(item, VIDEO_W // 2, VIDEO_H // 2)

    # ==================================================================
    def _build_ui(self):
        top = tk.Frame(self, bg=PANEL, height=58)
        top.pack(fill="x")
        top.pack_propagate(False)
        tk.Label(top, text="考试异常行为检测", bg=PANEL, fg=TEXT,
                 font=font(13, True)).pack(side="left", padx=(16, 8), pady=13)
        tk.Label(top, text="风险线索 · 人工复核", bg=PANEL, fg=DIM,
                 font=font(9)).pack(side="left", pady=18)
        tk.Label(top, text="不输出“作弊 / 没作弊”结论", bg=PANEL, fg="#fbbf24",
                 font=font(9)).pack(side="right", padx=16)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=14, pady=(12, 14))
        self.tab_rt = tk.Frame(self.nb, bg=BG)
        self.tab_an = tk.Frame(self.nb, bg=BG)
        self.nb.add(self.tab_rt, text="  实时监控  ")
        self.nb.add(self.tab_an, text="  录像分析 / 上报  ")
        self._build_realtime_tab()
        self._build_analysis_tab()

    # ------------------------------------------------------------------
    def _build_realtime_tab(self):
        ctl = tk.Frame(self.tab_rt, bg=BG)
        ctl.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(ctl, text="摄像头", bg=BG, fg=MUTED, font=font(9)).pack(side="left")
        cb = ttk.Combobox(ctl, textvariable=self.cam_var, values=("0", "1", "2"),
                          width=4, state="readonly", font=font(9))
        cb.pack(side="left", padx=(5, 12))
        self.btn_monitor = self._btn(ctl, "开始监控", self._toggle_monitor, primary=True)
        self.btn_monitor.pack(side="left", padx=(0, 8))
        self.btn_record = self._btn(ctl, "开始录像", self._toggle_record)
        self.btn_record.pack(side="left", padx=(0, 12))
        tk.Label(ctl, text="分段", bg=BG, fg=MUTED, font=font(9)).pack(side="left")
        ttk.Combobox(ctl, textvariable=self.seg_var,
                     values=("60", "180", "300", "600"), width=6,
                     state="readonly", font=font(9)).pack(side="left", padx=(5, 12))
        tk.Checkbutton(ctl, text="预警自动上报", variable=self.auto_alert_var,
                       bg=BG, fg="#9fb0c2", activebackground=BG,
                       selectcolor="#1b2531", highlightthickness=0, bd=0,
                       font=font(9)).pack(side="left", padx=(0, 12))
        tk.Checkbutton(ctl, text="停止录像后上传", variable=self.auto_upload_var,
                       bg=BG, fg="#9fb0c2", activebackground=BG,
                       selectcolor="#1b2531", highlightthickness=0, bd=0,
                       font=font(9)).pack(side="left")

        idbar = tk.Frame(self.tab_rt, bg=BG)
        idbar.pack(fill="x", padx=12, pady=(0, 4))
        self.btn_enroll = self._btn(idbar, "采集基准人脸（当前画面）", self._enroll_face)
        self.btn_enroll.pack(side="left")
        self._btn(idbar, "清除基准", self._clear_live_ref).pack(side="left", padx=(6, 0))
        self.lb_id = tk.Label(idbar, text="身份核验：未采集基准（可选，采集后实时比对是否本人）",
                              bg=BG, fg=MUTED, font=font(9))
        self.lb_id.pack(side="left", padx=(10, 0))

        body = tk.Frame(self.tab_rt, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(4, 10))
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self.rt_wrap, self.rt_canvas, self.rt_img_item, self.rt_txt = \
            self._video_canvas(left)
        self.lb_rt_status = tk.Label(left, text="状态：未启动", bg=BG, fg=MUTED,
                                     font=font(9), anchor="w")
        self.lb_rt_status.pack(fill="x", pady=(6, 0))
        self.lb_rt_upload = tk.Label(left, text="上报：本地归档", bg=BG, fg=DIM,
                                     font=font(9), anchor="w")
        self.lb_rt_upload.pack(fill="x", pady=(2, 0))

        right = tk.Frame(body, bg=BG, width=380)
        right.pack(side="left", fill="y", padx=(12, 0))
        right.pack_propagate(False)
        gw = tk.Frame(right, bg=PANEL, highlightthickness=1,
                      highlightbackground=BORDER)
        gw.pack(fill="x")
        self.rt_gauge = Gauge(gw, width=340, height=196, title="实时风险指数")
        self.rt_gauge.pack(fill="both", expand=True)
        self.lb_rt_detail = tk.Label(right, text="等待分析…", bg=BG, fg=MUTED,
                                     font=font(9), anchor="w", justify="left")
        self.lb_rt_detail.pack(fill="x", pady=(8, 6))
        self.lb_alert = tk.Label(right, text="暂无预警", bg=PANEL2, fg="#8fa0b4",
                                 font=font(10, True), anchor="w", padx=10, pady=8)
        self.lb_alert.pack(fill="x", pady=(0, 8))
        tk.Label(right, text="预警事件", bg=BG, fg=MUTED, font=font(9),
                 anchor="w").pack(fill="x")
        tf, self.rt_tree = self._tree(right, height=10)
        tf.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    def _build_analysis_tab(self):
        ctl = tk.Frame(self.tab_an, bg=BG)
        ctl.pack(fill="x", padx=12, pady=(10, 6))
        tk.Entry(ctl, textvariable=self.an_video_var, bg=PANEL, fg=TEXT,
                 relief="flat", font=font(9), insertbackground=TEXT,
                 width=58).pack(side="left", padx=(0, 6), ipady=5)
        self._btn(ctl, "选择视频", self._pick_video).pack(side="left", padx=(0, 6))
        self._btn(ctl, "用最近录像", self._use_recent).pack(side="left", padx=(0, 10))
        self.btn_analyze = self._btn(ctl, "开始分析", self._start_analysis, primary=True)
        self.btn_analyze.pack(side="left", padx=(0, 8))
        self.btn_upload = self._btn(ctl, "上传并上报", self._upload_current)
        self.btn_upload.pack(side="left", padx=(0, 8))
        self.btn_open = self._btn(ctl, "打开报告", self._open_report)
        self.btn_open.pack(side="left")
        tk.Checkbutton(ctl, text="分析后自动上传", variable=self.auto_upload_an_var,
                       bg=BG, fg="#9fb0c2", activebackground=BG,
                       selectcolor="#1b2531", highlightthickness=0, bd=0,
                       font=font(9)).pack(side="left", padx=(10, 0))

        refbar = tk.Frame(self.tab_an, bg=BG)
        refbar.pack(fill="x", padx=12, pady=(0, 4))
        tk.Label(refbar, text="身份核验基准照（可选）", bg=BG, fg=MUTED,
                 font=font(9)).pack(side="left")
        tk.Entry(refbar, textvariable=self.ref_var, bg=PANEL, fg=TEXT,
                 relief="flat", font=font(9), insertbackground=TEXT,
                 width=46).pack(side="left", padx=(8, 6), ipady=3)
        self._btn(refbar, "选择基准照", self._pick_ref).pack(side="left", padx=(0, 6))
        self._btn(refbar, "清除", self._clear_ref_path).pack(side="left", padx=(0, 8))
        tk.Label(refbar, text="提供后自动比对考中是否本人（正脸清晰照）", bg=BG, fg=DIM,
                 font=font(9)).pack(side="left")

        upf = tk.Frame(self.tab_an, bg=PANEL, padx=10, pady=6)
        upf.pack(fill="x", padx=12, pady=(0, 6))
        tk.Label(upf, text="上报接口（留空=本地归档）", bg=PANEL, fg=MUTED,
                 font=font(9)).pack(side="left")
        tk.Entry(upf, textvariable=self.endpoint_var, bg=PANEL2, fg=TEXT,
                 relief="flat", font=font(9), insertbackground=TEXT,
                 width=44).pack(side="left", padx=(8, 10), ipady=3)
        tk.Label(upf, text="Token", bg=PANEL, fg=MUTED, font=font(9)).pack(side="left")
        tk.Entry(upf, textvariable=self.token_var, bg=PANEL2, fg=TEXT,
                 relief="flat", font=font(9), insertbackground=TEXT,
                 show="*", width=18).pack(side="left", padx=(8, 10), ipady=3)
        self._btn(upf, "应用", self._apply_upload).pack(side="left")

        self.pg = tk.Canvas(self.tab_an, height=10, bg=BG, highlightthickness=0)
        self.pg.pack(fill="x", padx=12, pady=(0, 6))
        self.pg_bg = self.pg.create_rectangle(0, 2, 1200, 8, fill="#16202b", outline="")
        self.pg_fg = self.pg.create_rectangle(0, 2, 0, 8, fill=CYAN, outline="")

        body = tk.Frame(self.tab_an, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(2, 10))
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self.an_wrap, self.an_canvas, self.an_img_item, self.an_txt = \
            self._video_canvas(left)
        self.lb_an_summary = tk.Label(left, text="状态：未分析", bg=BG, fg=MUTED,
                                      font=font(9), anchor="w")
        self.lb_an_summary.pack(fill="x", pady=(6, 0))
        self.lb_an_files = tk.Label(left, text="", bg=BG, fg=DIM,
                                    font=font(9), anchor="w")
        self.lb_an_files.pack(fill="x", pady=(2, 0))

        right = tk.Frame(body, bg=BG, width=380)
        right.pack(side="left", fill="y", padx=(12, 0))
        right.pack_propagate(False)
        gw = tk.Frame(right, bg=PANEL, highlightthickness=1,
                      highlightbackground=BORDER)
        gw.pack(fill="x")
        self.an_gauge = Gauge(gw, width=340, height=196, title="综合风险指数")
        self.an_gauge.pack(fill="both", expand=True)
        self.lb_an_detail = tk.Label(right, text="等待分析…", bg=BG, fg=MUTED,
                                     font=font(9), anchor="w", justify="left")
        self.lb_an_detail.pack(fill="x", pady=(8, 6))
        tk.Label(right, text="预警事件", bg=BG, fg=MUTED, font=font(9),
                 anchor="w").pack(fill="x")
        tf, self.an_tree = self._tree(right, height=10)
        tf.pack(fill="both", expand=True)

    # ==================================================================
    # 实时监控
    # ==================================================================
    def _toggle_monitor(self):
        if self.monitoring:
            self._stop_monitor()
            return
        idx = int(self.cam_var.get() or 0)
        stream = CameraStream(index=idx)
        if not stream.start():
            messagebox.showerror("摄像头", stream.error or "无法打开摄像头")
            return
        try:
            from liedetector.progress import quiet_stderr
            with quiet_stderr(True):
                tracker = FaceTracker(max_num_faces=4, video_mode=True)
        except Exception as e:
            stream.stop()
            messagebox.showerror("人脸模型", str(e))
            return

        self.stream = stream
        self.tracker = tracker
        self.engine = RiskEngine(CheatConfig())
        self.engine.reset()
        if self.live_ref_desc is not None:
            self.engine.set_reference(self.live_ref_desc)
        self.monitoring = True
        self.monitor_start = time.time()
        self.last_detect = 0.0
        self.snap_dir = os.path.join(ROOT, "output", "cheat_live",
                                     time.strftime("%Y%m%d_%H%M%S"), "snapshots")
        os.makedirs(self.snap_dir, exist_ok=True)
        for t in self.rt_tree.get_children():
            self.rt_tree.delete(t)
        self.rt_gauge.set(None)
        self.lb_rt_status.configure(text="状态：监控中…", fg=GREEN)
        self.btn_monitor.configure(text="停止监控", bg="#3a1a1a")
        self.lb_alert.configure(text="暂无预警", fg="#8fa0b4")

    def _stop_monitor(self):
        self.monitoring = False
        self._last_frame = None
        self._last_face = None
        if self.stream is not None:
            self.stream.stop()
            self.stream = None
        if self.tracker is not None:
            self.tracker.close()      # 后台异步释放，不卡界面
            self.tracker = None
        self.lb_rt_status.configure(text="状态：已停止", fg=MUTED)
        self.btn_monitor.configure(text="开始监控", bg=CYAN)

    def _toggle_record(self):
        if not self.recording:
            if not self.monitoring:
                messagebox.showinfo("提示", "请先开始实时监控")
                return
            out = os.path.join(ROOT, "output", "cheat_record",
                               time.strftime("%Y%m%d_%H%M%S"))
            self.recorder = SegmentRecorder(out,
                                            segment_sec=int(self.seg_var.get() or 300),
                                            fps=25)
            self.recorder.start()
            self.recording = True
            self.btn_record.configure(text="停止录像", bg="#3a1a1a")
            self.lb_rt_status.configure(text="状态：监控 + 录像中", fg="#fbbf24")
        else:
            paths = self.recorder.stop() if self.recorder else []
            self.recording = False
            self.recent_videos = paths
            self.btn_record.configure(text="开始录像", bg="#18222e")
            self.lb_rt_status.configure(text="状态：监控中（录像已停止）", fg=GREEN)
            if paths:
                self.lb_rt_upload.configure(
                    text=f"最近录像：{os.path.basename(paths[-1])}")
                if self.auto_upload_var.get():
                    results = []
                    for p in paths:
                        results.append(self.uploader.upload_video(
                            p, {"source": "live_record", "file": os.path.basename(p)}))
                    ok = sum(1 for r in results if r.get("ok"))
                    self.lb_rt_upload.configure(
                        text=f"录像上报：{ok}/{len(results)} 成功")
            else:
                self.lb_rt_upload.configure(text="本次没有生成录像文件")

    def _enroll_face(self):
        if not self.monitoring or self._last_frame is None or self._last_face is None:
            messagebox.showinfo("提示", "请先开始监控，并确保人脸出现在画面中")
            return
        try:
            desc = face_identity.descriptor(self._last_frame, self._last_face.landmarks)
            if desc is None:
                raise RuntimeError("当前画面无法提取人脸特征")
            path = os.path.join(ROOT, "models", "face_refs", "live_ref.npy")
            save_reference_descriptor(desc, path)
            self.live_ref_desc = desc
            if self.engine is not None:
                self.engine.set_reference(desc)
            self.lb_id.configure(text=f"身份核验：已采集基准（{time.strftime('%H:%M:%S')}）· 实时比对中",
                                 fg=GREEN)
        except Exception as e:
            messagebox.showerror("采集失败", str(e))

    def _clear_live_ref(self):
        self.live_ref_desc = None
        if self.engine is not None:
            self.engine.set_reference(None)
        self.lb_id.configure(text="身份核验：未采集基准（可选，采集后实时比对是否本人）", fg=MUTED)

    def _pick_ref(self):
        p = filedialog.askopenfilename(
            title="选择身份核验基准照",
            filetypes=[("图片", "*.jpg *.jpeg *.png *.bmp *.webp"), ("所有文件", "*.*")])
        if p:
            self.ref_var.set(p)

    def _clear_ref_path(self):
        self.ref_var.set("")

    def _tick_realtime(self):
        try:
            if self.monitoring and self.stream is not None:
                frame = self.stream.read()
                if frame is not None:
                    now = time.perf_counter()
                    if now - self.last_detect >= 1.0 / 15.0:
                        self.last_detect = now
                        t = time.time() - self.monitor_start
                        face = self.tracker.process(frame, int(t * 1000))
                        self._last_frame = frame
                        self._last_face = face
                        st, events = self.engine.update(t, face, frame)
                        self.rt_state = st
                        self.rt_gauge.set(st.risk, level_of(st.risk))
                        cal = ("已校准" if st.calibrated
                               else f"基线校准 {st.calib_progress * 100:.0f}%")
                        cond = "、".join(condition_label(c) for c in st.conditions) or "无"
                        id_txt = (f" · 身份 {st.identity_sim:.2f}"
                                  if st.identity_sim is not None and st.identity_sim >= 0 else "")
                        self.lb_rt_detail.configure(text=(
                            f"人脸 {st.face_count} · 偏航 {st.yaw:.0f}°（偏离 {st.yaw_dev:+.0f}°）· "
                            f"俯仰 {st.pitch:.0f}° · 视线 {st.gaze_x:.2f}{id_txt}\n"
                            f"{cal} · 当前线索：{cond}"))
                        if events:
                            self._handle_events(frame, events)
                        vis = annotate(frame, st)
                    else:
                        vis = frame
                    self._show_frame(self.rt_canvas, self.rt_img_item,
                                     self.rt_txt, vis)
                    if self.recording and self.recorder is not None:
                        self.recorder.write(frame, time.time())
        except Exception as e:
            self.lb_rt_status.configure(text=f"监控异常：{str(e)[:50]}", fg=RED)
        self.after(40, self._tick_realtime)

    def _handle_events(self, frame, events):
        sev_name = {1: "提示", 2: "预警", 3: "严重"}
        for ev in events:
            tag = f"sev{ev.severity}"
            self.rt_tree.insert("", 0, tags=(tag,), values=(
                f"{ev.t:.1f}s", sev_name.get(ev.severity, "提示"),
                ev.label, f"{ev.score:.0f}", ev.detail))
        top = max(events, key=lambda e: e.severity)
        if top.severity >= 2:
            self.lb_alert.configure(text=f"预警：{top.label}  @{top.t:.1f}s", fg=RED)
            if self.auto_alert_var.get():
                snap = os.path.join(self.snap_dir,
                                    f"{top.t:06.1f}_{top.code}.jpg".replace(".", "_", 1))
                cv2.imwrite(snap, frame)
                top.snapshot = snap
                payload = {
                    "source": "live_monitor",
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "risk": round(self.rt_state.risk if self.rt_state else 0, 1),
                    "event": top.as_dict(),
                }
                out = self.uploader.send_alert(payload)
                self.lb_rt_upload.configure(text=(
                    f"预警上报：{'成功' if out.get('ok') else out.get('error','失败')}"))

    # ==================================================================
    # 录像分析 / 上报
    # ==================================================================
    def _pick_video(self):
        p = filedialog.askopenfilename(
            title="选择考试录像",
            filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi *.m4v"),
                       ("所有文件", "*.*")])
        if p:
            self.an_video_var.set(p)

    def _use_recent(self):
        if not self.recent_videos:
            messagebox.showinfo("提示", "还没有自动录制过视频")
            return
        self.an_video_var.set(self.recent_videos[-1])

    def _apply_upload(self):
        endpoint = self.endpoint_var.get().strip()
        self.upload_cfg.mode = "http" if endpoint else "local"
        self.upload_cfg.endpoint = endpoint
        self.upload_cfg.token = self.token_var.get().strip()
        try:
            self.uploader = Uploader(self.upload_cfg)
            self.lb_rt_upload.configure(
                text=f"上报：{'HTTP ' + endpoint if endpoint else '本地归档'}")
            messagebox.showinfo("上报设置", "已应用")
        except Exception as e:
            messagebox.showerror("上报设置", str(e))

    def _start_analysis(self):
        path = self.an_video_var.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showinfo("提示", "请先选择录像文件")
            return
        self.btn_analyze.configure(state="disabled")
        self.btn_upload.configure(state="disabled")
        self.result = None
        self.an_report = ""
        for t in self.an_tree.get_children():
            self.an_tree.delete(t)
        self.an_gauge.set(None)
        self.lb_an_summary.configure(text="状态：分析中…", fg="#fbbf24")
        self.lb_an_detail.configure(text="正在初始化人脸模型…")
        self.pg.coords(self.pg_fg, 0, 2, 0, 8)

        out = os.path.join(ROOT, "output", "cheat_analysis",
                           time.strftime("%Y%m%d_%H%M%S"))
        ref = self.ref_var.get().strip() or None
        th = threading.Thread(
            target=self._work_analysis,
            args=(path, out, bool(self.auto_upload_an_var.get()), ref),
            daemon=True)
        th.start()

    def _work_analysis(self, path, out, do_upload, ref=None):
        try:
            res = analyze_video(
                path, out_dir=out, do_upload=do_upload,
                reference_face=ref,
                progress_cb=lambda p, d: self.q.put(("progress", p, d)))
            self.q.put(("done", res))
        except Exception as e:
            self.q.put(("error", str(e)))

    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "progress":
                    p, detail = msg[1], msg[2]
                    self.pg.coords(self.pg_fg, 0, 2, int(1200 * p), 8)
                    self.lb_an_detail.configure(text=detail)
                elif msg[0] == "done":
                    self._on_analysis_done(msg[1])
                elif msg[0] == "error":
                    self.btn_analyze.configure(state="normal")
                    self.btn_upload.configure(state="normal")
                    messagebox.showerror("分析失败", msg[1])
                    self.lb_an_summary.configure(text=f"状态：失败 · {msg[1][:60]}", fg=RED)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    def _on_analysis_done(self, res: dict):
        self.result = res
        self.btn_analyze.configure(state="normal")
        self.btn_upload.configure(state="normal")
        self.pg.coords(self.pg_fg, 0, 2, 1200, 8)
        self.an_gauge.set(res["overall"], res["level"])
        sev_name = {1: "提示", 2: "预警", 3: "严重"}
        for ev in sorted(res["events"], key=lambda e: e.t, reverse=True):
            tag = f"sev{ev.severity}"
            self.an_tree.insert("", 0, tags=(tag,), values=(
                f"{ev.t:.1f}s", sev_name.get(ev.severity, "提示"),
                ev.label, f"{ev.score:.0f}", ev.detail))
        inc = res.get("incidents", [])
        self.lb_an_summary.configure(
            text=(f"综合风险 {res['overall']:.0f}（{res['level']}） · "
                  f"事件 {len(res['events'])} 条 · 异常片段 {len(inc)} 个 · "
                  f"{res['duration']:.1f}s"),
            fg=(RED if res["overall"] >= 70 else "#fbbf24"))
        self.an_report = res.get("files", {}).get("html", "")
        aud = res.get("audio", {}) or {}
        ident = res.get("identity", {}) or {}
        aud_txt = (f"人声 {aud.get('speech_ratio', 0) * 100:.0f}%"
                   if aud.get("has_audio") else "无音轨")
        id_txt = ("身份已核验" if ident.get("enabled") else "未做身份核验")
        self.lb_an_files.configure(text=(
            f"报告：{os.path.basename(self.an_report)} · {aud_txt} · {id_txt} · "
            f"目录：{os.path.basename(res['out_dir'])}"))
        up = res.get("upload_video")
        if up:
            self.lb_an_detail.configure(text=(
                f"自动上报：{'成功' if up.get('ok') else up.get('error','失败')}"))

    def _upload_current(self):
        if not self.result:
            messagebox.showinfo("提示", "请先完成一次分析")
            return
        meta = {
            "source": "offline_analysis",
            "file": self.result["file"],
            "overall": round(self.result["overall"], 1),
            "level": self.result["level"],
            "events": [e.as_dict() for e in self.result["events"][:30]],
            "report": self.an_report,
        }
        v = self.uploader.upload_video(self.result["path"], meta)
        a = self.uploader.send_alert(meta)
        self.lb_an_detail.configure(text=(
            f"上报：录像 {'成功' if v.get('ok') else v.get('error','失败')} · "
            f"预警 {'成功' if a.get('ok') else a.get('error','失败')}"))

    def _open_report(self):
        from liedetector.report_view import open_report
        open_report(self.an_report, "考试异常行为检测报告", self)

    def _on_close(self):
        """释放摄像头/录像资源；是否销毁窗口交给主程序决定。"""
        if self.recording and self.recorder:
            self.recorder.stop()
        self._stop_monitor()
        if self.standalone:
            self.master.destroy()


def main():
    root = tk.Tk()
    root.title("考试异常行为检测 · 实时监控 / 录像分析上报")
    root.configure(bg=BG)
    root.geometry(f"{APP_W}x{APP_H}")
    root.minsize(1040, 760)
    app = App(root, standalone=True)
    app.pack(fill="both", expand=True)
    root.protocol("WM_DELETE_WINDOW", app._on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
