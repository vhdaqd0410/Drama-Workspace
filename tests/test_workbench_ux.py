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
    header = page.split('<div class="header">')[1].split('<div class="tabs">')[0]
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


def test_edit_watcher_requires_all_episode_numbers():
    # 只加载检测函数，绝不启动真实桌面应用或创建气泡。
    from types import SimpleNamespace
    tree=ast.parse((ROOT/'main_desktop.py').read_text('utf-8-sig'))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_edit_watch_tick')
    source=ast.unparse(fn).replace('from backend.app import sync_engine as _se','pass')
    rows=[dict(name='P',custom_status='剪辑中')]
    status=dict(ok=True,total=3,current_count=3,missing=[2])
    eng=SimpleNamespace(db=SimpleNamespace(get_all_projects=lambda: rows),get_episode_status=lambda name: status)
    shown,seen=[],set()
    ns=dict(_se=eng, _load_edit_notified=lambda:seen, _save_edit_notified=lambda:None,
            _record_and_notify_edit_complete=lambda *args:shown.append(args))
    exec(source,ns)
    tick=ns['_edit_watch_tick']
    tick()
    assert not shown
    status.update(missing=[],pending_count=1)
    tick()
    assert not shown
    status.update(pending_count=0)
    tick(); tick()
    assert len(shown)==1
    rows[0]['custom_status']='审核中'
    tick()
    rows[0]['custom_status']='剪辑中'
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
