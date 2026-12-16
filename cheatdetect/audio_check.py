"""录像音轨异常检测：识别持续人声 / 环境交谈。

只做「有没有人声、占多长」的可靠判断，不强行区分说话人身份
（轻量聚类在单人语音上容易误分成两人，宁可少报也不乱报）。
"""
from __future__ import annotations

import os
from typing import Dict, List

import numpy as np

try:
    from liedetector import audio as _audio
    from liedetector.progress import quiet_stderr
    from .core import Event
except ImportError:
    from ..liedetector import audio as _audio
    from ..liedetector.progress import quiet_stderr
    from ..cheatdetect.core import Event


def _speech_segments(samples: np.ndarray, sr: int) -> List[tuple]:
    """基于短时能量做语音活动检测，返回合并后的 (start, end) 秒区间。"""
    if samples is None or len(samples) < sr * 0.2:
        return []
    win = int(0.025 * sr)
    hop = int(0.010 * sr)
    n = 1 + max(0, (len(samples) - win) // hop)
    if n <= 0:
        return []
    # 向量化短时 RMS
    idx = np.arange(n)[:, None] * hop + np.arange(win)[None, :]
    frames = samples[idx]
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    noise_floor = float(np.percentile(rms, 20))
    thr = max(0.008, noise_floor * 3.0)
    active = rms > thr

    segs: List[tuple] = []
    start = None
    for i, on in enumerate(active):
        t = i * hop / float(sr)
        if on and start is None:
            start = t
        elif not on and start is not None:
            segs.append((start, t))
            start = None
    dur = len(samples) / float(sr)
    if start is not None:
        segs.append((start, dur))

    # 合并短间隙（<=0.35s），丢弃过短片段（<0.3s）
    merged: List[tuple] = []
    for a, b in segs:
        if merged and a - merged[-1][1] <= 0.35:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return [(a, b) for a, b in merged if b - a >= 0.3]


def analyze_audio(video_path: str, out_dir: str,
                  wav_path: str = "") -> Dict:
    """分析视频音轨。返回摘要与 Event 列表（无音轨/失败时返回 has_audio=False）。"""
    info = {"has_audio": False, "speech_ratio": 0.0, "speech_seconds": 0.0,
            "longest_speech": 0.0, "segments": [], "events": [], "error": ""}
    try:
        probe = _audio.probe(video_path)
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
        return info
    if not probe.get("has_audio"):
        return info
    info["has_audio"] = True
    wav = wav_path or os.path.join(out_dir, "audio.wav")
    try:
        if not os.path.isfile(wav):
            with quiet_stderr(True):
                _audio.extract_wav(video_path, wav, 16000)
        samples, sr = _audio.load_wav(wav)
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
        return info

    dur = len(samples) / float(sr) if len(samples) else 0.0
    segs = _speech_segments(samples, sr)
    speech_sec = float(sum(b - a for a, b in segs))
    longest = float(max((b - a for a, b in segs), default=0.0))
    ratio = speech_sec / dur if dur > 0 else 0.0
    info.update({
        "speech_ratio": round(ratio, 3),
        "speech_seconds": round(speech_sec, 2),
        "longest_speech": round(longest, 2),
        "segments": [(round(a, 2), round(b, 2)) for a, b in segs[:40]],
        "duration": round(dur, 2),
    })

    events: List[Event] = []
    if speech_sec >= 2.5 and ratio >= 0.18:
        score = 40.0
        detail = (f"人声占比 {ratio * 100:.0f}%，共 {speech_sec:.1f}s，"
                  f"最长连续 {longest:.1f}s（可能本人读题或他人提示，需人工复核）")
        ev = Event(0.0, "audio_voice", "持续人声 / 环境交谈", 2, score, detail)
        events.append(ev)
    info["events"] = events
    return info
