"""AI 检测系统 · 一体化主窗口。

打开就是一个软件窗口，顶部标签切换功能：
  · 考试检测   —— 摄像头实时监控 + 录像分析上报
  · 陈述分析   —— 画面 / 声音 / 文字 多模态分析
  · 工具       —— Web 服务、GitHub 同步、依赖安装

启动：双击 启动.bat，或  .venv\\Scripts\\python app.py
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import cheat_gui
import gui
from liedetector.gui_widgets import BG, BORDER, DIM, MUTED, PANEL, TEXT, font, init_fonts

APP_W, APP_H = 1220, 920
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")


class ToolsPage(tk.Frame):
    """工具页：Web 服务 / GitHub 同步 / 依赖安装。
    开发者：Mengxc
    """

    def __init__(self, master=None):
        super().__init__(master, bg=BG)
        self.proc: subprocess.Popen | None = None
        self.q: "queue.Queue[str]" = queue.Queue()
        self._build()
        self.after(200, self._drain)

    def _build(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=24, pady=(22, 8))
        tk.Label(head, text="工具", bg=BG, fg=TEXT,
                 font=font(20, True)).pack(side="left")
        tk.Label(head, text="服务与代码同步", bg=BG, fg=MUTED,
                 font=font(10)).pack(side="left", padx=(12, 0), pady=(8, 0))

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=24, pady=10)

        cards = [
            ("Web / 小程序接口服务",
             "启动后端，浏览器访问 http://127.0.0.1:8000/app/，\n"
             "前端与小程序通过 REST + WebSocket 调用。",
             "启动 Web 服务", self._toggle_web, "web_btn"),
            ("同步代码到 GitHub",
             "把本地改动提交并推送到 GitHub；\n"
             "先在网页建好空仓库 ai-lie-detector。",
             "立即同步", self._sync, "sync_btn"),
            ("安装 / 修复依赖",
             "重建 .venv 并安装 requirements.txt，\n"
             "换电脑或依赖损坏时用。",
             "安装依赖", self._deps, "deps_btn"),
        ]
        for title, desc, btn_text, cmd, key in cards:
            card = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                            highlightbackground=BORDER)
            card.pack(fill="x", pady=7, ipadx=4, ipady=4)
            tk.Label(card, text=title, bg=PANEL, fg=TEXT,
                     font=font(13, True)).pack(anchor="w", padx=16, pady=(10, 2))
            tk.Label(card, text=desc, bg=PANEL, fg=MUTED,
                     font=font(10), justify="left").pack(anchor="w", padx=16)
            b = tk.Button(card, text=btn_text, command=cmd, bg="#16404d",
                          fg="#d9f6fb", activebackground="#1c5566",
                          activeforeground="white", bd=0, relief="flat",
                          font=font(10), padx=16, pady=6, cursor="hand2")
            b.pack(anchor="w", padx=16, pady=(8, 12))
            setattr(self, key, b)

        tk.Label(wrap, text="运行日志", bg=BG, fg=MUTED,
                 font=font(10)).pack(anchor="w", pady=(14, 4))
        self.log = tk.Text(wrap, height=9, bg="#080c11", fg="#8fb8c8",
                           bd=0, highlightthickness=1,
                           highlightbackground=BORDER, font=font(10),
                           wrap="word")
        self.log.pack(fill="both", expand=True)

    def _say(self, s: str):
        self.q.put(s)

    def _drain(self):
        try:
            while True:
                s = self.q.get_nowait()
                self.log.insert("end", s + "\n")
                self.log.see("end")
        except queue.Empty:
            pass
        self.after(200, self._drain)

    def _run_bg(self, args, label):
        def worker():
            self._say(f"[{label}] 开始：{' '.join(args)}")
            try:
                p = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace")
                if label == "web":
                    self.proc = p
                for line in p.stdout:
                    self._say(line.rstrip())
                self._say(f"[{label}] 结束，退出码 {p.returncode}")
                if label == "web":
                    self.proc = None
                    self.after(0, lambda: self.web_btn.configure(text="启动 Web 服务"))
            except Exception as e:
                self._say(f"[{label}] 失败：{e}")
        threading.Thread(target=worker, daemon=True).start()

    def _toggle_web(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc = None
            self.web_btn.configure(text="启动 Web 服务")
            self._say("[web] 已停止")
        else:
            self.web_btn.configure(text="停止 Web 服务")
            self._run_bg([PY, "-m", "uvicorn", "web.server:app",
                          "--host", "0.0.0.0", "--port", "8000"], "web")

    def _sync(self):
        if not os.path.isfile(os.path.join(ROOT, ".git", "HEAD")):
            messagebox.showinfo("提示", "还没有初始化 Git 仓库")
            return
        self._run_bg(["git", "add", "-A"], "git-add")
        self._run_bg(["git", "commit", "-m", "sync from app"], "git-commit")
        self._run_bg(["git", "push", "origin", "main"], "git-push")

    def _deps(self):
        if not os.path.isfile(PY):
            self._run_bg(["python", "-m", "venv", "--system-site-packages", ".venv"], "venv")
        self._run_bg([PY, "-m", "pip", "install", "-r", "requirements.txt",
                      "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"], "pip")

    def on_close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class MainApp(tk.Tk):
    """开发者：Mengxc"""
    def __init__(self):
        super().__init__()
        self.title("AI 检测系统")
        self.configure(bg=BG)
        self.geometry(f"{APP_W}x{APP_H}")
        self.minsize(1100, 800)
        init_fonts(self)

        # 顶部标签栏
        nav = tk.Frame(self, bg="#0d131b", height=58)
        nav.pack(fill="x", side="top")
        nav.pack_propagate(False)
        tk.Label(nav, text="AI 检测系统", bg="#0d131b", fg=TEXT,
                 font=font(14, True)).pack(side="left", padx=(20, 26))

        self.nav_btns = {}
        for key, text in (("cheat", "考试检测"), ("stmt", "陈述分析"), ("tools", "工具")):
            b = tk.Button(nav, text=text, command=lambda k=key: self.show(k),
                          bg="#0d131b", fg=MUTED, activebackground="#16212c",
                          activeforeground=TEXT, bd=0, relief="flat",
                          font=font(11), padx=20, pady=14, cursor="hand2")
            b.pack(side="left")
            self.nav_btns[key] = b

        # 页面容器
        self.container = tk.Frame(self, bg=BG)
        self.container.pack(fill="both", expand=True)

        self.pages = {}
        self.pages["cheat"] = cheat_gui.App(self.container)
        self.pages["stmt"] = gui.App(self.container)
        self.pages["tools"] = ToolsPage(self.container)
        for page in self.pages.values():
            page.pack(fill="both", expand=True)

        self.current = "cheat"
        self.show("cheat")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def show(self, key: str):
        for k, page in self.pages.items():
            if k == key:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        for k, b in self.nav_btns.items():
            b.configure(bg="#16404d" if k == key else "#0d131b",
                        fg="#d9f6fb" if k == key else MUTED)
        self.current = key

    def _on_close(self):
        self.pages["cheat"]._on_close()
        self.pages["stmt"]._on_close()
        self.pages["tools"].on_close()
        # 关掉程序内打开的报告窗口
        try:
            from liedetector.report_view import VIEWERS
            for w in list(VIEWERS):
                try:
                    w.destroy()
                except Exception:
                    pass
            VIEWERS.clear()
        except Exception:
            pass
        self.destroy()


def main():
    MainApp().mainloop()


if __name__ == "__main__":
    main()
