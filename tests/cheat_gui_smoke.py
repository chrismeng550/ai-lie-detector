"""作弊检测 GUI 冒烟测试：抓取实时监控页与录像分析结果页。"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cheat_gui
from tests.win_capture import capture, toplevel_hwnd

VIDEO = os.path.join(ROOT, "output", "demo", "statement.mp4")
OUT = os.path.join(ROOT, "output", "gui_shots")


def main():
    import tkinter as tk
    os.makedirs(OUT, exist_ok=True)
    root = tk.Tk()
    root.title("考试异常行为检测 · 冒烟测试")
    root.geometry("1240x920+60+30")
    app = cheat_gui.App(root, standalone=True)
    app.pack(fill="both", expand=True)
    root.lift()
    root.focus_force()
    app.an_video_var.set(VIDEO)

    state = {"done": False, "t0": time.time()}

    def grab(name):
        if root.state() == "iconic":
            root.state("normal")
        root.lift()
        root.focus_force()
        root.update()
        img = capture(toplevel_hwnd(root))
        path = os.path.join(OUT, name)
        img.save(path)
        print("shot", path, img.size)

    def tick():
        if not state["done"] and app.result is not None:
            state["done"] = True
            app.after(500, lambda: (grab("cheat_2_analysis.png"),
                                    app.after(300, app._on_close)))
            return
        app.after(300, tick)

    app.after(500, lambda: grab("cheat_1_realtime.png"))
    app.after(900, lambda: app.nb.select(1))
    app.after(1300, app._start_analysis)
    app.after(1500, tick)
    root.mainloop()
    print("done")


if __name__ == "__main__":
    main()
