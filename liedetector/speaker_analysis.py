"""说话人分离 + 嘴动检测的统一封装，供流水线调用。

输出：
- 每条字幕/转写句子带上 speaker 标签
- 每个说话人在画面中的位置描述（左/中/右）
- 嘴动活跃事件（谁在说话、持续多久）

边界：只区分相对说话人，不识别真实身份；嘴动是辅助信号不是唇语转文字。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import cv2

from . import diarize, lipmotion
from .face import FaceTracker
from .subtitle import Cue


@dataclass
class SpeakerResult:
    """开发者：Mengxc"""
    turns: list = field(default_factory=list)          # List[diarize.Turn]
    face_talks: list = field(default_factory=list)      # List[lipmotion.FaceTrack] 汇总
    speaker_faces: Dict[str, str] = field(default_factory=dict)
    events: List[dict] = field(default_factory=list)
    enabled: bool = False
    error: str = ""


def analyze(video_path: str, wav_path: str, cues: List[Cue], *,
            do_diarization: bool = True,
            do_lipmotion: bool = True,
            num_speakers: Optional[int] = None,
            hf_token: str = "",
            progress: Optional[Callable[[float, str], None]] = None) -> SpeakerResult:
    """对已有字幕/转写做说话人归属，并分析视频里谁在张嘴。"""
    out = SpeakerResult()
    if not cues:
        return out
    out.enabled = True
    segments = [(c.start, c.end) for c in cues]

    # ---- 说话人分离 ----
    if do_diarization and os.path.isfile(wav_path):
        try:
            if progress:
                progress(0.05, "说话人分离")
            use_pyannote = bool(hf_token and os.getenv("EXAM_USE_PYANNOTE") == "1")
            if use_pyannote:
                out.turns = diarize.pyannote_diarize(wav_path, hf_token, num_speakers)
            else:
                dprogress = (lambda p: progress(0.05 + 0.35 * p, "说话人分离")
                             if progress else None)
                out.turns = diarize.diarize(wav_path, segments,
                                            num_speakers=num_speakers,
                                            progress=dprogress)
        except Exception as e:
            out.error = f"说话人分离失败: {e}"

    # 把 speaker 写回 cues
    if out.turns:
        for cue in cues:
            mid = (cue.start + cue.end) / 2.0
            match = next((t for t in out.turns if t.start <= mid <= t.end), None)
            cue.speaker = match.speaker if match else None

    # ---- 嘴动检测 ----
    if do_lipmotion and os.path.isfile(video_path):
        cap = cv2.VideoCapture(video_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        stride = max(1, int(round(fps / 10.0)))     # 每秒约 10 帧足够
        tracker = lipmotion.LipMotionTracker()
        ft = None
        try:
            with __import__("liedetector.progress", fromlist=["quiet_stderr"]).quiet_stderr(True):
                ft = FaceTracker(max_num_faces=6, video_mode=True)
        except Exception:
            ft = None
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % stride == 0 and ft is not None:
                faces = ft.process_multi(frame, int(idx / fps * 1000))
                if faces:
                    tracker.update(faces, frame.shape[1])
            idx += 1
            if progress and total and idx % (stride * 10) == 0:
                progress(0.4 + 0.6 * idx / total, "嘴部动作分析")
        cap.release()
        if ft is not None:
            try:
                ft.close()
            except Exception:
                pass

        active = tracker.active_speakers(threshold=0.10)
        out.face_talks = active
        # 说话人 -> 画面位置映射
        used = set()
        for t in out.turns:
            sp = t.speaker
            if sp in used:
                continue
            used.add(sp)
            if active:
                k = int(sp.split("_")[-1]) if "_" in sp else 0
                face = active[k % len(active)]
                pos = "左" if face.x_norm < 0.38 else ("右" if face.x_norm > 0.62 else "中")
                out.speaker_faces[sp] = f"画面{pos}侧的人 (ID {face.track_id})"
                if len(active) > 1:
                    out.events.append({
                        "type": "multi_speaker",
                        "speaker": sp,
                        "label": f"{sp} 对应画面{pos}侧的人",
                        "face_id": face.track_id,
                        "talking_ratio": round(face.talking_ratio, 3),
                    })
    if progress:
        progress(1.0, "完成")
    return out
