"""多模态陈述分析报告：时间线图 + 逐段分析过程表 + 特征明细。"""
from __future__ import annotations

import base64
import os
from typing import Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .config import DISCLAIMER
from .multimodal import StatementResult, VISUAL_CN
from . import textfeat

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC",
                                   "WenQuanYi Zen Hei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

LEVEL_COLOR = {"低": "#3a9d5d", "中低": "#8aa62f", "中高": "#d98b2b", "高": "#d94f4f"}

# 明细表用中性名字（描述"是什么"），可疑方向交给 z 值和箭头表达
_METRIC_CN = {"first_person": "第一人称密度", "negation": "否定词密度",
              "certainty": "绝对化词密度", "hedge": "模糊限制词密度",
              "filler": "填充词密度", "detail": "细节/数量词密度",
              "diversity": "词汇多样性", "self_correction": "自我修正"}


def _cell(v: Optional[float]) -> str:
    if v is None:
        return '<td class="na">—</td>'
    v = float(v)
    if v < 35:
        cls, col = "ok", "#eaf6ee"
    elif v < 55:
        cls, col = "mid", "#f6f3e6"
    elif v < 70:
        cls, col = "warn", "#fdf0e2"
    else:
        cls, col = "bad", "#fbe6e6"
    return f'<td class="{cls}" style="background:{col}">{v:.0f}</td>'


def make_chart(res: StatementResult, path: str) -> str:
    ws = res.windows
    if not ws:
        return path
    t = np.array([(w.t0 + w.t1) / 2 for w in ws])
    vis = np.array([np.nan if w.visual is None else w.visual for w in ws])
    pro = np.array([np.nan if w.prosody is None else w.prosody for w in ws])
    txt = np.array([np.nan if w.text is None else w.text for w in ws])
    tot = np.array([w.score for w in ws])

    fig, ax = plt.subplots(figsize=(11, 4.6), dpi=130)
    fig.patch.set_facecolor("white")

    ax.plot(t, tot, color="#d94f4f", lw=2.2, label="综合可疑度", zorder=5)
    ax.fill_between(t, 0, tot, color="#d94f4f", alpha=0.10, zorder=1)
    ax.plot(t, vis, color="#2f7fc1", lw=1.3, alpha=0.9, marker="o", ms=3, label="画面（压力）")
    ax.plot(t, pro, color="#7a4fbf", lw=1.3, alpha=0.9, marker="s", ms=3, label="声音（韵律）")
    if not np.all(np.isnan(txt)):
        ax.plot(t, txt, color="#1f9d8b", lw=1.3, alpha=0.9, marker="^", ms=3, label="文本（措辞）")

    ax.axhline(55, color="#d94f4f", ls="--", lw=1.0, alpha=0.6)
    ax.text(t[0], 56.5, "重点阈值 55", fontsize=8, color="#d94f4f")
    for w in ws:
        if w.warming:
            ax.axvspan(w.t0, w.t1, color="#4a90d9", alpha=0.08, lw=0)
    for h in res.hot:
        ax.axvspan(h["start"], h["end"], color="#d94f4f", alpha=0.14, lw=0)

    ax.set_ylim(0, 100)
    ax.set_xlim(0, ws[-1].t1)
    ax.set_xlabel("时间 (秒)")
    ax.set_ylabel("可疑度 / 100")
    ax.set_title("三路信号时间线（蓝底=基线校准期，红底=高可疑片段）",
                 fontsize=12.5, fontweight="bold", loc="left")
    ax.grid(alpha=0.22, ls=":")
    ax.legend(loc="upper left", fontsize=8.5, frameon=False, ncol=4)
    fig.text(0.99, 0.005, "仅供教学演示 · 不能用于判断是否说谎", ha="right",
             fontsize=8, color="#999999")
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def _b64(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def write_html(res: StatementResult, png: str, path: str,
               steps: Optional[List[Dict]] = None,
               subtitle_source: str = "无") -> str:
    m = res.meta
    lc = LEVEL_COLOR.get(res.level, "#666")

    rows = []
    for i, w in enumerate(res.windows, 1):
        reasons = "；".join(w.reasons) if w.reasons else "—"
        flag = ""
        if w.warming:
            flag = '<span class="tag tag-cal">校准期</span>'
        elif w.score >= 70:
            flag = '<span class="tag tag-bad">重点</span>'
        rows.append(
            f"<tr><td class='idx'>{i}</td><td class='t'>{w.t0:.1f}–{w.t1:.1f}s</td>"
            f"{_cell(w.visual)}{_cell(w.prosody)}{_cell(w.text)}"
            f"<td class='tot' style='color:{LEVEL_COLOR.get(_level_of(w.score), '#333')}'>"
            f"{w.score:.0f}</td><td class='reason'>{reasons} {flag}</td></tr>")
    seg_table = "".join(rows)

    step_rows = "".join(
        f"<tr><td>{i}</td><td>{s['title']}</td><td>{s['status']}</td><td>{s['detail']}</td></tr>"
        for i, s in enumerate(steps or [], 1))

    # 语音特征
    pf = res.prosody_features or {}
    p_items = [("平均基频 F0", f"{pf.get('f0_mean', 0):.0f} Hz", "说话音高的平均值"),
               ("基频波动 F0 std", f"{pf.get('f0_std', 0):.1f} Hz", "音高起伏，紧张时通常变大"),
               ("音域 F0 范围", f"{pf.get('f0_range', 0):.0f} Hz", "p95-p5 的跨度"),
               ("音高抖动 jitter", f"{pf.get('f0_jitter', 0):.3f}", "相邻周期的不稳定度"),
               ("响度抖动 shimmer", f"{pf.get('shimmer', 0):.3f}", "音量不稳程度"),
               ("语速（音节率）", f"{pf.get('speech_rate', 0):.1f} 音节/秒", "能量包络峰密度估计"),
               ("停顿占比", f"{pf.get('pause_ratio', 0) * 100:.0f}%", "≥150ms 静音占全长比例"),
               ("停顿次数", f"{pf.get('pause_count', 0):.0f} 次", "平均 "
                f"{pf.get('pause_mean', 0):.2f}s / 最长 {pf.get('pause_max', 0):.2f}s"),
               ("发声占比", f"{pf.get('voiced_ratio', 0) * 100:.0f}%", "浊音帧比例"),
               ("音高漂移", f"{pf.get('f0_slope', 0):+.1f} Hz/秒", "整段 F0 线性趋势")]
    prosody_table = "".join(
        f"<tr><td>{k}</td><td class='num'>{v}</td><td class='desc'>{d}</td></tr>"
        for k, v, d in p_items)

    # 文本特征
    ts = res.text_overall
    text_block = ""
    if ts:
        items = []
        for k, (mu, sd, direction) in textfeat.SPEC.items():
            if k not in ts.features:
                continue
            z = ts.z.get(k, 0.0)
            arrow = "↑" if z > 0.5 else ("↓" if z < -0.5 else "→")
            color = "#d94f4f" if z > 1.0 else ("#d98b2b" if z > 0.5 else "#5b6570")
            items.append(
                f"<tr><td>{_METRIC_CN.get(k, k)}</td>"
                f"<td class='num'>{ts.features[k]:.2f}</td>"
                f"<td class='num'>{mu:.2f}</td>"
                f"<td class='num' style='color:{color}'>{z:+.2f} {arrow}</td>"
                f"<td class='num'>{ts.contrib.get(k, 0) * 100:.0f}%</td></tr>")
        text_block = (
            "<table><thead><tr><th>特征</th><th>本段数值</th><th>常见基准</th>"
            "<th>可疑方向 z</th><th>贡献</th></tr></thead><tbody>"
            + "".join(items) + "</tbody></table>"
            "<div class='legend'>z &gt; 0 表示朝“可疑”方向偏离，z &lt; 0 表示比基准更“正常”；"
            "频次类指标已按每百字归一。</div>")

    # 字幕/转写原文（带说话人标签）
    cues_html = ""
    if res.meta.get("cues"):
        cues_html = "".join(
            f"<tr><td class='t'>{c['start']:.1f}–{c['end']:.1f}s</td>"
            f"<td>{c.get('speaker') or '—'}</td><td>{c['text']}</td></tr>"
            for c in res.meta["cues"])

    # 说话人 / 嘴动分析区块
    speaker_block = ""
    sp_events = res.meta.get("speaker_events") or []
    sp_faces = res.meta.get("speaker_faces") or {}
    if sp_events or sp_faces:
        rows = "".join(
            f"<tr><td>{e.get('speaker', '—')}</td>"
            f"<td>{e.get('label', '—')}</td>"
            f"<td>{e.get('talking_ratio', '—')}</td></tr>"
            for e in sp_events)
        faces = "".join(f"<li>{k} → {v}</li>" for k, v in sp_faces.items())
        speaker_block = (
            "<h2>说话人与嘴动分析</h2>"
            "<div class='note'>说话人分离按声学特征区分相对身份（A/B），"
            "<b>不识别真实姓名</b>；嘴部动作只判断“谁在张嘴”，不是唇语转文字。</div>"
            "<table><thead><tr><th>说话人</th><th>对应画面</th><th>嘴动占比</th></tr></thead>"
            f"<tbody>{rows or '<tr><td colspan=3 class=\"na\">未检出多人说话</td></tr>'}</tbody></table>"
            f"<div class='note'><ul>{faces}</ul></div>")

    vs = res.visual_summary or {}
    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>多模态陈述分析报告</title>
<style>
  :root{{--ink:#1b1f24;--sub:#5b6570;--line:#e6e9ee;--bg:#f6f7f9}}
  *{{box-sizing:border-box}}
  body{{margin:0;background:var(--bg);color:var(--ink);font-size:15px;line-height:1.7;
       font-family:"Microsoft YaHei","PingFang SC",-apple-system,"Segoe UI",sans-serif}}
  .wrap{{max-width:1000px;margin:0 auto;padding:34px 22px 64px}}
  h1{{font-size:25px;margin:0 0 6px}}
  .meta{{color:var(--sub);font-size:13px;margin-bottom:22px}}
  .verdict{{background:#fff;border:1px solid var(--line);border-left:6px solid {lc};
           border-radius:10px;padding:20px 24px;margin-bottom:22px}}
  .verdict .top{{display:flex;align-items:baseline;gap:16px;flex-wrap:wrap}}
  .big{{font-size:44px;font-weight:700;color:{lc};line-height:1}}
  .lvl{{font-size:15px;color:#fff;background:{lc};padding:3px 12px;border-radius:20px}}
  .vd{{font-size:14.5px;color:#39424c;margin-top:10px}}
  .ch{{display:flex;gap:26px;margin-top:14px;flex-wrap:wrap;font-size:13px;color:var(--sub)}}
  .ch b{{color:var(--ink);font-size:17px;font-weight:600}}
  .hotline{{margin-top:12px;padding:9px 14px;background:#fdf0e2;border-radius:6px;
           font-size:13px;color:#8a5a1e}}
  .warn{{background:#fff5f5;border-left:4px solid #d94f4f;padding:13px 18px;border-radius:6px;
        font-size:13px;color:#7d2b2b;margin-bottom:26px}}
  h2{{font-size:17px;margin:32px 0 12px;padding-left:10px;border-left:4px solid #2f7fc1}}
  img{{width:100%;border-radius:10px;border:1px solid var(--line);background:#fff}}
  table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;
        overflow:hidden;border:1px solid var(--line);font-size:13.5px}}
  th,td{{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}}
  th{{background:#f0f2f5;font-weight:600;font-size:12.5px;color:#39424c;white-space:nowrap}}
  tr:last-child td{{border-bottom:none}}
  td.idx{{color:#9aa4b0;width:34px}}
  td.t{{white-space:nowrap;color:#39424c;font-variant-numeric:tabular-nums}}
  td.tot{{font-weight:700;text-align:center;width:56px;font-size:15px}}
  td.reason{{color:#4a545f;font-size:12.8px;line-height:1.55}}
  td.num{{font-variant-numeric:tabular-nums;white-space:nowrap}}
  td.desc{{color:var(--sub);font-size:12.5px}}
  td.na{{color:#c2c9d1;text-align:center}}
  td.ok,td.mid,td.warn,td.bad{{text-align:center;font-variant-numeric:tabular-nums;width:62px}}
  .tag{{font-size:11px;padding:1px 7px;border-radius:10px;margin-left:4px}}
  .tag-bad{{background:#fbe6e6;color:#c23a3a}}
  .tag-cal{{background:#e6f0fb;color:#2f6fb5}}
  .note{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 20px;
        font-size:13.5px;color:#39424c}}
  .note li{{margin:6px 0}}
  footer{{margin-top:36px;color:var(--sub);font-size:12px;text-align:center}}
  .legend{{font-size:12.5px;color:var(--sub);margin:8px 0 0}}
</style></head><body><div class="wrap">

<h1>多模态陈述分析报告</h1>
<div class="meta">
  文件：{m.get('file', '—')} ｜ 时长 {m.get('duration', 0):.1f}s
  ｜ 画面 {m.get('resolution', '—')} @ {m.get('fps', '—')}fps
  ｜ 字幕来源：{subtitle_source}
  ｜ 分析窗口 {m.get('window', 2.0)}s × {len(res.windows)} 段
  ｜ 生成于 {m.get('time', '')}
</div>

<div class="verdict">
  <div class="top">
    <div class="big">{res.overall:.0f}<span style="font-size:16px;font-weight:400;color:#8b95a1">/100</span></div>
    <div class="lvl">可疑度 {res.level}</div>
    <div style="color:var(--sub);font-size:13px">综合置信度 {res.confidence * 100:.0f}%</div>
  </div>
  <div class="vd">{res.verdict}</div>
  <div class="ch">
    <span>画面压力 <b>{res.channel_means.get('visual', float('nan')):.0f}</b></span>
    <span>语音紧张 <b>{res.channel_means.get('prosody', float('nan')):.0f}</b></span>
    <span>文本可疑 <b>{res.channel_means.get('text', float('nan')):.0f}</b></span>
    <span>段均值 <b>{res.mean_score:.0f}</b></span>
    <span>峰值段 <b>{max((w.score for w in res.windows), default=0):.0f}</b></span>
    <span>人脸检出 <b>{vs.get('face_detect_rate', 0) * 100:.0f}%</b></span>
    <span>平均心率 <b>{vs.get('hr_mean') or '—'}</b></span>
  </div>
  {('<div class="hotline">重点复核：' + '、'.join(f"{h['start']:.1f}–{h['end']:.1f}s（峰值 {h['peak']:.0f}）" for h in res.hot) + '</div>') if res.hot else ''}
</div>

<div class="warn"><b>这不是测谎结论。</b>{DISCLAIMER}
报告里的"可疑度"是「紧张 + 回避」三路信号的综合强度，任何人被问到敏感问题都会升高，
和是否说谎没有因果关系。请勿用于招聘、审讯、医疗等任何真实决策。</div>

<h2>三路信号时间线</h2>
<img src="data:image/png;base64,{_b64(png)}" alt="timeline">

<h2>逐段分析过程</h2>
<div class="legend">每 {m.get('window', 2.0)} 秒一个窗口，分别给出画面 / 声音 / 文字三路打分，最后一列是触发的具体依据。
色块越红代表该路信号偏离正常越远。</div>
<table><thead><tr>
  <th>#</th><th>时间段</th><th>画面</th><th>声音</th><th>文字</th><th>综合</th><th>判断依据</th>
</tr></thead><tbody>{seg_table}</tbody></table>

<h2>分析流程</h2>
<table><thead><tr><th>#</th><th>步骤</th><th>状态</th><th>结果</th></tr></thead>
<tbody>{step_rows or '<tr><td colspan=4 class="na">—</td></tr>'}</tbody></table>

<h2>语音韵律特征</h2>
<table><thead><tr><th>指标</th><th>数值</th><th>说明</th></tr></thead>
<tbody>{prosody_table or '<tr><td colspan=3 class="na">无音轨</td></tr>'}</tbody></table>

<h2>文本语言特征</h2>
{text_block or '<div class="note">没有可用的文字内容（既没有字幕，语音识别也未启用）。</div>'}

{speaker_block}

<h2>转写 / 字幕原文</h2>
<table><thead><tr><th>时间</th><th>说话人</th><th>内容</th></tr></thead>
<tbody>{cues_html or '<tr><td colspan=3 class="na">无</td></tr>'}</tbody></table>

<h2>怎么读这份报告</h2>
<div class="note">
<ul>
<li><b>可疑度</b>＝画面 40% + 声音 35% + 文字 25%（缺哪路就按剩余权重归一）。
它衡量"这个人在这段话里有多紧张、表达有多回避"，不是"他有没有说谎"。</li>
<li><b>画面</b>：心率（rPPG 摄像头测脉搏）、眨眼、面部动作、头部晃动，相对个人基线。</li>
<li><b>声音</b>：基频波动、音高抖动、停顿占比、语速，用的是全人群先验（没有个人基线）。</li>
<li><b>文字</b>：第一人称密度、模糊限制词、细节数量、词汇多样性等，效应量很小，只能当辅助。</li>
<li><b>正确用法</b>：把它当作"这里值得再问一句"的提示，而不是"他在撒谎"的判决。
真正可靠的做法是核对事实、交叉验证证词。</li>
</ul>
</div>

<footer>AI Statement Analyzer · 多模态紧张/回避特征可视化 · 不构成任何测谎结论</footer>
</div></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path


def _level_of(score: float) -> str:
    from .multimodal import LEVELS
    for th, lv, _ in LEVELS:
        if score < th:
            return lv
    return "高"


def export(res: StatementResult, out_dir: str,
           steps: Optional[List[Dict]] = None,
           subtitle_source: str = "无") -> Dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    png = make_chart(res, os.path.join(out_dir, "timeline.png"))
    html = write_html(res, png, os.path.join(out_dir, "report.html"),
                      steps=steps, subtitle_source=subtitle_source)
    return {"html": html, "png": png}
