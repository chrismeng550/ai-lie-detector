"""生成作弊检测回归测试视频（从现有演示素材合成，输出到 output/cheat_test）。

场景：
  normal.mp4              正常正脸答题（应 0 事件）
  multi_face.mp4          画面里出现第二个人（应触发 multi_face）
  poster_face.mp4         背景贴一张小人脸海报（不应触发 multi_face）
  leave.mp4               中途离开画面（应触发 face_missing）
  occluded.mp4            中途黑屏/遮挡镜头（应触发 camera_occluded）
  identity_mismatch.mp4   中途换成另一个人（应触发 identity_mismatch）
  audio_voice.mp4         有持续说话声（应触发 audio_voice）
"""
from __future__ import annotations

import os
import subprocess
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from liedetector import audio  # noqa: E402

OUT = os.path.join(ROOT, "output", "cheat_test")
BASE_VIDEO = os.path.join(ROOT, "output", "demo", "statement.mp4")
BASE_IMG = os.path.join(OUT, "frame_1.jpg")
HOPPER = os.path.join(OUT, "ref", "grace_hopper.jpg")
AUDIO = os.path.join(ROOT, "output", "demo", "statement.wav")
FPS = 15


def _frames(src_video: str, seconds: float):
    cap = cv2.VideoCapture(src_video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(fps / FPS)))
    out, i = [], 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        if i % step == 0:
            out.append(fr)
        i += 1
    cap.release()
    if not out:
        raise RuntimeError(f"无法读取视频：{src_video}")
    n = int(seconds * FPS)
    while len(out) < n:
        out.extend(out[:n - len(out)])
    return out[:n]


def _write(path: str, frames, fps: int = FPS):
    h, w = frames[0].shape[:2]
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (w, h))
    for fr in frames:
        vw.write(fr)
    vw.release()
    print("生成", os.path.relpath(path, ROOT), f"{len(frames)}帧")


def _fit(img, size=(640, 480)):
    h, w = size[1], size[0]
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)


def main():
    os.makedirs(os.path.join(OUT, "ref"), exist_ok=True)
    if not os.path.isfile(BASE_IMG):
        cap = cv2.VideoCapture(BASE_VIDEO)
        cap.set(cv2.CAP_PROP_POS_MSEC, 1000)
        ok, fr = cap.read()
        cap.release()
        cv2.imwrite(BASE_IMG, fr)
    base_img = cv2.imread(BASE_IMG)
    if not os.path.isfile(HOPPER):
        # 用 matplotlib 自带的公共人物肖像作为「另一个人」测试素材
        from matplotlib import cbook
        os.makedirs(os.path.dirname(HOPPER), exist_ok=True)
        with cbook.get_sample_data("grace_hopper.jpg") as f:
            open(HOPPER, "wb").write(f.read())
    hopper = cv2.imread(HOPPER)
    h, w = base_img.shape[:2]

    # 放大主脸（让主脸更大，便于测试"多人/海报"）
    zoom = _fit(base_img[0:360, 170:510])
    # 另一个人（Grace Hopper 肖像）铺满画面
    gh = cv2.resize(hopper, (w, int(w * hopper.shape[0] / hopper.shape[1])))
    gh_full = np.zeros_like(base_img)
    y0 = max(0, (h - gh.shape[0]) // 2)
    gh_full[y0:y0 + min(gh.shape[0], h), :] = gh[:min(gh.shape[0], h), :]

    # 1) 正常：纯正脸，无音轨
    frames = [zoom.copy() for _ in range(10 * FPS)]
    _write(os.path.join(OUT, "normal.mp4"), frames)

    # 2) 多人：左半边主脸 + 右半边另一个人
    left = cv2.resize(zoom, (w // 2, h))
    right = cv2.resize(gh_full, (w // 2, h))
    multi = np.hstack([left, right])
    _write(os.path.join(OUT, "multi_face.mp4"), [multi.copy() for _ in range(10 * FPS)])

    # 3) 海报小人脸：主脸 + 右上角贴一张 110px 小人脸
    poster = zoom.copy()
    small = cv2.resize(hopper, (94, 110))
    poster[6:116, w - 6 - 94:w - 6] = small
    _write(os.path.join(OUT, "poster_face.mp4"), [poster.copy() for _ in range(10 * FPS)])

    # 4) 离席：前 4 秒正常，之后画面只剩背景（裁一块没有人脸的窗帘/旗帜区域放大）
    bg = cv2.resize(base_img[:, 95:285], (w, h))
    frames = [zoom.copy() for _ in range(4 * FPS)] + [bg.copy() for _ in range(8 * FPS)]
    _write(os.path.join(OUT, "leave.mp4"), frames)

    # 5) 遮挡：前 4 秒正常，之后镜头被挡（全黑带少量噪声）
    rng = np.random.default_rng(1)
    dark = np.clip(rng.normal(4, 2, (h, w, 3)), 0, 255).astype(np.uint8)
    frames = [zoom.copy() for _ in range(4 * FPS)] + [dark.copy() for _ in range(8 * FPS)]
    _write(os.path.join(OUT, "occluded.mp4"), frames)

    # 6) 身份不一致：前 3 秒本人，之后换成另一个人
    frames = [zoom.copy() for _ in range(3 * FPS)] + [gh_full.copy() for _ in range(9 * FPS)]
    _write(os.path.join(OUT, "identity_mismatch.mp4"), frames)

    # 7) 持续人声：正常画面 + 说话音轨
    silent = os.path.join(OUT, "_silent.mp4")
    _write(silent, [zoom.copy() for _ in range(12 * FPS)])
    ff = audio.find_ffmpeg()
    out = os.path.join(OUT, "audio_voice.mp4")
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", silent, "-i", AUDIO,
                    "-c:v", "copy", "-c:a", "aac", "-shortest", out],
                   check=True)
    print("生成", os.path.relpath(out, ROOT))
    os.remove(silent)
    print("测试素材目录：", OUT)


if __name__ == "__main__":
    main()
