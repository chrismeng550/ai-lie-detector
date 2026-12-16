"""考试异常行为检测 Web / 小程序后端接口。

前端职责：申请摄像头/麦克风权限、采集帧或录像、上传、展示结果。
后端职责：人脸检测、风险评分、事件生成、异步分析、报告与预警上报。

启动：
  .venv\\Scripts\\python -m uvicorn web.server:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys
import threading
import time
import uuid
from typing import Dict, Optional

from fastapi import (BackgroundTasks, FastAPI, File, HTTPException, Request,
                     UploadFile, WebSocket, WebSocketDisconnect)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cheatdetect.analysis import analyze_video, level_of          # noqa: E402
from cheatdetect.core import CheatConfig, Event, RiskEngine       # noqa: E402
from cheatdetect.uploader import UploadConfig, Uploader           # noqa: E402
from liedetector.face import FaceTracker                          # noqa: E402
from liedetector.progress import quiet_stderr                    # noqa: E402

DATA = os.path.join(ROOT, "output", "web_service")
for d in ("sessions", "uploads", "tasks", "reports"):
    os.makedirs(os.path.join(DATA, d), exist_ok=True)

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
TOKEN = os.getenv("EXAM_API_TOKEN", "exam-demo-token")
UPLOAD_ENDPOINT = os.getenv("EXAM_UPLOAD_ENDPOINT", "")
CORS_ORIGINS = [o.strip() for o in os.getenv("EXAM_CORS_ORIGINS", "*").split(",")
                if o.strip()] or ["*"]
WS_ORIGINS = [o.strip() for o in os.getenv("EXAM_WS_ORIGINS", "").split(",")
              if o.strip()]
TOKEN_TTL = int(os.getenv("EXAM_TOKEN_TTL", str(2 * 3600)))

app = FastAPI(title="考试异常行为检测接口", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS, allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)

_lock = threading.Lock()
SESSIONS: Dict[str, dict] = {}
TASKS: Dict[str, dict] = {}
LIVE: Dict[str, dict] = {}
TOKENS: Dict[str, dict] = {}          # 会话级短期 token -> {session_id, exp}
UPLOADER = Uploader(UploadConfig(endpoint=UPLOAD_ENDPOINT))


# ======================================================================
# 鉴权（演示用；正式环境请换成你的账号体系 / 签名 token）
# ======================================================================
def _token_value(request) -> str:
    """从 header / query / Authorization Bearer 中取 token。"""
    value = (request.headers.get("X-Exam-Token")
             or request.query_params.get("token"))
    if not value:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            value = auth[7:].strip()
    return value or ""


def _principal(value: str) -> Optional[dict]:
    if not value:
        return None
    if value == TOKEN:
        return {"global": True}
    rec = TOKENS.get(value)
    if rec and rec["exp"] > time.time():
        return rec
    return None


def check_token(request: Request):
    """校验 token：全局 token 或会话级短期 token 均可。"""
    if _principal(_token_value(request)) is None:
        raise HTTPException(status_code=401, detail="invalid or missing token")


def check_session_access(request: Request, sid: str):
    """会话级 token 只能访问自己那一场考试。"""
    p = _principal(_token_value(request))
    if p is None:
        raise HTTPException(status_code=401, detail="invalid or missing token")
    if not p.get("global") and p.get("session_id") != sid:
        raise HTTPException(status_code=403, detail="token scope mismatch")
    return p


def _issue_session_token(sid: str) -> str:
    tok = uuid.uuid4().hex[:24]
    with _lock:
        for k in list(TOKENS):
            if TOKENS[k]["exp"] <= time.time():
                TOKENS.pop(k, None)
        TOKENS[tok] = {"session_id": sid, "exp": time.time() + TOKEN_TTL}
    return tok


def check_ws_token(websocket: WebSocket, sid: str):
    value = (websocket.query_params.get("token")
             or websocket.headers.get("X-Exam-Token"))
    if not value:
        auth = websocket.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            value = auth[7:].strip()
    p = _principal(value)
    if p is None:
        raise HTTPException(status_code=401, detail="invalid or missing token")
    # 只校验浏览器带来的 Origin；服务端脚本/客户端通常不带 Origin
    origin = websocket.headers.get("origin")
    if WS_ORIGINS and origin and origin not in WS_ORIGINS:
        raise HTTPException(status_code=403, detail="origin not allowed")
    if not p.get("global") and p.get("session_id") != sid:
        raise HTTPException(status_code=403, detail="token scope mismatch")
    return p


def _session_or_404(sid: str) -> dict:
    s = SESSIONS.get(sid)
    if s is None:
        raise HTTPException(status_code=404, detail="session not found")
    return s


# ======================================================================
# 数据模型
# ======================================================================
class SessionIn(BaseModel):
    exam_id: str
    candidate_id: str
    mode: str = Field("live", description="live / upload / hybrid")
    meta: dict = Field(default_factory=dict)


class ConsentIn(BaseModel):
    camera: bool = False
    microphone: bool = False
    storage: bool = False
    note: str = ""


class AnalyzeIn(BaseModel):
    session_id: str
    video_id: str = ""
    auto_upload: bool = False
    webhook: str = ""


class AlertIn(BaseModel):
    session_id: str
    event: dict
    risk: float = 0.0
    source: str = "client"


# ======================================================================
# 基础 / 会话
# ======================================================================
@app.get("/api/health")
def health():
    return {"ok": True, "service": "exam-cheat-detect", "time": time.strftime("%Y-%m-%d %H:%M:%S")}


@app.get("/api/config")
def config(request: Request):
    check_token(request)
    return {
        "target_fps": CheatConfig().target_fps,
        "thresholds": {
            "face_lost_sec": CheatConfig().face_lost_sec,
            "yaw_limit_deg": CheatConfig().yaw_limit_deg,
            "pitch_limit_deg": CheatConfig().pitch_limit_deg,
            "gaze_limit": CheatConfig().gaze_limit,
        },
        "levels": {"low": 35, "mid_low": 55, "mid_high": 70},
        "disclaimer": "输出为风险线索，不构成作弊结论，必须人工复核。",
    }


@app.post("/api/sessions")
def create_session(body: SessionIn, request: Request):
    check_token(request)
    sid = uuid.uuid4().hex[:16]
    session = {
        "session_id": sid,
        "exam_id": body.exam_id,
        "candidate_id": body.candidate_id,
        "mode": body.mode,
        "meta": body.meta,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "consent": None,
        "events": [],
        "videos": [],
    }
    # 给前端下发会话级短期 token，避免把全局 token 写死在外部前端代码里
    session_token = _issue_session_token(sid)
    with _lock:
        SESSIONS[sid] = session
    return {
        "session_id": sid,
        "ws_url": f"/ws/monitor/{sid}?token={session_token}",
        "upload_url": f"/api/videos?session_id={sid}&token={session_token}",
        "consent_url": f"/api/sessions/{sid}/consent?token={session_token}",
        "token": session_token,
        "token_ttl": TOKEN_TTL,
    }


@app.post("/api/sessions/{sid}/consent")
def save_consent(sid: str, body: ConsentIn, request: Request):
    check_session_access(request, sid)
    session = _session_or_404(sid)
    session["consent"] = {
        **body.model_dump(),
        "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return {"ok": True, "consent": session["consent"]}


@app.get("/api/sessions/{sid}")
def get_session(sid: str, request: Request):
    check_session_access(request, sid)
    session = dict(_session_or_404(sid))
    session["event_count"] = len(session["events"])
    return session


@app.get("/api/sessions/{sid}/events")
def get_events(sid: str, request: Request):
    check_session_access(request, sid)
    session = _session_or_404(sid)
    return {"session_id": sid, "events": session["events"]}


# ======================================================================
# WebSocket：实时帧检测
# ======================================================================
def _get_live(sid: str) -> dict:
    live = LIVE.get(sid)
    if live is None:
        with quiet_stderr(True):
            tracker = FaceTracker(max_num_faces=4, video_mode=True)
        live = {"tracker": tracker, "engine": RiskEngine(CheatConfig()),
                "start": time.time(), "frame_no": 0}
        LIVE[sid] = live
    return live


def _close_live(sid: str):
    live = LIVE.pop(sid, None)
    if live and live.get("tracker"):
        live["tracker"].close()


def _process_frame(sid: str, frame, elapsed: float, ts_ms: int):
    live = _get_live(sid)
    face = live["tracker"].process(frame, ts_ms)
    state, events = live["engine"].update(elapsed, face, frame)
    session = SESSIONS.get(sid)
    if session is not None and events:
        session["events"].extend(e.as_dict() for e in events)
        severe = [e for e in events if e.severity >= 2]
        if severe:
            UPLOADER.send_alert({
                "source": "web_live", "session_id": sid,
                "risk": round(state.risk, 1),
                "events": [e.as_dict() for e in severe],
            })
    return {
        "type": "frame_result",
        "time": round(elapsed, 2),
        "risk": round(state.risk, 1),
        "level": level_of(state.risk),
        "face_count": state.face_count,
        "conditions": state.conditions,
        "yaw": round(state.yaw, 1),
        "pitch": round(state.pitch, 1),
        "gaze_x": round(state.gaze_x, 3),
        "events": [e.as_dict() for e in events],
    }


@app.websocket("/ws/monitor/{sid}")
async def ws_monitor(websocket: WebSocket, sid: str):
    try:
        check_ws_token(websocket, sid)
    except HTTPException as e:
        code = {401: 4401, 403: 4403, 404: 4404}.get(e.status_code, 4400)
        await websocket.accept()
        await websocket.close(code=code)
        return
    if sid not in SESSIONS:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    live = _get_live(sid)
    try:
        while True:
            msg = await websocket.receive_json()
            typ = msg.get("type")
            if typ == "ping":
                await websocket.send_json({"type": "pong", "time": time.time()})
                continue
            if typ == "end":
                break
            if typ != "frame":
                await websocket.send_json({"type": "error", "detail": "unknown message type"})
                continue
            data = msg.get("image", "")
            if data.startswith("data:"):
                data = data.split(",", 1)[-1]
            fmt = msg.get("format", "jpeg")
            try:
                raw = base64.b64decode(data)
                import cv2
                import numpy as np
                if fmt == "rgba":
                    w = int(msg.get("width") or 0)
                    h = int(msg.get("height") or 0)
                    if w <= 0 or h <= 0:
                        raise ValueError("rgba frame needs width/height")
                    arr = np.frombuffer(raw, dtype=np.uint8)
                    if arr.size < w * h * 4:
                        raise ValueError("rgba frame too short")
                    rgba = arr[:w * h * 4].reshape((h, w, 4))
                    frame = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
                else:
                    frame = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8),
                                         cv2.IMREAD_COLOR)
                if frame is None:
                    raise ValueError("bad image")
            except Exception as e:
                await websocket.send_json({"type": "error", "detail": f"bad frame: {e}"})
                continue

            live["frame_no"] += 1
            elapsed = max(0.0, time.time() - live["start"])
            ts_ms = int(msg.get("ts") or time.time() * 1000)
            result = await asyncio.to_thread(_process_frame, sid, frame, elapsed, ts_ms)
            await websocket.send_json(result)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "detail": str(e)})
        except Exception:
            pass
    finally:
        # MediaPipe 释放可能阻塞，放到线程里避免卡住事件循环
        await asyncio.to_thread(_close_live, sid)


# ======================================================================
# 录像上传 / 异步分析
# ======================================================================
@app.post("/api/videos")
async def upload_video(request: Request, file: UploadFile = File(...),
                       session_id: str = ""):
    sid = session_id or "anonymous"
    check_session_access(request, sid)
    os.makedirs(os.path.join(DATA, "uploads", sid), exist_ok=True)
    ext = os.path.splitext(file.filename or "")[1].lower() or ".mp4"
    if ext not in (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm"):
        raise HTTPException(status_code=400, detail="unsupported video type")
    video_id = uuid.uuid4().hex[:16]
    path = os.path.join(DATA, "uploads", sid, video_id + ext)
    with open(path, "wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    session = SESSIONS.get(sid)
    if session is not None:
        session["videos"].append({"video_id": video_id, "path": path,
                                  "filename": file.filename})
    return {"ok": True, "session_id": sid, "video_id": video_id,
            "path": path, "size": os.path.getsize(path)}


def _find_video(video_id: str) -> Optional[str]:
    for root, _, files in os.walk(os.path.join(DATA, "uploads")):
        for name in files:
            stem, ext = os.path.splitext(name)
            if stem == video_id:
                return os.path.join(root, name)
    return None


def _run_analysis(task_id: str, video_path: str, auto_upload: bool):
    task = TASKS[task_id]
    task["status"] = "running"
    task["detail"] = "初始化人脸模型"
    try:
        def cb(p, detail):
            task["progress"] = float(p)
            task["detail"] = detail
        res = analyze_video(video_path, out_dir=os.path.join(DATA, "tasks", task_id),
                            progress_cb=cb, do_upload=auto_upload)
        task["status"] = "done"
        task["progress"] = 1.0
        task["detail"] = "分析完成"
        task["result"] = {
            "overall": round(res["overall"], 1),
            "level": res["level"],
            "duration": round(res["duration"], 1),
            "events": [e.as_dict() for e in res["events"]],
            "event_count": len(res["events"]),
            "report_url": f"/api/reports/{task_id}?token={task.get('token') or TOKEN}",
            "report_path": res["files"]["html"],
            "upload_video": res.get("upload_video"),
            "upload_alert": res.get("upload_alert"),
        }
    except Exception as e:
        task["status"] = "failed"
        task["detail"] = str(e)


@app.post("/api/analyze")
def start_analysis(body: AnalyzeIn, request: Request, background_tasks: BackgroundTasks):
    sid = body.session_id
    check_session_access(request, sid)
    _session_or_404(sid)
    path = _find_video(body.video_id) if body.video_id else None
    if not path:
        raise HTTPException(status_code=404, detail="video not found")
    task_id = uuid.uuid4().hex[:16]
    caller_token = _token_value(request)
    TASKS[task_id] = {
        "task_id": task_id, "session_id": sid, "status": "queued",
        "progress": 0.0, "detail": "排队中", "result": None,
        "token": caller_token,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    background_tasks.add_task(_run_analysis, task_id, path, body.auto_upload)
    return {"task_id": task_id,
            "status_url": f"/api/tasks/{task_id}?token={caller_token}"}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str, request: Request):
    task = TASKS.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    check_session_access(request, task["session_id"])
    return {k: v for k, v in task.items() if k != "token"}


@app.get("/api/reports/{task_id}")
def get_report(task_id: str, request: Request):
    task = TASKS.get(task_id)
    if task is None or not task.get("result"):
        raise HTTPException(status_code=404, detail="report not ready")
    check_session_access(request, task["session_id"])
    path = task["result"]["report_path"]
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="report file missing")
    return FileResponse(path, media_type="text/html",
                        filename=f"exam-report-{task_id}.html")


@app.post("/api/alerts")
def client_alert(body: AlertIn, request: Request):
    check_session_access(request, body.session_id)
    _session_or_404(body.session_id)
    payload = {
        "source": body.source, "session_id": body.session_id,
        "risk": body.risk, "event": body.event,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    out = UPLOADER.send_alert(payload)
    return {"ok": out.get("ok", False), "detail": out}


# ======================================================================
# H5 演示页
# ======================================================================
app.mount("/app", StaticFiles(directory=STATIC, html=True), name="app")


@app.get("/")
def index():
    return RedirectResponse("/app/")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web.server:app", host="127.0.0.1", port=8000, reload=False)
