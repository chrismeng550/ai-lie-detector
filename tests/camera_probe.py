"""检测本机可用摄像头。

  .venv\\Scripts\\python -m tests.camera_probe
"""
from __future__ import annotations

import cv2


def probe(max_index: int = 6):
    found = []
    for i in range(max_index):
        opened = False
        for backend, name in ((cv2.CAP_DSHOW, "DSHOW"),
                              (cv2.CAP_MSMF, "MSMF"),
                              (cv2.CAP_ANY, "ANY")):
            cap = cv2.VideoCapture(i, backend)
            try:
                if cap.isOpened():
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        h, w = frame.shape[:2]
                        print(f"[OK] 摄像头 {i} ({name}) {w}x{h}")
                        found.append(i)
                        opened = True
                        break
            finally:
                cap.release()
            if opened:
                break
        if not opened:
            print(f"[--] 摄像头 {i} 不可用")
    return found


if __name__ == "__main__":
    devices = probe()
    if devices:
        print("可用摄像头编号:", devices)
        print("启动方式: 双击 run_cheat_gui.bat，摄像头编号选择", devices[0])
    else:
        print("未检测到可用摄像头。")
        print("排查: 1) USB 是否插紧 2) 设备管理器是否有“相机”")
        print("      3) Windows 设置-隐私-相机 允许桌面应用访问 4) 关闭占用摄像头的软件")
