"""AI 面部压力信号分析（俗称"AI 测谎仪"的科学版）。

用法：
    python main.py                          # 打开摄像头实时分析
    python main.py -s video.mp4             # 分析视频文件
    python main.py -s 0 --display           # 摄像头 + 实时窗口
    python main.py -s video.mp4 --calib 10  # 校准 10 秒
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from liedetector.analyzer import analyze
from liedetector.config import DISCLAIMER, Config
from liedetector.report import export_all

BANNER = r"""
  ___   _____   _   _   _     ___ ___   _____
 / _ \ |_   _| | | | | | |   |_ _| __| |___  |
| |_| |  | |   | |_| | | |__  | || _|     / /
 \__\_\  |_|    \___/  |____| |___|___|  /_/   AI Stress Monitor
"""


def parse_args():
    p = argparse.ArgumentParser(
        description="基于摄像头视频的面部压力信号分析（不是测谎仪）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-s", "--source", default="0",
                   help="视频文件路径，或摄像头序号（默认 0）")
    p.add_argument("-o", "--out", default=None, help="输出目录（默认 output/时间戳）")
    p.add_argument("--calib", type=float, default=12.0, help="基线校准秒数（默认 12）")
    p.add_argument("--max-seconds", type=float, default=0.0, help="最多分析多少秒（0=不限）")
    p.add_argument("--stride", type=int, default=1, help="跳帧间隔（2=每两帧取一帧，提速）")
    p.add_argument("--threshold", type=float, default=55.0, help="高压力片段阈值")
    p.add_argument("--display", action="store_true", help="实时显示窗口（按 q 退出）")
    p.add_argument("--no-video", action="store_true", help="不输出带标注的视频")
    p.add_argument("--no-landmarks", action="store_true", help="不画关键点网格")
    p.add_argument("--quiet", action="store_true", help="安静模式")
    return p.parse_args()


def main():
    args = parse_args()
    print(BANNER)
    print("  " + "-" * 68)
    print("  说明：本工具测量的是「压力/唤醒水平」，不是「说谎」。")
    print("       科学界共识：单靠面部视频无法可靠识别谎言。")
    print("  " + "-" * 68 + "\n")

    src = args.source
    if src.isdigit():
        src = int(src)

    cfg = Config(calib_seconds=args.calib, score_threshold=args.threshold,
                 max_seconds=args.max_seconds,
                 save_annotated_video=not args.no_video,
                 draw_landmarks=not args.no_landmarks,
                 verbose=not args.quiet)

    out_dir = args.out or os.path.join("output", time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    annotate_path = None
    if not args.no_video:
        annotate_path = os.path.join(out_dir, "annotated.mp4")

    t0 = time.time()
    try:
        res = analyze(src, cfg, annotate_path=annotate_path,
                      stride=max(1, args.stride), display=args.display)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 1
    except Exception as e:
        print(f"\n[错误] {e}")
        if isinstance(src, int):
            print("提示：摄像头打不开时，先关掉占用摄像头的软件（微信/腾讯会议等），"
                  "或换一个序号试试（1、2…）。")
        return 2

    files = export_all(res, cfg, out_dir)
    s = res.summary

    print("\n" + "=" * 70)
    print("  分析完成")
    print("=" * 70)
    print(f"  时长            {s['duration_sec']:.1f} s   （分析 {s['frames_analyzed']} 帧，"
          f"人脸检出率 {s['face_detect_rate'] * 100:.0f}%）")
    print(f"  平均压力指数    {s['score_mean']} / 100      峰值 {s['score_max']}"
          f" @ {s['score_max_time']}s")
    print(f"  平均心率        {s['hr_mean']} bpm          HRV {s['hrv_mean']} ms")
    print(f"  平均眨眼        {s['blink_rate_mean']} 次/分")
    segs = s.get("segments") or []
    print(f"  高压力片段      {len(segs)} 段")
    for seg in segs[:5]:
        print(f"      · {seg['start']:.1f}s → {seg['end']:.1f}s  峰值 {seg['peak']:.0f}")
    if s.get("top_factors"):
        top = "、".join(f"{k}({v * 100:.0f}%)" for k, v in s["top_factors"][:3])
        print(f"  主要影响因子    {top}")
    print("-" * 70)
    print(f"  报告  {files['html']}")
    print(f"  图表  {files['png']}")
    print(f"  数据  {files['csv']}")
    if res.meta.get("annotated_video"):
        print(f"  视频  {res.meta['annotated_video']}")
    print(f"  耗时  {time.time() - t0:.1f}s")
    print("=" * 70)
    print("\n" + DISCLAIMER + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
