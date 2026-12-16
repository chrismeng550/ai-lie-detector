"""多模态陈述分析的统一流水线（CLI 和 GUI 共用）。

run_statement() 把"读视频 -> 抽音轨 -> 画面 -> 语音 -> 文字 -> 融合 -> 报告"
串起来，进度通过回调 cb(key, event, data) 抛给调用方：

    event: "start" | "update" | "done" | "skip" | "fail"
    data : None / str / dict(pct=..., detail=...)
"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional

from . import (asr, audio, multimodal, speaker_analysis, statement_report,
               subtitle, textfeat)
from .analyzer import analyze
from .config import Config
from .progress import quiet_stderr
from .prosody import analyze as prosody_analyze

STAGES = [
    ("probe", "读取视频"),
    ("audio", "抽取音轨"),
    ("visual", "画面分析"),
    ("prosody", "语音韵律"),
    ("text", "语音/字幕"),
    ("speaker", "说话人/嘴动"),
    ("feat", "文本特征"),
    ("fuse", "融合判定"),
    ("report", "生成报告"),
]

_Cb = Optional[Callable[[str, str, object], None]]


def _emit(cb: _Cb, key: str, event: str, data=None):
    if cb is not None:
        try:
            cb(key, event, data)
        except Exception:
            pass


def run_statement(video: str, *,
                  subtitle_path: Optional[str] = None,
                  use_asr: Optional[bool] = None,
                  asr_model: str = "small",
                  window: float = 2.0,
                  calib: float = 8.0,
                  out_dir: Optional[str] = None,
                  annotate: bool = False,
                  capture_mesh: bool = False,
                  diarize: bool = False,
                  lipmotion: bool = False,
                  num_speakers: Optional[int] = None,
                  hf_token: str = "",
                  cb: _Cb = None,
                  quiet: bool = True) -> Dict:
    video = os.path.abspath(video)
    if not os.path.isfile(video):
        raise FileNotFoundError(video)

    out_dir = out_dir or os.path.join("output", "stmt_" + time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    wav_path = os.path.join(out_dir, "audio.wav")

    # 没指定字幕就自动找同名的 .srt / .vtt
    if not subtitle_path:
        stem = os.path.splitext(video)[0]
        for ext in (".srt", ".vtt"):
            if os.path.isfile(stem + ext):
                subtitle_path = stem + ext
                break

    # ---------------- ① 读取视频 ----------------
    _emit(cb, "probe", "start", "解析容器信息")
    info = audio.probe(video)
    duration = float(info["duration"] or 0.0)
    if duration <= 0:
        raise RuntimeError("读不出视频时长")
    size_txt = (f"{info['video_size'][0]}×{info['video_size'][1]}"
                if info["video_size"] else "—")
    probe_summary = f"{duration:.1f}s · {size_txt}"
    if info["has_audio"]:
        probe_summary += " · 有音轨"
    _emit(cb, "probe", "done", probe_summary)

    # 短片段自动缩短校准期
    calib_eff = float(min(calib, max(duration * 0.25, 1.5)))
    cfg = Config(calib_seconds=calib_eff, verbose=False)

    # ---------------- ② 抽取音轨 ----------------
    has_audio = False
    samples, sr = None, 16000
    if info["has_audio"]:
        _emit(cb, "audio", "start", "ffmpeg 解码中")
        try:
            audio.extract_wav(
                video, wav_path, 16000, duration_hint=duration,
                progress=lambda p: _emit(cb, "audio", "update",
                                         {"pct": p, "detail": "ffmpeg 解码中"}))
            samples, sr = audio.load_wav(wav_path)
            has_audio = len(samples) > sr * 0.3
            _emit(cb, "audio", "done", f"16kHz 单声道 · {len(samples) / sr:.1f}s")
        except Exception as e:
            _emit(cb, "audio", "fail", str(e)[:60])
            has_audio = False
    else:
        _emit(cb, "audio", "skip", "视频没有音轨")

    # ---------------- ③ 画面分析 ----------------
    annotate_path = os.path.join(out_dir, "annotated.mp4") if annotate else None
    _emit(cb, "visual", "start", "初始化人脸模型")

    def vcb(t, total):
        _emit(cb, "visual", "update",
              {"pct": min(t / max(total or duration, 1e-3), 1.0),
               "detail": f"已处理 {t:.1f}s / {total or duration:.1f}s"})

    with quiet_stderr(quiet):
        vres = analyze(video, cfg, annotate_path=annotate_path,
                       progress_cb=vcb, capture_mesh=capture_mesh)
    vs = vres.summary
    _emit(cb, "visual", "done",
          f"人脸检出 {vs['face_detect_rate'] * 100:.0f}% · 压力均值 "
          f"{vs['score_mean'] if vs['score_mean'] is not None else '—'}")

    # ---------------- ④ 语音韵律 ----------------
    pros = None
    if has_audio:
        _emit(cb, "prosody", "start", "逐帧提取基频")
        try:
            pros = prosody_analyze(
                samples, sr,
                progress=lambda p: _emit(cb, "prosody", "update",
                                         {"pct": p, "detail": "逐帧提取基频"}))
            f = pros.features
            _emit(cb, "prosody", "done",
                  f"F0 {f.get('f0_mean', 0):.0f}Hz · 停顿 {f.get('pause_ratio', 0) * 100:.0f}%"
                  f" · 语速 {f.get('speech_rate', 0):.1f}/s")
        except Exception as e:
            _emit(cb, "prosody", "fail", str(e)[:60])
    else:
        _emit(cb, "prosody", "skip", "无音轨")

    # ---------------- ⑤ 语音转文字 / 字幕 ----------------
    cues: List = []
    src_label = "无"
    if subtitle_path:
        _emit(cb, "text", "start", "解析字幕")
        try:
            cues = subtitle.load(subtitle_path, duration)
            src_label = f"字幕文件 {os.path.basename(subtitle_path)}"
            _emit(cb, "text", "done", f"{len(cues)} 条字幕")
        except Exception as e:
            _emit(cb, "text", "fail", str(e)[:60])
    elif use_asr is False:
        _emit(cb, "text", "skip", "已禁用语音识别")
    elif has_audio:
        if not asr.available():
            _emit(cb, "text", "skip", "未安装 faster-whisper")
        else:
            _emit(cb, "text", "start", f"加载 Whisper-{asr_model}")
            try:
                cues = asr.transcribe(
                    wav_path, model_size=asr_model,
                    progress=lambda p: _emit(cb, "text", "update",
                                             {"pct": p,
                                              "detail": f"Whisper-{asr_model} 转写中"}))
                src_label = f"语音识别 Whisper-{asr_model}"
                _emit(cb, "text", "done",
                      f"{len(cues)} 句 · {sum(len(c.text) for c in cues)} 字")
            except Exception as e:
                _emit(cb, "text", "fail", str(e)[:60])
    else:
        _emit(cb, "text", "skip", "无音轨")

    # ---------------- ⑤b 说话人分离 + 嘴动检测（可选） ----------------
    speaker_res = None
    if cues and (diarize or lipmotion):
        _emit(cb, "speaker", "start", "说话人 / 嘴动分析")
        try:
            def sprog(p, detail):
                _emit(cb, "speaker", "update",
                      {"pct": float(p), "detail": detail})
            speaker_res = speaker_analysis.analyze(
                video, wav_path, cues,
                do_diarization=diarize, do_lipmotion=lipmotion,
                num_speakers=num_speakers, hf_token=hf_token,
                progress=sprog)
            _emit(cb, "speaker", "done",
                  f"{len(set(c.speaker for c in cues if c.speaker))} 位说话人"
                  f" · {len(speaker_res.face_talks)} 张脸有嘴动")
        except Exception as e:
            _emit(cb, "speaker", "fail", str(e)[:60])

    # ---------------- ⑥ 文本特征 ----------------
    if cues:
        _emit(cb, "feat", "start", "统计语言特征")
        all_text = " ".join(c.text for c in cues)
        ts = textfeat.score(textfeat.analyze_text(all_text))
        _emit(cb, "feat", "done", f"{len(all_text)} 字 · 文本可疑 {ts.score:.0f}")
    else:
        _emit(cb, "feat", "skip", "无文本")

    # ---------------- ⑦ 融合 ----------------
    _emit(cb, "fuse", "start", "三路信号加权")
    cue_meta = [{"start": c.start, "end": c.end, "text": c.text,
                 "speaker": getattr(c, "speaker", None)} for c in cues]
    speaker_events = []
    if speaker_res is not None:
        speaker_events = speaker_res.events
    res = multimodal.fuse(
        visual_series=vres.series, prosody=pros, cues=cues, duration=duration,
        window=window, calib=calib_eff, visual_summary=vres.summary,
        meta={"file": os.path.basename(video), "duration": duration,
              "resolution": size_txt, "fps": info["fps"] or 30,
              "window": window, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
              "cues": cue_meta, "speaker_events": speaker_events,
              "speaker_faces": speaker_res.speaker_faces if speaker_res else {}})
    _emit(cb, "fuse", "done", f"可疑度 {res.overall:.0f} · {res.level}")

    # ---------------- ⑧ 报告 ----------------
    _emit(cb, "report", "start", "生成 HTML 与图表")
    files = statement_report.export(res, out_dir, steps=None,
                                    subtitle_source=src_label)
    _emit(cb, "report", "done", os.path.basename(files["html"]))

    return {
        "res": res, "vres": vres, "files": files, "src_label": src_label,
        "info": info, "duration": duration, "calib": calib_eff,
        "out_dir": out_dir, "cues": cues, "has_audio": has_audio,
        "annotate": annotate_path, "speaker": speaker_res,
    }
