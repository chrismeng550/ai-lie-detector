"""程序内报告查看器：用内嵌浏览器打开 HTML 报告，不跳外部浏览器。"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk

VIEWERS: list = []          # 防止被 GC


def open_report(path: str, title: str = "分析报告", master: tk.Misc | None = None):
    """在程序内弹一个窗口显示 HTML 报告。tkinterweb 不可用时回退到系统浏览器。"""
    if not path or not os.path.isfile(path):
        messagebox.showinfo("提示", "还没有生成报告，请先完成一次分析。")
        return None
    try:
        from tkinterweb import HtmlFrame
    except Exception:
        os.startfile(path)  # type: ignore[attr-defined]
        return None

    win = tk.Toplevel(master)
    win.title(title)
    win.geometry("1120x860")
    win.configure(bg="#0a0e13")
    win.transient(master)
    VIEWERS.append(win)

    # 顶部工具条
    bar = tk.Frame(win, bg="#111821", height=42)
    bar.pack(fill="x", side="top")
    bar.pack_propagate(False)
    tk.Label(bar, text=title, bg="#111821", fg="#e6edf3",
             font=("Microsoft YaHei UI", 11, "bold")).pack(side="left", padx=14)

    def external():
        os.startfile(path)  # type: ignore[attr-defined]

    tk.Button(bar, text="用浏览器打开", command=external,
              bg="#18222e", fg="#9fb0c2", bd=0, relief="flat",
              font=("Microsoft YaHei UI", 9), padx=10,
              cursor="hand2").pack(side="right", padx=8, pady=6)
    tk.Button(bar, text="关闭", command=win.destroy,
              bg="#18222e", fg="#9fb0c2", bd=0, relief="flat",
              font=("Microsoft YaHei UI", 9), padx=10,
              cursor="hand2").pack(side="right", pady=6)

    frame = HtmlFrame(win, messages_enabled=False)
    frame.pack(fill="both", expand=True)
    try:
        frame.load_file(path)
    except Exception as e:
        messagebox.showerror("报告打开失败", str(e))
        win.destroy()
        return None

    win.protocol("WM_DELETE_WINDOW",
                 lambda: (VIEWERS.remove(win) if win in VIEWERS else None, win.destroy()))
    return win
