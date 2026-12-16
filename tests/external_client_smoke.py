"""外部前端接入冒烟测试：CORS、会话 token、跨会话隔离、WebSocket、上传分析。

前置：以白名单方式启动服务，例如
  EXAM_CORS_ORIGINS=https://exam.yourdomain.com \
  EXAM_WS_ORIGINS=https://exam.yourdomain.com \
  .venv\\Scripts\\python -m uvicorn web.server:app --host 0.0.0.0 --port 8000

  .venv\\Scripts\\python -m tests.external_client_smoke
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import cv2
import numpy as np
import websockets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = "http://127.0.0.1:8000"
WSS = "ws://127.0.0.1:8000"
ADMIN_TOKEN = "exam-demo-token"
ALLOWED_ORIGIN = "https://exam.yourdomain.com"


def req(path, method="GET", data=None, headers=None, raw=False, timeout=120):
    body = None if data is None else (data if raw else json.dumps(data).encode())
    r = urllib.request.Request(BASE + path, data=body, headers=headers or {}, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        b = resp.read()
        return json.loads(b) if b else {}


def expect_http_error(path, method, data, headers, code):
    try:
        req(path, method, data, headers)
    except urllib.error.HTTPError as e:
        assert e.code == code, f"expected {code}, got {e.code}"
        return
    raise AssertionError(f"expected HTTP {code}")


def test_cors():
    def preflight(origin):
        r = urllib.request.Request(
            BASE + "/api/sessions", method="OPTIONS",
            headers={"Origin": origin,
                     "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type,x-exam-token"})
        return urllib.request.urlopen(r, timeout=10)

    with preflight(ALLOWED_ORIGIN) as resp:
        allowed = resp.headers.get("Access-Control-Allow-Origin")
        assert allowed == ALLOWED_ORIGIN, allowed
        print("cors allowed:", allowed)
    try:
        preflight("https://evil.example.com")
    except urllib.error.HTTPError as e:
        assert e.code == 400, e.code
        print("cors blocked: 400")
        return
    raise AssertionError("disallowed origin was not blocked")


async def test_ws(sid, token, origin, expect_code=None):
    uri = f"{WSS}/ws/monitor/{sid}?token={token}"
    async with websockets.connect(uri, origin=origin) as ws:
        if expect_code is not None:
            try:
                await asyncio.wait_for(ws.recv(), 5)
            except websockets.exceptions.ConnectionClosed as e:
                assert e.code == expect_code, f"expected WS {expect_code}, got {e.code}"
                print("ws scope blocked:", e.code)
                return
            raise AssertionError("expected websocket close")
        img = np.zeros((240, 320, 3), dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", img)
        await ws.send(json.dumps({
            "type": "frame", "ts": int(time.time() * 1000), "format": "jpeg",
            "image": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode(),
        }))
        msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
        assert msg.get("type") == "frame_result", msg
        print("ws frame:", msg["risk"], msg["level"], "faces", msg["face_count"])


def make_video(path, seconds=2.0):
    fps = 10
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 240))
    for i in range(int(seconds * fps)):
        img = np.full((240, 320, 3), 40, dtype=np.uint8)
        cv2.circle(img, (160, 120), 45 + (i % 5), (200, 200, 220), -1)
        vw.write(img)
    vw.release()


def main():
    print("health:", req("/api/health")["ok"])

    test_cors()

    # 全局 token 只放在服务端；Bearer 形式也能用
    cfg = req("/api/config", headers={"Authorization": "Bearer " + ADMIN_TOKEN})
    print("bearer token: target_fps", cfg["target_fps"])

    head = {"X-Exam-Token": ADMIN_TOKEN, "Content-Type": "application/json"}
    s1 = req("/api/sessions", "POST",
             {"exam_id": "EXT1", "candidate_id": "C1", "mode": "hybrid"}, head)
    s2 = req("/api/sessions", "POST",
             {"exam_id": "EXT2", "candidate_id": "C2", "mode": "hybrid"}, head)
    sid1, sid2, tok1 = s1["session_id"], s2["session_id"], s1["token"]
    assert tok1 != ADMIN_TOKEN
    print("sessions:", sid1, sid2, "session token issued:", tok1[:8] + "...")

    # 会话 token 能访问自己，不能访问别人
    req(f"/api/sessions/{sid1}?token={tok1}")
    expect_http_error(f"/api/sessions/{sid2}?token={tok1}", "GET", None, None, 403)
    print("session scope: own OK, cross-session 403")

    async def ws_pair():
        await test_ws(sid1, tok1, ALLOWED_ORIGIN)
        await test_ws(sid2, tok1, ALLOWED_ORIGIN, expect_code=4403)
    asyncio.run(ws_pair())

    # 用会话 token 上传 + 分析
    video = os.path.join(ROOT, "output", "external_smoke.mp4")
    os.makedirs(os.path.dirname(video), exist_ok=True)
    make_video(video)
    boundary = "----extsmoke" + str(int(time.time()))
    with open(video, "rb") as f:
        data = f.read()
    body = (f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="external_smoke.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n").encode() + data + \
           f"\r\n--{boundary}--\r\n".encode()
    up = req(f"/api/videos?session_id={sid1}&token={tok1}", "POST", body,
             {"X-Exam-Token": tok1,
              "Content-Type": f"multipart/form-data; boundary={boundary}"}, raw=True)
    print("upload:", up["video_id"], up["size"])
    task = req("/api/analyze", "POST",
               {"session_id": sid1, "video_id": up["video_id"]},
               {"Content-Type": "application/json", "X-Exam-Token": tok1})
    for i in range(60):
        t = req(task["status_url"])
        if t["status"] in ("done", "failed"):
            break
        time.sleep(1)
    assert t["status"] == "done", t
    print("analysis:", t["result"]["overall"], t["result"]["level"],
          "events", t["result"]["event_count"])
    with urllib.request.urlopen(BASE + t["result"]["report_url"], timeout=20) as resp:
        assert resp.status == 200 and b"html" in resp.read(500).lower()
    print("report: reachable")
    print("EXTERNAL CLIENT SMOKE OK")


if __name__ == "__main__":
    main()
