"""作弊检测引擎单元测试（不依赖视频，用合成关键点驱动 RiskEngine）。

覆盖：个人基线校准、转头/视线偏离、多人脸持续确认、黑屏遮挡、
外部信号（切屏）、连续异常升级、身份特征比对。
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cheatdetect.core import (CheatConfig, RiskEngine, gaze_from_landmarks)  # noqa: E402
from cheatdetect import identity as ID  # noqa: E402
from liedetector.face import FaceTracker  # noqa: E402
from liedetector.progress import quiet_stderr  # noqa: E402

IMG = os.path.join(ROOT, "output", "cheat_test", "frame_1.jpg")
FPS = 15.0
DT = 1.0 / FPS

PASS, FAIL = [], []


def check(name: str, cond: bool, info: str = ""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""))


def make_face(pts, yaw=0.0, pitch=0.0, roll=0.0, count=1, others=()):
    return SimpleNamespace(ok=True, landmarks=pts, yaw=yaw, pitch=pitch,
                           roll=roll, face_count=count, other_faces=tuple(others),
                           bbox=(0, 0, 100, 100))


def set_gaze(pts, gx_target=None, gy_target=None):
    """修改虹膜关键点位置，使 gaze_from_landmarks 输出目标值。"""
    p = pts.copy()
    gx, gy = gaze_from_landmarks(p)
    if gx_target is not None:
        # 调整左右虹膜 x：gx = 0.5*(lx - rx) + 0.5
        d = gx_target - gx
        lx = (p[468][0] - p[33][0]) / max(p[133][0] - p[33][0], 1e-6)
        rx = (p[473][0] - p[263][0]) / max(p[362][0] - p[263][0], 1e-6)
        lx2 = float(np.clip(lx + d, 0.02, 0.98))
        rx2 = float(np.clip(rx - d, 0.02, 0.98))
        p[468][0] = p[33][0] + lx2 * (p[133][0] - p[33][0])
        p[473][0] = p[263][0] + rx2 * (p[362][0] - p[263][0])
    if gy_target is not None:
        gx2, gy2 = gaze_from_landmarks(p)
        d = gy_target - gy2
        ly = (p[468][1] - p[159][1]) / max(p[145][1] - p[159][1], 1e-6)
        ry = (p[473][1] - p[386][1]) / max(p[374][1] - p[386][1], 1e-6)
        ly2 = float(np.clip(ly + d, 0.05, 0.95))
        ry2 = float(np.clip(ry + d, 0.05, 0.95))
        p[468][1] = p[159][1] + ly2 * (p[145][1] - p[159][1])
        p[473][1] = p[386][1] + ry2 * (p[374][1] - p[386][1])
    return p


def run(engine, t0, face, frame, seconds):
    """以固定帧率喂 seconds 秒，返回新事件列表。"""
    evs = []
    n = int(round(seconds * FPS))
    for i in range(n):
        t = t0 + i * DT
        st, ev = engine.update(t, face, frame)
        evs.extend(ev)
    return evs, t0 + n * DT, st


def main():
    if not os.path.isfile(IMG):
        raise SystemExit("缺少测试图 output/cheat_test/frame_1.jpg，请先运行 tests/make_cheat_test_videos.py")
    frame = cv2.imread(IMG)
    with quiet_stderr(True):
        tr = FaceTracker(max_num_faces=2, video_mode=False)
        f = tr.process(frame)
        tr.close(wait=True)
    pts = f.landmarks.copy()
    gx0, gy0 = gaze_from_landmarks(pts)
    print("基准视线 gx/gy:", round(gx0, 3), round(gy0, 3))

    # 1) 个人基线校准：摄像头偏了（基线 yaw=-15°），实际只转了 35°（原始 20°<30°）
    eng = RiskEngine(CheatConfig())
    evs, t, _ = run(eng, 0.0, make_face(pts, yaw=-15.0), frame, 3.0)   # 校准
    check("校准期不误报", len(evs) == 0, f"events={[e.code for e in evs]}")
    check("校准完成", eng.calibrated, f"base_yaw={eng.base.get('yaw')}")
    evs, t, _ = run(eng, t, make_face(pts, yaw=20.0), frame, 1.5)      # 偏移 35°
    check("基线校准后识别转头（相对偏移 35°）",
          any(e.code == "head_turn" for e in evs),
          f"events={[(e.code, e.detail) for e in evs]}")

    # 2) 轻微偏离基线（8°）不触发
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts, yaw=0.0), frame, 3.0)
    evs, t, _ = run(eng, t, make_face(pts, yaw=8.0), frame, 1.5)
    check("小幅转头不误报", not any(e.code == "head_turn" for e in evs))

    # 3) 视线偏离：向一侧偏移约 0.28
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts), frame, 3.0)
    # 这张图的基线视线本身就偏在一侧（gx≈0.96），校准后应向另一侧偏移才算异常
    pts_side = set_gaze(pts, gx_target=float(np.clip(gx0 - 0.28, 0.05, 0.95)))
    gx_s, _ = gaze_from_landmarks(pts_side)
    evs, t, _ = run(eng, t, make_face(pts_side), frame, 1.5)
    check("识别视线偏离", any(e.code == "gaze_side" for e in evs),
          f"gx={gx_s:.2f} events={[(e.code, e.detail) for e in evs]}")

    # 4) 多人脸：短闪 0.3s 不报，持续 1s 报严重
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts), frame, 3.0)
    evs, t, _ = run(eng, t, make_face(pts, count=2, others=[(0, 0, 10, 10)]), frame, 0.3)
    check("多人脸短闪不误报", not any(e.code == "multi_face" for e in evs))
    evs, t, _ = run(eng, t, make_face(pts, count=2, others=[(0, 0, 10, 10)]), frame, 1.0)
    check("多人脸持续触发严重事件",
          any(e.code == "multi_face" and e.severity == 3 for e in evs))

    # 5) 黑屏遮挡 vs 离席
    dark = np.clip(np.random.default_rng(0).normal(4, 2, frame.shape), 0, 255).astype(np.uint8)
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts), frame, 1.0)
    evs, t, _ = run(eng, t, None, dark, 1.2)
    check("黑屏识别为遮挡", any(e.code == "camera_occluded" for e in evs),
          f"events={[(e.code, e.detail) for e in evs]}")
    bg = cv2.resize(frame[:, 95:285], (frame.shape[1], frame.shape[0]))
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts), frame, 1.0)
    evs, t, _ = run(eng, t, None, bg, 2.0)
    check("无人脸识别为离席", any(e.code == "face_missing" for e in evs),
          f"events={[(e.code, e.detail) for e in evs]}")

    # 6) 外部信号 + 连续异常升级
    eng = RiskEngine(CheatConfig())
    _, t, _ = run(eng, 0.0, make_face(pts), frame, 3.0)
    e1 = eng.push_external(t, "tab_hidden")
    check("切屏信号生成事件", e1.code == "tab_hidden" and e1.severity == 2)
    st, ev = eng.update(t + DT, make_face(pts), frame)
    check("切屏后风险指数立即抬升", st.risk > 20, f"risk={st.risk:.1f}")
    # 再触发转头 + 视线偏离 → 3 次预警 3 种类型 → 合成连续异常
    evs, t, _ = run(eng, t + DT, make_face(pts, yaw=40.0), frame, 1.0)
    evs2, t, _ = run(eng, t, make_face(pts_side), frame, 1.0)
    all_codes = [e.code for e in evs + evs2]
    check("多项异常连续出现升级为严重事件",
          any(e.code == "sustained_anomaly" and e.severity == 3 for e in evs + evs2),
          f"codes={all_codes}")

    # 7) 身份特征：同人不同缩放 vs 不同人
    zoom = cv2.resize(frame[0:360, 170:510], (frame.shape[1], frame.shape[0]))
    hopper = cv2.imread(os.path.join(ROOT, "output", "cheat_test", "ref", "grace_hopper.jpg"))
    gh = cv2.resize(hopper, (frame.shape[1], int(frame.shape[1] * hopper.shape[0] / hopper.shape[1])))
    canvas = np.zeros_like(frame)
    y0 = max(0, (frame.shape[0] - gh.shape[0]) // 2)
    canvas[y0:y0 + min(gh.shape[0], frame.shape[0])] = gh[:min(gh.shape[0], frame.shape[0])]
    with quiet_stderr(True):
        tr = FaceTracker(max_num_faces=2, video_mode=False)
        fz = tr.process(zoom)
        fh = tr.process(canvas)
        tr.close(wait=True)
    d_base = ID.descriptor(frame, pts)
    d_zoom = ID.descriptor(zoom, fz.landmarks)
    d_hop = ID.descriptor(canvas, fh.landmarks)
    s_same = ID.similarity(d_base, d_zoom)
    s_diff = ID.similarity(d_base, d_hop)
    th = CheatConfig().identity_threshold
    check("同一人不同缩放相似度过阈值", s_same > th, f"sim={s_same:.3f} th={th}")
    check("不同人相似度低于阈值", s_diff < th, f"sim={s_diff:.3f} th={th}")

    print(f"\n结果：通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项：", FAIL)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
