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
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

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
    """开发者：Mengxc"""
    landmarks: np.ndarray          # (N, 2) 像素坐标
    bbox: tuple                    # (x1, y1, x2, y2)
    yaw: float                     # 左右转头，度
    pitch: float                   # 抬头低头，度
    roll: float                    # 歪头，度
    face_count: int = 1            # 画面中「有效」人脸数（已过滤远处海报/照片小脸）
    other_faces: Tuple[tuple, ...] = field(default_factory=tuple)  # 其它有效人脸框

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
    """封装 MediaPipe，对外只暴露像素坐标与姿态角。
    开发者：Mengxc
    """

    def __init__(self,
                 model_path: Optional[str] = None,
                 min_detection_confidence: float = 0.5,
                 min_tracking_confidence: float = 0.5,
                 max_num_faces: int = 1,
                 video_mode: bool = True,
                 min_other_face_ratio: float = 0.12):
        self._mode = None
        self._size = None
        self._cam = None
        self._landmarker = None
        self._mesh = None
        self._video_mode = video_mode
        self._last_ts = -1
        self.face_count = 0
        # 次要人脸过滤：面积至少是主人脸的 12%，且框宽/高不低于画面的 5%/7%，
        # 用来过滤墙上海报、照片、远处路人这类"假多人"。
        self.min_other_face_ratio = float(min_other_face_ratio)
        self._other_boxes: List[tuple] = []
        self._main_matrix = None       # 主脸对应的 4x4 姿态矩阵（tasks 模式）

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
                    output_facial_transformation_matrixes=True,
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
    def close(self, wait: bool = False):
        """释放底层模型。

        MediaPipe 1.x 在 Windows 上 close() 可能阻塞几十秒，默认放到后台线程
        异步释放，调用方（GUI / 接口 / 录像分析）立即返回、不卡界面。
        """
        objs = [self._landmarker, self._mesh]
        self._landmarker = None
        self._mesh = None

        def _do():
            for obj in objs:
                if obj is None:
                    continue
                try:
                    obj.close()
                except Exception:
                    pass

        if wait:
            _do()
        else:
            import threading
            threading.Thread(target=_do, daemon=True,
                             name="mediapipe-close").start()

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
        self._other_boxes = []
        if pts is None or len(pts) < 400:
            return None

        x1, y1 = pts.min(axis=0)
        x2, y2 = pts.max(axis=0)
        main_area = max(float((x2 - x1) * (y2 - y1)), 1.0)

        # 从所有检出人脸里筛出「有效」的次要人脸
        others = []
        for op in getattr(self, "_all_faces", []):
            if op is pts or len(op) < 400:
                continue
            ox1, oy1 = op.min(axis=0)
            ox2, oy2 = op.max(axis=0)
            ow, oh = float(ox2 - ox1), float(oy2 - oy1)
            oarea = ow * oh
            if oarea < main_area * self.min_other_face_ratio:
                continue
            if ow < w * 0.05 or oh < h * 0.07:
                continue
            others.append((float(ox1), float(oy1), float(ox2), float(oy2)))
        self._other_boxes = others
        self.face_count = 1 + len(others)

        yaw, pitch, roll = self._head_pose(pts)
        return FaceResult(landmarks=pts, bbox=(float(x1), float(y1), float(x2), float(y2)),
                          yaw=yaw, pitch=pitch, roll=roll,
                          face_count=self.face_count,
                          other_faces=tuple(others))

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
            faces = []
            mats = []
            raw_mats = res.facial_transformation_matrixes or []
            for i, lm in enumerate(res.face_landmarks or []):
                arr = np.array([[p.x * w, p.y * h] for p in lm], dtype=np.float32)
                if len(arr) >= 400:
                    faces.append(arr)
                    mats.append(raw_mats[i] if i < len(raw_mats) else None)
            self._all_faces = faces
            self.face_count = len(faces)
            if not faces:
                self._main_matrix = None
                return None
            best = max(range(len(faces)), key=lambda i: self._bbox_area(faces[i]))
            self._main_matrix = mats[best]
            return faces[best]

        rgb.flags.writeable = False
        res = self._mesh.process(rgb)
        faces = []
        for face in (res.multi_face_landmarks or []):
            arr = np.array([[p.x * w, p.y * h] for p in face.landmark],
                           dtype=np.float32)
            if len(arr) >= 400:
                faces.append(arr)
        self._all_faces = faces
        self.face_count = len(faces)
        self._main_matrix = None
        if not faces:
            return None
        return max(faces, key=self._bbox_area)

    @staticmethod
    def _bbox_area(pts: np.ndarray) -> float:
        x1, y1 = pts.min(axis=0)
        x2, y2 = pts.max(axis=0)
        return float(max(x2 - x1, 0.0) * max(y2 - y1, 0.0))

    # ------------------------------------------------------------------
    def _head_pose(self, pts: np.ndarray):
        # 优先用 MediaPipe 官方 4x4 姿态矩阵（稳定，不会出现 180° 翻转）
        mat = getattr(self, "_main_matrix", None)
        if mat is not None:
            try:
                R = np.asarray(mat, dtype=np.float64).reshape(4, 4)[:3, :3]
                sy = float(np.sqrt(R[2, 1] ** 2 + R[2, 2] ** 2))
                yaw = float(np.degrees(np.arctan2(-R[2, 0], max(sy, 1e-6))))
                pitch = float(np.degrees(np.arctan2(R[2, 1], R[2, 2])))
                roll = float(np.degrees(np.arctan2(R[1, 0], R[0, 0])))
                return yaw, pitch, roll
            except Exception:
                pass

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
        # solvePnP 对正面人脸偶尔给出 ±180° 的等价表示，归一化到 [-90, 90]
        if yaw > 90.0:
            yaw -= 180.0
        elif yaw < -90.0:
            yaw += 180.0
        return yaw, pitch, roll
