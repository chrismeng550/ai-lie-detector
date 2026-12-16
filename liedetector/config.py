"""全局参数配置。

所有可调参数集中在这里，方便不改代码就调阈值。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict


@dataclass
class Config:
    """开发者：Mengxc"""
    # ---------- 采集 / 输入 ----------
    target_fps: int = 30              # 分析帧率上限（超过则跳帧）
    calib_seconds: float = 12.0       # 基线校准时长（这段时间的均值当作"此人放松状态"）
    min_calib_seconds: float = 5.0    # 校准最少需要多少秒，不足则用通用先验
    max_seconds: float = 0.0          # 0 = 不限制（只对文件有意义）

    # ---------- 人脸检测 ----------
    min_detection_confidence: float = 0.5
    min_tracking_confidence: float = 0.5
    max_num_faces: int = 1            # 只分析画面里最大的/第一张脸

    # ---------- 眨眼 ----------
    blink_ear_ratio: float = 0.72     # EAR < 基线 * 该系数 判为闭眼
    blink_min_frames: int = 1         # 至少连续几帧才算一次眨眼

    # ---------- rPPG 生理信号 ----------
    rppg_window_sec: float = 8.0      # 滑动窗口长度（太短频率分辨率不够）
    rppg_hop_sec: float = 0.5         # 多久更新一次心率
    hr_min: float = 42.0              # 带通下限 (bpm)
    hr_max: float = 210.0             # 带通上限 (bpm)
    rppg_min_snr: float = 2.0         # SNR 低于该值认为本次心率不可信

    # ---------- 融合 ----------
    z_clip: float = 4.0               # z-score 截断，防止个别野点主导
    ema_alpha: float = 0.12           # 压力指数平滑系数（越小越平滑）
    score_threshold: float = 55.0     # 高于该值算"压力偏高"片段
    segment_min_sec: float = 1.5      # 片段最短时长

    # 特征权重（总和会被自动归一化）
    weights: Dict[str, float] = field(default_factory=lambda: {
        "hr": 0.22,          # 心率升高
        "hrv": 0.12,         # 心率变异性下降（RMSSD 变小）
        "blink_rate": 0.10,  # 眨眼频率异常（变多或变少）
        "ear": 0.10,         # 眼睑开合度（睁大 / 眯眼）
        "brow_raise": 0.10,  # 眉毛上扬
        "brow_furrow": 0.08, # 皱眉（眉间收紧）
        "mouth_press": 0.08, # 嘴唇压紧 / 抿嘴
        "asymmetry": 0.08,   # 面部不对称（真假笑的经典指标）
        "head_motion": 0.07, # 头部姿态抖动
        "motion_energy": 0.05,  # 面部微动能量
    })

    # ---------- 输出 ----------
    save_annotated_video: bool = True
    draw_landmarks: bool = True
    verbose: bool = True


DISCLAIMER = (
    "本程序测量的是「可见的压力/唤醒水平」，不是「说谎」本身。"
    "科学研究（美国心理学会、NCI 元分析等）一致认为：单靠面部视频无法可靠判断说谎，"
    "准确率通常只比抛硬币略好。任何声称能通过摄像头测谎的产品都不可信。"
    "本工具只能作为生理信号可视化的教学/科研演示，不得用于人事、司法、医疗等任何真实决策。"
)
