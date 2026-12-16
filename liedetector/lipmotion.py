"""嘴部动作检测（降级版"唇语"）。

注意：这里不做"看嘴型读文字"——中文唇语没有可靠开源模型，
纯视觉还原文字不可行。本模块只检测"谁在张嘴说话"，
把说话动作作为作弊辅助信号，并与说话人分离结果对应。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

# MediaPipe FaceMesh 嘴唇关键点
_UPPER = [13, 14, 0, 267, 270, 291, 328]
_LOWER = [14, 152, 17, 314, 405, 321, 375]
_LEFT = [61, 146, 91, 181, 84, 17, 314]
_RIGHT = [291, 375, 321, 405, 314, 17, 84]
_MOUTH_IDX = sorted(set(_UPPER + _LOWER + _LEFT + _RIGHT))


def mouth_open(pts: np.ndarray) -> float:
    """嘴部开合度：上下唇中心距离 / 脸宽，归一化。"""
    if pts is None or len(pts) < 400:
        return 0.0
    try:
        upper = np.mean(pts[[13, 14, 0]], axis=0)
        lower = np.mean(pts[[152, 17, 314]], axis=0)
        face_w = float(np.linalg.norm(pts[234] - pts[454]))
        if face_w < 1e-3:
            face_w = float(np.ptp(pts[:, 0]))
        return float(np.linalg.norm(upper - lower) / max(face_w, 1e-3))
    except Exception:
        return 0.0


def mouth_aspect(pts: np.ndarray) -> float:
    """嘴部宽高比变化，辅助判断说话时的嘴形变化。"""
    if pts is None or len(pts) < 400:
        return 0.0
    try:
        w = float(np.linalg.norm(pts[61] - pts[291]))
        h = float(np.linalg.norm(pts[13] - pts[14]))
        return h / max(w, 1e-3)
    except Exception:
        return 0.0


@dataclass
class FaceTrack:
    """一张脸的跟踪状态，用画面 x 中心作为稳定 ID 的近似。
    开发者：Mengxc
    """
    track_id: int
    center_x: float
    x_norm: float                      # 0=画面左, 1=画面右
    talking_ratio: float = 0.0
    samples: int = 0


class LipMotionTracker:
    """跨帧跟踪多张脸的嘴动，判定每张脸是否在说话。
    开发者：Mengxc
    """

    def __init__(self, open_threshold: float = 0.045,
                 history: int = 45, max_faces: int = 6):
        self.open_threshold = open_threshold
        self.history = history
        self.max_faces = max_faces
        self._tracks: Dict[int, Deque[float]] = {}
        self._last_centers: Dict[int, float] = {}
        self._next_id = 0

    def _match(self, centers: List[float]) -> List[int]:
        """把当前帧每张脸按 x 位置匹配到已有 track。"""
        ids: List[int] = []
        used = set()
        for cx in centers:
            best, best_d = None, 1e9
            for tid, last in self._last_centers.items():
                if tid in used:
                    continue
                d = abs(cx - last)
                if d < best_d:
                    best, best_d = tid, d
            if best is not None and best_d < 0.22:
                ids.append(best)
                used.add(best)
            else:
                ids.append(self._next_id)
                self._next_id += 1
        self._last_centers = {tid: cx for tid, cx in zip(ids, centers)}
        # 清掉长期没出现的 track
        for tid in list(self._tracks):
            if tid not in ids and len(self._tracks[tid]) > self.history * 3:
                self._tracks.pop(tid, None)
                self._last_centers.pop(tid, None)
        return ids

    def update(self, faces: List[np.ndarray], frame_width: int) -> List[FaceTrack]:
        """输入一组人脸关键点，输出每张脸的说话活跃度。"""
        centers = []
        for pts in faces[: self.max_faces]:
            try:
                centers.append(float(np.mean(pts[:, 0])) / max(frame_width, 1))
            except Exception:
                centers.append(0.5)
        ids = self._match(centers)

        out: List[FaceTrack] = []
        for tid, cx, pts in zip(ids, centers, faces[: self.max_faces]):
            q = self._tracks.setdefault(tid, deque(maxlen=self.history))
            val = mouth_open(pts)
            q.append(1.0 if val > self.open_threshold else 0.0)
            ratio = float(np.mean(q)) if q else 0.0
            out.append(FaceTrack(track_id=tid, center_x=cx, x_norm=cx,
                                 talking_ratio=ratio, samples=len(q)))
        return out

    def active_speakers(self, threshold: float = 0.12) -> List[FaceTrack]:
        """当前最可能在说话的人脸（说话动作占比超阈值）。"""
        result = []
        for tid, q in self._tracks.items():
            ratio = float(np.mean(q)) if q else 0.0
            if ratio >= threshold and tid in self._last_centers:
                result.append(FaceTrack(track_id=tid,
                                        center_x=self._last_centers[tid],
                                        x_norm=self._last_centers[tid],
                                        talking_ratio=ratio, samples=len(q)))
        return sorted(result, key=lambda t: t.talking_ratio, reverse=True)


def map_speaker_to_face(speaker: str, active: List[FaceTrack]) -> Optional[str]:
    """把说话人标签映射到画面位置描述（左/中/右）。"""
    if not active:
        return None
    # 简单稳定映射：SPEAKER_00 -> 活跃度最高的人脸
    try:
        idx = int(speaker.split("_")[-1])
    except Exception:
        idx = 0
    if idx >= len(active):
        return None
    t = active[idx % len(active)]
    pos = "左" if t.x_norm < 0.38 else ("右" if t.x_norm > 0.62 else "中")
    return f"画面{pos}侧的人 (ID {t.track_id})"
