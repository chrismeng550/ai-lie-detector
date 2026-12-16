"""考试异常行为分析 HTML / JSON 报告。"""
from __future__ import annotations

import html
import json
import os
import shutil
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
        snap_name = os.path.basename(e.snapshot) if e.snapshot else ""
        has_snap = snap_name and os.path.isfile(os.path.join(out_dir, "snapshots", snap_name))
        snap = (f'<a href="snapshots/{html.escape(snap_name)}" target="_blank">查看截图</a>'
                if has_snap else "—")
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


# ----------------------------------------------------------------------
# 实时监控报告（停止监控时生成）
# ----------------------------------------------------------------------
def _live_timeline_svg(samples, width: int = 900, height: int = 150) -> str:
    """按时间轴绘制风险曲线；对采样点降采样以控制 SVG 体积。"""
    if not samples:
        return ""
    step = max(1, len(samples) // 300)
    picked = samples[::step]
    if not picked or picked[-1] is not samples[-1]:
        picked = picked + [samples[-1]]
    dur = max(samples[-1].get("t", 0.0), 1e-6)
    pts = []
    for s in picked:
        x = 10 + (s.get("t", 0.0) / dur) * (width - 20)
        y = height - 12 - min(100.0, max(0.0, s.get("risk", 0.0))) / 100.0 * (height - 26)
        pts.append(f"{x:.1f},{y:.1f}")
    poly = " ".join(pts)
    return f'''<svg viewBox="0 0 {width} {height}" class="timeline">
      <line x1="10" y1="{height-12}" x2="{width-10}" y2="{height-12}" stroke="#263242"/>
      <line x1="10" y1="{height/2:.0f}" x2="{width-10}" y2="{height/2:.0f}" stroke="#1b2430" stroke-dasharray="4 4"/>
      <polyline points="{poly}" fill="none" stroke="#22d3ee" stroke-width="2"/>
    </svg>'''


def export_live(summary: Dict, out_dir: str) -> Dict[str, str]:
    """导出实时监控违规统计报告。

    summary 需包含：
      samples  - [{"t":秒, "risk":分值, "conditions":[code,...]}, ...]
      events   - [event.as_dict(), ...]
      duration - 监控总时长（秒）
    """
    from collections import Counter
    from .core import condition_label

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "result.json")
    html_path = os.path.join(out_dir, "report.html")

    samples = summary.get("samples", []) or []
    events = summary.get("events", []) or []
    duration = float(summary.get("duration", 0.0))

    # 把事件截图复制到报告目录的 snapshots/ 下，使 HTML 里的相对链接可用。
    # 实时监控的截图原本存在另一个时间戳目录，直接引用会 404。
    snap_out = os.path.join(out_dir, "snapshots")
    linked_snaps = set()
    for e in events:
        src = e.get("snapshot", "") if isinstance(e, dict) else getattr(e, "snapshot", "")
        if not src or not os.path.isfile(src):
            continue
        try:
            os.makedirs(snap_out, exist_ok=True)
            dst = os.path.join(snap_out, os.path.basename(src))
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copy2(src, dst)
            if isinstance(e, dict):
                e["snapshot"] = dst
            else:
                e.snapshot = dst
            linked_snaps.add(os.path.basename(dst))
        except Exception:
            pass

    # 每个采样段所代表的时长：用相邻采样点时间差；最后一段沿用上一段。
    seg = []
    for i, s in enumerate(samples):
        if i + 1 < len(samples):
            dt = max(0.0, float(samples[i + 1].get("t", 0.0)) - float(s.get("t", 0.0)))
        else:
            dt = seg[-1] if seg else 0.0
        seg.append(dt)

    code_label: Dict[str, str] = {}
    count_by_code: Counter = Counter()
    dur_by_code: Counter = Counter()
    sev_by_code: Dict[str, int] = {}
    violation_sec = 0.0  # 处于至少一种违规状态的累计时长（去重）

    for e in events:
        c = str(e.get("code", "other"))
        count_by_code[c] += 1
        code_label.setdefault(c, e.get("label") or condition_label(c))
        sev_by_code[c] = max(sev_by_code.get(c, 0), int(e.get("severity", 1)))
    for s, dt in zip(samples, seg):
        conds = [c for c in s.get("conditions", []) if c != "calibrating"]
        if conds:
            violation_sec += dt
        for c in set(conds):
            dur_by_code[c] += dt
            code_label.setdefault(c, condition_label(c))

    # 违规行为统计：合并"事件触发次数"和"条件持续时长"两个维度。
    codes = set(count_by_code) | set(dur_by_code)
    stats = []
    sev_txt = {1: "提示", 2: "预警", 3: "严重"}
    for c in codes:
        sev = sev_by_code.get(c, 0)
        stats.append({
            "code": c,
            "label": code_label.get(c, condition_label(c)),
            "count": int(count_by_code.get(c, 0)),
            "duration": round(float(dur_by_code.get(c, 0.0)), 2),
            "severity": sev,
            "severity_text": sev_txt.get(sev, "提示"),
        })
    stats.sort(key=lambda x: (x["count"], x["duration"]), reverse=True)

    risks = [float(s.get("risk", 0.0)) for s in samples]
    max_risk = max(risks) if risks else 0.0
    mean_risk = sum(risks) / len(risks) if risks else 0.0
    total_events = len(events)
    violation_pct = (violation_sec / duration * 100.0) if duration > 0 else 0.0

    serializable = dict(summary)
    serializable["stats"] = stats
    serializable["violation_seconds"] = round(violation_sec, 2)
    serializable["max_risk"] = round(max_risk, 1)
    serializable["mean_risk"] = round(mean_risk, 1)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2, default=str)

    # 违规统计表（违规项统一用红色标记）
    stat_rows = []
    for st in stats:
        stat_rows.append(
            "<tr>"
            f'<td style="color:#f87171;font-weight:600">{html.escape(st["label"])}</td>'
            f'<td style="color:#f87171;font-weight:700">{st["count"]}</td>'
            f'<td style="color:#f87171;font-weight:600">{st["duration"]:.1f}s</td>'
            f'<td style="color:#f87171">{st["severity_text"]}</td>'
            "</tr>")
    if not stat_rows:
        stat_rows.append('<tr><td colspan="4" style="color:#4ade80">本次监控未发现违规行为</td></tr>')

    # 事件明细表
    rows = []
    color = {1: "#fbbf24", 2: "#fb923c", 3: "#f87171"}
    for e in events[:200]:
        sev = int(e.get("severity", 1))
        snap = e.get("snapshot", "")
        snap_name = os.path.basename(snap) if snap else ""
        has_snap = snap_name and os.path.isfile(os.path.join(out_dir, "snapshots", snap_name))
        snap_html = (f'<a href="snapshots/{html.escape(snap_name)}" target="_blank">查看截图</a>'
                     if has_snap else "—")
        rows.append(
            "<tr>"
            f'<td>{float(e.get("time", e.get("t", 0.0))):.1f}s</td>'
            f'<td style="color:{color.get(sev, "#94a3b8")}">{html.escape(sev_txt.get(sev, "提示"))}</td>'
            f'<td>{html.escape(str(e.get("label", "")))}</td>'
            f'<td>{float(e.get("score", 0.0)):.0f}</td>'
            f'<td>{html.escape(str(e.get("detail", "")))}</td>'
            f"<td>{snap_html}</td>"
            "</tr>")
    if not rows:
        rows.append('<tr><td colspan="6" style="color:#738294">未触发预警事件</td></tr>')

    created = html.escape(str(summary.get("created_at", "")))
    enrolled = "已采集（开启身份核验）" if summary.get("face_enrolled") else "未采集（可选）"

    # 考生与考试信息卡片（字段有值才显示）
    candidate_fields = (
        ("user_name", "姓名"), ("user_no", "工号"), ("user_id", "用户ID"),
        ("job_title", "职称"), ("role", "岗位/角色"),
        ("hospital_name", "医院"), ("dept_name", "科室"),
        ("ward_name", "病区"), ("ward_id", "病区ID"),
        ("exam_name", "考试名称"), ("paper_name", "试卷名称"),
        ("paper_id", "试卷ID"), ("exam_type", "考试类型"),
        ("exam_batch", "考试批次"), ("attempt_no", "第几次参考"),
        ("invigilator_name", "监考人"), ("device_no", "设备编号"),
        ("device_ip", "设备IP"),
    )
    cand_cells = []
    for key, label in candidate_fields:
        value = summary.get(key)
        if value is None or value == "" or value is False:
            continue
        cand_cells.append(
            f'<div class="kv">{html.escape(label)}<b>{html.escape(str(value))}</b></div>')
    consent_txt = "已确认" if summary.get("consent_confirmed") else "未确认"
    cand_cells.append(f'<div class="kv">告知同意签名<b>{consent_txt}</b></div>')
    candidate_card = ""
    if cand_cells:
        candidate_card = (
            '<div class="card"><h2>考生与考试信息</h2>'
            '<div class="grid">' + "".join(cand_cells) + "</div></div>")

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>实时监控 · 违规统计报告</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin:0; background:#0a0e13; color:#e6edf3;
       font-family:"Microsoft YaHei UI","Microsoft YaHei",sans-serif; }}
.wrap {{ max-width:1080px; margin:0 auto; padding:28px; }}
h1 {{ font-size:22px; margin:0 0 6px; }}
.sub {{ color:#738294; font-size:13px; margin-bottom:22px; }}
.card {{ background:#111821; border:1px solid #1c2733; border-radius:10px;
        padding:18px 20px; margin-bottom:18px; }}
.card h2 {{ font-size:15px; margin:0 0 14px; color:#e6edf3; }}
.big {{ font-size:40px; font-weight:700; color:#22d3ee; line-height:1; }}
.big.red {{ color:#f87171; }}
.grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; }}
.kv {{ color:#738294; font-size:12px; }}
.kv b {{ display:block; color:#e6edf3; font-size:17px; margin-top:5px; }}
.kv b.red {{ color:#f87171; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th,td {{ text-align:left; padding:9px 8px; border-bottom:1px solid #1c2733; }}
th {{ color:#738294; font-weight:500; }}
.timeline {{ width:100%; height:150px; }}
.warn {{ background:#3a2c14; border:1px solid #fbbf24; color:#fde68a;
        padding:12px 16px; border-radius:8px; font-size:13px; }}
.muted {{ color:#738294; }}
</style></head><body><div class="wrap">
<h1>实时监控 · 违规统计报告</h1>
<div class="sub">生成于 {created} · 人脸基准：{html.escape(enrolled)}</div>

{candidate_card}

<div class="card">
  <h2>监控概览</h2>
  <div class="big">{duration:.1f}s <span style="font-size:14px;color:#738294">监控总时长</span></div>
  <div class="grid" style="margin-top:16px">
    <div class="kv">累计违规时间<b class="red">{violation_sec:.1f}s</b></div>
    <div class="kv">违规时间占比<b class="red">{violation_pct:.1f}%</b></div>
    <div class="kv">预警事件总数<b>{total_events}</b></div>
    <div class="kv">违规类型数<b>{len(stats)}</b></div>
  </div>
  <div class="grid" style="grid-template-columns:repeat(2,1fr);margin-top:12px">
    <div class="kv">最高风险指数<b class="red">{max_risk:.0f}</b></div>
    <div class="kv">平均风险指数<b>{mean_risk:.1f}</b></div>
  </div>
</div>

<div class="card">
  <h2>违规行为统计（红色为违规项）</h2>
  <table><thead><tr><th>违规行为</th><th>次数</th><th>累计违规时长</th><th>最高级别</th></tr></thead>
  <tbody>{''.join(stat_rows)}</tbody></table>
</div>

<div class="card">
  <h2>风险时间线（0~100）</h2>
  {_live_timeline_svg(samples)}
</div>

<div class="card">
  <h2>预警事件明细</h2>
  <table><thead><tr><th>时间</th><th>级别</th><th>类型</th><th>分值</th><th>依据</th><th>证据</th></tr></thead>
  <tbody>{''.join(rows)}</tbody></table>
</div>

<div class="warn">本报告为异常行为风险线索，不是作弊认定结论；误报和漏报均可能存在，须结合人工复核与其他证据判断。</div>
</div></body></html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return {"json": json_path, "html": html_path}

