"""摄像头采集与分段录像。"""
from __future__ import annotations

import os
import threading
import time
from typing import List, Optional

import cv2
import numpy as np


class CameraStream:
    """后台线程持续读摄像头，主线程只读最新一帧。
    开发者：Mengxc
    """

    def __init__(self, index: int = 0, width: int = 1280, height: int = 720, fps: int = 25):
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.cap: Optional[cv2.VideoCapture] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._frame_t = 0.0
        self.error = ""

    def start(self) -> bool:
        if self._running:
            return True
        cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            self.error = f"无法打开摄像头 {self.index}"
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        self.cap = cap
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _loop(self):
        while self._running and self.cap is not None:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            with self._lock:
                self._frame = frame
                self._frame_t = time.time()
            time.sleep(0.005)

    def read(self) -> Optional[np.ndarray]:
        with self._lock:
            if self._frame is None:
                return None
            return self._frame.copy()

    @property
    def frame_time(self) -> float:
        with self._lock:
            return self._frame_t

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        with self._lock:
            self._frame = None


class SegmentRecorder:
    """按固定时长自动切段录像，避免单个文件无限变大。
    开发者：Mengxc
    """

    def __init__(self, out_dir: str, segment_sec: int = 300,
                 fps: int = 25, size: Optional[tuple] = None):
        self.out_dir = os.path.abspath(out_dir)
        self.segment_sec = max(10, int(segment_sec))
        self.fps = int(fps)
        self.size = size
        self.paths: List[str] = []
        self._writer: Optional[cv2.VideoWriter] = None
        self._seg_start = 0.0
        self._seg_idx = 0
        self.active = False

    def start(self):
        os.makedirs(self.out_dir, exist_ok=True)
        self.active = True
        self._seg_idx = 0
        self._writer = None

    def _new_writer(self, frame: np.ndarray, t: float):
        if self._writer is not None:
            self._writer.release()
        h, w = frame.shape[:2]
        size = self.size or (w, h)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        path = os.path.join(self.out_dir, f"exam_{stamp}_seg{self._seg_idx:03d}.mp4")
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self._writer = cv2.VideoWriter(path, fourcc, float(self.fps), size)
        self._seg_start = t
        self.paths.append(path)
        self._seg_idx += 1

    def write(self, frame: np.ndarray, t: Optional[float] = None):
        if not self.active or frame is None:
            return
        t = float(t if t is not None else time.time())
        if (self._writer is None or
                t - self._seg_start >= self.segment_sec):
            self._new_writer(frame, t)
        if self.size and (frame.shape[1], frame.shape[0]) != tuple(self.size):
            frame = cv2.resize(frame, tuple(self.size))
        self._writer.write(frame)

    def stop(self):
        self.active = False
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        return list(self.paths)
