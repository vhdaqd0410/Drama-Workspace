"""仅在临时目录复现二部按集选择文件后的资源管理器复制。"""
import os
from unittest.mock import Mock

import pytest

import windows_transfer

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 桌面复制")


@pytest.fixture
def batch(engine, tmp_path, monkeypatch):
    src = tmp_path / "group" / "demo" / "01上映单集版"
    dst = tmp_path / "production" / "demo" / src.name
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    engine.db.upsert_project("demo", str(dst.parent), str(src.parent))
    engine.db.update_project_status("demo", custom_status="剪辑中", total_episodes=70)
    monkeypatch.setattr(engine, "_sse_publish", Mock())
    monkeypatch.setattr(engine, "get_dest_output_dir", lambda name: (str(dst), ""))
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    return src, dst


def run(engine, names, mode="editing", folder=""):
    job = engine.reserve_batch("demo", len(names), mode, folder)
    engine.run_reserved_batch("demo", names, job)
    result = engine.get_deliver_status("demo")
    assert result["batch_id"] == job["batch_id"]
    return result


def test_one_copy_per_70_files_and_none_on_retry(engine, batch, monkeypatch):
    src, dst = batch
    names = [f"EP{n:02d}.mp4" for n in range(1, 71)]
    for name in names + ["其他.mp4"]:
        (src / name).write_bytes(name.encode())
    calls, progress = [], []
    import task_registry
    original = task_registry.update

    def record(tid, **kwargs):
        result = original(tid, **kwargs)
        progress.append(task_registry.get(tid)["pct"])
        return result

    def shell(pairs, report, *, silent=False):
        calls.append((len(pairs), silent))
        for n, (source, target) in enumerate(pairs, 1):
            target.write_bytes(source.read_bytes())
            report(n, len(pairs), int(99*n/len(pairs)), "复制中")

    monkeypatch.setattr(task_registry, "update", record)
    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, names)
    assert calls == [(70, False)]
    assert task["status"] == "done" and task["current"] == task["total"] == 70
    assert [r["name"] for r in task["results"]] == names
    assert progress == sorted(progress) and max(progress) == 99
    assert engine._sse_publish.call_count == 1
    assert not (dst / "其他.mp4").exists()
    assert run(engine, names)["status"] == "done"
    assert calls == [(70, False)]


def test_cancel_stops_batch_and_retry_only_submits_missing(engine, batch, monkeypatch):
    src, dst = batch
    names = ["EP1.mp4", "EP2.mp4", "EP3.mp4"]
    for name in names:
        (src / name).write_bytes(name.encode())
    calls = []

    def shell(pairs, report, **kwargs):
        calls.append([source.name for source, _ in pairs])
        for source, target in pairs:
            target.write_bytes(source.read_bytes())
            if len(calls) == 1:
                raise OSError("资源管理器复制已取消")

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, names)
    assert calls == [names] and task["status"] == "error" and task["partial"]
    assert [r["ok"] for r in task["results"]] == [True, False, False]
    assert "取消" in task["message"] and not (dst / names[1]).exists()
    import task_registry
    assert task["pct"] == task_registry.get(task["task_id"])["pct"] <= 33
    assert not engine.db.get_project("demo").get("last_delivered_at")
    assert engine.db.get_project("demo")["delivery_status"] == "error"
    assert run(engine, names)["status"] == "done"
    assert calls == [names, names[1:]]


def test_revision_skips_existing_conflicts_and_out_of_scope(engine, batch, monkeypatch):
    src, dst = (root / "1224修改" for root in batch)
    src.mkdir()
    dst.mkdir()
    engine.db.set_leader_scope("demo", 0, 4)
    names = [f"EP{n}.mp4" for n in range(1, 6)]
    for name in names:
        (src / name).write_bytes(name.encode())
    (dst / names[0]).write_bytes(b"EP1.mp4")
    (dst / names[1]).write_bytes(b"protect")
    calls = []

    def shell(pairs, report, **kwargs):
        calls.append([source.name for source, _ in pairs])
        for source, target in pairs:
            target.write_bytes(source.read_bytes())

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, names, "revising", src.name)
    assert calls == [names[2:4]] and task["status"] == "error"
    assert [r["ok"] for r in task["results"]] == [True, False, True, True, False]
    assert (dst / names[1]).read_bytes() == b"protect"
    assert not (dst / names[-1]).exists()


def test_real_shell_multi_file_copy_and_verification(engine, batch, monkeypatch):
    src, dst = batch
    names = [f"第{n}集.mp4" for n in range(1, 71)]
    for name in names:
        (src / name).write_bytes(name.encode())
    native, calls = windows_transfer.copy_files, []

    def shell(pairs, report, **kwargs):
        assert all(s.parent == src and t.parent == dst for s, t in pairs)
        calls.append(len(pairs))
        native(pairs, report, silent=True)

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, names)
    assert calls == [70] and task["status"] == "done"
    for name in names:
        assert (src / name).read_bytes() == (dst / name).read_bytes()


@pytest.mark.parametrize("side", ["group", "production"])
def test_existing_pair_changed_during_system_copy(engine, batch, monkeypatch, side):
    src, dst = batch
    names = ["EP1.mp4", "EP2.mp4"]
    for name in names:
        (src / name).write_bytes(b"episode")
    (dst / names[1]).write_bytes(b"episode")

    def shell(pairs, report, **kwargs):
        assert pairs == [(src / names[0], dst / names[0])]
        (dst / names[0]).write_bytes(b"episode")
        ((src if side == "group" else dst) / names[1]).write_bytes(b"changed size")

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, names)
    assert task["status"] == "error" and [r["ok"] for r in task["results"]] == [True, False]
    assert not engine.db.get_project("demo").get("last_delivered_at")


def test_canceled_after_copy_is_not_success(engine, batch, monkeypatch):
    src, dst = batch
    (src / "EP1.mp4").write_bytes(b"episode")

    def shell(pairs, report, **kwargs):
        (dst / "EP1.mp4").write_bytes(b"episode")
        raise OSError("已取消")

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    task = run(engine, ["EP1.mp4"])
    assert task["status"] == "error" and "取消" in task["message"]
    assert not engine.db.get_project("demo").get("last_delivered_at")
    assert engine.db.get_project("demo")["delivery_status"] == "error"


def test_manual_reset_does_not_leave_delivering_status(engine, batch, monkeypatch):
    src, dst = batch
    (src / "EP1.mp4").write_bytes(b"episode")

    def shell(pairs, report, **kwargs):
        (dst / "EP1.mp4").write_bytes(b"episode")
        engine.reset_deliver_task("demo")

    monkeypatch.setattr(windows_transfer, "copy_files", shell)
    job = engine.reserve_batch("demo", 1, "editing", "")
    engine.run_reserved_batch("demo", ["EP1.mp4"], job)
    assert job["status"] == "error"
    assert engine.db.get_project("demo")["delivery_status"] == "error"
    assert not engine.db.get_project("demo").get("last_delivered_at")
