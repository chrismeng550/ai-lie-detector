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
| POST | `/api/sessions/{sid}/reference` | 上传考前基准照（正脸清晰照），开启身份核验 | `multipart: file=@face.jpg` |
| POST | `/api/sessions/{sid}/signals` | 前端事件上报（切屏 / 退出全屏 / 失焦 / 复制粘贴 / 多屏） | `{code, detail, risk}` |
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
  "reference_url": "/api/sessions/9f3a.../reference?token=a1b2c3...",
  "signal_url": "/api/sessions/9f3a.../signals?token=a1b2c3...",
  "token": "a1b2c3...",
  "token_ttl": 7200
}
```

### 4.3 考前基准照（可选，开启身份核验）

开考前让考生上传/拍摄一张正脸清晰照，后端提取轻量人脸特征并与后续实时帧/录像自动比对：

```bash
curl -X POST "http://127.0.0.1:8000/api/sessions/SID/reference?token=exam-demo-token" \
  -F "file=@face.jpg"
```

返回 `{"ok": true, "enrolled": true}`；照片里没检测到人脸会返回 400。
录入后：实时 `frame_result` 会带 `identity_sim`（与基准相似度，0~1，-1 表示未核验），持续低于阈值（默认 0.60，约 1.5s）触发 `identity_mismatch`（严重）；录像分析自动带上 `identity` 摘要。
说明：这是同一考场、同一摄像头条件下的轻量粗筛，不是安防级人脸识别，不能替代实名认证。

### 4.4 前端信号上报（切屏 / 退出全屏 / 失焦 / 复制粘贴 / 多屏）

HTTP 方式（考试会话存续期间随时可调）：

```bash
curl -X POST "http://127.0.0.1:8000/api/sessions/SID/signals?token=exam-demo-token" \
  -H "Content-Type: application/json" \
  -d '{"code":"tab_hidden","detail":"页面切到后台"}'
```

WebSocket 方式（推荐，走实时连接，见 5.1）。支持的 `code`：

| code | 含义 | 级别 | 分值 |
|---|---|---|---|
| `tab_hidden` | 切屏 / 离开考试页面（`visibilitychange`） | 2 预警 | 45 |
| `fullscreen_exit` | 退出全屏（`fullscreenchange`） | 2 预警 | 40 |
| `window_blur` | 考试窗口失焦 | 1 提示 | 18 |
| `devtools_open` | 打开开发者工具 | 3 严重 | 75 |
| `copy_paste` | 检测到复制 / 粘贴 | 2 预警 | 40 |
| `multi_screen` | 检测到多屏 / 投屏 | 2 预警 | 50 |

同一信号 2 秒内重复上报会自动合并；信号会立即抬高风险指数（约 5 秒衰减），并参与「多项异常连续出现」的升级判断；级别 ≥2 时自动触发 Webhook 预警。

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
  "events": [{"time": 12.3, "code": "head_turn", "label": "头部明显转向",
              "severity": 2, "score": 42.0, "detail": "偏离基线 +38°（阈值 30°）"}],
  "incidents": [{"start": 3.0, "end": 10.5, "codes": ["identity_mismatch"],
                 "labels": ["人脸身份不一致"], "peak_score": 80.0,
                 "max_severity": 3, "event_count": 3,
                 "snapshots": [".../snapshots/0004_5_identity_mismatch.jpg"]}],
  "audio": {"has_audio": true, "speech_ratio": 0.87, "speech_seconds": 10.4,
            "longest_speech": 5.2, "events": []},
  "identity": {"enabled": true, "threshold": 0.6,
               "mean_similarity": 0.702, "min_similarity": 0.701},
  "calibration": {"baseline_sec": 2.5, "calibrated": true, "baseline": {}},
  "report_url": "/api/reports/TASK_ID?token=exam-demo-token"
}
```

- `incidents`：按时间把相邻事件合并成的**异常片段（证据链）**，含时间范围、事件类型、峰值分与证据截图，适合直接给人工复核界面展示。
- `audio`：录像音轨检测结果（是否有人声、人声占比、最长连续说话时长）；持续人声会生成 `audio_voice`（预警）事件。
- `identity`：仅在会上传了基准照时 `enabled=true`。
- `calibration`：个人基线校准状态；前 2.5 秒为校准期，期间姿态/视线类事件不会误报。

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

**前端信号（切屏 / 退出全屏 / 失焦等）**

```json
{"type":"signal","code":"tab_hidden","detail":"页面切到后台"}
```

后端返回：

```json
{"type":"signal_result","ok":true,"session_id":"...","event":{"time":3.2,"code":"tab_hidden","label":"切屏 / 离开考试页面","severity":2,"score":45.0,"detail":"页面切到后台"}}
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
  "condition_labels": ["转头"],
  "yaw": 38.2,
  "pitch": 4.1,
  "yaw_dev": 36.5,
  "pitch_dev": 1.2,
  "gaze_x": 0.52,
  "gaze_dx": 0.03,
  "calibrated": true,
  "calib_progress": 1.0,
  "occluded": false,
  "identity_sim": 0.71,
  "events": [
    {"time": 12.3, "code": "head_turn", "label": "头部明显转向",
     "severity": 2, "score": 42.0, "detail": "偏离基线 +38°（阈值 30°）"}
  ]
}
```

字段说明：
- `calibrated` / `calib_progress`：个人基线是否校准完成 / 进度（0~1）。前 2.5 秒校准期内 `conditions` 会包含 `calibrating`，前端可提示「正在建立基线」。
- `yaw_dev` / `pitch_dev` / `gaze_dx`：相对个人基线的偏移（不是原始角度），校准后才是有效判断依据。
- `identity_sim`：与考前基准照的相似度，`-1` 表示未录入基准照。
- `condition_labels`：`conditions` 的中文标签，可直接展示。

#### 事件类型（code）一览

| code | 含义 | 默认级别 | 触发条件 |
|---|---|---|---|
| `multi_face` | 画面出现多人 | 3 严重 | 有效第二人脸持续 ≥0.6s（已过滤海报/照片小脸） |
| `camera_occluded` | 画面被遮挡 / 黑屏 | 3 严重 | 画面过暗或无纹理持续 ≥0.8s |
| `face_missing` | 人脸离席 / 离开画面 | 2 预警 | 无人脸持续 ≥1.5s |
| `head_turn` | 头部明显转向 | 2 预警 | 相对基线偏航超阈值持续 ≥0.6s |
| `head_down` | 低头 / 仰头 | 1 提示 | 相对基线俯仰超阈值持续 ≥0.8s |
| `head_down_long` | 长时间低头 / 仰头 | 2 预警 | 明显低头持续 ≥2.8s |
| `gaze_side` | 视线明显偏离 | 2 预警 | 相对基线横向偏移超阈值持续 ≥0.6s |
| `gaze_down` | 视线向下（可能看题/书写） | 1 提示 | 向下偏移持续 ≥1.2s |
| `desk_gaze` | 长时间低头注视桌下 | 2 预警 | 低头 + 向下看同时持续 ≥4s |
| `eye_closed` | 长时间闭眼 | 1 提示 | 结合个人基线，闭眼 ≥1.2s |
| `motion_jump` | 头部突然大幅移动 | 1 提示 | 头部快速位移 |
| `face_small` | 人脸变小（后仰/远离） | 1 提示 | 脸宽低于基线 62% 持续 ≥1s |
| `identity_mismatch` | 人脸身份不一致 | 3 严重 | 相似度低于阈值持续 ≥1.5s（需录入基准照） |
| `sustained_anomaly` | 多项异常连续出现 | 3 严重 | 45s 内 ≥3 次预警、≥2 种类型、累计分值 ≥65 |
| `audio_voice` | 检测到持续人声 / 环境交谈 | 2 预警 | 录像人声占比 ≥18% 且总人声 ≥2.5s（仅录像分析） |
| 外部信号 | 切屏/退出全屏/失焦/开发者工具/复制粘贴/多屏 | 1~3 | 前端通过 WS `signal` 或 `/signals` 上报 |

错误：

```json
{"type":"error","detail":"bad frame: ..."}
```

建议采帧频率 **5–10 fps**；后端按个人基线 + 持续时间节流，不需要更高帧率。开考后前 2.5 秒用于建立个人基线（自动学习坐姿、摄像头角度、视线中性位置），期间不会因姿态/视线误报。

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
- 基准照与身份比对特征属于敏感个人信息，仅在考生同意后采集，考后按保留期限清理；轻量特征比对不是安防级人脸识别。
