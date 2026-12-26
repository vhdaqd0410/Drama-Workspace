"""逐轮分秒帧审核。全程只用虚构文案、临时项目和模拟读取器。"""
import pytest

from fm_review import extract_links

SHORT = "https://mdl.ink/DE_mO-1"
LONG = "https://app.mediatrack.cn/reviews/demo_42"


def test_parse_mixed_share_copy_and_select_only_review_links():
    text = (r"制作部审核【https\:\/\/mdl.ink\/DE_mO-1】方式二："
            + LONG + "/?a=4&b=3#jump），其他 https://example.com/p " + SHORT)
    assert extract_links(text) == [SHORT, LONG + "/?a=4&b=3#jump"]
    assert extract_links("链接 HTTPS://MDL.INK:443/DE_mO-1/。") == [SHORT]
    assert extract_links("分秒帧 " + SHORT + "，" + LONG + "。") == [SHORT, LONG]
    with pytest.raises(ValueError):
        extract_links("多" * 16385)


@pytest.mark.parametrize("bad", [
    "https://app.mediatrack.cn/projects/p", "https://app.mediatrack.cn/",
    SHORT + "/../s", SHORT + "/x", SHORT + "@elsewhere",
    "http://mdl.ink/m", "https://a@mdl.ink/m", "https://mdl.ink:88/m",
    "https://mdl.ink.invalid/m", "https://elsewhere/?to=" + SHORT,
    "javascript:alert(1)", "https://app.mediatrack.cn/REVIEWS/abc", "",
])
def test_untrusted_and_project_links_never_navigate(bad):
    assert extract_links(bad) == []


def video(name, state="pending", path=""):
    return {"name": name, "state": state, "path": path}


def test_pending_count_sorted_by_episode_scope_and_latest_plan():
    from fm_review import summarize, snapshot
    project = {"episode_plan": '{"5":"乙","9":"甲","2":"甲"}',
               "total_episodes": 85, "leader_partial_episodes": 40}
    snap = snapshot([video("EP09.mp4"), video("05.mov"), video("第２集-修改.mp4"),
                     video("第1集.mp4", "done"), video("03.mp4", "none"),
                     video("S01E09.mkv"), video("EP11.mp4"), video("EP44.mp4")])
    result = summarize(project, snap, [2, 9, 11, 55])
    assert result["groups"] == [
        {"editor": "甲", "episodes": [2, 9]},
        {"editor": "乙", "episodes": [5]},
        {"editor": "", "episodes": [11]}]
    assert result["missing"] == [5]
    assert result["received"] == [2, 9, 11]
    assert result["outside"] == [44]
    assert result["unassigned"] == [11]
    assert result["done"] == [1]
    assert not result["ready"]
    project["episode_plan"] = {"11": "新剪辑"}
    assert summarize(project, snap, [])["groups"][-1]["editor"] == "新剪辑"


@pytest.mark.parametrize("invalid", ["正片.mp4", "01-03.mp4", "EP01~03.mov", "第2集+第3集.mp4",
                                    "07、08.mp4", "版本_11.mp4", "12月15日.mp4", "0.mp4", "13-14集.mp4"])
def test_unresolved_and_unknown_never_count_as_complete(invalid):
    from fm_review import snapshot, summarize
    for record in (video(invalid), video("01.mp4", "unknown"), video("01.mp4", "unexpected")):
        data = summarize({}, snapshot([video("02.mp4"), record]), [2])
        assert not data["ready"] and data["uncertain"]
    assert not summarize({}, snapshot([video("01.mp4", "done")]), [])["ready"]
    assert summarize({}, snapshot([video("02.mp4")]), [2])["ready"]
    with pytest.raises(ValueError):
        snapshot([])


@pytest.fixture
def output(engine, tmp_path, monkeypatch):
    import deliver
    from datetime import datetime

    class Clock(datetime):
        day_of_month = 26

        @classmethod
        def now(cls):
            return cls(2026, 12, cls.day_of_month)

    monkeypatch.setattr(deliver, "datetime", Clock)
    root = tmp_path / "group" / "demo" / "01上映单集版"
    root.mkdir(parents=True)
    engine.db.upsert_project("demo", "", str(root.parent), department="一部")
    engine.db.set_episode_plan("demo", {"1": "林", "2": "乔", "3": "林", "9": "林"})
    engine.db.update_project_status("demo", total_episodes=10, custom_status="剪辑中")
    return root


def status(engine, phase):
    ok, message = engine.set_custom_status("demo", phase)
    assert ok and "失败" not in message, message
    return engine.reviews.view("demo")


def start_round(engine):
    data = status(engine, "审核中")
    engine.reviews.save_link("demo", data["token"], "制作部审核：" + SHORT + "。")
    return status(engine, "修改中")


def test_each_review_round_owns_its_link_and_folder(engine, output):
    from fm_rounds import ReviewRounds
    first = start_round(engine)
    assert first["number"] == 1 and first["link"] == SHORT and first["folder"] == "1226修改"
    original = output / first["folder"] / "EP01.mp4"
    original.write_bytes(b"keep")
    assert status(engine, "修改中")["token"] == first["token"]
    assert len(list(output.iterdir())) == 1
    second = status(engine, "审核中")
    assert second["number"] == 2 and not second["link"] and not second["folder"]
    assert status(engine, "审核中")["number"] == 2
    with pytest.raises(ValueError):
        engine.reviews.save_link("demo", first["token"], SHORT)
    with pytest.raises(ValueError):
        engine.reviews.save_link("demo", second["token"], SHORT + " " + LONG)
    engine.reviews.save_link("demo", second["token"], LONG)
    revising = status(engine, "修改中")
    assert revising["folder"] == "1226二次修改" and revising["link"] == LONG
    assert ReviewRounds(engine).view("demo")["token"] == revising["token"]
    assert original.read_bytes() == b"keep"
    assert status(engine, "审核中")["number"] == 3
    assert status(engine, "修改中")["folder"] == "1226三次修改"
    import deliver
    deliver.datetime.day_of_month = 27
    assert start_round(engine)["folder"] == "1227修改"
    assert len(list(output.iterdir())) == 4


def test_legacy_revising_bind_explicit_folder_only(engine, output):
    for folder in ("1225修改", "1226修改", "1226二次修改"):
        (output / folder).mkdir()
    engine.db.update_project_status("demo", custom_status="修改中")
    service = engine.reviews
    before = service.view("demo")
    assert not before["folder"]
    row = service.save_link("demo", before["token"], SHORT)
    assert not row["folder"]
    for name in ("../1226修改", "1224修改", str(output), ""):
        with pytest.raises(ValueError):
            service.bind("demo", row["token"], name)
    new = service.bind("demo", row["token"], "1226二次修改")
    assert new["folder"] == "1226二次修改"
    assert new["token"] != row["token"]
    assert not status(engine, "剪辑中")


def test_skip_excluded_does_not_touch_review_storage(engine, output):
    engine.db.upsert_project("demo", "", str(output.parent), department="剪辑二部")
    assert not status(engine, "审核中")
    assert not status(engine, "修改中")
    assert (output / "1226修改").is_dir()
    assert not engine.reviews.path.exists()


def put(folder, filename, *, age=300, size=2):
    import os
    import time
    path = folder / filename
    path.write_bytes(b"x" * size)
    ts = time.time() - age
    os.utime(path, (ts, ts))
    return path


def test_folder_scan_only_counts_unique_stable_videos(output):
    from fm_files import check_files
    folder = output / "1226修改"
    folder.mkdir()
    put(output, "EP02.mp4")
    put(folder, "01.mp4")
    put(folder, "ep02.mov", age=1)
    put(folder, "第3集.mp4", size=0)
    put(folder, "04.tmp.mp4")
    put(folder, "05.mp4.part")
    put(folder, ".EP06.mp4")
    put(folder, "07.mp4")
    put(folder, "EP07.mkv")
    put(folder, "08-09.mp4")
    put(folder, "09.srt")
    put(folder, "23.mp4")
    (folder / "10.mp4").mkdir()
    result = check_files(folder, output.parent, list(range(1, 11)), 30)
    assert result["received"] == [1]
    assert result["writing"] == [2, 3]
    assert result["duplicates"] == [7]
    assert result["extra"] == [23]
    assert result["unrecognized"] == ["08-09.mp4"]
    with pytest.raises(ValueError):
        check_files(folder, folder / "10.mp4", [1], 30)
    with pytest.raises(OSError):
        check_files(output / "1225修改", output.parent, [1], 30)


def test_windows_file_with_active_writer_even_with_old_time(output):
    import os
    if os.name != "nt":
        pytest.skip("Windows 文件共享")
    from fm_files import check_files
    folder = output / "1226修改"
    folder.mkdir()
    path = put(folder, "01.mp4")
    with path.open("ab"):
        assert check_files(folder, output.parent, [1], 30)["writing"] == [1]
    assert check_files(folder, output.parent, [1], 30)["received"] == [1]


@pytest.fixture
def monitor(engine, output, tmp_path, monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(engine, "_notify_event_file", lambda: str(tmp_path / "events.json"))
    monkeypatch.setattr(engine, "notify_hook", Mock(), raising=False)
    service = engine.reviews
    start_round(engine)
    service.monitor.reader = lambda *a, **kw: [video("02.mp4"), video("01.mp4"), video("EP3.mov", "done")]
    return service.monitor


def read_now(monitor):
    row = monitor.rounds.view("demo")
    monitor.refresh("demo", row["token"]).join(5)
    row = monitor.rounds.view("demo")
    assert not row["busy"]
    return row


def test_read_check_missing_and_once_only_persisted_notification(monitor, engine, output):
    from fm_rounds import ReviewRounds
    folder = output / "1226修改"
    put(folder, "01.mp4")
    put(folder, "EP3.mp4")
    first = read_now(monitor)
    assert first["result"]["missing"] == [2] and not first["result"]["ready"]
    assert first["result"]["extra"] == [3]
    assert not engine.notify_hook.called
    monitor.rounds.set_auto("demo", first["token"], False)
    put(folder, "02.mov")
    monitor.poll()
    assert not engine.notify_hook.called
    second = monitor.check("demo", first["token"])
    assert second["result"]["ready"] and not second["auto"]
    engine.notify_hook.assert_called_once()
    title, info, name, path, actions = engine.notify_hook.call_args.args
    assert "收齐" in title and name == "demo" and path == str(folder)
    assert [a["kind"] for a in actions] == ["review_open", "review_upload"]
    assert SHORT not in str(engine.get_notify_events())
    monitor.rounds.set_auto("demo", first["token"], True)
    monitor.poll()
    read_now(monitor)
    restored = ReviewRounds(engine)
    restored.monitor.poll()
    engine.notify_hook.assert_called_once()
    assert restored.view("demo")["result"]["ready"]
    start_round(engine)
    assert read_now(monitor)["result"]["missing"] == [1, 2]
    assert engine.notify_hook.call_count == 1
    put(output / "1226二次修改", "01.mp4")
    put(output / "1226二次修改", "02.mp4")
    monitor.poll()
    assert engine.notify_hook.call_count == 2


def test_no_false_ready_after_read_errors_unknown_missing_folder_or_new_link(monitor, engine, output):
    folder = output / "1226修改"
    put(folder, "01.mp4")
    read_now(monitor)

    def fail(*args, **kwargs):
        raise ValueError("读取超时")

    monitor.reader = fail
    failed = read_now(monitor)
    assert "超时" in failed["error"] and not failed["result"]["ready"]
    put(folder, "02.mp4")
    monitor.poll()
    assert not engine.notify_hook.called
    monitor.reader = lambda *a, **kw: [video("01.mp4"), video("02.mp4", "unknown")]
    assert not read_now(monitor)["result"]["ready"]
    assert not engine.notify_hook.called
    monitor.reader = lambda *a, **kw: [video("01.mp4", "done")]
    assert read_now(monitor)["result"]["total"] == 0
    assert not engine.notify_hook.called
    folder.rename(output / "1226三次修改")
    monitor.reader = lambda *a, **kw: [video("01.mp4")]
    unavailable = read_now(monitor)
    assert unavailable["folder_error"] and not unavailable["result"]["ready"]
    assert not engine.notify_hook.called
    changed = monitor.rounds.save_link("demo", unavailable["token"], LONG)
    assert not changed["result"] and not changed["error"]


def test_ignore_late_results_after_status_changes(monitor, engine):
    from threading import Event
    waiting, release = Event(), Event()

    def slow(link, progress, cancelled):
        progress("读取目录  1 / 3")
        waiting.set()
        release.wait(5)
        return [video("01.mp4")]

    monitor.reader = slow
    token = monitor.rounds.view("demo")["token"]
    thread = monitor.refresh("demo", token)
    try:
        assert waiting.wait(3)
        pending = monitor.rounds.view("demo")
        assert pending["busy"] and "1 / 3" in pending["progress"]
        with pytest.raises(ValueError):
            monitor.refresh("demo", token)
        new = status(engine, "审核中")
    finally:
        release.set()
        thread.join(5)
    assert new["token"] == engine.reviews.view("demo")["token"]
    assert not engine.reviews.view("demo")["result"]
    assert not engine.notify_hook.called


@pytest.fixture
def client(engine, monkeypatch):
    import app
    monkeypatch.setattr(app, "sync_engine", engine)
    monkeypatch.setattr(app, "_API_SECRET", "unit")
    web = app.app.test_client()
    web.environ_base["HTTP_X_API_KEY"] = "unit"
    return web


PATH = "/api/project/demo/fm-review"


def test_review_endpoints_authenticated_and_stale_requests_rejected(client, engine, output, monkeypatch):
    from unittest.mock import Mock
    assert client.get(PATH, headers={"X-API-KEY": ""}).status_code == 401
    assert client.post("/api/fm-review/parse", json={"text": "文案" + LONG + "。" + SHORT}).json["links"] == [LONG, SHORT]
    sent = client.post("/api/project/demo/custom_status", json={"custom_status": "审核中"}).json
    assert sent["prompt_review"]
    view = client.get(PATH).json["review"]
    assert view["token"] and not view["link"]
    req = {"token": view["token"], "action": "link", "text": "制作部 " + SHORT}
    saved = client.post(PATH, json=req)
    assert saved.json["review"]["link"] == SHORT
    assert client.post(PATH, json=req).status_code == 409
    assert not client.post("/api/project/demo/custom_status", json={"custom_status": "审核中"}).json["prompt_review"]
    status(engine, "修改中")
    row = client.get(PATH).json["review"]
    token = row["token"]
    assert client.post(PATH, json={"token": token, "action": "folders"}).json["folders"] == ["1226修改"]
    assert client.post(PATH, json={"token": token, "action": "auto", "enabled": "no"}).status_code == 400
    assert client.post(PATH, json={"token": token, "action": "invalid"}).status_code == 400
    opened = Mock(return_value="已打开")
    monkeypatch.setattr(engine.reviews, "open_hook", opened)
    assert client.post(PATH, json={"token": token, "action": "upload", "folder": "../else"}).status_code == 400
    assert client.post(PATH, json={"token": token, "action": "upload"}).json["ok"]
    opened.assert_called_once_with("demo", str(output / "1226修改"), True)
    assert engine.db.get_project("demo")["custom_status"] == "修改中"
    status(engine, "审核中")
    assert client.post(PATH, json={"token": token, "action": "upload"}).status_code == 409
    opened.assert_called_once()


def test_compact_board_no_private_urls_or_files(client, engine, output, monkeypatch):
    from unittest.mock import Mock
    start_round(engine)
    a = {"name": "demo", "custom_status": "修改中", "department": "一部"}
    b = {"name": "prod", "custom_status": "剪辑中", "department": "AI漫剧二部"}
    c = {"name": "archive", "custom_status": "已完成"}
    monkeypatch.setattr(engine, "get_projects_enriched_cached", lambda **kw: dict(
        production=[a, b], group_all=[a], group_completed=[c]))
    monkeypatch.setattr(engine.db, "get_project", Mock(side_effect=AssertionError("禁止逐项目查询")))
    legacy = client.get("/api/projects").json
    compact = client.get("/api/projects?board=1").json
    assert "production" in legacy and "production" not in compact
    assert compact["sections"] == legacy["sections"]
    assert compact["reviews"]["demo"]["linked"]
    assert SHORT not in str(compact) and str(output) not in str(compact)
    assert compact["total"] == legacy["total"] == 4
    assert not engine.db.get_project.called


def test_preview_upload_reveals_only_selected_group_folder(client, engine, output, monkeypatch):
    from unittest.mock import Mock
    opened = Mock(return_value="已打开")
    monkeypatch.setattr(engine.reviews, "open_hook", opened)
    for folder in ("1226修改", "1226二次修改", "1226修改备份"):
        (output / folder).mkdir()
    for bad in ("../../other", "1226修改备份", str(output), "不存在"):
        assert client.post(PATH, json={"action": "preview_upload", "folder": bad}).status_code == 400
    assert client.post(PATH, json={"action": "preview_upload", "folder": "1226二次修改"}).json["ok"]
    opened.assert_called_once_with("demo", str(output / "1226二次修改"), True)
    assert not engine.reviews.path.exists()


@pytest.mark.parametrize("bad", [
    {"history": None}, {"snapshot": {"pending": [1, "X"]}},
    {"link": "https://example.org/unsafe"}, {"number": -1}, {"folder": []},
    {"token": None}, {"auto": "false"}, {"read_at": {}},
])
def test_bad_storage_preserved_and_never_breaks_board_or_original_folders(engine, output, bad):
    import json
    from fm_rounds import ReviewRounds
    status(engine, "审核中")
    path = engine.reviews.path
    doc = json.loads(path.read_text("utf8"))
    doc["projects"]["demo"].update(bad)
    path.write_text(json.dumps(doc), "utf8")
    original = path.read_bytes()
    engine.reviews = ReviewRounds(engine)
    assert engine.reviews.damaged
    assert engine.reviews.cards()["demo"]["error"]
    (output / "1226修改").mkdir()
    ok, note = engine.set_custom_status("demo", "修改中")
    assert ok and "记录" in note and "1226二次修改" in note
    assert (output / "1226二次修改").is_dir()
    assert engine.db.get_project("demo")["custom_status"] == "修改中"
    assert path.read_bytes() == original
    assert engine.set_custom_status("demo", "修改中")[0]
    assert len(list(output.iterdir())) == 2


def test_failed_disk_write_does_not_lose_existing_review_or_create_folder_twice(engine, output, monkeypatch):
    from unittest.mock import Mock
    row = status(engine, "审核中")
    engine.reviews.save_link("demo", row["token"], SHORT)
    previous = engine.reviews.path.read_bytes()
    monkeypatch.setattr(engine.reviews, "_save", Mock(side_effect=PermissionError()))
    ok, note = engine.set_custom_status("demo", "修改中")
    assert ok and "失败" in note and "1226修改" in note
    assert (output / "1226修改").is_dir()
    assert engine.reviews.path.read_bytes() == previous
    assert not engine.reviews.view("demo")["folder"]
    assert not engine.reviews.view("demo")["link"]


def test_offline_directory_does_not_lose_this_round_link_and_can_retry(engine, output, monkeypatch):
    from unittest.mock import Mock
    row = status(engine, "审核中")
    engine.reviews.save_link("demo", row["token"], LONG)
    with monkeypatch.context() as m:
        m.setattr(engine, "create_today_revision_folder", Mock(side_effect=OSError()))
        ok, note = engine.set_custom_status("demo", "修改中")
        assert ok and "失败" in note
    row = engine.reviews.view("demo")
    assert row["link"] == LONG and row["number"] == 1 and not row["folder"]
    assert engine.reviews.create_folder("demo", row["token"])["folder"] == "1226修改"


def test_filter_older_round_folders_from_choices(engine, output):
    start_round(engine)
    second = start_round(engine)
    (output / "1226三次修改").mkdir()
    assert engine.reviews.folders("demo", second["token"]) == ["1226三次修改", "1226二次修改"]
    with pytest.raises(ValueError):
        engine.reviews.bind("demo", second["token"], "1226修改")


def test_stale_dashboard_cannot_create_new_round_or_overwrite_fresh_status(client, engine, output):
    req = {"custom_status": "审核中", "expected_status": "剪辑中"}
    assert client.post("/api/project/demo/custom_status", json=req).json["ok"]
    status(engine, "修改中")
    saved = engine.reviews.path.read_bytes()
    stale = client.post("/api/project/demo/custom_status", json=req)
    assert stale.status_code == 409
    assert engine.db.get_project("demo")["custom_status"] == "修改中"
    assert engine.reviews.path.read_bytes() == saved
    changed = client.post("/api/project/demo/custom_status", json={
        "custom_status":"审核中", "expected_status":"修改中"})
    assert changed.json["prompt_review"]
    assert engine.reviews.view("demo")["number"] == 2


@pytest.fixture
def uploads(engine, tmp_path, monkeypatch):
    from flask import Flask
    import enhanced_routes
    # 每个测试拥有独立上传地址文件，禁止写入工作台已有的配置。
    fake = tmp_path / "fake"
    (fake / "data").mkdir(parents=True)
    monkeypatch.setattr(enhanced_routes, "__file__", str(fake / "backend" / "enhanced_routes.py"))
    app = Flask("upload-test")
    enhanced_routes._register_enhanced_routes(app, engine.db, sync_engine=engine)
    return app.test_client(), fake / "data" / "fenmiaozhen_links.json"


def test_review_text_must_not_overwrite_project_upload_link(uploads):
    client, path = uploads
    target="/api/fenmiaozhen/link/demo"
    link="https://app.mediatrack.cn/projects/demo/folder"
    assert client.post(target, json={"url":link}).json["ok"]
    old = path.read_bytes()
    for bad in (SHORT, LONG, LONG + "?a=1", "项目 " + LONG, "https://app.mediatrack.cn.invalid",
                "https://user@app.mediatrack.cn/", "https://elsewhere/?to=mediatrack.cn"):
        assert client.post(target,json={"url":bad}).status_code == 400
        assert path.read_bytes() == old
    assert client.get(target).json["url"] == link


def test_invalid_upload_storage_must_not_be_replaced(uploads):
    client, path = uploads
    for data in (b"{", b"null", b"[]", b'{"a":[]}'):
        path.write_bytes(data)
        target = "/api/fenmiaozhen/link/demo"
        assert client.post(target, json={"url":"https://app.mediatrack.cn/projects/demo"}).status_code == 409
        assert client.delete(target).status_code == 409
        assert path.read_bytes()==data


def test_original_fm_board_reads_current_plan_and_excludes_repair(uploads, engine, output):
    client, _ = uploads
    engine.db.upsert_project("demo", "", str(output.parent), source_root=str(output.parent), department="一部")
    row = start_round(engine)
    active = client.get("/api/fenmiaozhen/board").json["active"]
    assert len(active) == 1 and active[0]["review_round"] == row["number"]
    assert SHORT not in str(active)
    engine.db.update_project_status("demo", sync_progress="质检未通过，自动流转到修改中")
    assert not client.get("/api/fenmiaozhen/board").json["active"]


def test_mixed_links_without_separators():
    assert extract_links("请看" + SHORT + "查收视频") == [SHORT]
    assert extract_links("链接" + SHORT + "或" + LONG + "查看") == [SHORT, LONG]
    assert extract_links("分享 [" + SHORT + "](" + SHORT + ")") == [SHORT]
    assert extract_links("请打开 " + LONG + "\u200b 完成审核") == [LONG]


def test_unscoped_counts_are_by_episode_not_file(engine, output, monkeypatch):
    names = ["EP1.mp4", "EP1-dup.mov", "02.mp4", "片头.mp4", "EP0.mp4"]
    monkeypatch.setattr(engine, "_find_output_dirs", lambda *a: [str(output)])
    for name in names:
        put(output, name)
    data = engine.get_episode_status("demo")
    assert data["total"] == 10 and data["current_count"] == 2
    assert data["present"] == [1, 2]
    assert data["missing"] == list(range(3, 11))


def test_episode_status_only_visits_directory_once_and_fails_closed(engine, output, monkeypatch):
    import os
    seen = []
    orig_scan = os.scandir
    def list_files(path):
        if str(path) == str(output):
            seen.append(path)
        return orig_scan(path)
    monkeypatch.setattr(engine, "_find_output_dirs", lambda *a: [str(output)])
    put(output, "01.mp4")
    put(output, "02.mp4", age=1)
    with monkeypatch.context() as scoped:
        scoped.setattr(os, "scandir", list_files)
        data = engine.get_episode_status("demo", force=True)
        assert len(seen) == 1
        assert data["present"] == [1] and data["pending_count"] == 1
        def offline(path):
            if str(path) == str(output):
                raise PermissionError("offline")
            return orig_scan(path)
        scoped.setattr(os, "scandir", offline)
        failed = engine.get_episode_status("demo", force=True)
        assert not failed["ok"] and "missing" not in failed


def test_ongoing_folder_check_keeps_read_busy_and_preserves_round_number(monitor, output, engine, monkeypatch):
    import threading
    import fm_monitor
    from fm_files import check_files
    start, proceed = threading.Event(), threading.Event()
    def slow(*args):
        start.set()
        assert proceed.wait(5)
        return check_files(*args)
    folder = output / "1226修改"
    for n in (1, 2):
        put(folder, f"{n}.mp4")
    monkeypatch.setattr(fm_monitor, "check_files", slow)
    token = monitor.rounds.view("demo")["token"]
    thread = monitor.refresh("demo", token)
    try:
        assert start.wait(3)
        d = monitor.rounds.view("demo")
        assert d["busy"] and not d["result"]["ready"]
    finally:
        proceed.set()
        thread.join(5)
    assert monitor.rounds.view("demo")["result"]["ready"]
    ev = next(e for e in engine.get_notify_events() if e["kind"] == "fm_review")
    assert ev["round"] == 1


def test_only_current_review_dialog_can_advance_after_rebinding(client, engine, output):
    service = engine.reviews
    first = start_round(engine)
    new = service.save_link("demo", first["token"], LONG)
    url = "/api/project/demo/custom_status"
    req = {"expected_status":"修改中", "expected_review":first["token"], "custom_status":"审核中"}
    stale = client.post(url, json=req)
    assert stale.status_code == 409
    assert service.view("demo")["token"] == new["token"]
    approved = client.post(url, json=dict(req, expected_review=new["token"]))
    assert approved.json["ok"] and approved.json["prompt_review"]
    assert service.view("demo")["number"] == 2


def test_bad_transition_request_does_not_clear_project_status(client, output, engine):
    for payload in ({}, [], ["修改中"], {"custom_status":None}, {"custom_status":[]}, {"custom_status":"待交付","delivery_template":{}}):
        r = client.post("/api/project/demo/custom_status", json=payload)
        assert r.status_code == 400
        assert engine.db.get_project("demo")["custom_status"] == "剪辑中"


def test_numbered_title_or_trailer_must_not_fill_a_gap(engine, output, monkeypatch):
    from episode_number import review_episode
    monkeypatch.setattr(engine, "_find_output_dirs", lambda *a: [str(output)])
    for name in ("01-片头.mp4", "片尾_02.mp4", "EP03_预告.mp4", "第04集-花絮.mp4"):
        put(output, name)
        assert review_episode(name) is None
    put(output, "05.mp4")
    d = engine.get_episode_status("demo")
    assert d["present"] == [5] and d["missing"][:4] == [1, 2, 3, 4]
    assert len(d["unnamed"]) == 4


def test_background_updates_return_only_card_summary(client, monitor):
    read_now(monitor)
    summary = client.get(PATH + "?summary=1")
    assert summary.status_code == 200
    assert set(summary.json) == {"ok", "card"}
    assert summary.json["card"] == monitor.rounds.cards()["demo"]
    assert summary.json["card"]["status"] == "修改中"
    for value in ("token", "link", "groups", "folder", "progress"):
        assert value not in summary.json["card"]
    assert SHORT not in summary.get_data(as_text=True)


def test_busy_auto_check_does_not_return_a_stale_missing_list(client, monitor, output, monkeypatch):
    import threading
    import fm_monitor
    from fm_files import check_files
    row = read_now(monitor)
    assert row["result"]["missing"] == [1, 2]
    running, release = threading.Event(), threading.Event()
    def delayed(*args):
        running.set()
        assert release.wait(4)
        return check_files(*args)
    monkeypatch.setattr(fm_monitor, "check_files", delayed)
    put(output / "1226修改", "01.mp4")
    thread = threading.Thread(target=monitor.poll)
    thread.start()
    try:
        assert running.wait(3)
        result = client.post(PATH, json={"action":"check","token":row["token"]})
        assert result.status_code == 409
        assert "review" not in result.json and "检查" in result.json["message"]
    finally:
        release.set()
        thread.join(6)
    assert monitor.rounds.view("demo")["result"]["missing"] == [2]
