"""人脸关键点检测 + 头部姿态估计。

兼容两代 MediaPipe：
  * 1.x  -> mediapipe.tasks（FaceLandmarker，需要 models/face_landmarker.task）
  * 0.10 -> mediapipe.solutions.face_mesh（老接口，无需模型文件）

对外统一返回 478 个归一化关键点对应的像素坐标。
"""
from __future__ import annotations

import os
import sys
import urllib.request
from dataclasses import dataclass
from typing import List, Optional

import cv2
import numpy as np

# 关掉 MediaPipe / LiteRT 的 INFO 日志刷屏（必须在导入前设置）
os.environ.setdefault("GLOG_minloglevel", "3")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("GRPC_VERBOSITY", "ERROR")

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
             "face_landmarker/float16/latest/face_landmarker.task")
MODEL_MIRROR = ("https://hf-mirror.com/onnx-community/mediapipe-face-landmarker/"
                "resolve/main/face_landmarker.task")

# 用于 solvePnP 的通用 3D 人脸模型（单位 mm，原点在鼻尖）
_MODEL_3D = np.array([
    (0.0, 0.0, 0.0),          # 1   鼻尖
    (0.0, -63.6, -12.5),      # 152 下巴
    (-43.3, 32.7, -26.0),     # 33  左眼外眼角
    (43.3, 32.7, -26.0),      # 263 右眼外眼角
    (-28.9, -28.9, -24.1),    # 61  左嘴角
    (28.9, -28.9, -24.1),     # 291 右嘴角
], dtype=np.float64)
_PNP_IDX = [1, 152, 33, 263, 61, 291]


@dataclass
class FaceResult:
    landmarks: np.ndarray          # (N, 2) 像素坐标
    bbox: tuple                    # (x1, y1, x2, y2)
    yaw: float                     # 左右转头，度
    pitch: float                   # 抬头低头，度
    roll: float                    # 歪头，度
    face_count: int = 1            # 画面中检出的人脸数（作弊检测需要多人脸）

    @property
    def ok(self) -> bool:
        return self.landmarks is not None and len(self.landmarks) > 400


# ----------------------------------------------------------------------
def ensure_model(path: str, quiet: bool = False) -> str:
    """确保 FaceLandmarker 模型存在，不存在则自动下载。"""
    if os.path.isfile(path) and os.path.getsize(path) > 1_000_000:
        return path
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    for url in (MODEL_URL, MODEL_MIRROR):
        try:
            if not quiet:
                print(f"[模型] 正在下载人脸关键点模型 …\n       {url}")
            urllib.request.urlretrieve(url, path)
            if os.path.getsize(path) > 1_000_000:
                if not quiet:
                    print(f"[模型] 下载完成：{path}")
                return path
        except Exception as e:  # 换下一个源
            if not quiet:
                print(f"[模型] 下载失败（{e}），尝试备用源 …")
    raise RuntimeError(
        "无法自动下载 face_landmarker.task。请手动下载：\n"
        f"  {MODEL_URL}\n并保存到：{path}"
    )


# ----------------------------------------------------------------------
class FaceTracker:
    """封装 MediaPipe，对外只暴露像素坐标与姿态角。"""

    def __init__(self,
                 model_path: Optional[str] = None,
                 min_detection_confidence: float = 0.5,
                 min_tracking_confidence: float = 0.5,
                 max_num_faces: int = 1,
                 video_mode: bool = True):
        self._mode = None
        self._size = None
        self._cam = None
        self._landmarker = None
        self._mesh = None
        self._video_mode = video_mode
        self._last_ts = -1
        self.face_count = 0

        try:
            import mediapipe as mp
            self._mp = mp
        except Exception as e:
            raise RuntimeError("未安装 mediapipe，请执行：pip install mediapipe") from e

        # ---- 优先走 1.x Tasks API ----
        if hasattr(mp, "tasks"):
            try:
                from mediapipe.tasks import python as mp_py
                from mediapipe.tasks.python import vision

                if model_path is None:
                    model_path = os.path.join(
                        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "models", "face_landmarker.task")
                model_path = ensure_model(model_path)

                opts = vision.FaceLandmarkerOptions(
                    base_options=mp_py.BaseOptions(model_asset_path=model_path),
                    running_mode=(vision.RunningMode.VIDEO if video_mode
                                  else vision.RunningMode.IMAGE),
                    num_faces=max_num_faces,
                    min_face_detection_confidence=min_detection_confidence,
                    min_face_presence_confidence=min_detection_confidence,
                    min_tracking_confidence=min_tracking_confidence,
                    output_face_blendshapes=False,
                    output_facial_transformation_matrixes=False,
                )
                self._landmarker = vision.FaceLandmarker.create_from_options(opts)
                self._mode = "tasks"
                return
            except Exception as e:
                print(f"[警告] MediaPipe Tasks API 初始化失败：{e}", file=sys.stderr)

        # ---- 回退老接口 ----
        if hasattr(mp, "solutions"):
            self._mesh = mp.solutions.face_mesh.FaceMesh(
                static_image_mode=not video_mode,
                max_num_faces=max_num_faces,
                refine_landmarks=True,
                min_detection_confidence=min_detection_confidence,
                min_tracking_confidence=min_tracking_confidence,
            )
            self._mode = "solutions"
            return

        raise RuntimeError("当前 mediapipe 版本既没有 tasks 也没有 solutions 接口，"
                           "请安装 mediapipe>=0.10 或 1.x")

    # ------------------------------------------------------------------
    def close(self):
        for obj in (self._landmarker, self._mesh):
            try:
                obj.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _infer_multi(self, rgb, w, h, ts):
        """返回画面里所有可用人脸的关键点列表（多脸场景用）。"""
        result = []
        if self._mode == "tasks":
            mp = self._mp
            img = mp.Image(image_format=mp.ImageFormat.SRGB,
                           data=np.ascontiguousarray(rgb))
            if self._video_mode:
                ts = int(ts or 0)
                if ts <= self._last_ts:
                    ts = self._last_ts + 1
                self._last_ts = ts
                res = self._landmarker.detect_for_video(img, ts)
            else:
                res = self._landmarker.detect(img)
            faces = res.face_landmarks or []
            for lm in faces:
                pts = np.array([[p.x * w, p.y * h] for p in lm], dtype=np.float32)
                if len(pts) >= 400:
                    result.append(pts)
        else:
            rgb.flags.writeable = False
            res = self._mesh.process(rgb)
            faces = res.multi_face_landmarks or []
            for face in faces:
                pts = np.array([[p.x * w, p.y * h] for p in face.landmark],
                               dtype=np.float32)
                if len(pts) >= 400:
                    result.append(pts)
        self.face_count = len(result)
        return result

    def process_multi(self, frame_bgr: np.ndarray,
                      timestamp_ms: Optional[int] = None) -> List[np.ndarray]:
        """检测画面中多张人脸，返回每张脸的 478 关键点。

        与 process() 相互独立，可同时调用；关键点是像素坐标。
        """
        h, w = frame_bgr.shape[:2]
        if self._size != (w, h):
            focal = float(w)
            self._cam = np.array([[focal, 0, w / 2.0],
                                  [0, focal, h / 2.0],
                                  [0, 0, 1]], dtype=np.float64)
            self._size = (w, h)
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        return self._infer_multi(rgb, w, h, timestamp_ms)

    # ------------------------------------------------------------------
    def process(self, frame_bgr: np.ndarray, timestamp_ms: Optional[int] = None
                ) -> Optional[FaceResult]:
        h, w = frame_bgr.shape[:2]
        if self._size != (w, h):
            focal = float(w)
            self._cam = np.array([[focal, 0, w / 2.0],
                                  [0, focal, h / 2.0],
                                  [0, 0, 1]], dtype=np.float64)
            self._size = (w, h)

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        pts = self._infer(rgb, w, h, timestamp_ms)
        if pts is None or len(pts) < 400:
            return None

        x1, y1 = pts.min(axis=0)
        x2, y2 = pts.max(axis=0)
        yaw, pitch, roll = self._head_pose(pts)
        return FaceResult(landmarks=pts, bbox=(float(x1), float(y1), float(x2), float(y2)),
                          yaw=yaw, pitch=pitch, roll=roll,
                          face_count=getattr(self, "face_count", 1))

    # ------------------------------------------------------------------
    def _infer(self, rgb, w, h, ts):
        if self._mode == "tasks":
            mp = self._mp
            img = mp.Image(image_format=mp.ImageFormat.SRGB,
                           data=np.ascontiguousarray(rgb))
            if self._video_mode:
                # MediaPipe 要求时间戳严格递增，这里做一次保护
                ts = int(ts or 0)
                if ts <= self._last_ts:
                    ts = self._last_ts + 1
                self._last_ts = ts
                res = self._landmarker.detect_for_video(img, ts)
            else:
                res = self._landmarker.detect(img)
            self.face_count = len(res.face_landmarks) if res.face_landmarks else 0
            if not res.face_landmarks:
                return None
            lm = res.face_landmarks[0]
            return np.array([[p.x * w, p.y * h] for p in lm], dtype=np.float32)

        rgb.flags.writeable = False
        res = self._mesh.process(rgb)
        self.face_count = len(res.multi_face_landmarks) if res.multi_face_landmarks else 0
        if not res.multi_face_landmarks:
            return None
        lm = res.multi_face_landmarks[0].landmark
        return np.array([[p.x * w, p.y * h] for p in lm], dtype=np.float32)

    # ------------------------------------------------------------------
    def _head_pose(self, pts: np.ndarray):
        img_pts = np.array([pts[i] for i in _PNP_IDX], dtype=np.float64)
        try:
            ok, rvec, _ = cv2.solvePnP(_MODEL_3D, img_pts, self._cam,
                                       np.zeros((4, 1)), flags=cv2.SOLVEPNP_ITERATIVE)
        except Exception:
            return 0.0, 0.0, 0.0
        if not ok:
            return 0.0, 0.0, 0.0
        rmat, _ = cv2.Rodrigues(rvec)
        sy = float(np.sqrt(rmat[0, 0] ** 2 + rmat[1, 0] ** 2))
        pitch = float(np.degrees(np.arctan2(-rmat[2, 0], sy)))
        yaw = float(np.degrees(np.arctan2(rmat[1, 0], rmat[0, 0])))
        roll = float(np.degrees(np.arctan2(rmat[2, 1], rmat[2, 2])))
        return yaw, pitch, roll
