"""手动只读分秒帧。原生 WebView2 在独立进程中，不在桌面主进程加载 CLR。"""
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time

if __name__ == "__main__":  # -I 不自动搜索工作目录
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from fm_review import extract_links

INTERRUPTED = "批注读取中断，请重新刷新"
TIMEOUT = "读取超时，请检查网络或分享权限后重试"
_REVIEW = re.compile(r"https://app\.mediatrack\.cn(?::443)?/reviews/([A-Za-z0-9_-]+)/?(?:[?#].*)?")
_SOURCE = re.compile(r"https://app\.mediatrack\.cn(?::443)?/reviews/([A-Za-z0-9_-]+)(?:/[A-Za-z0-9_-]+)?/?(?:[?#].*)?")
_MEDIA = re.compile(r"\.(?:mp4|flv|mov|webm|m3u8|m4s|ts|mpd|aac|mkv|m4v|avi|mxf)(?:[?#]|$)", re.I)


def _validate(link):
    if not link or extract_links(link) != [link]:
        raise ValueError("请先保存有效的分秒帧审阅链接")


def _messages(pipe, events):
    try:
        while True:
            line = pipe.readline(8 * 1024 * 1024)
            if not line or not line.endswith(b"\n"):
                return
            event = json.loads(line)
            if isinstance(event, dict):
                events.put(event)
    except (ValueError, OSError):
        pass
    finally:
        events.put(None)


def read_share(link, progress=lambda message: None, cancelled=lambda: False):
    """仅返回整个目录核对完的结果。链接不放在命令行、任务列表或日志。"""
    _validate(link)
    if cancelled():
        raise InterruptedError
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    args = [str(exe), "-I", "-B", "-u", "-X", "utf8", str(Path(__file__).resolve())]
    child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        child.stdin.write((json.dumps(link) + "\n").encode())
        child.stdin.flush()
        events = queue.Queue()
        threading.Thread(target=_messages, args=(child.stdout, events), daemon=True).start()
        deadline, last = time.monotonic() + 1800, time.monotonic()
        while True:
            if cancelled():
                raise InterruptedError
            if time.monotonic() > deadline or time.monotonic() - last > 70:
                raise ValueError(TIMEOUT)
            try:
                event = events.get(timeout=.25)
            except queue.Empty:
                continue
            if not event:
                raise ValueError(INTERRUPTED)
            kind = event.get("kind")
            if kind == "result":
                return event.get("files")
            text = str(event.get("text", ""))[:140]
            if not text or re.search(r"://|[\r\n<>]", text):
                text = INTERRUPTED
            if kind == "progress":
                last = time.monotonic()
                progress(text)
            elif kind == "error":
                raise ValueError(text)
    finally:
        child.stdin.close()
        try:
            child.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait(timeout=3)
        child.stdout.close()


def _send(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, ensure_ascii=False), flush=True)


def _run_webview(link, sdk):
    """由 STA 线程泵送消息，不显示窗口，也不会夺走剪辑软件的焦点。"""
    from System.Drawing import Rectangle
    from System.Windows.Forms import Application, Form, Timer
    from Microsoft.Web.WebView2.Core import (
        CoreWebView2Environment, CoreWebView2EnvironmentOptions, CoreWebView2PermissionState,
        CoreWebView2WebResourceContext, CoreWebView2WebErrorStatus, CoreWebView2ProcessFailedKind)

    form = Form()
    form.ShowInTaskbar = False
    hwnd = form.Handle  # 创建不可见父窗口，始终不调用 Show
    timer = Timer()
    timer.Interval = 40
    options = CoreWebView2EnvironmentOptions()
    options.AdditionalBrowserArguments = ("--disable-background-timer-throttling --disable-renderer-backgrounding "
                                          "--disable-backgrounding-occluded-windows")
    CoreWebView2Environment.SetLoaderDllFolderPath(str(sdk / "runtimes/win-x64/native"))
    profile = Path(os.environ["LOCALAPPDATA"]) / "DramaWorkspace" / "ReviewReader"
    script = Path(__file__).with_name("fm_scan.js").read_text(encoding="utf-8")
    env = controller = core = share = result = task = None

    def fail(text):
        nonlocal result
        if not result:
            result = {"kind": "error", "text": text}

    def navigation(sender, event):
        nonlocal share
        url = str(event.Uri)
        match = _REVIEW.fullmatch(url)
        if match and (not share or share == match[1]):
            share = match[1]
        elif url != link or share:
            event.Cancel = True
            fail("未进入分秒帧审阅页面，请核对分享地址")

    def received(sender, event):
        nonlocal result
        match = _SOURCE.fullmatch(str(event.Source))
        if result or not match or match[1] != share:
            return
        try:
            data = json.loads(event.WebMessageAsJson)
            if data.get("kind") == "progress":
                _send("progress", text=data["text"])
            elif data.get("kind") in ("result", "error"):
                result = data
        except (TypeError, AttributeError, KeyError, ValueError):
            fail(INTERRUPTED)

    def loaded(sender, event):
        if _REVIEW.fullmatch(str(core.Source)):
            _send("progress", text="正在读取分享目录")
            core.ExecuteScriptAsync(script)

    def filter_media(sender, event):
        if (event.ResourceContext == CoreWebView2WebResourceContext.Media
                or _MEDIA.search(str(event.Request.Uri))):
            event.Response = env.CreateWebResourceResponse(None, 403, "Media disabled", "")

    def failed(sender, event):
        if event.ProcessFailedKind in (CoreWebView2ProcessFailedKind.RenderProcessExited,
                                       CoreWebView2ProcessFailedKind.BrowserProcessExited):
            fail(INTERRUPTED)

    def completed(sender, event):
        if not event.IsSuccess and event.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled:
            fail("审阅页面加载失败，请检查链接和网络")

    def restrict():
        for setting in ("AreDevToolsEnabled", "AreDefaultContextMenusEnabled", "AreDefaultScriptDialogsEnabled",
                        "AreBrowserAcceleratorKeysEnabled", "IsStatusBarEnabled", "IsZoomControlEnabled",
                        "AreHostObjectsAllowed", "IsPasswordAutosaveEnabled", "IsGeneralAutofillEnabled"):
            setattr(core.Settings, setting, False)
        core.IsMuted = True
        core.NewWindowRequested += lambda s, e: setattr(e, "Handled", True)
        core.DownloadStarting += lambda s, e: setattr(e, "Cancel", True)
        core.PermissionRequested += lambda s, e: setattr(e, "State", CoreWebView2PermissionState.Deny)
        core.LaunchingExternalUriScheme += lambda s, e: setattr(e, "Cancel", True)
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)
        core.WebResourceRequested += filter_media
        core.NavigationStarting += navigation
        core.ProcessFailed += failed
        core.WebMessageReceived += received
        core.DOMContentLoaded += loaded
        core.NavigationCompleted += completed

    def tick(sender, event):
        nonlocal env, controller, core, task
        if result or _parent_gone.is_set():
            Application.ExitThread()
            return
        try:
            if task is None:
                task = CoreWebView2Environment.CreateAsync(None, str(profile), options)
            elif task.IsCompleted and env is None:
                env = task.Result
                private = env.CreateCoreWebView2ControllerOptions()
                private.ProfileName = "Review"
                private.IsInPrivateModeEnabled = True
                task = env.CreateCoreWebView2ControllerAsync(hwnd, private)
            elif task.IsCompleted and controller is None:
                controller = task.Result
                controller.Bounds = Rectangle(0, 0, 1500, 1450)
                controller.IsVisible = True
                core = controller.CoreWebView2
                restrict()
                core.Navigate(link)
        except Exception as exc:
            print("Reader init:", type(exc).__name__, file=sys.stderr, flush=True)
            fail("无法启动独立审阅窗口，请检查 Edge WebView2 运行时")

    timer.Tick += tick
    timer.Start()
    try:
        Application.Run()
        if result and not _parent_gone.is_set():
            _send(**result)
    finally:
        timer.Dispose()
        if controller:
            controller.Close()
        form.Dispose()


def _child():
    import clr
    from importlib.util import find_spec
    from System.Threading import Thread, ThreadStart, ApartmentState

    link = json.loads(sys.stdin.readline(16384))
    _validate(link)
    sdk = Path(find_spec("webview").origin).parent / "lib"
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    clr.AddReference(str(sdk / "Microsoft.Web.WebView2.Core.dll"))

    def watch():
        # 父进程被关闭或点击取消时，不留下后台浏览器。
        sys.stdin.buffer.read(1)
        _parent_gone.set()

    def run():
        try:
            _run_webview(link, sdk)
        except Exception as exc:
            print("Reader:", type(exc).__name__, file=sys.stderr, flush=True)
            _send("error", text="独立审阅窗口启动失败，请检查 Edge WebView2 运行时")

    threading.Thread(target=watch, daemon=True).start()
    worker = Thread(ThreadStart(run))
    worker.SetApartmentState(ApartmentState.STA)
    worker.Start()
    worker.Join()


if __name__ == "__main__":
    _parent_gone = threading.Event()
    try:
        _child()
    except Exception:
        _send("error", text="读取器启动失败，请检查工作台的 WebView2 组件")
