"""程序内报告查看器：用内嵌浏览器打开 HTML 报告，不跳外部浏览器。"""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import unquote, urlparse


def _file_uri(path: str) -> str:
    """把本地路径转成规范的 file:/// URI。

    tkinterweb 的 load_file 只会简单拼接 ``file://`` + 路径，在 Windows 上
    会形成非法的 ``file://D:\\...``，导致页面显示"Oops 页面未找到"。
    用 pathlib.as_uri() 生成 ``file:///D:/...`` 可正确加载。
    """
    return Path(path).resolve().as_uri()


VIEWERS: list = []          # 防止被 GC


def _open_image_window(path: str, master: tk.Misc, title: str = "违规截图"):
    """独立窗口显示一张图片，带自己的关闭按钮；关闭不影响报告窗口。"""
    if not path or not os.path.isfile(path):
        messagebox.showinfo("提示", "截图文件不存在", parent=master)
        return None
    try:
        from PIL import Image, ImageTk
    except Exception:
        os.startfile(path)  # type: ignore[attr-defined]
        return None
    win = tk.Toplevel(master)
    win.title(title)
    win.configure(bg="#0a0e13")
    win.transient(master)
    VIEWERS.append(win)

    bar = tk.Frame(win, bg="#111821", height=40)
    bar.pack(fill="x", side="top")
    bar.pack_propagate(False)
    name = os.path.basename(path)
    tk.Label(bar, text=name, bg="#111821", fg="#e6edf3",
             font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=12)
    tk.Button(bar, text="关闭", command=lambda: _close_viewer(win),
              bg="#18222e", fg="#9fb0c2", bd=0, relief="flat",
              font=("Microsoft YaHei UI", 9), padx=10,
              cursor="hand2").pack(side="right", padx=8, pady=6)

    canvas = tk.Canvas(win, bg="#05070a", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    try:
        img = Image.open(path).convert("RGB")
        img.load()
        base_w, base_h = img.size
        # 限制最大显示尺寸，保持比例
        scale = min(960 / max(base_w, 1), 700 / max(base_h, 1), 1.0)
        disp_w, disp_h = max(1, int(base_w * scale)), max(1, int(base_h * scale))
        disp = img.resize((disp_w, disp_h))
        photo = ImageTk.PhotoImage(disp)
        item = canvas.create_image(disp_w // 2, disp_h // 2, anchor="center", image=photo)
        canvas._photo = photo  # 防 GC
        win.geometry(f"{disp_w + 24}x{disp_h + 70}")
        win.resizable(False, False)
    except Exception as e:
        tk.Label(canvas, text=f"图片打开失败：{e}", bg="#05070a", fg="#f87171",
                 font=("Microsoft YaHei UI", 11)).pack(expand=True)
    win.protocol("WM_DELETE_WINDOW", lambda: _close_viewer(win))
    return win


def _close_viewer(win):
    if win in VIEWERS:
        VIEWERS.remove(win)
    win.destroy()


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

    report_dir = os.path.dirname(os.path.abspath(path))

    def on_link_click(url):
        """截图链接用独立图片窗口打开；其余链接走默认导航。"""
        try:
            parsed = urlparse(url)
            local = unquote(parsed.path)
            # Windows: file:///D:/... 的 path 是 /D:/...，去掉盘符前多余斜杠
            if os.name == "nt" and len(local) >= 3 and local[0] == "/" and local[2] == ":":
                local = local[1:]
            if parsed.scheme == "file" or (not parsed.scheme and not parsed.netloc):
                # 相对路径（snapshots/xxx.jpg）基于报告目录解析
                candidate = local if os.path.isabs(local) else os.path.join(report_dir, local)
                if candidate.lower().endswith((".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif")):
                    _open_image_window(candidate, win, "违规截图")
                    return
        except Exception:
            pass
        frame.load_url(url)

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
    tk.Button(bar, text="关闭", command=lambda: _close_viewer(win),
              bg="#18222e", fg="#9fb0c2", bd=0, relief="flat",
              font=("Microsoft YaHei UI", 9), padx=10,
              cursor="hand2").pack(side="right", pady=6)

    frame = HtmlFrame(win, messages_enabled=False, on_link_click=on_link_click)
    frame.pack(fill="both", expand=True)
    try:
        frame.load_file(_file_uri(path))
    except Exception as e:
        messagebox.showerror("报告打开失败", str(e))
        _close_viewer(win)
        return None

    win.protocol("WM_DELETE_WINDOW", lambda: _close_viewer(win))
    return win
