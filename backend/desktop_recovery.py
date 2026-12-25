"""桌面版的一次性访问冲突恢复。仅在原进程存活期间等待其内核句柄。"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading

if os.name == "nt":
    import _winapi


_ROOT = Path(__file__).resolve().parents[1]
_ENTRY = _ROOT / "main_desktop.py"
_HELPER = _ROOT / "backend" / "desktop_recovery.py"
_MUTEX = "DramaWorkspace.SingleInstance.Mutex"
_PORT = 8089
_ACCESS_VIOLATION = 0xC0000005
_SYNCHRONIZE = 0x00100000
_QUERY_LIMITED = 0x1000
_lock = threading.Lock()
_stop = None
_disarmed = False


def _kernel():
    # 不改动桌面主程序和其他线程可能正在使用的 ctypes.windll 全局签名。
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, flag = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    lib.CreateEventW.argtypes = [ctypes.c_void_p, flag, flag, wintypes.LPCWSTR]
    lib.CreateEventW.restype = handle
    lib.SetEvent.argtypes = [handle]
    lib.SetEvent.restype = flag
    lib.GetProcessId.argtypes = [handle]
    lib.GetProcessId.restype = dword
    lib.QueryFullProcessImageNameW.argtypes = [handle, dword, wintypes.LPWSTR, ctypes.POINTER(dword)]
    lib.QueryFullProcessImageNameW.restype = flag
    lib.OpenMutexW.argtypes = [dword, flag, wintypes.LPCWSTR]
    lib.OpenMutexW.restype = handle
    return lib


def _installed():
    return (os.name == "nt" and os.environ.get("DRAMA_DESKTOP") == "1"
            and os.environ.get("DRAMA_DESKTOP_RECOVERED") != "1"
            and Path(sys.executable).name.lower() == "pythonw.exe"
            and not (_ROOT / ".drama-dev").exists()
            and _ENTRY.is_file() and _ENTRY.resolve() == _ENTRY
            and _HELPER.is_file() and _HELPER.resolve() == Path(__file__).resolve())


def _launch(args, *, handles=(), env=None):
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    if handles:
        startup.lpAttributeList = {"handle_list": list(handles)}
    return subprocess.Popen([sys.executable, *args], cwd=str(_ROOT), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, startupinfo=startup,
                            creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)


def arm():
    """仅由正式主入口调用。辅助进程创建失败也不影响主程序运行。"""
    global _stop
    with _lock:
        if _disarmed or _stop is not None:
            return False
        try:
            if not _installed() or Path(sys.argv[0]).resolve() != _ENTRY:
                return False
            if Path(getattr(sys.modules["__main__"], "__file__", "")).resolve() != _ENTRY:
                return False
            stop = _kernel().CreateEventW(None, True, False, None)
            if not stop:
                raise ctypes.WinError(ctypes.get_last_error())
            process = cancel = None
            try:
                # 传入真实进程句柄，避免 PID 复用。子进程无权结束主进程或设置停止事件。
                me = _winapi.GetCurrentProcess()
                process = _winapi.OpenProcess(_SYNCHRONIZE | _QUERY_LIMITED, True, os.getpid())
                cancel = _winapi.DuplicateHandle(me, stop, me, _SYNCHRONIZE, True)
                child = _launch(["-I", "-S", "-B", str(_HELPER), "--watch", str(os.getpid()),
                                 str(process), str(cancel)], handles=(process, cancel))
                _stop = stop
                print(f"[recovery] 已启用一次性异常恢复 pid={child.pid}")
                return True
            finally:
                for h in (process, cancel, stop if _stop is None else None):
                    if h:
                        _winapi.CloseHandle(h)
        except Exception as exc:
            print(f"[recovery] 辅助进程不可用，主程序继续运行: {exc}")
            return False


def disarm():
    """主动退出、重启或系统结束会话前通知辅助进程。重复调用无副作用。"""
    global _stop, _disarmed
    with _lock:
        _disarmed = True
        if _stop is not None:
            try:
                _kernel().SetEvent(_stop)
            finally:
                _winapi.CloseHandle(_stop)
                _stop = None


def _same_parent(lib, pid, process):
    if os.getppid() != pid or lib.GetProcessId(process) != pid:
        return False
    size = wintypes.DWORD(32768)
    path = ctypes.create_unicode_buffer(size.value)
    return (bool(lib.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)))
            and Path(path.value).resolve() == Path(sys.executable).resolve())


def _vacant(lib):
    # 只有明确拒绝连接且单例互斥量确实不存在才可恢复。超时、拒绝访问等均不启动。
    try:
        with socket.create_connection(("127.0.0.1", _PORT), timeout=4):
            return False
    except ConnectionRefusedError:
        pass
    except OSError:
        return False
    mutex = lib.OpenMutexW(_SYNCHRONIZE, False, _MUTEX)
    if mutex:
        _winapi.CloseHandle(mutex)
        return False
    return ctypes.get_last_error() == 2  # ERROR_FILE_NOT_FOUND


def _watch():
    if (not _installed() or Path.cwd().resolve() != _ROOT or len(sys.argv) != 5
            or sys.argv[1] != "--watch" or not all(s.isdecimal() for s in sys.argv[2:])):
        return
    pid, process, cancel = map(int, sys.argv[2:])
    lib = _kernel()
    if not _same_parent(lib, pid, process):
        return
    try:
        # 停止事件排在前面，即使两个句柄同时触发也优先退出。
        if _winapi.WaitForMultipleObjects([cancel, process], False) != _winapi.WAIT_OBJECT_0 + 1:
            return
        if _winapi.GetExitCodeProcess(process) != _ACCESS_VIOLATION:
            return
        if _vacant(lib) and _installed():
            # 不继承启动参数，不执行任何任务命令。跳过启动扫描，恢复实例不再派生辅助进程。
            env = dict(os.environ, DRAMA_DESKTOP_RECOVERED="1", DRAMA_CODE_UPDATE="1")
            _launch([str(_ENTRY)], env=env)
    finally:
        _winapi.CloseHandle(process)
        _winapi.CloseHandle(cancel)


if __name__ == "__main__":
    _watch()
