"""隔离复现回传权限、进度和分秒帧上传队列，不访问生产目录。"""
import os
from pathlib import Path
from unittest.mock import Mock
import pytest


def test_readonly_source_metadata_does_not_fail_delivery(engine, tmp_path, monkeypatch):
    import sync
    src, dst = tmp_path/"source", tmp_path/"dest"
    src.mkdir()
    (src/"1.mp4").write_bytes(b"movie")
    monkeypatch.setattr(sync.shutil, "copystat", Mock(side_effect=PermissionError(5, "拒绝访问")))
    assert engine._copy_dir(src, dst, None)[0]
    assert (dst/"1.mp4").read_bytes() == b"movie"


def test_copy_progress_updates_the_registered_task(engine, tmp_path, monkeypatch):
    import task_registry as tr
    tr.clear()
    engine.db.upsert_project("P", "", "")
    tid = tr.start("delivery", "P")
    task = dict(status="running", current=0, total=2, pct=0, task_id=tid)
    engine._deliver_tasks["P"] = task
    def fake(src, dst, patterns, progress=None, transfer_progress=None):
        progress(1, 2)
        assert tr.get(tid)["pct"] == 50
        progress(2, 2)
        return True, "ok"
    monkeypatch.setattr(engine, "_copy_dir", fake)
    assert engine._copy_with_progress("P", task, "", "")[0]
    tr.clear()


def test_upload_pending_queue_never_reports_complete(monkeypatch):
    import fm_upload as fm
    fm.reset()
    fired=[]
    fm.set_done_callback(fired.append)
    class Timer:
        def __init__(self, secs, callback, *args, **kwargs):self.callback=callback
        def start(self):pass
        def cancel(self):pass
    monkeypatch.setattr(fm.threading, "Timer", Timer)
    fm.report(1, 2, 3, queue=dict(total=3, pending=2, running=1, done=0, failed=0, complete=False, batch="A"))
    fm.report(0, 3, 3, queue=dict(total=3, pending=2, running=0, done=1, failed=0, complete=False, batch="A"))
    fm._fire_done()
    assert not fired and fm.is_uploading()
    fm.report(0, 9, 9, queue=dict(total=3, pending=0, running=0, done=3, failed=0, complete=True, batch="A"))
    fm._fire_done()
    fm._fire_done()
    assert len(fired)==1 and not fm.is_uploading()
    fm.reset()



def test_live_frontend_regressions():
    import subprocess
    subprocess.run(["node",str(Path(__file__).with_name("live_checks.js"))],check=True)



@pytest.mark.skipif(os.name!="nt", reason="Windows shell")
def test_windows_shell_copies_and_preserves_existing(tmp_path):
    from windows_transfer import copy_files
    src,dest=tmp_path/"源.mp4",tmp_path/"dest"/"目标.mp4"
    src.write_bytes(b"real-shell-copy")
    dest.parent.mkdir()
    events=[]
    copy_files([(src,dest)],lambda *e: events.append(e),silent=True)
    assert src.read_bytes()==dest.read_bytes()
    assert events[-1][0:2]==(1,1)
    with pytest.raises(FileExistsError):
        copy_files([(src,dest)],silent=True)
    assert dest.read_bytes()==b"real-shell-copy"


def test_shared_snapshot_has_one_live_delivery_and_real_qa(engine):
    from types import SimpleNamespace
    from threading import Lock
    import task_registry as tr
    from task_status import live_tasks
    tr.clear()
    tr.start("delivery","P",total=10)
    engine._deliver_tasks["P"]=dict(status="running",pct=42,current=2,total=10,message="复制中")
    qa=SimpleNamespace(_progress_lock=Lock(),_latest_progress={"Q":dict(done=3,total=4,progress=75)},
                       is_running=lambda name:True)
    rows=live_tasks(engine,qa)
    assert len(rows)==2
    delivery=next(r for r in rows if r["project"]=="P")
    assert delivery["pct"]==42 and delivery["current"]==2
    quality=next(r for r in rows if r["type"]=="qa")
    assert quality["pct"]==75 and quality["current"]==3
    tr.clear()
