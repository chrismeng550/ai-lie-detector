"""主分析流水线：读视频 -> 逐帧提取 -> 融合打分 -> 汇总。"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import cv2
import numpy as np

from .config import Config
from .face import FaceTracker
from .features import compute_landmark_features, forehead_roi, skin_mean_rgb
from .fusion import StressFusion
from .overlay import MESH_SUBSET, Overlay
from .rppg import RPPGEstimator

_FEATURE_KEYS = ["ear", "mar", "brow_raise", "brow_furrow", "mouth_width",
                 "asymmetry", "head_motion", "motion_energy", "blink_rate",
                 "hr", "hrv", "yaw", "pitch", "roll"]


@dataclass
class AnalysisResult:
    """开发者：Mengxc"""
    meta: Dict = field(default_factory=dict)
    series: List[Dict] = field(default_factory=list)
    summary: Dict = field(default_factory=dict)
    baseline: Dict = field(default_factory=dict)
    # capture_mesh=True 时，每帧存一份精简关键点（N,2），用于界面回放叠加
    mesh: List[Optional[np.ndarray]] = field(default_factory=list)


def _segments(series: List[Dict], threshold: float, min_sec: float,
              smooth_sec: float = 1.0) -> List[Dict]:
    """找出持续处于高位的片段。

    先用 1 秒滑动平均压掉抖动，否则分数在阈值附近来回跳会把片段切碎。
    """
    if not series:
        return []
    ts = np.array([r["t"] for r in series], dtype=float)
    sc = np.array([r["score"] for r in series], dtype=float)
    half = smooth_sec / 2.0
    lo = np.searchsorted(ts, ts - half, side="left")
    hi = np.searchsorted(ts, ts + half, side="right")
    smooth = np.array([sc[a:b].mean() if b > a else sc[i]
                       for i, (a, b) in enumerate(zip(lo, hi))])

    out, cur = [], None
    for i, r in enumerate(series):
        if smooth[i] >= threshold:
            if cur is None:
                cur = {"start": r["t"], "end": r["t"], "peak": r["score"]}
            else:
                cur["end"] = r["t"]
                cur["peak"] = max(cur["peak"], r["score"])
        elif cur is not None:
            if cur["end"] - cur["start"] >= min_sec:
                out.append(cur)
            cur = None
    if cur is not None and cur["end"] - cur["start"] >= min_sec:
        out.append(cur)
    return out


def analyze(source, cfg: Config,
            annotate_path: Optional[str] = None,
            stride: int = 1,
            display: bool = False,
            max_frames: Optional[int] = None,
            progress_cb=None,
            capture_mesh: bool = False) -> AnalysisResult:
    """source: 摄像头索引(int) 或 视频文件路径(str)。

    progress_cb(t, duration): 每处理若干帧回调一次，用于外部进度条。
    """
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频源：{source}")

    is_cam = isinstance(source, int)
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    if not np.isfinite(fps) or fps <= 1:
        fps = 30.0
    fps = float(np.clip(fps, 1.0, 120.0))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

    tracker = FaceTracker(min_detection_confidence=cfg.min_detection_confidence,
                          min_tracking_confidence=cfg.min_tracking_confidence,
                          max_num_faces=cfg.max_num_faces,
                          video_mode=True)
    rppg = RPPGEstimator(fs_hint=fps, window_sec=cfg.rppg_window_sec,
                         hr_min=cfg.hr_min, hr_max=cfg.hr_max,
                         min_snr=cfg.rppg_min_snr)
    fusion = StressFusion(cfg, fps_hint=fps)
    overlay = Overlay(cfg.draw_landmarks) if annotate_path or display else None

    writer = None
    if annotate_path:
        os.makedirs(os.path.dirname(os.path.abspath(annotate_path)), exist_ok=True)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(annotate_path, fourcc, fps / stride, (w, h))
        if not writer.isOpened():
            raise RuntimeError("无法创建输出视频，请检查路径或编码器")

    series: List[Dict] = []
    mesh_series: List[Optional[np.ndarray]] = []
    face_hits = 0
    n_processed = 0
    contrib_acc: Dict[str, float] = {}
    n_contrib = 0
    idx = 0
    t_wall = time.time()
    last_hr = None
    last_hrv = None
    prev_pts = None
    last_print = 0.0
    last_rppg_t = -1e9

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % stride != 0:
                idx += 1
                continue
            idx += 1
            n_processed += 1
            if max_frames and n_processed > max_frames:
                break

            t = (n_processed - 1) * (stride / fps) if not is_cam else (time.time() - t_wall)
            if cfg.max_seconds and t > cfg.max_seconds:
                break

            face = tracker.process(frame, int(t * 1000))
            hr_info = None
            if face is not None and face.ok:
                face_hits += 1
                feats = compute_landmark_features(face.landmarks, face.yaw, face.pitch,
                                                  face.roll, prev_pts)
                prev_pts = face.landmarks.copy()
                roi = forehead_roi(face.bbox, frame.shape[1], frame.shape[0],
                                   face.landmarks)
                if roi[2] > roi[0]:
                    r, g, b, skin = skin_mean_rgb(frame, roi)
                    if r > 0:
                        rppg.add(t, (r, g, b))
                hr_info = None
                if t - last_rppg_t >= cfg.rppg_hop_sec:      # 每 0.5s 估一次，省算力
                    hr_info = rppg.estimate()
                    last_rppg_t = t
                if hr_info:
                    last_hr, last_hrv = hr_info["bpm"], hr_info.get("rmssd")
                info = fusion.update(t, feats, hr_info)
                if info["calibrated"] and info["contrib"]:
                    for k, v in info["contrib"].items():
                        contrib_acc[k] = contrib_acc.get(k, 0.0) + v
                    n_contrib += 1
            else:
                prev_pts = None
                info = None          # 这一帧没检测到人脸，只记录时间轴

            rec = {"t": round(t, 3), "face": 1 if (face is not None and face.ok) else 0}
            if info:
                f = info["features"]
                rec.update({
                    "score": round(info["score"], 2),
                    "confidence": round(info["confidence"], 3),
                    "calibrated": int(info["calibrated"]),
                    "hr": last_hr if info["features"].get("hr_valid") else None,
                    "hrv": last_hrv if info["features"].get("hr_valid") else None,
                    "blink_rate": round(float(f.get("blink_rate", np.nan)), 2),
                    "ear": round(float(f.get("ear", np.nan)), 4),
                    "brow_raise": round(float(f.get("brow_raise", np.nan)), 4),
                    "brow_furrow": round(float(f.get("brow_furrow", np.nan)), 4),
                    "mouth_press": round(float(f.get("mouth_press", np.nan)), 4),
                    "asymmetry": round(float(f.get("asymmetry", np.nan)), 4),
                    "head_motion": round(float(f.get("head_motion", np.nan)), 3),
                    "motion_energy": round(float(f.get("motion_energy", np.nan)), 5),
                })
                if "mar" in feats:
                    rec["mar"] = round(float(feats["mar"]), 4)
            series.append(rec)
            if capture_mesh:
                mesh_series.append(
                    face.landmarks[MESH_SUBSET].copy()
                    if (face is not None and face.ok) else None)

            if overlay is not None:
                vis = overlay.render(frame, face, info or {"score": 0}, cfg)
                if writer is not None:
                    writer.write(vis)
                if display:
                    cv2.imshow("AI Stress Monitor", vis)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break

            if progress_cb is not None and (n_processed % 5 == 0 or n_processed == 1):
                try:
                    progress_cb(t, total / fps if total else 0.0)
                except Exception:
                    pass

            if cfg.verbose and time.time() - last_print > 1.0:
                last_print = time.time()
                sc = rec.get("score", 0)
                pct = f"{n_processed / total * 100:5.1f}%" if total else ""
                print(f"\r  分析中 {pct}  t={t:6.1f}s  压力={sc:5.1f}  "
                      f"人脸={'√' if rec['face'] else '×'}", end="", flush=True)
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        if display:
            cv2.destroyAllWindows()
        tracker.close()
    if cfg.verbose:
        print()

    # ---------------- 汇总 ----------------
    valid = [r for r in series if r.get("score") is not None and r["face"]]
    post = [r for r in valid if r.get("calibrated")]
    scores = np.array([r["score"] for r in (post or valid)], dtype=float) if (post or valid) else np.array([])

    summary = {
        "duration_sec": round(series[-1]["t"], 2) if series else 0.0,
        "frames_analyzed": len(series),
        "face_detect_rate": round(face_hits / max(n_processed, 1), 3),
        "score_mean": round(float(scores.mean()), 1) if scores.size else None,
        "score_median": round(float(np.median(scores)), 1) if scores.size else None,
        "score_p95": round(float(np.percentile(scores, 95)), 1) if scores.size else None,
        "score_max": round(float(scores.max()), 1) if scores.size else None,
        "score_max_time": (round(float(max(valid, key=lambda r: r["score"])["t"]), 2)
                           if valid else None),
        "hr_mean": round(float(np.nanmean([r["hr"] for r in valid if r.get("hr")])), 1)
        if any(r.get("hr") for r in valid) else None,
        "hrv_mean": round(float(np.nanmean([r["hrv"] for r in valid if r.get("hrv")])), 1)
        if any(r.get("hrv") for r in valid) else None,
        "blink_rate_mean": round(float(np.nanmean([r["blink_rate"] for r in valid])), 1)
        if valid else None,
        "segments": _segments([r for r in series if r["face"]],
                              cfg.score_threshold, cfg.segment_min_sec),
        "top_factors": (sorted(((k, v / n_contrib) for k, v in contrib_acc.items()),
                               key=lambda kv: -kv[1])[:5]
                        if n_contrib else sorted(fusion.contrib.items(),
                                                 key=lambda kv: -kv[1])[:5]),
        "weights": cfg.weights,
    }
    meta = {
        "source": str(source),
        "is_camera": is_cam,
        "fps": round(fps, 2),
        "resolution": [w, h],
        "calib_seconds": cfg.calib_seconds,
        "analyzed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "annotated_video": os.path.abspath(annotate_path) if annotate_path else None,
    }
    return AnalysisResult(meta=meta, series=series, summary=summary,
                          baseline={k: {"median": round(v[0], 4), "sigma": round(v[1], 4)}
                                    for k, v in fusion.baseline.items()},
                          mesh=mesh_series)
