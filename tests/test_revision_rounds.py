"""同日多轮修改须按原目录名预览和回传，不与原片或其他轮次混用。"""
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def versions(engine, tmp_path, monkeypatch):
    monkeypatch.delenv("DRAMA_DESKTOP", raising=False)
    monkeypatch.setattr(engine, "_sse_publish", Mock())
    src, dst = [tmp_path / side / "demo" / "03_交片" / "01上映单集版-有码版本"
                for side in ("group", "production")]
    for root in (src, dst):
        (root / "1224修改").mkdir(parents=True)
        (root / "1224修改" / "EP1.mp4").write_bytes(b"first")
    engine.db.upsert_project("demo", str(dst.parents[1]), str(src.parents[1]))
    engine.db.update_project_status("demo", custom_status="修改中")
    return src, dst


def test_revision_list_same_day_rounds_on_both_sides(engine, versions):
    names = ["1224第十次修改", "1224第3次修改", "1224二次修改", "1224修改", "1224", "1223第12次修改"]
    for root in versions:
        for folder in names + ["1224修改备份", "1224字幕", "1224次修改", "1224二次修改旧", "1224第十十次修改"]:
            (root / folder).mkdir(exist_ok=True)
        (root / "1224第四次修改").write_bytes(b"not a folder")
    for root, listing in zip(versions, (engine.list_all_revision_folders,
                                        engine.list_all_revision_folders_on_destination)):
        assert listing("demo") == [{"name": n, "path": str(root / n), "date": n[:4]} for n in names]
    assert engine.find_revision_folder("demo") == (str(versions[0] / names[0]), names[0])


def test_preview_and_send_same_revision_without_changing_originals(engine, versions):
    src, dst = versions
    second = src / "1224二次修改"
    second.mkdir()
    for name in ("EP1.mp4", "EP2.mp4"):
        (second / name).write_bytes(b"second")
    root = engine.list_files_by_mode("demo", "revising")
    assert root["folders"][0] == dict(name=second.name, path=second.name, abs_path=str(second))
    result = engine.list_files_by_mode("demo", "revising", second.name)
    assert [f["name"] for f in result["files"]] == ["EP1.mp4", "EP2.mp4"]
    assert Path(engine.get_file_path_for_preview("demo", "EP1.mp4", "revising", second.name)) == second / "EP1.mp4"
    assert engine.deliver_revision_batch("demo", ["EP1.mp4"], second.name)[0]["ok"]
    assert not (dst / second.name / "EP2.mp4").exists()
    assert engine.deliver_revision_folders_batch("demo", [second.name])[0]["ok"]
    for name in ("EP1.mp4", "EP2.mp4"):
        assert (dst / second.name / name).read_bytes() == b"second"
    for root in versions:
        assert (root / "1224修改" / "EP1.mp4").read_bytes() == b"first"


def test_preview_missing_file_never_plays_another_version(engine, versions):
    src, _ = versions
    (src / "EP2.mp4").write_bytes(b"original")
    assert engine.get_file_path_for_preview("demo", "EP2.mp4", "revising", "1224修改") is None


def test_same_name_prefers_same_version_for_preview_and_batch(engine, versions):
    for root in versions:
        other = root.with_name("01上映单集版-无码版本") / "1224修改"
        other.mkdir(parents=True)
        (other / "EP1.mp4").write_bytes(b"other")
    src, dst = versions
    (src / "1224修改" / "EP2.mp4").write_bytes(b"first")
    root = engine.list_files_by_mode("demo", "revising")
    assert [f["abs_path"] for f in root["folders"]] == [str(src / "1224修改")]
    assert engine.deliver_revision_folders_batch("demo", ["1224修改"])[0]["ok"]
    assert (dst / "1224修改" / "EP2.mp4").read_bytes() == b"first"
    assert not (dst.with_name("01上映单集版-无码版本") / "1224修改" / "EP2.mp4").exists()


def test_folder_batch_uses_same_destination_as_single_file(engine, versions):
    src, dst = versions
    folder = "1224二次修改"
    (src / folder).mkdir()
    (src / folder / "EP2.mp4").write_bytes(b"second")
    other = dst.with_name("01上映单集版-无码版本") / folder
    other.mkdir(parents=True)
    (other / "EP1.mp4").write_bytes(b"leave alone")
    assert engine.deliver_revision_folders_batch("demo", [folder])[0]["ok"]
    assert (dst / folder / "EP2.mp4").read_bytes() == b"second"
    assert (other / "EP1.mp4").read_bytes() == b"leave alone"
    assert not (other / "EP2.mp4").exists()


@pytest.fixture
def preview_client(engine, monkeypatch):
    import app
    import deliver
    from datetime import datetime

    class FixedDate(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 12, 24)

    monkeypatch.setattr(deliver, "datetime", FixedDate)
    monkeypatch.setattr(app, "sync_engine", engine)
    monkeypatch.setattr(app, "_API_SECRET", "unit")
    client = app.app.test_client()
    client.environ_base["HTTP_X_API_KEY"] = "unit"
    return client


def _new_today(client, **extra):
    return client.post("/api/project/demo/preview_folder",
                       json={"mode": "revising", "action": "mkdir_revision", **extra})


def test_first_second_third_and_status_still_idempotent(engine, preview_client, tmp_path):
    root = tmp_path / "demo" / "01上映单集版"
    root.mkdir(parents=True)
    engine.db.upsert_project("demo", "", str(root.parent))
    (root / "1223第十次修改").mkdir()
    for expected in ("1224修改", "1224二次修改", "1224三次修改"):
        view = preview_client.get("/api/output_files/demo?mode=revising").get_json()
        assert view["next_revision_folder"] == expected
        created = _new_today(preview_client).get_json()
        assert created["ok"] and created["name"] == expected
        assert Path(created["path"]) == root / expected and (root / expected).is_dir()
        assert engine.find_revision_folder("demo")[1] == expected
    marker = root / "1224修改" / "EP1.mp4"
    marker.write_bytes(b"preserve")
    assert engine.set_custom_status("demo", "修改中")[0]
    assert len(list(root.iterdir())) == 4 and marker.read_bytes() == b"preserve"


def test_button_scans_again_and_handles_old_suffixes(versions, preview_client, engine):
    src, dst = versions
    assert engine.list_files_by_mode("demo", "revising")["next_revision_folder"] == "1224二次修改"
    (src / "1224修改-2").mkdir()
    assert engine.list_files_by_mode("demo", "revising")["next_revision_folder"] == "1224三次修改"
    (src / "1224第9次修改").mkdir()
    (src / "1224修改备份").mkdir()
    for name in ("1224十次修改", "1224十一次修改"):
        assert _new_today(preview_client).get_json()["name"] == name
        assert (src / name).is_dir() and not (dst / name).exists()
    assert (src / "1224修改" / "EP1.mp4").read_bytes() == b"first"


def test_create_revision_rejects_other_locations_and_existing_file(versions, preview_client):
    src, dst = versions
    for extra in [{"mode": "delivery"}, {"subpath": "1224修改"}, {"folder": str(dst)}, {"name": "../elsewhere"}]:
        assert _new_today(preview_client, **extra).status_code == 400
    conflict = src / "1224二次修改"
    conflict.write_bytes(b"not a directory")
    assert not _new_today(preview_client).get_json()["ok"]
    assert conflict.read_bytes() == b"not a directory"
    assert not (src / "1224三次修改").exists()


def test_simultaneous_requests_never_reuse_a_folder(versions, engine, preview_client):
    from concurrent.futures import ThreadPoolExecutor
    src, _ = versions
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(engine.create_today_revision_folder, ["demo", "demo"]))
    assert {Path(p).name for p in paths} == {"1224二次修改", "1224三次修改"}
    assert all(Path(p).parent == src and Path(p).is_dir() for p in paths)
