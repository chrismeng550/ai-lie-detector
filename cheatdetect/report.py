"""考试异常行为分析 HTML / JSON 报告。"""
from __future__ import annotations

import html
import json
import os
from typing import Dict


def _timeline_svg(states, width: int = 900, height: int = 150) -> str:
    if not states:
        return ""
    n = len(states)
    pts = []
    for i, s in enumerate(states):
        x = i / max(n - 1, 1) * (width - 20) + 10
        y = height - 12 - min(100.0, max(0.0, s.risk)) / 100.0 * (height - 26)
        pts.append(f"{x:.1f},{y:.1f}")
    poly = " ".join(pts)
    return f'''<svg viewBox="0 0 {width} {height}" class="timeline">
      <line x1="10" y1="{height-12}" x2="{width-10}" y2="{height-12}" stroke="#263242"/>
      <line x1="10" y1="12" x2="{width-10}" y2="12" stroke="#1b2430" stroke-dasharray="4 4"/>
      <line x1="10" y1="{height/2:.0f}" x2="{width-10}" y2="{height/2:.0f}" stroke="#1b2430" stroke-dasharray="4 4"/>
      <polyline points="{poly}" fill="none" stroke="#22d3ee" stroke-width="2"/>
    </svg>'''


def export(result: Dict, out_dir: str) -> Dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "result.json")
    html_path = os.path.join(out_dir, "report.html")

    serializable = dict(result)
    serializable["states"] = [
        {"time": round(s.t, 2), "risk": round(s.risk, 1),
         "conditions": s.conditions, "face_count": s.face_count,
         "yaw": round(s.yaw, 1), "pitch": round(s.pitch, 1),
         "yaw_dev": round(getattr(s, "yaw_dev", 0.0), 1),
         "pitch_dev": round(getattr(s, "pitch_dev", 0.0), 1),
         "calibrated": bool(getattr(s, "calibrated", False)),
         "identity_sim": round(getattr(s, "identity_sim", -1.0), 3),
         "occluded": bool(getattr(s, "occluded", False))}
        for s in result.get("states", [])
    ]
    serializable["events"] = [e.as_dict() for e in result.get("events", [])]
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)

    events = result.get("events", [])
    rows = []
    for e in events[:120]:
        sev = {1: "提示", 2: "预警", 3: "严重"}.get(e.severity, "提示")
        color = {1: "#fbbf24", 2: "#fb923c", 3: "#f87171"}.get(e.severity, "#94a3b8")
        snap = (f'<a href="snapshots/{html.escape(os.path.basename(e.snapshot))}">截图</a>'
                if e.snapshot else "—")
        rows.append(
            "<tr>"
            f"<td>{e.t:.1f}s</td>"
            f'<td style="color:{color}">{html.escape(sev)}</td>'
            f"<td>{html.escape(e.label)}</td>"
            f"<td>{e.score:.0f}</td>"
            f"<td>{html.escape(e.detail)}</td>"
            f"<td>{snap}</td>"
            "</tr>")
    if not rows:
        rows.append('<tr><td colspan="6" style="color:#738294">未触发预警事件</td></tr>')

    counts = result.get("event_counts", {})
    count_txt = "、".join(f"{html.escape(k)}×{v}" for k, v in counts.items()) or "无"

    # ---------- 异常片段（证据链） ----------
    incidents = result.get("incidents", []) or []
    inc_cards = []
    sev_txt = {1: "提示", 2: "预警", 3: "严重"}
    sev_col = {1: "#fbbf24", 2: "#fb923c", 3: "#f87171"}
    for idx, it in enumerate(incidents[:12], 1):
        thumbs = []
        for sp in it.get("snapshots", [])[:4]:
            rel = "snapshots/" + os.path.basename(sp)
            thumbs.append(
                f'<a href="{html.escape(rel)}"><img src="{html.escape(rel)}" '
                f'style="height:84px;border-radius:6px;border:1px solid #1c2733;'
                f'margin-right:6px" alt="证据截图"></a>')
        sev = int(it.get("max_severity", 1))
        inc_cards.append(
            '<div class="inc">'
            f'<div class="inc-head"><span style="color:{sev_col.get(sev, "#94a3b8")};font-weight:600">'
            f'片段 {idx} · {sev_txt.get(sev, "提示")}</span>'
            f'<span class="muted">{it.get("start", 0):.1f}s – {it.get("end", 0):.1f}s · '
            f'峰值 {it.get("peak_score", 0):.0f} · {it.get("event_count", 0)} 次事件</span></div>'
            f'<div class="inc-tags">{html.escape("、".join(it.get("labels", [])))}</div>'
            f'<div style="margin-top:8px">{"".join(thumbs) or "<span class=muted>无截图</span>"}</div>'
            '</div>')
    if not inc_cards:
        inc_cards.append('<div class="muted">未形成异常片段</div>')

    # ---------- 音轨 / 身份 / 校准摘要 ----------
    aud = result.get("audio", {}) or {}
    if aud.get("has_audio"):
        aud_txt = (f"人声占比 {aud.get('speech_ratio', 0) * 100:.0f}% · "
                   f"共 {aud.get('speech_seconds', 0):.1f}s · "
                   f"最长连续 {aud.get('longest_speech', 0):.1f}s")
        if aud.get("events"):
            aud_txt += " · 已触发人声预警"
        else:
            aud_txt += " · 未达预警阈值"
    else:
        aud_txt = "无音轨 / 未检测"

    ident = result.get("identity", {}) or {}
    if ident.get("enabled"):
        ident_txt = (f"已核验 · 平均相似度 {ident.get('mean_similarity')} · "
                     f"最低 {ident.get('min_similarity')} · 阈值 {ident.get('threshold')}")
    else:
        ident_txt = "未提供基准照（可选）"

    calib = result.get("calibration", {}) or {}
    calib_txt = ("已完成个人基线校准" if calib.get("calibrated")
                 else "视频过短，未完成校准（姿态/视线项已保守处理）")

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>考试异常行为分析 · {html.escape(result.get('file',''))}</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin:0; background:#0a0e13; color:#e6edf3;
       font-family:"Microsoft YaHei UI","Microsoft YaHei",sans-serif; }}
.wrap {{ max-width:1080px; margin:0 auto; padding:28px; }}
h1 {{ font-size:22px; margin:0 0 6px; }}
.sub {{ color:#738294; font-size:13px; margin-bottom:22px; }}
.card {{ background:#111821; border:1px solid #1c2733; border-radius:10px;
        padding:18px 20px; margin-bottom:18px; }}
.score {{ font-size:46px; font-weight:700; color:#22d3ee; line-height:1; }}
.grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-top:16px; }}
.kv {{ color:#738294; font-size:12px; }}
.kv b {{ display:block; color:#e6edf3; font-size:17px; margin-top:5px; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th,td {{ text-align:left; padding:9px 8px; border-bottom:1px solid #1c2733; }}
th {{ color:#738294; font-weight:500; }}
.timeline {{ width:100%; height:150px; }}
.warn {{ background:#3a2c14; border:1px solid #fbbf24; color:#fde68a;
        padding:12px 16px; border-radius:8px; font-size:13px; }}
.muted {{ color:#738294; }}
.inc {{ background:#0d141c; border:1px solid #1c2733; border-radius:8px;
       padding:12px 14px; margin-bottom:10px; }}
.inc-head {{ display:flex; justify-content:space-between; gap:10px; font-size:13px; }}
.inc-tags {{ margin-top:6px; font-size:13px; color:#cbd5e1; }}
</style></head><body><div class="wrap">
<h1>考试异常行为分析报告</h1>
<div class="sub">文件：{html.escape(result.get('file',''))} · 时长 {result.get('duration',0):.1f}s ·
生成于 {html.escape(result.get('created_at',''))}</div>

<div class="card">
  <div class="kv">综合风险指数</div>
  <div class="score">{result.get('overall',0):.0f} <span style="font-size:15px;color:#738294">{html.escape(result.get('level',''))}</span></div>
  <div class="grid">
    <div class="kv">段均值<b>{result.get('mean',0):.1f}</b></div>
    <div class="kv">90 分位<b>{result.get('p90',0):.1f}</b></div>
    <div class="kv">事件总数<b>{len(events)}</b></div>
    <div class="kv">异常片段<b>{len(incidents)}</b></div>
  </div>
  <div class="grid" style="grid-template-columns:repeat(3,1fr)">
    <div class="kv">事件分类<b style="font-size:12px">{count_txt}</b></div>
    <div class="kv">音轨检测<b style="font-size:12px">{html.escape(aud_txt)}</b></div>
    <div class="kv">身份核验<b style="font-size:12px">{html.escape(ident_txt)}</b></div>
  </div>
  <div class="kv" style="margin-top:12px">校准状态：{html.escape(calib_txt)}</div>
</div>

<div class="card">
  <div class="kv" style="margin-bottom:10px">风险时间线（0~100）</div>
  {_timeline_svg(result.get('states',[]))}
</div>

<div class="card">
  <div class="kv" style="margin-bottom:10px">异常片段 · 证据链（按时间顺序，供人工回看）</div>
  {''.join(inc_cards)}
</div>

<div class="card">
  <div class="kv" style="margin-bottom:10px">预警事件</div>
  <table><thead><tr><th>时间</th><th>级别</th><th>类型</th><th>分值</th><th>依据</th><th>证据</th></tr></thead>
  <tbody>{''.join(rows)}</tbody></table>
</div>

<div class="warn">{html.escape(result.get('disclaimer',''))}
本报告不得单独作为作弊认定依据；请结合监考人工复核、其他视角或多源证据判断。</div>
</div></body></html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return {"json": json_path, "html": html_path}
