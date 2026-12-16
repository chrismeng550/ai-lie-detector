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
         "yaw": round(s.yaw, 1), "pitch": round(s.pitch, 1)}
        for s in result.get("states", [])
    ]
    serializable["events"] = [e.as_dict() for e in result.get("events", [])]
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)

    events = result.get("events", [])
    rows = []
    for e in events[:100]:
        sev = {1: "提示", 2: "预警", 3: "严重"}.get(e.severity, "提示")
        color = {1: "#fbbf24", 2: "#fb923c", 3: "#f87171"}.get(e.severity, "#94a3b8")
        snap = (f'<a href="{html.escape(os.path.basename(e.snapshot))}">截图</a>'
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
    <div class="kv">事件分类<b style="font-size:12px">{count_txt}</b></div>
  </div>
</div>

<div class="card">
  <div class="kv" style="margin-bottom:10px">风险时间线（0~100）</div>
  {_timeline_svg(result.get('states',[]))}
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
