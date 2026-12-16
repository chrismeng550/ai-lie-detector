# 独立部署与第三方前端接入指南

## 1. 结论

可以。检测服务是一个独立进程，**不依赖本项目的 GUI，也不要求前端同域**。任何能通过 HTTPS 访问该服务的项目前端（网页、H5、小程序、其他系统里的 iframe/组件）都可以调用：

- 实时监控：`WSS /ws/monitor/{session_id}?token=...` 推帧，后端回传风险值与事件。
- 录像分析：`POST /api/videos` 上传 → `POST /api/analyze` → `GET /api/tasks/{id}` 轮询 → `GET /api/reports/{id}` 取报告。

前端只负责：申请摄像头权限、采帧/录像、上传、展示结果。**检测和预警逻辑全部在后端**，不会被前端绕过。

> 输出是“异常行为风险线索”，不是作弊认定；误报/漏报都可能存在，必须人工复核。

## 2. 部署形态

| 场景 | 做法 | 适用 |
|---|---|---|
| 本机看效果 | 双击 `启动.bat`，在「工具」标签启动 Web 服务后访问 `http://127.0.0.1:8000/app/` | 开发、演示 |
| Linux 服务器 | 用 systemd 托管 uvicorn，见下方 unit 示例 | 正式内网/云服务器 |
| 容器 | `docker compose up -d --build` | 隔离环境、快速迁移 |
| 公网 | Nginx 终止 SSL，反代 HTTP + WebSocket，见 `deploy/nginx.conf` | 手机 H5 / 小程序必须 HTTPS/WSS |

### 2.1 Linux systemd 示例

```ini
[Unit]
Description=Exam Cheat Detect API
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/ai-lie-detector
Environment=EXAM_API_TOKEN=replace-with-a-long-random-token
Environment=EXAM_CORS_ORIGINS=https://exam.yourdomain.com
Environment=EXAM_WS_ORIGINS=https://exam.yourdomain.com
ExecStart=/opt/ai-lie-detector/.venv/bin/python -m uvicorn web.server:app --host 0.0.0.0 --port 8000
Restart=always
User=www-data

[Install]
WantedBy=multi-user.target
```

```bash
sudo cp deploy/nginx.conf /etc/nginx/conf.d/exam-detect.conf
sudo systemctl daemon-reload
sudo systemctl enable --now exam-detect
sudo nginx -t && sudo systemctl reload nginx
```

### 2.2 Docker

```bash
cp .env.example .env      # 按需修改 token / 域名
docker compose up -d --build
```

`docker-compose.yml` 已把 `output/` 和 `models/` 挂到宿主机，录像、报告、模型缓存不会随容器销毁。

## 3. 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `EXAM_API_TOKEN` | `exam-demo-token` | 全局 token，**只给服务端调用方**，不要写进浏览器代码 |
| `EXAM_CORS_ORIGINS` | `*` | 允许跨域的 Origin，逗号分隔；正式环境务必改成你的前端域名 |
| `EXAM_WS_ORIGINS` | 空 | WebSocket Origin 白名单，逗号分隔；空表示不校验 |
| `EXAM_TOKEN_TTL` | `7200` | 会话级短期 token 有效期（秒） |
| `EXAM_UPLOAD_ENDPOINT` | 空 | 配置后把录像/预警转发到你的业务系统 |

## 4. Token 时序（重要）

不要让别人项目的前端直接持有全局 token。推荐这样：

```text
你的项目后端  --(X-Exam-Token: 全局 token)-->  检测服务 /api/sessions
      <-- {session_id, token, ws_url, upload_url} --
      |  把 session_id + token 下发给当前考生前端
      v
考生前端  --(会话 token)-->  检测服务 WebSocket / 上传 / 分析 / 报告
```

- `/api/sessions` 返回的 `token` 是**会话级短期 token**，只绑定这一场考试。
- 会话 token 只能访问本会话的 `consent / events / videos / analyze / tasks / reports`，跨会话返回 403。
- WebSocket 的 `?token=` 同样校验会话归属。
- 全局 token 仍兼容旧脚本（也支持 `Authorization: Bearer <token>`），但不要下发到浏览器。

## 5. 外部网页 / H5 前端接入示例

前提：你项目后端已经按第 4 节拿到 `session_id / token / ws_url` 并下发给前端。

```js
const API = 'https://exam-api.yourdomain.com';
const WSS = API.replace(/^https/, 'wss');
const session = await fetch('/your-app/api/create-exam-session').then(r => r.json());
// session = { session_id, token, ws_url: '/ws/monitor/xxx?token=...' }

// 1) 授权摄像头（必须在 HTTPS 或 localhost 下）
const stream = await navigator.mediaDevices.getUserMedia({
  video: { width: 640, height: 480 }, audio: false
});
videoEl.srcObject = stream;

// 2) 实时推帧：约 6 fps 足够，后端按持续时间节流
const ws = new WebSocket(WSS + session.ws_url);
const cv = document.createElement('canvas');
cv.width = 640; cv.height = 480;
const ctx = cv.getContext('2d');
ws.onopen = () => {
  const timer = setInterval(() => {
    if (ws.readyState !== WebSocket.OPEN) return clearInterval(timer);
    ctx.drawImage(videoEl, 0, 0, 640, 480);
    ws.send(JSON.stringify({
      type: 'frame',
      ts: Date.now(),
      format: 'jpeg',
      image: cv.toDataURL('image/jpeg', 0.6)
    }));
  }, 160);
};
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.type === 'frame_result') {
    riskEl.textContent = m.risk;          // 0-100 风险线索
    levelEl.textContent = m.level;        // 低 / 中低 / 中高 / 高
    if (m.events && m.events.length) showEvents(m.events);
  }
};

// 3) 录像上传并分析（结束考试时）
const blob = await new Promise(res => {
  const chunks = [];
  const rec = new MediaRecorder(stream, { mimeType: 'video/webm' });
  rec.ondataavailable = e => chunks.push(e.data);
  rec.onstop = () => res(new Blob(chunks, { type: 'video/webm' }));
  rec.start(); setTimeout(() => rec.stop(), 30_000);
});
const fd = new FormData();
fd.append('file', blob, 'answer.webm');
const up = await fetch(`${API}/api/videos?session_id=${session.session_id}&token=${session.token}`, {
  method: 'POST', body: fd                  // 不要手动设 Content-Type
}).then(r => r.json());
const task = await fetch(`${API}/api/analyze`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'X-Exam-Token': session.token },
  body: JSON.stringify({ session_id: session.session_id, video_id: up.video_id })
}).then(r => r.json());

// 4) 轮询进度
const t = await fetch(API + task.status_url).then(r => r.json());
if (t.status === 'done') location.href = API + t.result.report_url;
```

跨域注意：

- `EXAM_CORS_ORIGINS` 必须包含你前端的 `https://xxx`（带协议和端口，不带路径）。
- 浏览器 WebSocket 不受 CORS 限制，但会带 `Origin`；如配置了 `EXAM_WS_ORIGINS` 必须匹配。
- 摄像头权限要求安全上下文：HTTPS 或 localhost；小程序要求配置合法域名。

## 6. 小程序接入要点

`cameraContext.onCameraFrame` 拿到的是 RGBA ArrayBuffer，不用转 JPEG，直接 base64 后按 `format:"rgba"` 推送：

```js
const camera = wx.createCameraContext();
const listener = camera.onCameraFrame(frame => {
  if (ws.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({
    type: 'frame',
    ts: Date.now(),
    format: 'rgba',
    width: frame.width,
    height: frame.height,
    image: wx.arrayBufferToBase64(frame.data)
  }));
});
listener.start();
```

完整封装见 `web/miniapp/api.js`，配置说明见 `web/miniapp/README.md`。需在小程序后台把 `wss://exam-api.yourdomain.com` 配为合法 socket 域名，`https://...` 配为 uploadFile / request 合法域名。

## 7. 验证

```bash
# 健康检查
curl http://127.0.0.1:8000/api/health

# 跨域预检（应返回 Access-Control-Allow-Origin）
curl -i -X OPTIONS http://127.0.0.1:8000/api/sessions \
  -H "Origin: https://exam.yourdomain.com" \
  -H "Access-Control-Request-Method: POST"

# 完整接口冒烟（会话、WS、上传、异步分析、报告）
.venv\Scripts\python -m tests.web_smoke

# 外部前端接入冒烟（CORS 白名单、会话 token、跨会话隔离、Bearer）
.venv\Scripts\python -m tests.external_client_smoke
```

## 8. 上线检查清单

- [ ] 用 HTTPS/WSS，不要裸 HTTP（否则浏览器/小程序不给摄像头权限）
- [ ] `EXAM_API_TOKEN` 换成随机长串，且只存在你的服务端
- [ ] `EXAM_CORS_ORIGINS` / `EXAM_WS_ORIGINS` 收窄到真实前端域名
- [ ] 前端只拿会话级短期 token，不拿全局 token
- [ ] 考试前明确告知并获得同意，`/consent` 只是留痕
- [ ] 设置录像与报告保留期限，到期清理 `output/`
- [ ] 预警必须人工复核，不做自动处分
