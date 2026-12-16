"""考试异常行为检测核心（实时 / 录像共用）。

输出的是「风险线索」而不是「作弊结论」：
只根据画面里可见的头部姿态、视线、人脸数量、离席/遮挡、突然移动等
给出 0~100 风险分和事件列表，必须由人工复核。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    from liedetector.features import compute_landmark_features
except ImportError:  # 允许从任意 cwd 导入
    from ..liedetector.features import compute_landmark_features


# ---------------- 配置 ----------------
@dataclass
class CheatConfig:
    """阈值都可改；默认值偏保守，宁可少报也不要乱报。"""

    target_fps: int = 15                # 录像分析目标帧率（实时预览另算）
    face_lost_sec: float = 1.5          # 人脸消失超过该时长才报离席/遮挡
    yaw_limit_deg: float = 30.0         # 左右转头
    pitch_limit_deg: float = 28.0       # 低头 / 仰头
    gaze_limit: float = 0.18            # 视线偏离中心量（相对 0.5）
    ear_closed: float = 0.12            # EAR 低于此值视为闭眼
    eye_closed_sec: float = 1.2         # 持续闭眼才报
    motion_jump: float = 0.18           # 归一化头部位移突变（每帧）
    face_small_ratio: float = 0.62      # 人脸相对基线变小 => 离席/远离
    baseline_sec: float = 3.0           # 前几秒用来建立个人基线

    ema_alpha: float = 0.18
    event_cooldown_sec: float = 3.0
    risk_weights: Dict[str, float] = field(default_factory=lambda: {
        "face_missing": 65.0,
        "multi_face": 85.0,
        "head_turn": 42.0,
        "head_down": 46.0,
        "gaze_side": 36.0,
        "gaze_down": 30.0,
        "eye_closed": 32.0,
        "motion_jump": 28.0,
        "face_small": 25.0,
    })


# ---------------- 数据结构 ----------------
@dataclass
class Event:
    t: float
    code: str
    label: str
    severity: int               # 1 提示 / 2 预警 / 3 严重
    score: float
    detail: str = ""
    snapshot: str = ""

    def as_dict(self) -> dict:
        return {
            "time": round(self.t, 2),
            "code": self.code,
            "label": self.label,
            "severity": self.severity,
            "score": round(self.score, 1),
            "detail": self.detail,
            "snapshot": self.snapshot,
        }


@dataclass
class FrameState:
    t: float
    risk: float
    face_ok: bool
    face_count: int
    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0
    gaze_x: float = 0.5
    gaze_y: float = 0.5
    ear: float = 0.0
    face_scale: float = 0.0
    conditions: List[str] = field(default_factory=list)


# ---------------- 工具 ----------------
def _finite(v, default=0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def gaze_from_landmarks(pts: np.ndarray) -> Tuple[Optional[float], Optional[float]]:
    """用 MediaPipe 虹膜关键点估计视线。0.5 为正视。无虹膜点返回 (None, None)。"""
    if pts is None or len(pts) < 474:
        return None, None
    try:
        l_out, l_in, l_iris = pts[33], pts[133], pts[468]
        r_out, r_in, r_iris = pts[263], pts[362], pts[473]

        def ratio(v, a, b):
            return float(np.clip((v - a) / max(b - a, 1e-6), -0.5, 1.5))

        lx = ratio(l_iris[0], l_out[0], l_in[0])
        rx = ratio(r_iris[0], r_out[0], r_in[0])
        gx = float(np.clip(0.5 * (lx - rx) + 0.5, 0.0, 1.0))

        ly = ratio(l_iris[1], pts[159][1], pts[145][1])
        ry = ratio(r_iris[1], pts[386][1], pts[374][1])
        gy = float(np.clip(0.5 * (ly + ry), 0.0, 1.0))
        return gx, gy
    except Exception:
        return None, None


# ---------------- 风险引擎 ----------------
class RiskEngine:
    """逐帧累积状态，产生风险分和事件。"""

    def __init__(self, cfg: Optional[CheatConfig] = None):
        self.cfg = cfg or CheatConfig()
        self.reset()

    def reset(self):
        self.t = 0.0
        self.risk = 0.0
        self._last_t: Optional[float] = None
        self._prev_nose: Optional[np.ndarray] = None
        self._face_lost_for = 0.0
        self._eye_closed_for = 0.0
        self._head_down_for = 0.0
        self._head_turn_for = 0.0
        self._gaze_side_for = 0.0
        self._gaze_down_for = 0.0
        self._last_fire: Dict[str, float] = {}
        self._baseline: List[float] = []
        self.baseline_scale: Optional[float] = None
        self.events: List[Event] = []

    # ------------------------------------------------------------------
    def _fire(self, events: List[Event], code: str, label: str,
              severity: int, score: float, detail: str = "") -> bool:
        last = self._last_fire.get(code)
        if last is not None and self.t - last < self.cfg.event_cooldown_sec:
            return False
        self._last_fire[code] = self.t
        ev = Event(self.t, code, label, severity, score, detail)
        self.events.append(ev)
        events.append(ev)
        return True

    # ------------------------------------------------------------------
    def update(self, t: float, face, frame: np.ndarray
               ) -> Tuple[FrameState, List[Event]]:
        cfg = self.cfg
        self.t = float(t)
        dt = 0.0
        if self._last_t is not None:
            dt = max(0.0, min(0.5, self.t - self._last_t))
        self._last_t = self.t

        events: List[Event] = []
        conditions: List[str] = []
        raw = 0.0
        W = cfg.risk_weights

        # ---------- 没有人脸 ----------
        if face is None or not getattr(face, "ok", False):
            self._face_lost_for += dt
            self._eye_closed_for = 0.0
            self._head_down_for = 0.0
            self._head_turn_for = 0.0
            self._gaze_side_for = 0.0
            self._gaze_down_for = 0.0
            self._prev_nose = None
            if self._face_lost_for >= cfg.face_lost_sec:
                conditions.append("face_missing")
                raw += W["face_missing"]
                self._fire(events, "face_missing", "人脸离席 / 画面遮挡", 2,
                           W["face_missing"],
                           f"连续 {self._face_lost_for:.1f}s 未检到人脸")
            self.risk = self.risk * (1 - cfg.ema_alpha) + raw * cfg.ema_alpha
            return FrameState(self.t, self.risk, False, 0,
                              conditions=conditions), events

        # ---------- 有人脸 ----------
        self._face_lost_for = 0.0
        pts = face.landmarks
        h, wpx = frame.shape[:2]
        feats = compute_landmark_features(
            pts, face.yaw, face.pitch, face.roll, self._prev_nose)

        yaw = _finite(feats.get("yaw"))
        pitch = _finite(feats.get("pitch"))
        roll = _finite(feats.get("roll"))
        # solvePnP 偶尔会给出 180° 这类不可能的姿态，直接当不可信丢弃
        if abs(yaw) > 90.0:
            yaw = 0.0
        if abs(pitch) > 80.0:
            pitch = 0.0
        ear = _finite(feats.get("ear"), 0.3)
        scale = _finite(feats.get("face_scale"), 1.0)

        gx, gy = gaze_from_landmarks(pts)
        gx = 0.5 if gx is None else gx
        gy = 0.5 if gy is None else gy
        # 极端虹膜偏移一般是关键点误差，不作为线索
        if abs(gx - 0.5) > 0.45:
            gx = 0.5
        if abs(gy - 0.5) > 0.45:
            gy = 0.5

        nose = pts[1]
        motion = 0.0
        if self._prev_nose is not None and dt > 0:
            motion = float(np.linalg.norm(nose - self._prev_nose)) / max(wpx, 1)
        self._prev_nose = nose.copy()

        # 个人基线：前若干秒的正常 face_scale 中位数
        if self.baseline_scale is None:
            if self.t <= cfg.baseline_sec:
                if scale > 0:
                    self._baseline.append(float(scale))
            else:
                arr = np.array(self._baseline, dtype=float)
                self.baseline_scale = (float(np.median(arr)) if len(arr) >= 5
                                       else float(scale))

        # 多人脸
        face_count = int(getattr(face, "face_count", 1) or 1)
        if face_count > 1:
            conditions.append("multi_face")
            raw += W["multi_face"]
            self._fire(events, "multi_face", "画面出现多人", 3, W["multi_face"],
                       f"检出 {face_count} 张人脸")

        # 左右转头
        ay = abs(yaw)
        if ay > cfg.yaw_limit_deg:
            self._head_turn_for += max(dt, 1.0 / 25.0)
            k = min(1.0, (ay - cfg.yaw_limit_deg) / 35.0)
            conditions.append("head_turn")
            raw += W["head_turn"] * k
            if self._head_turn_for >= 0.6:
                self._fire(events, "head_turn", "头部明显转向", 2,
                           W["head_turn"] * k, f"偏航 {yaw:.0f}°")
        else:
            self._head_turn_for = 0.0

        # 低头 / 仰头（需持续）
        ap = abs(pitch)
        if ap > cfg.pitch_limit_deg:
            self._head_down_for += max(dt, 1.0 / 25.0)
            k = min(1.0, (ap - cfg.pitch_limit_deg) / 32.0)
            conditions.append("head_down")
            raw += W["head_down"] * k
            if self._head_down_for >= 0.8:
                self._fire(events, "head_down", "持续低头 / 仰头", 2,
                           W["head_down"] * k, f"俯仰 {pitch:.0f}°")
        else:
            self._head_down_for = 0.0

        # 视线左右偏离
        dgx = abs(gx - 0.5)
        if dgx > cfg.gaze_limit:
            self._gaze_side_for += max(dt, 1.0 / 25.0)
            k = min(1.0, (dgx - cfg.gaze_limit) / 0.22)
            conditions.append("gaze_side")
            raw += W["gaze_side"] * k
            if self._gaze_side_for >= 0.6:
                self._fire(events, "gaze_side", "视线明显偏离", 2,
                           W["gaze_side"] * k, f"横向偏移 {dgx:.2f}")
        else:
            self._gaze_side_for = 0.0

        # 持续向下看
        dgy = abs(gy - 0.5)
        if dgy > 0.26:
            self._gaze_down_for += max(dt, 1.0 / 25.0)
            k = min(1.0, (dgy - 0.26) / 0.22)
            conditions.append("gaze_down")
            raw += W["gaze_down"] * k
            if self._gaze_down_for >= 0.8:
                self._fire(events, "gaze_down", "持续向下看", 2, W["gaze_down"] * k,
                           "视线长时间落在桌面方向")
        else:
            self._gaze_down_for = 0.0

        # 长时间闭眼
        if ear < cfg.ear_closed:
            self._eye_closed_for += max(dt, 1.0 / 25.0)
            if self._eye_closed_for >= cfg.eye_closed_sec:
                conditions.append("eye_closed")
                raw += W["eye_closed"]
                self._fire(events, "eye_closed", "长时间闭眼", 1, W["eye_closed"],
                           "可能打盹或刻意遮挡视线")
        else:
            self._eye_closed_for = 0.0

        # 头部突然大幅移动
        motion_per_sec = motion / max(dt, 1e-3) if dt > 0 else 0.0
        if motion_per_sec > 1.0:
            k = min(1.0, (motion_per_sec - 1.0) / 2.0)
            conditions.append("motion_jump")
            raw += W["motion_jump"] * k
            self._fire(events, "motion_jump", "头部突然大幅移动", 1,
                       W["motion_jump"] * k, "疑似起身或快速转头")

        # 人脸变小（远离摄像头）
        if self.baseline_scale and scale < self.baseline_scale * cfg.face_small_ratio:
            k = min(1.0, (self.baseline_scale * cfg.face_small_ratio - scale)
                    / max(self.baseline_scale * 0.3, 1e-6))
            conditions.append("face_small")
            raw += W["face_small"] * k

        self.risk = self.risk * (1 - cfg.ema_alpha) + min(100.0, raw) * cfg.ema_alpha
        return FrameState(
            t=self.t, risk=self.risk, face_ok=True, face_count=face_count,
            yaw=yaw, pitch=pitch, roll=roll, gaze_x=gx,
            gaze_y=gy, ear=ear, face_scale=scale, conditions=conditions,
        ), events


# ---------------- 叠加绘制 ----------------
def annotate(frame: np.ndarray, state: FrameState) -> np.ndarray:
    """在画面上画风险 HUD；用英文避免 cv2 中文乱码，GUI 里另有中文说明。"""
    vis = frame.copy()
    col = (80, 220, 120) if state.risk < 35 else \
          (80, 220, 240) if state.risk < 55 else \
          (80, 180, 250) if state.risk < 70 else (80, 80, 250)
    cv2.rectangle(vis, (10, 10), (250, 82), (15, 20, 26), -1)
    cv2.rectangle(vis, (10, 10), (250, 82), col, 1)
    cv2.putText(vis, f"RISK {state.risk:5.1f}", (20, 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, col, 2, cv2.LINE_AA)
    codes = ",".join(state.conditions[:3]) if state.conditions else "normal"
    cv2.putText(vis, codes, (20, 66),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 210, 220), 1, cv2.LINE_AA)
    return vis
