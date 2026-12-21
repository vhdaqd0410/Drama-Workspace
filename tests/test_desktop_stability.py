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
