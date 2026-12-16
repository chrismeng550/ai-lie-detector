"""录像文件分析：逐帧跑风险引擎，输出事件、总分和报告。"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional

import cv2
import numpy as np

from .core import CheatConfig, FrameState, RiskEngine, annotate
from .uploader import UploadConfig, Uploader

try:
    from liedetector.face import FaceTracker
    from liedetector.progress import quiet_stderr
except ImportError:
    from ..liedetector.face import FaceTracker
    from ..liedetector.progress import quiet_stderr


def level_of(v: float) -> str:
    if v < 35:
        return "低"
    if v < 55:
        return "中低"
    if v < 70:
        return "中高"
    return "高"


def analyze_video(video: str, *,
                  cfg: Optional[CheatConfig] = None,
                  out_dir: Optional[str] = None,
                  progress_cb: Optional[Callable[[float, str], None]] = None,
                  annotate_video: bool = False,
                  upload_cfg: Optional[UploadConfig] = None,
                  do_upload: bool = False) -> Dict:
    cfg = cfg or CheatConfig()
    video = os.path.abspath(video)
    if not os.path.isfile(video):
        raise FileNotFoundError(video)
    out_dir = os.path.abspath(out_dir or os.path.join(
        "output", "cheat_" + time.strftime("%Y%m%d_%H%M%S")))
    os.makedirs(out_dir, exist_ok=True)
    snap_dir = os.path.join(out_dir, "snapshots")
    os.makedirs(snap_dir, exist_ok=True)

    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    if fps <= 1 or fps != fps:
        fps = 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = total / fps if total else 0.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480)

    step = max(1, int(round(fps / max(cfg.target_fps, 1))))
    tracker = FaceTracker(max_num_faces=4, video_mode=True)
    engine = RiskEngine(cfg)
    states: List[FrameState] = []

    ann_path = os.path.join(out_dir, "annotated.mp4")
    writer = None
    if annotate_video:
        writer = cv2.VideoWriter(ann_path,
                                 cv2.VideoWriter_fourcc(*"mp4v"),
                                 float(min(fps, cfg.target_fps)), (w, h))

    n = 0
    try:
        with quiet_stderr(True):
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if n % step:
                    n += 1
                    continue
                t = n / fps
                face = tracker.process(frame, int(t * 1000))
                st, events = engine.update(t, face, frame)
                states.append(st)
                if events:
                    for ev in events:
                        if ev.severity >= 2:
                            name = f"{ev.t:06.1f}_{ev.code}.jpg".replace(".", "_", 1)
                            snap = os.path.join(snap_dir, name)
                            cv2.imwrite(snap, frame)
                            ev.snapshot = snap
                if writer is not None:
                    writer.write(annotate(frame, st))
                if progress_cb and (n % (step * 10) == 0):
                    progress_cb(min(1.0, t / max(duration, 1e-6)),
                                f"已分析 {t:.1f}s / {duration:.1f}s")
                n += 1
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        tracker.close()

    if not states:
        raise RuntimeError("视频中没有可分析的帧")

    risks = np.array([s.risk for s in states], dtype=float)
    mean = float(np.mean(risks))
    p90 = float(np.percentile(risks, 90))
    overall = 0.5 * mean + 0.5 * p90
    events = sorted(engine.events, key=lambda e: e.score, reverse=True)
    counts: Dict[str, int] = {}
    for ev in engine.events:
        counts[ev.code] = counts.get(ev.code, 0) + 1

    result = {
        "file": os.path.basename(video),
        "path": video,
        "duration": duration,
        "fps": fps,
        "resolution": f"{w}x{h}",
        "analyzed_frames": len(states),
        "overall": overall,
        "level": level_of(overall),
        "mean": mean,
        "p90": p90,
        "events": events,
        "event_counts": counts,
        "states": states,
        "out_dir": out_dir,
        "annotated": ann_path if annotate_video else "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "disclaimer": "本结果仅为异常行为风险线索，不构成作弊结论，必须由人工复核。",
    }

    from .report import export
    files = export(result, out_dir)
    result["files"] = files

    if do_upload:
        up = Uploader(upload_cfg or UploadConfig())
        summary = {
            "file": os.path.basename(video),
            "overall": round(overall, 1),
            "level": level_of(overall),
            "events": [e.as_dict() for e in events[:20]],
            "report": files.get("html"),
        }
        result["upload_video"] = up.upload_video(video, summary)
        result["upload_alert"] = up.send_alert(summary)
        if events:
            result["upload_alert"]["event_count"] = len(events)

    if progress_cb:
        progress_cb(1.0, "分析完成")
    return result
