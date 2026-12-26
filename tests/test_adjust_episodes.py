# -*- coding: utf-8 -*-
"""卡片「✏️ 调整分集」流程：替换项目分集 + 失效 episodes_status 缓存。

覆盖：
  - import_episodes 为整体覆盖（替换而非追加）
  - import_episodes 后 sync_engine 的 episodes_status / delivery_stats 缓存被清除
"""
import ast
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify

BACKEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)


class _FakeSyncEngine:
    """带缓存的假 sync_engine，用于验证 import_episodes 会清缓存。"""
    def __init__(self):
        self._episode_status_cache = {"P1": (0.0, {"ok": True})}
        self._delivery_stats_cache = {"P1": (0.0, {"found": True})}


@pytest.fixture()
def ctx(tmp_db, tmp_path, monkeypatch):
    from enhanced_routes import _register_enhanced_routes
    writes = []
    tmp_db.set_setting("fj_target_path", str(tmp_path / "目标.xlsx"))

    def write(path, name, rows):
        writes.append((path, name, rows))
        return True, ""

    monkeypatch.setattr("fenji_exporter.update_project_assign_in_file", write)
    eng = _FakeSyncEngine()
    a = Flask(__name__)
    a.config["TESTING"] = True
    _register_enhanced_routes(a, tmp_db, sync_engine=eng)
    return {"client": a.test_client(), "db": tmp_db, "eng": eng, "writes": writes}


def test_import_episodes_replaces_plan(ctx):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    # 先写入旧分集
    client.post("/api/bulk/import_episodes",
                json={"project_name": "P1", "total_episodes": 5,
                      "assign": {"1": "张三", "2": "张三", "3": "李四"}})
    assert db.get_episode_plan("P1").get("1") == "张三"

    # 调整后替换（整体覆盖）：只保留 1、2，且换人
    r = client.post("/api/bulk/import_episodes",
                    json={"project_name": "P1", "total_episodes": 5,
                          "assign": {"1": "王五", "2": "王五"}})
    assert r.get_json()["ok"] is True
    plan2 = db.get_episode_plan("P1")
    assert plan2.get("1") == "王五"
    assert plan2.get("2") == "王五"
    assert "3" not in plan2, "整体覆盖：旧的第3集应被移除"


def test_import_episodes_clears_sync_engine_caches(ctx):
    client, eng = ctx["client"], ctx["eng"]
    assert "P1" in eng._episode_status_cache
    r = client.post("/api/bulk/import_episodes",
                    json={"project_name": "P1", "total_episodes": 3,
                          "assign": {"1": "张三"}})
    assert r.get_json()["ok"] is True
    assert "P1" not in eng._episode_status_cache, "import_episodes 后应清 episodes_status 缓存"
    assert "P1" not in eng._delivery_stats_cache, "import_episodes 后应清 delivery_stats 缓存"


def test_light_list_includes_scope():
    # 只注册这个路由，避免启动 app.py 的全局引擎和后台任务。
    source = Path(BACKEND) / "app.py"
    tree = ast.parse(source.read_text("utf-8-sig"))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == "api_projects_light"]
    app = Flask(__name__)
    projects = {"production": [{"name": "P1", "leader_partial_episodes": 40}],
                "group_all": [{"name": "P2"}, {"name": "P3", "leader_partial_episodes": 30}]}
    engine = SimpleNamespace(get_projects_enriched_cached=lambda: projects)
    exec(compile(tree, str(source), "exec"), dict(app=app, jsonify=jsonify, sync_engine=engine))
    rows = app.test_client().get("/api/projects/light").get_json()
    assert [r["leader_partial_episodes"] for r in rows] == [40, 0, 30]


@pytest.mark.parametrize("scope,original,sent,expected", [
    (27, 88, 27, 88), (30, 88, 30, 88), (40, 88, 88, 88), (30, 0, 75, 75), (40, 0, 0, 0), (0, 88, 90, 90),
])
def test_scoped_assignment_and_total(ctx, scope, original, sent, expected):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    db.set_episodes("P1", original, 8)
    db.set_episode_plan("P1", {"1": "旧", "56": "旧"})
    db.set_leader_scope("P1", 0, scope)
    before = client.get("/api/project/P1/episodes_plan").get_json()
    assert before["leader_partial_episodes"] == scope and before["total_episodes"] == original
    assert before["plan"] == {"1": "旧", "56": "旧"}
    assign = {"1": "甲", "2": "甲", str(scope or expected): "乙"}
    payload = dict(project_name="P1", expected_scope=scope, total_episodes=sent, assign=assign)
    if scope:
        payload["previous_plan"] = before["plan"]
    result = client.post("/api/bulk/import_episodes", json=payload)
    assert result.status_code == 200 and result.get_json()["file_synced"]
    assert len(ctx["writes"]) == 1
    current = client.get("/api/project/P1/episodes_plan").get_json()
    assert current["leader_partial_episodes"] == scope and current["total_episodes"] == expected
    assert current["plan"] == assign and db.get_editor_workload("P1") == {"甲": 2, "乙": 1}
    assert db.get_project("P1")["current_episodes"] == 8


@pytest.mark.parametrize("scope,old,episode,status", [
    (0, {}, 1, 409), (40, {}, 1, 409), (30, None, 1, 409), (30, {}, 1, 409),
    (30, {"1": "旧"}, 31, 400), ("30", {}, 1, 400), (False, {}, 1, 400),
    (None, {}, 1, 400), (50, {}, 1, 409), (1000, {}, 1, 400),
])
def test_conflict_or_invalid_scope_rejected_before_excel_and_db(ctx, scope, old, episode, status,
                                                               monkeypatch, tmp_path):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    db.set_episodes("P1", 75, 8)
    db.set_leader_scope("P1", 0, 30)
    db.set_episode_plan("P1", {"1": "旧"})
    db.set_editor_workload("P1", {"旧": 1})
    before = db.get_project("P1")
    payload = dict(expected_scope=scope, total_episodes=75)
    if old is not None:
        payload["previous_plan"] = old
    target = tmp_path / "目标.xlsx"
    target.write_bytes(b"unchanged")
    backups = tmp_path / "backups"
    monkeypatch.setattr("enhanced_routes._BACKUP_DIR", str(backups))
    export = client.post("/api/fenji/export_excel", json=dict(
        payload, projectName="P1", assign=[{"person": "新", "range": str(episode)}],
        target_path=str(target), template_b64="YWJj"))
    assert export.status_code == status
    assert not backups.exists() and target.read_bytes() == b"unchanged"
    save = client.post("/api/bulk/import_episodes", json=dict(
        payload, project_name="P1", assign={str(episode): "新"}))
    assert save.status_code == status
    assert not ctx["writes"] and db.get_project("P1") == before


def test_race_after_validation_preserves_other_save(ctx, monkeypatch):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    db.set_leader_scope("P1", 0, 30)
    original = db.replace_episode_assignment

    def racing_save(*args, **kwargs):
        original("P1", {"2": "他人"}, 80)
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "replace_episode_assignment", racing_save)
    r = client.post("/api/bulk/import_episodes", json=dict(
        project_name="P1", expected_scope=30, previous_plan={}, total_episodes=70, assign={"1": "新"}))
    assert r.status_code == 409 and not ctx["writes"]
    assert db.get_episode_plan("P1") == {"2": "他人"}
    assert db.get_editor_workload("P1") == {"他人": 1}
    assert db.get_project("P1")["total_episodes"] == 80


def test_scope_change_while_rendering_does_not_replace_target(ctx, tmp_path, monkeypatch):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    db.set_leader_scope("P1", 0, 40)
    target = tmp_path / "目标.xlsx"
    target.write_bytes(b"original")
    monkeypatch.setattr("enhanced_routes._BACKUP_DIR", str(tmp_path / "backups"))

    def render(*args, **kwargs):
        db.set_leader_scope("P1", 40, 30)
        return b"new", True

    monkeypatch.setattr("enhanced_routes.export_upsert", render)
    r = client.post("/api/fenji/export_excel", json=dict(
        projectName="P1", expected_scope=40, previous_plan={}, total_episodes=90,
        assign=[{"person": "甲", "range": "1-40"}],
        target_path=str(target), template_b64="YWJj"))
    assert r.status_code == 409 and target.read_bytes() == b"original"
    assert db.get_project("P1")["leader_partial_episodes"] == 30
    assert db.get_episode_plan("P1") == {}

def test_legacy_paste_cannot_shorten_project_or_drop_tail(ctx):
    db, client = ctx["db"], ctx["client"]
    db.upsert_project("P1", "", "")
    db.set_episodes("P1", 80, 6)
    db.set_leader_scope("P1", 0, 27)
    body = dict(project_name="P1", total_episodes=27, assign={"27": "甲"})
    endpoint = "/api/bulk/import_episodes"
    assert client.post(endpoint, json=body).status_code == 200
    assert db.get_project("P1")["total_episodes"] == 80
    assert client.post(endpoint, json={**body, "assign": {"28": "乙"}}).status_code == 400
    db.set_episode_plan("P1", {"28": "保留"})
    assert client.post(endpoint, json=body).status_code == 409
    assert db.get_episode_plan("P1") == {"28": "保留"}


@pytest.mark.parametrize("phase", ["", "待同步", "分集中", "剪辑中", "待提交审核", "审核中",
                                    "二审中", "修改中", "待交付", "待质检", "质检中", "交付中", "已完成"])
def test_sync_assignment_only_starts_editing_for_new_work(ctx, phase):
    db = ctx["db"]
    db.upsert_project("P1", "", "")
    old_time = "2026-09-01 11:12:13"
    db.update_project_status("P1", custom_status=phase, status_changed_at=old_time)
    rv = ctx["client"].post("/api/bulk/import_episodes", json={
        "project_name": "P1", "total_episodes": 3, "assign": {"1": "林", "2": "乔"}, "start_editing": True})
    assert rv.status_code == 200 and rv.json["ok"]
    row = db.get_project("P1")
    assert db.get_episode_plan("P1") == {"1":"林","2":"乔"}
    if phase in ("", "待同步", "分集中"):
        assert row["custom_status"] == "剪辑中"
        assert row["status_changed_at"] != old_time
    else:
        assert row["custom_status"] == phase
        assert row["status_changed_at"] == old_time


def test_plan_only_request_does_not_advance_status(ctx):
    db = ctx["db"]
    db.upsert_project("P1", "", "")
    db.update_project_status("P1", custom_status="分集中")
    rv = ctx["client"].post("/api/bulk/import_episodes", json={
        "project_name": "P1", "total_episodes": 2, "assign": {"1": "林"}})
    assert rv.json["ok"] and db.get_project("P1")["custom_status"] == "分集中"
