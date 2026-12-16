"""生成演示素材：一段"有人陈述事情"的假视频（含中文语音 + 字幕）。

做法：
  1. 用 Windows 自带的中文语音（Huihui）逐句合成，得到每句的精确时长
  2. 拼成整段音频，同时生成 .srt 字幕
  3. 用一张人脸照片合成等长的视频，后半段故意加大头动/心率
  4. 用 ffmpeg 把音轨和视频合到一起

产出的视频是"前半段细节清楚、后半段开始含糊其辞"的陈述，
用来演示多模态分析流程，不代表真实说谎场景。
"""
from __future__ import annotations

import os
import subprocess
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from liedetector.audio import find_ffmpeg, load_wav, save_wav   # noqa: E402

SENTENCES = [
    "上周五晚上八点左右，我在公司加班，大概到十点半才离开。",
    "我走的时候办公室只剩我一个人，保安老张在门口值班。",
    "然后我直接开车回家了，路上在便利店买了瓶水。",
    "那个……具体几点到家，我记不太清了，好像是十一点多吧。",
    "我没进过财务室，那份文件，我真的不知道是谁放在我桌上的。",
    "反正我该说的都说了，可能有些细节，我一时想不起来。",
]
# 后三句故意放慢语速，模拟"开始斟酌措辞"的状态
RATES = [168, 168, 168, 150, 146, 146]
GAPS = [0.30, 0.30, 0.30, 0.75, 0.85, 0.90]
FPS = 30
SR = 16000


def tts_sentences(work: str):
    """逐句合成，返回 [(text, wav_path, duration)]"""
    import pyttsx3
    out = []
    for i, s in enumerate(SENTENCES):
        p = os.path.join(work, f"tts_{i:02d}.wav")
        if not os.path.isfile(p):
            e = pyttsx3.init()
            voices = e.getProperty("voices")
            zh = [v for v in voices if "zh" in str(getattr(v, "languages", [""])[0]).lower()
                  or "Chinese" in v.name]
            if zh:
                e.setProperty("voice", zh[0].id)
            e.setProperty("rate", RATES[i] if i < len(RATES) else 165)
            e.save_to_file(s, p)
            e.runAndWait()
            del e
        samples, sr = load_wav(p)
        out.append((s, p, samples, sr))
    return out


def build_audio_and_srt(items, work: str):
    """拼接音频 + 生成 srt。返回 (wav_path, srt_path, total_duration)"""
    from scipy.signal import resample_poly

    pieces, cues = [], []
    t = 0.0
    for idx, (text, _, samples, sr) in enumerate(items):
        if sr != SR:
            g = np.gcd(int(sr), SR)
            samples = resample_poly(samples, SR // g, int(sr) // g).astype(np.float32)
        # 去掉首尾静音，让时间轴更准
        thr = np.max(np.abs(samples)) * 0.03
        i = np.where(np.abs(samples) > thr)[0]
        if len(i):
            samples = samples[max(0, i[0] - 200): i[-1] + 200]
        dur = len(samples) / SR
        cues.append((t, t + dur, text))
        pieces.append(samples)
        t += dur
        gap = GAPS[idx] if idx < len(GAPS) else 0.30
        pieces.append(np.zeros(int(gap * SR), dtype=np.float32))
        t += gap
    t = max(t - GAPS[-1], 0.1)
    wav = save_wav(os.path.join(work, "statement.wav"), np.concatenate(pieces), SR)

    srt_path = os.path.join(work, "statement.srt")
    with open(srt_path, "w", encoding="utf-8") as f:
        for i, (a, b, txt) in enumerate(cues, 1):
            f.write(f"{i}\n{_ts(a)} --> {_ts(b)}\n{txt}\n\n")
    return wav, srt_path, t, cues


def _ts(x: float) -> str:
    h = int(x // 3600)
    m = int((x % 3600) // 60)
    s = int(x % 60)
    ms = int((x - int(x)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_video(base_img: str, duration: float, out_path: str):
    """合成等长人脸视频：前半段平静，后半段头动加大。"""
    img = cv2.imread(base_img)
    if img is None:
        raise RuntimeError("缺少人脸底图：" + base_img)
    h, w = img.shape[:2]
    scale = 480.0 / h
    img = cv2.resize(img, (int(w * scale), 480), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((480, 640, 3), dtype=np.uint8)
    canvas[:] = img.mean(axis=(0, 1))
    x0 = max(0, (640 - img.shape[1]) // 2)
    canvas[:, x0:x0 + img.shape[1]] = img[:, :640]

    wr = cv2.VideoWriter(out_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (640, 480))
    rng = np.random.default_rng(11)
    n = int(duration * FPS)
    for i in range(n):
        t = i / FPS
        # 后半段（约 60% 之后）头动明显变大
        stress = 0.0 if t < duration * 0.55 else min((t - duration * 0.55) / 3.0, 1.0)
        amp = 2.0 + 8.0 * stress
        dx = amp * np.sin(2 * np.pi * 0.11 * t)
        dy = 0.8 * amp * np.sin(2 * np.pi * 0.085 * t + 0.6)
        ang = (0.4 + 1.8 * stress) * np.sin(2 * np.pi * 0.045 * t)
        M = cv2.getRotationMatrix2D((320, 240), ang, 1.0)
        M[0, 2] += dx
        M[1, 2] += dy
        frame = cv2.warpAffine(canvas, M, (640, 480), borderMode=cv2.BORDER_REPLICATE)
        frame = frame.astype(np.float32)

        bpm = 68 + 32 * stress
        ph = 2 * np.pi * (bpm / 60.0) * t
        pulse = (2.0 + 1.2 * stress) * np.sin(ph)
        drift = 3.0 * np.sin(2 * np.pi * 0.03 * t)
        frame[:, :, 1] += pulse + drift
        frame[:, :, 0] += drift * 0.6
        frame[:, :, 2] += drift * 0.4
        frame += rng.normal(0, 1.2, frame.shape).astype(np.float32)
        wr.write(np.clip(frame, 0, 255).astype(np.uint8))
    wr.release()
    return out_path


def mux(video: str, wav: str, out: str):
    ff = find_ffmpeg()
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y",
           "-i", video, "-i", wav, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
           "-ar", "44100", "-shortest", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        raise RuntimeError("合成失败：" + (r.stderr or "")[:300])
    return out


def main():
    work = os.path.join(ROOT, "output", "demo")
    os.makedirs(work, exist_ok=True)
    base = os.path.join(ROOT, "assets", "face_sample.jpg")
    if not os.path.isfile(base):
        print("[错误] 缺少 assets/face_sample.jpg，请先跑 tests/selftest.py 下载")
        return 2

    print("[1/4] 合成中文语音 …")
    items = tts_sentences(work)
    print("[2/4] 拼接音频与字幕 …")
    wav, srt, dur, _ = build_audio_and_srt(items, work)
    print(f"      音频 {dur:.1f}s -> {wav}")
    print("[3/4] 合成人脸视频 …")
    vid = build_video(base, dur, os.path.join(work, "silent.mp4"))
    print("[4/4] 合并音视频 …")
    out = mux(vid, wav, os.path.join(work, "statement.mp4"))
    print(f"\n完成：{out}")
    print(f"字幕：{srt}")
    print(f"时长：{dur:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
