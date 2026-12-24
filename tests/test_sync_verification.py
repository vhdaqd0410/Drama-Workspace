"""同步读回、重试和进度。所有文件和资源管理器回调均在临时目录模拟。"""
import os
import shutil
from collections import Counter

import pytest

import windows_transfer


@pytest.fixture
def folders(tmp_path, monkeypatch):
    monkeypatch.delenv("DRAMA_DESKTOP", raising=False)
    src, dst = tmp_path / "source", tmp_path / "group"
    src.mkdir()
    dst.mkdir()
    for path in (src, dst):
        (path / "原有.mp4").write_bytes(b"same")
    return src, dst


def test_existing_files_have_progress_without_recopies(engine, folders, monkeypatch):
    src, dst = folders
    for path in folders:
        (path / "另一个.mp4").write_bytes(b"more")
    events = []
    monkeypatch.setattr(engine, "_publish_file", lambda *a: pytest.fail("不应重新复制"))
    ok, msg = engine._copy_dir(src, dst, None, transfer_progress=lambda *a: events.append(a))
    assert ok and "无需复制" in msg
    checking = [e for e in events if "校验已有文件" in e[3]]
    assert [(e[0], e[1], e[2]) for e in checking] == [(0, 2, 0), (1, 2, 50)]
    assert any("原有.mp4" in e[3] for e in checking)
    assert events[-1][:3] == (2, 2, 99)


def test_read_error_retries_without_overwriting(engine, folders, monkeypatch):
    src, dst = folders
    attempts, progress = [], []
    digest = engine._digest

    def flaky(path, *args):
        if path.parent == dst:
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError("共享目录暂不可读")
        return digest(path, *args)

    monkeypatch.setattr(engine, "_digest", flaky)
    ok, msg = engine._copy_dir(src, dst, None, transfer_progress=lambda *a: progress.append(a))
    assert ok and "无需复制" in msg and len(attempts) == 2
    assert any("重试校验" in e[3] for e in progress)
    assert (dst / "原有.mp4").read_bytes() == b"same"


def test_read_error_exhausted_is_not_a_conflict(engine, folders, monkeypatch):
    src, dst = folders
    attempts = []

    def offline(path, *args):
        attempts.append(path)
        raise PermissionError("读取权限不足")

    monkeypatch.setattr(engine, "_digest", offline)
    ok, msg = engine._copy_dir(src, dst, None)
    assert not ok and len(attempts) == 3
    assert "校验读取失败" in msg and "读取权限不足" in msg and "原有.mp4" in msg
    assert "内容不同" not in msg
    assert (dst / "原有.mp4").read_bytes() == b"same"


def test_real_conflict_preserves_target_and_blocks_batch(engine, folders):
    src, dst = folders
    (src / "新文件.mp4").write_bytes(b"new")
    (dst / "原有.mp4").write_bytes(b"KEEP")
    ok, msg = engine._copy_dir(src, dst, None)
    assert not ok and "同名文件内容不同" in msg and "原有.mp4" in msg
    assert (dst / "原有.mp4").read_bytes() == b"KEEP"
    assert not (dst / "新文件.mp4").exists()


@pytest.mark.skipif(os.name != "nt", reason="资源管理器复制分支仅限 Windows")
def test_native_verification_digests_once_per_file(engine, folders, monkeypatch):
    src, dst = folders
    (src / "新增.mp4").write_bytes(b"added")
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    events, checked = [], []
    reads = Counter()
    digest = engine._digest

    def count(path, *args):
        reads[path] += 1
        return digest(path, *args)

    def copy(pairs, progress):
        assert pairs == [(src / "新增.mp4", dst / "新增.mp4")]
        progress(0, 1, 0, "开始复制")
        progress(0, 1, 96, "复制中 · 新增.mp4")
        shutil.copyfile(*pairs[0])
        progress(1, 1, 99, "已复制 1/1 文件，正在校验")

    monkeypatch.setattr(engine, "_digest", count)
    monkeypatch.setattr(windows_transfer, "copy_files", copy)
    ok, _ = engine._copy_dir(src, dst, None, lambda *a: checked.append(a), lambda *a: events.append(a))
    assert ok and checked == [(1, 2), (2, 2)]
    assert reads == Counter({p: 1 for folder in folders for p in folder.iterdir()})
    assert any("核验新文件" in e[3] and "新增.mp4" in e[3] for e in events)
    for field in (0, 2):
        values = [e[field] for e in events]
        assert values == sorted(values)
    assert events[-1][:3] == (2, 2, 99)


@pytest.mark.skipif(os.name != "nt", reason="资源管理器复制分支仅限 Windows")
def test_bad_native_copy_never_publishes_again(engine, folders, monkeypatch):
    src, dst = folders
    (src / "新增.mp4").write_bytes(b"added")
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    calls = []

    def copy(pairs, progress):
        calls.append(pairs)
        (dst / "新增.mp4").write_bytes(b"wrong")

    monkeypatch.setattr(windows_transfer, "copy_files", copy)
    ok, msg = engine._copy_dir(src, dst, None)
    assert not ok and "复制后核验失败" in msg and len(calls) == 1
    assert (dst / "新增.mp4").read_bytes() == b"wrong"


def test_sync_heartbeat_includes_verification(engine, folders, monkeypatch):
    from task_status import live_tasks
    src, dst = folders
    engine.db.upsert_project("项目", str(src), str(dst))
    engine.db.update_project_status("项目", total_episodes=1)
    monkeypatch.setattr(engine, "_sse_publish", lambda *a: None)
    states = []
    digest = engine._digest

    def watch(path, *args):
        states.extend(t for t in live_tasks(engine) if t["type"] == "sync")
        return digest(path, *args)

    monkeypatch.setattr(engine, "_digest", watch)
    assert engine.sync_project("项目")[0]
    assert states and all(s["total"] == 1 and "原有.mp4" in s["detail"] for s in states)
    assert all(s["started_at"] and s["updated_at"] >= s["started_at"] for s in states)
    assert not engine._sync_heartbeat


def test_one_large_file_reports_bytes_during_both_reads(engine, folders, monkeypatch):
    import sync
    from itertools import count
    from types import SimpleNamespace

    src, dst = folders
    for folder in folders:
        with (folder / "原有.mp4").open("wb") as stream:
            stream.truncate(12 * 1024 * 1024)
    # 独立时钟模拟慢速共享盘，避免真实等待。
    monkeypatch.setattr(sync, "time", SimpleNamespace(monotonic=count().__next__))
    events = []
    ok, _ = engine._copy_dir(src, dst, None, transfer_progress=lambda *a: events.append(a))
    assert ok
    reading = [e[2] for e in events if e[0] == 0 and "原有.mp4" in e[3]]
    assert any(0 < pct < 50 for pct in reading)
    assert any(50 < pct < 99 for pct in reading)
    assert reading == sorted(reading)


@pytest.mark.skipif(os.name != "nt", reason="资源管理器复制分支仅限 Windows")
def test_native_copy_rechecks_changed_target(engine, folders, monkeypatch):
    src, dst = folders
    (src / "新增.mp4").write_bytes(b"added")
    monkeypatch.setenv("DRAMA_DESKTOP", "1")

    def copy(pairs, progress):
        shutil.copyfile(*pairs[0])
        original = dst / "原有.mp4"
        original.write_bytes(b"KEEP")
        os.utime(original, (1000000000, 1000000000))

    monkeypatch.setattr(windows_transfer, "copy_files", copy)
    ok, msg = engine._copy_dir(src, dst, None)
    assert not ok and "内容不同" in msg and "原有.mp4" in msg
    assert (dst / "原有.mp4").read_bytes() == b"KEEP"
