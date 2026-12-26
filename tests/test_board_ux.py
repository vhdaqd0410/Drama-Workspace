"""开发看板回归，只使用本地模拟数据。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
from threading import Event

from jinja2 import Template
import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_index_compiles_without_episode_tracking():
    page = Template((ROOT / "templates/index.html").read_text("utf-8")).render(api_key="")
    assert 'id="overviewCharts"' in page and "修改中" in page
    for removed in ["revision.js", "修改追踪", "tab-revision"]:
        assert removed not in page
    app = (ROOT / "backend/app.py").read_text("utf-8")
    assert "revision_routes" not in app
    assert "/api/revisions" not in app


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js")
def test_board_events():
    subprocess.run(["node", str(ROOT / "tests/dashboard_checks.js")], check=True, timeout=15)


def test_revising_preserves_existing_date_folder(engine, tmp_path):
    output = tmp_path / "group" / "01上映单集版"
    output.mkdir(parents=True)
    engine.db.upsert_project("demo", "", str(output.parent))
    day = datetime.now().strftime("%m%d修改")
    assert engine.set_custom_status("demo", "修改中")[0]
    assert engine.db.get_project("demo")["custom_status"] == "修改中"
    folder = output / day
    assert folder.is_dir()
    sample = folder / "01.mp4"
    sample.write_bytes(b"preserve")
    assert engine.set_custom_status("demo", "审核中")[0]
    assert engine.set_custom_status("demo", "修改中")[0]
    # 再次送审后必须隔离上一轮成片，重复点击同一状态也不应多建。
    assert engine.set_custom_status("demo", "修改中")[0]
    second = output / datetime.now().strftime("%m%d二次修改")
    assert set(output.iterdir()) == {folder, second} and not list(second.iterdir())
    assert sample.read_bytes() == b"preserve"


def test_readers_share_one_scan(engine, monkeypatch):
    entered, release = Event(), Event()
    calls = []

    def scan():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return {"group_all": []}

    monkeypatch.setattr(engine, "get_projects_enriched", scan)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(engine.get_projects_enriched_cached) for _ in range(5)]
        assert entered.wait(5)
        release.set()
        assert all(f.result()["group_all"] == [] for f in futures)
    assert len(calls) == 1


def test_scan_cannot_repopulate_invalidated_cache(engine, monkeypatch):
    def scan():
        engine.invalidate_projects_cache()
        return "old"
    monkeypatch.setattr(engine, "get_projects_enriched", scan)
    engine.get_projects_enriched_cached()
    monkeypatch.setattr(engine, "get_projects_enriched", lambda: "fresh")
    assert engine.get_projects_enriched_cached() == "fresh"


def test_batch_cannot_reuse_success_or_start_twice(engine, tmp_path, monkeypatch):
    src = tmp_path / "group" / "01上映单集版"
    src.mkdir(parents=True)
    (src / "1.mp4").write_bytes(b"first")
    dst = tmp_path / "test-dest"
    engine.db.upsert_project("demo", "", str(src.parent))
    monkeypatch.setattr(engine, "get_dest_output_dir", lambda name: (str(dst), ""))
    first = engine.reserve_batch("demo", 1, "editing", "")
    assert engine.reserve_batch("demo", 1, "editing", "") is None
    engine.run_reserved_batch("demo", ["1.mp4"], first)
    assert engine.get_deliver_status("demo")["status"] == "done"
    assert (dst / "1.mp4").read_bytes() == b"first"
    second = engine.reserve_batch("demo", 1, "revising", "missing")
    assert second["batch_id"] != first["batch_id"]
    assert engine.get_deliver_status("demo")["status"] == "starting"
    engine.run_reserved_batch("demo", ["1.mp4"], second)
    assert engine.get_deliver_status("demo")["status"] == "error"
    assert (dst / "1.mp4").read_bytes() == b"first"


def test_bulk_revision_uses_existing_folder_logic(engine, tmp_path):
    from flask import Flask
    from bulk_api import register_routes
    app = Flask(__name__)
    register_routes(app, engine.db, engine)
    group = tmp_path / "demo"
    output = group / "01上映单集版"
    output.mkdir(parents=True)
    engine.db.upsert_project("demo", "", str(group))
    with app.test_client() as client:
        result = client.post("/api/bulk/update_status", json={
            "names": ["demo", "demo", "missing"], "custom_status": "修改中"
        }).get_json()
    assert result["updated"] == 1
    assert len(result["warnings"]) == 1 and "missing" in result["warnings"][0]
    assert (output / datetime.now().strftime("%m%d修改")).is_dir()


def test_sync_preserves_edits_during_copy(engine, tmp_path, monkeypatch):
    src, dst = tmp_path / 'src', tmp_path / 'dst'
    src.mkdir()
    engine.db.upsert_project("demo", str(src), str(dst))

    def copy(*args, **kwargs):
        engine.db.update_project_status("demo", custom_status="剪辑中", project_month="2025-11",
                                        total_episodes=62)
        return True, "ok"

    monkeypatch.setattr(engine, "_copy_dir", copy)
    monkeypatch.setattr(engine, "auto_detect_total_episodes", lambda name: 77)
    monkeypatch.setattr(engine, "_notify_desktop", lambda *args, **kw: None)
    assert engine.sync_project("demo")[0]
    p = engine.db.get_project("demo")
    assert (p["custom_status"], p["project_month"], p["total_episodes"]) == ("剪辑中", "2025-11", 62)
    assert p["sync_status"] == "synced"


def test_sync_defaults_and_duplicate_guard(engine, tmp_path, monkeypatch):
    engine.db.upsert_project("demo", str(tmp_path / "src"), str(tmp_path / "dst"))
    calls = []
    monkeypatch.setattr(engine, "_copy_dir", lambda *a, **kwargs: (calls.append(1) or True, ""))
    monkeypatch.setattr(engine, "_notify_desktop", lambda *a, **kw: None)

    def detect(name):
        engine.db.update_project_status(name, total_episodes=48)
        return 50

    monkeypatch.setattr(engine, "auto_detect_total_episodes", detect)
    reservation = engine.reserve_sync("demo")
    assert reservation and not engine.reserve_sync("demo")
    assert engine.sync_project("demo")[0] and not calls
    assert engine.sync_project("demo", reservation)[0]
    assert calls == [1] and not engine._sync_heartbeat
    p = engine.db.get_project("demo")
    assert p["custom_status"] == "分集中" and p["project_month"] == datetime.now().strftime("%Y-%m")
    assert p["total_episodes"] == 48
