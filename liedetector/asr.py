"""语音转文字（可选）。

用 faster-whisper；没装也不影响主流程——语音韵律照样能分析，
只是少了"说了什么"这一路信息。
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from .subtitle import Cue

_AVAILABLE: Optional[bool] = None
_ERR = ""
_MODEL_CACHE = {}


def available() -> bool:
    global _AVAILABLE, _ERR
    if _AVAILABLE is None:
        try:
            import faster_whisper  # noqa: F401
            _AVAILABLE = True
        except Exception as e:
            _AVAILABLE = False
            _ERR = str(e)
    return bool(_AVAILABLE)


def hint() -> str:
    if available():
        return "faster-whisper 已就绪"
    return ("未安装 faster-whisper，语音无法转文字。"
            "安装：pip install faster-whisper（首次会下载模型）")


def transcribe(wav_path: str, model_size: str = "small", language: str = "zh",
               model_dir: str = "models/whisper",
               word_timestamps: bool = False,
               progress: Optional[Callable[[float], None]] = None) -> List[Cue]:
    if not available():
        raise RuntimeError(hint())

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    # 模型已经下载过就直接走离线模式，免得每次启动都去联网校验
    import glob
    if glob.glob(os.path.join(model_dir, f"models--*--faster-whisper-{model_size}")):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from faster_whisper import WhisperModel

    # 自己解码 wav 再喂 numpy，绕开 PyAV 版本兼容问题
    from .audio import load_wav
    samples, sr = load_wav(wav_path)
    if sr != 16000:
        try:
            from scipy.signal import resample_poly
            import numpy as np
            g = np.gcd(int(sr), 16000)
            samples = resample_poly(samples, 16000 // g, int(sr) // g).astype("float32")
            sr = 16000
        except Exception:
            pass

    key = (model_size, model_dir)
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = WhisperModel(model_size, device="cpu", compute_type="int8",
                                         download_root=model_dir)
    model = _MODEL_CACHE[key]

    segments, info = model.transcribe(
        samples, language=language, beam_size=1, vad_filter=True,
        word_timestamps=word_timestamps,
        # Whisper 中文默认容易输出繁体，用提示词把它拉回简体
        initial_prompt="以下是普通话的句子，请使用简体中文。",
        vad_parameters={"min_silence_duration_ms": 300},
    )
    total = float(getattr(info, "duration", 0.0) or len(samples) / 16000.0)
    cues: List[Cue] = []
    for seg in segments:
        cue = Cue(float(seg.start), float(seg.end), str(seg.text).strip())
        if word_timestamps and getattr(seg, "words", None):
            cue.words = [{"word": str(w.word), "start": float(w.start),
                          "end": float(w.end),
                          "probability": float(getattr(w, "probability", 0.0))}
                         for w in seg.words]
        cues.append(cue)
        if progress and total > 0:
            progress(min(float(seg.end) / total, 1.0))
    if progress:
        progress(1.0)
    return [c for c in cues if c.text]
