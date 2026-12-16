"""GUI 冒烟测试：自动走完 分析 -> 回放，并在几个时刻截屏。

不是给人用的，是给开发时验证界面用的。
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import gui  # noqa: E402
from tests.win_capture import capture, toplevel_hwnd  # noqa: E402

VIDEO = os.path.join(ROOT, "output", "demo", "statement.mp4")
SUB = os.path.join(ROOT, "output", "demo", "statement.srt")
OUT = os.path.join(ROOT, "output", "gui_shots")


def main():
    os.makedirs(OUT, exist_ok=True)
    app = gui.App()
    app.geometry("+60+30")
    # 不要用 -topmost：Windows 下置顶窗口在分析线程开始后会被系统最小化，
    # PrintWindow 本身不受遮挡影响，所以这里只需要 lift / focus 即可。
    app.lift()
    app.focus_force()
    app.video_path = VIDEO
    app.sub_path = SUB
    app.lb_file.configure(text=os.path.basename(VIDEO), fg=gui.TEXT)
    app.lb_sub.configure(text="字幕：statement.srt", fg="#8fd3a0")

    st = {"mid": False, "play": False, "t0": time.time()}

    def grab(name):
        # 某些 Windows 环境下长任务会让 Tk 顶层窗口进入 iconic 状态，
        # 截图前先恢复窗口，保证 PrintWindow 拿到真实尺寸。
        if app.state() == "iconic":
            app.state("normal")
        app.lift()
        app.focus_force()
        app.update()
        img = capture(toplevel_hwnd(app))
        p = os.path.join(OUT, name)
        img.save(p)
        print("shot", p, img.size, img.getextrema())

    def tick():
        el = time.time() - st["t0"]
        if not st["mid"] and el > 14 and app.out is None:
            st["mid"] = True
            grab("1_analysis.png")
        if app.out is not None and not st["play"]:
            st["play"] = True
            app.after(3200, on_play)
            return
        app.after(300, tick)

    def on_play():
        grab("2_playback.png")
        app._stop_play()
        app._seek_to(29.0)
        app.after(700, on_high)

    def on_high():
        grab("3_high.png")
        app.after(300, app._on_close)

    app.after(900, app._start)
    app.after(1500, tick)
    app.mainloop()
    print("done")


if __name__ == "__main__":
    main()
