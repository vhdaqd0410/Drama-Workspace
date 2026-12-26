"""工作台和桌面浮窗共享的实时任务快照，读取内存，不扫描项目或素材目录。"""
import time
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
