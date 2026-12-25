"""桌面异常恢复边界。模拟内核通知，禁止启动真实服务或接触正式目录。"""
from contextlib import nullcontext
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

import desktop_recovery as recovery


@pytest.fixture
def watcher(monkeypatch, tmp_path):
    entry = tmp_path / "main_desktop.py"
    entry.touch()
    helper = tmp_path / "backend" / "desktop_recovery.py"
    helper.parent.mkdir()
    helper.touch()
    monkeypatch.setattr(recovery, "_ROOT", tmp_path)
    monkeypatch.setattr(recovery, "_ENTRY", entry)
    monkeypatch.setattr(recovery, "_HELPER", helper)
    monkeypatch.setattr(recovery, "__file__", str(helper))
    monkeypatch.setattr(recovery, "_stop", None)
    monkeypatch.setattr(recovery, "_disarmed", False)
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    monkeypatch.delenv("DRAMA_DESKTOP_RECOVERED", raising=False)
    monkeypatch.setattr(sys, "argv", [str(helper), "--watch", "123", "456", "789"])
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    monkeypatch.chdir(tmp_path)
    win = Mock(WAIT_OBJECT_0=0)
    win.WaitForMultipleObjects.return_value = 1
    win.GetExitCodeProcess.return_value = recovery._ACCESS_VIOLATION
    monkeypatch.setattr(recovery, "_winapi", win, raising=False)
    lib = Mock()
    monkeypatch.setattr(recovery, "_kernel", lambda: lib)
    monkeypatch.setattr(recovery, "_same_parent", Mock(return_value=True))
    monkeypatch.setattr(recovery, "_launch", Mock())
    conn = Mock(side_effect=ConnectionRefusedError())
    monkeypatch.setattr(recovery.socket, "create_connection", conn)
    lib.OpenMutexW.return_value = None
    monkeypatch.setattr(recovery.ctypes, "get_last_error", lambda: 2, raising=False)
    # 只模拟当前平台标志，不全局改写 os.name，保证在其他平台也能执行。
    env = recovery.os
    monkeypatch.setattr(recovery, "os", SimpleNamespace(name="nt", environ=env.environ,
                                                        getpid=lambda: 123, getppid=lambda: 123))
    return SimpleNamespace(win=win, kernel=lib, conn=conn, launch=recovery._launch,
                           entry=entry, helper=helper)


def test_access_violation_runs_the_entry_once_without_startup_scans(watcher, monkeypatch):
    recovery._watch()
    watcher.win.WaitForMultipleObjects.assert_called_once_with([789, 456], False)
    watcher.win.GetExitCodeProcess.assert_called_once_with(456)
    watcher.launch.assert_called_once()
    assert watcher.launch.call_args.args == ([str(watcher.entry)],)
    env = watcher.launch.call_args.kwargs["env"]
    assert env["DRAMA_CODE_UPDATE"] == env["DRAMA_DESKTOP_RECOVERED"] == "1"
    watcher.win.CloseHandle.assert_has_calls([call(456), call(789)])
    monkeypatch.setenv("DRAMA_DESKTOP_RECOVERED", "1")
    recovery._watch()
    watcher.launch.assert_called_once()
    assert not recovery.arm()


@pytest.mark.parametrize("code", [0, 1, 2, 0xC000013A, 0xC0000409, 0x8001010D])
def test_ordinary_exit_and_other_errors_do_not_restart(watcher, code):
    watcher.win.GetExitCodeProcess.return_value = code
    recovery._watch()
    watcher.conn.assert_not_called()
    watcher.launch.assert_not_called()


def test_explicit_stop_wins_even_on_native_error(watcher):
    watcher.win.WaitForMultipleObjects.return_value = 0
    recovery._watch()
    watcher.win.GetExitCodeProcess.assert_not_called()
    watcher.launch.assert_not_called()


@pytest.mark.parametrize("case", ["port", "mutex", "denied", "timeout", "development", "parent", "arg"])
def test_other_instance_or_uncertain_identity_blocks_recovery(watcher, case, monkeypatch):
    if case == "port":
        watcher.conn.side_effect = None
        watcher.conn.return_value = nullcontext()
    elif case == "mutex":
        watcher.kernel.OpenMutexW.return_value = 555
    elif case == "denied":
        monkeypatch.setattr(recovery.ctypes, "get_last_error", lambda: 5)
    elif case == "timeout":
        watcher.conn.side_effect = TimeoutError()
    elif case == "development":
        (watcher.entry.parent / ".drama-dev").touch()
    elif case == "parent":
        recovery._same_parent.return_value = False
    elif case == "arg":
        sys.argv.append("unexpected")
    recovery._watch()
    watcher.launch.assert_not_called()


def test_arm_uses_two_limited_inherited_handles_and_can_be_disarmed(watcher, monkeypatch):
    monkeypatch.setattr(sys.modules["__main__"], "__file__", str(watcher.entry))
    monkeypatch.setattr(sys, "argv", [str(watcher.entry), "--autostart"])
    watcher.kernel.CreateEventW.return_value = 33
    watcher.win.OpenProcess.return_value = 44
    watcher.win.DuplicateHandle.return_value = 55
    assert recovery.arm()
    assert not recovery.arm()
    watcher.win.OpenProcess.assert_called_once_with(0x101000, True, 123)
    watcher.launch.assert_called_once_with(
        ["-I", "-S", "-B", str(watcher.helper), "--watch", "123", "44", "55"], handles=(44, 55))
    recovery.disarm()
    recovery.disarm()
    watcher.kernel.SetEvent.assert_called_once_with(33)
    watcher.win.CloseHandle.assert_has_calls([call(44), call(55), call(33)])
    assert not recovery.arm()


def test_wrong_entry_and_helper_start_failure_do_not_interrupt_app(watcher, monkeypatch):
    assert not recovery.arm()
    watcher.launch.assert_not_called()
    monkeypatch.setattr(sys.modules["__main__"], "__file__", str(watcher.entry))
    monkeypatch.setattr(sys, "argv", [str(watcher.entry)])
    watcher.kernel.CreateEventW.return_value = 33
    watcher.win.OpenProcess.return_value = 44
    watcher.win.DuplicateHandle.return_value = 55
    watcher.launch.side_effect = OSError("unavailable")
    assert not recovery.arm()
    watcher.win.CloseHandle.assert_has_calls([call(44), call(55), call(33)])
    assert recovery._stop is None
