# 字幕自动生成、说话人分离与嘴动检测说明

## 一、三项能力现状

| 需求 | 状态 | 说明 |
|---|---|---|
| 视频无字幕自动配中文 | ✅ 已实现，默认开启 | faster-whisper 转写，强制简体中文 |
| 说话人分离（谁说了什么） | ✅ 新增，需开关 | 轻量声学聚类，无需 token；可选 pyannote 更准 |
| "唇语识别" | ⚠️ 只做降级版 | 检测谁在张嘴，**不能**看嘴型读出文字 |

---

## 二、无字幕自动配中文

**无需任何操作**：分析时如果找不到同名 `.srt` / `.vtt` 字幕，且视频有音轨，就自动用
faster-whisper 转写中文。GUI 的「语音识别」默认勾选，CLI 默认也会尝试。

验证记录（演示视频 `output/demo/statement.mp4`，36.5 秒，无字幕输入）：
```text
0.00- 6.50  上周五晚上八点左右,我在公司加班,大概到十点半才离开,
6.50-12.20  我走的时候办公室只剩我一个人,保安老张在门口直班,
12.20-20.00 然后我直接开车回家了,路上在便利店买了瓶水,那个,具体几点到家,
20.00-24.00 我记不太清了,好像是十一点多吧。
24.00-30.83 我没进过财务室,那份文件,我真的不知道是谁放在我桌上的。
30.83-37.03 反正我该说的都说了,可能有些细节,我一时想不起来。
```
模型 `small`/`tiny` 已缓存本地，离线可用。

---

## 三、说话人分离

### 为什么不是真"唇语"
中文唇语没有可靠的开源模型：同音字多、声调在嘴型上不可见。做出来准确率极低，
会误导判断。所以本项目的方案是：**用声音区分是谁在说，用嘴动辅助判断画面里谁在张嘴**。

### 两种模式

1. **轻量模式（默认，无需 token）** `liedetector/diarize.py`
   - 对每句转写提取 MFCC + 基频统计，做无监督聚类，标为 `SPEAKER_00/01/...`
   - 只区分"相对身份"，认不出真实姓名
   - 单人视频可能误分成 2 个说话人（声学波动），属正常现象，可用 `--speakers 1` 固定

2. **pyannote 模式（更准，需 HuggingFace token）**
   ```bash
   # 1. 去 https://huggingface.co/pyannote/speaker-diarization-3.1 接受协议
   # 2. 去 https://huggingface.co/settings/tokens 建一个 read token
   export HF_TOKEN=hf_xxxxxxxx
   export EXAM_USE_PYANNOTE=1
   python analyze_statement.py -v 视频.mp4 --diarize --hf-token $HF_TOKEN
   ```
   未配置 token 时自动用轻量模式，不会中断。

### 输出
- 报告中「转写/字幕原文」表格新增**说话人**列；
- 新增「说话人与嘴动分析」区块，显示每个说话人对应画面左/中/右侧的人；
- 结果 JSON / Python 返回值里 `cues[].speaker` 带标签。

---

## 四、嘴部动作检测

`liedetector/lipmotion.py`：
- 用 MediaPipe 多脸关键点检测每张脸的嘴部开合，计算说话动作占比；
- 跨帧按画面 x 位置跟踪多张脸，稳定分配 track ID；
- 输出"谁在张嘴"的辅助信号，并与说话人标签对应（如 `SPEAKER_00 → 画面左侧的人`）。

**边界**：这是"检测说话动作"，不是唇语转文字。考试场景里可辅助发现
"画面里第二个人在提示答案"，但必须人工复核。

---

## 五、怎么调用

### CLI
```bash
# 只自动生成中文字幕（默认行为，无需参数）
python analyze_statement.py -v 视频.mp4

# 加说话人分离
python analyze_statement.py -v 视频.mp4 --diarize

# 加说话人分离 + 嘴动检测，指定 2 人
python analyze_statement.py -v 视频.mp4 --diarize --lipmotion --speakers 2

# 用 pyannote 更准的版本
EXAM_USE_PYANNOTE=1 python analyze_statement.py -v 视频.mp4 --diarize --hf-token hf_xxx
```

### GUI
选项区新增「说话人分离」「嘴动检测」两个勾选框，默认关闭，勾选后开始分析即可。

### Python API
```python
from liedetector.pipeline import run_statement
out = run_statement("video.mp4", use_asr=True,
                    diarize=True, lipmotion=True, num_speakers=2)
for cue in out["cues"]:
    print(cue.start, cue.speaker, cue.text)
```

---

## 六、验证记录

- 无字幕中文转写：6 句 / 153 字，简体中文正常（见第二节）
- 词级时间戳：`word_timestamps=True` 可用，单字级 start/end 正常
- 轻量说话人分离：演示视频分出 2 个说话人，6 句字幕全部带上标签
- 嘴动检测：合成测试闭嘴 0.014 / 张嘴 0.147，阈值区分正确
- 完整流水线：`overall 37.9 / 中低`，报告含说话人区块
- CLI 新参数、GUI 构建、Web 接口冒烟测试均通过

## 七、免责声明

说话人分离和嘴动检测只提供**相对线索**，不识别真实身份，不能作为作弊认定依据。
必须人工复核，并遵守告知同意与隐私合规要求。
