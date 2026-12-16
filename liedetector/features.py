"""逐帧面部几何特征 + 采样区域工具。

所有长度都除以「瞳距」做归一化，这样离摄像头远近不影响数值。
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

import cv2
import numpy as np

# FaceMesh 关键点索引
L_EYE = [33, 160, 158, 133, 153, 144]
R_EYE = [362, 385, 387, 263, 373, 380]
L_BROW_INNER, R_BROW_INNER = 55, 285
L_BROW_MID, R_BROW_MID = 105, 334
L_EYE_TOP, R_EYE_TOP = 159, 386
MOUTH_L, MOUTH_R = 61, 291
LIP_UP, LIP_DN = 13, 14
NOSE_TIP = 1
FOREHEAD_TOP = 10
CHIN = 152


def _d(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(a - b))


def eye_aspect_ratio(pts: np.ndarray, idx) -> float:
    """EAR：眼睛纵横比。睁眼约 0.25~0.35，闭眼接近 0。"""
    p1, p2, p3, p4, p5, p6 = (pts[i] for i in idx)
    horiz = _d(p1, p4)
    if horiz < 1e-6:
        return 0.0
    return (_d(p2, p6) + _d(p3, p5)) / (2.0 * horiz)


def compute_landmark_features(pts: np.ndarray, yaw: float, pitch: float, roll: float,
                              prev_pts: Optional[np.ndarray] = None) -> Dict[str, float]:
    """从一帧关键点算出所有几何特征。"""
    inter = _d(pts[33], pts[263])          # 瞳距，作为尺度基准
    if inter < 1e-6:
        inter = 1.0

    ear_l = eye_aspect_ratio(pts, L_EYE)
    ear_r = eye_aspect_ratio(pts, R_EYE)
    ear = 0.5 * (ear_l + ear_r)

    # 嘴：张开度与宽度（嘴唇压紧时宽度/瞳距会变小）
    mouth_h = _d(pts[LIP_UP], pts[LIP_DN])
    mouth_w = _d(pts[MOUTH_L], pts[MOUTH_R])
    mar = mouth_h / max(mouth_w, 1e-6)
    mouth_width_ratio = mouth_w / inter

    # 眉毛：上扬 & 眉间收紧
    brow_l = pts[L_BROW_MID, 1]
    brow_r = pts[R_BROW_MID, 1]
    eye_l = pts[L_EYE_TOP, 1]
    eye_r = pts[R_EYE_TOP, 1]
    brow_raise = ((eye_l - brow_l) + (eye_r - brow_r)) * 0.5 / inter
    brow_furrow = _d(pts[L_BROW_INNER], pts[R_BROW_INNER]) / inter

    # 面部不对称：以鼻尖为轴，左右嘴角 / 眼角到鼻尖的距离差
    nose = pts[NOSE_TIP]
    d_ml, d_mr = _d(nose, pts[MOUTH_L]), _d(nose, pts[MOUTH_R])
    d_el, d_er = _d(nose, pts[33]), _d(nose, pts[263])
    asym_mouth = abs(d_ml - d_mr) / max(d_ml + d_mr, 1e-6)
    asym_eye = abs(d_el - d_er) / max(d_el + d_er, 1e-6)

    # 嘴角高度差（假笑的经典线索：一侧明显更高）
    mouth_mid_y = 0.5 * (pts[LIP_UP, 1] + pts[LIP_DN, 1])
    corner_asym = abs(pts[MOUTH_L, 1] - mouth_mid_y) - abs(pts[MOUTH_R, 1] - mouth_mid_y)
    corner_asym = abs(corner_asym) / inter

    feats = {
        "ear": ear,
        "ear_l": ear_l,
        "ear_r": ear_r,
        "mar": mar,
        "mouth_width": mouth_width_ratio,
        "brow_raise": brow_raise,
        "brow_furrow": brow_furrow,
        "asym_mouth": asym_mouth,
        "asym_eye": asym_eye,
        "corner_asym": corner_asym,
        "asymmetry": 0.5 * (asym_mouth + asym_eye) + 0.5 * corner_asym,
        "yaw": yaw,
        "pitch": pitch,
        "roll": roll,
        "face_scale": inter,
    }

    # 帧间运动能量（归一化后的关键点位移）
    if prev_pts is not None and len(prev_pts) == len(pts):
        disp = np.linalg.norm(pts - prev_pts, axis=1).mean() / inter
        feats["motion_energy"] = float(disp)
    else:
        feats["motion_energy"] = 0.0

    return feats


# ----------------------------------------------------------------------
def forehead_roi(bbox: Tuple[float, float, float, float],
                 width: int, height: int,
                 pts: Optional[np.ndarray] = None) -> Tuple[int, int, int, int]:
    """额头采样区域（rPPG 用）。

    优先用关键点定位：发际线(10) 到 眉毛(105/334) 之间的上 3/4 区域，
    避开眉毛和头发；没有关键点时退化为按人脸外框估算。
    """
    x1, y1, x2, y2 = bbox
    if pts is not None and len(pts) > 400:
        top = float(pts[FOREHEAD_TOP][1])
        brow = 0.5 * (float(pts[L_BROW_MID][1]) + float(pts[R_BROW_MID][1]))
        span = brow - top
        if span > 6:
            left = float(pts[103][0])
            right = float(pts[332][0])
            inset = 0.16 * (right - left)
            rx1 = int(left + inset)
            rx2 = int(right - inset)
            ry1 = int(top + 0.20 * span)
            ry2 = int(top + 0.80 * span)
            rx1, rx2 = max(0, rx1), min(width - 1, rx2)
            ry1, ry2 = max(0, ry1), min(height - 1, ry2)
            if rx2 - rx1 >= 8 and ry2 - ry1 >= 8:
                return rx1, ry1, rx2, ry2

    w, h = x2 - x1, y2 - y1
    rx1 = int(x1 + 0.30 * w)
    rx2 = int(x1 + 0.70 * w)
    ry1 = int(y1 + 0.08 * h)
    ry2 = int(y1 + 0.28 * h)
    rx1, rx2 = max(0, rx1), min(width - 1, rx2)
    ry1, ry2 = max(0, ry1), min(height - 1, ry2)
    if rx2 - rx1 < 8 or ry2 - ry1 < 8:
        return 0, 0, 0, 0
    return rx1, ry1, rx2, ry2


def skin_mean_rgb(frame_bgr: np.ndarray, roi: Tuple[int, int, int, int]
                  ) -> Tuple[float, float, float, float]:
    """取 ROI 内皮肤像素的平均 RGB（顺序 R,G,B）与有效像素占比。"""
    x1, y1, x2, y2 = roi
    if x2 <= x1 or y2 <= y1:
        return 0.0, 0.0, 0.0, 0.0
    patch = frame_bgr[y1:y2, x1:x2]
    ycrcb = cv2.cvtColor(patch, cv2.COLOR_BGR2YCrCb)
    cr, cb = ycrcb[:, :, 1], ycrcb[:, :, 2]
    mask = (cr >= 133) & (cr <= 173) & (cb >= 77) & (cb <= 127)
    ratio = float(mask.mean())
    if ratio < 0.35:                       # 皮肤像素太少，整块区域直接用
        mask[:] = True
        ratio = 0.0
    b, g, r = cv2.mean(patch, mask=mask.astype(np.uint8) * 255)[:3]
    return float(r), float(g), float(b), ratio
