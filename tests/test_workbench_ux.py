"""工作台升级的写入边界、操作提醒与统计回归。测试使用临时文件和数据库。"""
from datetime import date, timedelta
from pathlib import Path
import ast
import re
import subprocess

from flask import Flask
import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_dynamic_ui_checks():
    subprocess.run(["node", str(ROOT / "tests/workbench_checks.js")], cwd=ROOT, check=True)


def test_new_nav_and_local_preference():
    page = (ROOT / 'templates/index.html').read_text('utf-8')
    header = page[page.index('<div class="header">'):page.index('<div class="tabs"')]
    assert 'class="tabs" role="tablist"' in page and 'id="wb-tab-dashboard" role="tab"' in page
    assert 'id="wbTheme"' in header and 'wbDesktopTheme' in page
    for name in ['openDataCenter', 'openInsightsDialog', 'openCommandPalette']:
        assert name not in header
    for js in re.findall(r'src="/(static/js/[^?]+)\?', page):
        assert (ROOT / js).is_file(), js


def test_excel_collision_blocks_writes(tmp_db):
    from enhanced_routes import _register_enhanced_routes
    from tests.test_fenji_sync_diff import _upload, _make_excel
    app = Flask(__name__)
    _register_enhanced_routes(app, tmp_db)
    client = app.test_client()
    tmp_db.upsert_project("P", "", "")
    tmp_db.set_episode_plan("P", {"4": "旧"})
    res = _upload(client, _make_excel([[("P", "甲：1-3、9"), (None,"乙：9-10")]]), True)
    assert res.status_code == 400 and '第 9 集重复' in res.get_json()['msg']
    for plan in ({"02": "甲", "2": "乙"}, {"0": "甲"}, {"6": "乙"}, {"3": " "}):
        r = client.post('/api/bulk/import_episodes', json=dict(project_name="P", total_episodes=5, assign=plan))
        assert r.status_code == 400
    res = client.post('/api/fenji/export_excel', json=dict(assign=[dict(person="甲",range="1-5；4-7")]))
    assert res.status_code == 400 and "重复" in res.get_json()['msg']
    assert tmp_db.get_episode_plan('P') == {"4": "旧"}


def test_replace_excel_preserves_newer_content(tmp_path, monkeypatch):
    import enhanced_routes as routes
    p = tmp_path / "old.xlsx"
    p.write_bytes(b'newer')
    with pytest.raises(ValueError):
        routes._replace_workbook(p, b'replacement', b'old')
    assert p.read_bytes() == b'newer'
    def fail(*args):
        raise PermissionError('locked')
    monkeypatch.setattr(routes._os, 'replace', fail)
    with pytest.raises(PermissionError):
        routes._replace_workbook(p, b'replacement', b'newer')
    assert p.read_bytes() == b'newer'
    assert list(tmp_path.iterdir()) == [p]


def test_notice_center_reads_live_engine(engine, tmp_db, tmp_path, monkeypatch):
    from features import register_routes
    from concurrent.futures import ThreadPoolExecutor
    app = Flask(__name__)
    register_routes(app, tmp_db, sync_engine=engine)
    monkeypatch.setattr(engine, '_notify_event_file', lambda: str(tmp_path/'events.json'))
    shown = []
    engine.notify_hook = lambda *args: shown.append(args)
    for kind in ('goto_tab','search','projects_changed','nas','open_deliver'):
        engine._sse_publish(dict(type=kind, project='P'))
    engine._sse_publish(dict(type='deliver', status='start', project='P'))
    assert not engine.get_notify_events()
    data = dict(type='deliver',status='error',project='P',message='空间不足')
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(engine._record_notify_event,[data]*8))
    assert len(shown)==1
    for project in ['Q','R']:
        engine._sse_publish(dict(type='qa_done',project=project,failed=1,problem_videos=['第8集']))
    engine._sse_publish(dict(type='sync', status='error', project='S', message='断开'))
    assert len(shown)==4
    assert not shown[-1][-1]
    for name, st, days in [('P','已完成',0),('Q','制作中',0),('R','剪辑中',-2)]:
        tmp_db.upsert_project(name,'','')
        tmp_db.update_project_status(name,custom_status=st, delivered_date=str(date.today()+timedelta(days=days)))
    res=app.test_client().get('/api/notifications').get_json()
    assert len(res['events']) == 4
    assert res['events'][-1]['detail']=='空间不足'
    assert res['events'][1]['status']=='error' and '第8集' in res['events'][1]['detail']
    assert [p['name'] for p in res['today_deliver']] == ['Q']
    assert [p['name'] for p in res['overdue']] == ['R']


def test_edit_watcher_requires_all_episode_numbers(tmp_db):
    # 只加载检测函数，绝不启动真实桌面应用或创建气泡。
    from types import SimpleNamespace
    tree=ast.parse((ROOT/'main_desktop.py').read_text('utf-8-sig'))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_edit_watch_tick')
    source=ast.unparse(fn).replace('from backend.app import sync_engine as _se','pass')
    for name, state in [('P','剪辑中'), ('Q','审核中'), ('R','已完成')]:
        tmp_db.upsert_project(name,'','',department='二部')
        tmp_db.update_project_status(name,custom_status=state)
    checked,queries=[],[]
    status=dict(ok=True,total=3,current_count=3,missing=[2])
    def check(name):
        checked.append(name)
        return status
    eng=SimpleNamespace(db=tmp_db,get_episode_status=check)
    shown,seen=[],set()
    ns=dict(_se=eng, _load_edit_notified=lambda:seen, _save_edit_notified=lambda:None,
            _record_and_notify_edit_complete=lambda *args:shown.append(args))
    exec(source,ns)
    tick=ns['_edit_watch_tick']
    conn=tmp_db._get_conn()
    conn.set_trace_callback(queries.append)
    try:
        tick()
    finally:
        conn.set_trace_callback(None)
    # 每两分钟执行一次，不加载历史项目或分集、素材等大字段。
    reads=[' '.join(q.lower().split()) for q in queries if 'select' in q.lower()]
    assert len(reads)==1 and 'where custom_status' in reads[0] and '*' not in reads[0]
    assert checked==['P']
    assert not shown
    status.update(missing=[],pending_count=1)
    tick()
    assert not shown
    status.update(pending_count=0)
    tick(); tick()
    assert shown==[('P',3,3,'二部')]
    tmp_db.update_project_status('P',custom_status='审核中')
    tick()
    tmp_db.update_project_status('P',custom_status='剪辑中')
    tick()
    assert len(shown)==2


def test_active_scope_skips_archive_and_distinguishes_unknown(tmp_db,engine,monkeypatch):
    from schedule_api import register_routes
    app=Flask(__name__)
    register_routes(app,tmp_db,sync_engine=engine)
    for name in ['P','Q','R']:
        tmp_db.upsert_project(name,'','')
        tmp_db.set_episode_plan(name,{'1':'甲','2':'甲'})
        tmp_db.update_project_status(name,custom_status='已完成' if name=='R' else '剪辑中')
    calls=[]
    def status(n):
        calls.append(n)
        return dict(ok=n=='P',present=[1])
    monkeypatch.setattr(engine,'get_episode_status',status)
    def extra(*args):
        raise AssertionError('不应重复读分集')
    monkeypatch.setattr(tmp_db,'get_episode_plan',extra)
    people=app.test_client().get('/api/editor/view?scope=active').get_json()['editors']
    assert set(calls)=={'P','Q'}
    editor=next(e for e in people if e['name']=='甲')
    assert editor['projects'][0]['missing']==[2]
    assert editor['projects'][1]['verified'] is False
    assert editor['episode_count']==4
    assert app.test_client().get('/api/editor/view').status_code==200 and 'R' in calls


def test_qa_links_for_fail_and_warning(tmp_path):
    from qa_toolkits import generate_report_html
    rows=[dict(video='第8集.mp4',status='fail',details='解码 <异常>'),
          dict(video='第6集.mp4',status='warn',details='声音过低')]
    out=tmp_path/'report.html'
    generate_report_html(str(tmp_path),'示例',rows,2,output_path=str(out))
    html=out.read_text('utf-8')
    assert 'href="#problem-0"' in html and 'id="problem-0"' in html
    assert 'href="#problem-1"' in html and '失败 · 第8集.mp4' in html
    assert '没有发现问题' not in html and '解码 &lt;异常&gt;' in html


def test_view_archived_does_not_write_back(engine, tmp_path, monkeypatch):
    import os
    root = tmp_path / "group"
    engine.nas["group_root"] = str(root)
    project = "归档样例"
    original = root / project
    engine.db.upsert_project(project, "", str(original))
    archived = root / "00已完成" / project
    out = archived / "01上映单集版"
    out.mkdir(parents=True)
    video = out / "01.mp4"
    video.write_bytes(b"video")
    os.utime(video, (10, 10))
    monkeypatch.setattr(engine, "_start_delivery_check_background", lambda *args: None)
    monkeypatch.setattr(engine, "start_delivery_stats_warmup", lambda *args: None)
    before = engine.db.get_project(project)
    for _ in range(2):
        view = engine.get_projects_enriched()
        assert view["group_completed"][0]["group_path"] == str(archived)
        assert engine.db.get_project(project) == before
    assert engine._collect_video_filenames(project, settled_only=True) == ["01.mp4"]
    assert engine.get_episode_status(project)["present"] == [1]
    assert engine.list_output_files(project)[0]["name"] == "01.mp4"
    # 组盘上重新出现同名在制目录时，不能把归档成片算到在制项目中。
    active = original / "01上映单集版"
    active.mkdir(parents=True)
    (active / "02.mp4").write_bytes(b"active")
    os.utime(active / "02.mp4", (10, 10))
    engine.get_projects_enriched()
    assert engine._collect_video_filenames(project) == ["02.mp4"]
    assert engine.get_episode_status(project)["present"] == [2]
    assert engine.db.get_project(project) == before


def test_first_review_and_archives_finish_delivery_reminders(tmp_db, engine, tmp_path):
    import features
    import bulk_api
    app = Flask(__name__)
    features.register_routes(app, tmp_db, engine)
    bulk_api.register_routes(app, tmp_db, engine)
    client = app.test_client()
    root = tmp_path / "group"
    engine.nas["group_root"] = str(root)
    (root / "00已完成" / "归档").mkdir(parents=True)
    due = str(date.today() - timedelta(days=2))
    for project in ("归档", "初版", "在剪", "老记录", "修改", "批量", "待提审"):
        tmp_db.upsert_project(project, "", str(root / project))
        tmp_db.update_project_status(project, delivered_date=due, due_date=due,
            custom_status={"归档": "", "修改": "修改中", "待提审": "待提交审核"}.get(project, "剪辑中"))
    tmp_db.add_audit_log("老记录", "状态变更", "剪辑中 -> 审核中")
    tmp_db.update_project_status("初版", custom_status="审核中")
    tmp_db.update_project_status("初版", custom_status="修改中")
    tmp_db.update_project_status("初版", custom_status="剪辑中")
    assert client.post("/api/bulk/update_status", json={"names": ["批量"], "custom_status": "审核中"}).get_json()["ok"]
    tmp_db.update_project_status("批量", custom_status="剪辑中")
    pending = client.get("/api/notifications").get_json()
    assert {x["name"] for x in pending["overdue"]} == {"在剪", "待提审"}
    assert tmp_db.get_project("归档")["custom_status"] == ""
    assert tmp_db.get_project("初版")["delivered_date"] == due
    stats = client.get("/api/insights/delivery_stats?month=" + due[:7]).get_json()
    assert {x["name"] for x in stats["overdue"]} == {"在剪", "待提审"}
    assert next(x for x in stats["delivered"] if x["name"] == "初版")["delivered_date"] == str(date.today())


def test_first_review_is_immutable_across_reedit_and_log_prune(tmp_db):
    tmp_db.upsert_project("P", "", "")
    tmp_db.update_project_status("P", custom_status="剪辑中")
    tmp_db.update_project_status("P", custom_status="审核中")
    old = str(date.today() - timedelta(days=180))
    with tmp_db.get_conn() as c:
        c.execute("UPDATE projects SET created_at=? WHERE name='P'", (old,))
        c.execute("UPDATE audit_logs SET created_at=? WHERE project_name='P'", (old + " 08:30:00",))
    tmp_db.prune_logs()
    for s in ["修改中","二审中","剪辑中","审核中"]:
        tmp_db.update_project_status("P", custom_status=s)
    assert tmp_db.first_review_dates()["P"] == old
    with tmp_db.get_conn() as c:
        assert c.execute("SELECT count(*) FROM audit_logs WHERE action='初版交付'").fetchone()[0] == 1


def _notification_parts(tmp_path):
    """只执行气泡与声音函数，避免启动正式实例、弹窗或扬声器。"""
    import os
    from notification_design import TONES
    path = ROOT / "main_desktop.py"
    tree = ast.parse(path.read_text("utf-8-sig"))
    funcs = {"_strip_emoji", "_bubble_style", "_accent_for", "_theme_for", "_accent_hex_for",
             "_render_bubble_image", "_api_self_bubble_render", "_api_notify_sound", "_load_sound_cfg",
             "_sound_cfg_path", "_save_sound_cfg", "_ensure_sound", "_api_self_sound_test"}
    constants = {"_BUBBLE_STYLES", "_FONT_REG", "_FONT_BOLD", "_EMOJI_RE", "_LIGHT_THEMES",
                 "_DEFAULT_SOUND_MAP", "_SOUND_KINDS", "_PATTERN_LABELS", "_SOUND_PATTERNS"}
    nodes = [n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0],"id","") in constants]
    nodes += [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in funcs]
    app = Flask(__name__)
    played = []
    scope = dict(os=os, BASE_DIR=str(tmp_path), flask_app=app, __file__=str(tmp_path / "desk.py"),
                 _MIST_TONES=TONES, _play_pattern=lambda p, v: not played.append((p, v)))
    exec(compile(ast.Module(nodes, []), str(path), "exec"), scope)
    return app.test_client(), scope, played


def test_notice_preview_is_silent_and_never_saves(tmp_path):
    import base64
    import io
    from PIL import Image
    c, scope, played = _notification_parts(tmp_path)
    for style in ("jade", "midnight", "sand"):
        for title in ["质检完成", "回传失败"]:
            params = dict(title=title, message="夏日来信" * 30, style=style, actions="copy,open",
                          inline=1, progress=.72)
            reply = c.get("/api/_self/bubble_render", query_string=params).get_json()
            assert reply["ok"] and reply["style"] == style
            img = Image.open(io.BytesIO(base64.b64decode(reply["image"].split(",")[1])))
            settings = scope["_BUBBLE_STYLES"][style]
            assert img.size == (settings["w"], settings["h"]+50)
            assert img.getpixel((0, 0))[3] == 0
    assert not played
    assert not list(tmp_path.iterdir())


def test_notice_sound_preset_and_volume(tmp_path):
    import wave
    import struct
    c, scope, played = _notification_parts(tmp_path)
    url = "/api/_self/notify_sound"
    presets = c.get(url).get_json()["sound_sets"]
    assert len(presets["mist"]) == 6
    for kind, pattern in presets["mist"].items():
        with wave.open(scope["_ensure_sound"](pattern, .5), "rb") as wav:
            assert wav.getframerate() == 22050
            n = wav.getnframes()
            assert .2 < n / wav.getframerate() < 1
            pcm = struct.unpack("<%dh" % n, wav.readframes(n))
            assert pcm[0] == pcm[-1] == 0
            assert max(map(abs, pcm)) == 6700
    r = c.post("/api/_self/sound_test?pattern=mist_sync&volume=0.42").get_json()
    assert r["ok"] and played == [("mist_sync", .42)]
    assert c.get(url).get_json()["config"]["map"] == presets["classic"]
    draft = dict(enabled=True, volume=0, style="jade", map=presets["mist"])
    assert c.post(url, json=draft).get_json()["ok"]
    assert c.get(url).get_json()["config"] == draft


def test_notice_stack_handles_actions_and_overflow():
    from notification_design import bubble_positions
    sizes = [(420,158), (380,94), (416,146), (396,90)]
    cards = bubble_positions(1200, 540, sizes)
    assert cards[0] is None
    for i in [1,2]:
        assert cards[i][1]+sizes[i][1]+12 == cards[i+1][1]
    assert cards[-1][1]+sizes[-1][1] == 540-72
