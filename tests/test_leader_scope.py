"""项目的半部组奖与制作 / 个人工作量相互独立。"""
import json
import sqlite3

import pytest
from flask import Flask

import commission
import commission_custom
import commission_service as service


MONTH = "2026-12"


@pytest.fixture
def client(tmp_db, tmp_path, monkeypatch):
    config = tmp_path / "rules.json"
    config.write_text(json.dumps({
        "人员角色": {"组长甲": "剪辑组长", "组员乙": "一卡剪辑", "组员丙": "二卡剪辑"},
        "小组": {"一": {"组长": "组长甲", "成员": ["组员乙"]},
                 "二": {"组长": "组长甲", "成员": ["组员丙"]}},
        "rules": {"剪辑组长": {"组内每部提成": 100, "每集单价": 20}},
    }), encoding="utf8")
    monkeypatch.setattr(service, "_PLUGIN_CFG", str(config))
    monkeypatch.setattr(commission_custom, "_STORE", str(tmp_path / "custom.json"))
    app = Flask(__name__)
    commission.register_routes(app, tmp_db)
    return app.test_client()


def add(db, name, team, month=MONTH):
    db.upsert_project(name, "", "")
    db.update_project_status(name, project_month=month, total_episodes=30 if name == "短剧" else 80)
    db.set_episode_plan(name, {str(i): person for i, person in enumerate(team, 1)})


def save(client, name, old, new):
    return client.post(f"/api/project/{name}/leader_scope",
                       json={"previous": old, "leader_partial_episodes": new})


def pay(client):
    data = client.get("/api/commission/monthly?month=" + MONTH).get_json()
    assert data["ok"]
    return data, {r["name"]: r for r in data["rows"]}


def test_explicit_scope_counts_real_projects_once_and_preserves_individual_pay(tmp_db, client):
    add(tmp_db, "短剧", ["组员乙"] * 30)
    add(tmp_db, "合作", ["组长甲", "组员乙", "组员丙"])
    add(tmp_db, "片段", ["组员丙"] * 40)
    add(tmp_db, "未分集", [])
    add(tmp_db, "上月", ["组长甲"], "2026-11")
    add(tmp_db, "其他组", ["外组"])
    before, people = pay(client)
    assert people["组长甲"]["group_bonus"] == 300
    project = tmp_db.get_project("合作")
    assert save(client, "合作", 0, 30).status_code == 200
    assert tmp_db.get_project("合作") == {**project, "leader_partial_episodes": 30}
    assert save(client, "片段", 0, 40).status_code == 200
    data, current = pay(client)
    leader = current.pop("组长甲")
    people.pop("组长甲")
    assert current == people
    assert data["group_completed"]["组长甲"] == leader["project_count"] == 3
    assert (leader["full_count"], leader["half_count"], leader["group_units"]) == (1, 2, 2)
    assert leader["episodes"] == 1 and leader["commission"] == 220
    assert leader["group_bonus"] == 200
    assert {item["name"]: item["units"] for item in leader["group_projects"]} == {
        "短剧": 1, "合作": 0.5, "片段": 0.5}
    assert before["summary"]["total_commission"] - data["summary"]["total_commission"] == 100
    assert before["summary"]["total_episodes"] == data["summary"]["total_episodes"]


def test_group_without_leader_edits_and_restore(tmp_db, client):
    add(tmp_db, "仅组员", ["组员丙"])
    assert save(client, "仅组员", 0, 30).status_code == 200
    tmp_db.upsert_project("仅组员", "", "")
    tmp_db.set_episode_plan("仅组员", {"1": "组员乙", "2": "组员丙"})
    assert pay(client)[1]["组长甲"]["commission"] == 50
    tmp_db.set_project_void("仅组员")
    assert pay(client)[1] == {}
    assert save(client, "仅组员", 30, 0).status_code == 409
    tmp_db.set_project_void("仅组员", restore=True)
    assert pay(client)[1]["组长甲"]["commission"] == 50
    assert save(client, "仅组员", 30, 40).status_code == 200
    assert save(client, "仅组员", 40, 0).status_code == 200
    assert pay(client)[1]["组长甲"]["commission"] == 100


def test_conflicting_scope_and_invalid_input_do_not_change_saved_range(tmp_db, client):
    add(tmp_db, "甲", ["组长甲"])
    assert save(client, "甲", 0, 40).status_code == 200
    assert save(client, "甲", 0, 30).status_code == 409
    for value in (True, False, -1, 81, 1000, None, "30", 30.0, []):
        assert save(client, "甲", 40, value).status_code == 400
    assert client.post("/api/project/甲/leader_scope", json=[]).status_code == 400
    assert tmp_db.get_project("甲")["leader_partial_episodes"] == 40
    with tmp_db.get_conn() as conn:
        logs = conn.execute("SELECT detail FROM audit_logs WHERE action='组长计奖范围'").fetchall()
        assert [r[0] for r in logs] == ["整剧 → 前 40 集"]
    with pytest.raises(sqlite3.IntegrityError), tmp_db.get_conn() as conn:
        conn.execute("UPDATE projects SET leader_partial_episodes=1000 WHERE name='甲'")


def test_old_void_snapshot_and_db_upgrade_default_to_full(tmp_db, client):
    add(tmp_db, "保留", ["组长甲"])
    add(tmp_db, "作废", ["组员乙"])
    tmp_db.set_project_void("作废")
    with tmp_db.get_conn() as conn:
        snapshot = json.loads(conn.execute("SELECT snapshot FROM voided_projects").fetchone()[0])
        snapshot.pop("leader_partial_episodes")
        conn.execute("UPDATE voided_projects SET snapshot=?", (json.dumps(snapshot),))
        conn.execute("ALTER TABLE projects DROP COLUMN leader_partial_episodes")
    tmp_db.init_db()
    tmp_db.init_db()
    tmp_db.set_project_void("作废", restore=True)
    assert pay(client)[1]["组长甲"]["group_bonus"] == 200


@pytest.mark.parametrize("price", [0, 101, 120])
def test_configured_price_and_custom_without_group_projects(price):
    cfg = ({"甲": "剪辑组长"}, {"剪辑组长": {"组内每部提成": price}}, {})
    workload = [{"name": "甲", "projects": 1, "assigned": 9, "billable": 0, "custom_bonus": 40}]
    rows, _ = service.compute_commission_breakdown(workload, config=cfg, leader_ledger={})
    assert rows[0]["commission"] == 40
    ledger = {"甲": [{"name": "前段", "leader_partial_episodes": 30, "units": 0.5}]}
    rows, _ = service.compute_commission_breakdown(workload, config=cfg, leader_ledger=ledger)
    assert rows[0]["commission"] == 40 + price / 2


def test_legacy_column_keeps_30_40_and_voided_projects(tmp_db, client):
    for length in (0, 30, 40):
        add(tmp_db, str(length), ["组员乙"])
    with tmp_db.get_conn() as conn:
        conn.execute("ALTER TABLE projects DROP COLUMN leader_partial_episodes")
        conn.execute("""ALTER TABLE projects ADD COLUMN leader_partial_episodes
                        INTEGER NOT NULL DEFAULT 0 CHECK (leader_partial_episodes IN (0, 30, 40))""")
        conn.execute("UPDATE projects SET leader_partial_episodes=CAST(name AS INTEGER)")
    tmp_db.set_project_void("40")
    before = tmp_db.get_all_projects()
    tmp_db.init_db()
    tmp_db.init_db()
    assert tmp_db.get_all_projects() == before
    tmp_db.set_project_void("40", restore=True)
    assert tmp_db.get_project("40")["leader_partial_episodes"] == 40
    assert save(client, "0", 0, 27).status_code == 200
    assert pay(client)[1]["组长甲"]["group_bonus"] == 150
    assert save(client, "30", 30, 0).status_code == 200
    assert pay(client)[1]["组长甲"]["group_bonus"] == 200
    with tmp_db.get_conn() as conn:
        assert conn.execute("pragma integrity_check").fetchone()[0] == "ok"


def test_scoped_output_counts_distinct_settled_numbers_only(tmp_db, engine, monkeypatch):
    add(tmp_db, "P", ["组员乙"] * 80)
    tmp_db.set_leader_scope("P", 0, 27)
    videos = [f"EP{i}.mp4" for i in range(1, 29) if i != 8] + ["EP2-dup.mov", "预告.mp4"]
    writing = ["EP8.mp4", "EP29.mp4"]

    def files(name, which, settled_only):
        return videos if settled_only else videos + writing

    monkeypatch.setattr(engine, "_collect_video_filenames", files)
    status = engine.get_episode_status("P")
    assert (status["current_count"], status["total"], status["pending_count"]) == (26, 27, 1)
    assert status["missing"] == [8] and status["editor_missing"] == [{"episode": 8, "editor": "组员乙"}]
    assert len(status["editor_plan"]) == 27 and status["unnamed"] == ["预告.mp4"]
    videos.append(writing.pop(0))
    status = engine.get_episode_status("P", force=True)
    assert status["current_count"] == 27 and not status["missing"] and not status["pending_count"]
    tmp_db.set_leader_scope("P", 27, 0)
    whole = engine.get_episode_status("P")
    assert whole["total"] == 80 and whole["missing"][0] == 29 and len(whole["editor_plan"]) == 80


def test_scoped_auto_delivery_and_changes_during_tasks(tmp_db, engine, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from watcher import Watcher

    add(tmp_db, "P", ["组员乙"])
    qa = SimpleNamespace(is_running=lambda _: True)
    app = Flask(__name__)
    commission.register_routes(app, tmp_db, sync_engine=engine, qa_engine=qa)
    client = app.test_client()
    assert save(client, "P", 0, 1).status_code == 409
    qa.is_running = lambda _: False
    monkeypatch.setattr(engine, "_deliver_task_active", lambda _: (True, "busy"))
    assert save(client, "P", 0, 1).status_code == 409
    monkeypatch.setattr(engine, "_deliver_task_active", lambda _: (False, ""))
    assert save(client, "P", 0, 1).status_code == 200
    calls = []
    monkeypatch.setattr(engine, "deliver_file", lambda name, path, *, silent: (True, calls.append((name, path, silent))))
    watcher = Watcher({"nas": {"group_root": str(tmp_path)}}, tmp_db, engine)
    for file in ("EP2.mp4", "EP1.mp4", "预告.mp4"):
        watcher._deliver(str(tmp_path / "P" / file))
    assert calls == [("P", str(tmp_path / "P" / "EP1.mp4"), True)]
