"""Web 接口冒烟测试（需先启动 web.server）。

  .venv\\Scripts\\python -m uvicorn web.server:app --host 127.0.0.1 --port 8000
  .venv\\Scripts\\python -m tests.web_smoke
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
import urllib.request

import cv2
import numpy as np
import websockets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = "http://127.0.0.1:8000"
TOKEN = "exam-demo-token"
HEAD = {"X-Exam-Token": TOKEN, "Content-Type": "application/json"}


def req(path, method="GET", data=None, headers=None, raw=False, timeout=120):
    body = None if data is None else (data if raw else json.dumps(data).encode())
    r = urllib.request.Request(BASE + path, data=body,
                               headers=headers or {}, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        b = resp.read()
        return json.loads(b) if b else {}


def make_video(path: str, seconds: float = 3.0):
    fps = 10
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    vw = cv2.VideoWriter(path, fourcc, fps, (320, 240))
    for i in range(int(seconds * fps)):
        img = np.full((240, 320, 3), 40, dtype=np.uint8)
        cv2.circle(img, (160, 120), 45 + (i % 5), (200, 200, 220), -1)
        vw.write(img)
    vw.release()


async def ws_frame_test(sid: str):
    uri = f"ws://127.0.0.1:8000/ws/monitor/{sid}?token={TOKEN}"
    async with websockets.connect(uri) as ws:
        img = np.zeros((240, 320, 3), np.uint8)
        ok, buf = cv2.imencode(".jpg", img)
        payload = {
            "type": "frame", "ts": int(time.time() * 1000),
            "format": "jpeg",
            "image": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode(),
        }
        await ws.send(json.dumps(payload))
        msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
        assert msg.get("type") == "frame_result", msg
        return msg


def main():
    print("health:", req("/api/health")["ok"])
    req("/api/config?token=" + TOKEN)
    s = req("/api/sessions", "POST",
            {"exam_id": "SMOKE", "candidate_id": "C1", "mode": "hybrid"}, HEAD)
    sid = s["session_id"]
    print("session:", sid)
    req(f"/api/sessions/{sid}/consent?token={TOKEN}", "POST",
        {"camera": True, "storage": True}, HEAD)
    msg = asyncio.run(ws_frame_test(sid))
    print("ws:", msg["type"], "risk", msg["risk"], "faces", msg["face_count"])

    video = os.path.join(ROOT, "output", "web_smoke.mp4")
    os.makedirs(os.path.dirname(video), exist_ok=True)
    make_video(video)
    boundary = "----websmoke" + str(int(time.time()))
    with open(video, "rb") as f:
        data = f.read()
    body = (f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="web_smoke.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n").encode() + data + \
           f"\r\n--{boundary}--\r\n".encode()
    up = req(f"/api/videos?session_id={sid}&token={TOKEN}", "POST", body,
             {"X-Exam-Token": TOKEN,
              "Content-Type": f"multipart/form-data; boundary={boundary}"},
             raw=True)
    print("upload:", up["video_id"], up["size"])

    task = req("/api/analyze?token=" + TOKEN, "POST",
               {"session_id": sid, "video_id": up["video_id"]}, HEAD)
    tid = task["task_id"]
    for i in range(60):
        t = req(f"/api/tasks/{tid}?token={TOKEN}")
        if i % 5 == 0 or t["status"] in ("done", "failed"):
            print("task:", t["status"], round(t["progress"], 2), t["detail"])
        if t["status"] in ("done", "failed"):
            break
        time.sleep(1)
    assert t["status"] == "done", t
    print("result:", t["result"]["overall"], t["result"]["level"],
          t["result"]["event_count"])
    print("report:", t["result"]["report_url"])
    print("WEB SMOKE OK")


if __name__ == "__main__":
    main()
