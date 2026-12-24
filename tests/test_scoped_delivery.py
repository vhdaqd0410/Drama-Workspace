"""只在临时目录内核对前 N 集的预览、成片回传及自动归档。"""
from unittest.mock import Mock

import pytest


@pytest.fixture
def project(engine, tmp_path, monkeypatch):
    monkeypatch.delenv("DRAMA_DESKTOP", raising=False)
    monkeypatch.setattr(engine, "_sse_publish", Mock())
    monkeypatch.setattr(engine, "_move_to_completed", Mock(return_value=(True, "ok")))
    source, target = tmp_path / "group" / "demo", tmp_path / "production" / "demo"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    engine.db.upsert_project("demo", str(target), str(source))
    engine.db.set_episodes("demo", 80, 0)
    engine.db.set_leader_scope("demo", 0, 3)
    engine.db.update_project_status("demo", custom_status="剪辑中")
    return source, target


def _populate(folder, names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(name.encode("utf8"))


def test_delivery_preview_and_cache(engine, project):
    root = project[0] / "000交付"
    _populate(root / "成片", ["EP1.mp4", "EP1-dup.mp4", "EP2.mp4", "EP4.mp4", "3.srt"])
    _populate(root / "工程截图", [f"{i}.jpg" for i in range(31, 36)])
    stats = engine.get_delivery_stats("demo")
    assert stats["total_episodes"] == 3
    counts = {item["key"]: item["current"] for item in stats["items"]}
    assert counts["成片"] == 2 and counts["截图"] == 5
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    videos = next(f for f in check["folders"] if f["name"] == "成片")
    assert not check["all_ok"] and videos["actual"] == 2
    assert [e["episode"] for e in videos["missing_episodes"]] == [3]
    files = engine.list_files_by_mode("demo", "delivery", "000交付/成片")["files"]
    assert "EP4.mp4" not in [item["name"] for item in files]
    assert not engine.get_file_path_for_preview("demo", "EP4.mp4", "delivery", "000交付/成片")
    _populate(root / "成片", ["EP3.mp4"])
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    assert not check["all_ok"] and any(item["duplicate_episodes"] == [1] for item in check["folders"])
    engine.db.set_leader_scope("demo", 3, 2)
    assert engine.get_delivery_stats("demo")["total_episodes"] == 2
    engine.db.set_leader_scope("demo", 2, 0)
    assert engine.get_delivery_stats("demo")["total_episodes"] == 80


def test_selected_files_cannot_complete_missing_episode(engine, project):
    src, dst = (root / "01上映单集版" for root in project)
    _populate(src, ["EP1.mp4", "EP2.mp4", "EP3.mp4", "EP4.mp4"])
    _populate(dst, ["EP4.mp4"])
    (dst / "EP4.mp4").write_bytes(b"old")
    assert not engine.deliver_file("demo", str(src / "EP4.mp4"))[0]
    result = engine.deliver_files_batch("demo", ["EP1.mp4", "EP4.mp4"])
    assert [r["ok"] for r in result] == [True, False]
    assert engine.deliver_file("demo", str(src / "EP2.mp4"))[0]
    assert engine.db.get_project("demo")["delivery_status"] == "partial"
    assert not engine.db.get_project("demo")["last_delivered_at"]
    assert engine.deliver_file("demo", str(src / "EP3.mp4"))[0]
    assert engine.db.get_project("demo")["delivery_status"] == "delivered"
    assert (dst / "EP4.mp4").read_bytes() == b"old"
    (dst / "EP2.mp4").write_bytes(b"bad")
    assert engine.check_delivery_status("demo") == "partial"


@pytest.mark.parametrize("mode", ["initial_version", "delivery", "folders"])
@pytest.mark.parametrize("complete", [True, False])
def test_verified_copy_and_status(engine, project, mode, complete):
    initial = mode == "initial_version"
    src, dst = (root / ("01上映单集版" if initial else "000交付") for root in project)
    videos = src if initial else src / "成片"
    copied = dst if initial else dst / "成片"
    _populate(videos, ["EP1.mp4", "EP2.mp4", "EP4.mp4", "38.jpg", "readme.txt"])
    if complete:
        _populate(videos, ["EP3.mp4"])
    if initial:
        _populate(src / "1224修改", ["EP3.mp4", "EP4.mp4"])
    _populate(copied, ["EP4.mp4"])
    (copied / "EP4.mp4").write_bytes(b"old")
    task = dict(status="starting", scope_limit=3, task_type=mode, total=5, current=0, pct=0)
    engine._deliver_tasks["demo"] = task
    if initial:
        engine._run_deliver_initial_version("demo", str(src), str(dst))
        assert not (dst / "1224修改" / "EP4.mp4").exists()
    elif mode == "delivery":
        engine._run_deliver_to_production("demo", str(src), str(dst))
    else:
        engine._run_delivery_folders_batch("demo", ["成片"], str(src), str(dst))
    assert task["status"] == "done", task["message"]
    event = engine._sse_publish.call_args.args[0]
    assert event["message"] == task["message"]
    assert event["partial"] == engine.get_deliver_status("demo")["partial"] == (not complete)
    assert (copied / "EP4.mp4").read_bytes() == b"old"
    assert (videos / "EP4.mp4").exists()
    assert all((copied / f).exists() for f in ("EP1.mp4", "38.jpg", "readme.txt"))
    proj = engine.db.get_project("demo")
    if complete:
        assert proj["delivery_status"] == "delivered"
        assert proj["custom_status"] == ("审核中" if initial else "已完成")
    else:
        assert proj["delivery_status"] == "partial"
        assert proj["custom_status"] == "剪辑中"
        assert "缺" in task["message"]
    assert engine._move_to_completed.call_count == int(complete and not initial)


def test_pending_task_rechecks_scope(engine, project):
    src, dst = project
    _populate(src, ["EP4.mp4"])
    task = dict(status="starting", scope_limit=40, total=1)
    engine._deliver_tasks["demo"] = task
    engine._run_deliver_to_production("demo", str(src), str(dst))
    assert task["status"] == "error" and "范围" in task["message"]
    assert not (dst / "EP4.mp4").exists()


def test_revision_batches_preview_and_direct(engine, project):
    src, dst = (root / "01上映单集版" / "1224修改" for root in project)
    _populate(src, ["EP1.mp4", "EP4.mp4", "EP4.srt", "42.jpg"])
    files = engine.list_files_by_mode("demo", "revising", "1224修改")["files"]
    assert {file["name"] for file in files} == {"EP1.mp4", "42.jpg"}
    assert not engine.deliver_revision_file("demo", "EP4.mp4", "1224修改")[0]
    assert not engine.deliver_revision_batch("demo", ["EP4.srt"], "1224修改")[0]["ok"]
    result = engine.deliver_revision_folders_batch("demo", ["1224修改"])
    assert result[0]["ok"], result[0]
    assert {f.name for f in dst.iterdir()} == {"EP1.mp4", "42.jpg"}
    assert engine.db.get_project("demo")["delivery_status"] == "partial"


@pytest.mark.parametrize("folder, ext", [
    ("有音乐无字幕", "mp4"), ("3.无音乐有字幕", "mp4"), ("字幕文件", "srt"), ("SRT", "srt"),
])
def test_each_version_needs_all_required_episodes(engine, project, folder, ext):
    src, dst = (root / "000交付" for root in project)
    _populate(src / "成片", ["EP1.mp4", "EP2.mp4", "EP3.mp4"])
    _populate(src / folder, [f"EP{n}.{ext}" for n in (1, 2, 4)])
    _populate(src / "工程截图", [f"{i}.jpg" for i in range(31, 36)])
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    version = next(f for f in check["folders"] if f["name"] == folder)
    assert not check["all_ok"] and version["actual"] == 2
    task = dict(status="starting", scope_limit=3, total=2)
    engine._deliver_tasks["demo"] = task
    engine._run_delivery_folders_batch("demo", ["成片", folder], str(src), str(dst))
    assert task["status"] == "done" and task["partial"]
    assert folder in task["missing_note"]
    assert engine.db.get_project("demo")["custom_status"] == "剪辑中"
    assert not (dst / folder / f"EP4.{ext}").exists()
    engine._move_to_completed.assert_not_called()


def test_subtitles_and_screenshots_cannot_replace_video(engine, project):
    src, dst = (root / "000交付" for root in project)
    _populate(src / "字幕文件", ["EP1.srt", "EP2.srt", "EP3.srt"])
    _populate(src / "工程截图", [f"{i}.jpg" for i in range(31, 36)])
    assert not engine.list_files_by_mode("demo", "delivery")["delivery_check"]["all_ok"]
    task = dict(status="starting", scope_limit=3, total=8)
    engine._deliver_tasks["demo"] = task
    engine._run_deliver_to_production("demo", str(src), str(dst))
    assert task["status"] == "done" and task["partial"]
    assert engine.db.get_project("demo")["custom_status"] == "剪辑中"
    engine._move_to_completed.assert_not_called()


def test_initial_files_cannot_override_final_delivery(engine, project, monkeypatch):
    import deliver
    from types import SimpleNamespace

    def inline_thread(target, **kwargs):
        return SimpleNamespace(start=target)

    monkeypatch.setattr(deliver, "threading", SimpleNamespace(Thread=inline_thread))
    for folder in project:
        _populate(folder / "01上映单集版", ["EP1.mp4", "EP2.mp4", "EP3.mp4"])
    engine.db.update_project_status("demo", custom_status="待交付", delivery_status="partial")
    engine._start_delivery_check_background([engine.db.get_project("demo")])
    assert engine.db.get_project("demo")["delivery_status"] == "partial"
    engine.db.update_project_status("demo", custom_status="剪辑中")
    engine._start_delivery_check_background([engine.db.get_project("demo")])
    assert engine.db.get_project("demo")["delivery_status"] == "delivered"


def test_empty_video_version_blocks_auto_archive(engine, project):
    src, dst = (root / "000交付" for root in project)
    _populate(src / "成片", ["EP1.mp4", "EP2.mp4", "EP3.mp4"])
    (src / "3.无音乐有字幕").mkdir()
    task = dict(status="starting", scope_limit=3, total=3)
    engine._deliver_tasks["demo"] = task
    engine._run_deliver_to_production("demo", str(src), str(dst))
    assert task["status"] == "done" and task["partial"]
    assert "3.无音乐有字幕" in task["missing_note"]
    assert engine.db.get_project("demo")["custom_status"] == "剪辑中"
    engine._move_to_completed.assert_not_called()


def test_selected_batch_sends_one_partial_notice(engine, project):
    src, dst = (root / "01上映单集版" for root in project)
    _populate(src, ["EP1.mp4", "EP2.mp4", "EP3.mp4"])
    dst.mkdir()
    job = engine.reserve_batch("demo", 2, "editing", "")
    engine.run_reserved_batch("demo", ["EP1.mp4", "EP2.mp4"], job)
    status = engine.get_deliver_status("demo")
    assert status["status"] == "done" and status["partial"]
    assert "尚未全部" in status["message"]
    engine._sse_publish.assert_called_once()
    event = engine._sse_publish.call_args.args[0]
    assert event["partial"] and event["message"] == status["message"]
    assert engine.deliver_file("demo", str(src / "EP3.mp4"))[0]
    engine._sse_publish.assert_called_once()
    assert engine.db.get_project("demo")["delivery_status"] == "delivered"

@pytest.mark.parametrize("case", ["unselected", "old", "empty", "duplicate"])
def test_scoped_archive_requires_verified_versions(engine, project, case):
    src, dst = (root / "000交付" for root in project)
    videos = src / "成片"
    _populate(videos, ["EP1.mp4", "EP2.mp4", "第四集.mp4", "剧名.EP.88.mp4"])
    if case == "old":
        _populate(videos / "旧版", ["EP3.mp4"])
    elif case == "empty":
        (videos / "EP3.mp4").touch()
    else:
        _populate(videos, ["EP3.mp4"])
        if case == "unselected":
            _populate(src / "无字幕", ["EP1.mp4"])
        else:
            _populate(videos, ["第3集.mov"])
    task = dict(status="starting", scope_limit=3, total=1)
    engine._deliver_tasks["demo"] = task
    engine._run_delivery_folders_batch("demo", ["成片"], str(src), str(dst))
    assert task["status"] == "done" and task["partial"] and task["missing_note"]
    assert not (dst / "成片" / "第四集.mp4").exists()
    assert not (dst / "成片" / "剧名.EP.88.mp4").exists()
    if case == "empty":
        assert not (dst / "成片" / "EP3.mp4").exists()
    assert engine.db.get_project("demo")["custom_status"] == "剪辑中"
    engine._move_to_completed.assert_not_called()
