# 项目进度快照（跨设备继续开发用）

> 这个文件是为了在公司 / 家里两台电脑之间快速恢复上下文。
> 每次收工前更新「当前状态」和「下一步」，回家后先让 WorkBuddy 读这个文件即可接着做。

## 一、项目定位

AI 考试异常行为检测系统（同时保留 AI 陈述可信度分析功能）。

- 技术栈：Python 3.12 + FastAPI + OpenCV + MediaPipe + Tkinter GUI。
- 核心原则：输出的是**异常行为风险线索**，不是作弊认定；必须人工复核，注意告知同意与隐私合规。
- 目标架构：Java 主业务系统（教育模块）负责考试流程与人工复核，Python 独立微服务负责检测，前端只负责授权、采帧、上传、展示。

## 二、已完成的功能

### 1. 陈述可信度分析（早期功能，保留）
- 画面链路：心率 rPPG、压力指数、眨眼、眉毛、嘴部、头动，个人基线校准。
- 多模态：画面 40% + 声音韵律 35% + 文字特征 25%，字幕或 faster-whisper ASR。
- CLI：`analyze_statement.py`；GUI：`gui.py`，「陈述分析」标签页。
- 输出：逐段分析过程、HTML 报告、时间线、通道卡片与指针仪表盘。

### 2. 考试异常行为检测（主线功能）
- 实时检测：人脸离席/遮挡、多人脸、转头、低头、视线偏离、长时间闭眼、突然移动、人脸变小。
- 规则带持续时间节流与异常值过滤，降低单帧误报。
- 桌面 GUI：`cheat_gui.py`，「考试检测」标签页；有「实时监控」和「录像分析 / 上报」两页。
- 录像分析：`cheatdetect/analysis.py`，输出 `report.html`、`result.json`、事件截图。
- 上报：默认本地归档 `output/cheat_upload/`；配置 `EXAM_UPLOAD_ENDPOINT` 后走 HTTP `/upload` + `/alert`。

### 3. Web / 小程序接口（独立部署形态）
- 后端：`web/server.py`，FastAPI，REST + WebSocket。
- 会话级短期 Token：全局 `EXAM_API_TOKEN` 只在服务端用；前端只拿会话 token，跨会话返回 403 / WS 4403。
- 可配置：`EXAM_CORS_ORIGINS`、`EXAM_WS_ORIGINS`、`EXAM_TOKEN_TTL`、`EXAM_UPLOAD_ENDPOINT`。
- H5 演示：`web/static/index.html`；小程序示例：`web/miniapp/api.js`。
- 部署：`Dockerfile`、`docker-compose.yml`、`deploy/nginx.conf`（HTTPS/WSS）、`.env.example`。
- 测试：`tests/web_smoke.py`、`tests/external_client_smoke.py`、`tests/camera_probe.py`，均通过。

### 4. 一体化窗口 + 回放/报告体验（新增）
- `app.py`：一体化主窗口，顶部标签切换「考试检测 / 陈述分析 / 工具」，双击 `启动.bat` 直接打开。
- `cheat_gui.py`、`gui.py` 改为可嵌入的 tk.Frame，保留各自 main() 独立运行能力。
- 修复陈述分析回放：`_seek_to(autoplay=True)` 未启动 `_tick()` 导致画面卡第一帧；新增「▶ 播放 / ❚❚ 暂停」按钮并同步状态；分析完成自动播放、数值随时间实时更新。
- 报告改为程序内弹窗（`liedetector/report_view.py` + tkinterweb），不再跳外部浏览器；保留「用浏览器打开」按钮。依赖加入 `tkinterweb>=4.25`。

### 5. 字幕/说话人增强
- 无字幕视频自动用 faster-whisper 转简体中文（默认开启，已验证）。
- `liedetector/diarize.py`：轻量说话人分离（MFCC+基频聚类，无需 token），可选 pyannote（需 HuggingFace token）。
- `liedetector/lipmotion.py`：多脸嘴动检测，判断谁在张嘴（非唇语转文字）。
- `liedetector/speaker_analysis.py`：把说话人标签写回字幕，并映射到画面左/中/右。
- CLI: `--diarize --lipmotion --speakers N --hf-token xxx`；GUI 新增两个勾选框；报告新增说话人列和分析区块。
- 说明文档：`docs/SPEAKER_AND_LIP.md`。

### 6. 对接文档
- `docs/WEB_API.md`：完整 REST / WebSocket 协议、错误码、上报协议。
- `docs/DEPLOY.md`：独立部署、跨域配置、第三方前端 JS 示例、小程序要点、上线检查清单。
- `docs/FRONTEND_JAVA_GUIDE.md`：给前端/Java 同事的纯说明版（前端调什么、Java 调 Python 的哪些接口、Webhook、人工复核表设计）。

## 三、启动方式

**统一入口：根目录 `启动.bat`，双击后打开一体化窗口，顶部标签点击切换**（考试检测 / 陈述分析 / 工具）。主程序 `app.py`，两个功能页为 `cheat_gui.py`、`gui.py` 的 Frame 类。

```bash
cd /d/AI/ai-lie-detector
# 桌面实时监控（推荐先试这个）
打开主窗口的「考试检测」标签

# Web 服务 + 浏览器 H5
「工具」标签点启动 Web 服务
浏览器打开 http://127.0.0.1:8000/app/

# 摄像头探测
.venv\Scripts\python -m tests.camera_probe

# 接口冒烟（需先启动 Web 服务）
.venv\Scripts\python -m tests.web_smoke
.venv\Scripts\python -m tests.external_client_smoke
```

依赖安装（换电脑后）：
```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
`models/face_landmarker.task` 首次运行会自动下载；`.venv` 不要同步，换机器重建。

## 四、当前状态 / 下一步

- 当前状态：功能与文档已完成，接口冒烟测试通过。
- 待验证：真实摄像头实时监控（公司主机通过远程控制连接时，本地摄像头可能没有重定向到主机；需在插摄像头的那台电脑上直接运行）。
- 下一步（如继续）：
  1. 在真实摄像头上跑一遍 作弊检测 GUI 的「实时监控」。
  2. Java 主系统接入：创建会话代理、Webhook 接收、复核表落地。
  3. 生产部署：HTTPS/WSS、Token 与 CORS 白名单收窄、数据保留期限。

## 五、两台电脑同步方案（GitHub）

**完整操作手册：`docs/GITHUB_SYNC.md`**（含建仓库、推送、回家克隆、常见问题）。

当前状态：已推送到 GitHub `https://github.com/chrismeng550/ai-lie-detector.git`，分支 `main`，
本地与 `origin/main` 同步。代理与凭证助手已配置，`auto_sync.py`（自动同步）已就位，统一在「工具」标签页操作。
公司改完代码在「工具」标签点同步；回家执行：
```bash
git clone https://github.com/chrismeng550/ai-lie-detector.git D:\AI\ai-lie-detector
cd /d/AI/ai-lie-detector
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
然后也在「工具」标签操作，开工前先 `git pull`。

### WorkBuddy 任务/对话
- 必须用**同一个账号**登录；任务记录是云端同步的。
- 回家找不到任务时：用左上角搜索（`Ctrl+K`）搜关键词；检查筛选条件（状态/日期）；看「系统设置 > 数据管理 > 已归档任务」。
- 任务可以置顶、放入分组，方便跨设备定位。
- 注意：分组关联的「本地文件夹」是**每台电脑各自设置**的，回家需要重新关联一次。

### 代码与文件（不会自动同步）
推荐 Git：
```bash
# 公司电脑（已有本地仓库）
git add .
git commit -m "更新进度"
git push

# 回家电脑（首次）
git clone <你的仓库地址> D:\AI\ai-lie-detector
# 以后每次开工先
git pull
```
没有远程仓库时，也可以把整个 `D:\AI\ai-lie-detector` 目录（排除 `.venv/`、`output/`）放网盘同步。

### 回家后恢复上下文
1. 同步代码到本机同一路径（建议固定 `D:\AI\ai-lie-detector`）。
2. 在同一个工作区/文件夹下打开 WorkBuddy。
3. 让它先读 `PROGRESS.md` 和 `docs/` 下的文档，即可从当前状态继续。
