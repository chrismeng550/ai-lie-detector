"""作弊检测回归测试：在合成场景视频上验证误报 / 漏报。

用法：
  .venv\\Scripts\\python tests\\make_cheat_test_videos.py   # 先生成素材
  .venv\\Scripts\\python tests\\cheat_regression.py          # 再跑回归

每个场景在独立子进程里分析（避免 MediaPipe 释放线程互相干扰），并行执行。
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
T = os.path.join(ROOT, "output", "cheat_test")

CASES = [
    # tag, 视频, 基准照, 必须出现的事件(code, 最低级别), 禁止出现的事件, 总分上限
    ("normal", "normal.mp4", None, [], [], 5.0),
    ("normal_ref", "normal.mp4", os.path.join(T, "frame_1.jpg"), [], ["identity_mismatch"], 5.0),
    ("multi_face", "multi_face.mp4", None, [("multi_face", 3)], [], 100.0),
    ("poster_face", "poster_face.mp4", None, [], ["multi_face"], 5.0),
    ("leave", "leave.mp4", None, [("face_missing", 2)], ["camera_occluded"], 100.0),
    ("occluded", "occluded.mp4", None, [("camera_occluded", 3)], ["face_missing"], 100.0),
    ("identity_mismatch", "identity_mismatch.mp4", os.path.join(T, "frame_1.jpg"),
     [("identity_mismatch", 3)], [], 100.0),
    ("wrong_ref", "normal.mp4", os.path.join(T, "ref", "grace_hopper.jpg"),
     [("identity_mismatch", 3)], [], 100.0),
    ("audio_voice", "audio_voice.mp4", None, [("audio_voice", 2)], [], 100.0),
]


def run_case(tag: str):
    cmd = [sys.executable, os.path.abspath(__file__), "--case", tag]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="ignore", timeout=300)
    for line in reversed((p.stdout or "").splitlines()):
        if line.startswith("RESULT_JSON:"):
            return json.loads(line[len("RESULT_JSON:"):])
    return {"tag": tag, "error": (p.stderr or p.stdout or "no output")[-400:]}


def child(tag: str):
    spec = next(c for c in CASES if c[0] == tag)
    _, video, ref, *_ = spec
    from cheatdetect.analysis import analyze_video
    res = analyze_video(os.path.join(T, video),
                        out_dir=os.path.join(T, "reg_" + tag),
                        reference_face=ref)
    out = {
        "tag": tag,
        "overall": round(float(res["overall"]), 1),
        "level": res["level"],
        "events": [{"code": e.code, "severity": e.severity,
                    "score": round(e.score, 1), "time": round(e.t, 2),
                    "detail": e.detail} for e in res["events"]],
        "incidents": len(res["incidents"]),
        "speech_ratio": res["audio"]["speech_ratio"],
        "id_mean": res["identity"]["mean_similarity"],
        "report": res["files"]["html"],
    }
    print("RESULT_JSON:" + json.dumps(out, ensure_ascii=False), flush=True)


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--case":
        child(sys.argv[2])
        return
    if not os.path.isfile(os.path.join(T, "normal.mp4")):
        raise SystemExit("缺少测试素材，请先运行 tests/make_cheat_test_videos.py")
    results = {}
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(run_case, c[0]): c[0] for c in CASES}
        for fut in cf.as_completed(futs):
            r = fut.result()
            results[r["tag"]] = r
            print("完成", r["tag"], flush=True)

    ok_all = True
    print("\n%-18s %-6s %-6s %-6s %s" % ("场景", "总分", "级别", "事件", "结果"))
    for tag, video, ref, must, forbid, max_overall in CASES:
        r = results.get(tag, {})
        if "error" in r:
            print(f"{tag:<18} ERROR {r['error']}")
            ok_all = False
            continue
        codes = {e["code"]: e["severity"] for e in r["events"]}
        problems = []
        for code, sev in must:
            if code not in codes:
                problems.append(f"漏报 {code}")
            elif codes[code] < sev:
                problems.append(f"{code} 级别不足 {codes[code]}<{sev}")
        for code in forbid:
            if code in codes:
                problems.append(f"误报 {code}")
        if r["overall"] > max_overall:
            problems.append(f"总分过高 {r['overall']}>{max_overall}")
        status = "PASS" if not problems else "FAIL: " + "；".join(problems)
        if problems:
            ok_all = False
        ev_txt = ", ".join(f"{e['code']}x{sum(1 for x in r['events'] if x['code']==e['code'])}"
                           for e in r["events"]) or "-"
        print(f"{tag:<18} {r['overall']:<6} {r['level']:<6} {ev_txt:<28} {status}")

    if not ok_all:
        raise SystemExit(1)
    print("\n全部回归场景通过")


if __name__ == "__main__":
    main()
