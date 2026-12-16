"""自检脚本：不需要摄像头，也能验证整条流水线是否正常。

做法：拿一张人脸照片合成一段"假视频"，分两个阶段：
    0 ~ 14s   平静期：心率 68 bpm，几乎不动
    14 ~ 38s  紧张期：心率 96 bpm，头动变大，光照轻微抖动
（脉搏是在绿色通道注入的正弦波，模拟血液容积变化。）

然后跑完整分析流程，检查三件事：
    1. 人脸能不能稳定检出
    2. rPPG 能不能把两个阶段的心率还原出来
    3. 压力指数会不会跟着升高
"""
from __future__ import annotations

import os
import sys
import urllib.request

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from liedetector.analyzer import analyze          # noqa: E402
from liedetector.config import Config             # noqa: E402
from liedetector.report import export_all         # noqa: E402

FACE_URLS = [
    "https://gcore.jsdelivr.net/gh/ageitgey/face_recognition@master/examples/obama.jpg",
    "https://cdn.jsdelivr.net/gh/ageitgey/face_recognition@master/examples/obama.jpg",
    "https://raw.githubusercontent.com/ageitgey/face_recognition/master/examples/obama.jpg",
]

CALM_BPM, STRESS_BPM = 68.0, 96.0
SWITCH_T = 14.0
DURATION = 38.0
FPS = 30


def get_face_image(path: str) -> np.ndarray:
    if not os.path.isfile(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        print("[1/4] 下载测试人脸图 …")
        last = None
        for url in FACE_URLS:
            try:
                urllib.request.urlretrieve(url, path)
                if os.path.getsize(path) > 5000:
                    break
            except Exception as e:
                last = e
        else:
            raise RuntimeError(f"测试图片下载失败（可手动放一张人脸图到 {path}）：{last}")

    img = cv2.imread(path)
    if img is None:
        raise RuntimeError("测试图片读取失败")
    h, w = img.shape[:2]
    scale = 480.0 / h
    img = cv2.resize(img, (int(w * scale), 480), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((480, 640, 3), dtype=np.uint8)
    canvas[:] = img.mean(axis=(0, 1))
    x0 = max(0, (640 - img.shape[1]) // 2)
    canvas[:, x0:x0 + img.shape[1]] = img[:, :640]
    return canvas


def make_clip(base: np.ndarray, out_path: str) -> str:
    print(f"[2/4] 合成测试视频：0~{SWITCH_T:.0f}s 平静 {CALM_BPM:.0f}bpm，"
          f"{SWITCH_T:.0f}s 后紧张 {STRESS_BPM:.0f}bpm")
    wr = cv2.VideoWriter(out_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (640, 480))
    rng = np.random.default_rng(7)
    phase = 0.0                     # 0=平静 1=紧张，切换时做 1 秒过渡
    for i in range(int(DURATION * FPS)):
        t = i / FPS
        target = 1.0 if t >= SWITCH_T else 0.0
        phase += np.clip(target - phase, -1.0 / FPS, 1.0 / FPS)

        # 头动幅度随紧张度放大
        amp = 2.0 + 6.0 * phase
        dx = amp * np.sin(2 * np.pi * 0.13 * t)
        dy = (amp * 0.7) * np.sin(2 * np.pi * 0.09 * t + 0.7)
        ang = (0.4 + 1.6 * phase) * np.sin(2 * np.pi * 0.05 * t)
        M = cv2.getRotationMatrix2D((320, 240), ang, 1.0)
        M[0, 2] += dx
        M[1, 2] += dy
        frame = cv2.warpAffine(base, M, (640, 480), borderMode=cv2.BORDER_REPLICATE)
        frame = frame.astype(np.float32)

        # 心跳：频率随紧张度线性上升，相位连续累加避免跳变
        bpm = CALM_BPM + (STRESS_BPM - CALM_BPM) * phase
        if i == 0:
            ph = 0.0
        ph += 2 * np.pi * (bpm / 60.0) / FPS
        pulse = (2.0 + 1.0 * phase) * np.sin(ph)

        # 缓慢光照漂移 + 紧张期的高频抖动
        drift = 3.0 * np.sin(2 * np.pi * 0.03 * t)
        flicker = 1.2 * phase * np.sin(2 * np.pi * 1.7 * t)
        frame[:, :, 1] += pulse + drift + flicker
        frame[:, :, 0] += drift * 0.6 + flicker * 0.5
        frame[:, :, 2] += drift * 0.4 + flicker * 0.5

        frame += rng.normal(0, 1.2, frame.shape).astype(np.float32)
        wr.write(np.clip(frame, 0, 255).astype(np.uint8))
    wr.release()
    return out_path


def _phase_stats(res, t0, t1):
    seg = [r for r in res.series if t0 <= r["t"] <= t1 and r.get("score") is not None]
    if not seg:
        return None, None
    hr = [r["hr"] for r in seg if r.get("hr")]
    sc = [r["score"] for r in seg]
    return (float(np.mean(hr)) if hr else None), float(np.mean(sc))


def main():
    work = os.path.join(ROOT, "output", "selftest")
    os.makedirs(work, exist_ok=True)
    base = get_face_image(os.path.join(ROOT, "assets", "face_sample.jpg"))
    clip = make_clip(base, os.path.join(work, "synthetic.mp4"))

    print("[3/4] 跑分析流水线 …")
    cfg = Config(calib_seconds=8.0, verbose=True)
    res = analyze(clip, cfg, annotate_path=os.path.join(work, "annotated.mp4"),
                  stride=1, display=False)

    print("[4/4] 生成报告 …")
    files = export_all(res, cfg, work)

    hr_calm, sc_calm = _phase_stats(res, 4.0, SWITCH_T - 1.0)
    hr_stress, sc_stress = _phase_stats(res, SWITCH_T + 10.0, DURATION)
    s = res.summary

    print("\n" + "-" * 62)
    print(f"  人脸检出率      {s['face_detect_rate'] * 100:.0f}%")
    print(f"  心率 平静期     {hr_calm if hr_calm is None else round(hr_calm, 1)} bpm"
          f"   （真值 {CALM_BPM:.0f}）")
    print(f"  心率 紧张期     {hr_stress if hr_stress is None else round(hr_stress, 1)} bpm"
          f"   （真值 {STRESS_BPM:.0f}）")
    print(f"  压力指数 平静   {sc_calm if sc_calm is None else round(sc_calm, 1)}")
    print(f"  压力指数 紧张   {sc_stress if sc_stress is None else round(sc_stress, 1)}")
    print(f"  报告            {files['html']}")

    ok = True
    if s["face_detect_rate"] < 0.9:
        print("  [!] 人脸检出率偏低")
        ok = False
    if hr_calm is None or abs(hr_calm - CALM_BPM) > 6:
        print(f"  [!] 平静期心率偏差过大：{hr_calm} vs {CALM_BPM}")
        ok = False
    if hr_stress is None or abs(hr_stress - STRESS_BPM) > 8:
        print(f"  [!] 紧张期心率偏差过大：{hr_stress} vs {STRESS_BPM}")
        ok = False
    if sc_calm is None or sc_stress is None or sc_stress - sc_calm < 10:
        print(f"  [!] 压力指数没有随心率升高而上升：{sc_calm} -> {sc_stress}")
        ok = False
    print("-" * 62)
    print("  自检通过 ✓" if ok else "  自检存在问题 ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
