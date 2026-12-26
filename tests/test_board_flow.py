"""首页只查有实际工作量的项目，状态和目录改变时不使用过期检测。"""
import os
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_board_only_checks_group_candidates_and_keeps_backlog(engine, monkeypatch):
    root = Path(engine.nas["group_root"])
    (root / "制作中").mkdir(parents=True, exist_ok=True)
    (root / "00已完成" / "已归档").mkdir(parents=True, exist_ok=True)
    (root / "文件").write_bytes(b"")
    for name in ["制作中", "待同步A", "待同步B", "已归档", "另设路径"]:
        engine.db.upsert_project(name, str(root.parent / "prod" / name),
                                 str(root / name) if name != "另设路径" else str(root.parent / "other"),
                                 str(root.parent / "prod"))
    worker = Mock()
    monkeypatch.setattr(engine, "_start_delivery_check_background", worker)
    monkeypatch.setattr(engine, "start_delivery_stats_warmup", Mock())
    with monkeypatch.context() as m:
        calls = Mock(wraps=os.path.isdir)
        m.setattr(os.path, "isdir", calls)
        result = engine.get_projects_enriched()
    assert len(result["production"]) == 4
    assert [p["name"] for p in result["group_all"]] == ["制作中"]
    assert [p["name"] for p in result["group_completed"]] == ["已归档"]
    assert {p["name"] for p in worker.call_args.args[0]} == {"制作中", "另设路径"}
    assert not any(str(root / "制作中") == str(c.args[0]) for c in calls.call_args_list)
    worker.reset_mock()
    monkeypatch.setitem(engine.nas, "group_root", str(root / "离线"))
    assert engine.get_projects_enriched()["group_unavailable"]
    assert not worker.called


def test_waiting_for_sync_is_not_in_production():
    from scan import compute_overview_stats
    rows = [dict(name=name, custom_status=status, project_month="2026-12", total_episodes=count)
            for name, status, count in [("壳", "待同步", 0), ("有分集", "待同步", 30),
                                        ("开工", "剪辑中", 30)]]
    stats = compute_overview_stats(rows, [], [], "2026-12")
    assert stats["total"] == 2
    assert stats["producing"] == 1


def test_slow_nas_validation_does_not_freeze_task_updates(engine, monkeypatch):
    entered, release = Event(), Event()
    key = "group|demo"
    engine._output_dir_cache[key] = ["slow"]
    def isdir(path):
        entered.set()
        release.wait(3)
        return True
    seen = []
    monkeypatch.setattr(os.path, "isdir", isdir)
    thread = Thread(target=lambda: seen.append(engine._find_output_dirs("group", "demo")))
    thread.start()
    try:
        assert entered.wait(1)
        assert engine._lock.acquire(timeout=.2), "NAS 等待时不应持有全局任务锁"
        try:
            engine._output_dir_cache[key] = ["new"]
        finally:
            engine._lock.release()
    finally:
        release.set()
        thread.join(3)
    assert seen == [["new"]]


@pytest.mark.parametrize("status", ["待交付", "待质检", "质检中", "交付中", "已完成", "剪辑中"])
def test_first_output_cannot_overwrite_delivery_phase_or_newer_work(engine, monkeypatch, status):
    import deliver
    monkeypatch.setattr(deliver, "threading", SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=target)))
    db = engine.db
    db.upsert_project("demo", "", "")
    db.update_project_status("demo", custom_status=status, delivery_status="partial")
    def check(name):
        if status == "剪辑中":
            db.update_project_status(name, custom_status="待交付")
        return "delivered"
    monkeypatch.setattr(engine, "check_delivery_status", check)
    engine._start_delivery_check_background([db.get_project("demo")])
    assert db.get_project("demo")["delivery_status"] == "partial"


def test_notification_query_limits_payload(engine):
    db = engine.db
    for name in ("今天", "明天", "空壳"):
        db.upsert_project(name, "", "")
    db.update_project_status("今天", delivered_date="2026-12-26")
    db.update_project_status("明天", due_date="2026-12-27")
    projects = db.delivery_reminder_projects()
    assert {p["name"] for p in projects} == {"今天", "明天"}
    assert "episode_plan" not in projects[0]


def test_partial_network_file_is_not_delivered(engine, tmp_path, monkeypatch):
    src, dst = tmp_path / "source", tmp_path / "target"
    src.mkdir()
    dst.mkdir()
    engine.db.upsert_project("test", str(dst), str(src))
    monkeypatch.setattr(engine, "_find_output_dirs", lambda base, name: [base])
    (src / "01.mp4").write_bytes(b"full")
    (dst / "01.mp4").write_bytes(b"fu")
    assert engine.check_delivery_status("test") != "delivered"
    (dst / "01.mp4").write_bytes(b"full")
    assert engine.check_delivery_status("test") == "delivered"
    with monkeypatch.context() as m:
        m.setattr(os, "scandir", Mock(side_effect=PermissionError()))
        assert engine.check_delivery_status("test") is None


def test_late_status_never_overwrites_active_project(engine):
    db = engine.db
    db.upsert_project("test", "", "")
    project = db.get_project("test")
    db.update_project_status("test", custom_status="待交付")
    assert not db.apply_detected_delivery(project, "delivered", "2026-12-26 10:12:13")
    assert db.get_project("test")["delivery_status"] == "pending"


def test_optional_wait_review_step_records_first_delivery_only_on_submission(tmp_db):
    tmp_db.upsert_project("A", "", "")
    for status in ("剪辑中", "待提交审核"):
        tmp_db.update_project_status("A", custom_status=status)
        assert "A" not in tmp_db.first_review_dates()
    tmp_db.update_project_status("A", custom_status="审核中")
    assert tmp_db.first_review_dates()["A"]
    for status in ("修改中", "审核中", "待提交审核", "审核中"):
        tmp_db.update_project_status("A", custom_status=status)
    with tmp_db.get_conn() as conn:
        assert conn.execute("SELECT count(*) FROM audit_logs WHERE action='初版交付'").fetchone()[0] == 1


def test_upload_list_skips_unstarted_projects_and_long_plans(tmp_db):
    for name,status,source in [("A","审核中","P"),("B","已完成","P"),("C","审核中",""),
                               ("D","待同步","P"),("E","","P")]:
        tmp_db.upsert_project(name, "", "", source_root=source)
        tmp_db.update_project_status(name, custom_status=status)
    rows = tmp_db.review_board_projects()
    assert {r["name"] for r in rows} == {"A", "B"}
    assert all("episode_plan" not in r for r in rows)


def test_code_update_board_defers_extra_disk_work_then_resumes(engine, monkeypatch):
    from sync_engine import SyncEngine
    import time
    root = Path(engine.nas["group_root"])
    (root / "A").mkdir(exist_ok=True, parents=True)
    engine.db.upsert_project("A", str(root.parent / "prod" / "A"), str(root / "A"), str(root.parent / "prod"))
    engine.db.update_project_status("A", custom_status="待交付")
    monkeypatch.setenv("DRAMA_CODE_UPDATE", "1")
    service = SyncEngine(engine.config, engine.db)
    monkeypatch.delenv("DRAMA_CODE_UPDATE")
    checker, warmer = Mock(), Mock()
    monkeypatch.setattr(service, "_start_delivery_check_background", checker)
    monkeypatch.setattr(service, "start_delivery_stats_warmup", warmer)
    monkeypatch.setattr(service, "peek_delivery_stats", lambda name: None)
    assert service.get_projects_enriched()["group_all"][0]["name"] == "A"
    assert not checker.called and not warmer.called
    assert 0 < service._background_after - time.monotonic() <= 90
    service._background_after = 0
    service.get_projects_enriched()
    checker.assert_called_once()
    warmer.assert_called_once()
