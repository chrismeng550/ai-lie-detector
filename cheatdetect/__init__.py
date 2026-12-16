"""考试异常行为检测模块（实时监控 + 录像分析上报）。

注意：输出为「风险线索」和「预警事件」，不构成作弊结论。
"""
from .core import CheatConfig, Event, FrameState, RiskEngine, annotate, gaze_from_landmarks

__all__ = [
    "CheatConfig", "Event", "FrameState", "RiskEngine",
    "annotate", "gaze_from_landmarks",
]
