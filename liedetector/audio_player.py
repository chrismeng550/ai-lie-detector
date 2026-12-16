"""视频回放时的音频播放器（基于 sounddevice，可选依赖）。

从分析产出的 audio.wav（16kHz 单声道）读取音频，重采样到 44.1kHz 立体声，
用回调流播放，支持：从任意时间点开始、暂停、继续、跳转、实时调音量。

sounddevice 不可用或没有输出设备时不会抛异常，只是 available=False，
界面上的音量控件会自动置灰，视频回放不受影响。
"""
from __future__ import annotations

import math
import threading

import numpy as np

from . import audio as _audio

TARGET_SR = 44100


class Player:
    """开发者：Mengxc"""
    def __init__(self):
        self._lock = threading.Lock()
        self._data: np.ndarray | None = None
        self._sr = TARGET_SR
        self._pos = 0          # 已播放到的采样帧
        self._playing = False
        self._volume = 0.8
        self._stream = None
        self._sd = None
        self.available = False
        self.error = ""
        try:
            import sounddevice as sd  # noqa: WPS433
            self._sd = sd
            self.available = True
        except Exception as e:  # noqa: BLE001
            self.error = str(e)

    # ------------------------------------------------------------------
    @property
    def loaded(self) -> bool:
        return self._data is not None and len(self._data) > 0

    @property
    def playing(self) -> bool:
        with self._lock:
            return bool(self._playing)

    @property
    def duration(self) -> float:
        return len(self._data) / float(self._sr) if self.loaded else 0.0

    def position(self) -> float:
        with self._lock:
            return self._pos / float(self._sr) if self.loaded else 0.0

    # ------------------------------------------------------------------
    def load(self, wav_path: str) -> bool:
        """加载 wav（通常是分析目录里的 audio.wav）。失败返回 False。"""
        try:
            samples, sr = _audio.load_wav(wav_path)
            if samples is None or len(samples) == 0:
                return False
            if sr != TARGET_SR:
                try:
                    from scipy.signal import resample_poly
                    g = math.gcd(int(sr), TARGET_SR)
                    samples = resample_poly(samples, TARGET_SR // g,
                                            int(sr) // g).astype("float32")
                except Exception:  # noqa: BLE001
                    # 重采样失败就直接用原采样率
                    pass
                else:
                    sr = TARGET_SR
            data = np.ascontiguousarray(np.clip(samples, -1.0, 1.0), dtype="float32")
            with self._lock:
                self._data = data
                self._sr = int(sr)
                self._pos = 0
                self._playing = False
            return True
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            return False

    def unload(self):
        with self._lock:
            self._playing = False
            self._data = None
            self._pos = 0

    # ------------------------------------------------------------------
    def _ensure_stream(self) -> bool:
        if not self.available or self._sd is None:
            return False
        if self._stream is not None:
            return True
        try:
            self._stream = self._sd.OutputStream(
                samplerate=self._sr, channels=2, dtype="float32",
                callback=self._callback, blocksize=0, latency="low")
            self._stream.start()
            return True
        except Exception as e:  # noqa: BLE001
            self._stream = None
            self.available = False
            self.error = str(e)
            return False

    def _callback(self, outdata, frames, time_info, status):  # noqa: ARG002
        with self._lock:
            data = self._data
            if data is None or not self._playing:
                outdata[:] = 0
                return
            start = self._pos
            n_total = len(data)
            if start >= n_total:
                self._playing = False
                outdata[:] = 0
                return
            end = min(start + frames, n_total)
            n = end - start
            chunk = data[start:end] * self._volume
            outdata[:n, 0] = chunk
            outdata[:n, 1] = chunk
            if n < frames:
                outdata[n:, :] = 0
                self._pos = n_total
                self._playing = False
            else:
                self._pos = end

    # ------------------------------------------------------------------
    def play(self, t: float = 0.0):
        """从时间 t（秒）开始播放；已在播放则直接跳过去。"""
        if not self.loaded:
            return False
        if not self._ensure_stream():
            return False
        dur = self.duration
        t = max(0.0, min(float(t), max(dur - 0.02, 0.0)))
        with self._lock:
            self._pos = int(t * self._sr)
            self._playing = True
        return True

    def pause(self):
        with self._lock:
            self._playing = False

    def stop(self):
        with self._lock:
            self._playing = False
            self._pos = 0

    def seek(self, t: float):
        """仅移动播放位置，不改变播放/暂停状态。"""
        if not self.loaded:
            return
        dur = self.duration
        t = max(0.0, min(float(t), max(dur - 0.02, 0.0)))
        with self._lock:
            self._pos = int(t * self._sr)

    def set_volume(self, v: float):
        self._volume = float(max(0.0, min(1.0, v)))

    @property
    def volume(self) -> float:
        return self._volume

    def close(self):
        with self._lock:
            self._playing = False
        st = self._stream
        self._stream = None
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:  # noqa: BLE001
                pass
