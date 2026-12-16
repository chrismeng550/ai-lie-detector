"""多模态陈述分析（命令行入口）。

用法：
    python analyze_statement.py -v 视频.mp4
    python analyze_statement.py -v 视频.mp4 -s 字幕.srt
    python analyze_statement.py -v 视频.mp4 --asr --asr-model small
    python analyze_statement.py -v 视频.mp4 --window 2 --calib 6

真正的流程在 liedetector/pipeline.py，这里只负责终端面板与结果打印。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time

from liedetector import statement_report
from liedetector.config import DISCLAIMER
from liedetector.pipeline import STAGES, run_statement
from liedetector.progress import Panel, Stage, _cut


def parse_args():
    p = argparse.ArgumentParser(
        description="多模态陈述分析（画面 + 语音 + 字幕），不是测谎仪",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-v", "--video", required=True, help="视频文件路径")
    p.add_argument("-s", "--subtitle", default=None, help="字幕文件 .srt/.vtt/.txt")
    p.add_argument("--asr", dest="asr", action="store_true", help="强制启用语音转文字")
    p.add_argument("--no-asr", dest="asr", action="store_false", help="禁用语音转文字")
    p.set_defaults(asr=None)
    p.add_argument("--asr-model", default="small",
                   help="Whisper 模型：tiny/base/small/medium（默认 small）")
    p.add_argument("--window", type=float, default=2.0, help="分析窗口秒数（默认 2）")
    p.add_argument("--calib", type=float, default=8.0, help="画面基线校准秒数（默认 8）")
    p.add_argument("-o", "--out", default=None, help="输出目录")
    p.add_argument("--annotate", action="store_true", help="额外输出带叠加层的视频")
    p.add_argument("--diarize", action="store_true",
                   help="启用说话人分离（区分 A/B 说了什么，无需 token）")
    p.add_argument("--lipmotion", action="store_true",
                   help="启用嘴部动作检测（谁在张嘴，非唇语转文字）")
    p.add_argument("--speakers", type=int, default=None,
                   help="预计说话人数，如 2；不传则自动尝试 1~3")
    p.add_argument("--hf-token", default="",
                   help="HuggingFace token（配 EXAM_USE_PYANNOTE=1 时用 pyannote 更准）")
    p.add_argument("--no-ui", action="store_true", help="关闭实时面板，只打日志")
    return p.parse_args()


def main():
    args = parse_args()
    video = os.path.abspath(args.video)
    if not os.path.isfile(video):
        print(f"[错误] 找不到视频文件：{video}")
        return 2

    out_dir = args.out or os.path.join("output", "stmt_" + time.strftime("%Y%m%d_%H%M%S"))
    panel = Panel([Stage(k, t) for k, t in STAGES], enabled=not args.no_ui)
    print("\n 说明：本工具给出的是「紧张 / 回避」特征强度，不是「说谎」的判定。\n")
    panel.start()

    def cb(key, event, data):
        if event == "start":
            panel.update(key, 0.0, data or "")
        elif event == "update":
            panel.update(key, data.get("pct", 0.0), data.get("detail", ""))
        elif event == "done":
            panel.done(key, data or "")
        elif event == "skip":
            panel.skip(key, data or "")
        elif event == "fail":
            panel.fail(key, data or "")

    t0 = time.time()
    try:
        out = run_statement(video, subtitle_path=args.subtitle, use_asr=args.asr,
                            asr_model=args.asr_model, window=args.window,
                            calib=args.calib, out_dir=out_dir,
                            annotate=args.annotate, cb=cb,
                            diarize=args.diarize, lipmotion=args.lipmotion,
                            num_speakers=args.speakers, hf_token=args.hf_token)
    except Exception as e:
        print(f"\n[错误] {e}")
        return 3

    res = out["res"]
    # 报告里那张"分析流程"表要等面板跑完才有内容，重新导出一次
    steps = [{"title": s.title,
              "status": {"done": "完成", "skip": "跳过", "fail": "失败",
                         "wait": "—", "run": "进行中"}[s.status],
              "detail": s.line_detail} for s in panel.stages]
    files = statement_report.export(res, out_dir, steps=steps,
                                    subtitle_source=out["src_label"])
    panel.finish()

    # ---------------- 终端结论 ----------------
    ch = res.channel_means

    def fmt(v):
        return "  —  " if v is None or v != v else f"{v:5.1f}"

    print("=" * 74)
    print(f"  可疑度  {res.overall:5.1f} / 100    等级：{res.level}    置信度 {res.confidence * 100:.0f}%")
    print(f"  {res.verdict}")
    print("-" * 74)
    print(f"  画面 {fmt(ch.get('visual'))}   声音 {fmt(ch.get('prosody'))}   文字 {fmt(ch.get('text'))}")
    print("-" * 74)
    for r in res.top_reasons[:4]:
        print(f"  · {r}")
    print("-" * 74)

    show = res.windows if len(res.windows) <= 20 else res.windows[:10]
    try:
        term_w = max(shutil.get_terminal_size((100, 24)).columns - 1, 60)
    except Exception:
        term_w = 99
    print(f"  逐段分析（共 {len(res.windows)} 段{'，仅显示前 10 段' if len(res.windows) > 20 else ''}）：")
    print(f"    {'时间段':<14}{'画面':>6}{'声音':>6}{'文字':>6}{'综合':>6}   依据")
    for w in show:
        v = "  — " if w.visual is None else f"{w.visual:5.0f}"
        p = "  — " if w.prosody is None else f"{w.prosody:5.0f}"
        t = "  — " if w.text is None else f"{w.text:5.0f}"
        r = "；".join(w.reasons) or ("校准中" if w.warming else "—")
        print(_cut(f"    {w.label:<14}{v:>6}{p:>6}{t:>6}{w.score:>6.0f}   {r}", term_w))
    print("=" * 74)
    print(f"  报告：{files['html']}")
    if out.get("annotate"):
        print(f"  视频：{os.path.abspath(out['annotate'])}")
    print(f"  耗时：{time.time() - t0:.1f}s")
    print("\n" + DISCLAIMER + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
