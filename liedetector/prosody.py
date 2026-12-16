"""语音韵律分析：不看说了什么，只看"怎么说"。

提取：基频 F0（音高）、能量、语速（音节率）、停顿比例、音高抖动、响度抖动。
这些量跟紧张/认知负荷有关，但同样不能单独用来判断说谎。

F0 用自相关法（FFT 加速），不依赖 librosa，纯 numpy 实现。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy import signal as sp_signal


def _frame_signal(x: np.ndarray, win: int, hop: int) -> np.ndarray:
    if len(x) < win:
        x = np.pad(x, (0, win - len(x)))
    n = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


def _f0_autocorr(frame: np.ndarray, sr: int,
                 fmin: float = 60.0, fmax: float = 400.0,
                 threshold: float = 0.15) -> float:
    """YIN 基频估计，0 表示清音/静音。

    比裸自相关稳得多：先用差分函数 + 累积均值归一化，再取第一个低于阈值的谷，
    能有效压掉倍频/半频错误（男声被识别成女声那种）。
    """
    x = frame.astype(np.float64)
    x = x - x.mean()
    if np.sqrt(np.mean(x * x)) < 1e-4:
        return 0.0

    W = len(x)
    n = 2 * W
    fx = np.fft.rfft(x, n)
    corr = np.fft.irfft(fx * np.conj(fx))[:W]        # r(τ) = Σ x[j]x[j+τ]

    cs = np.concatenate([[0.0], np.cumsum(x * x)])
    tau = np.arange(W)
    d = cs[W] + (cs[W] - cs[tau]) - 2.0 * corr        # 差分函数
    d[0] = 0.0

    cum = np.cumsum(d[1:])
    dp = np.ones(W)
    dp[1:] = d[1:] * np.arange(1, W) / np.maximum(cum, 1e-12)

    lo = max(int(sr / fmax), 2)
    hi = min(int(sr / fmin), W - 2)
    if hi <= lo + 1:
        return 0.0
    seg = dp[lo:hi]

    below = np.where(seg < threshold)[0]
    if len(below):
        i = int(below[0]) + lo
        # 找到第一个谷底（继续走到局部最小）
        while i + 1 < hi and dp[i + 1] < dp[i]:
            i += 1
    else:
        i = int(np.argmin(seg)) + lo

    if dp[i] > 0.55:                                  # 周期性太差，判为清音
        return 0.0

    if 1 <= i < W - 1:                                # 抛物线插值
        a, b, c = dp[i - 1], dp[i], dp[i + 1]
        den = a - 2 * b + c
        if abs(den) > 1e-12:
            i = i + 0.5 * (a - c) / den
    return float(sr / i) if i > 0 else 0.0


@dataclass
class Prosody:
    """开发者：Mengxc"""
    duration: float
    hop: float
    times: np.ndarray
    f0: np.ndarray
    rms: np.ndarray
    voiced: np.ndarray
    pauses: List[Tuple[float, float]] = field(default_factory=list)
    features: Dict[str, float] = field(default_factory=dict)

    def window(self, t0: float, t1: float) -> Dict[str, float]:
        """取某时间段内的韵律统计。"""
        m = (self.times >= t0) & (self.times < t1)
        if not m.any():
            return {}
        f0 = self.f0[m]
        rms = self.rms[m]
        v = self.voiced[m] & (f0 > 0)
        dur = max(t1 - t0, 1e-6)

        out = {"win_dur": dur}
        if v.sum() >= 3:
            fv = f0[v]
            out["f0_mean"] = float(np.mean(fv))
            out["f0_std"] = float(np.std(fv))
            out["f0_range"] = float(np.percentile(fv, 95) - np.percentile(fv, 5))
            out["f0_jitter"] = float(np.mean(np.abs(np.diff(fv))) / (np.mean(fv) + 1e-6))
            rv = rms[v]
            out["rms_mean"] = float(np.mean(rv))
            out["rms_std"] = float(np.std(rv))
            out["shimmer"] = float(np.mean(np.abs(np.diff(rv))) / (np.mean(rv) + 1e-6))
        else:
            out.update({"f0_mean": 0.0, "f0_std": 0.0, "f0_range": 0.0,
                        "f0_jitter": 0.0, "rms_mean": 0.0, "rms_std": 0.0,
                        "shimmer": 0.0})

        # 该窗口内的停顿占比
        p = 0.0
        for a, b in self.pauses:
            ov = min(b, t1) - max(a, t0)
            if ov > 0:
                p += ov
        out["pause_ratio"] = float(min(p / dur, 1.0))
        out["voiced_ratio"] = float(v.sum() / max(m.sum(), 1))
        return out


# ----------------------------------------------------------------------
def analyze(samples: np.ndarray, sr: int,
            win_sec: float = 0.04, hop_sec: float = 0.02,
            progress=None) -> Prosody:
    """对整段音频做帧级韵律分析。"""
    win = max(int(win_sec * sr), 64)
    hop = max(int(hop_sec * sr), 16)
    frames = _frame_signal(samples, win, hop)
    n = frames.shape[0]
    times = (np.arange(n) * hop) / sr

    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    f0 = np.zeros(n, dtype=np.float64)
    for i in range(n):
        f0[i] = _f0_autocorr(frames[i], sr)
        if progress is not None and (i % 200 == 0):
            progress(i / max(n, 1))

    # 3 帧中值滤波，抹掉孤立的倍频错误
    if n >= 3:
        f0 = np.median(np.stack([np.roll(f0, 1), f0, np.roll(f0, -1)]), axis=0)

    # 能量门限：取较响帧的 90 分位的 12%
    loud = rms[rms > 0]
    thr = 0.12 * np.percentile(loud, 90) if loud.size else 0.01
    thr = max(thr, 1e-3)
    voiced = (f0 > 0) & (rms > thr)
    f0[~voiced] = 0.0

    # 停顿：连续静音 >= 150ms
    pauses: List[Tuple[float, float]] = []
    silent = rms < thr
    i = 0
    while i < n:
        if silent[i]:
            j = i
            while j < n and silent[j]:
                j += 1
            t0, t1 = times[i], times[min(j, n - 1)] + hop / sr
            if t1 - t0 >= 0.15:
                pauses.append((float(t0), float(t1)))
            i = j
        else:
            i += 1

    duration = len(samples) / float(sr)
    total_pause = sum(b - a for a, b in pauses)
    voiced_dur = float(voiced.sum() * hop / sr)

    # 语速：能量包络的峰值数 / 发声时长（中文大约 4~7 音节/秒）
    rate = 0.0
    if voiced_dur > 0.3:
        env = np.convolve(rms, np.ones(3) / 3, mode="same")
        min_dist = max(int(0.10 * sr / hop), 1)
        pk, _ = sp_signal.find_peaks(env, distance=min_dist,
                                     prominence=np.std(env) * 0.25)
        pk = pk[voiced[pk]] if len(pk) else pk
        rate = float(len(pk) / voiced_dur)

    fv = f0[voiced]
    features: Dict[str, float] = {
        "duration": float(duration),
        "speech_rate": float(rate),
        "pause_ratio": float(total_pause / duration) if duration > 0 else 0.0,
        "pause_count": float(len(pauses)),
        "pause_mean": float(np.mean([b - a for a, b in pauses])) if pauses else 0.0,
        "pause_max": float(np.max([b - a for a, b in pauses])) if pauses else 0.0,
        "voiced_ratio": float(voiced_dur / duration) if duration > 0 else 0.0,
        "energy_thr": float(thr),
    }
    if fv.size >= 5:
        features.update({
            "f0_mean": float(np.mean(fv)),
            "f0_std": float(np.std(fv)),
            "f0_p5": float(np.percentile(fv, 5)),
            "f0_p95": float(np.percentile(fv, 95)),
            "f0_range": float(np.percentile(fv, 95) - np.percentile(fv, 5)),
            "f0_jitter": float(np.mean(np.abs(np.diff(fv))) / (np.mean(fv) + 1e-6)),
        })
        rv = rms[voiced]
        features.update({
            "rms_mean": float(np.mean(rv)),
            "rms_std": float(np.std(rv)),
            "shimmer": float(np.mean(np.abs(np.diff(rv))) / (np.mean(rv) + 1e-6)),
        })
        # 音高漂移：整段 F0 的线性趋势（紧张时常见上飘）
        tt = times[voiced]
        if tt.size >= 5 and tt[-1] > tt[0]:
            slope = np.polyfit(tt, fv, 1)[0]
            features["f0_slope"] = float(slope)
    else:
        features.update({"f0_mean": 0.0, "f0_std": 0.0, "f0_p5": 0.0, "f0_p95": 0.0,
                         "f0_range": 0.0, "f0_jitter": 0.0, "rms_mean": 0.0,
                         "rms_std": 0.0, "shimmer": 0.0, "f0_slope": 0.0})

    if progress:
        progress(1.0)
    return Prosody(duration=duration, hop=hop / sr, times=times, f0=f0, rms=rms,
                   voiced=voiced, pauses=pauses, features=features)
