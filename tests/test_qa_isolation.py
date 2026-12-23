import detection as d


def test_worker_death_is_one_failed_episode(tmp_path, monkeypatch):
    folder = tmp_path / "成片"
    folder.mkdir()
    for n in ("1", "2"):
        (folder / (n+".mp4")).touch()
    worker = tmp_path / "stub.py"
    worker.write_text("""import json, os, sys
base, video, info = json.load(sys.stdin)
if video == '1.mp4':
    os._exit(17)
print(json.dumps(dict(video='2', status='pass', issues=[])))
""", encoding="utf8")
    monkeypatch.setattr(d, "__file__", str(worker))
    monkeypatch.setattr(d, "get_video_info", lambda path: dict(width=320,height=240,fps=25))
    def forbidden(*a):
        raise AssertionError("decoder ran in parent")
    monkeypatch.setattr(d, "process_single_video", forbidden)
    seen = []
    rows, info = d.run_detection_batch(str(tmp_path), dict(cp_folder="成片",workers=2),
                                       on_result=seen.append)
    assert [(r["video"],r["status"]) for r in rows] == [("1","fail"),("2","pass")]
    assert "17" in rows[0]["details"]
    assert len(seen) == 2
    assert info["batch_videos_completed"] == 2


def test_interrupted_runs_are_not_active_or_passed(tmp_db):
    from flask import Flask
    from types import SimpleNamespace
    from enhanced_routes import _register_enhanced_routes
    app = Flask(__name__)
    tmp_db.create_qa_run("中断")
    tmp_db.create_qa_run("重试")
    tmp_db.create_qa_run("重试")
    qa = SimpleNamespace(is_running=lambda name: name == "重试")
    _register_enhanced_routes(app, tmp_db, qa_engine=qa)
    data = app.test_client().get("/api/qa/summary").get_json()
    assert data["running_count"] == 1
    assert data["by_status"]["pass"] == []
    assert data["by_status"]["running"][0]["project_name"] == "重试"


def test_parent_uses_external_decoder(monkeypatch):
    from types import SimpleNamespace
    calls = []
    def ffmpeg(*args, **kwargs):
        calls.append(args[0])
        return SimpleNamespace(stdout=bytes(12), returncode=0)
    monkeypatch.setattr(d.subprocess, "run", ffmpeg)
    assert d._extract_full_rgb_frame("test.mp4", .2, 2, 2).shape == (2,2,3)
    assert len(calls) == 1


def test_windows_job_attaches_to_worker():
    import subprocess
    import sys
    import pytest
    if sys.platform != "win32":
        pytest.skip("Windows job object")
    win32job = pytest.importorskip("win32job")
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"],
                          creationflags=d.SUBPROCESS_FLAGS) as proc:
        job = d._video_job(proc)
        assert job is not None
        try:
            stats = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)
            assert stats["ActiveProcesses"] == 1
        finally:
            job.Close()
        proc.wait(timeout=1)
