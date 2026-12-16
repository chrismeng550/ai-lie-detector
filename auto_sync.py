"""后台自动同步：检测项目文件变化，稳定后自动 commit + push 到 GitHub。

用法：
  .venv\\Scripts\\python auto_sync.py                 # 默认每 10 秒检查，变更稳定 15 秒后提交
  .venv\\Scripts\\python auto_sync.py --interval 20 --stable 30

注意：
  - 首次使用需要先在网页建好空仓库，并 git remote add origin <地址>，
    然后手动执行一次 sync_push.bat 完成 GitHub 登录（会弹凭证窗口）。
  - 脚本只提交已被 git 跟踪或未被 .gitignore 排除的文件；
    output/、.venv/、.env 等都不会被提交。
  - 正在写文件写一半时不会立刻提交，需等变更“静默”stable 秒。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(ROOT, "auto_sync.log")


def run(cmd, timeout=120):
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def git(*args, timeout=120):
    return run(["git", *args], timeout=timeout)


def has_remote():
    code, out, _ = git("remote")
    return code == 0 and bool(out.strip())


def dirty():
    code, out, _ = git("status", "--porcelain")
    return code == 0 and bool(out.strip()), out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=int, default=10, help="检查间隔（秒）")
    ap.add_argument("--stable", type=int, default=15, help="变更稳定多久后提交（秒）")
    args = ap.parse_args()

    log("auto_sync started")
    if not has_remote():
        log("NO REMOTE: please add origin first (see PROGRESS.md). Exiting.")
        return 1

    last_change = None
    last_sig = ""
    while True:
        try:
            changed, sig = dirty()
            now = time.time()
            if changed:
                if sig != last_sig:
                    last_sig = sig
                    last_change = now
                    log(f"change detected ({len(sig.splitlines())} files), waiting stable {args.stable}s")
                elif last_change is not None and now - last_change >= args.stable:
                    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    c1, o1, e1 = git("add", "-A")
                    if c1 != 0:
                        log(f"git add failed: {e1 or o1}")
                        last_change = now
                        time.sleep(args.interval)
                        continue
                    c2, o2, e2 = git("commit", "-m", f"auto sync {stamp}")
                    if c2 != 0 and "nothing to commit" not in (o2 + e2).lower():
                        log(f"git commit failed: {e2 or o2}")
                        last_change = now
                        time.sleep(args.interval)
                        continue
                    c3, o3, e3 = git("push", timeout=180)
                    if c3 != 0:
                        log(f"git push FAILED (will retry): {e3 or o3}")
                    else:
                        log("pushed to GitHub OK")
                    last_change = None
                    last_sig = ""
            else:
                last_change = None
                last_sig = ""
            time.sleep(args.interval)
        except KeyboardInterrupt:
            log("auto_sync stopped by user")
            return 0
        except Exception as e:
            log(f"unexpected error: {e}")
            time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
