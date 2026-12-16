"""录像文件分析：逐帧跑风险引擎，输出事件、总分和报告。"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional

import cv2
import numpy as np

from . import audio_check as _audio_check
from . import identity as _identity
from .core import CheatConfig, Event, FrameState, RiskEngine, annotate, condition_label
from .uploader import UploadConfig, Uploader

try:
    from liedetector.face import FaceTracker
    from liedetector.progress import quiet_stderr
except ImportError:
    from ..liedetector.face import FaceTracker
    from ..liedetector.progress import quiet_stderr


def load_reference_descriptor(path: str):
    """从基准照（图片）或已保存的 .npy 特征加载考前人脸特征。"""
    import numpy as _np
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"基准照不存在：{path}")
    if path.lower().endswith(".npy"):
        return _np.load(path)
    img = cv2.imread(path)
    if img is None:
        raise RuntimeError(f"读不出基准照：{path}")
    with quiet_stderr(True):
        tracker = FaceTracker(max_num_faces=2, video_mode=False)
        try:
            face = tracker.process(img)
        finally:
            tracker.close()
    if face is None or not face.ok:
        raise RuntimeError("基准照中未检测到人脸，请换一张正脸清晰照片")
    desc = _identity.descriptor(img, face.landmarks)
    if desc is None:
        raise RuntimeError("无法从基准照提取人脸特征")
    return desc


def save_reference_descriptor(desc, path: str) -> str:
    import numpy as _np
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _np.save(path, _np.asarray(desc, dtype=_np.float32))
    return path


def build_incidents(events: List[Event], gap: float = 8.0) -> List[Dict]:
    """把时间上相邻的事件合并成「异常片段」（证据链），按时间顺序。"""
    evs = sorted([e for e in events if e.code != "audio_voice"],
                 key=lambda e: e.t)
    incidents: List[Dict] = []
    cur: Optional[Dict] = None
    for ev in evs:
        if cur is None or ev.t - cur["end"] > gap:
            cur = {
                "start": float(ev.t), "end": float(ev.t),
                "codes": [ev.code], "labels": [ev.label],
                "peak_score": float(ev.score),
                "max_severity": int(ev.severity),
                "event_count": 1,
                "snapshots": [ev.snapshot] if ev.snapshot else [],
            }
            incidents.append(cur)
        else:
            cur["end"] = float(ev.t)
            if ev.code not in cur["codes"]:
                cur["codes"].append(ev.code)
            if ev.label not in cur["labels"]:
                cur["labels"].append(ev.label)
            cur["peak_score"] = max(cur["peak_score"], float(ev.score))
            cur["max_severity"] = max(cur["max_severity"], int(ev.severity))
            cur["event_count"] += 1
            if ev.snapshot and ev.snapshot not in cur["snapshots"]:
                cur["snapshots"].append(ev.snapshot)
    for it in incidents:
        it["start"] = round(it["start"], 1)
        it["end"] = round(it["end"], 1)
        it["peak_score"] = round(it["peak_score"], 1)
        it["snapshots"] = it["snapshots"][:6]
    return incidents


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
                  do_upload: bool = False,
                  reference_face: Optional[str] = None,
                  audio_check: bool = True) -> Dict:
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
    ref_desc = None
    if reference_face:
        ref_desc = load_reference_descriptor(reference_face)
    tracker = FaceTracker(max_num_faces=4, video_mode=True)
    engine = RiskEngine(cfg, reference=ref_desc)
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

    # ---------- 音轨异常（人声 / 环境交谈） ----------
    aud = {"has_audio": False, "speech_ratio": 0.0, "speech_seconds": 0.0,
           "longest_speech": 0.0, "segments": [], "events": []}
    if audio_check:
        if progress_cb:
            progress_cb(0.98, "检查音轨异常（人声 / 环境音）")
        aud = _audio_check.analyze_audio(video, out_dir)

    audio_events: List[Event] = list(aud.get("events") or [])
    all_events: List[Event] = list(engine.events) + audio_events
    events = sorted(all_events, key=lambda e: e.score, reverse=True)
    counts: Dict[str, int] = {}
    for ev in all_events:
        counts[ev.code] = counts.get(ev.code, 0) + 1

    # ---------- 综合分：过程风险 + 最严重事件，避免「有严重事件但总分很低」 ----------
    risk_stat = 0.5 * mean + 0.5 * p90
    max_event = max((float(e.score) for e in all_events), default=0.0)
    overall = float(min(100.0, max(risk_stat, max_event)))

    # ---------- 证据链：相邻事件合并为异常片段 ----------
    incidents = build_incidents(all_events)

    # ---------- 身份核验 / 校准摘要 ----------
    sims = [s.identity_sim for s in states if s.identity_sim is not None and s.identity_sim >= 0]
    identity_info = {
        "enabled": ref_desc is not None,
        "threshold": cfg.identity_threshold,
        "mean_similarity": round(float(np.mean(sims)), 3) if sims else None,
        "min_similarity": round(float(np.min(sims)), 3) if sims else None,
    }
    calibration = {
        "baseline_sec": cfg.baseline_sec,
        "calibrated": bool(states[-1].calibrated) if states else False,
        "baseline": {k: round(float(v), 3) for k, v in engine.base.items()},
    }
    audio_summary = {
        "has_audio": bool(aud.get("has_audio")),
        "speech_ratio": aud.get("speech_ratio", 0.0),
        "speech_seconds": aud.get("speech_seconds", 0.0),
        "longest_speech": aud.get("longest_speech", 0.0),
        "events": [e.as_dict() for e in audio_events],
    }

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
        "incidents": incidents,
        "audio": audio_summary,
        "identity": identity_info,
        "calibration": calibration,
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
            "incidents": incidents[:10],
            "audio": audio_summary,
            "identity": identity_info,
            "report": files.get("html"),
        }
        result["upload_video"] = up.upload_video(video, summary)
        result["upload_alert"] = up.send_alert(summary)
        if events:
            result["upload_alert"]["event_count"] = len(events)

    if progress_cb:
        progress_cb(1.0, "分析完成")
    return result
