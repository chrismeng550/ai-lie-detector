"""三路信号融合：画面压力 + 语音韵律 + 文本特征 -> 逐段可疑度。

输出两个层级：
    * 每 2 秒一个窗口的"分析过程"（报告里的那张逐段表就是它）
    * 整段的综合可疑度与结论

再说一次：这里算的是"表述可疑程度"，不是"说谎概率"。
三路信号同时异常只说明这个人紧张且表达回避，紧张的原因可能是任何事。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from .prosody import Prosody
from .subtitle import Cue
from . import textfeat

# 语音韵律：先验 (均值, 尺度, 方向)
PROSODY_SPEC = {
    "pause_ratio": (0.25, 0.15, +1),
    "f0_std": (28.0, 12.0, +1),
    "speech_rate": (5.0, 1.8, 0),
    "f0_jitter": (0.025, 0.015, +1),
    "f0_range": (60.0, 30.0, +1),
    "shimmer": (0.12, 0.06, +1),
    "f0_slope": (0.0, 5.0, +1),
}
PROSODY_W = {"pause_ratio": 0.20, "f0_std": 0.20, "speech_rate": 0.18,
             "f0_jitter": 0.15, "f0_range": 0.10, "shimmer": 0.10, "f0_slope": 0.07}

PROSODY_CN = {"pause_ratio": "停顿偏多", "f0_std": "音高波动大", "speech_rate": "语速异常",
              "f0_jitter": "声音抖动", "f0_range": "音域过宽", "shimmer": "响度不稳",
              "f0_slope": "音高上飘"}

VISUAL_CN = {"hr": "心率升高", "hrv": "心率变异性下降", "blink_rate": "眨眼异常",
             "ear": "眼睑开合异常", "brow_raise": "扬眉", "brow_furrow": "皱眉",
             "mouth_press": "抿嘴", "asymmetry": "面部不对称",
             "head_motion": "头部晃动", "motion_energy": "面部微动"}

LEVELS = [
    (35, "低", "未发现明显的紧张或回避特征"),
    (55, "中低", "存在轻度紧张特征，属于正常范围"),
    (70, "中高", "紧张与回避特征较明显，建议结合内容本身核实"),
    (101, "高", "多项指标同时异常，表述呈现出较强的回避/紧张模式"),
]

WEIGHTS = {"visual": 0.40, "prosody": 0.35, "text": 0.25}


def _prosody_scores(windows_feats: List[Dict[str, float]]):
    """按"这个人自己在这段话里的平均水平"做标准化，避免被音色/录音设备带偏。

    先用全片各窗口的中位数当基线，再用 MAD 估波动尺度；窗口太少时退回人群先验。
    """
    n = len(windows_feats)
    stats: Dict[str, tuple] = {}
    for k, (mu, sd, _d) in PROSODY_SPEC.items():
        vals = [w[k] for w in windows_feats if k in w and np.isfinite(w[k])]
        if len(vals) >= 3:
            arr = np.asarray(vals, dtype=float)
            med = float(np.median(arr))
            mad = float(np.median(np.abs(arr - med))) * 1.4826
            sigma = max(mad, sd * 0.5)
        else:
            med, sigma = mu, sd
        stats[k] = (med, sigma)

    scores: List[float] = []
    contribs: List[Dict[str, float]] = []
    for w in windows_feats:
        acc = wsum = 0.0
        contrib: Dict[str, float] = {}
        for k, (_mu, _sd, direction) in PROSODY_SPEC.items():
            if k not in w or not np.isfinite(w[k]):
                continue
            med, sigma = stats[k]
            zz = (w[k] - med) / max(sigma, 1e-6)
            if direction < 0:
                zz = -zz
            elif direction == 0:
                zz = abs(zz)
            zz = float(np.clip(zz, -3.0, 3.0))
            val = abs(zz) if direction == 0 else max(zz, 0.0)
            acc += PROSODY_W[k] * val
            wsum += PROSODY_W[k]
            contrib[k] = PROSODY_W[k] * val
        if wsum == 0:
            scores.append(float("nan"))
            contribs.append({})
            continue
        raw = acc / wsum
        scores.append(float(100.0 / (1.0 + np.exp(-2.0 * (raw - 1.0)))))
        total = sum(contrib.values()) + 1e-9
        contribs.append({k: v / total for k, v in contrib.items()})

    # 2 秒窗口的韵律本身抖动大，做一次 3 窗平滑，压掉单窗尖峰
    if len(scores) >= 3:
        sm = list(scores)
        for i in range(1, len(scores) - 1):
            sm[i] = 0.25 * scores[i - 1] + 0.5 * scores[i] + 0.25 * scores[i + 1]
        scores = sm
    return scores, contribs


@dataclass
class Window:
    """开发者：Mengxc"""
    t0: float
    t1: float
    visual: Optional[float] = None
    prosody: Optional[float] = None
    text: Optional[float] = None
    score: float = 0.0
    warming: bool = False
    reasons: List[str] = field(default_factory=list)
    contrib: Dict[str, float] = field(default_factory=dict)
    text_snippet: str = ""

    @property
    def dur(self) -> float:
        return max(self.t1 - self.t0, 1e-6)

    @property
    def label(self) -> str:
        return f"{self.t0:.1f}–{self.t1:.1f}s"


@dataclass
class StatementResult:
    """开发者：Mengxc"""
    windows: List[Window]
    overall: float
    level: str
    verdict: str
    confidence: float
    channel_means: Dict[str, float]
    top_reasons: List[str]
    text_overall: Optional[textfeat.TextScore]
    prosody_features: Dict[str, float]
    visual_summary: Dict
    hot: List[Dict] = field(default_factory=list)
    mean_score: float = 0.0
    meta: Dict = field(default_factory=dict)


def _cue_text_scores(cues: List[Cue]) -> List[textfeat.TextScore]:
    """逐句打分：一句话的字数足够，比按 2 秒切碎稳定得多。"""
    out = []
    for c in cues:
        if len(c.text) >= 12:
            out.append(textfeat.score(textfeat.analyze_text(c.text)))
        else:
            out.append(textfeat.TextScore(score=float("nan"), raw=float("nan")))
    return out


def _window_text_score(cues: List[Cue], cue_scores: List[textfeat.TextScore],
                       t0: float, t1: float):
    """窗口内按重叠时长加权，取所覆盖句子的文本分。"""
    acc = wsum = 0.0
    snippet = ""
    for c, ts in zip(cues, cue_scores):
        ov = min(c.end, t1) - max(c.start, t0)
        if ov > 0 and np.isfinite(ts.score):
            acc += ov * ts.score
            wsum += ov
            if len(c.text) > len(snippet):
                snippet = c.text
    if wsum <= 0:
        return None, "", None
    return acc / wsum, snippet, max(
        (ts for c, ts in zip(cues, cue_scores) if min(c.end, t1) - max(c.start, t0) > 0
         and np.isfinite(ts.score)), key=lambda x: x.score, default=None)


def fuse(visual_series: List[Dict], prosody: Optional[Prosody], cues: List[Cue],
         duration: float, window: float = 2.0, calib: float = 8.0,
         visual_summary: Optional[Dict] = None,
         meta: Optional[Dict] = None) -> StatementResult:
    duration = max(duration, 0.1)
    n = max(int(np.ceil(duration / window)), 1)
    spans = [(i * window, min((i + 1) * window, duration)) for i in range(n)]
    # 末尾不足半窗就并进上一段，避免出现 0.1 秒的碎片
    if len(spans) > 1 and spans[-1][1] - spans[-1][0] < window * 0.5:
        spans[-2] = (spans[-2][0], spans[-1][1])
        spans.pop()

    cue_scores = _cue_text_scores(cues)

    # 先取所有窗口的韵律原始特征，再统一做片内标准化
    praw: List[Dict[str, float]] = []
    for t0, t1 in spans:
        praw.append(prosody.window(t0, t1) if prosody is not None else {})
    pscores, pcontribs = (_prosody_scores(praw) if prosody is not None
                          else ([float("nan")] * n, [{} for _ in range(n)]))

    windows: List[Window] = []
    for i, (t0, t1) in enumerate(spans):
        w = Window(t0=t0, t1=t1, warming=(t1 <= calib))

        # ---- 画面（校准期内不给分，避免用人群先验误导） ----
        if not w.warming:
            seg = [r["score"] for r in visual_series
                   if t0 <= r.get("t", -1) < t1 and r.get("score") is not None and r.get("face")]
            if seg:
                w.visual = float(np.mean(seg))

        # ---- 语音 ----
        if prosody is not None and np.isfinite(pscores[i]):
            w.prosody = pscores[i]
            for k, v in sorted(pcontribs[i].items(), key=lambda kv: -kv[1])[:2]:
                if v > 0.20:
                    w.reasons.append(f"声音：{PROSODY_CN.get(k, k)}")

        # ---- 文本 ----
        txt_score, snippet, best_ts = _window_text_score(cues, cue_scores, t0, t1)
        if txt_score is not None:
            w.text = txt_score
            w.text_snippet = snippet[:60]
            if best_ts is not None:
                for k, v in sorted(best_ts.contrib.items(), key=lambda kv: -kv[1])[:1]:
                    if v > 0.30:
                        w.reasons.append(f"措辞：{textfeat.FACTOR_CN.get(k, k)}")

        # ---- 融合 ----
        parts = {"visual": w.visual, "prosody": w.prosody, "text": w.text}
        acc = wsum = 0.0
        for k, v in parts.items():
            if v is not None and np.isfinite(v):
                acc += WEIGHTS[k] * v
                wsum += WEIGHTS[k]
                w.contrib[k] = WEIGHTS[k]
        w.score = acc / wsum if wsum > 0 else 0.0
        total = sum(w.contrib.values()) + 1e-9
        w.contrib = {k: v / total for k, v in w.contrib.items()}
        windows.append(w)

    # ---- 整体 ----
    stable = [w for w in windows if not w.warming] or windows
    ws = np.array([w.score for w in stable], dtype=float)
    ds = np.array([w.dur for w in stable], dtype=float)
    mean_score = float(np.average(ws, weights=ds)) if ws.size else 0.0
    # 只看均值会把"只有某一段明显异常"的情况平均掉，所以再混入 90 分位
    p90 = float(np.percentile(ws, 90)) if ws.size >= 3 else mean_score
    overall = 0.5 * mean_score + 0.5 * p90

    # 重点片段：既要绝对上偏高，又要明显高于这个人自己的平均水平
    mu = float(ws.mean()) if ws.size else 0.0
    sd = float(ws.std()) if ws.size else 0.0
    thr_hot = max(50.0, mu + 0.8 * sd)
    hot = []
    cur = None
    for w in stable:
        if w.score >= thr_hot:
            cur = {"start": w.t0, "end": w.t1, "peak": w.score} if cur is None else \
                {"start": cur["start"], "end": w.t1, "peak": max(cur["peak"], w.score)}
        elif cur is not None:
            if cur["end"] - cur["start"] >= 3.0:
                hot.append(cur)
            cur = None
    if cur is not None and cur["end"] - cur["start"] >= 3.0:
        hot.append(cur)

    ch = {}
    for k in ("visual", "prosody", "text"):
        vals = [(w.dur, getattr(w, k)) for w in stable if getattr(w, k) is not None]
        if vals:
            ch[k] = float(np.average([v for _, v in vals], weights=[d for d, _ in vals]))

    # 结论等级
    level, verdict = "低", LEVELS[0][2]
    for th, lv, vd in LEVELS:
        if overall < th:
            level, verdict = lv, vd
            break
    if hot:
        spans = "、".join(f"{h['start']:.0f}–{h['end']:.0f}s" for h in hot[:3])
        verdict += f"；其中 {spans} 段信号明显升高，建议重点复核这一段的内容"
    else:
        # 没有持续高位，但前后段差异大，也值得指出
        k = max(int(len(stable) * 0.3), 1)
        head_m = float(np.mean([w.score for w in stable[:k]]))
        tail_m = float(np.mean([w.score for w in stable[-k:]]))
        if tail_m - head_m >= 12:
            verdict += (f"；后段（约 {stable[-k].t0:.0f}s 之后）比前段明显升高"
                        f"（{head_m:.0f} → {tail_m:.0f}），可重点复核该部分")

    # 置信度：三路齐全 + 时长足够 + 文本量足够
    have = len(ch)
    conf = 0.45 * (have / 3.0)
    conf += 0.25 * min(duration / 30.0, 1.0)
    if "text" in ch:
        conf += 0.20 * min(len(" ".join(c.text for c in cues)) / 120.0, 1.0)
    else:
        conf += 0.05
    conf += 0.10 * min(len(stable) / 5.0, 1.0)
    confidence = float(np.clip(conf, 0.0, 0.95))

    # 主要依据：把各通道最突出的因子汇总
    top: List[str] = []
    worst = max(stable, key=lambda w: w.score) if stable else None
    if worst is not None:
        top.append(f"峰值出现在 {worst.label}（{worst.score:.0f} 分）")
        top.extend(worst.reasons[:2])
    if "prosody" in ch:
        top.append(f"语音紧张均值 {ch['prosody']:.0f} 分")
    if "text" in ch:
        top.append(f"文本可疑均值 {ch['text']:.0f} 分")
    if "visual" in ch:
        top.append(f"画面压力均值 {ch['visual']:.0f} 分")

    text_overall = None
    if cues:
        all_text = " ".join(c.text for c in cues)
        if len(all_text) >= 8:
            text_overall = textfeat.score(textfeat.analyze_text(all_text))

    return StatementResult(
        windows=windows, overall=overall, level=level, verdict=verdict,
        confidence=confidence, channel_means=ch, top_reasons=top,
        text_overall=text_overall,
        prosody_features=(prosody.features if prosody else {}),
        visual_summary=(visual_summary or {}),
        hot=hot, mean_score=mean_score,
        meta=meta or {},
    )
