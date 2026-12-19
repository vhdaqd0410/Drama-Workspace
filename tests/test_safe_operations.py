"""真实临时 WAL 数据库和本地文件系统，无外部服务、无 NAS。"""
from contextlib import closing
import sqlite3
from pathlib import Path
from unittest.mock import Mock
import pytest
import backup_service as bs


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(bs, "_BASE", tmp_path)
    monkeypatch.setattr(bs, "BACKUP_DIR", tmp_path / "copies")
    db = tmp_path / "live.db"
    with closing(sqlite3.connect(db)) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute("CREATE TABLE projects(id INTEGER PRIMARY KEY)")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("INSERT INTO projects VALUES(1)")
        c.commit()
        yield db, c


def test_backup_and_stage(snapshots):
    db, c = snapshots
    (db.parent / "data").mkdir()
    (db.parent / "data/revision_auth.json").write_text("{}")
    b = bs.backup_now(db)
    c.execute("INSERT INTO projects VALUES(2)")
    c.commit()
    b2 = bs.backup_now(db)
    assert b["name"] != b2["name"]
    assert [b["counts"]["projects"], b2["counts"]["projects"]] == [1, 2]
    path = bs.BACKUP_DIR / b["name"]
    assert (path.with_suffix(".extra") / "data/revision_auth.json").read_text() == "{}"
    restored = bs.stage_restore(db, b["name"])
    assert bs._validate(bs.BACKUP_DIR / "recovery" / restored["candidate"])["projects"] == 1
    assert bs._validate(bs.BACKUP_DIR / restored["safety"])["projects"] == 2
    assert c.execute("SELECT COUNT(*) FROM projects").fetchone() == (2,)


def test_reject_bad_backup(snapshots):
    db, c = snapshots
    path = bs.BACKUP_DIR / bs.backup_now(db)["name"]
    path.write_bytes(b"bad")
    for name in (path.name, "../" + path.name, "archive-../../live.db"):
        with pytest.raises(ValueError):
            bs.stage_restore(db, name)
    assert c.execute("SELECT * FROM projects").fetchall() == [(1,)]


def test_backup_fails_closed(snapshots, monkeypatch):
    db, c = snapshots
    b = bs.backup_now(db)
    monkeypatch.setattr(bs, "_snapshot", Mock(side_effect=OSError("no space")))
    with pytest.raises(OSError):
        bs.stage_restore(db, b["name"])
    assert not (bs.BACKUP_DIR / "recovery").exists()
    assert len(bs.list_backups()) == 1


def test_auto_does_not_replace_old_or_manual(snapshots):
    db, c = snapshots
    b = bs.backup_now(db)
    old = bs.BACKUP_DIR / "archive-2020-01-01.db"
    old.write_bytes(b"legacy")
    bs._daily(db)
    bs._daily(db)
    assert len(bs.list_backups()) == 3
    assert old.read_bytes() == b"legacy" and (bs.BACKUP_DIR / b["name"]).exists()


def test_nested_copy_and_exclusions(engine, tmp_path):
    src, dst = tmp_path / "s", tmp_path / "d"
    for p in (src, dst):
        (p/"nested").mkdir(parents=True)
    (src/"nested/video").write_bytes(b"movie")
    (dst/"local.bak").write_bytes(b"old")
    (src/"local.bak").write_bytes(b"new")
    assert not engine._dst_already_complete(src, dst)
    assert engine._copy_dir(src, dst, ["*.bak"])[0]
    assert (dst/"nested/video").read_bytes() == b"movie"
    assert (dst/"local.bak").read_bytes() == b"old"
    assert not engine._copy_dir(src, dst, None)[0]
    assert (dst/"local.bak").read_bytes() == b"old"
    assert not engine._copy_dir(src, src/"sub", None)[0]


def test_failed_publish_preserves_existing(engine, tmp_path, monkeypatch):
    src, dst = tmp_path / "s", tmp_path / "d"
    src.mkdir()
    dst.mkdir()
    (src/"new").write_bytes(b"movie")
    (dst/"old").write_bytes(b"original")
    monkeypatch.setattr(engine, "_digest", Mock(return_value=b"wrong"))
    assert not engine._copy_dir(src, dst, None)[0]
    assert list(dst.iterdir()) == [dst/"old"]
    assert (dst/"old").read_bytes() == b"original"


@pytest.fixture
def project(engine, tmp_path, monkeypatch):
    src, dst = tmp_path/"group"/"demo", tmp_path/"prod"/"demo"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    engine.db.upsert_project("demo", str(dst), str(src))
    monkeypatch.setattr(engine, "_move_to_completed", Mock(return_value=(True, "ok")))
    monkeypatch.setattr(engine, "_notify_desktop", Mock())
    root = engine.get_delivery_folder_name("demo")
    (src/root/"video").mkdir(parents=True)
    (src/root/"video"/"1.mp4").write_bytes(b"movie")
    return src/root, dst/root


def test_failed_batch_retry(engine, project, monkeypatch):
    src, dst = project
    import deliver
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda t: t.run())
    def submit():
        engine.deliver_delivery_folders_batch("demo", ["video", "subs"])
        return engine.get_deliver_status("demo")
    status = submit()
    assert status["status"] == "error" and status["partial"]
    assert status["failed_folders"] == ["subs"] and status["pct"] < 100
    assert (dst/"video"/"1.mp4").read_bytes() == b"movie" and not (dst/"1.mp4").exists()
    engine._move_to_completed.assert_not_called()
    p = engine.db.get_project("demo")
    assert not p.get("delivered_date") and p["custom_status"] != "已完成"
    (src/"subs").mkdir()
    (src/"subs"/"1.srt").write_bytes(b"text")
    assert submit()["status"] == "done"
    engine._move_to_completed.assert_called_once()
    assert engine.db.get_project("demo")["delivery_status"] == "delivered"


@pytest.mark.parametrize("folder", ["..", "X:temp", r"..\\x", "NUL", "a/b", "x."])
def test_invalid_folder(engine, project, folder):
    assert not engine.deliver_delivery_folder("demo", folder)[0]
    assert not project[1].exists()


def test_full_delivery_conflict_preserves_destination(engine, project):
    src, dst = project
    (dst/"video").mkdir(parents=True)
    (dst/"video"/"1.mp4").write_bytes(b"other")
    (dst/"keep").write_bytes(b"keep")
    engine._deliver_tasks["demo"] = dict(total=1, current=0, status="starting")
    engine._run_deliver_to_production("demo", str(src), str(dst))
    assert engine.get_deliver_status("demo")["status"] == "error"
    assert (dst/"video"/"1.mp4").read_bytes() == b"other"
    assert (dst/"keep").read_bytes() == b"keep"
    engine._move_to_completed.assert_not_called()


def test_failed_sync_not_completed(engine, project, monkeypatch):
    monkeypatch.setattr(engine, "_copy_dir", Mock(return_value=(False, "offline")))
    assert not engine.sync_project("demo")[0]
    assert engine.db.get_project("demo")["sync_status"] != "synced"


def test_only_selected_files(engine, project, monkeypatch):
    src, dst = project
    monkeypatch.setattr(engine, "get_dest_output_dir", lambda p: (str(dst), ""))
    src_file = src/"video"/"1.mp4"
    (src/"video"/"2.mp4").write_bytes(b"unselected")
    result = engine.deliver_files_batch("demo", [str(src_file), str(src/"missing")])
    assert [r["ok"] for r in result] == [True, False]
    assert (dst/"1.mp4").read_bytes() == b"movie"
    assert not (dst/"2.mp4").exists()
    assert not engine.db.get_project("demo").get("delivered_date")
    assert engine.get_deliver_status("demo")["status"] == "error"


def test_verified_progress_excludes_other_files(engine, project, monkeypatch):
    src, dst = project
    dst.mkdir()
    (dst/"other").write_bytes(b"keep")
    (src/"video"/"2.mp4").write_bytes(b"new")
    progress = []
    assert engine._copy_dir(src, dst, None, lambda n, total: progress.append((n,total)))[0]
    assert progress == [(1,2),(2,2)]
    assert (dst/"other").read_bytes() == b"keep"


def test_restore_api_separate_copy(tmp_db, tmp_path, monkeypatch):
    from flask import Flask
    import features
    monkeypatch.setattr(bs, "_BASE", tmp_path)
    monkeypatch.setattr(bs, "BACKUP_DIR", tmp_path / "backups")
    app = Flask(__name__)
    features.register_routes(app, tmp_db)
    client = app.test_client()
    tmp_db.upsert_project("first", "", "")
    backup = client.post("/api/backup/create").get_json()["backup"]
    tmp_db.upsert_project("second", "", "")
    result = client.post("/api/backup/restore", json={"name":backup["name"]}).get_json()
    assert result["ok"] and result["counts"]["projects"] == 1
    assert tmp_db.get_project("second")


def test_whole_folder_verified_success(engine, project, monkeypatch):
    import deliver
    src, dst = project
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda t: t.run())
    assert engine.deliver_to_production("demo")[0]
    assert engine.get_deliver_status("demo")["status"] == "done"
    assert (dst/"video"/"1.mp4").read_bytes() == b"movie"
    engine._move_to_completed.assert_called_once()


def test_same_project_cannot_start_second_delivery(engine, project, monkeypatch):
    import deliver
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda t: None)
    assert engine.deliver_delivery_folder("demo", "video")[0]
    assert not engine.deliver_delivery_folder("demo", "video")[0]
    assert not engine.deliver_to_production("demo")[0]


def test_auto_retention_preserves_unrelated_files(snapshots, monkeypatch):
    db, _ = snapshots
    p = bs.BACKUP_DIR / bs.backup_now(db, "auto")["name"]
    old = p.with_name("archive-auto-20010101-010101000000-aaaaaaaaaaaa.db")
    p.rename(old)
    p.with_suffix(".extra").rename(old.with_suffix(".extra"))
    unrelated = old.with_suffix(".extra")/"keep.txt"
    unrelated.write_text("keep")
    manual = bs.BACKUP_DIR / bs.backup_now(db)["name"]
    monkeypatch.setattr(bs, "MAX_BACKUPS", 1)
    bs._daily(db)
    assert not old.exists()
    assert unrelated.read_text() == "keep" and manual.exists()


def test_archive_never_merges_existing(engine, tmp_path):
    group = tmp_path/"group"
    engine.nas["group_root"] = str(group)
    source = group/"demo"
    other = group/"00已完成"/"demo"
    source.mkdir(parents=True)
    other.mkdir(parents=True)
    (source/"new").write_text("new")
    (other/"keep").write_text("old")
    engine.db.upsert_project("demo", "", str(source))
    assert not engine._move_to_completed("demo")[0]
    assert (source/"new").read_text() == "new"
    assert (other/"keep").read_text() == "old"


def test_archive_outside_root_blocked(engine, tmp_path):
    group = tmp_path/"group"
    group.mkdir()
    engine.nas["group_root"] = str(group)
    source = tmp_path/"elsewhere"
    source.mkdir()
    engine.db.upsert_project("demo", "", str(source))
    assert not engine._move_to_completed("demo")[0]
    assert source.exists()


def test_publication_retries_busy_directory_without_overwrite(tmp_path, monkeypatch):
    src, dst = tmp_path / "stage", tmp_path / "new.extra"
    src.mkdir()
    original = Path.rename
    calls = []

    def busy_once(path, target):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError("busy")
        return original(path, target)
    monkeypatch.setattr(Path, "rename", busy_once)
    bs._publish_new(src, dst)
    assert dst.is_dir() and len(calls) == 2
    src.mkdir()
    with pytest.raises(FileExistsError):
        bs._publish_new(src, dst)
    assert src.is_dir() and dst.is_dir() and len(calls) == 2


def test_persistent_publication_failure_is_visible(tmp_path, monkeypatch):
    def fail(path, target):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "rename", fail)
    monkeypatch.setattr(bs.time, "sleep", lambda n: None)
    with pytest.raises(PermissionError):
        bs._publish_new(tmp_path / "stage", tmp_path / "new.db")
