"""Isolated desktop startup, task polling and native flyout regression tests."""
import ast
import io
import os
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

BASE = Path(__file__).resolve().parents[1]


def desktop(*names, **scope):
    path = BASE / "main_desktop.py"
    nodes = ast.parse(path.read_text("utf-8-sig")).body
    funcs = [n for n in nodes if isinstance(n, ast.FunctionDef) and n.name in names]
    scope.update(os=os, sys=sys, time=time)
    exec(compile(ast.Module(funcs, []), str(path), "exec"), scope)
    return scope


def test_task_poll_uses_running_server_without_reparsing_yaml(monkeypatch, tmp_path):
    import yaml
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/config.yaml").write_text("web: {api_secret: old}", encoding="utf8")
    parse = Mock(wraps=yaml.safe_load)
    monkeypatch.setattr(yaml, "safe_load", parse)
    monkeypatch.setitem(sys.modules, "backend.app", SimpleNamespace(_API_SECRET="running"))
    keys = []

    def response(request, timeout):
        keys.append(request.get_header("X-api-key"))
        return io.BytesIO(b'{"tasks":[]}')

    monkeypatch.setattr(urllib.request, "urlopen", response)
    scope = desktop("_http_json_local", "_api_secret", BASE_DIR=tmp_path, _SERVER_PORT=8089)
    for _ in range(100):
        assert scope["_http_json_local"]("/api/_self/tasks/active") == {"tasks": []}
    assert parse.call_count == 0
    assert keys == ["running"] * 100


def test_double_click_is_distinct_from_windows_login():
    import autostart
    vbs = (BASE / "start_desktop.vbs").read_text("utf-8-sig")
    assert "WScript.Arguments" in vbs
    assert "--autostart" not in next(line for line in vbs.splitlines() if line.startswith("cmd ="))
    assert autostart._autostart_command().endswith('" --autostart')


@pytest.mark.parametrize("args,pref,hidden", [([], True, False), (["--autostart"], True, True),
                                             (["--autostart"], False, False)])
def test_startup_visibility_determined_once(monkeypatch, args, pref, hidden):
    monkeypatch.setattr(sys, "argv", ["main_desktop.py", *args])
    monkeypatch.setenv("DRAMA_CODE_UPDATE", "1")
    threads = Mock()
    scope = desktop("_apply_startup_settings", threading=threads,
                    _read_startup_settings=lambda: (pref, False))
    assert scope["_apply_startup_settings"]() is hidden
    threads.Thread.assert_not_called()


def test_hover_waits_for_leave_and_allows_gap_crossing():
    root = Mock()
    root.after.return_value = "close"
    state = dict(mini=True)
    show = Mock(side_effect=lambda *a, **kw: state.update(flyout_pinned=True))
    scope = desktop("_mini_hover", "_schedule_flyout_hide", "_cancel_flyout_hide",
                    _task_win=state, _show_mini_flyout=show)
    scope["_mini_hover"](root, True)
    show.assert_called_once()
    root.after.assert_not_called()
    scope["_mini_hover"](root, False)
    assert 100 <= root.after.call_args.args[0] <= 250
    scope["_mini_hover"](root, True)
    root.after_cancel.assert_called_once_with("close")


def test_reversible_flyout_motion_and_live_updates(monkeypatch):
    import task_panel
    now = [0.0]
    monkeypatch.setattr(task_panel, "time", SimpleNamespace(monotonic=lambda: now[0]))
    tip = Mock()
    tip.after.return_value = "frame"
    motion = task_panel.FlyoutMotion(tip)

    def step(seconds):
        now[0] += seconds
        tip.after.call_args.args[1]()

    motion.show(400, 180, 80, 100, 1)
    step(.070)
    partial = motion.level
    assert 0 < partial < 1
    motion.show(400, 268, 80, 90, 1)
    tip.deiconify.assert_called_once()
    assert motion.level == partial
    step(.14)
    assert motion.level == 1
    tip.geometry.assert_called_with("400x268+80+90")
    motion.hide()
    step(.07)
    middle = motion.level
    assert 0 < middle < 1
    motion.show(400, 268, 80, 90, 1)
    tip.after_cancel.assert_called_once_with("frame")
    assert motion.level == middle
    step(.2)
    tip.withdraw.assert_not_called()
    motion.hide()
    step(.13)
    tip.withdraw.assert_called_once()
    assert motion.job is None


class _WindowEvent:
    def __iadd__(self, fn):
        self.call = fn
        return self


def _desktop_runtime(tmp_path):
    """Run only the window owner, without starting Flask, the tray, or any NAS jobs."""
    import threading
    import traceback
    gui = SimpleNamespace(windows=[], guilib=SimpleNamespace(BrowserView=SimpleNamespace(instances={})))
    state = desktop("_run_desktop_windows", "_bind_main_close", "_forget_webviews",
                    "_hide_window", "_show_window", "_on_fm_closed",
                    threading=threading, traceback=traceback, APP_TITLE="offline", BASE_DIR=str(tmp_path),
                    _window_ref=[None], _fm_window_ref=[None], _window_visible=[True],
                    _exit_owner=[None], _desktop_wake=Mock(), _fmup=Mock(), _SERVER_PORT=0,
                    _update_tray_label=Mock(), desktop_recovery=Mock())

    # 若真实逻辑重复拉起窗口，测试也要迅速报错。
    state["_desktop_wake"].wait.side_effect = [False, False, False]

    def create_window(**params):
        assert not gui.windows and not gui.guilib.BrowserView.instances
        events = SimpleNamespace(closing=_WindowEvent(), before_show=_WindowEvent())
        native = SimpleNamespace(FormClosing=_WindowEvent(), FormClosed=_WindowEvent())
        window = SimpleNamespace(uid='master', native=native, events=events, hide=Mock(), params=params)
        gui.windows.append(window)
        gui.guilib.BrowserView.instances[window.uid] = native
        return window

    gui.create_window = create_window
    return gui, state


@pytest.mark.parametrize("phase", ["after_hide", "raised", "visible"])
def test_unexpected_webview_return_reopens_only_the_window(tmp_path, phase):
    gui, state = _desktop_runtime(tmp_path)
    icon = tmp_path / "static" / "img" / "app.ico"
    icon.parent.mkdir(parents=True)
    icon.touch()
    attempts = []

    def simulate(**options):
        win = state["_window_ref"][0]
        win.events.before_show.call()
        attempts.append((win, options))
        if len(attempts) == 1:
            assert not win.params["hidden"]
            if phase == "after_hide":
                assert win.events.closing.call() is False
                win.hide.assert_called_once()
                event = SimpleNamespace(CloseReason="UserClosing", Cancel=False)
                win.native.FormClosing.call(win.native, event)
                assert event.Cancel
            if phase == "raised":
                raise RuntimeError("GUI thread failed")
            return
        assert len(attempts) == 2
        state["_exit_owner"][0] = object()  # controlled /api/quit or restart
        assert win.events.closing.call() is True

    gui.start = simulate
    state["_run_desktop_windows"](gui, False)
    assert len(attempts) == 2
    assert attempts[1][0].params["hidden"] == (phase == "after_hide")
    assert attempts[0][1]["icon"] == str(icon)
    assert attempts[0][1] == attempts[1][1]
    assert attempts[1][1]["storage_path"] == str(tmp_path / "data" / "webview_profile")
    assert not attempts[1][1]["private_mode"]
    assert gui.windows == [attempts[1][0]]


@pytest.mark.parametrize("online", [True, False])
def test_shortcut_activates_existing_instance(monkeypatch, online):
    import http.client
    conn, win32 = Mock(), Mock()
    conn.getresponse.return_value.status = 200
    if not online:
        conn.request.side_effect = TimeoutError()
    monkeypatch.setattr(http.client, "HTTPConnection", Mock(return_value=conn))
    runtime = desktop("_activate_existing_window", _SERVER_PORT=8089,
                      APP_TITLE="offline", ctypes=SimpleNamespace(windll=SimpleNamespace(user32=win32)))
    runtime["_activate_existing_window"]()
    conn.request.assert_called_once_with("POST", "/api/_self/focus")
    conn.close.assert_called_once()
    if online:
        win32.FindWindowW.assert_not_called()
    else:
        win32.ShowWindow.assert_called_once_with(win32.FindWindowW.return_value, 9)


def test_tray_error_does_not_approve_window_close(tmp_path):
    gui, state = _desktop_runtime(tmp_path)
    state["_update_tray_label"].side_effect = RuntimeError("menu unavailable")
    calls = []

    def simulate(**options):
        win = state["_window_ref"][0]
        calls.append(win)
        calls.append(win.events.closing.call())
        state["_exit_owner"][0] = object()

    gui.start = simulate
    state["_run_desktop_windows"](gui, False)
    assert len(calls) == 2 and calls[1] is False and gui.windows == calls[:1]
    calls[0].hide.assert_called_once()
    assert not state["_window_visible"][0]


def test_windows_end_session_does_not_reopen(tmp_path):
    gui, state = _desktop_runtime(tmp_path)
    calls = []

    def simulate(**options):
        win = state["_window_ref"][0]
        calls.append(win)
        if len(calls) > 1:
            state["_exit_owner"][0] = object()
            return
        win.events.before_show.call()
        assert win.events.closing.call() is False
        event = SimpleNamespace(CloseReason="WindowsShutDown", Cancel=True)
        win.native.FormClosing.call(win.native, event)
        assert not event.Cancel
        win.native.FormClosed.call(win.native, event)

    gui.start = simulate
    state["_run_desktop_windows"](gui, True)
    assert len(calls) == 1
    state["desktop_recovery"].disarm.assert_called_once_with()

@pytest.mark.parametrize("mode", ["starting", "restarting", "still_busy"])
def test_shortcut_cannot_steal_a_starting_instance(mode):
    kernel = Mock()
    kernel.CreateMutexW.return_value = 123
    api = Mock()
    api.WinDLL.return_value = kernel
    api.get_last_error.return_value = 183
    if mode == "restarting":
        api.get_last_error.side_effect = [183, 0]
    alive, show = Mock(return_value=False), Mock()
    if mode == "starting":
        alive.side_effect = [False, True]
    runtime = desktop("_claim_desktop_instance", ctypes=api, _MUTEX_NAME="offline", _SERVER_PORT=0,
                      _port_alive=alive, _activate_existing_window=show)
    runtime["time"] = Mock()
    handle = runtime["_claim_desktop_instance"]()
    if mode == "restarting":
        assert handle == 123
        kernel.CloseHandle.assert_called_once_with(123)
    else:
        assert handle is None
        assert kernel.CloseHandle.call_count == kernel.CreateMutexW.call_count
    assert show.call_count == int(mode == "starting")


def test_slow_output_directory_never_blocks_live_desktop_tasks(engine, monkeypatch):
    import threading
    from task_status import desktop_tasks
    engine.db.upsert_project("A", "", "")
    engine.db.update_project_status("A", custom_status="剪辑中", current_episodes=79,total_episodes=80)
    engine.db.set_leader_scope("A",0,2)
    engine.db.upsert_project('sync', '', '')
    engine.db.update_project_status("sync", sync_status="syncing",sync_progress="37%")
    started,release=threading.Event(),threading.Event()
    calls=[]
    def read(name,force=False):
        calls.append((name,force))
        started.set()
        if not release.wait(5):
            raise TimeoutError()
        engine._episode_status_cache={'A':(time.time(),dict(ok=True,total=2,source_total=80,scope_limit=2,
            current_count=1,present=[2],missing=[1],editor_missing=[{'episode':1,'editor':'乙'}]))}
        return engine._episode_status_cache[name][1]
    monkeypatch.setattr(engine,'get_episode_status',read)
    snapshot=lambda **kw: desktop_tasks(engine,None,set(),**kw)
    try:
        t=time.monotonic()
        items=snapshot()
        assert time.monotonic()-t < .8
        assert items[0]['type']=='sync' and items[0]['pct']==37
        assert items[-1]['total']==2 and items[-1]['pct'] is None and '核对' in items[-1]['detail']
        assert started.wait(1)
        for i in range(8):
            assert snapshot(refresh=bool(i%2))[-1]['pct'] is None
        assert calls==[('A',False)]
    finally:
        release.set()
    end=time.monotonic()+3
    while time.monotonic()<end:
        task=snapshot()[-1]
        if task['pct'] is not None:break
        time.sleep(.01)
    assert task['pct']==50 and task['editor_missing']==[{'episode':1,'editor':'乙'}]
    assert len(calls)==1
    snapshot(refresh=True)
    while time.monotonic()<end and len(calls)<2:time.sleep(.01)
    assert calls[-1]==('A',True)


def test_desktop_status_other_monitored_and_failed_probe(engine, monkeypatch):
    from task_status import desktop_tasks
    for name in ['已分配','不显示']:
        engine.db.upsert_project(name,'','')
        engine.db.update_project_status(name,custom_status='审核中',total_episodes=60)
    engine.db.set_project_void('不显示')
    fetch=Mock(side_effect=OSError('offline'))
    monkeypatch.setattr(engine,'get_episode_status',fetch)
    read=lambda: desktop_tasks(engine,None,{'已分配','不显示','已移出'})
    items=read()
    end=time.monotonic()+2
    while time.monotonic()<end and '重试' not in next(x['detail'] for x in items if x['project']=='已分配'):
        time.sleep(.01)
        items=read()
    assert {x['project'] for x in items}=={'已分配','已移出'}
    pinned=next(x for x in items if x['project']=='已分配')
    assert pinned['pinned'] and pinned['pct'] is None and '重试' in pinned['detail']
    for _ in range(6): read()
    assert fetch.call_count==1
    engine._episode_status_cache={'已分配':(time.time(),dict(ok=True,scope_limit=0,source_total=60,total=60,
                                   current_count=60,missing=[],editor_missing=[],pending_count=1))}
    pinned=next(x for x in read() if x['project']=='已分配')
    assert pinned['pct']!=100 and '写入' in pinned['detail']


def test_task_panel_unknown_progress_is_never_reported_as_zero_or_complete():
    from task_panel import task_row,hover_summary
    cv=Mock()
    task=dict(type='edit',kind='剪辑中',live=False,project='P',pct=None,total=73,detail='正在核对成片')
    task_row(cv,400,0,task)
    labels=[c.kwargs['text'] for c in cv.create_text.call_args_list]
    assert '0%' not in labels and '0/73 集' not in labels and '正在核对成片' in labels
    assert '无缺集' not in hover_summary(task)[1]
    assert '无缺集' not in hover_summary(dict(type='qa',live=True,current=3,total=8,unit='视频'))[1]
    assert '无缺集' not in hover_summary(dict(task,pct=30,current=22))[1]


def test_toggle_visibility_keeps_latest_snapshot_without_needing_fresh_progress():
    import queue, threading
    from flask import Flask
    hidden=[False]
    existing=[dict(type='edit',project=str(i),current=3,total=8,pct=37,live=False) for i in range(4)]
    state=dict(tasks=existing,mini=True,mini_pinned=False,win=Mock(),hover_tip=None)
    render=Mock()
    q=queue.Queue()
    ns=desktop('_register_quit_api','_update_task_widget','_hide_detail_tip',
               _bubble_queue=q,_task_hidden=hidden,_task_win=state,_render_mini=render,
               _task_poll_wake=threading.Event(),_task_toggle_lock=threading.Lock())
    app=Flask(__name__)
    ns['_register_quit_api'](app)
    client=app.test_client()
    toggle=lambda:client.post('/api/_self/toggle_taskcard').json['hidden']
    def draw():
        record=q.get_nowait()
        assert record[0]=='__tasks__'
        ns['_update_task_widget'](None,record[1])
    for i in range(3):
        assert toggle()
        draw()
        assert state['tasks']==existing
        state['win'].withdraw.assert_called()
        render.assert_not_called()
        if i==1:
            existing=[dict(type='edit',project='新进度',live=False,pct=10)]
            ns['_update_task_widget'](None,existing)
            render.assert_not_called()
        assert not toggle()
        draw()
        render.assert_called_once()
        assert state['tasks']==existing
        render.reset_mock()
    ns['_update_task_widget'](None,[])
    render.assert_called_once()
    assert not state['tasks']
