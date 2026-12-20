# -*- coding: utf-8 -*-
"""统一任务表：所有持续任务（同步 / 回传 / 交付 / 质检）的唯一真相源。

设计意图
--------
以前每类任务的进度各存一处：回传在 deliver._deliver_tasks、质检在
qa_engine._latest_progress、同步在数据库字段。三套判定、三种失效方式。

这里提供一张内存表，业务只在「开始 / 更新 / 结束」三个时机写它，
对外（/api/tasks/active、悬浮窗、任务栏提示）只读这一张表。
读不到的老路径仍可回退，便于逐步迁移。
"""
import threading
import time

_LOCK = threading.Lock()
_TASKS = {}          # task_id -> dict
_SEQ = [0]

# 超过这个时间没更新的 running 任务会被自动判为中断
STALE_SECONDS = 600
# 结束后保留多久（供查询/排查），之后清理
KEEP_FINISHED_SECONDS = 1800


def start(kind, project, total=0, message="", path=""):
    """登记一个任务开始，返回 task_id。"""
    with _LOCK:
        _SEQ[0] += 1
        tid = "%s:%s:%d" % (kind, project, _SEQ[0])
        _TASKS[tid] = {
            "id": tid,
            "kind": kind,                 # sync / deliver / delivery / qa
            "project": project or "",
            "status": "running",
            "current": 0,
            "total": int(total or 0),
            "pct": 0,
            "message": message or "",
            "path": path or "",
            "started_at": time.time(),
            "updated_at": time.time(),
        }
        return tid


def update(tid, current=None, total=None, message=None, path=None, pct=None):
    with _LOCK:
        t = _TASKS.get(tid)
        if not t:
            return False
        if current is not None:
            t["current"] = int(current)
        if total is not None:
            t["total"] = int(total)
        if message is not None:
            t["message"] = str(message)
        if path is not None:
            t["path"] = str(path)
        t["updated_at"] = time.time()
        _t = t.get("total") or 0
        if pct is not None:
            t["pct"] = max(0,min(99,int(pct)))
        elif _t > 0:
            t["pct"] = max(0, min(99, int(t.get("current", 0) * 100 / _t)))
        return True


def finish(tid, status="done", message=None, path=None):
    with _LOCK:
        t = _TASKS.get(tid)
        if not t:
            return False
        t["status"] = status
        t["updated_at"] = time.time()
        if status == "done":
            t["pct"] = 100
            if t.get("total"):
                t["current"] = t["total"]
        if message is not None:
            t["message"] = str(message)
        if path is not None:
            t["path"] = str(path)
        return True


def get(tid):
    with _LOCK:
        t = _TASKS.get(tid)
        return dict(t) if t else None


def active():
    """返回所有仍在运行的任务（已剔除长时间无更新的）。"""
    now = time.time()
    out = []
    with _LOCK:
        for k in list(_TASKS.keys()):
            t = _TASKS[k]
            age = now - t.get("updated_at", 0)
            if t.get("status") == "running" and age > STALE_SECONDS:
                t["status"] = "interrupted"
                t["message"] = "长时间无更新，已判为中断"
            if t.get("status") == "running":
                out.append(dict(t))
            elif age > KEEP_FINISHED_SECONDS:
                _TASKS.pop(k, None)
    out.sort(key=lambda x: x.get("started_at") or 0)
    return out


def snapshot():
    """全部任务（含已结束），供排查。"""
    with _LOCK:
        return [dict(v) for v in _TASKS.values()]


def clear():
    with _LOCK:
        _TASKS.clear()
