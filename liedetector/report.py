"""结果输出：CSV / JSON / 时间线图 / 单文件 HTML 报告。"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
from typing import Dict, List

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

from .analyzer import AnalysisResult
from .config import DISCLAIMER, Config

# ---- 中文字体 ----
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC",
                                   "WenQuanYi Zen Hei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

_FACTOR_CN = {"hr": "心率升高", "hrv": "心率变异性下降", "blink_rate": "眨眼频率异常",
              "ear": "眼睑开合异常", "brow_raise": "眉毛上扬", "brow_furrow": "眉间收紧",
              "mouth_press": "嘴唇压紧", "asymmetry": "面部不对称", "head_motion": "头部晃动",
              "motion_energy": "面部微动"}

# 基线表用中性指标名（不是"变化方向"）
_METRIC_CN = {"hr": "心率 (bpm)", "hrv": "HRV / RMSSD (ms)", "blink_rate": "眨眼频率 (次/分)",
              "ear": "眼睑开合度 EAR", "brow_raise": "眉-眼距离", "brow_furrow": "眉间距",
              "mouth_press": "嘴宽 / 瞳距", "asymmetry": "面部不对称度",
              "head_motion": "头部角速度 (°/s)", "motion_energy": "面部微动"}


def _arr(series: List[Dict], key: str):
    return np.array([np.nan if r.get(key) is None else float(r.get(key)) for r in series],
                    dtype=float)


def make_figure(res: AnalysisResult, cfg: Config, path: str) -> str:
    s = res.series
    t = _arr(s, "t")
    score = _arr(s, "score")
    conf = _arr(s, "confidence")
    hr = _arr(s, "hr")
    blink = _arr(s, "blink_rate")

    fig, axes = plt.subplots(3, 1, figsize=(11, 9.2), dpi=130,
                             gridspec_kw={"height_ratios": [2.2, 1.4, 1.2], "hspace": 0.42})
    fig.patch.set_facecolor("white")

    # ---------- 1. 压力指数 ----------
    ax = axes[0]
    ax.plot(t, score, color="#d94f4f", lw=1.6, label="压力指数")
    ax.fill_between(t, 0, score, color="#d94f4f", alpha=0.13)
    ax.axhline(cfg.score_threshold, color="#e08b2d", ls="--", lw=1.1,
               label=f"阈值 {cfg.score_threshold:.0f}")
    for seg in res.summary.get("segments", []):
        ax.axvspan(seg["start"], seg["end"], color="#e08b2d", alpha=0.16, lw=0)
    calib_end = cfg.calib_seconds
    if t.size and t[-1] > calib_end:
        ax.axvspan(t[0], calib_end, color="#4a90d9", alpha=0.10, lw=0)
        ax.text(calib_end / 2, 92, "基线校准", ha="center", fontsize=9, color="#4a90d9")
    ax.set_ylim(0, 100)
    ax.set_ylabel("压力指数 / 100")
    ax.set_title("压力指数时间线（越高代表生理唤醒越强，不等于说谎）",
                 fontsize=13, fontweight="bold", loc="left")
    ax.grid(alpha=0.25, ls=":")
    handles, labels = ax.get_legend_handles_labels()
    handles.append(Patch(facecolor="#e08b2d", alpha=0.16))
    labels.append("高压力片段")
    ax.legend(handles, labels, loc="upper right", fontsize=8.5, frameon=False)
    ax.set_xlim(t.min() if t.size else 0, t.max() if t.size else 1)

    # ---------- 2. 心率 & 眨眼 ----------
    ax = axes[1]
    if np.isfinite(hr).any():
        ax.plot(t, hr, color="#2f7fc1", lw=1.4, label="心率 (bpm)")
        ax.set_ylabel("心率 bpm", color="#2f7fc1")
        ax.tick_params(axis="y", colors="#2f7fc1")
    ax2 = ax.twinx()
    ax2.plot(t, blink, color="#6a4fbf", lw=1.0, alpha=0.85, label="眨眼 (次/分)")
    ax2.set_ylabel("眨眼 次/分", color="#6a4fbf")
    ax2.tick_params(axis="y", colors="#6a4fbf")
    ax.set_title("生理信号：心率（rPPG 摄像头测脉搏）与眨眼频率", fontsize=12,
                 fontweight="bold", loc="left")
    ax.grid(alpha=0.25, ls=":")

    # ---------- 3. 贡献度 ----------
    ax = axes[2]
    contrib = res.summary.get("top_factors") or []
    if contrib:
        names = [_FACTOR_CN.get(k, k) for k, _ in contrib][::-1]
        vals = [v * 100 for _, v in contrib][::-1]
        bars = ax.barh(names, vals, color="#c9752f", alpha=0.85, height=0.6)
        for b, v in zip(bars, vals):
            ax.text(v + 0.6, b.get_y() + b.get_height() / 2, f"{v:.0f}%",
                    va="center", fontsize=9)
        ax.set_xlabel("对压力指数的平均贡献占比 %")
        ax.set_title("主要影响因子", fontsize=12, fontweight="bold", loc="left")
        ax.grid(alpha=0.2, ls=":", axis="x")
        ax.set_xlim(0, max(vals) * 1.22 + 1)

    axes[-1].set_xlabel("时间 (秒)")
    fig.text(0.99, 0.005, "仅供科研/教学演示 · 面部视频无法可靠测谎", ha="right",
             fontsize=8, color="#999999")
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def write_csv(res: AnalysisResult, path: str) -> str:
    if not res.series:
        return path
    keys = list(res.series[0].keys())
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames=keys)
        wr.writeheader()
        for r in res.series:
            wr.writerow(r)
    return path


def write_json(res: AnalysisResult, path: str) -> str:
    payload = {"meta": res.meta, "summary": res.summary,
               "baseline": res.baseline, "disclaimer": DISCLAIMER}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def _b64(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def write_html(res: AnalysisResult, cfg: Config, png: str, path: str) -> str:
    s = res.summary
    m = res.meta

    def fmt(v, suffix=""):
        return "—" if v is None else f"{v}{suffix}"

    seg_rows = "".join(
        f"<tr><td>{seg['start']:.1f}s</td><td>{seg['end']:.1f}s</td>"
        f"<td>{seg['end'] - seg['start']:.1f}s</td><td>{seg['peak']:.0f}</td></tr>"
        for seg in s.get("segments", [])) or \
        '<tr><td colspan="4" class="empty">全程未出现持续高压力片段</td></tr>'

    factor_rows = "".join(
        f"<tr><td>{_FACTOR_CN.get(k, k)}</td><td>{v * 100:.1f}%</td></tr>"
        for k, v in (s.get("top_factors") or []))

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>面部压力信号分析报告</title>
<style>
  :root{{--ink:#1b1f24;--sub:#5b6570;--line:#e6e9ee;--red:#d94f4f;--blue:#2f7fc1;--bg:#f6f7f9}}
  *{{box-sizing:border-box}}
  body{{margin:0;background:var(--bg);color:var(--ink);
       font-family:"Microsoft YaHei","PingFang SC",-apple-system,"Segoe UI",sans-serif;
       line-height:1.7;font-size:15px}}
  .wrap{{max-width:960px;margin:0 auto;padding:36px 22px 64px}}
  h1{{font-size:26px;margin:0 0 6px;letter-spacing:.5px}}
  .meta{{color:var(--sub);font-size:13px;margin-bottom:26px}}
  .warn{{background:#fff5f5;border-left:4px solid var(--red);padding:14px 18px;
        border-radius:6px;font-size:13.5px;color:#7d2b2b;margin-bottom:26px}}
  .cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:28px}}
  .card{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px}}
  .card .k{{font-size:12.5px;color:var(--sub);margin-bottom:4px}}
  .card .v{{font-size:24px;font-weight:600;letter-spacing:.5px}}
  .card .v small{{font-size:12px;font-weight:400;color:var(--sub);margin-left:2px}}
  .score .v{{color:var(--red)}}
  h2{{font-size:17px;margin:34px 0 12px;padding-left:10px;border-left:4px solid var(--blue)}}
  img{{width:100%;border-radius:10px;border:1px solid var(--line);background:#fff}}
  table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;
        border:1px solid var(--line);font-size:14px}}
  th,td{{padding:10px 14px;text-align:left;border-bottom:1px solid var(--line)}}
  th{{background:#f0f2f5;font-weight:600;font-size:13px;color:#39424c}}
  tr:last-child td{{border-bottom:none}}
  td.empty{{color:var(--sub);text-align:center}}
  .grid2{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
  @media(max-width:680px){{.grid2{{grid-template-columns:1fr}}.cards{{grid-template-columns:repeat(2,1fr)}}}}
  .note{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 20px;
        font-size:13.5px;color:#39424c}}
  .note b{{color:var(--ink)}}
  .note li{{margin:6px 0}}
  footer{{margin-top:40px;color:var(--sub);font-size:12px;text-align:center}}
</style></head><body><div class="wrap">

<h1>面部压力信号分析报告</h1>
<div class="meta">来源：{m['source']} ｜ 分辨率 {m['resolution'][0]}×{m['resolution'][1]}
 ｜ {m['fps']} fps ｜ 时长 {s['duration_sec']}s ｜ 分析帧 {s['frames_analyzed']}
 ｜ 生成于 {m['analyzed_at']}</div>

<div class="warn"><b>重要声明：</b>{DISCLAIMER}</div>

<div class="cards">
  <div class="card score"><div class="k">平均压力指数</div>
    <div class="v">{fmt(s['score_mean'])}<small>/100</small></div></div>
  <div class="card"><div class="k">峰值</div>
    <div class="v">{fmt(s['score_max'])}<small>@ {fmt(s['score_max_time'], 's')}</small></div></div>
  <div class="card"><div class="k">95 分位</div><div class="v">{fmt(s['score_p95'])}</div></div>
  <div class="card"><div class="k">平均心率</div>
    <div class="v">{fmt(s['hr_mean'])}<small>bpm</small></div></div>
  <div class="card"><div class="k">HRV (RMSSD)</div>
    <div class="v">{fmt(s['hrv_mean'])}<small>ms</small></div></div>
  <div class="card"><div class="k">人脸检出率</div>
    <div class="v">{s['face_detect_rate'] * 100:.0f}<small>%</small></div></div>
</div>

<h2>时间线</h2>
<img src="data:image/png;base64,{_b64(png)}" alt="时间线">

<h2>高压力片段（指数 ≥ {cfg.score_threshold:.0f} 且持续 ≥ {cfg.segment_min_sec}s）</h2>
<table><thead><tr><th>开始</th><th>结束</th><th>时长</th><th>峰值</th></tr></thead>
<tbody>{seg_rows}</tbody></table>

<div class="grid2" style="margin-top:26px">
  <div><h2 style="margin-top:0">主要影响因子</h2>
    <table><thead><tr><th>因子</th><th>贡献占比</th></tr></thead>
    <tbody>{factor_rows or '<tr><td colspan=2 class="empty">数据不足</td></tr>'}</tbody></table></div>
  <div><h2 style="margin-top:0">个人基线（校准期统计）</h2>
    <table><thead><tr><th>指标</th><th>基线中位数</th><th>波动尺度</th></tr></thead><tbody>
    {''.join(f"<tr><td>{_METRIC_CN.get(k, k)}</td><td>{v['median']}</td><td>{v['sigma']}</td></tr>"
             for k, v in list(res.baseline.items())[:8]) or
     '<tr><td colspan=3 class="empty">未校准</td></tr>'}
    </tbody></table></div>
</div>

<h2>怎么读这份报告</h2>
<div class="note">
<b>指标含义</b>
<ul>
<li><b>压力指数</b>：把 10 个面部/生理指标相对「你自己的平静基线」的偏离程度加权合成，0~100。它衡量的是<b>生理唤醒水平</b>，紧张、兴奋、寒冷、喝了咖啡、刚运动完都会让它升高。</li>
<li><b>心率 / HRV</b>：用 rPPG 从额头皮肤颜色变化中还原的脉搏信号。HRV（RMSSD）下降通常代表交感神经更活跃。摄像头测心率受光照、位移影响很大，只作参考。</li>
<li><b>面部指标</b>：眨眼频率、眼睑开合、扬眉、皱眉、抿嘴、面部不对称、头部晃动。这些是 FACS 动作单元的几何近似。</li>
</ul>
<b>为什么它不能测谎</b>
<ul>
<li>说谎并不必然伴随紧张；紧张也不等于说谎。二者没有稳定的一一对应关系。</li>
<li>2019 年 NCI 资助的元分析（Hartwig &amp; Bond）显示，基于线索的谎言识别平均准确率约 54%，接近随机。</li>
<li>微表情研究（Ekman 的原始结论）在后续重复实验中未能复现。</li>
<li>本工具没有任何"说谎/没说谎"的输出，因为那在科学上不成立。</li>
</ul>
</div>

<footer>AI Stress Monitor · 面部生理信号可视化演示 · 不得用于人事、司法、医疗等任何真实决策</footer>
</div></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path


def export_all(res: AnalysisResult, cfg: Config, out_dir: str) -> Dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    png = make_figure(res, cfg, os.path.join(out_dir, "timeline.png"))
    files = {
        "csv": write_csv(res, os.path.join(out_dir, "features.csv")),
        "json": write_json(res, os.path.join(out_dir, "result.json")),
        "png": png,
    }
    files["html"] = write_html(res, cfg, png, os.path.join(out_dir, "report.html"))
    return files
