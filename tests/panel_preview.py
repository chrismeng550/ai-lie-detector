"""面板外观预览：不依赖真实终端，直接打印"分析中"某一刻的完整画面。"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from liedetector.progress import Panel, Stage  # noqa: E402

STAGES = [("probe", "读取视频"), ("audio", "抽取音轨"), ("visual", "画面分析"),
          ("prosody", "语音韵律"), ("text", "语音/字幕"), ("feat", "文本特征"),
          ("fuse", "融合判定"), ("report", "生成报告")]


def main():
    p = Panel([Stage(k, t) for k, t in STAGES], enabled=True)
    p.tty = False                      # 只借用状态机，不真画

    p.update("probe", 1.0, "解析容器信息")
    p.done("probe", "36.5s · 640×480 · 有音轨")
    p.done("audio", "16kHz 单声道 · 36.5s")
    p.update("visual", 0.58, "已处理 21.2s / 36.5s")
    p.update("prosody", 0.0, "等待画面分析结束")

    print("\n".join(p._render_lines()))
    print()

    # 全部完成后的样子
    for k, s in [("visual", "人脸检出 100% · 压力均值 20.8"),
                 ("prosody", "F0 249Hz · 停顿 24% · 语速 6.0/s"),
                 ("text", "6 条字幕"), ("feat", "159 字 · 文本可疑 22"),
                 ("fuse", "可疑度 36 · 中低"), ("report", "report.html")]:
        p.done(k, s)
    print("\n".join(p._render_lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
