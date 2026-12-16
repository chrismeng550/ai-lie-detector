"""考试异常行为检测 · 图形界面。

两种场景：
  1) 实时监控：打开摄像头，实时显示风险指针和预警事件，可同步分段录像。
  2) 录像分析上报：选择录像或最近自动录制的片段，分析后生成报告并预警上报。

注意：输出为异常行为风险线索，不是作弊结论，必须人工复核。
"""
from __future__ import annotations

import json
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
    """考试异常行为检测页面。既可嵌入主程序，也可独立运行（main()）。
    开发者：Mengxc
    """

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
        self.rt_samples = []          # 实时监控逐帧样本：{t, risk, conditions}
        self.live_report = ""         # 停止监控时生成的报告路径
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
        # 考生/考试信息（随监控一并入库，供其他项目模块调用）
        self.candidate_info: dict = {}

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
        self.btn_record.pack(side="left", padx=(0, 8))
        self.btn_candidate = self._btn(ctl, "考生信息", self._open_candidate_dialog)
        self.btn_candidate.pack(side="left", padx=(0, 6))
        self.btn_live_report = self._btn(ctl, "查看报告", self._open_live_report)
        self.btn_live_report.pack(side="left", padx=(0, 6))
        self._btn(ctl, "历史记录", self._open_history).pack(side="left", padx=(0, 12))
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
        self.rt_samples = []          # 每次监控重新采集
        self.live_report = ""
        self.snap_dir = os.path.join(ROOT, "output", "cheat_live",
                                     time.strftime("%Y%m%d_%H%M%S"), "snapshots")
        os.makedirs(self.snap_dir, exist_ok=True)
        for t in self.rt_tree.get_children():
            self.rt_tree.delete(t)
        self.rt_gauge.set(None)
        self.lb_rt_status.configure(text="状态：监控中…", fg=GREEN)
        self.btn_monitor.configure(text="停止监控", bg="#3a1a1a")
        self.lb_alert.configure(text="暂无预警", fg="#8fa0b4")

    def _stop_monitor(self, gen_report=True):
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
        if gen_report:
            self._generate_live_report()

    def _generate_live_report(self):
        """停止监控时：汇总本次采集的数据，生成并打开违规统计报告。"""
        if not self.rt_samples:
            return
        try:
            from cheatdetect.report import export_live
            duration = self.rt_samples[-1]["t"] if self.rt_samples else 0.0
            events = [e.as_dict() for e in (self.engine.events if self.engine else [])]
            summary = {
                "source": "live_monitor",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "duration": round(duration, 2),
                "samples": self.rt_samples,
                "events": events,
                "face_enrolled": self.live_ref_desc is not None,
                "disclaimer": "异常行为风险线索，非作弊结论。",
            }
            # 考生/考试信息一并写入报告与 result.json
            summary.update(self.candidate_info)
            out_dir = os.path.join(ROOT, "output", "cheat_live",
                                   time.strftime("%Y%m%d_%H%M%S") + "_report")
            files = export_live(summary, out_dir)
            self.live_report = files["html"]

            # 所有数据写入数据库（断网则落本地队列，恢复后自动补传）
            db_msg = self._save_to_db(summary, files, out_dir)
            self.lb_rt_status.configure(
                text=f"状态：已停止 · 报告：{os.path.basename(self.live_report)} · {db_msg}",
                fg=MUTED)
            self._open_live_report()
        except Exception as e:
            self.lb_rt_status.configure(text=f"报告生成失败：{str(e)[:40]}", fg=RED)

    def _save_to_db(self, summary, files, out_dir):
        """把本次监控数据入库；返回给界面显示的状态文案。"""
        try:
            from cheatdetect import db
            from cheatdetect.report import export_live  # noqa: F401  (确保 stats 已生成)
            risks = [s["risk"] for s in summary["samples"]]
            stats = []
            # 复用报告里算好的 stats（避免重复实现统计口径）
            rj = os.path.join(out_dir, "result.json")
            if os.path.isfile(rj):
                with open(rj, encoding="utf-8") as f:
                    saved = json.load(f)
                stats = saved.get("stats", [])
            payload = {
                "session_no": time.strftime("%Y%m%d%H%M%S") + "_" + os.path.basename(out_dir),
                "source": "live_monitor",
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(self.monitor_start)),
                "ended_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "duration": summary["duration"],
                "face_enrolled": summary["face_enrolled"],
                "max_risk": max(risks) if risks else 0,
                "mean_risk": sum(risks) / len(risks) if risks else 0,
                "violation_seconds": 0,
                "events": summary["events"],
                "stats": stats,
                "samples": summary["samples"],
                "report_html": files["html"],
                "result_json": files["json"],
            }
            # 合并考生/考试信息（在表单里填的字段随监控入库）
            payload.update(self.candidate_info)
            # violation_seconds 直接取报告算好的值
            if os.path.isfile(rj):
                with open(rj, encoding="utf-8") as f:
                    payload["violation_seconds"] = json.load(f).get("violation_seconds", 0)
            if payload["violation_seconds"] is None:
                payload["violation_seconds"] = 0
            res = db.save_session(payload)
            if res.get("ok"):
                return "已入库"
            if res.get("mode") == "queued":
                return f"断网已缓存(补传{db.pending_count()}条)"
            if res.get("mode") == "disabled":
                return "未启用数据库"
            return "入库失败"
        except Exception:
            return "入库异常"

    def _open_live_report(self):
        if not self.live_report or not os.path.isfile(self.live_report):
            messagebox.showinfo("提示", "还没有监控报告，请先开始并停止一次监控")
            return
        from liedetector.report_view import open_report
        open_report(self.live_report, "实时监控 · 违规统计报告", self)

    def _scan_history(self):
        """历史记录：优先从数据库读取；不可用时回退到本地文件扫描。"""
        records = self._scan_history_db()
        if records:
            return records
        return self._scan_history_files()

    def _scan_history_db(self):
        """从 MySQL 读取历史会话。"""
        try:
            from cheatdetect import db
            rows = db.list_sessions(limit=200)
        except Exception:
            return []
        records = []
        for row in rows:
            try:
                report_html = ""
                if row.get("report_html") and os.path.isfile(row["report_html"]):
                    report_html = row["report_html"]
                started = row.get("started_at")
                created = started.strftime("%Y-%m-%d %H:%M:%S") if hasattr(started, "strftime") else str(started or "")
                rec = {
                    "dir": "", "html": report_html,
                    "created": created,
                    "duration": float(row.get("duration_sec") or 0),
                    "violation": float(row.get("violation_sec") or 0),
                    "events": int(row.get("event_count") or 0),
                    "types": int(row.get("violation_types") or 0),
                    "max_risk": float(row.get("max_risk") or 0),
                    "enrolled": bool(row.get("face_enrolled")),
                    "db_id": row.get("id"),
                }
                # 考生/考试信息（用于列表展示与详情）
                for key, _label in self.CANDIDATE_FIELDS:
                    rec[key] = row.get(key, "") or ""
                rec["consent_confirmed"] = bool(row.get("consent_confirmed"))
                records.append(rec)
            except Exception:
                continue
        return records

    def _scan_history_files(self):
        """回退：扫描 output/cheat_live 下所有已生成的监控报告。"""
        records = []
        root_dir = os.path.join(ROOT, "output", "cheat_live")
        if not os.path.isdir(root_dir):
            return records
        for name in os.listdir(root_dir):
            d = os.path.join(root_dir, name)
            rj, rh = os.path.join(d, "result.json"), os.path.join(d, "report.html")
            if not (os.path.isfile(rj) and os.path.isfile(rh)):
                continue
            try:
                with open(rj, encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("source") != "live_monitor":
                    continue
                rec = {
                    "dir": d, "html": rh,
                    "created": data.get("created_at", name),
                    "duration": float(data.get("duration", 0.0)),
                    "violation": float(data.get("violation_seconds", 0.0)),
                    "events": len(data.get("events", [])),
                    "types": len(data.get("stats", [])),
                    "max_risk": float(data.get("max_risk", 0.0)),
                    "enrolled": bool(data.get("face_enrolled")),
                }
                for key, _label in self.CANDIDATE_FIELDS:
                    rec[key] = data.get(key, "") or ""
                rec["consent_confirmed"] = bool(data.get("consent_confirmed"))
                records.append(rec)
            except Exception:
                continue
        records.sort(key=lambda r: r["created"], reverse=True)
        return records

    def _open_history(self):
        """历史记录：列出每个考生的考试信息与监控结果，双击看详情。"""
        records = self._scan_history()
        if not records:
            messagebox.showinfo("提示", "暂无历史监控记录，请先开始并停止一次监控")
            return
        try:
            from cheatdetect import db
            db_ok = db.available()
            queued = db.pending_count()
        except Exception:
            db_ok, queued = False, 0
        source_txt = ("数据源：MySQL 数据库" if db_ok else "数据源：本地文件（数据库不可用）")
        if queued:
            source_txt += f" · 待补传 {queued} 条"
        win = tk.Toplevel(self)
        win.title("历史监控记录")
        win.geometry("1240x560")
        win.configure(bg=BG)
        win.transient(self.winfo_toplevel())
        tk.Label(win, text="历史监控记录（双击查看考生详情，含考试信息与违规统计）",
                 bg=BG, fg=TEXT, font=font(12, True)).pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(win, text=source_txt, bg=BG, fg=GREEN if db_ok else "#fbbf24",
                 font=font(9)).pack(fill="x", padx=16, pady=(0, 4))

        # 搜索框
        searchbar = tk.Frame(win, bg=BG)
        searchbar.pack(fill="x", padx=16, pady=(0, 6))
        tk.Label(searchbar, text="搜索", bg=BG, fg=MUTED, font=font(9)).pack(side="left")
        search_var = tk.StringVar()
        tk.Entry(searchbar, textvariable=search_var, bg=PANEL, fg=TEXT, relief="flat",
                 font=font(9), insertbackground=TEXT, width=30).pack(side="left", padx=(6, 4), ipady=3)

        frame = tk.Frame(win, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=16, pady=4)
        cols = ("time", "name", "user_no", "ward", "hospital", "exam", "paper",
                "duration", "violation", "events", "types", "risk")
        headers = (("time", "监控时间", 140), ("name", "姓名", 70),
                   ("user_no", "工号", 90), ("ward", "病区", 120),
                   ("hospital", "医院", 120), ("exam", "考试名称", 130),
                   ("paper", "试卷", 110), ("duration", "时长", 70),
                   ("violation", "违规时长", 80), ("events", "事件", 55),
                   ("types", "类型", 55), ("risk", "风险", 60))
        tree = ttk.Treeview(frame, columns=cols, show="headings", height=16)
        for key, title, w in headers:
            tree.heading(key, text=title)
            tree.column(key, width=w, anchor="w" if key in ("name", "ward", "hospital", "exam", "paper") else "center")
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("high", foreground=RED)

        def row_values(r):
            return (r["created"], r.get("user_name", ""), r.get("user_no", ""),
                    r.get("ward_name", ""), r.get("hospital_name", ""),
                    r.get("exam_name", ""), r.get("paper_name", "") or r.get("paper_id", ""),
                    f"{r['duration']:.1f}s", f"{r['violation']:.1f}s",
                    r["events"], r["types"], f"{r['max_risk']:.0f}")

        indices = list(range(len(records)))  # 显示行 -> records 索引

        def refresh():
            tree.delete(*tree.get_children())
            indices.clear()
            kw = search_var.get().strip().lower()
            for i, r in enumerate(records):
                hay = " ".join(str(r.get(k, "")) for k in
                               ("user_name", "user_no", "ward_name", "dept_name",
                                "hospital_name", "exam_name", "paper_name")).lower()
                if kw and kw not in hay:
                    continue
                tree.insert("", "end", iid=str(len(indices)), values=row_values(r),
                            tags=("high",) if r["max_risk"] >= 70 else ())
                indices.append(i)

        def selected_rec():
            sel = tree.selection()
            if not sel:
                return None
            return records[indices[int(tree.index(sel[0]))]]

        def open_detail(event=None):
            rec = selected_rec()
            if rec:
                self._show_candidate_detail(rec)

        def open_report():
            rec = selected_rec()
            if not rec:
                return
            if not rec.get("html") or not os.path.isfile(rec["html"]):
                messagebox.showinfo("提示", "该条记录没有可打开的本地报告文件（数据仍在数据库中）",
                                    parent=win)
                return
            from liedetector.report_view import open_report
            open_report(rec["html"], f"监控报告 · {rec.get('user_name','')} · {rec['created']}", self)

        search_var.trace_add("write", lambda *a: refresh())
        tree.bind("<Double-1>", open_detail)
        refresh()

        btnbar = tk.Frame(win, bg=BG)
        btnbar.pack(fill="x", padx=16, pady=(8, 14))
        self._btn(btnbar, "查看详情", open_detail, primary=True).pack(side="right")
        self._btn(btnbar, "打开报告", open_report).pack(side="right", padx=(0, 8))
        self._btn(btnbar, "关闭", win.destroy).pack(side="right", padx=(0, 8))

    def _show_candidate_detail(self, rec):
        """弹窗显示某次监控的完整考生信息、考试信息与违规摘要。"""
        win = tk.Toplevel(self)
        win.title("考生详情")
        win.geometry("720x680")
        win.configure(bg=BG)
        win.transient(self.winfo_toplevel())

        who = rec.get("user_name") or rec.get("user_no") or "未知考生"
        tk.Label(win, text=f"考生详情 · {who}", bg=BG, fg=TEXT,
                 font=font(13, True)).pack(fill="x", padx=18, pady=(16, 4))
        tk.Label(win, text=f"监控时间：{rec['created']}", bg=BG, fg=MUTED,
                 font=font(9)).pack(fill="x", padx=18, pady=(0, 10))

        canvas = tk.Canvas(win, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
        body = tk.Frame(canvas, bg=BG)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(18, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4)

        def section(parent, title, fields):
            tk.Label(parent, text=title, bg=BG, fg=CYAN,
                     font=font(11, True)).pack(fill="x", pady=(10, 6))
            for label, key in fields:
                value = rec.get(key, "")
                if key == "consent_confirmed":
                    value = "已确认" if value else "未确认"
                if value in (None, "", 0) and key != "consent_confirmed":
                    value = "—"
                row = tk.Frame(parent, bg=BG)
                row.pack(fill="x", pady=2)
                tk.Label(row, text=label, bg=BG, fg=MUTED, font=font(9),
                         width=16, anchor="w").pack(side="left")
                tk.Label(row, text=str(value), bg=BG, fg=TEXT, font=font(9),
                         anchor="w", wraplength=480, justify="left").pack(side="left")

        section(body, "个人信息", [
            ("姓名", "user_name"), ("工号", "user_no"), ("用户ID", "user_id"),
            ("医院", "hospital_name"), ("科室", "dept_name"),
            ("病区", "ward_name"), ("病区ID", "ward_id"),
            ("职称", "job_title"), ("岗位/角色", "role"),
        ])
        section(body, "考试信息", [
            ("考试名称", "exam_name"), ("试卷名称", "paper_name"),
            ("试卷ID", "paper_id"), ("考试类型", "exam_type"),
            ("考试批次", "exam_batch"), ("第几次参考", "attempt_no"),
            ("监考人", "invigilator_name"), ("设备编号", "device_no"),
            ("设备IP", "device_ip"), ("告知同意", "consent_confirmed"),
        ])
        section(body, "监控结果", [
            ("总时长", "duration"), ("违规时长", "violation"),
            ("事件数", "events"), ("违规类型数", "types"),
            ("最高风险", "max_risk"), ("身份核验", "enrolled"),
        ])
        # 修正显示单位
        # duration/violation 已在 rec 中是数值，这里补单位说明

        def open_report():
            if not rec.get("html") or not os.path.isfile(rec["html"]):
                messagebox.showinfo("提示", "该条记录没有可打开的本地报告文件（数据仍在数据库中）",
                                    parent=win)
                return
            from liedetector.report_view import open_report
            open_report(rec["html"], f"监控报告 · {who} · {rec['created']}", self)

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=18, pady=(4, 16))
        self._btn(bar, "打开完整报告", open_report, primary=True).pack(side="right")
        self._btn(bar, "关闭", win.destroy).pack(side="right", padx=(0, 8))

    # 考生/考试信息录入（字段与数据库 exam_session 表一一对应）
    CANDIDATE_FIELDS = (
        ("user_id", "用户ID"), ("user_no", "工号"), ("user_name", "姓名"),
        ("hospital_id", "医院ID"), ("hospital_name", "医院名称"),
        ("dept_id", "科室ID"), ("dept_name", "科室名称"),
        ("ward_id", "病区ID"), ("ward_name", "病区名称"),
        ("job_title", "职称"), ("role", "岗位/角色"),
        ("paper_id", "试卷ID"), ("paper_name", "试卷名称"),
        ("exam_name", "考试名称"), ("exam_type", "考试类型(正式/补考/练习)"),
        ("exam_batch", "考试批次"), ("attempt_no", "第几次参考"),
        ("invigilator_id", "监考人ID"), ("invigilator_name", "监考人姓名"),
        ("device_no", "设备编号"), ("device_ip", "设备IP"),
        ("exam_id", "外部考试ID"), ("candidate_id", "考生ID"),
    )

    def _open_candidate_dialog(self):
        """弹出表单录入考生/考试信息，保存后随监控一起入库。"""
        win = tk.Toplevel(self)
        win.title("考生与考试信息")
        win.geometry("620x640")
        win.configure(bg=BG)
        win.transient(self.winfo_toplevel())
        tk.Label(win, text="考生与考试信息（填写后随监控入库，供其他模块调用）",
                 bg=BG, fg=TEXT, font=font(12, True)).pack(fill="x", padx=16, pady=(14, 6))

        canvas = tk.Canvas(win, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
        form = tk.Frame(canvas, bg=BG)
        form.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=form, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(16, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4)

        entries = {}
        for i, (key, label) in enumerate(self.CANDIDATE_FIELDS):
            tk.Label(form, text=label, bg=BG, fg=MUTED, font=font(9),
                     width=22, anchor="w").grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=str(self.candidate_info.get(key, "")))
            tk.Entry(form, textvariable=var, bg=PANEL, fg=TEXT, relief="flat",
                     font=font(9), insertbackground=TEXT, width=34).grid(
                row=i, column=1, sticky="w", pady=3, ipady=3)
            entries[key] = var

        consent_var = tk.BooleanVar(value=bool(self.candidate_info.get("consent_confirmed", False)))
        tk.Checkbutton(form, text="考生已签名确认告知同意", variable=consent_var,
                       bg=BG, fg="#9fb0c2", activebackground=BG,
                       selectcolor="#1b2531", highlightthickness=0, bd=0,
                       font=font(9)).grid(row=len(self.CANDIDATE_FIELDS), column=1,
                                         sticky="w", pady=(8, 4))

        def save():
            info = {k: v.get().strip() for k, v in entries.items()}
            info = {k: v for k, v in info.items() if v}          # 空值不入库
            info["consent_confirmed"] = bool(consent_var.get())
            if info.get("attempt_no"):
                try:
                    info["attempt_no"] = int(info["attempt_no"])
                except ValueError:
                    messagebox.showerror("输入错误", "第几次参考必须是数字", parent=win)
                    return
            self.candidate_info = info
            self.btn_candidate.configure(text="考生信息 ✓", bg="#123a2a")
            messagebox.showinfo("已保存", "考生与考试信息已保存，将随本次及后续监控入库", parent=win)
            win.destroy()

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=16, pady=(4, 14))
        self._btn(bar, "保存", save, primary=True).pack(side="right")
        self._btn(bar, "取消", win.destroy).pack(side="right", padx=(0, 8))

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
                        # 采集样本用于停止时生成违规统计报告
                        self.rt_samples.append({
                            "t": round(t, 3),
                            "risk": float(st.risk),
                            "conditions": list(st.conditions),
                        })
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
            # 预警/严重事件一律截图留证（报告里要点开查看，与是否上报无关）
            snap = ""
            try:
                snap = os.path.join(self.snap_dir,
                                    f"{top.t:06.1f}_{top.code}.jpg".replace(".", "_", 1))
                cv2.imwrite(snap, frame)
                top.snapshot = snap
            except Exception:
                snap = ""
            if self.auto_alert_var.get():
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
        self._stop_monitor(gen_report=False)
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
