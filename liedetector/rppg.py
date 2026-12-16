"""远程光电容积脉搏波（rPPG）：用摄像头"看"出心跳。

原理：血液每次流经皮肤，血红蛋白对绿光的吸收会周期性变化，
这个变化幅度只有 0.1%~1%，肉眼不可见，但用 POS/CHROM 之类的
颜色通道分解算法可以从额头的平均 RGB 里把它抠出来。

注意：这是全套流程里唯一有真实生理依据的模块，但心率升高只代表
「唤醒/紧张」，和说谎没有因果关系。
"""
from __future__ import annotations

from collections import deque
from typing import Deque, Dict, Optional, Tuple

import numpy as np
from scipy import signal as sp_signal


def _pos(rgb: np.ndarray, fs: float, L: int = 32) -> np.ndarray:
    """POS 算法（Wang et al., 2017），输入 (N,3) 的 RGB，输出脉搏波形。

    用滑动窗口视图向量化实现，避免 Python 循环。
    """
    n = rgb.shape[0]
    if n <= L + 2:
        return np.zeros(n)
    win = np.lib.stride_tricks.sliding_window_view(rgb, L, axis=0)   # (n-L+1, 3, L)
    mean = win.mean(axis=2, keepdims=True)
    mean[mean < 1e-6] = 1e-6
    cn = win / mean - 1.0
    s0 = cn[:, 1, :] - cn[:, 2, :]                       # G - B
    s1 = -2.0 * cn[:, 0, :] + cn[:, 1, :] + cn[:, 2, :]  # -2R + G + B
    alpha = s0.std(axis=1) / (s1.std(axis=1) + 1e-9)
    h = s0 + alpha[:, None] * s1
    out = np.zeros(n)
    out[L - 1:] = h[:, -1]
    return out[L - 1:]


class RPPGEstimator:
    """滑动窗口心率估计器。
    开发者：Mengxc
    """

    def __init__(self, fs_hint: float = 30.0, window_sec: float = 8.0,
                 hr_min: float = 42.0, hr_max: float = 210.0,
                 min_snr: float = 2.0):
        self.fs_hint = fs_hint
        self.window_sec = window_sec
        self.hr_min = hr_min
        self.hr_max = hr_max
        self.min_snr = min_snr
        self.buf: Deque[Tuple[float, float, float, float]] = deque()

    def add(self, t: float, rgb: Tuple[float, float, float]) -> None:
        self.buf.append((t, rgb[0], rgb[1], rgb[2]))
        # 只保留最近 window_sec 秒
        while self.buf and self.buf[0][0] < t - self.window_sec:
            self.buf.popleft()

    @property
    def ready(self) -> bool:
        if len(self.buf) < 30:
            return False
        return (self.buf[-1][0] - self.buf[0][0]) >= min(self.window_sec * 0.7, 4.0)

    # ------------------------------------------------------------------
    def estimate(self) -> Optional[Dict[str, float]]:
        if not self.ready:
            return None

        arr = np.asarray(self.buf, dtype=np.float64)
        ts, rgb = arr[:, 0], arr[:, 1:4]

        # 重采样到均匀时间轴（摄像头帧间隔通常不均匀）
        fs = float(np.clip(1.0 / max(np.median(np.diff(ts)), 1e-3), 10.0, 60.0))
        t0 = ts[0]
        tt = ts - t0
        n_uniform = int(tt[-1] * fs)
        if n_uniform < int(4 * fs):
            return None
        u_t = np.arange(n_uniform) / fs
        uni = np.stack([np.interp(u_t, tt, rgb[:, i]) for i in range(3)], axis=1)

        pulse = _pos(uni, fs)
        if pulse.size < int(3 * fs) or not np.isfinite(pulse).all():
            return None
        pulse = pulse - np.mean(pulse)
        if np.std(pulse) < 1e-9:
            return None

        nyq = fs / 2.0
        lo = max(self.hr_min / 60.0 / nyq, 1e-3)
        hi = min(self.hr_max / 60.0 / nyq, 0.99)
        if not (0 < lo < hi < 1):
            return None
        b, a = sp_signal.butter(3, [lo, hi], btype="band")
        try:
            filt = sp_signal.filtfilt(b, a, pulse)
        except ValueError:
            return None

        # ---- 频域估心率 ----
        win = np.hanning(len(filt))
        spec = np.abs(np.fft.rfft(filt * win))
        freqs = np.fft.rfftfreq(len(filt), 1.0 / fs)
        band = (freqs >= self.hr_min / 60.0) & (freqs <= self.hr_max / 60.0)
        if not band.any():
            return None
        band_idx = np.where(band)[0]
        peak_i = band_idx[int(np.argmax(spec[band_idx]))]
        bpm = float(freqs[peak_i] * 60.0)

        # 抛物线插值提高精度
        if 0 < peak_i < len(spec) - 1:
            a0, a1, a2 = spec[peak_i - 1], spec[peak_i], spec[peak_i + 1]
            denom = (a0 - 2 * a1 + a2)
            if abs(denom) > 1e-12:
                delta = 0.5 * (a0 - a2) / denom
                bpm += float(delta * (freqs[1] - freqs[0]) * 60.0)

        # ---- SNR：峰值附近功率 / 其余频段功率 ----
        half = max(1, int(0.2 / (freqs[1] - freqs[0])))   # ±0.2Hz
        lo_i, hi_i = max(0, peak_i - half), min(len(spec), peak_i + half + 1)
        peak_pow = float(np.sum(spec[lo_i:hi_i] ** 2))
        total_pow = float(np.sum(spec[band_idx] ** 2)) + 1e-12
        snr = 10.0 * np.log10(max(peak_pow, 1e-12) / max(total_pow - peak_pow, 1e-12) + 1.0)

        # ---- 时域：RMSSD ----
        rmssd = float("nan")
        try:
            min_dist = max(1, int(60.0 / self.hr_max * fs))
            peaks, _ = sp_signal.find_peaks(filt, distance=min_dist,
                                            prominence=np.std(filt) * 0.3)
            if len(peaks) >= 4:
                rr = np.diff(peaks) / fs * 1000.0            # ms
                rr = rr[(rr > 250) & (rr < 1500)]
                if len(rr) >= 3:
                    rmssd = float(np.sqrt(np.mean(np.diff(rr) ** 2)))
        except Exception:
            pass

        return {
            "bpm": float(np.clip(bpm, self.hr_min, self.hr_max)),
            "snr": float(snr),
            "rmssd": rmssd,
            "quality": float(np.clip((snr - self.min_snr) / 6.0, 0.0, 1.0)),
            "n_samples": len(self.buf),
        }
