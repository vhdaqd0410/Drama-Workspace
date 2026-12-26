"""部门交付目录全流程。所有路径、项目、设置均使用独立测试副本。"""
from pathlib import Path

import pytest
from flask import Flask
import yaml


@pytest.fixture
def job(engine, tmp_path):
    group, prod = tmp_path / "team" / "demo", tmp_path / "prod" / "demo"
    group.mkdir(parents=True)
    prod.mkdir(parents=True)
    engine.db.upsert_project("demo", str(prod), str(group), department="示例二部海外")
    engine.db.update_project_status("demo", custom_status="审核中")
    engine.config["delivery_templates"] = [
        dict(departments=[], folder_name="通用成品", versions=["成片", "4.字幕文件"]),
        dict(departments=["二部"], folder_name="二部输出", versions=[
            "01上映单集版-有码版本", {"name": "02无码版", "enabled": False},
            "06.字幕文件", "07.工程截图",
        ]),
    ]
    return group, prod


def test_status_creates_only_enabled_version_directories_without_local_source(engine, job):
    group, prod = job
    ok, msg = engine.set_custom_status("demo", "待交付")
    root = group / "二部输出"
    assert ok and root.is_dir(), msg
    assert {p.name for p in root.iterdir()} == {"01上映单集版-有码版本", "06.字幕文件", "07.工程截图"}
    assert all(p.is_dir() for p in root.rglob("*"))
    assert not list(prod.iterdir())
    assert engine.db.get_project("demo")["custom_status"] == "待交付"
    assert engine.get_delivery_folder_name("demo") == "二部输出"
    assert {r["name"] for r in engine.list_files_by_mode("demo", "delivery")["delivery_check"]["folders"]} == {
        "01上映单集版-有码版本", "06.字幕文件", "07.工程截图"}


@pytest.mark.parametrize("case", ["offline", "conflict", "invalid", "lost_choice"])
def test_failed_directory_creation_does_not_advance_or_overwrite(engine, job, case):
    group, prod = job
    marker = prod / "保留.txt"
    marker.write_bytes(b"keep")
    choice = None
    if case == "offline":
        group.rmdir()
    elif case == "conflict":
        (group / "二部输出").mkdir()
        (group / "二部输出" / "07.工程截图").write_bytes(b"keep")
    elif case == "invalid":
        engine.config["delivery_templates"][1]["versions"].append("../outside")
    else:
        choice = "tree:removed"
    ok, msg = engine.set_custom_status("demo", "待交付", choice)
    assert not ok and msg
    assert engine.db.get_project("demo")["custom_status"] == "审核中"
    assert marker.read_bytes() == b"keep"
    if case == "offline":
        assert not group.exists()
    elif case == "conflict":
        assert (group / "二部输出" / "07.工程截图").read_bytes() == b"keep"
        assert not (group / "二部输出" / "01上映单集版-有码版本").exists()
    else:
        assert not list(group.iterdir()) and not (group.parent / "outside").exists()


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("department, root, count, subtitle", [
    ("示例一部", "000交付", 6, "4.字幕文件"),
    ("示例二部海外", "000交付-二部", 7, "06.字幕文件"),
])
def test_existing_desktop_defaults_work_without_copy_or_source(engine, job, tmp_path, manual,
                                                              department, root, count, subtitle):
    group, prod = job
    desktop = tmp_path / "Desktop"
    engine.db.upsert_project("demo", str(prod), str(group), department=department)
    engine.config["delivery_templates"] = [
        dict(departments=["二部"], source=str(desktop / "000交付-二部")),
        dict(departments=[], source=str(desktop / "000交付")),
    ]
    if manual:
        (desktop / root / "00成片" / ".temp").mkdir(parents=True)
        (desktop / root / "00成片" / ".temp" / "遗留视频.mp4").write_bytes(b"private")
        (desktop / root / "SRT").mkdir()
    ok, msg = engine.set_custom_status("demo", "待交付", str(desktop / root) if manual else None)
    assert ok, msg
    target = group / root
    assert len(list(target.iterdir())) == count and (target / subtitle).is_dir()
    assert all(p.is_dir() and not list(p.iterdir()) for p in target.iterdir())
    assert not (target / "SRT").exists()
    assert desktop.exists() == manual


@pytest.fixture
def config_client(tmp_path, engine, job, monkeypatch):
    import enhanced_routes
    import sync_engine
    config_path = tmp_path / "config.yaml"
    cfg = dict(engine.config, marker={"nested": ["keep"]}, delivery_templates=[
        dict(departments=["二部"], source=str(tmp_path / "Desktop" / "000交付-二部")),
        dict(departments=[], source=str(tmp_path / "Desktop" / "000交付")),
    ])
    config_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), "utf-8")
    monkeypatch.setattr(enhanced_routes, "_CONFIG_YAML", str(config_path))
    monkeypatch.setattr(sync_engine, "__file__", str(tmp_path / "sync_engine.py"))
    engine.reload_config()
    app = Flask(__name__)
    enhanced_routes._register_enhanced_routes(app, engine.db, sync_engine=engine)
    return app.test_client(), config_path


def test_settings_roundtrip_and_new_template_pick_without_copy(engine, job, config_client):
    client, path = config_client
    before = path.read_bytes()
    settings = client.get("/api/config").get_json()["config"]
    specific, general = settings["delivery_templates"]
    assert len(specific["versions"]) == 7 and len(general["versions"]) == 6
    assert specific["exists"] and general["exists"] and not settings["delivery_template_prompt"]
    picker = "/api/project/demo/delivery_templates"
    recommendation = client.get(picker).get_json()
    assert recommendation["auto_choice"].startswith("tree:")
    assert path.read_bytes() == before
    original = yaml.safe_load(before)
    specific["folder_name"] = "二部新版"
    specific["versions"][1]["enabled"] = False
    specific["versions"].append(dict(name="08.交审预览", enabled=True))
    response = client.post("/api/config", json={
        "delivery_templates": [specific, general], "delivery_template_prompt": True,
    })
    assert response.status_code == 200 and response.get_json()["ok"]
    saved = yaml.safe_load(path.read_bytes())
    assert {k: v for k, v in saved.items() if not k.startswith("delivery_template")} == {
        k: v for k, v in original.items() if not k.startswith("delivery_template")}
    assert not saved["delivery_templates"][0].get("source")
    fresh = client.get("/api/config").get_json()["config"]
    assert fresh["delivery_template_prompt"]
    assert fresh["delivery_templates"][0]["versions"] == specific["versions"]
    choices = client.get(picker).get_json()
    assert not choices["auto_choice"]
    second = next(item for item in choices["items"] if item["is_default"])
    assert second["folder_name"] == "二部新版" and "02上映单集版-无码版本" not in second["versions"]
    assert not engine.set_custom_status("demo", "待交付", recommendation["auto_choice"])[0]
    assert engine.set_custom_status("demo", "待交付", second["choice"])[0]
    dest = job[0] / "二部新版"
    assert (dest / "08.交审预览").is_dir() and not (dest / "02上映单集版-无码版本").exists()
    qa = client.get("/api/qa/project_dir?name=demo").get_json()
    assert Path(qa["project_path"]) == dest


@pytest.mark.parametrize("versions", [
    [], ["SRT", "4.字幕文件"], ["ABC", "abc"], ["../外部"], [r"子级\其他"], ["CON.txt"],
    ["字幕."], ["空 "], ["01/字幕"], [".hidden"], [dict(name="成片", enabled=False)],
    [dict(name="成片", enabled="false")],
])
def test_invalid_layout_never_rewrites_configuration(config_client, versions):
    client, path = config_client
    before = path.read_bytes()
    response = client.post("/api/config", json={"delivery_templates": [
        dict(departments=[], folder_name="000交付", versions=versions)]})
    assert response.status_code == 400 and not response.get_json()["ok"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("name", ["SRT", "4.字幕文件", "06.字幕文件"])
def test_repeated_status_fills_only_missing_directories(engine, job, name):
    group, _ = job
    root = group / "二部输出"
    (root / name).mkdir(parents=True)
    (root / name / "01.srt").write_bytes(b"real")
    (root / "保留.txt").write_bytes(b"do not overwrite")
    for _ in range(2):
        assert engine.set_custom_status("demo", "待交付")[0]
    assert {p.name for p in root.iterdir()} == {"01上映单集版-有码版本", name, "07.工程截图", "保留.txt"}
    assert (root / name / "01.srt").read_bytes() == b"real"
    assert (root / "保留.txt").read_bytes() == b"do not overwrite"


def test_template_rename_leaves_existing_project_and_files_in_place(engine, job):
    group, prod = job
    original = group / "000交付"
    (original / "00成片").mkdir(parents=True)
    (original / "00成片" / "01.mp4").write_bytes(b"movie")
    assert engine.set_custom_status("demo", "待交付")[0]
    assert engine.get_delivery_folder_name("demo") == "000交付"
    assert list(group.iterdir()) == [original]
    assert list(original.iterdir()) == [original / "00成片"]
    assert (original / "00成片" / "01.mp4").read_bytes() == b"movie"


@pytest.mark.parametrize("missing", ["", "字幕", "视频", "截图"])
def test_enabled_versions_govern_preview_stats_and_verified_return(engine, job, monkeypatch, missing):
    import deliver
    from unittest.mock import Mock
    import qa_toolkits
    group, prod = job
    engine.db.set_episodes("demo", 2, 0)
    engine.config["delivery_templates"][1]["versions"] = [
        "00成片", "4.字幕文件", {"name": "5.工程截图", "enabled": missing == "截图"},
    ]
    root = group / "二部输出"
    assert engine.set_custom_status("demo", "待交付")[0]
    # 后来改模板不影响已进待交付的项目。真实字幕可能在另一个同义目录下。
    engine.config["delivery_templates"][1]["versions"] = ["视频新版", "5.工程截图"]
    (root / "4.字幕文件").rename(root / "SRT")
    if missing == "截图":
        (root / "5.工程截图").rmdir()
    for item, folder, ext in [("视频", "00成片", "mp4"), ("字幕", "SRT", "srt")]:
        if item == missing:
            (root / folder).rmdir()
            continue
        for number in [1, 2]:
            (root / folder / f"{number}.{ext}").write_bytes(b"example")
    check = engine.list_files_by_mode("demo", "delivery")["delivery_check"]
    assert check["all_ok"] == (not missing), check
    assert len(check["folders"]) == (3 if missing == "截图" else 2)
    assert check["screenshot_expected"] == (5 if missing == "截图" else 0)
    assert sum(not item["ok"] for item in check["folders"]) == int(bool(missing))
    stats = engine.get_delivery_stats("demo")
    assert len(stats["items"]) == len(check["folders"])
    assert (stats["overall_pct"] == 100) == (not missing)
    assert not any(key.startswith("delivery-layout/") for key in engine.db.get_all_settings())
    if not missing:
        assert qa_toolkits.auto_detect_folders(str(root), preview=False)["srt_folder"] == "SRT"
    # 即使从其他入口直接发起回传，缺版本时也不能带着整个项目归档。
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda thread: thread.run())
    archive = Mock(return_value=(True, "ok"))
    monkeypatch.setattr(engine, "_move_to_completed", archive)
    monkeypatch.setattr(engine, "_sse_publish", Mock())
    result = engine.deliver_delivery_folders_batch("demo", [root.name], expected_source=str(root))
    assert result[0]["ok"], result
    task = engine._deliver_tasks["demo"]
    assert task["status"] == "done", task
    assert bool(task.get("partial")) == bool(missing)
    assert archive.called == (not missing)
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*")) == sorted(
        str(p.relative_to(prod / root.name)) for p in (prod / root.name).rglob("*")
    )


def test_no_auto_archive_when_only_one_selected_version_returned(engine, job, monkeypatch):
    import deliver
    from unittest.mock import Mock
    group, _ = job
    engine.db.set_episodes("demo", 1, 0)
    engine.config["delivery_templates"][1]["versions"] = ["00成片", "备用版本"]
    assert engine.set_custom_status("demo", "待交付")[0]
    root = group / "二部输出"
    for version in root.iterdir():
        (version / "1.mp4").write_bytes(b"example")
    monkeypatch.setattr(deliver.threading.Thread, "start", lambda thread: thread.run())
    archive = Mock(return_value=(True, "ok"))
    monkeypatch.setattr(engine, "_move_to_completed", archive)
    monkeypatch.setattr(engine, "_sse_publish", Mock())
    result = engine.deliver_delivery_folders_batch("demo", ["00成片"])
    assert result[0]["ok"]
    assert engine._deliver_tasks["demo"].get("partial")
    archive.assert_not_called()


@pytest.mark.parametrize("departments", [[], [[], []], [["二部"], ["二部", "三部"]]])
def test_missing_or_conflicting_department_templates_do_not_overwrite(config_client, departments):
    client, path = config_client
    before = path.read_bytes()
    templates = [dict(departments=d, folder_name="交付", versions=["成片"]) for d in departments]
    response = client.post("/api/config", json={"delivery_templates": templates})
    assert response.status_code == 400 and not response.get_json()["ok"]
    assert before == path.read_bytes()


def test_template_only_desktop_global_can_be_selected(engine, job, config_client, tmp_path):
    client, path = config_client
    config = yaml.safe_load(path.read_bytes())
    config.pop("delivery_templates")
    config["delivery_folder"] = str(tmp_path / "Desktop" / "000交付")
    path.write_text(yaml.safe_dump(config, allow_unicode=True), "utf8")
    engine.reload_config()
    opts = client.get("/api/project/demo/delivery_templates").get_json()
    assert opts["auto_choice"].startswith("tree:")
    assert engine.set_custom_status("demo", "待交付", opts["auto_choice"])[0]
    assert len(list((job[0] / "000交付").iterdir())) == 6
    assert client.get("/api/config").get_json()["config"]["delivery_templates"][0]["versions"]
    assert not (tmp_path / "Desktop").exists()


def test_qa_selection_matches_custom_versions_without_mixing_same_named_directories(engine, job, config_client, monkeypatch, tmp_path):
    import detection
    monkeypatch.setattr(detection, "get_video_info", lambda path: None)
    client, path = config_client
    root = job[0] / "新交片"
    versions = ["00成片", "无字幕", "推广版", "预告版", "4.字幕文件"]
    engine.db.record_delivery_layout(engine.db.get_project("demo"), root.name, versions)
    for v in versions[:3]:
        (root / v).mkdir(parents=True)
        (root / v / "01.mp4").write_bytes(b"example")
    def scan(folder):
        return client.post("/api/qa/scan_dir", json={"project_path": str(folder),
                            "project_name": "demo"}).get_json()["layout"]
    result = scan(root)
    assert result["file_counts"] == {"00成片": 1, "无字幕": 1, "推广版": 1, "预告版": 0}
    assert result["version_rules_default"]["推广版"] == "none"
    assert not result["consistent"] and result["srt_folder"] == "4.字幕文件"
    alternate = tmp_path / "独立目录" / root.name
    (alternate / "00成片").mkdir(parents=True)
    (alternate / "00成片" / "01.mp4").write_bytes(b"example")
    assert scan(alternate)["file_counts"] == {"00成片": 1}
