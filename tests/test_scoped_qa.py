"""质检按项目实际范围执行。仅用临时文件和临时库，拦截解码及外部窗口。"""
import json
from pathlib import Path

import pytest

import detection
import qa_engine
import qa_toolkits


NAME = "质检范围测试"


def _put(base, folder, *names):
    directory = base / folder
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"video")


@pytest.fixture
def qa(tmp_db, tmp_path, monkeypatch):
    tmp_db.upsert_project(NAME, "", str(tmp_path))
    tmp_db.update_project_status(NAME, total_episodes=80, custom_status="质检中")
    tmp_db.set_leader_scope(NAME, 0, 2)
    monkeypatch.setattr(qa_engine, "db", tmp_db)
    monkeypatch.setattr(qa_engine.tempfile, "gettempdir", lambda: str(tmp_path))
    engine = qa_engine.QAEngine()
    engine.calls, engine.probes, engine.events = [], [], []
    engine.event_sink = engine.events.append

    def probe(path):
        engine.probes.append(Path(path).name)
        return dict(width=1920, height=1080, fps=25, duration=12)

    def decode(base, video, info, token):
        engine.calls.append((video, info.get("version_files")))
        return dict(video=Path(video).stem, status="pass", issues=[], details="")

    monkeypatch.setattr(detection, "get_video_info", probe)
    monkeypatch.setattr(detection, "_isolated_video", decode)
    return engine


def _run(qa, root, **kwargs):
    assert qa.run(str(root), NAME, workers=1, **kwargs)
    thread = qa._threads.get(NAME)
    if thread:
        thread.join(timeout=10)
        assert not thread.is_alive()
    status = qa.get_status(NAME)
    assert status["status"] == "done", status
    return status


def test_batch_nested_versions_use_same_episode_and_skip_tail(tmp_path, tmp_db, qa):
    base = tmp_path / "000交付"
    _put(base, "01成片", "EP01.mp4", "EP02.MP4", "EP03.mp4", "预告.mp4")
    _put(base, "02无字幕版", "第2集.mov", "第1集.mp4")
    _put(base, "03字幕文件", "S01E01.srt", "S01E02.srt", "S01E77.srt")
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=2)
    assert layout["consistent"] and layout["episode_limit"] == 2
    assert list(layout["file_counts"].values()) == [2, 2]
    assert layout["srt_count"] == 2 and qa.probes == ["EP01.mp4"]

    status = _run(qa, tmp_path, opts={"episode_limit": 0})
    assert status["episode_limit"] == status["passed"] == status["total"] == status["done"] == 2
    assert [v for v, _ in qa.calls] == ["EP01.mp4", "EP02.MP4"]
    assert set(qa.calls[1][1].values()) == {"EP02.MP4", "第2集.mov"}
    assert tmp_db.get_project(NAME)["custom_status"] == "交付中"
    assert qa.events[-1]["episode_limit"] == qa.status(NAME)["summary_json"]["episode_limit"] == 2
    cache = qa.get_last_result(NAME)
    assert cache["episode_limit"] == cache["extra_data"]["episode_limit"] == 2
    html = Path(cache["html_path"]).read_text("utf-8")
    data = json.loads(Path(cache["qa_result_file"]).read_text("utf-8"))
    assert "仅检前 2 集" in html and "EP03" not in html
    batch = qa_toolkits.generate_batch_report_html(tmp_db.list_all_qa_runs())
    assert "仅检前 2 集" in Path(batch).read_text("utf-8")
    assert data["episode_limit"] == 2 and [r["video"] for r in data["results"]] == ["EP01", "EP02"]


@pytest.mark.parametrize("folder, names, reason", [
    ("成片", ["EP01.mp4", "EP03.mp4"], "缺少文件"),
    ("成片", ["EP01.mp4", "EP02.mp4", "第2集.mov"], "集号重复"),
    ("无字幕版", ["EP01.mp4", "EP03.mp4"], "缺少文件"),
    ("字幕文件", ["EP01.srt", "EP02.srt", "第2集.srt"], "集号重复"),
])
def test_missing_or_duplicate_cannot_pass(tmp_path, tmp_db, qa, folder, names, reason):
    if folder != "成片":
        _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4")
    _put(tmp_path, folder, *names)
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=2)
    assert not layout["consistent"] and layout["invalid_folders"] == [folder]
    status = _run(qa, tmp_path, folder_layout=layout)
    assert status["total"] == 2 and status["passed"] == status["failed"] == 1
    failed = next(r for r in status["results"] if r["status"] == "fail")
    assert failed["video"] == "第2集" and folder in failed["details"] and reason in failed["details"]
    assert tmp_db.get_project(NAME)["custom_status"] == "修改中"
    html = Path(status["report_html"]).read_text("utf-8")
    assert "没有发现问题" not in html and "质检结论：有失败项" in html and reason in html


def test_tail_only_never_decoded_or_previewed(tmp_path, tmp_db, qa):
    _put(tmp_path, "成片", "EP03.mp4", "EP04.mp4", "花絮.mp4")
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=2)
    assert not layout["consistent"] and not layout.get("first_video_path")
    status = _run(qa, tmp_path)
    assert status["total"] == status["failed"] == 2
    assert not qa.calls and not qa.probes
    assert tmp_db.get_project(NAME)["custom_status"] == "修改中"


def test_checkpoint_rechecks_changes_and_scope_without_losing_reports(tmp_path, tmp_db, qa):
    _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4", "EP03.mp4", "花絮.mp4")
    _put(tmp_path, "无字幕版", "EP01.mp4", "EP02.mp4", "EP03.mp4")
    first = _run(qa, tmp_path)
    original = Path(first["report_html"]).read_bytes()
    qa.calls.clear()
    assert _run(qa, tmp_path)["passed"] == 2 and not qa.calls
    assert _run(qa, tmp_path, only_files=["EP01", "EP03"])["passed"] == 2
    assert [v for v, _ in qa.calls] == ["EP01.mp4"]
    qa.calls.clear()
    (tmp_path / "无字幕版" / "EP02.mp4").write_bytes(b"changed video")
    assert _run(qa, tmp_path)["passed"] == 2
    assert [v for v, _ in qa.calls] == ["EP02.mp4"]

    qa.calls.clear()
    tmp_db.set_leader_scope(NAME, 2, 3)
    assert qa.get_status(NAME)["status"] == "idle" and qa.status(NAME) is None
    assert _run(qa, tmp_path)["passed"] == 3 and len(qa.calls) == 3
    qa.calls.clear()
    tmp_db.set_leader_scope(NAME, 3, 0)
    assert qa.get_status(NAME)["status"] == "idle" and qa.status(NAME) is None
    assert _run(qa, tmp_path)["total"] == 4 and len(qa.calls) == 4
    assert qa.get_last_result(NAME)["episode_limit"] == 0
    assert Path(first["report_html"]).read_bytes() == original


def test_missing_episode_is_rechecked_after_file_arrives(tmp_path, qa):
    _put(tmp_path, "成片", "EP02.mp4", "EP03.mp4")
    assert _run(qa, tmp_path)["failed"] == 1
    _put(tmp_path, "成片", "EP01.mp4")
    qa.calls.clear()
    assert _run(qa, tmp_path, only_files=["第1集"])["passed"] == 2
    assert [v for v, _ in qa.calls] == ["EP01.mp4"]


@pytest.mark.parametrize("batch", [False, True])
def test_fast_checkpoint_cannot_overwrite_finished_status(tmp_path, tmp_db, qa, monkeypatch, batch):
    from threading import Event
    from flask import Flask
    from enhanced_routes import _register_enhanced_routes

    _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4", "EP03.mp4")
    app = Flask(__name__)
    _register_enhanced_routes(app, tmp_db, qa_engine=qa)
    client = app.test_client()
    path, payload = ("/api/qa/batch_start", {"projects": [NAME], "workers": 1}) if batch else (
        f"/api/project/{NAME}/qa_start", {"project_path": str(tmp_path), "workers": 1})
    assert client.post(path, json=payload).get_json()["ok"]
    thread = qa._threads.get(NAME)
    if thread:
        thread.join(timeout=10)
    assert qa.get_status(NAME)["passed"] == 2
    qa.calls.clear()
    tmp_db.update_project_status(NAME, custom_status="审核中")

    # 把线程停留在报告已打开、线程还在收尾的时刻，重现路由晚于工作线程写回的问题。
    ready, release = Event(), Event()
    start = qa.run

    def wait_for_report(*args, **kwargs):
        ok = start(*args, **kwargs)
        assert ready.wait(timeout=5)
        return ok

    def hold_report(*args):
        ready.set()
        release.wait(timeout=10)

    qa.report_ready_hook = hold_report
    monkeypatch.setattr(qa, "run", wait_for_report)
    try:
        assert client.post(path, json=payload).get_json()["ok"]
        assert not qa.calls
        assert tmp_db.get_project(NAME)["custom_status"] == "交付中"
    finally:
        release.set()
        thread = qa._threads.get(NAME)
        if thread:
            thread.join(timeout=10)


def test_changed_scope_ignores_previous_summaries_and_retains_individual_report(tmp_path, tmp_db, qa):
    from flask import Flask
    from enhanced_routes import _register_enhanced_routes

    _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4")
    app = Flask(__name__)
    _register_enhanced_routes(app, tmp_db, qa_engine=qa)
    client = app.test_client()

    def batch_html():
        with client.get("/api/qa/batch_report") as response:
            assert response.status_code == 200
            return response.get_data(as_text=True)

    _run(qa, tmp_path)
    assert "仅检前 2 集" in batch_html()
    assert client.get("/api/qa/summary").get_json()["summary"]["total_pass"] == 2
    tmp_db.set_leader_scope(NAME, 2, 3)
    assert client.get(f"/api/project/{NAME}/qa_lastresult").status_code == 409
    assert NAME not in batch_html()
    assert not client.get("/api/qa/summary").get_json()["by_status"]["pass"]
    with client.get(f"/api/project/{NAME}/qa_report") as old:
        assert "仅检前 2 集" in old.get_data(as_text=True)
    _run(qa, tmp_path)
    assert "仅检前 3 集" in batch_html() and "第3集" in batch_html()
    assert client.get("/api/qa/summary").get_json()["summary"]["total_fail"] == 1
    tmp_db.set_leader_scope(NAME, 3, 2)
    assert NAME not in batch_html()


def test_legacy_summary_supports_minimal_database():
    from flask import Flask
    from types import SimpleNamespace
    from enhanced_routes import _register_enhanced_routes

    rows = [dict(project_name="旧整剧", status="done", total=3, passed=3, started_at="2026-01-01")]
    app = Flask(__name__)
    db = SimpleNamespace(list_all_qa_runs=lambda limit: rows)
    _register_enhanced_routes(app, db)
    result = app.test_client().get("/api/qa/summary").get_json()
    assert result["by_status"]["pass"][0]["project_name"] == "旧整剧"


def test_unrelated_folder_with_only_tail_does_not_block_automatic_qa(tmp_path, qa):
    _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4", "EP88.mp4")
    _put(tmp_path, "修改参考", "预告.mp4", "EP88.mp4")
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=2)
    assert layout["consistent"] and layout["file_counts"] == {"成片": 2}
    assert _run(qa, tmp_path)["passed"] == 2


def test_decoder_resolves_version_paths_by_episode_number(tmp_path, monkeypatch):
    from types import SimpleNamespace
    _put(tmp_path, "成片", "EP01.mp4")
    _put(tmp_path, "无字幕版", "第1集.mov", "第88集.mov")
    info = dict(cp_folder="成片", hardsub_folders=["无字幕版"], width=1920, height=1080,
                all_video_folders=["成片", "无字幕版"], sub_y=0, sub_h=100,
                version_files={"成片": "EP01.mp4", "无字幕版": "第1集.mov"}, opt_duration=True)
    checked = []

    def durations(paths):
        checked.extend(Path(path).name for path in paths.values())
        return True, {"成片": 10, "无字幕版": 10}

    monkeypatch.setattr(detection, "check_version_durations", durations)
    cache = SimpleNamespace(get_duration=lambda path: 10, get_fps=lambda path: 25)
    result = detection.process_single_video(str(tmp_path), "EP01.mp4", info, cache)
    assert checked == ["EP01.mp4", "第1集.mov"]
    assert result["fps_check"] == {"成片": 25, "无字幕版": 25}


@pytest.mark.parametrize("mode", ["error", "cancel", "decoder", "newer", "inspection"])
def test_interrupted_or_inspection_does_not_advance_project(tmp_path, tmp_db, qa, monkeypatch, mode):
    _put(tmp_path, "成片", "EP01.mp4", "EP02.mp4")
    tmp_db.update_project_status(NAME, custom_status="待质检", sync_progress="模板完成",
                                 status_changed_at="2026-11-01 08:00:00")
    before = tmp_db.get_project(NAME)
    original = tmp_db.create_qa_run

    def begin(*args, **kwargs):
        if mode == 'newer':
            tmp_db.update_project_status(NAME, custom_status='待交付',sync_progress='手动改回')
        if mode in ('error','newer'):
            raise OSError('临时目录不可用')
        if mode == 'cancel':
            qa.cancel(NAME)
        return original(*args, **kwargs)

    monkeypatch.setattr(tmp_db, 'create_qa_run', begin)
    if mode == "decoder":
        monkeypatch.setattr(detection, "_isolated_video", lambda base, video, info, token:
                            dict(video=Path(video).stem,status="fail",issues=["DECODE_ERROR"],details="中断"))
    assert qa.run(str(tmp_path), NAME, workers=1, mark_running=mode!='inspection',
                  opts={'inspection_only':mode=='inspection'})
    thread = qa._threads.get(NAME)
    if thread:
        thread.join(timeout=10)
        assert not thread.is_alive()
    status = qa.get_status(NAME)
    assert status['status'] == dict(error='error',newer='error',cancel='cancelled').get(mode,'done')
    project = tmp_db.get_project(NAME)
    if mode=='newer':
        assert (project['custom_status'],project['sync_progress']) == ('待交付','手动改回')
    else:
        for field in ('custom_status','status_changed_at','sync_progress'):
            assert project[field] == before[field]


def test_registered_production_copy_is_inspection_only_through_http(tmp_path, tmp_db, qa):
    from flask import Flask
    from enhanced_routes import _register_enhanced_routes
    group,prod = tmp_path/'group',tmp_path/'prod'
    group.mkdir()
    _put(prod/'000交付','成片','EP01.mp4','EP02.mp4')
    tmp_db.upsert_project(NAME,str(prod),str(group))
    tmp_db.update_project_status(NAME, custom_status='待质检')
    app = Flask(__name__)
    _register_enhanced_routes(app,tmp_db,qa_engine=qa)
    web = app.test_client()
    result = web.post(f'/api/project/{NAME}/qa_start',json={'project_path':str(prod/'000交付'),'workers':1})
    assert result.json['ok'] and result.json['inspection_only']
    thread = qa._threads.get(NAME)
    if thread:
        thread.join(timeout=10)
        assert not thread.is_alive()
    status = qa.get_status(NAME)
    assert status['inspection_only'] and status['status']=='done' and status['passed']==2
    assert tmp_db.get_project(NAME)['custom_status']=='待质检'


@pytest.mark.parametrize("source, empty", [("4.字幕文件", "SRT"), ("SRT", "4.字幕文件")])
def test_full_qa_matches_delivery_preview_subtitles(tmp_path, tmp_db, qa, source, empty):
    tmp_db.set_leader_scope(NAME, 2, 0)
    tmp_db.set_episodes(NAME, 2, 0)
    _put(tmp_path, "00成片", "01.mp4", "02.mp4")
    _put(tmp_path, "3.无音乐有字幕", "01.mp4", "02.mp4")
    _put(tmp_path, empty)
    _put(tmp_path, source, "01.srt", "02.SRT")
    preview = qa_toolkits.auto_detect_folders(str(tmp_path), preview=False)
    assert preview["srt_folder"] == source
    _run(qa, tmp_path)
    report = qa.get_last_result(NAME)["extra_data"]
    assert report["srt_folder"] == source and report["srt_count"] == 2
    assert report["file_counts"]["3.无音乐有字幕"] == 2 and report["consistent"]


@pytest.mark.parametrize("limit", [0, 2])
@pytest.mark.parametrize("placeholder", [False, True])
def test_qa_recognizes_one_required_empty_subtitle_folder_without_creating_it(tmp_path, tmp_db, qa, limit, placeholder):
    if not limit:
        tmp_db.set_leader_scope(NAME, 2, 0)
        tmp_db.set_episodes(NAME, 2, 0)
    _put(tmp_path, "00成片", "01.mp4", "02.mp4")
    _put(tmp_path, "3.无音乐有字幕")
    _put(tmp_path, "4.字幕文件")
    if placeholder:
        _put(tmp_path, "SRT", "desktop.ini")
    before = {p.name for p in tmp_path.iterdir() if p.is_dir()}
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=limit, preview=False)
    assert layout["srt_folder"] == "4.字幕文件"
    assert not layout["consistent"] and layout["srt_count"] == 0
    _run(qa, tmp_path)
    report = qa.get_last_result(NAME)["extra_data"]
    assert report["srt_folder"] == "4.字幕文件"
    assert not report["consistent"] and report["srt_count"] == 0
    assert {p.name for p in tmp_path.iterdir() if p.is_dir()} == before


@pytest.mark.parametrize("limit", [0, 2])
@pytest.mark.parametrize("nested", [False, True])
def test_qa_rechecks_stale_srt_choice_for_the_same_version(tmp_path, tmp_db, qa, limit, nested):
    if not limit:
        tmp_db.set_leader_scope(NAME, 2, 0)
        tmp_db.set_episodes(NAME, 2, 0)
    root = tmp_path / "000交付" if nested else tmp_path
    prefix = "000交付/" if nested else ""
    _put(root, "00成片", "01.mp4", "02.mp4")
    _put(root, "SRT")
    layout = qa_toolkits.auto_detect_folders(str(tmp_path), scope_limit=limit, preview=False)
    assert layout["srt_folder"] == prefix + "SRT"
    _put(root, "4.字幕文件", "01.srt", "02.srt")
    _run(qa, tmp_path, opts={"srt_folder": prefix + "SRT"}, folder_layout=layout)
    report = qa.get_last_result(NAME)["extra_data"]
    assert report["srt_folder"] == prefix + "4.字幕文件"
    assert report["srt_count"] == 2 and report["consistent"]
    assert list((root / "SRT").iterdir()) == []


@pytest.mark.parametrize("limit", [0, 2])
def test_template_batch_qa_includes_custom_versions_and_missing_subtitles(tmp_path, tmp_db, qa, limit):
    if not limit:
        tmp_db.set_leader_scope(NAME, 2, 0)
        tmp_db.set_episodes(NAME, 2, 0)
    root = tmp_path / "新交片"
    versions = ["00成片", "1.无字幕", "推广版", "4.字幕文件", "5.工程截图"]
    tmp_db.record_delivery_layout(tmp_db.get_project(NAME), root.name, versions)
    for folder in versions[:3]:
        _put(root, folder, "01.mp4", "02.mp4")
    _put(root, "5.工程截图", "123.png")
    _run(qa, root)
    extra = qa.get_last_result(NAME)["extra_data"]
    assert extra["srt_folder"] == "4.字幕文件" and not extra["consistent"]
    assert extra["file_counts"] == {f: 2 for f in versions[:3]}
    assert "推广版" in extra["skip_hardsub_folders"]
    assert not (root / "4.字幕文件").exists()


def test_custom_no_subtitle_judgment_still_checks_video_quality(tmp_path, qa, monkeypatch):
    folders = ["00成片", "推广版"]
    for folder in folders:
        _put(tmp_path, folder, "01.mp4")
    monkeypatch.setattr(detection, "get_video_duration", lambda *_: 12)
    monkeypatch.setattr(detection, "get_video_fps", lambda *_: 25)
    monkeypatch.setattr(detection, "detect_ending_black_frames", lambda *_: [])
    monkeypatch.setattr(detection, "check_version_durations", lambda paths: (True, dict.fromkeys(paths, 12)))
    judged = []
    def subtitle(path, *args, **kwargs):
        judged.append(Path(path).parent.name)
        return dict(found_positive=True, avg_density=10)
    monkeypatch.setattr(detection, "check_hard_subtitle", subtitle)
    monkeypatch.setattr(detection, "compare_versions_by_framediff", lambda *_: dict(usable=False))
    monkeypatch.setattr(detection, "_isolated_video", lambda base, vfile, info, token:
                        detection.process_single_video(base, vfile, info, cancel_token=token))
    rows, _ = detection.run_detection_batch(str(tmp_path), dict(
        cp_folder="00成片", hardsub_folders=folders, skip_hardsub_folders=["推广版"], workers=1))
    assert judged == ["00成片"]
    assert set(rows[0]["black_frames"]) == set(folders)
    assert set(rows[0]["duration_check"]) == set(folders)
    assert set(rows[0]["fps_check"]) == set(folders)
