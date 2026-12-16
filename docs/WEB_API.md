# 考试异常行为检测 · Web / 小程序接口文档

## 1. 架构

```text
手机 H5 / 小程序               后端服务                    输出
┌──────────────┐        ┌────────────────────┐      ┌──────────────┐
│ 摄像头授权    │   WS   │ 实时帧 → 风险引擎   │ ───▶ │ 风险值 / 事件 │
│ 实时采帧      │ ─────▶ │ 姿态 / 视线 / 离席  │      │ 预警上报      │
└──────────────┘        └────────────────────┘      └──────────────┘
┌──────────────┐        ┌────────────────────┐      ┌──────────────┐
│ 录像 / 选文件 │  HTTP  │ 上传 → 异步分析任务 │ ───▶ │ HTML 报告     │
└──────────────┘ ─────▶ └────────────────────┘      └──────────────┘
```

前端只做三件事：**申请授权、采帧/上传、展示结果**。检测逻辑、阈值、报告、上报全在后端。

## 2. 启动服务

```bash
cd /d/AI/ai-lie-detector
.venv\Scripts\python -m uvicorn web.server:app --host 0.0.0.0 --port 8000
```

Windows 可双击 `启动.bat`，在「工具」标签点「启动 Web 服务」。

接口冒烟测试（服务启动后）：

```bash
.venv\Scripts\python -m tests.web_smoke
```

- H5 演示页： <http://127.0.0.1:8000/app/>
- 健康检查： <http://127.0.0.1:8000/api/health>
- 演示 Token：`exam-demo-token`（用环境变量 `EXAM_API_TOKEN` 修改）

> 正式部署必须 HTTPS/WSS，否则浏览器和小程序都会拒绝摄像头权限。

## 3. 鉴权

所有 HTTP 接口用请求头：

```text
X-Exam-Token: exam-demo-token
```

WebSocket 用 query：

```text
ws://host/ws/monitor/{session_id}?token=exam-demo-token
```

也可以 `?token=` 传 HTTP 接口，或用 `Authorization: Bearer <token>`。

**推荐接入方式**：你的服务端用全局 `EXAM_API_TOKEN` 调 `/api/sessions`，返回里的 `token` 是会话级短期 token，把它下发给考生前端；前端只用这个会话 token，不接触全局 token。会话 token 只能访问本会话，跨会话返回 403，默认有效期 2 小时（`EXAM_TOKEN_TTL`）。

**独立部署 / 跨域配置**：见 `docs/DEPLOY.md` 与 `.env.example`。关键环境变量：`EXAM_API_TOKEN`、`EXAM_CORS_ORIGINS`、`EXAM_WS_ORIGINS`、`EXAM_TOKEN_TTL`、`EXAM_UPLOAD_ENDPOINT`。

## 4. REST 接口

| 方法 | 路径 | 说明 | 主要请求体 |
|---|---|---|---|
| GET | `/api/health` | 健康检查 | — |
| GET | `/api/config` | 阈值与等级配置 | — |
| POST | `/api/sessions` | 创建考试会话 | `{exam_id, candidate_id, mode, meta}` |
| POST | `/api/sessions/{sid}/consent` | 记录前端授权状态 | `{camera, microphone, storage, note}` |
| GET | `/api/sessions/{sid}` | 查询会话 | — |
| GET | `/api/sessions/{sid}/events` | 查询会话事件 | — |
| POST | `/api/videos?session_id={sid}` | multipart 上传录像 | `file=@video.mp4` |
| POST | `/api/analyze` | 创建异步分析任务 | `{session_id, video_id, auto_upload}` |
| GET | `/api/tasks/{task_id}` | 查询任务进度/结果 | — |
| GET | `/api/reports/{task_id}` | 下载 HTML 报告 | — |
| POST | `/api/alerts` | 前端补发客户端预警 | `{session_id, event, risk, source}` |

### 4.1 创建会话

```bash
curl -X POST http://127.0.0.1:8000/api/sessions \
  -H "Content-Type: application/json" \
  -H "X-Exam-Token: exam-demo-token" \
  -d '{"exam_id":"EXAM-001","candidate_id":"S001","mode":"hybrid"}'
```

返回：

```json
{
  "session_id": "9f3a...",
  "ws_url": "/ws/monitor/9f3a...?token=a1b2c3...",
  "upload_url": "/api/videos?session_id=9f3a...&token=a1b2c3...",
  "consent_url": "/api/sessions/9f3a.../consent?token=a1b2c3...",
  "token": "a1b2c3...",
  "token_ttl": 7200
}
```

### 4.2 上传录像并分析

```bash
curl -X POST "http://127.0.0.1:8000/api/videos?session_id=SID&token=exam-demo-token" \
  -F "file=@answer.mp4"

curl -X POST http://127.0.0.1:8000/api/analyze \
  -H "Content-Type: application/json" \
  -H "X-Exam-Token: exam-demo-token" \
  -d '{"session_id":"SID","video_id":"上一步返回的 video_id"}'
```

拿到 `task_id` 后轮询：

```bash
curl "http://127.0.0.1:8000/api/tasks/TASK_ID?token=exam-demo-token"
```

`status` 为 `queued / running / done / failed`。`done` 时 `result` 包含：

```json
{
  "overall": 42.5,
  "level": "中低",
  "duration": 36.5,
  "event_count": 3,
  "events": [{"time": 12.3, "label": "头部明显转向", "severity": 2, "detail": "偏航 38°"}],
  "report_url": "/api/reports/TASK_ID?token=exam-demo-token"
}
```

## 5. WebSocket 实时检测协议

连接：`ws(s)://host/ws/monitor/{session_id}?token=...`

### 5.1 前端 → 后端

**心跳**

```json
{"type":"ping"}
```

**JPEG 帧（H5 推荐）**

```json
{
  "type": "frame",
  "ts": 1710000000000,
  "format": "jpeg",
  "image": "data:image/jpeg;base64,/9j/4AAQ..."
}
```

**RGBA 原始帧（小程序推荐）**

`cameraContext.onCameraFrame` 拿到的是 RGBA ArrayBuffer，直接 base64 传入：

```json
{
  "type": "frame",
  "ts": 1710000000000,
  "format": "rgba",
  "width": 640,
  "height": 480,
  "image": "base64-of-rgba-arraybuffer"
}
```

**结束**

```json
{"type":"end"}
```

### 5.2 后端 → 前端

```json
{
  "type": "frame_result",
  "time": 12.34,
  "risk": 42.5,
  "level": "中低",
  "face_count": 1,
  "conditions": ["head_turn"],
  "yaw": 38.2,
  "pitch": 4.1,
  "gaze_x": 0.52,
  "events": [
    {"time": 12.3, "code": "head_turn", "label": "头部明显转向",
     "severity": 2, "score": 42.0, "detail": "偏航 38°"}
  ]
}
```

错误：

```json
{"type":"error","detail":"bad frame: ..."}
```

建议采帧频率 **5–10 fps**；后端按个人基线 + 持续时间节流，不需要更高帧率。

## 6. 上报协议

未配置 `EXAM_UPLOAD_ENDPOINT` 时，全部写本地：

```text
output/web_service/
├── sessions/       # 会话数据
├── uploads/        # 上传录像
├── tasks/          # 分析任务与报告
└── ...output/cheat_upload/YYYYMMDD/alerts/   # 本地预警 JSON
```

配置后：

- `POST {endpoint}/upload`：`multipart/form-data`，字段 `meta` + `file`
- `POST {endpoint}/alert`：`application/json`

Token 通过 `Authorization: Bearer <token>` 发送。

## 7. 错误码

| HTTP | 含义 |
|---|---|
| 400 | 视频类型不支持 |
| 401 | Token 缺失或错误 |
| 404 | session / video / task / report 不存在 |
| WS 4401 | WebSocket Token 错误 |
| WS 4403 | 会话 token 访问了其他会话 |
| WS 4404 | WebSocket 会话不存在 |

## 8. 隐私与边界

- 必须在考试前明确告知并采集同意，`/consent` 接口只是留痕，不能替代真实授权。
- 只传考试必需画面，最小化采集；录像和分析结果设置保留期限。
- 输出是**风险线索**，不是作弊认定；必须由人工复核，不得自动处分。
