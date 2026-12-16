# AI 陈述分析（"测谎仪"的诚实版）

> 输入一段**视频**（可带**语音**或**字幕**），输出：
> ① 逐段的**分析过程**（每 2 秒一行：画面 / 声音 / 文字 三路打分 + 触发依据）
> ② 整段的**可疑度**与结论
> ③ 一份可视化 HTML 报告
>
> **它不给"说谎 / 没说谎"的判决**——因为这个判决在科学上不成立。

---

## 一、先说清楚：视频能测谎吗？

| 问题 | 答案 |
|---|---|
| 能不能用视频+语音判断一个人是否说谎？ | **不能。** 没有任何可靠的科学依据。 |
| 那为什么还要做这个？ | 因为"紧张 / 回避"是可以测的，而它是访谈里真正有用的线索。 |
| 这个工具到底输出什么？ | 一个 0~100 的**可疑度**，配逐段证据，告诉你"哪一段值得再问一句"。 |

**为什么不能测谎：**

1. **说谎 ≠ 紧张。** 老练的说谎者很平静，说真话的人被质问时会紧张。二者没有稳定映射。
2. **准确率接近抛硬币。** 元分析（Bond & DePaulo, 2006；Hartwig & Bond, 2014）显示人类识谎准确率约 **54%**。
3. **微表情理论没能复现。** Ekman 的结论在后续重复实验中效果大幅缩水。
4. **测谎仪也不行。** 美国国家科学院 2003 年报告认为 polygraph "远高于随机但远未可靠"，我国司法同样不承认其证据效力。

所以本工具只做三件事：**测准信号 → 说清依据 → 不越界下结论**。

---

## 二、五种用法

### 模式 A：图形界面（看效果，推荐）

双击 `run_gui.bat`，或运行：

```bash
.venv\Scripts\python gui.py
```

操作步骤：

1. 点「选择视频」；如有同名 `.srt` / `.vtt` 字幕会自动带入，也可点「选字幕」手动指定。
2. 点「开始分析」，视频区会覆盖显示 8 个步骤的实时进度面板。
3. 分析完成后自动进入回放：
   - 下方三张卡片分别显示**画面 / 声音 / 文字**的实时分数；
   - 右侧指针仪表显示**综合可疑度**；
   - 时间轴色块可点击跳转，空格播放/暂停，左右键 ±2 秒；
   - 画面上会叠加人脸关键点网格。
4. 点「打开报告」查看完整 HTML 报告。

### 模式 B：考试异常行为检测（实时监控 / 录像上报）

双击 `run_cheat_gui.bat`，或运行：

```bash
.venv\Scripts\python cheat_gui.py
```

**场景 1：实时监控**
- 点「开始监控」打开摄像头，实时显示风险指针、姿态/视线线索和预警事件。
- 点「开始录像」后按设定时长（默认 300 秒）自动分段存到 `output/cheat_record/`。
- 严重事件自动截图；勾选「预警自动上报」后写入本地告警目录或发送到 HTTP 接口。

**场景 2：录像分析 + 自动上报**
- 点「用最近录像」或手动选择视频，再点「开始分析」。
- 分析完生成 `report.html`、`result.json` 和事件截图。
- 勾选「分析后自动上传」可上传录像并推送预警；也可点「上传并上报」手动补发。

**上报接口**
- 接口留空：全部归档到 `output/cheat_upload/YYYYMMDD/`。
- 填写 endpoint 后启用 HTTP：
  - `POST /upload`：multipart 上传录像 + meta
  - `POST /alert`：JSON 预警
  - 可选 Token 通过 `Authorization: Bearer <token>` 发送。

**检测线索**：人脸离席/遮挡、画面多人、持续低头/仰头、头部明显转向、视线偏离、长时间闭眼、突然大幅移动、人脸变小（远离摄像头）。

**边界**：这是异常行为线索，不是作弊认定；误报和漏报都可能存在，必须人工复核，并遵守隐私告知与同意要求。

### 模式 C：Web / 小程序接口（手机端考试）

双击 `run_web.bat`，或运行：

```bash
.venv\Scripts\python -m uvicorn web.server:app --host 0.0.0.0 --port 8000
```

- H5 演示页：<http://127.0.0.1:8000/app/>
- 完整接口文档：`docs/WEB_API.md`
- 独立部署 + 第三方前端接入：`docs/DEPLOY.md`
- 小程序示例：`web/miniapp/`
- 容器部署：`Dockerfile`、`docker-compose.yml`、`deploy/nginx.conf`

这个服务可独立部署，**其他项目的前端只要能 HTTPS 访问即可调用**：用你自己的服务端调 `/api/sessions` 换取会话级短期 token，再下发给考生前端；前端只拿会话 token，不接触全局 `EXAM_API_TOKEN`。跨域白名单、WebSocket Origin 白名单和 token 有效期可通过环境变量配置，详见 `docs/DEPLOY.md`。

前端负责**摄像头授权、实时采帧、录像上传和结果展示**；后端负责检测、风险评分、事件、报告与预警上报。

| 能力 | 接口 |
|---|---|
| 创建考试会话 | `POST /api/sessions` |
| 授权留痕 | `POST /api/sessions/{sid}/consent` |
| 实时帧检测 | `WS /ws/monitor/{sid}?token=...` |
| 录像上传 | `POST /api/videos?session_id={sid}` |
| 异步分析 | `POST /api/analyze` |
| 进度/结果 | `GET /api/tasks/{task_id}` |
| HTML 报告 | `GET /api/reports/{task_id}` |

WebSocket 支持两种帧格式：H5 用 `format:"jpeg"` 传 base64 JPEG；小程序用 `format:"rgba"` 直接传 `cameraContext.onCameraFrame` 的 RGBA ArrayBuffer。建议 5–10 fps。

正式部署必须 HTTPS/WSS，并用自己的账号体系替换演示 Token。

### 模式 D：整段视频多模态分析（推荐）

**最省事的方式：把视频文件直接拖到 `run_statement.bat` 上。**
如果视频旁边有同名的 `.srt` / `.vtt` 字幕，会自动拿来用；没有就自己听。

命令行方式：

```bash
# 有字幕文件
.venv\Scripts\python analyze_statement.py -v 视频.mp4 -s 字幕.srt

# 没有字幕，让它自己听（需要先装 faster-whisper）
.venv\Scripts\python analyze_statement.py -v 视频.mp4 --asr --asr-model small

# 每 2 秒一段，指定输出目录
.venv\Scripts\python analyze_statement.py -v 视频.mp4 -s 字幕.srt --window 2 -o output/run1
```

运行时会实时显示这样的分析过程：

```
 多模态陈述可信度分析
 ────────────────────────────────────────────────
 总进度  ████████████░░░░░░░░░░░░   52%

 ✓ 1·读取视频             36.5s · 640×480 · 有音轨
 ✓ 2·抽取音轨             16kHz 单声道 · 36.5s
 \ 3·画面分析              58%  已处理 21.2s / 36.5s
 ○ 4·语音韵律             —
 ○ 5·语音/字幕            —
 ○ 6·文本特征             —
 ○ 7·融合判定             —
 ○ 8·生成报告             —
```

跑完在终端直接打印逐段结论，并生成 `report.html`。

### 模式 E：只看画面（原来的压力监测）

```bash
.venv\Scripts\python main.py                  # 摄像头
.venv\Scripts\python main.py -s 视频.mp4      # 视频文件
```

### 一键体验（不需要自己准备素材）

```bash
.venv\Scripts\python tests\make_statement_demo.py     # 合成一段带中文语音的演示视频
.venv\Scripts\python analyze_statement.py -v output\demo\statement.mp4 -s output\demo\statement.srt
```

---

## 三、三路信号到底测了什么

| 通道 | 指标 | 怎么来的 | 可信度 |
|---|---|---|---|
| **画面 40%** | 心率 / HRV | rPPG：额头皮肤颜色的周期性变化（POS 算法） | ★★★☆ 有真实生理依据 |
| | 眨眼、扬眉、皱眉、抿嘴、面部不对称 | 478 个人脸关键点的几何关系（FACS 近似） | ★★☆ |
| | 头部晃动、面部微动 | 6 点 solvePnP + 帧间位移 | ★★★ |
| **声音 35%** | 基频 F0 均值/波动/音域 | 自相关法逐帧估基频 | ★★★ |
| | 音高抖动 jitter、响度抖动 shimmer | 相邻周期/幅度扰动 | ★★★ |
| | 停顿占比、停顿次数、语速 | 能量门限 + 包络峰值计数 | ★★★ |
| **文字 25%** | 第一人称密度、否定词、模糊限制词、细节数量、词汇多样性、自我修正 | 中文词表统计（LIWC 那一类） | ★☆ 效应量很小 |

**关键设计：**

- **画面**用**个人基线**（前若干秒当作这个人的平静状态），因为每个人心率、眨眼率差别巨大。
- **声音**用**片内相对水平**（跟自己这段话的平均比），避免被音色、麦克风、性别带偏。
- **文字**用**人群先验**，因为没有个人语料。
- 缺哪一路就按剩余权重归一，报告里会注明。

---

## 四、输出

```
output/stmt_时间戳/
├── report.html        # 单文件报告：结论卡 + 时间线 + 逐段分析过程 + 特征明细
├── timeline.png       # 三路信号时间线
├── audio.wav          # 抽出来的音轨
└── annotated.mp4      # 带叠加层的视频（加 --annotate 才有）
```

报告里的**逐段分析过程表**长这样（每 2 秒一行）：

| # | 时间段 | 画面 | 声音 | 文字 | 综合 | 判断依据 |
|---|---|---|---|---|---|---|
| 1 | 0.0–2.0s | — | 21 | 30 | 24 | 声音：声音抖动；措辞：模糊限制词偏多 |
| … | | | | | | |
| 15 | 28.0–30.0s | 49 | 25 | 33 | 38 | 声音：响度不稳；措辞：否定词偏多 |
| 16 | 30.0–32.0s | 42 | 48 | 64 | 50 | 声音：停顿偏多；措辞：模糊限制词偏多 |

色块越红＝该路偏离越远。第一段是"基线校准期"，画面不给分（避免用人群先验误导）。

**结论的算法：** `可疑度 = 0.5×段均值 + 0.5×90分位`，
既看整体水平，也看"最紧张的那一小段"，避免 10 分钟的陈述里 10 秒的异常被平均掉。

等级：`<35 低` / `35–55 中低` / `55–70 中高` / `>70 高`。

---

## 五、算法流程

```
视频文件
  │
  ├─ ffmpeg（imageio 自带）──> 16kHz 单声道 wav
  │        │
  │        ├─ 自相关逐帧估 F0 ──> 音高波动 / 抖动 / 音域 / 漂移
  │        ├─ 能量包络 ────────> 停顿占比 / 语速（音节率）
  │        └─ Whisper（可选）──> 文字 ──> 语言特征
  │
  └─ MediaPipe FaceLandmarker ──> 478 关键点
           ├─ 眼部 6 点 ──> EAR ──> 眨眼
           ├─ 眉/嘴 8 点 ──> 扬眉 / 皱眉 / 抿嘴
           ├─ 左右对称 ────> 面部不对称
           ├─ solvePnP ────> 头姿 ──> 晃动速度
           └─ 额头 ROI RGB ─> POS ─> 带通 ─> FFT ──> 心率 / HRV
                          │
                          ▼
        三路各自标准化 ──> 加权融合（40/35/25）──> 逐段可疑度
                          │
                          ▼
              段均值 + 90分位 ──> 总可疑度 + 结论 + 重点片段
```

---

## 六、参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `-v/--video` | 必填 | 视频路径（mp4/mov/mkv 都行） |
| `-s/--subtitle` | 无 | 字幕文件 .srt/.vtt/.txt |
| `--asr / --no-asr` | 自动 | 没有字幕且有音轨时自动尝试语音识别 |
| `--asr-model` | `small` | `tiny/base/small/medium`，越大越准越慢 |
| `--window` | `2.0` | 分析窗口秒数（10 秒视频≈5 段） |
| `--calib` | `8.0` | 画面基线校准秒数，短片段自动缩到 25% 时长 |
| `--annotate` | 关 | 额外输出带叠加层的视频 |
| `--no-ui` | 关 | 关闭实时面板，只打日志 |

---

## 七、目录结构

```
ai-lie-detector/
├── main.py                     # 模式E：纯画面压力监测
├── analyze_statement.py        # 模式D：多模态陈述分析（CLI 入口）
├── gui.py                      # 模式A：陈述分析图形界面
├── run_gui.bat                 # 双击启动陈述分析 GUI（模式A）
├── cheat_gui.py                # 模式B：考试异常行为检测 GUI
├── run_cheat_gui.bat           # 双击启动作弊检测 GUI（模式B）
├── run_web.bat                 # 双击启动 Web / 小程序后端（模式C）
├── run.bat                     # Windows 一键运行（模式E）
├── run_statement.bat           # 拖视频进去就分析（模式D）
├── requirements.txt
├── .env.example                # 独立部署环境变量示例
├── Dockerfile                  # 容器化部署
├── docker-compose.yml          # 容器编排（数据卷持久化）
├── models/
│   ├── face_landmarker.task    # 人脸关键点模型（首次自动下载）
│   └── whisper/                # 语音识别模型缓存（可选）
├── liedetector/
│   ├── config.py               # 画面分析的参数与权重
│   ├── face.py                 # MediaPipe 封装 + 头姿解算
│   ├── features.py             # 面部几何特征 + 额头 ROI
│   ├── rppg.py                 # POS 算法、心率/HRV
│   ├── fusion.py               # 画面：个人基线 + 加权融合
│   ├── analyzer.py             # 画面分析主流水线
│   ├── overlay.py              # 视频叠加层（中文渲染）
│   ├── report.py               # 模式E 的 HTML 报告
│   ├── audio.py                # ffmpeg 抽音轨、读写 wav
│   ├── prosody.py              # 基频/能量/停顿/语速
│   ├── asr.py                  # faster-whisper 封装（可选）
│   ├── subtitle.py             # srt/vtt/txt 解析
│   ├── textfeat.py             # 中文语言特征
│   ├── multimodal.py           # 三路融合 + 逐段窗口
│   ├── progress.py             # 终端实时进度面板
│   ├── pipeline.py             # GUI / CLI 共用流水线
│   ├── gui_widgets.py          # 自绘仪表、通道卡片、时间轴
│   └── statement_report.py     # 模式D 的 HTML 报告
├── cheatdetect/
│   ├── core.py                 # 风险引擎：姿态/视线/离席/多人脸等规则
│   ├── camera.py               # 摄像头采集 + 分段录像
│   ├── analysis.py             # 录像分析流水线
│   ├── report.py               # 预警 HTML / JSON 报告
│   └── uploader.py             # 本地归档 / HTTP 上传 + 预警上报
├── web/
│   ├── server.py               # FastAPI：REST + WebSocket 接口
│   ├── static/index.html       # 手机端 H5 演示页
│   └── miniapp/                # 小程序对接示例
├── deploy/
│   └── nginx.conf              # HTTPS / WSS 反向代理示例
├── docs/
│   ├── WEB_API.md              # 完整接口协议文档
│   ├── SPEAKER_AND_LIP.md      # 字幕自动生成/说话人分离/嘴动检测说明
│   ├── DEPLOY.md               # 独立部署与第三方前端接入指南
│   └── FRONTEND_JAVA_GUIDE.md  # 前端/Java业务系统对接说明（纯文本无代码版）
├── tests/
│   ├── selftest.py             # 画面链路自检（已知心率）
│   ├── make_statement_demo.py  # 生成带中文语音的演示视频
│   ├── panel_preview.py        # 进度面板样式预览
│   ├── gui_smoke.py            # 陈述分析 GUI 冒烟测试
│   ├── cheat_gui_smoke.py      # 作弊检测 GUI 冒烟测试
│   ├── web_smoke.py            # Web 接口冒烟测试（需先启动服务）
│   └── win_capture.py          # Windows 窗口截图工具
└── output/
```

---

## 八、安装

```bash
# 基础（画面 + 语音韵律 + 字幕）
pip install -r requirements.txt

# 可选：让程序自己听（语音转文字）
pip install faster-whisper
```

`faster-whisper` 首次使用会下载模型（tiny≈75MB / base≈145MB / small≈484MB），
国内网络会自动走 `hf-mirror.com`。

---

## 九、常见问题

**Q：语音识别出来的字有错怎么办？**
A：`tiny/base` 中文准确率一般，正式用请上 `--asr-model small` 或 `medium`。
更稳的做法是**自己准备字幕文件**（`-s 字幕.srt`），文本通道直接用人工校对过的稿子。

**Q：10 秒的短片能分析吗？**
A：能。窗口会自动变成 5 段左右，校准期缩到 2.5 秒。
但 rPPG 测心率需要 8 秒滑动窗口，太短的片子心率会是空的，画面通道只靠面部动作。

**Q：为什么我的可疑度一直很低？**
A：说明这段陈述里没有出现明显的紧张/回避模式。这是**正常**结果，不是程序坏了。
这个工具的价值在于"筛出异常片段"，而不是"给每个人都打个高分"。

**Q：能不能直接输出"他说谎了"？**
A：不能，也不会做。任何给你这种确定答案的产品，都是在骗你。

**Q：能识别情绪吗？**
A：不能可靠识别。面部动作单元 ≠ 情绪，同一个表情在不同情境下含义完全不同。

---

## 十、如果真想做得更准

这个项目是"信号可视化 + 线索提示"，不是科研级测量。要往科研方向走：

1. **公开数据集 + 标注**：SEMAINE、AMIGOS、Real-life Trial 等。
2. **留一被试交叉验证（LOSO）**：绝不能同一个人既训练又测试。
3. **多模态 + 上下文**：单靠 30 秒视频的上限很低，事实核查才是真正的解法。
4. **诚实报告**：给置信区间和失败案例，而不是一个漂亮的百分比。

---

## 十一、免责声明

本程序仅用于**教学、科研与信号可视化演示**。

- 输出结果**不构成任何测谎结论**，不具备任何证明力。
- **禁止**用于招聘筛选、司法调查、保险核保、医疗诊断、信用评估等任何对他人产生实际影响的决策。
- 人脸与语音属于个人敏感信息，请确保你拥有合法授权，遵守《个人信息保护法》《数据安全法》等法律法规。
- 使用本程序产生的任何后果由使用者自行承担。
- 考试异常行为检测同样只提供风险线索，不得作为作弊认定或处分依据；部署前需完成告知同意、最小化采集与合规评估。
