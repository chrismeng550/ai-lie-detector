"""视频叠加层：把分析结果画到画面上。

OpenCV 的 putText 不支持中文，所以文字用 PIL 渲染，
形状（框、关键点、进度条）仍用 OpenCV。
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
    _PIL_OK = True
except Exception:
    _PIL_OK = False

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

# 面部轮廓（画出来好看一点）
_FACE_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365,
              379, 378, 400, 377, 152, 148, 176, 149, 150, 136, 172, 58, 132, 93,
              234, 127, 162, 21, 54, 103, 67, 109]
_LEFT_EYE = [33, 160, 158, 133, 153, 144]
_RIGHT_EYE = [362, 385, 387, 263, 373, 380]
_LIPS = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 308, 324, 318, 402,
         317, 14, 87, 178, 88, 95]
_L_BROW = [70, 63, 105, 66, 107, 55, 65, 52, 53, 46]
_R_BROW = [300, 293, 334, 296, 336, 285, 295, 282, 283, 276]

# 预览播放时只回放这些点，足够画出"骨架感"又省内存
MESH_SUBSET = sorted(set(_FACE_OVAL + _LEFT_EYE + _RIGHT_EYE + _LIPS + _L_BROW + _R_BROW))
MESH_GROUPS = [_FACE_OVAL, _LEFT_EYE, _RIGHT_EYE, _LIPS, _L_BROW, _R_BROW]
# 每组在 MESH_SUBSET 里的下标（回放时按组连线）
MESH_GROUP_POS = [[MESH_SUBSET.index(i) for i in g if i in MESH_SUBSET] for g in MESH_GROUPS]


def _font(size: int):
    if not _PIL_OK:
        return None
    for p in _FONT_CANDIDATES:
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def score_color(score: float) -> Tuple[int, int, int]:
    """低=绿，中=黄，高=红（BGR）。"""
    if score < 35:
        return (110, 200, 90)
    if score < 60:
        return (60, 200, 240)
    return (70, 70, 235)


class Overlay:
    """开发者：Mengxc"""
    def __init__(self, draw_landmarks: bool = True):
        self.draw_landmarks = draw_landmarks
        self._fonts: Dict[int, object] = {}

    def _get_font(self, size):
        if size not in self._fonts:
            self._fonts[size] = _font(size)
        return self._fonts[size]

    # ------------------------------------------------------------------
    def render(self, frame: np.ndarray, face, info: Dict, cfg) -> np.ndarray:
        img = frame.copy()
        h, w = img.shape[:2]

        if face is not None and face.ok:
            x1, y1, x2, y2 = [int(v) for v in face.bbox]
            col = score_color(info.get("score", 0))
            cv2.rectangle(img, (x1, y1), (x2, y2), col, 2)
            if self.draw_landmarks:
                self._draw_mesh(img, face.landmarks)
            # 额头 rPPG 采样区
            from .features import forehead_roi
            roi = forehead_roi(face.bbox, w, h, face.landmarks)
            if roi[2] > roi[0]:
                cv2.rectangle(img, (roi[0], roi[1]), (roi[2], roi[3]), (255, 200, 0), 1)

        texts: List[Tuple[str, Tuple[int, int], int, Tuple[int, int, int]]] = []
        self._panel(img, info, texts, w, h, cfg)
        return self._draw_texts(img, texts)

    # ------------------------------------------------------------------
    def _draw_mesh(self, img, pts):
        for idx in (_FACE_OVAL, _LEFT_EYE, _RIGHT_EYE, _LIPS):
            for a, b in zip(idx[:-1], idx[1:]):
                if a < len(pts) and b < len(pts):
                    cv2.line(img, tuple(pts[a].astype(int)), tuple(pts[b].astype(int)),
                             (120, 230, 120), 1, cv2.LINE_AA)

    # ------------------------------------------------------------------
    def _panel(self, img, info: Dict, texts, w: int, h: int, cfg):
        score = float(info.get("score", 0.0))
        conf = float(info.get("confidence", 0.0))
        pw, ph = 268, 248
        x0, y0 = 14, 14
        roi = img[y0:y0 + ph, x0:x0 + pw]
        if roi.size:
            roi[:] = (roi * 0.25 + np.array([20, 20, 24]) * 0.75).astype(np.uint8)

        col = score_color(score)
        texts.append(("压力指数", (x0 + 16, y0 + 10), 16, (210, 210, 210)))
        texts.append((f"{score:.0f}", (x0 + 16, y0 + 34), 44, col))
        texts.append(("/100", (x0 + 16 + (58 if score < 100 else 84), y0 + 62), 16, (180, 180, 180)))

        # 分数条
        bx, by, bw, bh = x0 + 150, y0 + 42, 100, 10
        cv2.rectangle(img, (bx, by), (bx + bw, by + bh), (70, 70, 70), -1)
        cv2.rectangle(img, (bx, by), (bx + int(bw * min(score / 100, 1)), by + bh), col, -1)

        feats = info.get("features", {}) or {}
        hr = feats.get("hr")
        hr_s = f"{hr:.0f} bpm" if hr is not None and np.isfinite(hr) else "检测中"
        texts.append((f"心率  {hr_s}", (x0 + 150, y0 + 12), 15, (200, 200, 200)))
        texts.append((f"眨眼  {feats.get('blink_rate', 0):.0f}/分", (x0 + 16, y0 + 96), 15, (200, 200, 200)))
        texts.append((f"置信度 {conf * 100:.0f}%", (x0 + 150, y0 + 96), 15, (200, 200, 200)))

        # 校准进度
        if not info.get("calibrated", True):
            prog = float(info.get("calib_progress", 0.0))
            texts.append(("基线校准中… 请保持自然", (x0 + 16, y0 + 120), 14, (120, 220, 255)))
            cv2.rectangle(img, (x0 + 16, y0 + 142), (x0 + pw - 16, y0 + 148), (70, 70, 70), -1)
            cv2.rectangle(img, (x0 + 16, y0 + 142),
                          (x0 + 16 + int((pw - 32) * prog), y0 + 148), (120, 220, 255), -1)
        else:
            contrib = info.get("contrib", {}) or {}
            names = {"hr": "心率", "hrv": "HRV", "blink_rate": "眨眼", "ear": "眼睑",
                     "brow_raise": "扬眉", "brow_furrow": "皱眉", "mouth_press": "抿嘴",
                     "asymmetry": "不对称", "head_motion": "头动", "motion_energy": "微动"}
            top = sorted(contrib.items(), key=lambda kv: -kv[1])[:4]
            y = y0 + 120
            texts.append(("主要贡献", (x0 + 16, y), 14, (170, 170, 170)))
            for k, v in top:
                y += 24
                bar_w = int(90 * min(v * 2.2, 1.0))
                cv2.rectangle(img, (x0 + 16, y + 5), (x0 + 16 + 90, y + 11), (60, 60, 60), -1)
                cv2.rectangle(img, (x0 + 16, y + 5), (x0 + 16 + bar_w, y + 11), (200, 160, 90), -1)
                texts.append((f"{names.get(k, k)} {v * 100:.0f}%", (x0 + 112, y), 13, (200, 200, 200)))

        texts.append(("仅供科研演示，不能用于测谎", (x0 + 16, h - 26), 12, (150, 150, 150)))

    # ------------------------------------------------------------------
    def _draw_texts(self, img, texts) -> np.ndarray:
        if not texts:
            return img
        if not _PIL_OK:
            for s, (x, y), size, col in texts:
                cv2.putText(img, s.encode("ascii", "ignore").decode() or "-",
                            (x, y + size), cv2.FONT_HERSHEY_SIMPLEX, size / 30.0,
                            col, 1, cv2.LINE_AA)
            return img
        pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)
        for s, (x, y), size, col in texts:
            f = self._get_font(size)
            draw.text((x, y), s, font=f, fill=(col[2], col[1], col[0]))
        return cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)
