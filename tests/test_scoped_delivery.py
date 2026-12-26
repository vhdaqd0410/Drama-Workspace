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


@pytest.mark.parametrize("placeholder", [False, True])
def test_delivery_preview_subtitle_requirement(engine, project, placeholder):
    root = project[0] / "000交付"
    engine.db.set_leader_scope("demo", 3, 0)
    engine.db.set_episodes("demo", 70, 0)
    keep = [n for n in range(1, 71) if n < 36 or n > 46]
    _populate(root / "00成片", [f"{n:02}.mp4" for n in range(1, 71)])
    _populate(root / "1.有音乐无字幕版本", [f"{n:02}.mp4" for n in range(1, 71) if n < 42 or n > 46])
    for name in ("2.无音乐无字幕无bgm", "3.无音乐有字幕"):
        _populate(root / name, [f"{n:02}.mp4" for n in keep])
    _populate(root / "4.字幕文件", [f"{n:02}.srt" for n in keep])
    _populate(root / "5.工程截图", [f"{n}.jpg" for n in range(1, 6)])
    if placeholder:
        (root / "SRT").mkdir()
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    status = {it["name"]: it["actual"] for it in check["folders"]}
    assert "SRT" not in status, "同一组字幕不能额外缺 70 集"
    assert len(status) == 6 and status["4.字幕文件"] == 59 and not check["all_ok"]
    assert sum(not item["ok"] for item in check["folders"]) == 4
    assert [row["episode"] for item in check["folders"] if item["name"] == "4.字幕文件"
            for row in item["missing_episodes"]] == list(range(36, 47))


def test_delivery_preview_skips_empty_srt_alias(engine, project):
    root = project[0] / "000交付"
    _populate(root / "4.字幕文件", ["01.srt"])
    (root / "SRT").mkdir()
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    subs = {row["name"]: row["actual"] for row in check["folders"] if row["name"] in ("4.字幕文件", "SRT")}
    assert subs == {"4.字幕文件": 1}


@pytest.mark.parametrize("folder, other, limit", [
    ("SRT", None, 0),
    ("4.字幕文件", "SRT", 3),
    ("04.Srt", "字幕文件", 0),
])
def test_preview_and_dashboard_use_the_populated_subtitle_folder(engine, project, folder, other, limit):
    root = project[0] / "000交付"
    if not limit:
        engine.db.set_leader_scope("demo", 3, 0)
        engine.db.set_episodes("demo", 3, 0)
    _populate(root / "00成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(root / "5.工程截图", [f"{i}.png" for i in range(5)])
    _populate(root / folder, ["1.srt", "2.SRT", "3.srt"])
    if other:
        _populate(root / other, ["desktop.ini"])
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    assert check["all_ok"] and len(check["folders"]) == 3
    stats = engine.get_delivery_stats("demo")
    assert next(item["current"] for item in stats["items"] if item["key"] == "字幕") == 3
    if other:
        # 空占位仍可进入查看，核对不能删除目录或改名。
        folders = engine.list_files_by_mode("demo", "delivery", "000交付")["folders"]
        assert other in [f["name"] for f in folders]
        assert (root / other / "desktop.ini").exists()


@pytest.mark.parametrize("mode", ["whole", "batch", "selected"])
def test_scoped_delivery_does_not_require_empty_srt_twice(engine, project, mode):
    src, dst = (root / "000交付" for root in project)
    _populate(src / "成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(src / "4.字幕文件", ["1.srt", "2.srt", "3.srt"])
    (src / "SRT").mkdir()
    task = dict(status="starting", scope_limit=3, total=6, current=0, pct=0)
    engine._deliver_tasks["demo"] = task
    if mode == "whole":
        engine._run_deliver_to_production("demo", str(src), str(dst))
    else:
        chosen = ["成片", "4.字幕文件"] + (["SRT"] if mode == "batch" else [])
        engine._run_delivery_folders_batch("demo", chosen, str(src), str(dst))
    assert task["status"] == "done" and not task.get("partial"), task.get("message")
    assert engine.db.get_project("demo")["custom_status"] == "已完成"
    engine._move_to_completed.assert_called_once()
    assert (src / "SRT").is_dir() and not list((src / "SRT").iterdir())
    assert {p.name for p in (dst / "4.字幕文件").iterdir()} == {"1.srt", "2.srt", "3.srt"}


@pytest.mark.parametrize("other, files", [
    ("SRT", ["02.srt"]),                # 第二份实际交付，不能拼凑
    ("SRT", ["04.srt"]),                # 只有范围外的字幕也不是空占位
    ("SRT", ["说明.txt"]),
    ("英文字幕", []),                     # 独立语种
    ("3.无音乐有字幕", []),              # 独立视频版本
])
def test_separate_deliverables_still_block_completion(engine, project, other, files):
    root = project[0] / "000交付"
    _populate(root / "成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(root / "4.字幕文件", ["1.srt", "2.srt", "3.srt"])
    _populate(root / "截图", [f"{i}.jpg" for i in range(5)])
    _populate(root / other, files)
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    assert not check["all_ok"]
    assert not next(row for row in check["folders"] if row["name"] == other)["ok"]


def test_single_empty_srt_folder_is_required(engine, project):
    root = project[0] / "000交付"
    _populate(root / "成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(root / "截图", [f"{i}.jpg" for i in range(5)])
    _populate(root / "SRT", [])
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    row = next(row for row in check["folders"] if row["name"] == "SRT")
    assert not check["all_ok"] and [ep["episode"] for ep in row["missing_episodes"]] == [1, 2, 3]


def test_full_delivery_does_not_count_metadata_as_subtitles(engine, project):
    root = project[0] / "000交付"
    engine.db.set_leader_scope("demo", 3, 0)
    engine.db.set_episodes("demo", 3, 0)
    _populate(root / "成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(root / "截图", [f"{i}.jpg" for i in range(5)])
    _populate(root / "4.字幕文件", ["01.SRT", "desktop.ini", "3.txt"])
    (root / "4.字幕文件" / "02.srt").touch()
    _populate(root / "SRT", ["Thumbs.db"])
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    assert not check["all_ok"]
    row = next(row for row in check["folders"] if row["name"] == "4.字幕文件")
    assert row["actual"] == 1 and [ep["episode"] for ep in row["missing_episodes"]] == [2, 3]
    stats = engine.get_delivery_stats("demo")
    assert next(item["current"] for item in stats["items"] if item["key"] == "字幕") == 1


def test_new_file_in_skipped_alias_prevents_automatic_archive(engine, project, monkeypatch):
    src, dst = (root / "000交付" for root in project)
    _populate(src / "成片", ["1.mp4", "2.mp4", "3.mp4"])
    _populate(src / "字幕文件", ["1.srt", "2.srt", "3.srt"])
    _populate(src / "SRT", [])
    task = dict(status="starting", scope_limit=3, total=3)
    engine._deliver_tasks["demo"] = task
    copy = engine._copy_dir

    def copy_during_export(*args, **kwargs):
        result = copy(*args, **kwargs)
        if not (src / "SRT" / "01.srt").exists():
            _populate(src / "SRT", ["01.srt"])
        return result

    monkeypatch.setattr(engine, "_copy_dir", copy_during_export)
    engine._run_delivery_folders_batch("demo", ["SRT", "成片", "字幕文件"], str(src), str(dst))
    assert task["status"] == "error" and "字幕目录内容已变化" in task["message"]
    engine._move_to_completed.assert_not_called()
    assert (src / "SRT" / "01.srt").exists()


def test_empty_srt_alias_never_replaces_required_video(engine, project):
    root = project[0] / "000交付"
    engine.db.set_leader_scope("demo", 3, 0)
    engine.db.set_episodes("demo", 3, 0)
    _populate(root / "字幕文件", ["01.srt", "02.srt", "03.srt"])
    _populate(root / "工程截图", [f"{n}.png" for n in range(5)])
    _populate(root / "SRT", [])
    assert not engine.list_files_by_mode("demo", "delivery")["delivery_check"]["all_ok"]


def test_delivery_template_does_not_create_second_subtitle_folder(engine, project, base_config, tmp_path):
    template = tmp_path / "template" / "000交付"
    base_config["delivery_folder"] = str(template)
    for name in ("4.字幕文件", "SRT"):
        (template / name).mkdir(parents=True)
    engine.set_custom_status("demo", "待交付")
    delivery = project[0] / "000交付"
    assert {d.name for d in delivery.iterdir()} == {"4.字幕文件"}
    assert (template / "SRT").is_dir()


@pytest.mark.parametrize("fallback", [False, True])
def test_selected_template_skips_only_root_placeholder(engine, project, tmp_path, monkeypatch, fallback):
    import shutil
    if fallback:
        if not shutil.which("robocopy"):
            pytest.skip("Windows 的 robocopy 兜底")
        monkeypatch.setattr(shutil, "copytree", Mock(side_effect=PermissionError("本机复制被拒绝")))
    template = tmp_path / "template" / "000交付"
    _populate(template / "SRT", ["desktop.ini"])
    _populate(template / "4.字幕文件", [])
    _populate(template / "3.无音乐有字幕", [])
    _populate(template / "00成片" / "SRT", ["说明.txt"])
    ok, msg = engine.set_custom_status("demo", "待交付", str(template))
    delivery = project[0] / "000交付"
    assert ok and "复制失败" not in msg, msg
    assert not (delivery / "SRT").exists()
    assert (delivery / "4.字幕文件").is_dir()
    assert (delivery / "3.无音乐有字幕").is_dir()
    assert (delivery / "00成片" / "SRT" / "说明.txt").is_file()
    assert (template / "SRT" / "desktop.ini").is_file()


@pytest.mark.parametrize("limit", [0, 3])
@pytest.mark.parametrize("folder, other, metadata", [
    ("4.字幕文件", "SRT", []),
    ("06.字幕文件", "SRT", ["desktop.ini", "Thumbs.db"]),
    ("SRT", "4.字幕文件", []),
])
def test_whole_delivery_leaves_empty_alias_at_source(engine, project, monkeypatch, limit, folder, other, metadata):
    import deliver
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda t: t.run())
    if not limit:
        engine.db.set_leader_scope("demo", 3, 0)
        engine.db.set_episodes("demo", 3, 0)
    src, dst = (root / "000交付" for root in project)
    _populate(src / "00成片", ["01.mp4", "02.mp4", "03.mp4"])
    _populate(src / folder, ["01.srt", "02.srt", "03.SRT"])
    _populate(src / other, metadata)
    _populate(src / "截图", [f"{i}.jpg" for i in range(5)])
    _populate(src / "截图" / other, ["说明.txt"])
    assert engine.deliver_to_production("demo", expected_source=str(src))[0]
    status = engine.get_deliver_status("demo")
    assert status["status"] == "done" and not status["partial"], status["message"]
    assert not (dst / other).exists()
    assert {p.name for p in (src / other).iterdir()} == set(metadata)
    assert (dst / "截图" / other / "说明.txt").is_file()
    assert (dst / folder / "03.SRT").read_bytes() == b"03.SRT"
    assert status["total"] == status["current"] == 12


@pytest.mark.parametrize("only_placeholder", [False, True])
def test_legacy_batch_skips_empty_subtitle_including_metadata(engine, project, monkeypatch, only_placeholder):
    import deliver
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda t: t.run())
    src, dst = (root / "000交付" for root in project)
    _populate(src / "00成片", ["01.mp4", "02.mp4", "03.mp4"])
    _populate(src / "4.字幕文件", ["01.srt", "02.srt", "03.srt"])
    _populate(src / "SRT", ["desktop.ini"])
    selected = ["SRT"] if only_placeholder else ["00成片", "SRT", "4.字幕文件"]
    assert all(row["ok"] for row in engine.deliver_delivery_folders_batch("demo", selected))
    status = engine.get_deliver_status("demo")
    assert not (dst / "SRT").exists()
    assert (src / "SRT" / "desktop.ini").is_file()
    assert next(r for r in status["results"] if r["name"] == "SRT")["skipped"]
    if only_placeholder:
        assert status["partial"] and "空字幕" in status["message"]
        assert not dst.exists()
        engine._move_to_completed.assert_not_called()
        assert engine.db.get_project("demo")["custom_status"] == "剪辑中"
    else:
        assert status["status"] == "done" and not status["partial"], status["message"]
        assert (dst / "4.字幕文件" / "03.srt").is_file()
