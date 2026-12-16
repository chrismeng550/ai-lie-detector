"""文本语言特征：不判断"说的对不对"，只看"表述方式"。

用的都是谎言心理学文献里反复出现过的语言学线索
（Newman et al., 2003 的 LIWC 研究那一类）：
    第一人称减少、否定词增多、细节/数量词减少、模糊限制词增多、
    填充词增多、词汇多样性下降、自我修正增多。

这些线索单独看的效应量都很小（d≈0.1~0.3），只能作为三路信号里的一路。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

LEX = {
    "first_person": ["我们", "咱们", "我", "俺"],
    "negation": ["没有", "不是", "不会", "不能", "不要", "不", "没", "别", "未", "无", "非"],
    "certainty": ["肯定", "一定", "绝对", "必须", "当然", "毫无疑问", "确实", "就是", "反正"],
    "hedge": ["可能", "大概", "好像", "似乎", "应该", "也许", "或许", "差不多",
              "估计", "感觉", "记不清", "不太确定", "应该是"],
    "emotion": ["害怕", "紧张", "担心", "生气", "难过", "高兴", "喜欢", "讨厌",
                "烦", "慌", "急", "怕", "累"],
    "filler": ["那个", "这个", "然后", "就是", "其实", "反正", "呃", "嗯", "啊", "就是说"],
    "causal": ["因为", "所以", "由于", "因此", "导致", "结果"],
    "self_correction": ["不对", "说错", "应该是", "准确说", "更正", "我重新说", "等一下"],
    "time_detail": ["年", "月", "日", "号", "点", "分钟", "小时", "昨天", "今天",
                    "前天", "早上", "中午", "晚上", "下午", "上周", "周末"],
}
_NUM_RE = re.compile(r"\d+|[一二三四五六七八九十百千万两半]+")
_PUNCT = re.compile(r"[\s，。！？、；：“”‘’（）,.!?;:\"'()\-—…]+")

# 特征 -> (先验均值, 先验尺度, 方向)  方向: +1 越大越可疑, -1 越小越可疑, 0 双向
SPEC = {
    "first_person": (4.5, 2.2, -1),
    "negation": (1.8, 1.1, +1),
    "certainty": (0.6, 0.8, 0),
    "hedge": (1.2, 1.1, +1),
    "filler": (1.5, 1.3, +1),
    "detail": (2.0, 1.6, -1),
    "diversity": (0.62, 0.10, -1),
    "self_correction": (0.15, 0.40, +1),
}
WEIGHTS = {
    "hedge": 0.18, "detail": 0.18, "first_person": 0.15, "negation": 0.12,
    "filler": 0.12, "diversity": 0.10, "certainty": 0.08, "self_correction": 0.07,
}


def _count(text: str, words: List[str]) -> int:
    n = 0
    for w in words:
        n += text.count(w)
    return n


def analyze_text(text: str) -> Dict[str, float]:
    """把一段中文文本变成可比较的数值特征（频次类统一按每百字归一）。"""
    clean = _PUNCT.sub("", text)
    n_chars = max(len(clean), 1)
    per100 = 100.0 / n_chars

    feats: Dict[str, float] = {}
    for k, words in LEX.items():
        if k in ("time_detail", "causal"):
            continue
        feats[k] = _count(text, words) * per100

    # 细节密度 = (数字 + 时间词) / 百字
    nums = len(_NUM_RE.findall(text))
    feats["detail"] = (nums + _count(text, LEX["time_detail"])) * per100

    feats["diversity"] = len(set(clean)) / n_chars if n_chars > 0 else 0.0

    sents = [s for s in re.split(r"[。！？!?；;\n]", text) if s.strip()]
    lens = [len(s) for s in sents] or [0]
    feats["sent_len"] = float(sum(lens) / len(lens))
    feats["sent_len_std"] = float(
        (sum((x - feats["sent_len"]) ** 2 for x in lens) / len(lens)) ** 0.5)
    feats["chars"] = float(n_chars)
    return feats


@dataclass
class TextScore:
    """开发者：Mengxc"""
    score: float
    raw: float
    contrib: Dict[str, float] = field(default_factory=dict)
    z: Dict[str, float] = field(default_factory=dict)
    features: Dict[str, float] = field(default_factory=dict)
    confidence: float = 0.0


def score(feats: Dict[str, float]) -> TextScore:
    """按先验偏离度打分 0~100。文本太短时置信度很低。"""
    z, contrib = {}, {}
    acc = w_sum = 0.0
    for k, (mu, sd, direction) in SPEC.items():
        if k not in feats:
            continue
        zz = (feats[k] - mu) / max(sd, 1e-6)
        if direction < 0:
            zz = -zz
        elif direction == 0:
            zz = abs(zz)
        zz = float(max(min(zz, 3.0), -3.0))
        z[k] = zz
        w = WEIGHTS[k]
        val = abs(zz) if direction == 0 else max(zz, 0.0)
        acc += w * val
        w_sum += w
        contrib[k] = w * val

    raw = acc / w_sum if w_sum > 0 else 0.0
    s = 100.0 / (1.0 + pow(2.718281828, -2.0 * (raw - 1.0)))
    total = sum(contrib.values()) + 1e-9
    contrib = {k: v / total for k, v in contrib.items()}

    chars = feats.get("chars", 0.0)
    conf = min(chars / 60.0, 1.0) * 0.7 + (0.3 if chars >= 40 else 0.0)
    return TextScore(score=float(s), raw=float(raw), contrib=contrib, z=z,
                     features=feats, confidence=float(min(conf, 1.0)))


FACTOR_CN = {
    "first_person": "第一人称偏少", "negation": "否定词偏多", "certainty": "绝对化表述异常",
    "hedge": "模糊限制词偏多", "filler": "填充词偏多", "detail": "细节/数量词偏少",
    "diversity": "词汇重复度高", "self_correction": "自我修正偏多",
}
