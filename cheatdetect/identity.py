"""轻量人脸特征比对（考前身份核验用，不依赖额外深度学习模型）。

原理：
  1. 用双眼关键点把人脸旋转对齐（让双眼水平）；
  2. 裁出人脸区域，统一缩放到 64×64，做 CLAHE 均衡；
  3. 提取 HOG 方向梯度直方图 + 低分辨率灰度结构特征，拼成 L2 归一化向量；
  4. 两张脸用余弦相似度比较（0~1，越大越像）。

定位：够用的"同一人 / 不同人"粗筛，适合同一考场、同一摄像头、相近光线；
不是安防级人脸识别，不能替代实名认证/公安库比对。阈值可在 CheatConfig 里调。
"""
from __future__ import annotations

from typing import Optional, Tuple

import cv2
import numpy as np

DESC_SIZE = 64


def _eye_centers(pts: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """左右眼中心（优先虹膜中心 468/473，退化用眼角 33/263）。"""
    if len(pts) > 474:
        return pts[468].astype(np.float64), pts[473].astype(np.float64)
    return (0.5 * (pts[33] + pts[133])).astype(np.float64), \
           (0.5 * (pts[362] + pts[263])).astype(np.float64)


def align_face(frame_bgr: np.ndarray, pts: np.ndarray) -> Optional[np.ndarray]:
    """按双眼连线旋转对齐，裁出人脸正方形区域（BGR）。"""
    if frame_bgr is None or pts is None or len(pts) < 400:
        return None
    le, re = _eye_centers(pts)
    dx, dy = re[0] - le[0], re[1] - le[1]
    if abs(dx) < 1e-3 and abs(dy) < 1e-3:
        return None
    angle = float(np.degrees(np.arctan2(dy, dx)))
    mid = (le + re) * 0.5
    h, w = frame_bgr.shape[:2]
    M = cv2.getRotationMatrix2D((float(mid[0]), float(mid[1])), angle, 1.0)
    rot = cv2.warpAffine(frame_bgr, M, (w, h), flags=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)
    rpts = (pts.astype(np.float64) @ M[:, :2].T) + M[:, 2]
    x1, y1 = rpts.min(axis=0)
    x2, y2 = rpts.max(axis=0)
    fw, fh = x2 - x1, y2 - y1
    if fw < 12 or fh < 12:
        return None
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    side = max(fw, fh) * 1.18
    sx1 = int(max(0, cx - side * 0.5))
    sy1 = int(max(0, cy - side * 0.5))
    sx2 = int(min(w, cx + side * 0.5))
    sy2 = int(min(h, cy + side * 0.5))
    if sx2 - sx1 < 12 or sy2 - sy1 < 12:
        return None
    crop = rot[sy1:sy2, sx1:sx2]
    return cv2.resize(crop, (DESC_SIZE, DESC_SIZE), interpolation=cv2.INTER_AREA)


def _hog(gray: np.ndarray) -> np.ndarray:
    g = gray.astype(np.float32) / 255.0
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.rad2deg(np.arctan2(gy, gx)) % 180.0) / 20.0      # 0~9
    cell = 8
    n_cells = DESC_SIZE // cell
    bins = 9
    hist = np.zeros((n_cells, n_cells, bins), dtype=np.float32)
    for cy in range(n_cells):
        for cx in range(n_cells):
            m = mag[cy * cell:(cy + 1) * cell, cx * cell:(cx + 1) * cell].ravel()
            a = ang[cy * cell:(cy + 1) * cell, cx * cell:(cx + 1) * cell].ravel()
            b0 = np.floor(a).astype(int) % bins
            b1 = (b0 + 1) % bins
            w1 = a - np.floor(a)
            np.add.at(hist[cy, cx], b0, m * (1.0 - w1))
            np.add.at(hist[cy, cx], b1, m * w1)
    v = hist.ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-8 else v


def descriptor_from_crop(crop_bgr: np.ndarray) -> Optional[np.ndarray]:
    if crop_bgr is None or crop_bgr.size == 0:
        return None
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)
    hog = _hog(gray)
    low = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = low.ravel()
    low = low - low.mean()
    n = float(np.linalg.norm(low))
    if n > 1e-8:
        low = low / n
    desc = np.concatenate([hog * 0.75, low * 0.65]).astype(np.float32)
    n = float(np.linalg.norm(desc))
    if n > 1e-8:
        desc = desc / n
    return desc


def descriptor(frame_bgr: np.ndarray, pts: np.ndarray) -> Optional[np.ndarray]:
    crop = align_face(frame_bgr, pts)
    return descriptor_from_crop(crop)


def similarity(d1: Optional[np.ndarray], d2: Optional[np.ndarray]) -> float:
    if d1 is None or d2 is None:
        return 0.0
    a = np.asarray(d1, dtype=np.float32).ravel()
    b = np.asarray(d2, dtype=np.float32).ravel()
    if a.shape != b.shape:
        return 0.0
    return float(np.clip(np.dot(a, b), -1.0, 1.0))
