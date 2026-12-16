"""考试异常行为检测核心（实时 / 录像共用）。

输出的是「风险线索」而不是「作弊结论」：
只根据画面里可见的头部姿态、视线、人脸数量、离席/遮挡、突然移动、
身份不一致、外部切屏信号等给出 0~100 风险分和事件列表，必须由人工复核。

相比早期版本的增强：
  * 个人基线校准：前几秒自动学习这个人的中性姿态 / 视线 / 脸大小 / 睁眼度，
    后续全部按「相对基线的偏移」判断，消除摄像头位置、坐姿、脸型差异；
  * 平滑滤波 + 自适应容差：姿态/视线做 EMA 平滑，阈值随基线波动自动放宽；
  * 误报抑制：多人脸需持续确认（海报/照片小脸已在 FaceTracker 过滤）；
    低头/向下看降级为提示，长时间才升级；黑屏/遮挡单独识别；
  * 连续异常升级：短时间内多次异常自动合成「多项异常连续出现」；
  * 身份核验：可选传入基准人脸特征，持续比对，不一致时告警；
  * 外部信号：切屏、退出全屏、窗口失焦等前端事件可注入并参与评分。
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    from liedetector.features import compute_landmark_features
except ImportError:  # 允许从任意 cwd 导入
    from ..liedetector.features import compute_landmark_features

try:
    from . import identity as _identity
except ImportError:  # 允许作为顶层包导入
    from cheatdetect import identity as _identity


# ---------------- 配置 ----------------
@dataclass
class CheatConfig:
    """阈值都可改；默认值偏保守，宁可少报也不要乱报。
    开发者：Mengxc
    """

    target_fps: int = 15                # 录像分析目标帧率（实时预览另算）
    face_lost_sec: float = 1.5          # 人脸消失超过该时长才报离席
    yaw_limit_deg: float = 30.0         # 左右转头（相对个人基线）
    pitch_limit_deg: float = 28.0       # 低头 / 仰头（相对个人基线）
    gaze_limit: float = 0.18            # 视线偏离中心量（相对 0.5 的偏移）
    ear_closed: float = 0.12            # EAR 低于此值视为闭眼（还会结合基线）
    eye_closed_sec: float = 1.2         # 持续闭眼才报
    motion_jump: float = 0.18           # 归一化头部位移突变（每帧）
    face_small_ratio: float = 0.62      # 人脸相对基线变小 => 离席/远离
    baseline_sec: float = 2.5           # 前几秒用来建立个人基线

    ema_alpha: float = 0.18
    event_cooldown_sec: float = 3.0

    # ---- 抗误报 / 增强项 ----
    smooth_alpha: float = 0.35          # 姿态/视线 EMA 平滑系数
    min_event_sec: float = 0.6          # 姿态类事件需持续多久才报
    head_down_long_sec: float = 2.8     # 明显低头持续多久升级为预警
    desk_gaze_sec: float = 4.0          # 低头+向下看同时持续多久升级为预警
    multi_face_confirm_sec: float = 0.6  # 多人脸需持续多久确认
    occluded_luma: float = 16.0         # 画面平均亮度低于此值 => 黑屏/遮挡
    occluded_std: float = 9.0           # 画面亮度标准差低于此值 => 遮挡
    occluded_sec: float = 0.8           # 遮挡持续多久告警
    identity_threshold: float = 0.60    # 与基准人脸的余弦相似度阈值（同人约 0.7~1.0，异人约 0.5）
    identity_confirm_sec: float = 1.5   # 身份不一致持续多久告警
    identity_check_after: float = 1.0   # 开始后多久再做身份比对
    escalation_window_sec: float = 45.0  # 连续异常统计窗口
    escalation_min_events: int = 3      # 窗口内至少几次预警事件
    escalation_min_codes: int = 2       # 至少几种不同类型
    escalation_min_score: float = 65.0  # 事件分值累计达到多少
    escalation_cooldown_sec: float = 20.0
    external_pulse_sec: float = 5.0     # 外部信号（切屏等）风险脉冲持续时长

    risk_weights: Dict[str, float] = field(default_factory=lambda: {
        "face_missing": 65.0,
        "camera_occluded": 75.0,
        "multi_face": 85.0,
        "head_turn": 42.0,
        "head_down": 24.0,
        "head_down_long": 44.0,
        "gaze_side": 36.0,
        "gaze_down": 18.0,
        "desk_gaze": 40.0,
        "eye_closed": 26.0,
        "motion_jump": 18.0,
        "face_small": 12.0,
        "identity_mismatch": 80.0,
        "sustained_anomaly": 60.0,
    })


# 条件 / 事件代码的中文短标签（界面展示用）
CONDITION_LABELS: Dict[str, str] = {
    "face_missing": "人脸离席",
    "camera_occluded": "画面遮挡",
    "multi_face": "画面多人",
    "head_turn": "转头",
    "head_down": "低头",
    "head_down_long": "持续低头",
    "gaze_side": "视线偏离",
    "gaze_down": "向下看",
    "desk_gaze": "低头注视桌下",
    "eye_closed": "闭眼",
    "motion_jump": "突然移动",
    "face_small": "人脸变小",
    "identity_mismatch": "身份不一致",
    "sustained_anomaly": "连续异常",
    "calibrating": "基线校准中",
    "tab_hidden": "切屏/离开页面",
    "fullscreen_exit": "退出全屏",
    "window_blur": "窗口失焦",
    "devtools_open": "开发者工具",
    "copy_paste": "复制/粘贴",
    "multi_screen": "多屏/投屏",
}

# 外部信号（前端上报）→ (事件标签, 严重级别, 分值)
EXTERNAL_SIGNALS: Dict[str, Tuple[str, int, float]] = {
    "tab_hidden": ("切屏 / 离开考试页面", 2, 45.0),
    "fullscreen_exit": ("退出全屏", 2, 40.0),
    "window_blur": ("考试窗口失焦", 1, 18.0),
    "devtools_open": ("打开开发者工具", 3, 75.0),
    "copy_paste": ("检测到复制 / 粘贴", 2, 40.0),
    "multi_screen": ("检测到多屏 / 投屏", 2, 50.0),
}


# ---------------- 数据结构 ----------------
@dataclass
class Event:
    """开发者：Mengxc"""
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
    """开发者：Mengxc"""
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
    # 增强字段（都有默认值，旧代码不受影响）
    calibrated: bool = False
    calib_progress: float = 0.0
    yaw_dev: float = 0.0
    pitch_dev: float = 0.0
    gaze_dx: float = 0.0
    gaze_dy: float = 0.0
    occluded: bool = False
    identity_sim: float = -1.0


# ---------------- 工具 ----------------
def _finite(v, default=0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def condition_label(code: str) -> str:
    return CONDITION_LABELS.get(code, code)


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


def _frame_is_occluded(frame: np.ndarray, cfg: CheatConfig) -> bool:
    """黑屏 / 镜头被挡住：整帧很暗或者几乎没有纹理对比度。"""
    try:
        small = cv2.resize(frame, (64, 48), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        mean, std = cv2.meanStdDev(gray)
        m, s = float(mean[0, 0]), float(std[0, 0])
        return m < cfg.occluded_luma or s < cfg.occluded_std
    except Exception:
        return False


# ---------------- 风险引擎 ----------------
class RiskEngine:
    """逐帧累积状态，产生风险分和事件。
    开发者：Mengxc
    """

    def __init__(self, cfg: Optional[CheatConfig] = None,
                 reference: Optional[np.ndarray] = None):
        self.cfg = cfg or CheatConfig()
        self._reference = reference
        self.reset()

    # ------------------------------------------------------------------
    def reset(self):
        cfg = self.cfg
        self.t = 0.0
        self.risk = 0.0
        self._last_t: Optional[float] = None
        self._prev_nose: Optional[np.ndarray] = None
        self._face_lost_for = 0.0
        self._occluded_for = 0.0
        self._eye_closed_for = 0.0
        self._multi_face_for = 0.0
        self._identity_bad_for = 0.0
        self._face_small_for = 0.0
        # 各类"持续时长"计时器（code -> 秒）
        self._dur: Dict[str, float] = {}
        self._last_fire: Dict[str, float] = {}
        self._recent: Deque[Tuple[float, str, float, int]] = deque()
        self._last_escalate = -1e9
        self._pulse = 0.0
        self._pulse_span = max(cfg.external_pulse_sec, 0.5)
        self._last_external: Dict[str, float] = {}

        # 个人基线
        self._cal: Dict[str, List[float]] = {
            "yaw": [], "pitch": [], "gx": [], "gy": [], "ear": [], "scale": []}
        self.base: Dict[str, float] = {}
        self.base_sigma: Dict[str, float] = {}
        self.calibrated = False

        # 平滑后的测量值
        self._sm: Dict[str, float] = {}
        self._sim_ema: Optional[float] = None
        self.last_identity_sim: Optional[float] = None
        self._calib_start: Optional[float] = None
        self._calib_done_t: Optional[float] = None

        self.events: List[Event] = []

    # ------------------------------------------------------------------
    def set_reference(self, descriptor: Optional[np.ndarray]):
        """设置考前基准人脸特征；传 None 关闭身份核验。"""
        self._reference = descriptor
        self._identity_bad_for = 0.0
        self._sim_ema = None

    @property
    def has_reference(self) -> bool:
        return self._reference is not None

    @property
    def calib_progress(self) -> float:
        if self.calibrated:
            return 1.0
        if self._calib_start is None or self.t <= 0:
            return 0.0
        return float(min(max(self.t / max(self.cfg.baseline_sec, 1e-3), 0.0), 1.0))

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
        self._recent.append((self.t, code, float(score), int(severity)))
        return True

    # ------------------------------------------------------------------
    def _smooth(self, key: str, value: float, alpha: Optional[float] = None) -> float:
        a = self.cfg.smooth_alpha if alpha is None else alpha
        prev = self._sm.get(key)
        if prev is None:
            cur = value
        else:
            cur = prev * (1.0 - a) + value * a
        self._sm[key] = cur
        return cur

    # ------------------------------------------------------------------
    def _finalize_calibration(self):
        floors = {"yaw": 4.0, "pitch": 4.0, "gx": 0.04, "gy": 0.04,
                  "ear": 0.03, "scale": 8.0}
        for k, vals in self._cal.items():
            if len(vals) >= 5:
                arr = np.asarray(vals, dtype=float)
                med = float(np.median(arr))
                mad = float(np.median(np.abs(arr - med)))
                sigma = max(1.4826 * mad, floors[k])
            else:
                med = float(np.median(vals)) if vals else self._sm.get(k, 0.0)
                sigma = floors[k]
            self.base[k] = med
            self.base_sigma[k] = sigma
        self.calibrated = True
        self._calib_done_t = self.t

    def _tolerance(self, key: str, base_limit: float, cap: float) -> float:
        """自适应容差：基线越不稳，阈值适当放宽，减少误报。"""
        sigma = self.base_sigma.get(key, 0.0)
        return float(min(max(base_limit, 2.2 * sigma), cap))

    # ------------------------------------------------------------------
    def push_external(self, t: float, code: str, detail: str = "") -> Event:
        """注入前端/外部信号（切屏、退出全屏、窗口失焦…），返回事件。"""
        code = (code or "external").strip()
        if code in EXTERNAL_SIGNALS:
            label, sev, score = EXTERNAL_SIGNALS[code]
        else:
            label, sev, score = ("外部异常信号", 2, 35.0)
        last = self._last_external.get(code)
        if last is not None and t - last < 2.0:
            # 2 秒内重复上报同一信号不重复计分
            ev = Event(t, code, label, sev, 0.0, detail or "重复信号（已合并）")
            return ev
        self._last_external[code] = t
        ev = Event(t, code, label, sev, score, detail or "前端上报")
        self.events.append(ev)
        self._recent.append((t, code, score, sev))
        self._pulse = max(self._pulse, min(100.0, score * 1.4))
        self._maybe_escalate(t, [ev])
        return ev

    def _maybe_escalate(self, t: float, events: List[Event]) -> Optional[Event]:
        """短时间内多次异常 → 合成一条「多项异常连续出现」严重事件。"""
        cfg = self.cfg
        while self._recent and self._recent[0][0] < t - cfg.escalation_window_sec:
            self._recent.popleft()
        sig = [r for r in self._recent
               if r[3] >= 2 and r[1] != "sustained_anomaly"]
        if len(sig) < cfg.escalation_min_events:
            return None
        codes = {r[1] for r in sig}
        total = sum(r[2] for r in sig)
        if len(codes) < cfg.escalation_min_codes or total < cfg.escalation_min_score:
            return None
        if t - self._last_escalate < cfg.escalation_cooldown_sec:
            return None
        self._last_escalate = t
        names = "、".join(dict.fromkeys(condition_label(r[1]) for r in sig))
        ev = Event(t, "sustained_anomaly", "多项异常连续出现", 3,
                   cfg.risk_weights.get("sustained_anomaly", 60.0),
                   f"{cfg.escalation_window_sec:.0f}s 内 {len(sig)} 次预警（{names}）")
        self.events.append(ev)
        events.append(ev)
        self._recent.append((t, ev.code, ev.score, ev.severity))
        return ev

    # ------------------------------------------------------------------
    def update(self, t: float, face, frame: np.ndarray
               ) -> Tuple[FrameState, List[Event]]:
        cfg = self.cfg
        self.t = float(t)
        dt = 0.0
        if self._last_t is not None:
            dt = max(0.0, min(0.5, self.t - self._last_t))
        step = max(dt, 1.0 / 25.0)
        self._last_t = self.t

        if self._calib_start is None:
            self._calib_start = self.t
        # 外部信号风险脉冲随时间衰减
        self._pulse = max(0.0, self._pulse - dt * (100.0 / self._pulse_span))

        events: List[Event] = []
        conditions: List[str] = []
        raw = 0.0
        W = cfg.risk_weights

        # 进度：按相对开始时间
        elapsed = max(self.t - self._calib_start, 0.0)
        calib_progress = 1.0 if self.calibrated else min(elapsed / max(cfg.baseline_sec, 1e-3), 1.0)

        # ---------- 没有人脸 ----------
        if face is None or not getattr(face, "ok", False):
            self._face_lost_for += dt
            self._occluded_for += dt
            for k in ("head_turn", "head_down", "head_down_long", "gaze_side",
                      "gaze_down", "desk_gaze", "multi_face"):
                self._dur[k] = 0.0
            self._eye_closed_for = 0.0
            self._multi_face_for = 0.0
            self._face_small_for = 0.0
            self._identity_bad_for = 0.0
            self._prev_nose = None

            occluded = _frame_is_occluded(frame, cfg) if frame is not None else False
            if occluded:
                conditions.append("camera_occluded")
                raw += W["camera_occluded"]
                if self._occluded_for >= cfg.occluded_sec:
                    self._fire(events, "camera_occluded", "画面被遮挡 / 黑屏", 3,
                               W["camera_occluded"],
                               f"画面连续 {self._occluded_for:.1f}s 无有效内容")
            elif self._face_lost_for >= cfg.face_lost_sec:
                conditions.append("face_missing")
                raw += W["face_missing"]
                self._fire(events, "face_missing", "人脸离席 / 离开画面", 2,
                           W["face_missing"],
                           f"连续 {self._face_lost_for:.1f}s 未检到人脸")
            self.risk = self.risk * (1 - cfg.ema_alpha) + min(100.0, raw) * cfg.ema_alpha
            self.risk = min(100.0, max(self.risk, self._pulse))
            self._maybe_escalate(self.t, events)
            return FrameState(
                self.t, self.risk, False, 0, conditions=conditions,
                calibrated=self.calibrated, calib_progress=calib_progress,
                occluded=occluded,
                identity_sim=(self._sim_ema if self._sim_ema is not None else -1.0),
            ), events

        # ---------- 有人脸 ----------
        self._face_lost_for = 0.0
        self._occluded_for = 0.0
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

        # 平滑
        syaw = self._smooth("yaw", yaw)
        spitch = self._smooth("pitch", pitch)
        sgx = self._smooth("gx", gx)
        sgy = self._smooth("gy", gy)
        sear = self._smooth("ear", ear, alpha=0.25)

        # 校准期采集
        if not self.calibrated:
            for k, v in (("yaw", syaw), ("pitch", spitch), ("gx", sgx),
                         ("gy", sgy), ("ear", sear), ("scale", scale)):
                self._cal[k].append(float(v))
            if elapsed >= cfg.baseline_sec:
                self._finalize_calibration()

        # 相对基线的偏移
        if self.calibrated:
            yaw_dev = syaw - self.base["yaw"]
            pitch_dev = spitch - self.base["pitch"]
            gaze_dx = sgx - self.base["gx"]
            gaze_dy = sgy - self.base["gy"]
            base_ear = self.base["ear"]
            base_scale = self.base["scale"]
        else:
            yaw_dev, pitch_dev = 0.0, 0.0
            gaze_dx, gaze_dy = 0.0, 0.0
            base_ear, base_scale = sear, scale

        nose = pts[1]
        motion = 0.0
        if self._prev_nose is not None and dt > 0:
            motion = float(np.linalg.norm(nose - self._prev_nose)) / max(wpx, 1)
        self._prev_nose = nose.copy()

        # ---------- 身份核验 ----------
        identity_sim = self._sim_ema if self._sim_ema is not None else -1.0
        if self._reference is not None and elapsed >= cfg.identity_check_after:
            try:
                desc = _identity.descriptor(frame, pts)
                sim = _identity.similarity(self._reference, desc) if desc is not None else None
            except Exception:
                sim = None
            if sim is not None:
                self._sim_ema = sim if self._sim_ema is None else 0.6 * self._sim_ema + 0.4 * sim
                self.last_identity_sim = self._sim_ema
                identity_sim = self._sim_ema
                th = cfg.identity_threshold
                if self._sim_ema < th:
                    self._identity_bad_for += step
                    # 偏离阈值越多分越高：刚好在阈值边缘时给低分，明显不像时给满分
                    k = min(1.0, 0.35 + (th - self._sim_ema) / 0.15)
                    if self._identity_bad_for >= 0.6:
                        conditions.append("identity_mismatch")
                        raw += W["identity_mismatch"] * k
                    if self._identity_bad_for >= cfg.identity_confirm_sec:
                        self._fire(events, "identity_mismatch", "人脸身份不一致", 3,
                                   W["identity_mismatch"] * k,
                                   f"与基准相似度 {self._sim_ema:.2f}（阈值 {th:.2f}）")
                else:
                    self._identity_bad_for = max(0.0, self._identity_bad_for - step * 2.0)
        else:
            self._identity_bad_for = 0.0

        # ---------- 多人脸（需持续确认） ----------
        face_count = int(getattr(face, "face_count", 1) or 1)
        if face_count > 1:
            self._multi_face_for += step
            if self._multi_face_for >= 0.2:
                conditions.append("multi_face")
                raw += W["multi_face"]
            if self._multi_face_for >= cfg.multi_face_confirm_sec:
                others = len(getattr(face, "other_faces", ()) or ())
                self._fire(events, "multi_face", "画面出现多人", 3, W["multi_face"],
                           f"检出 {face_count} 张有效人脸（另有 {others} 人）")
        else:
            self._multi_face_for = 0.0

        # 校准完成前，姿态/视线类事件不触发，避免开头误报
        if not self.calibrated:
            conditions.append("calibrating")

        # ---------- 左右转头 ----------
        yaw_lim = self._tolerance("yaw", cfg.yaw_limit_deg, 48.0)
        ay = abs(yaw_dev)
        if self.calibrated and ay > yaw_lim:
            self._dur["head_turn"] = self._dur.get("head_turn", 0.0) + step
            k = min(1.0, (ay - yaw_lim) / 35.0)
            conditions.append("head_turn")
            raw += W["head_turn"] * k
            if self._dur["head_turn"] >= cfg.min_event_sec:
                self._fire(events, "head_turn", "头部明显转向", 2,
                           W["head_turn"] * k,
                           f"偏离基线 {yaw_dev:+.0f}°（阈值 {yaw_lim:.0f}°）")
        else:
            self._dur["head_turn"] = 0.0

        # ---------- 低头 / 仰头 ----------
        pitch_lim = self._tolerance("pitch", cfg.pitch_limit_deg, 46.0)
        ap = abs(pitch_dev)
        if self.calibrated and ap > pitch_lim:
            self._dur["head_down"] = self._dur.get("head_down", 0.0) + step
            k = min(1.0, (ap - pitch_lim) / 32.0)
            conditions.append("head_down")
            raw += W["head_down"] * k
            if self._dur["head_down"] >= 0.8:
                self._fire(events, "head_down", "低头 / 仰头", 1,
                           W["head_down"] * k,
                           f"偏离基线 {pitch_dev:+.0f}°（阈值 {pitch_lim:.0f}°）")
            if self._dur["head_down"] >= cfg.head_down_long_sec and ap > pitch_lim + 8.0:
                conditions.append("head_down_long")
                raw += (W["head_down_long"] - W["head_down"]) * k
                self._fire(events, "head_down_long", "长时间低头 / 仰头", 2,
                           W["head_down_long"] * k,
                           f"持续 {self._dur['head_down']:.1f}s，偏离基线 {pitch_dev:+.0f}°")
        else:
            self._dur["head_down"] = 0.0
            self._dur["head_down_long"] = 0.0

        # ---------- 视线左右偏离 ----------
        gaze_lim = self._tolerance("gx", cfg.gaze_limit, 0.30)
        dgx = abs(gaze_dx)
        if self.calibrated and dgx > gaze_lim:
            self._dur["gaze_side"] = self._dur.get("gaze_side", 0.0) + step
            k = min(1.0, (dgx - gaze_lim) / 0.22)
            conditions.append("gaze_side")
            raw += W["gaze_side"] * k
            if self._dur["gaze_side"] >= cfg.min_event_sec:
                self._fire(events, "gaze_side", "视线明显偏离", 2,
                           W["gaze_side"] * k,
                           f"横向偏离基线 {gaze_dx:+.2f}（阈值 {gaze_lim:.2f}）")
        else:
            self._dur["gaze_side"] = 0.0

        # ---------- 视线向下 ----------
        down_lim = max(0.26, 2.2 * self.base_sigma.get("gy", 0.04)) if self.calibrated else 0.26
        dgy = abs(gaze_dy)
        if self.calibrated and dgy > down_lim:
            self._dur["gaze_down"] = self._dur.get("gaze_down", 0.0) + step
            k = min(1.0, (dgy - down_lim) / 0.22)
            conditions.append("gaze_down")
            raw += W["gaze_down"] * k
            if self._dur["gaze_down"] >= 1.2:
                self._fire(events, "gaze_down", "视线向下（可能看题 / 书写）", 1,
                           W["gaze_down"] * k,
                           f"向下偏离基线 {gaze_dy:+.2f}")
        else:
            self._dur["gaze_down"] = 0.0

        # ---------- 低头 + 向下看 同时持续 => 疑似注视桌下 ----------
        if (self.calibrated and ap > pitch_lim and dgy > down_lim
                and self._dur.get("head_down", 0.0) >= cfg.desk_gaze_sec):
            conditions.append("desk_gaze")
            raw += W["desk_gaze"]
            self._fire(events, "desk_gaze", "长时间低头注视桌下", 2,
                       W["desk_gaze"],
                       f"低头并向下看持续 {self._dur['head_down']:.1f}s（可能书写 / 看资料，需人工复核）")
        else:
            if not (ap > pitch_lim and dgy > down_lim):
                self._dur["desk_gaze"] = 0.0

        # ---------- 长时间闭眼（结合个人基线，戴眼镜也能适配） ----------
        closed_th = min(cfg.ear_closed, base_ear * 0.55) if self.calibrated else cfg.ear_closed
        if sear < closed_th:
            self._eye_closed_for += step
            if self._eye_closed_for >= cfg.eye_closed_sec:
                conditions.append("eye_closed")
                raw += W["eye_closed"]
                self._fire(events, "eye_closed", "长时间闭眼", 1, W["eye_closed"],
                           "可能打盹、眨眼过久或刻意遮挡视线")
        else:
            self._eye_closed_for = 0.0

        # ---------- 头部突然大幅移动 ----------
        motion_per_sec = motion / max(dt, 1e-3) if dt > 0 else 0.0
        if self.calibrated and motion_per_sec > 1.0:
            k = min(1.0, (motion_per_sec - 1.0) / 2.0)
            conditions.append("motion_jump")
            raw += W["motion_jump"] * k
            self._fire(events, "motion_jump", "头部突然大幅移动", 1,
                       W["motion_jump"] * k, "疑似起身或快速转头")
        # ---------- 人脸变小（远离摄像头 / 后仰） ----------
        if self.calibrated and base_scale > 1 and scale < base_scale * cfg.face_small_ratio:
            self._face_small_for += step
            k = min(1.0, (base_scale * cfg.face_small_ratio - scale)
                    / max(base_scale * 0.3, 1e-6))
            conditions.append("face_small")
            raw += W["face_small"] * k
            if self._face_small_for >= 1.0:
                self._fire(events, "face_small", "人脸变小（身体后仰 / 远离）", 1,
                           W["face_small"] * k,
                           f"脸宽 {scale:.0f}px，基线 {base_scale:.0f}px")
        else:
            self._face_small_for = 0.0

        # ---------- 风险分 ----------
        self.risk = self.risk * (1 - cfg.ema_alpha) + min(100.0, raw) * cfg.ema_alpha
        self.risk = min(100.0, max(self.risk, self._pulse))
        self._maybe_escalate(self.t, events)

        return FrameState(
            t=self.t, risk=self.risk, face_ok=True, face_count=face_count,
            yaw=yaw, pitch=pitch, roll=roll, gaze_x=gx, gaze_y=gy, ear=ear,
            face_scale=scale, conditions=conditions,
            calibrated=self.calibrated, calib_progress=calib_progress,
            yaw_dev=yaw_dev, pitch_dev=pitch_dev,
            gaze_dx=gaze_dx, gaze_dy=gaze_dy, occluded=False,
            identity_sim=identity_sim,
        ), events


# ---------------- 叠加绘制 ----------------
def annotate(frame: np.ndarray, state: FrameState) -> np.ndarray:
    """在画面上画风险 HUD；用英文避免 cv2 中文乱码，GUI 里另有中文说明。"""
    vis = frame.copy()
    col = (80, 220, 120) if state.risk < 35 else \
          (80, 220, 240) if state.risk < 55 else \
          (80, 180, 250) if state.risk < 70 else (80, 80, 250)
    cv2.rectangle(vis, (10, 10), (300, 104), (15, 20, 26), -1)
    cv2.rectangle(vis, (10, 10), (300, 104), col, 1)
    cv2.putText(vis, f"RISK {state.risk:5.1f}", (20, 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, col, 2, cv2.LINE_AA)
    if not state.calibrated:
        line2 = f"CALIBRATING {int(state.calib_progress * 100)}%"
    else:
        codes = ",".join(state.conditions[:3]) if state.conditions else "normal"
        line2 = codes
    cv2.putText(vis, line2, (20, 66),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 210, 220), 1, cv2.LINE_AA)
    extra = []
    if state.face_count > 1:
        extra.append(f"FACES {state.face_count}")
    if state.identity_sim >= 0:
        extra.append(f"ID {state.identity_sim:.2f}")
    if state.occluded:
        extra.append("OCCLUDED")
    if extra:
        cv2.putText(vis, "  ".join(extra), (20, 90),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (160, 190, 210), 1, cv2.LINE_AA)
    return vis
