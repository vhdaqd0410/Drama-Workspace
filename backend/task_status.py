"""工作台和桌面浮窗共享的实时任务快照，读取内存，不扫描项目或素材目录。"""
import time
import re
import threading
import episode_number
import task_registry


def live_tasks(engine=None, qa_engine=None):
    tasks = {}
    names = {"qa":"质检","delivery":"交付","deliver":"回传","sync":"同步","upload":"分秒帧","fm_review":"批注核对"}
    def put(project, kind, record):
        kind = "deliver" if kind == "delivery" else kind
        record = dict(record)
        pct = max(0,min(99,int(record.get("pct") or 0)))
        key=(project,kind)
        tasks[key] = dict(id=record.get("id") or "%s:%s"%(kind,project), type=kind,
            kind=record.get("kind_label") or names.get(kind,"任务"), project=project,
            detail=record.get("message") or "", current=int(record.get("current") or 0),
            total=int(record.get("total") or 0),pct=pct, tab="qa" if kind=="qa" else "dashboard",
            path=record.get("path") or record.get("dst") or "",live=True,
            unit=record.get("unit") or ("视频" if kind in ("qa","fm_review") else "文件"),
            started_at=record.get("started_at"), updated_at=record.get("updated_at") or time.time())
    for r in task_registry.active():
        put(r["project"],r["kind"],r)
    if engine is not None:
        with engine._lock:
            delivery=[(name,dict(r)) for name,r in engine._deliver_tasks.items()]
            sync=[(name,dict(r)) for name,r in engine._sync_heartbeat.items()]
        for name,r in delivery:
            if r.get("status") not in ("starting","running","copying","start"):
                tasks.pop((name,"deliver"),None)
                continue
            put(name,"deliver",r)
        for name,r in sync:
            put(name,"sync",r)
    if qa_engine is not None:
        with qa_engine._progress_lock:
            latest={name:dict(r) for name,r in qa_engine._latest_progress.items()}
        for name,r in latest.items():
            if not qa_engine.is_running(name):
                tasks.pop((name,"qa"),None)
                continue
            total=r.get("total") or 0
            put(name,"qa",dict(current=r.get("done"),total=total,
                pct=r.get("progress") or (100*(r.get("done") or 0)/max(1,total)),
                message=r.get("current_video") or ("生成报告中" if r.get("done")==total else "正在检测")))
    import fm_upload
    upload=fm_upload.snapshot()
    if fm_upload.is_uploading():
        q=upload.get("queue") or {}
        total=q.get("total") or 0
        byte_total=upload.get("total") or 0
        pct=(100*upload.get("loaded",0)/byte_total) if byte_total else 0
        detail=("等待 %d 项 · 上传中 %d 项"%(q.get("pending",0),q.get("running",0)))
        if q.get("failed"):detail+=" · %d 项待重试"%q["failed"]
        put("分秒帧上传","upload",dict(current=q.get("done",0),total=total,pct=pct,
            message=detail,unit="文件",id="upload:"+str(q.get("batch") or "")))
    return list(tasks.values())


class DesktopProgress:
    """浮窗直接使用首页结果。缓存未命中时只登记一次检查，慢盘不阻塞实时任务。"""

    def __init__(self, engine):
        self.engine = engine
        self.lock = threading.Lock()
        self.pending = {}
        self.reading = set()
        self.retry = {}

    def snapshot(self, name, project, refresh=False):
        cached = self.engine.cached_episode_status(name, project)
        with self.lock:
            if name in self.pending or name in self.reading:
                return None, "正在核对成片"
            if not refresh and cached:
                self.retry.pop(name, None)
                return cached, ""
            now = time.monotonic()
            if not refresh and now < self.retry.get(name, 0):
                return None, "未读到成片目录，稍后重试"
            if len(self.pending) < 128:
                self.pending[name] = refresh
                if len(self.reading) < 2:
                    self._start_next()
            return None, "正在核对成片"

    def _start_next(self):
        name = next(iter(self.pending))
        force = self.pending.pop(name)
        self.reading.add(name)
        try:
            threading.Thread(target=self._read, args=(name, force),
                             name="desktop-output", daemon=True).start()
        except RuntimeError:
            self.reading.discard(name)
            self.retry[name] = time.monotonic() + 20

    def _read(self, name, force):
        while True:
            try:
                ok = bool((self.engine.get_episode_status(name, force=force) or {}).get("ok"))
            except Exception:
                ok = False
            with self.lock:
                self.reading.discard(name)
                now = time.monotonic()
                self.retry = {n:t for n,t in self.retry.items() if n != name and t > now}
                if not ok:
                    self.retry[name] = now + 20
                if not self.pending:
                    return
                name = next(iter(self.pending))
                force = self.pending.pop(name)
                self.reading.add(name)


def desktop_tasks(engine, qa, monitored, refresh=False):
    """实时任务优先。隐藏、悬停和展开只读同一份快照。"""
    tasks = live_tasks(engine, qa)
    running = {t["project"] for t in tasks}
    monitored = set(monitored).difference(engine.db.voided_names())
    projects = engine.db.desktop_projects(monitored)
    for name, project in projects.items():
        if name in running:
            continue
        if project["sync_status"] == "syncing":
            detail = project.get("sync_progress") or "同步中"
            match = re.search(r"(\d{1,3})\s*%", detail)
            tasks.append(dict(type="sync", kind="同步", project=name, live=True, detail=detail,
                              pct=min(99, int(match[1])) if match else 0, current=0, total=0, tab="dashboard"))
            continue
        pinned = name in monitored
        editing = project["custom_status"] == "剪辑中"
        if not (pinned or editing):
            continue
        status, detail = engine.desktop_progress.snapshot(name, project, refresh)
        row = dict(type="edit",kind="剪辑中" if editing else "监控",project=name,pinned=pinned,live=False,
                   total=episode_number.required_total(project),current=0,pct=None,tab="dashboard",detail=detail)
        if status:
            total = int(status.get("total") or row["total"])
            missing = status.get("missing") or []
            current = int(status.get("current_count") or 0)
            pending = int(status.get("pending_count") or 0)
            if total:
                current = max(0, min(current,total-len(missing)))
            pct = min(99 if pending or missing else 100, int(100*current/total)) if total else None
            if pending:
                detail = "%d 个文件正在写入" % pending
            elif not status.get("output_found",True):
                detail = "尚未找到成片目录"
            elif missing:
                detail = "还差 %d 集" % len(missing)
            elif total and current >= total:
                detail = "已收齐"
            else:
                detail = "待确认总集数" if not total else "等待输出"
            row.update(total=total,current=current,pct=pct,detail=detail,pending_count=pending,
                       editor_missing=status.get("editor_missing") or [])
        tasks.append(row)
    for name in monitored.difference(projects, running):
        tasks.append(dict(type="edit",kind="监控",project=name,detail="不在当前库",
                          current=0,total=0,pct=None,tab="dashboard",live=False,pinned=True))
    tasks.sort(key=lambda t: (not t.get("live"),not t.get("pinned"),t.get("project") or ""))
    return tasks
