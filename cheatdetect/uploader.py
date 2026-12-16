"""录像上传 / 预警上报。

默认走本地归档目录，不需要任何服务器；配置 endpoint 后改走 HTTP POST。
"""
from __future__ import annotations

import json
import os
import shutil
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class UploadConfig:
    """开发者：Mengxc"""
    mode: str = "local"                 # local | http
    local_dir: str = "output/cheat_upload"
    endpoint: str = ""                  # HTTP 接收地址，例如 http://127.0.0.1:8000/api
    token: str = ""
    timeout: float = 10.0
    headers: Dict[str, str] = field(default_factory=dict)


class Uploader:
    """开发者：Mengxc"""
    def __init__(self, cfg: Optional[UploadConfig] = None):
        self.cfg = cfg or UploadConfig()
        os.makedirs(self.cfg.local_dir, exist_ok=True)

    # ------------------------------------------------------------------
    def _date_dir(self) -> str:
        d = os.path.join(self.cfg.local_dir, time.strftime("%Y%m%d"))
        os.makedirs(d, exist_ok=True)
        return d

    def _post(self, url: str, data: bytes, content_type: str) -> dict:
        headers = dict(self.cfg.headers)
        headers["Content-Type"] = content_type
        if self.cfg.token:
            headers["Authorization"] = f"Bearer {self.cfg.token}"
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return {"ok": True, "status": resp.status, "body": body[:500]}

    # ------------------------------------------------------------------
    def upload_video(self, path: str, meta: Optional[dict] = None) -> dict:
        if not path or not os.path.isfile(path):
            return {"ok": False, "error": f"文件不存在：{path}"}
        meta = meta or {}
        if self.cfg.mode != "http" or not self.cfg.endpoint:
            dest_dir = self._date_dir()
            dest = os.path.join(dest_dir, os.path.basename(path))
            shutil.copy2(path, dest)
            sidecar = os.path.splitext(dest)[0] + ".json"
            with open(sidecar, "w", encoding="utf-8") as f:
                json.dump({"file": os.path.basename(dest), "meta": meta,
                           "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                          f, ensure_ascii=False, indent=2)
            return {"ok": True, "mode": "local", "path": dest, "sidecar": sidecar}

        boundary = "----cheatdetect" + uuid.uuid4().hex
        with open(path, "rb") as f:
            video_bytes = f.read()
        meta_bytes = json.dumps(meta or {}, ensure_ascii=False).encode("utf-8")
        parts = []
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(('Content-Disposition: form-data; name="meta"\r\n\r\n').encode())
        parts.append(meta_bytes + b"\r\n")
        parts.append(f"--{boundary}\r\n".encode())
        parts.append((f'Content-Disposition: form-data; name="file"; '
                      f'filename="{os.path.basename(path)}"\r\n').encode())
        parts.append(b"Content-Type: video/mp4\r\n\r\n")
        parts.append(video_bytes + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        try:
            out = self._post(self.cfg.endpoint.rstrip("/") + "/upload",
                             b"".join(parts),
                             f"multipart/form-data; boundary={boundary}")
            out["mode"] = "http"
            out["path"] = path
            return out
        except Exception as e:
            return {"ok": False, "mode": "http", "error": str(e)}

    # ------------------------------------------------------------------
    def send_alert(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.cfg.mode == "http" and self.cfg.endpoint:
            try:
                out = self._post(self.cfg.endpoint.rstrip("/") + "/alert",
                                 body, "application/json; charset=utf-8")
                out["mode"] = "http"
                return out
            except Exception as e:
                return {"ok": False, "mode": "http", "error": str(e)}

        alert_dir = os.path.join(self._date_dir(), "alerts")
        os.makedirs(alert_dir, exist_ok=True)
        name = f"alert_{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:6]}.json"
        path = os.path.join(alert_dir, name)
        with open(path, "wb") as f:
            f.write(body)
        return {"ok": True, "mode": "local", "path": path}
