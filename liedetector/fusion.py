"""信号平滑、个人基线校准与压力指数融合。

流程：
    原始特征 -> 滑动统计（眨眼率、头动速度…） -> 相对个人基线的 z-score
    -> 按权重加权 -> logistic 映射到 0~100 -> EMA 平滑

关键点：所有指标都相对「这个人自己的平静状态」来衡量，
因为不同人天生心率、眨眼率、面部松紧差别巨大。
"""
from __future__ import annotations

from collections import deque
from typing import Deque, Dict, Optional

import numpy as np

from .config import Config

# 每个特征的方向：+1 数值越大越紧张，-1 越小越紧张，0 双向异常都算紧张
DIRECTION = {
    "hr": +1,
    "hrv": -1,
    "blink_rate": 0,
    "ear": 0,
    "brow_raise": +1,
    "brow_furrow": +1,
    "mouth_press": -1,
    "asymmetry": +1,
    "head_motion": +1,
    "motion_energy": +1,
}

# 没有足够校准数据时的通用先验（均值, 尺度）
PRIOR = {
    "hr": (72.0, 8.0),
    "hrv": (42.0, 15.0),
    "blink_rate": (17.0, 8.0),
    "ear": (0.30, 0.045),
    "brow_raise": (0.16, 0.04),
    "brow_furrow": (0.55, 0.08),
    "mouth_press": (0.95, 0.10),
    "asymmetry": (0.04, 0.025),
    "head_motion": (3.0, 2.5),
    "motion_energy": (0.008, 0.005),
}


class SignalState:
    """把逐帧原始量整理成用于融合的稳定特征。
    开发者：Mengxc
    """

    def __init__(self, fps_hint: float = 30.0):
        self.fps = fps_hint
        self.ear_hist: Deque[float] = deque(maxlen=120)
        self.blink_times: Deque[float] = deque()
        self.blink_durations: Deque[float] = deque(maxlen=40)
        self._blink_open = True
        self._blink_start = 0.0
        self.pose_hist: Deque[tuple] = deque(maxlen=5)
        self.motion_ema = 0.0
        self.head_ema = 0.0
        self.hr_ema: Optional[float] = None
        self.hrv_ema: Optional[float] = None
        self.last_hr: Optional[float] = None
        self.last_hrv: Optional[float] = None
        self.last_hr_t = -1e9
        self.t_start = None
        self.blink_count = 0

    # ------------------------------------------------------------------
    def update(self, t: float, feats: Dict[str, float],
               hr_info: Optional[Dict[str, float]]) -> Dict[str, float]:
        if self.t_start is None:
            self.t_start = t
        elapsed = max(t - self.t_start, 1e-3)

        ear = feats["ear"]
        self.ear_hist.append(ear)

        # ---------- 眨眼 ----------
        open_level = float(np.median(self.ear_hist)) if len(self.ear_hist) >= 10 else 0.30
        thresh = open_level * 0.72
        closed = ear < thresh
        if closed and self._blink_open:
            self._blink_open = False
            self._blink_start = t
        elif (not closed) and (not self._blink_open):
            self._blink_open = True
            dur = t - self._blink_start
            if 0.02 <= dur <= 0.6:                    # 过滤掉长时间闭眼（如低头看手机）
                self.blink_times.append(t)
                self.blink_durations.append(dur)
                self.blink_count += 1
        # 只统计最近 60 秒
        while self.blink_times and self.blink_times[0] < t - 60.0:
            self.blink_times.popleft()
        win = min(max(elapsed, 1.0), 60.0)
        blink_rate = len(self.blink_times) / win * 60.0

        # ---------- 头动 ----------
        self.pose_hist.append((t, feats["yaw"], feats["pitch"], feats["roll"]))
        head_speed = 0.0
        if len(self.pose_hist) >= 2:
            t0, y0, p0, r0 = self.pose_hist[0]
            dt = max(t - t0, 1e-3)
            head_speed = float(np.sqrt((feats["yaw"] - y0) ** 2 +
                                       (feats["pitch"] - p0) ** 2 +
                                       (feats["roll"] - r0) ** 2) / dt)
        self.head_ema = 0.9 * self.head_ema + 0.1 * head_speed
        self.motion_ema = 0.9 * self.motion_ema + 0.1 * feats.get("motion_energy", 0.0)

        # ---------- 心率 ----------
        if hr_info and hr_info.get("bpm"):
            self.last_hr = hr_info["bpm"]
            self.last_hr_t = t
            if self.hr_ema is None:
                self.hr_ema = self.last_hr
            else:
                self.hr_ema = 0.85 * self.hr_ema + 0.15 * self.last_hr
            rmssd = hr_info.get("rmssd")
            if rmssd is not None and np.isfinite(rmssd):
                self.last_hrv = float(rmssd)
                self.hrv_ema = (self.last_hrv if self.hrv_ema is None
                                else 0.85 * self.hrv_ema + 0.15 * self.last_hrv)
        # 心率超过 4 秒没更新视为失效
        hr_valid = (t - self.last_hr_t) < 4.0
        hr_out = self.hr_ema if (hr_valid and self.hr_ema is not None) else float("nan")
        hrv_out = self.hrv_ema if (hr_valid and self.hrv_ema is not None) else float("nan")

        return {
            "hr": hr_out,
            "hrv": hrv_out,
            "blink_rate": blink_rate,
            "ear": ear,
            "brow_raise": feats["brow_raise"],
            "brow_furrow": feats["brow_furrow"],
            "mouth_press": feats["mouth_width"],
            "asymmetry": feats["asymmetry"],
            "head_motion": self.head_ema,
            "motion_energy": self.motion_ema,
            "hr_valid": 1.0 if hr_valid else 0.0,
        }


class StressFusion:
    """个人基线 + 加权 z-score 融合。
    开发者：Mengxc
    """

    def __init__(self, cfg: Config, fps_hint: float = 30.0):
        self.cfg = cfg
        self.state = SignalState(fps_hint)
        self.calib: Dict[str, list] = {k: [] for k in DIRECTION}
        self.baseline: Dict[str, tuple] = {}
        self.t_start: Optional[float] = None
        self.calibrated = False
        self.score = 0.0
        self.contrib: Dict[str, float] = {}

    # ------------------------------------------------------------------
    def update(self, t: float, feats: Dict[str, float],
               hr_info: Optional[Dict[str, float]]) -> Dict[str, object]:
        if self.t_start is None:
            self.t_start = t
        elapsed = t - self.t_start
        raw = self.state.update(t, feats, hr_info)

        # ---------- 校准期收集 ----------
        if not self.calibrated:
            for k, v in raw.items():
                if k == "hr_valid":
                    continue
                if np.isfinite(v):
                    self.calib[k].append(float(v))
            if elapsed >= self.cfg.calib_seconds:
                self._finish_calibration()

        # ---------- z-score ----------
        z = {}
        for k in DIRECTION:
            v = raw.get(k, np.nan)
            if not np.isfinite(v):
                continue
            mu, sigma = self.baseline.get(k, PRIOR[k])
            zz = (v - mu) / max(sigma, 1e-6)
            d = DIRECTION[k]
            if d > 0:
                zz = zz
            elif d < 0:
                zz = -zz
            else:
                zz = abs(zz)
            z[k] = float(np.clip(zz, -self.cfg.z_clip, self.cfg.z_clip))

        # ---------- 加权 ----------
        w_sum, acc, contrib = 0.0, 0.0, {}
        for k, w in self.cfg.weights.items():
            if k not in z:
                continue
            val = abs(z[k]) if DIRECTION[k] == 0 else max(z[k], 0.0)
            acc += w * val
            w_sum += w
            contrib[k] = w * val
        raw_score = acc / w_sum if w_sum > 0 else 0.0

        # logistic 映射：raw≈0.2(平静) -> ~10 分；raw≈1.2 -> 50 分；raw≈2.2 -> ~90 分
        target = 100.0 / (1.0 + np.exp(-2.2 * (raw_score - 1.2)))
        alpha = self.cfg.ema_alpha
        self.score = alpha * target + (1 - alpha) * self.score if self.score > 0 else target
        total_c = sum(contrib.values()) + 1e-9
        self.contrib = {k: v / total_c for k, v in contrib.items()}

        confidence = self._confidence(elapsed, raw)
        return {
            "score": float(self.score),
            "raw_score": float(raw_score),
            "z": z,
            "features": raw,
            "contrib": dict(self.contrib),
            "confidence": confidence,
            "calibrated": self.calibrated,
            "calib_progress": float(min(elapsed / self.cfg.calib_seconds, 1.0)),
        }

    # ------------------------------------------------------------------
    def _finish_calibration(self):
        n_min = int(self.cfg.min_calib_seconds * 20)
        for k, vals in self.calib.items():
            if len(vals) >= max(20, n_min // 2):
                arr = np.asarray(vals, dtype=float)
                med = float(np.median(arr))
                mad = float(np.median(np.abs(arr - med)))
                sigma = 1.4826 * mad
                p_sigma = PRIOR[k][1]
                # 尺度过小说明这段视频过于"静止"，用先验兜底，避免 z 爆炸
                sigma = max(sigma, p_sigma * 0.35)
                self.baseline[k] = (med, sigma)
            else:
                self.baseline[k] = PRIOR[k]
        self.calibrated = True

    # ------------------------------------------------------------------
    def _confidence(self, elapsed: float, raw: Dict[str, float]) -> float:
        calib = min(elapsed / max(self.cfg.calib_seconds, 1e-3), 1.0)
        hr_ok = 1.0 if raw.get("hr_valid") else 0.0
        conf = 0.55 * calib + 0.25 * hr_ok + 0.20 * 1.0
        return float(np.clip(conf, 0.0, 1.0))
