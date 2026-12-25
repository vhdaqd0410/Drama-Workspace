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
