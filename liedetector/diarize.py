"""说话人分离（轻量版，无需 HuggingFace token）。

思路：对每个语音片段提取声学特征（MFCC 近似 + 基频统计），
做无监督聚类，把片段归属到说话人 A / B / C …。
只做"谁在什么时候说话"的相对区分，不识别真实身份。

如果将来配置了 pyannote（token + 模型），可用 pyannote_diarize() 替换得更准。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import numpy as np
from scipy import signal as sp_signal
from scipy.cluster.vq import kmeans2

from .audio import load_wav
from .prosody import _f0_autocorr, _frame_signal


@dataclass
class Turn:
    """开发者：Mengxc"""
    start: float
    end: float
    speaker: str          # SPEAKER_00 / 01 / ...
    confidence: float = 1.0


def _mfcc(samples: np.ndarray, sr: int, n_mfcc: int = 13) -> np.ndarray:
    """用 FFT + 梅尔滤波器组算 MFCC（不依赖 librosa）。"""
    win = int(0.025 * sr)
    hop = int(0.010 * sr)
    frames = _frame_signal(samples.astype(np.float64), win, hop)
    if frames.size == 0:
        return np.zeros((0, n_mfcc))
    frames = frames * np.hanning(win)[None, :]

    # 梅尔滤波器组
    n_fft = 512
    fmin, fmax = 80.0, 7600.0
    def hz2mel(f): return 2595.0 * np.log10(1.0 + f / 700.0)
    def mel2hz(m): return 700.0 * (10 ** (m / 2595.0) - 1.0)
    mel = np.linspace(hz2mel(fmin), hz2mel(fmax), n_mfcc + 2)
    hz = mel2hz(mel)
    bins = np.floor((n_fft + 1) * hz / sr).astype(int)
    fb = np.zeros((n_mfcc, n_fft // 2 + 1))
    for i in range(n_mfcc):
        for j in range(bins[i], min(bins[i + 1], fb.shape[1])):
            fb[i, j] = 1.0
        for j in range(bins[i + 1], min(bins[i + 2], fb.shape[1])):
            fb[i, j] = (bins[i + 2] - j) / max(1, bins[i + 2] - bins[i + 1])
    spec = np.abs(np.fft.rfft(frames, n_fft))
    energy = np.maximum(np.dot(spec, fb.T), 1e-6)
    log_e = np.log(energy)
    # DCT-II
    n = log_e.shape[1]
    k = np.arange(n_mfcc)[:, None]
    t = np.arange(n)[None, :]
    dct = np.cos(np.pi * (t + 0.5) * k / n)
    return (log_e @ dct.T).astype(np.float32)


def _segment_features(samples: np.ndarray, sr: int,
                      start: float, end: float) -> Optional[np.ndarray]:
    i0, i1 = int(start * sr), int(end * sr)
    seg = samples[i0:i1]
    if len(seg) < sr * 0.15:
        return None
    seg = seg.astype(np.float64)
    seg = seg / max(np.max(np.abs(seg)), 1e-6)

    mfcc = _mfcc(seg, sr)                    # (frames, 13)
    if mfcc.shape[0] == 0:
        return None
    mfcc_mean = mfcc.mean(axis=0)
    mfcc_std = mfcc.std(axis=0)

    win = int(0.04 * sr)
    hop = int(0.020 * sr)
    frames = _frame_signal(seg, win, hop)
    f0s = [_f0_autocorr(f, sr) for f in frames]
    f0s = np.array([f for f in f0s if f > 0])
    f0_mean = float(np.median(f0s)) if len(f0s) else 0.0
    f0_std = float(np.std(f0s)) if len(f0s) else 0.0

    # F0 对说话人区分最重要，加权放大
    feat = np.concatenate([mfcc_mean, mfcc_std * 0.5,
                           [f0_mean / 100.0, f0_std / 100.0]])
    return feat.astype(np.float32)


def diarize(wav_path: str,
            speech_segments: Optional[List[Tuple[float, float]]] = None,
            num_speakers: Optional[int] = None,
            progress: Optional[Callable[[float], None]] = None) -> List[Turn]:
    """对语音片段聚类，返回每个片段的说话人标签。

    speech_segments: 只在这些时间段内分析（通常传 ASR 的句子时间段）；
                     不传则按固定 1 秒切分并跳过静音。
    num_speakers: 预计说话人数；None 时尝试 1~3 里最优。
    """
    samples, sr = load_wav(wav_path)
    duration = len(samples) / float(sr)

    if speech_segments is None:
        step = 1.0
        speech_segments = [(t, min(t + step, duration))
                           for t in np.arange(0, duration, step)]

    feats: List[np.ndarray] = []
    segs: List[Tuple[float, float]] = []
    for i, (a, b) in enumerate(speech_segments):
        f = _segment_features(samples, sr, a, b)
        if f is not None:
            feats.append(f)
            segs.append((a, b))
        if progress:
            progress((i + 1) / max(1, len(speech_segments)))
    if not feats:
        return []
    X = np.stack(feats)

    # 标准化（kmeans 用）
    sd = X.std(axis=0)
    sd[sd < 1e-6] = 1e-6
    Xn = X / sd

    best_k, best_labels, best_score = 1, np.zeros(len(X), dtype=int), -1e9
    candidates = [num_speakers] if num_speakers else [1, 2, 3]
    for k in candidates:
        if k <= 0 or k > len(Xn):
            continue
        try:
           centroids, labels = kmeans2(Xn, k, minit="++", seed=42, iter=30)
        except Exception:
            continue
        # 轮廓系数近似：簇内距离 vs 簇间距离
        intra = np.mean([np.linalg.norm(Xn[i] - centroids[labels[i]])
                         for i in range(len(Xn))])
        inter = np.linalg.norm(centroids[0] - centroids[-1]) if k > 1 else 1.0
        score = inter / max(intra, 1e-6)
        if k > 1:
            score *= 0.5   # 惩罚更多说话人，避免过拟合
        if score > best_score:
            best_score, best_k, best_labels = score, k, labels
    if progress:
        progress(1.0)

    turns = []
    for (a, b), label in zip(segs, best_labels):
        turns.append(Turn(float(a), float(b),
                          f"SPEAKER_{int(label):02d}",
                          confidence=min(1.0, max(0.5, best_score))))
    return turns


def pyannote_diarize(wav_path: str, hf_token: str,
                     num_speakers: Optional[int] = None) -> List[Turn]:
    """可选：用 pyannote.audio 做更准的说话人分离（需 HuggingFace token）。"""
    from pyannote.audio import Pipeline
    pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-3.1", use_auth_token=hf_token)
    out = pipeline(wav_path, num_speakers=num_speakers)
    return [Turn(turn.start, turn.end, str(speaker))
            for turn, _, speaker in out.itertracks(yield_label=True)]
