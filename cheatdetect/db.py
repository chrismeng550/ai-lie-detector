"""监控数据入库（MySQL）+ 断网本地缓存补传。

设计目标：
  1) 实时监控 / 录像分析产生的数据统一写入 MySQL，供其他项目模块调用；
  2) 断网时先把数据落到本地队列目录，网络恢复后自动补传，数据不丢；
  3) 数据库不可用时静默降级为纯本地文件，不影响考试监控主流程。

配置来自 .env（或进程环境变量）：
  DB_ENABLED, DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_QUEUE_DIR
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Dict, List, Optional

try:
    import pymysql
    from pymysql.cursors import DictCursor
except ImportError:  # 未装驱动时也不影响程序启动
    pymysql = None
    DictCursor = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_env():
    """把项目根目录 .env 里的 KEY=VALUE 读入环境变量（不覆盖已有值）。"""
    path = os.path.join(ROOT, ".env")
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


_load_env()


class DBConfig:
    """开发者：Mengxc"""
    def __init__(self):
        self.enabled = os.getenv("DB_ENABLED", "1").strip() not in ("0", "", "false", "False")
        self.host = os.getenv("DB_HOST", "127.0.0.1")
        self.port = int(os.getenv("DB_PORT", "3306") or 3306)
        self.user = os.getenv("DB_USER", "ai_detector")
        self.password = os.getenv("DB_PASSWORD", "ai_detector_pwd")
        self.database = os.getenv("DB_NAME", "ai_lie_detector")
        qd = os.getenv("DB_QUEUE_DIR", "output/db_queue")
        self.queue_dir = qd if os.path.isabs(qd) else os.path.join(ROOT, qd)


_cfg: Optional[DBConfig] = None
_lock = threading.Lock()


def config() -> DBConfig:
    global _cfg
    if _cfg is None:
        _cfg = DBConfig()
    return _cfg


def reload_config():
    """配置变更后重新读取（改 .env 后调用）。"""
    global _cfg
    _cfg = None


def connect():
    """建立数据库连接；驱动缺失或未启用时返回 None。"""
    cfg = config()
    if not cfg.enabled or pymysql is None:
        return None
    return pymysql.connect(
        host=cfg.host, port=cfg.port, user=cfg.user,
        password=cfg.password, database=cfg.database,
        charset="utf8mb4", connect_timeout=5,
        cursorclass=DictCursor, autocommit=False,
    )


def available() -> bool:
    """数据库是否可用（用于界面状态显示）。"""
    conn = None
    try:
        conn = connect()
        if conn is None:
            return False
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return True
    except Exception:
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# ----------------------------------------------------------------------
# 断网本地缓存队列
# ----------------------------------------------------------------------
def _queue_path() -> str:
    d = config().queue_dir
    os.makedirs(d, exist_ok=True)
    return d


def _queue_put(payload: dict) -> str:
    d = _queue_path()
    name = f"{time.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}.json"
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, default=str)
    return path


def pending_count() -> int:
    """待补传的记录条数。"""
    d = config().queue_dir
    if not os.path.isdir(d):
        return 0
    return len([f for f in os.listdir(d) if f.endswith(".json")])


# ----------------------------------------------------------------------
# 写入
# ----------------------------------------------------------------------
# exam_session 表中允许从 payload 写入的列（不含自增 id / created_at / 统计派生列）
_SESSION_FIELDS = (
    "session_no", "source", "started_at", "ended_at", "duration_sec",
    "face_enrolled", "max_risk", "mean_risk", "violation_sec",
    "event_count", "violation_types", "report_html", "result_json",
    # 考生/用户
    "user_id", "user_no", "user_name", "hospital_id", "hospital_name",
    "dept_id", "dept_name", "ward_id", "ward_name", "job_title", "role",
    # 考试/试卷
    "paper_id", "paper_name", "exam_name", "exam_type", "exam_batch",
    "exam_start_at", "exam_end_at", "attempt_no",
    # 监考/设备/合规
    "invigilator_id", "invigilator_name", "device_no", "device_ip",
    "consent_confirmed",
    # 兼容/扩展
    "exam_id", "candidate_id", "meta",
)

# payload 键 -> 表列名（名字不一致的在这里映射）
_PAYLOAD_TO_COLUMN = {
    "duration": "duration_sec",
    "violation_seconds": "violation_sec",
}

# 数值/布尔型字段，需要显式转换
_BOOL_FIELDS = {"face_enrolled", "consent_confirmed"}
_INT_FIELDS = {"event_count", "violation_types", "attempt_no"}


def _insert_session(cur, p: dict) -> int:
    """动态拼列写入会话：payload 里有值的列才写，便于后续加字段免改代码。"""
    data = dict(p)
    # 派生统计列
    data.setdefault("event_count", len(data.get("events", [])))
    data.setdefault("violation_types", len(data.get("stats", [])))

    # 先把 payload 的键统一归一到表列名（如 duration -> duration_sec）
    by_column = {}
    for key, value in data.items():
        column = _PAYLOAD_TO_COLUMN.get(key, key)
        if column in _SESSION_FIELDS:
            by_column[column] = value

    cols, vals = [], []
    for col in _SESSION_FIELDS:
        if col not in by_column or by_column[col] is None:
            continue
        value = by_column[col]
        if col in _BOOL_FIELDS:
            value = int(bool(value))
        elif col in _INT_FIELDS:
            value = int(value or 0)
        elif col == "meta" and isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False)
        cols.append(col)
        vals.append(value)

    sql = (f"INSERT INTO exam_session ({','.join(cols)}) "
           f"VALUES ({','.join(['%s'] * len(cols))})")
    cur.execute(sql, vals)
    return cur.lastrowid


def _write_one(conn, p: dict) -> int:
    """把一个会话 payload 完整写入库，返回 session 主键。"""
    with conn.cursor() as cur:
        sid = _insert_session(cur, p)

        for e in p.get("events", []):
            cur.execute(
                """INSERT INTO violation_event
                   (session_id,event_time,event_code,label,severity,score,detail,snapshot)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (sid, float(e.get("time", e.get("t", 0))), e.get("code", ""),
                 e.get("label", ""), int(e.get("severity", 1)),
                 float(e.get("score", 0)), e.get("detail") or None,
                 e.get("snapshot") or None))

        for s in p.get("stats", []):
            cur.execute(
                """INSERT INTO violation_stat
                   (session_id,event_code,label,count,duration_sec,max_severity)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (sid, s.get("code", ""), s.get("label", ""),
                 int(s.get("count", 0)), float(s.get("duration", 0)),
                 int(s.get("severity", 1))))

        # 风险样本降采样：最多存 600 条，避免单会话数据过大
        samples = p.get("samples", [])
        step = max(1, len(samples) // 600)
        for i, sm in enumerate(samples[::step]):
            conds = sm.get("conditions", [])
            cur.execute(
                """INSERT INTO risk_sample
                   (session_id,sample_index,time_sec,risk,conditions,face_count)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (sid, i, float(sm.get("t", 0)), float(sm.get("risk", 0)),
                 json.dumps(conds, ensure_ascii=False),
                 int(sm.get("face_count", 0) or 0)))

        for ft, fp in (("html", p.get("report_html")),
                       ("json", p.get("result_json"))):
            if fp and os.path.isfile(fp):
                cur.execute(
                    """INSERT INTO report_file (session_id,file_type,file_path,file_size)
                       VALUES (%s,%s,%s,%s)""",
                    (sid, ft, fp, os.path.getsize(fp)))
    conn.commit()
    return sid


def save_session(payload: dict) -> dict:
    """写入一个监控会话。失败时落本地队列，返回状态字典。

    payload 关键字段：
      session_no, source, started_at, ended_at, duration, face_enrolled,
      max_risk, mean_risk, violation_seconds, events(list), stats(list),
      samples(list), report_html, result_json, exam_id, candidate_id, meta
    """
    payload = dict(payload)
    payload.setdefault("session_no", time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:8])
    payload.setdefault("queued_at", time.strftime("%Y-%m-%d %H:%M:%S"))

    cfg = config()
    if not cfg.enabled:
        return {"ok": False, "mode": "disabled", "queued": False}

    conn = None
    try:
        conn = connect()
        if conn is None:
            raise RuntimeError("数据库未启用或驱动缺失")
        sid = _write_one(conn, payload)
        return {"ok": True, "mode": "mysql", "session_id": sid}
    except Exception as e:
        # 断网/库不可用 → 落本地队列，等恢复后补传
        qpath = _queue_put(payload)
        return {"ok": False, "mode": "queued", "error": str(e), "queue_file": qpath}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def flush_queue(limit: int = 200) -> dict:
    """补传本地队列。返回 {sent, failed, remaining}。"""
    d = config().queue_dir
    if not os.path.isdir(d):
        return {"sent": 0, "failed": 0, "remaining": 0}
    files = sorted(f for f in os.listdir(d) if f.endswith(".json"))
    sent = failed = 0
    conn = None
    try:
        conn = connect()
        if conn is None:
            raise RuntimeError("数据库不可用")
        for name in files[:limit]:
            path = os.path.join(d, name)
            try:
                with open(path, encoding="utf-8") as f:
                    payload = json.load(f)
                _write_one(conn, payload)
                os.remove(path)
                sent += 1
            except Exception:
                failed += 1
    except Exception:
        failed = len(files[:limit])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return {"sent": sent, "failed": failed, "remaining": pending_count()}


# ----------------------------------------------------------------------
# 查询（供其他项目模块调用）
# ----------------------------------------------------------------------
def list_sessions(limit: int = 50, candidate_id: Optional[str] = None) -> List[dict]:
    conn = None
    try:
        conn = connect()
        if conn is None:
            return []
        with conn.cursor() as cur:
            if candidate_id:
                cur.execute(
                    "SELECT * FROM exam_session WHERE candidate_id=%s "
                    "ORDER BY started_at DESC LIMIT %s", (candidate_id, limit))
            else:
                cur.execute(
                    "SELECT * FROM exam_session ORDER BY started_at DESC LIMIT %s", (limit,))
            return list(cur.fetchall())
    except Exception:
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_session_detail(session_id: int) -> dict:
    """取某次会话的全部数据（事件/统计/样本/文件），供其他模块直接用。"""
    conn = None
    try:
        conn = connect()
        if conn is None:
            return {}
        out = {"session": None, "events": [], "stats": [], "samples": [], "files": []}
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM exam_session WHERE id=%s", (session_id,))
            out["session"] = cur.fetchone()
            for key, table, order in (
                ("events", "violation_event", "event_time"),
                ("stats", "violation_stat", "id"),
                ("samples", "risk_sample", "sample_index"),
                ("files", "report_file", "id"),
            ):
                cur.execute(f"SELECT * FROM {table} WHERE session_id=%s ORDER BY {order}",
                            (session_id,))
                out[key] = list(cur.fetchall())
        return out
    except Exception:
        return {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
