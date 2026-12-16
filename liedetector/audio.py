"""音频处理：从视频里抽出音轨、读成 numpy、做基本的重采样与切窗。

优先用 imageio-ffmpeg 自带的 ffmpeg.exe（pip 装完就有，不用另外配环境）。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

import numpy as np


# ----------------------------------------------------------------------
def find_ffmpeg() -> str:
    """按优先级找 ffmpeg：环境变量 > imageio-ffmpeg 内置 > 系统 PATH。"""
    env = os.environ.get("FFMPEG_BINARY")
    if env and os.path.isfile(env):
        return env
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    p = shutil.which("ffmpeg")
    if p:
        return p
    raise RuntimeError("找不到 ffmpeg，请执行：pip install imageio-ffmpeg")


def _run(cmd) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="ignore")


# ----------------------------------------------------------------------
def probe(video_path: str) -> Dict:
    """读取视频基本信息：时长、分辨率、有没有音轨。"""
    ff = find_ffmpeg()
    r = _run([ff, "-hide_banner", "-i", video_path])
    txt = (r.stderr or "") + (r.stdout or "")
    info = {"duration": 0.0, "has_audio": False, "audio_sr": 0,
            "audio_channels": 0, "video_size": None, "fps": None}

    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", txt)
    if m:
        h, mi, s = m.groups()
        info["duration"] = int(h) * 3600 + int(mi) * 60 + float(s)

    m = re.search(r"Stream.*Video:.*?(\d{2,5})x(\d{2,5})", txt)
    if m:
        info["video_size"] = (int(m.group(1)), int(m.group(2)))
    m = re.search(r"Stream.*Video:.*?(\d+(?:\.\d+)?)\s*fps", txt)
    if m:
        info["fps"] = float(m.group(1))

    m = re.search(r"Stream.*Audio:\s*\w+.*?(\d{3,6})\s*Hz.*?(stereo|mono|5\.1)", txt)
    if m:
        info["has_audio"] = True
        info["audio_sr"] = int(m.group(1))
        info["audio_channels"] = 2 if m.group(2) == "stereo" else 1
    elif re.search(r"Stream.*Audio:", txt):
        info["has_audio"] = True
    return info


# ----------------------------------------------------------------------
def extract_wav(video_path: str, wav_path: str, sr: int = 16000,
                duration_hint: float = 0.0,
                progress: Optional[Callable[[float], None]] = None) -> str:
    """抽音轨成 16k 单声道 wav。progress(0~1) 用于进度条。"""
    ff = find_ffmpeg()
    os.makedirs(os.path.dirname(os.path.abspath(wav_path)), exist_ok=True)
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y",
           "-i", video_path, "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "wav", wav_path, "-progress", "pipe:1", "-nostats"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="ignore")
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("out_time_ms=") and progress and duration_hint > 0:
            try:
                us = int(line.split("=", 1)[1])
                progress(min(us / 1e6 / duration_hint, 1.0))
            except ValueError:
                pass
        elif line.startswith("out_time=") and progress and duration_hint > 0:
            m = re.match(r"out_time=(\d+):(\d+):(\d+\.\d+)", line)
            if m:
                h, mi, s = m.groups()
                t = int(h) * 3600 + int(mi) * 60 + float(s)
                progress(min(t / duration_hint, 1.0))
    proc.wait()
    if progress:
        progress(1.0)
    if proc.returncode != 0 or not os.path.isfile(wav_path):
        err = (proc.stderr.read() if proc.stderr else "")[:300]
        raise RuntimeError(f"音轨提取失败：{err}")
    return wav_path


# ----------------------------------------------------------------------
def load_wav(path: str) -> Tuple[np.ndarray, int]:
    """读 wav -> (float32 单声道 [-1,1], sr)。"""
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(n)
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    else:
        raise RuntimeError(f"不支持的采样位宽：{width * 8} bit")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), sr


def duration_of(path: str) -> float:
    s, sr = load_wav(path)
    return len(s) / float(sr)


def save_wav(path: str, samples: np.ndarray, sr: int) -> str:
    """写 16bit 单声道 wav（主要给测试脚本用）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    x = np.clip(samples, -1.0, 1.0)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return path
