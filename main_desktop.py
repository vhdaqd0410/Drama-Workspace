# -*- coding: utf-8 -*-
"""🎬 视频工作台 — 桌面端入口（PyWebView + Flask + 系统托盘）

使用方式：
  python main_desktop.py          # 开发调试（有黑窗 + 日志）
  双击 start_desktop.vbs         # 无黑窗启动
  pyinstaller --onefile --noconsole main_desktop.py  # 打包 exe

特性：
  • 系统托盘常驻 — 关闭窗口不退出，托盘右键菜单唤回
  • 任务栏 + 托盘双重入口
  • 通知事件（交付完成/失败）通过 SSE → Toast 推送
"""

import os, sys, time, threading, ctypes, traceback, re, json
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if __name__ == "__main__" and os.path.isfile(os.path.join(BASE_DIR, ".drama-dev")):
    raise SystemExit("独立开发目录禁止启动或重启正式桌面服务，请使用开发预览。")
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, os.path.join(BASE_DIR, "backend"))

# 统一版本号来源（backend/version.py）
import version as _version
APP_TITLE = _version.APP_TITLE

# 桌面版标记
os.environ["DRAMA_DESKTOP"] = "1"
os.environ["DRAMA_DESKTOP_CAN_COM"] = "1"
os.environ["DRAMA_DESKTOP_SSE"] = "1"
os.environ["DRAMA_DESKTOP_PRECHECK"] = "1"
os.environ["DRAMA_DESKTOP_NOTIFY"] = "1"
os.environ["DRAMA_DESKTOP_RETRY"] = "1"


# ============ 文件日志（带轮转，防止 desktop.log 无限膨胀）============
_LOG_PATH = os.path.join(BASE_DIR, "desktop.log")
_LOG_MAX_BYTES = 5 * 1024 * 1024   # 单个日志 5MB 触发轮转
_LOG_BACKUPS = 3                    # 保留 3 份历史（desktop.log.1 / .2 / .3）

class _FileLogger:
    """把 print/stdout 输出写入日志文件，超过阈值时轮转旧文件。"""
    def __init__(self, path):
        self.path = path
        self.f = open(path, "a", encoding="utf-8")
        self.bytes = os.path.getsize(path) if os.path.exists(path) else 0
    def _rotate(self):
        """当文件超限时，把当前文件依次滚动为 .1/.2/.3，再开新文件。"""
        try:
            self.f.close()
            for i in range(_LOG_BACKUPS, 0, -1):
                src = f"{self.path}.{i-1}" if i > 1 else self.path
                dst = f"{self.path}.{i}"
                if os.path.exists(src):
                    if os.path.exists(dst):
                        os.remove(dst)
                    os.rename(src, dst)
            self.f = open(self.path, "w", encoding="utf-8")
            self.bytes = 0
        except Exception:
            try:
                self.f = open(self.path, "a", encoding="utf-8")
            except Exception:
                pass
    def write(self, msg):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"
        self.bytes += len(line.encode("utf-8", errors="replace"))
        try:
            self.f.write(line)
            self.f.flush()
            if self.bytes >= _LOG_MAX_BYTES:
                self._rotate()
        except Exception:
            pass
    def flush(self):
        try: self.f.flush()
        except: pass
    def close(self):
        try: self.f.close()
        except: pass

_is_pythonw = "pythonw" in sys.executable.lower() or sys.executable.lower().endswith("pythonw.exe")

if _is_pythonw:
    _logger = _FileLogger(_LOG_PATH)
    sys.stdout = _logger
    sys.stderr = _logger
    print(f"=== 桌面版启动 (pythonw) ===", flush=True)
else:
    # python 调试模式也把 print 追加到日志（append 模式不覆盖历史，行缓冲保证实时）
    try:
        import io as _io
        _dbg_log = _io.TextIOWrapper(
            open(_LOG_PATH, "ab"), encoding="utf-8",
            line_buffering=True, write_through=True,
        )
        sys.stdout = _dbg_log
        sys.stderr = _dbg_log
    except Exception:
        pass
    print(f"=== 桌面版启动 (python DEBUG) ===", flush=True)


# ============ 单例锁 + 僵尸锁自愈 ============
def _port_alive(port):
    import socket
    try:
        s = socket.socket()
        s.settimeout(0.5)
        s.connect(("127.0.0.1", port))
        s.close()
        return True
    except Exception:
        return False

_MUTEX_NAME = "DramaWorkspace.SingleInstance.Mutex"
_SERVER_PORT = 8089

# 让任务栏把本进程识别为「视频工作台」而不是 pythonw（图标/分组/通知署名都用它）
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VH.Workbench")
except Exception:
    pass

_mutex = None
try:
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if _mutex and ctypes.windll.kernel32.GetLastError() == 183:
        if _port_alive(_SERVER_PORT):
            print("⚠️  已有实例在运行，正在激活...")
            try:
                hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            sys.exit(0)
        else:
            print("🔄 检测到僵尸锁，正在接管...")
            ctypes.windll.kernel32.CloseHandle(_mutex)
            _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, _MUTEX_NAME)
except Exception as e:
    print(f"⚠️  单例锁失败: {e}")


# ============ 全局引用 ============
_window_ref = [None]
_flask_app = [None]
_tray_ref = [None]

# 分秒帧内嵌窗口（软件内打开审片网页，不跳外部浏览器）
# 用独立 WebView 窗口而非 iframe：分秒帧需要登录，iframe 属于第三方上下文，
# Chrome 的 SameSite cookie 策略会把登录态挡掉；独立窗口是第一方，cookie 正常。
_fm_window_ref = [None]
_FM_ALLOW_HOSTS = ("mediatrack.cn",)


def _fm_url_allowed(url):
    """只允许分秒帧自家域名，避免通过该接口被钓鱼到任意网站。"""
    try:
        from urllib.parse import urlparse
        u = urlparse(url)
        if u.scheme not in ("https", "http"):
            return False
        host = (u.hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in _FM_ALLOW_HOSTS)
    except Exception:
        return False


def _fm_window_alive(win):
    """判断分秒帧窗口是否还活着。

    重要：用户点 × 关闭窗口后，_fm_window_ref 仍会拿着已销毁的对象。
    以前只看“ref 非空”就当成还在，结果 load_url 在死窗口上空转 ——
    接口返回成功、界面提示已打开，实际什么也没出现。
    """
    if win is None:
        return False
    try:
        # 触碰一下 native 侧，已销毁会报错
        win.get_current_url()
        return True
    except Exception:
        return False


def _on_fm_closed(*_args, **_kwargs):
    """窗口被关闭（用户点 ×）时立即释放引用，并清空上传状态。"""
    if _fm_window_ref[0] is not None:
        print("[fm] 分秒帧窗口已关闭，释放引用")
    _fm_window_ref[0] = None
    try:
        _fmup.reset()
    except Exception:
        pass


# 上传状态统一走 backend/fm_upload.py


def _fm_uploading():
    """当前是否有上传在进行（供关闭保护判断）。"""
    try:
        return _fmup.is_uploading()
    except Exception:
        return False



def _show_fm_window():
    """把分秒帧窗口唤到前台。"""
    w = _fm_window_ref[0]
    if w is None:
        return False
    try:
        if getattr(w, "minimized", False):
            w.restore()
        w.show()
        return True
    except Exception as e:
        print(f"[fm] 唤回窗口失败: {e}")
        return False


# 说明（重要，别再加回“新窗口→同窗跳转”的注入）：
#   曾尝试在分秒帧窗口每次加载后注入脚本，把 window.open / target=_blank 改成同窗跳转，
#   想阻止登录页被丢给系统浏览器。实测结论：
#     - 独立窗口原本就能正常登录（登录走同窗跳转，不靠弹窗），
#       注入反而有风险：若登录依赖 window.open + opener 回调，同窗跳转会把它弄坏。
#     - iframe 里的登录无法靠注入解决：跨域 iframe 的 window.open 会冒泡到顶层 WebView，
#       是否外跳由 pywebview 全局设置决定，而全局关掉会把主窗口 14 处 window.open 一起带走。
#   所以：登录与上传统一走独立窗口，板块里不再做 iframe 登录。


def _set_clipboard(text):
    """把文本写入 Windows 剪贴板。成功返回 True。

    坑（已踩）：64 位下 HGLOBAL 是 8 字节句柄。如果不显式声明 argtypes，
    ctypes 会按 32 位 int 传递 → GlobalLock 抛
    “OverflowError: int too long to convert” → 被 except 吞掉 → 返回 False，
    表现为页面里点“复制链接”总是失败。所以下面逐个声明签名。
    """
    try:
        import ctypes as _ct
        s = str(text or "")
        if not s:
            return False

        k32 = _ct.windll.kernel32
        u32 = _ct.windll.user32

        k32.GlobalAlloc.restype = _ct.c_void_p
        k32.GlobalAlloc.argtypes = [_ct.c_uint, _ct.c_size_t]
        k32.GlobalLock.restype = _ct.c_void_p
        k32.GlobalLock.argtypes = [_ct.c_void_p]
        k32.GlobalUnlock.restype = _ct.c_bool
        k32.GlobalUnlock.argtypes = [_ct.c_void_p]
        k32.GlobalFree.restype = _ct.c_void_p
        k32.GlobalFree.argtypes = [_ct.c_void_p]
        k32.RtlMoveMemory.restype = None
        k32.RtlMoveMemory.argtypes = [_ct.c_void_p, _ct.c_char_p, _ct.c_size_t]
        u32.OpenClipboard.restype = _ct.c_bool
        u32.OpenClipboard.argtypes = [_ct.c_void_p]
        u32.CloseClipboard.restype = _ct.c_bool
        u32.EmptyClipboard.restype = _ct.c_bool
        u32.SetClipboardData.restype = _ct.c_void_p
        u32.SetClipboardData.argtypes = [_ct.c_uint, _ct.c_void_p]

        data = s.encode("utf-16-le") + b"\x00\x00"

        # 剪贴板可能被其他程序短暂占用，重试几次
        opened = False
        for _ in range(5):
            if u32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.06)
        if not opened:
            print("[fm] 写剪贴板失败: OpenClipboard 一直被占用")
            return False

        try:
            u32.EmptyClipboard()
            h = k32.GlobalAlloc(0x0042, len(data))   # GMEM_MOVEABLE|GMEM_ZEROINIT
            if not h:
                print("[fm] 写剪贴板失败: GlobalAlloc 返回空")
                return False
            p = k32.GlobalLock(h)
            if not p:
                print("[fm] 写剪贴板失败: GlobalLock 返回空")
                k32.GlobalFree(h)
                return False
            k32.RtlMoveMemory(_ct.c_void_p(p), data, len(data))
            k32.GlobalUnlock(h)
            if not u32.SetClipboardData(13, _ct.c_void_p(h)):   # CF_UNICODETEXT
                print("[fm] 写剪贴板失败: SetClipboardData 返回空")
                k32.GlobalFree(h)
                return False
            # 成功后内存归系统所有，不能再 GlobalFree
        finally:
            u32.CloseClipboard()
        return True
    except Exception as e:
        print(f"[fm] 写剪贴板失败: {type(e).__name__} {e}")
        return False


# 分秒帧上传监控状态：上传发生在网页内部（腾讯云 COS 分片上传），
# Python 看不到网络流，只能由页面内注入的脚本 hook XHR.upload.onprogress 后回传。
# 状态与防抖逻辑放在 backend/fm_upload.py（可独立单测）。
try:
    import fm_upload as _fmup
except Exception:
    from backend import fm_upload as _fmup


def _fm_notify_upload_done(summary):
    """上传完成提醒：优先托盘气泡，退到日志。"""
    # 本机系统通知被组策略禁用、托盘气泡弹不出来，改走自绘浮窗
    try:
        _bubble_popup("📤 分秒帧上传完成",
                      summary or "视频已上传完毕",
                      project="")
        print(f"[fm] 已弹出上传完成提示: {summary}")
        return True
    except Exception as e:
        print(f"[fm] 上传完成提示失败: {e}")
    print(f"[fm] 上传完成: {summary}")
    return False


# 分秒帧上传状态（逻辑在 backend/fm_upload.py，可单测）
try:
    import fm_upload as _fmup
except Exception:
    from backend import fm_upload as _fmup


def _fm_notify_upload_done(summary):
    """上传完成提醒：优先托盘气泡，退到日志。"""
    # 本机系统通知被组策略禁用、托盘气泡弹不出来，改走自绘浮窗
    try:
        _bubble_popup("📤 分秒帧上传完成",
                      summary or "视频已上传完毕",
                      project="")
        print(f"[fm] 已弹出上传完成提示: {summary}")
        return True
    except Exception as e:
        print(f"[fm] 上传完成提示失败: {e}")
    print(f"[fm] 上传完成: {summary}")
    return False


# 分秒帧窗口当前关联的项目名（用于窗口内查分集）
_fm_project_ref = [""]


# 分秒帧链接文件（项目名 -> 审片页 URL），用于把分秒帧项目ID 反查回本地项目
_FM_LINKS_FILE = os.path.join(BASE_DIR, "data", "fenmiaozhen_links.json")


def _fm_links_index():
    """分秒帧项目ID -> 本地项目名。

    用户在分秒帧里可能跳到别的项目，那时窗口记住的项目名就不对了，
    所以按当前页 URL 里的 /projects/<id> 反查本地项目更准。
    """
    try:
        with open(_FM_LINKS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        return {}
    idx = {}
    for name, url in d.items():
        m = re.search(r"/projects/(\d+)", str(url or ""))
        if m:
            idx[m.group(1)] = name
    return idx


def _fm_links_rev(project_name):
    """本地项目名 -> 分秒帧项目ID（反查，用于回显）。"""
    try:
        with open(_FM_LINKS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        return ""
    url = str(d.get(project_name) or "")
    m = re.search(r"/projects/(\d+)", url)
    return m.group(1) if m else ""


def _fm_episodes(project_name="", fm_id=""):
    """取项目的分集→剪辑师映射，供分秒帧窗口内查询用。

    数据源与主页「查剪辑」一致：DB 的 episode_plan（{集号: 剪辑师}）。
    fm_id 优先：分秒帧里跳到别的项目时，用当前页项目ID 更准。
    """
    name = (project_name or "").strip()
    source = "project"
    fid = (fm_id or "").strip()
    if fid:
        mapped = _fm_links_index().get(fid, "")
        if mapped:
            name = mapped
            source = "fm_id"
    if not name:
        return {"ok": False, "message": "窗口未关联项目"}
    try:
        from backend.app import sync_engine as _se
        proj = _se.db.get_project(name) or {}
    except Exception as e:
        return {"ok": False, "message": "读取项目失败: %s" % e}

    import json as _json
    plan = proj.get("episode_plan") or proj.get("episodes_plan") or "{}"
    if isinstance(plan, str):
        try:
            plan = _json.loads(plan or "{}")
        except Exception:
            plan = {}
    if not isinstance(plan, dict):
        plan = {}

    items = []
    for k, v in plan.items():
        ep = str(k).strip()
        if not ep:
            continue
        ed = str(v or "").strip()
        items.append({"ep": ep, "editor": ed})

    def _ep_num(x):
        try:
            return int(x["ep"])
        except Exception:
            return 999999

    items.sort(key=_ep_num)

    return {
        "ok": True,
        "project": name,
        "fm_id": fid or _fm_links_rev(name),
        "source": source,
        "department": proj.get("department") or "",
        "custom_status": proj.get("custom_status") or "",
        "total_episodes": proj.get("total_episodes") or 0,
        "current_episodes": proj.get("current_episodes") or 0,
        "count": len(items),
        "items": items,
    }


class _FmBridge:
    """分秒帧窗口的 JS 桥（只提供给该窗口，不影响主窗口）。"""

    def get_episodes(self, project_name="", fm_id=""):
        """窗口内「分集」面板调这里拿数据。

        project_name 不传时用窗口当前关联的项目；fm_id 优先（防跳项目后错位）。
        """
        return _fm_episodes(project_name or _fm_project_ref[0], fm_id)

    def search_projects(self, keyword="", limit=30):
        """按项目名模糊搜索，供窗口内「换项目」用。

        用户不需要知道分秒帧项目ID，直接搜项目名就行。
        排序：制作中的排前面（状态非空且非已完成），已完成排后面。
        """
        try:
            from backend.app import sync_engine as _se
            rows = _se.db.get_all_projects() or []
        except Exception as e:
            return {"ok": False, "message": "读取项目失败: %s" % e}

        k = (keyword or "").strip().lower()
        try:
            limit = max(1, min(int(limit or 30), 100))
        except Exception:
            limit = 30

        def _rank(p):
            st = (p.get("custom_status") or "").strip()
            if st and st != "已完成":
                return 0          # 制作中
            if not st:
                return 1          # 未设状态
            return 2              # 已完成

        out = []
        for p in rows:
            name = p.get("name") or ""
            if not name:
                continue
            if k and k not in name.lower():
                continue
            out.append({
                "name": name,
                "department": p.get("department") or "",
                "custom_status": (p.get("custom_status") or "").strip(),
                "total_episodes": p.get("total_episodes") or 0,
                "current_episodes": p.get("current_episodes") or 0,
                "_rank": _rank(p),
            })

        out.sort(key=lambda x: (x["_rank"], x["name"]))
        for x in out:
            x.pop("_rank", None)
        return {"ok": True, "count": len(out), "items": out[:limit],
                "truncated": len(out) > limit}

    def copy_clipboard(self, text):
        """页面里点「复制链接」时调用：由 Python 写剪贴板，绕开浏览器权限限制。"""
        ok = _set_clipboard(text)
        return {"ok": bool(ok)}

    def upload_report(self, payload):
        """页面内上传进度回传（已节流）。用于进度展示、完成提醒、关闭保护。"""
        import json as _json
        try:
            d = _json.loads(payload) if isinstance(payload, str) else (payload or {})
        except Exception:
            return {"ok": False}
        return _fmup.report(d.get("active"), d.get("loaded"), d.get("total"))


_FM_INJECT_PATH = os.path.join(BASE_DIR, "static", "js", "fm-inject.js")


def _fm_inject_js():
    """读取分秒帧窗口的注入脚本（界面 + 上传监控）。

    背景：这套代码原本是三引号字符串内嵌在本文件里的，界面长起来后
    几乎没法维护，也做不了语法校验，所以抽成 static/js/fm-inject.js。
    """
    try:
        with open(_FM_INJECT_PATH, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        print(f"[fm] 读取注入脚本失败: {e}")
        return ""


def _inject_fm_toolbar(win):
    """给分秒帧窗口注入界面脚本（每次页面加载都重新注入）。

    整页刷新会重建 DOM，工具条和面板都会消失，所以绑 loaded 事件重注入；
    SPA 内部路由不刷新，注入一次就长期有效。
    """
    def _on_loaded(*_a, **_k):
        js = _fm_inject_js()
        if not js:
            return
        try:
            win.evaluate_js(js)
        except Exception as _e:
            print(f"[fm] 注入界面脚本失败: {_e}")

    try:
        win.events.loaded += _on_loaded
        return True
    except Exception as _e:
        print(f"[fm] 绑定 loaded 失败: {_e}")
        return False



def _cleanup_orphan_webview2():
    """清理父进程已退出的 msedgewebview2 残留。

    WebView2 初始化失败（CreateCoreWebView2ControllerAsync 抛 HRESULT 异常）
    最常见的原因是残留的渲染进程还占着 user data 目录。主窗口自己的进程
    父进程存在，不会被误杀；只清孤立的。
    """
    try:
        import subprocess as _sp
        ps = (
            "Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | "
            "ForEach-Object { $p=$_.ParentProcessId; "
            "if(-not (Get-Process -Id $p -ErrorAction SilentlyContinue))"
            "{ $_.ProcessId } }"
        )
        r = _sp.run(["powershell", "-NoProfile", "-Command", ps],
                    capture_output=True, text=True, timeout=20,
                    creationflags=0x08000000)
        ids = [x.strip() for x in (r.stdout or "").splitlines() if x.strip().isdigit()]
        for pid in ids:
            try:
                _sp.run(["taskkill", "/PID", pid, "/F"],
                        capture_output=True, timeout=5, creationflags=0x08000000)
            except Exception:
                pass
        if ids:
            print(f"[fm] 已清理 {len(ids)} 个孤立 WebView2 进程")
        return len(ids)
    except Exception as e:
        print(f"[fm] 清理 WebView2 残留失败: {e}")
        return 0


def _open_fm_window(url, title="分秒帧", project=""):
    """在软件内打开/切换分秒帧窗口。

    关键：pywebview 的 create_window 只在“非主线程且 GUI 已启动”时才立即创建窗口，
    Flask 请求线程正好满足，所以这个函数必须从路由（或后台线程）调用。
    project：关联的项目名，窗口内的「分集」面板靠它取数据。
    """
    if not _fm_url_allowed(url):
        print(f"[fm] 拒绝非分秒帧地址: {url}")
        return False, "只允许打开分秒帧网址"

    if project:
        _fm_project_ref[0] = project.strip()

    w = _fm_window_ref[0]
    # 关键：先校验窗口真活着，否则用户关窗后再点会“提示已打开但没窗口”
    if not _fm_window_alive(w):
        if w is not None:
            print("[fm] 记录的窗口已失效，准备重建")
        _fm_window_ref[0] = None
        w = None

    if w is not None:
        try:
            w.load_url(url)
            try:
                w.set_title(title)
            except Exception:
                pass
            _show_fm_window()
            print(f"[fm] 复用已有窗口 → {url}")
            return True, ""
        except Exception as e:
            print(f"[fm] 复用窗口失败，将重建: {e}")
            _fm_window_ref[0] = None

    try:
        import webview as _wv
        # 残留渲染进程会占住 user data 目录，导致 WebView2 初始化失败（白窗口）
        _cleanup_orphan_webview2()
        new_win = _wv.create_window(
            title=title, url=url,
            width=1280, height=860, min_size=(900, 600),
            resizable=True, text_select=True,
            js_api=_FmBridge(),   # 页面里的「复制链接」按钮走这个桥
        )
        if new_win is None:
            return False, "窗口创建被取消"
        # 绑定关闭事件：用户点 × 后自动释放，避免后续误判为“窗口仍在”
        try:
            new_win.events.closed += _on_fm_closed
        except Exception as _be:
            print(f"[fm] 绑定关闭事件失败: {_be}")

        # 上传中关闭保护：避免误点 × 把上传中断了
        def _on_fm_closing(*_a, **_k):
            try:
                if not _fm_uploading():
                    return True
            except Exception:
                return True
            try:
                res = new_win.create_confirmation_dialog(
                    "还有文件正在上传",
                    "关闭窗口会中断上传，已传的部分可能不完整。\n\n确定要关闭吗？")
                if res:
                    print("[fm] 用户确认在传输中关闭窗口")
                    return True
                print("[fm] 已取消关闭（上传进行中）")
                return False
            except Exception as _ce:
                # 弹框失败时宁可不关，避免真的把传输掐断
                print(f"[fm] 关闭确认弹框失败，已阻止关闭: {_ce}")
                return False

        try:
            new_win.events.closing += _on_fm_closing
        except Exception as _ce2:
            print(f"[fm] 绑定关闭保护失败: {_ce2}")

        # 页面内浮动工具条（复制当前链接 / 打开链接）
        _inject_fm_toolbar(new_win)
        _fm_window_ref[0] = new_win
        print(f"[fm] 已新建分秒帧窗口 → {url}")
        return True, ""
    except Exception as e:
        print(f"[fm] 创建窗口失败: {e}")
        return False, str(e)
_window_visible = [True]
# 托盘操作串行化锁：pystray 的 update_menu/notify/stop 内部会操作 Win32 菜单/托盘句柄
# （DestroyMenu/CreateMenu/Shell_NotifyIcon），且 pystray 无内部锁。若从热键线程、
# WebView 回调、通知线程等多个线程同时调用，会导致句柄竞争、菜单反复销毁重建，
# 长时间运行后托盘消息循环损坏 → 点击托盘图标无响应（卡死，重启恢复）。
# 用此锁把所有 pystray 方法调用串行化，避免跨线程数据竞争。
# 用 RLock（可重入）防止托盘回调自身重入时死锁。
_tray_lock = threading.RLock()
# 菜单刷新节流状态：update_menu() 每次都会 DestroyMenu+CreateMenu 重建 Win32 菜单句柄，
# 频繁调用（开/关窗口、按热键连续触发）是托盘卡死根源之一。用一次性定时器把短时间内的
# 多次请求合并为一次 update_menu，显著降低菜单重建频率。
_tray_update_timer = None
_tray_update_pending = False


# ============================================================
# 图标生成（Pillow 动态绘制，无外部资源依赖）
# ============================================================
def _build_tray_image(size=64):
    """优先用图标包里的官方图标；找不到再回退到自绘版本。"""
    try:
        from PIL import Image
        imgdir = os.path.join(BASE_DIR, "static", "img")
        exact = os.path.join(imgdir, "icon_%d.png" % size)
        if os.path.isfile(exact):
            return Image.open(exact).convert("RGBA")
        for cand in (256, 128, 512, 96, 64):
            p = os.path.join(imgdir, "icon_%d.png" % cand)
            if os.path.isfile(p):
                return Image.open(p).convert("RGBA").resize((size, size), Image.LANCZOS)
    except Exception as e:
        print(f"[icon] 读取图标包失败: {e}")
    return _build_tray_image_drawn(size)


def _build_tray_image_drawn(size=64):
    """（旧版自绘）渐变色底 + 白色胶片符号，作兵底用。"""
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # 圆角矩形背景（紫 → 深蓝 渐变）
        r = max(4, size // 10)
        _bg_top = (120, 70, 200, 255)
        _bg_bot = (30, 100, 220, 255)
        for y in range(size):
            t = y / max(1, size - 1)
            cr = int(_bg_top[0] * (1 - t) + _bg_bot[0] * t)
            cg = int(_bg_top[1] * (1 - t) + _bg_bot[1] * t)
            cb = int(_bg_top[2] * (1 - t) + _bg_bot[2] * t)
            draw.line([(0, y), (size, y)], fill=(cr, cg, cb, 255))

        # 圆角遮罩（PNG 透明圆角）
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=255)
        img.putalpha(mask)

        # 白色胶片主体
        fg = (255, 255, 255, 248)
        pad = int(size * 0.22)
        body_l = pad
        body_t = int(size * 0.30)
        body_r = size - pad
        body_b = int(size * 0.72)
        draw.rectangle([body_l, body_t, body_r, body_b], fill=fg)

        # 齿孔（用同一背景色在白色胶片上"挖"出孔位）
        hole_w = max(2, int(size * 0.08))
        hole_h = max(2, int(size * 0.06))
        hole_gap = max(1, int(size * 0.04))
        total_w = body_r - body_l
        n = max(2, (total_w + hole_gap) // (hole_w + hole_gap))
        total_holes_w = n * hole_w + (n - 1) * hole_gap
        start_x = body_l + (total_w - total_holes_w) // 2
        for i in range(n):
            hx = start_x + i * (hole_w + hole_gap)
            # 上排
            ht_y = body_t - hole_h - 1
            draw.rectangle(
                [hx, ht_y, hx + hole_w, body_t - 1],
                fill=_bg_top,
            )
            # 下排
            draw.rectangle(
                [hx, body_b + 1, hx + hole_w, body_b + hole_h + 1],
                fill=_bg_bot,
            )

        return img
    except Exception as e:
        print(f"[tray] 绘制图标失败: {e}")
        return None


def _build_tray_fallback_image(size=64):
    """极简 fallback：纯色方块"""
    try:
        from PIL import Image
        return Image.new("RGBA", (size, size), (50, 80, 200, 255))
    except Exception:
        return None


# ============================================================
# 托盘菜单回调
# ============================================================
def _show_window():
    """显示主窗口并置前台。

    用 pywebview 原生 restore()+show() 即可可靠显示（其内部已做 Show+Activate
    线程调度）。不叠加过多 Win32 置顶操作——SetWindowPos(TOPMOST)/模拟按键
    可能干扰窗口状态，反而导致"任务栏有图标但桌面不显示"。仅用 ShowWindow
    SW_RESTORE 确保非最小化。
    """
    w = _window_ref[0]
    if w is None:
        return
    changed = not _window_visible[0]
    try:
        w.restore()
        w.show()
        # 轻量辅助：确保窗口不是最小化状态（避免任务栏有图标但桌面不显示）
        try:
            hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        except Exception:
            pass
        _window_visible[0] = True
        print("[tray] 窗口已显示")
    except Exception as e:
        print(f"[tray] show_window 异常: {e}")
    # 可见性真正变化时才刷新菜单文案（节流合并，避免频繁重建菜单句柄）
    if changed:
        _update_tray_label()


def _hide_window():
    """隐藏主窗口到托盘"""
    w = _window_ref[0]
    if w is None:
        return
    changed = _window_visible[0]
    try:
        w.hide()
        _window_visible[0] = False
        print("[tray] 窗口已隐藏（仍在托盘运行）")
    except Exception as e:
        print(f"[tray] hide_window 异常: {e}")
    if changed:
        _update_tray_label()


# 托盘操作防抖：双击托盘图标会触发 default 菜单项两次（显示又隐藏），
# 导致用户以为"打不开"。1 秒内合并多次触发，且单击图标总是"显示窗口"。
_toggle_debounce_ts = [0.0]

def _toggle_window(icon=None, item=None):
    now = time.time()
    # 防抖：1 秒内的重复触发（双击）只执行一次
    if now - _toggle_debounce_ts[0] < 1.0:
        return
    _toggle_debounce_ts[0] = now
    # 单击托盘图标总是"显示窗口"（避免双击/误触把已显示的窗口又藏起来）
    _show_window()
    # 注意：这里是托盘菜单回调（托盘线程内），不要在回调里立刻重建菜单，
    # 否则可能销毁正在显示的菜单。文案刷新交给节流版 _update_tray_label
    #（由 _show_window/_hide_window 的调用方在其他线程触发，1 秒延迟合并）。


def _open_data_dir(icon=None, item=None):
    path = os.path.join(BASE_DIR, "backend")
    if os.path.isdir(path):
        try:
            os.startfile(path)
        except Exception:
            pass


def _open_log(icon=None, item=None):
    if os.path.isfile(_LOG_PATH):
        try:
            os.startfile(_LOG_PATH)
        except Exception:
            pass
    else:
        try:
            os.startfile(BASE_DIR)
        except Exception:
            pass


def _open_config(icon=None, item=None):
    cfg = os.path.join(BASE_DIR, "backend", "config.yaml")
    if os.path.isfile(cfg):
        try:
            os.startfile(cfg)
        except Exception:
            pass


def _do_quit_tray(icon=None, item=None):
    print("[tray] 用户请求退出...")
    # 先停止托盘（避免回调卡死）；用 _tray_lock 串行化 stop
    try:
        if _tray_ref[0] is not None:
            with _tray_lock:
                _tray_ref[0].stop()
    except Exception:
        pass
    _tray_ref[0] = None
    # 再关窗口
    threading.Thread(target=_do_quit, daemon=True).start()


def _do_quit():
    time.sleep(0.2)
    try:
        w = _window_ref[0]
        if w is not None:
            print("  → window.destroy()")
            w.destroy()
    except Exception as e:
        print(f"  → window.destroy 异常: {e}")
    time.sleep(2)
    if _mutex:
        try:
            ctypes.windll.kernel32.CloseHandle(_mutex)
        except Exception:
            pass
    print("  → 退出进程")
    os._exit(0)


def _do_restart_tray(icon=None, item=None):
    """托盘菜单「重启软件」：先停止托盘与窗口，再重新拉起 main_desktop.py。"""
    print("[tray] 用户请求重启软件...")
    try:
        if _tray_ref[0] is not None:
            with _tray_lock:
                _tray_ref[0].stop()
    except Exception:
        pass
    _tray_ref[0] = None
    threading.Thread(target=_do_restart, daemon=True).start()


def _do_restart():
    """后台执行：优雅关闭窗口后，用 pythonw 重新拉起 main_desktop.py。"""
    try:
        w = _window_ref[0]
        if w is not None:
            print("  → window.destroy()")
            w.destroy()
    except Exception as e:
        print(f"  → window.destroy 异常: {e}")
    # 等待端口释放（让旧进程完全退出）
    time.sleep(2)

    _spawn = sys.executable
    # 优先用 pythonw（无黑窗）
    _pw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.exists(_pw):
        _spawn = _pw
    _script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main_desktop.py")
    try:
        import subprocess as _sub
        _sub.Popen([_spawn, _script],
                   cwd=os.path.dirname(_script),
                   creationflags=getattr(_sub, "CREATE_NO_WINDOW", 0))
        print("  → 已重新拉起 main_desktop.py")
    except Exception as e:
        print(f"  → 重新启动失败: {e}")

    if _mutex:
        try:
            ctypes.windll.kernel32.CloseHandle(_mutex)
        except Exception:
            pass
    os._exit(0)


# ============================================================
# 托盘菜单
# 说明：pystray 的 MenuItem 支持 callable 属性（text/visible/enabled），
# 会在菜单显示时动态求值。因此「隐藏/显示」文案用 callable 动态生成，
# 菜单只需构建一次，无需在每次点击时重建，避免反复 update_menu 导致
# 托盘线程与 Win32 句柄竞争而卡死/无响应。
# ============================================================
def _clear_click_through(icon=None, item=None):
    """解除鼠标穿透：清掉任务卡/浮层窗口的 WS_EX_TRANSPARENT。"""
    try:
        import ctypes
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x20
        targets = []
        for key in ("win", "hover_tip"):
            w = _task_win.get(key)
            if w is not None:
                try:
                    h = int(w.winfo_id())
                    parent = ctypes.windll.user32.GetParent(h)
                    targets.append(parent or h)
                except Exception:
                    pass
        # 兜底：本进程所有可见顶层窗口都清一遍
        try:
            pid = os.getpid()
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def _cb(hwnd, _l):
                try:
                    wpid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                    if wpid.value == pid and user32.IsWindowVisible(hwnd):
                        targets.append(int(hwnd))
                except Exception:
                    pass
                return True
            user32.EnumWindows(EnumProc(_cb), 0)
        except Exception:
            pass

        n = 0
        for hwnd in set(targets):
            try:
                style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                if style & WS_EX_TRANSPARENT:
                    ctypes.windll.user32.SetWindowLongW(
                        hwnd, GWL_EXSTYLE, style & ~WS_EX_TRANSPARENT)
                    n += 1
            except Exception:
                pass
        _task_win["click_through"] = False
        print(f"[tasks] 已解除鼠标穿透，处理窗口 {n} 个")
        try:
            _bubble_popup("已解除鼠标穿透", "浮窗现在可以正常点击了")
        except Exception:
            pass
    except Exception as e:
        print(f"[tasks] 解除穿透失败: {e}")


def _reset_task_widget(icon=None, item=None):
    """把任务卡恢复到可交互的默认状态（解除穿透 + 取消最小化 + 显示）。"""
    _clear_click_through()
    try:
        _task_hidden[0] = False
        _task_win["mini"] = False
        _task_win["mini_pinned"] = False
        _task_win["click_through"] = False
        _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [], 0, "", None, "", None))
        print("[tasks] 任务卡已重置为可交互状态")
    except Exception as e:
        print(f"[tasks] 重置任务卡失败: {e}")


def _build_menu(visible=True):
    import pystray
    # text 用 callable 动态求值（保留，虽单击已固定为显示，但菜单仍可提示状态）
    toggle_item = pystray.MenuItem(
        lambda item: "🔍 显示主窗口（单击托盘图标亦可）",
        _toggle_window,
        default=True,
    )
    return pystray.Menu(
        pystray.MenuItem(
            APP_TITLE,
            None, enabled=False,
        ),
        pystray.Menu.SEPARATOR,
        # —— 快速操作 ——
        toggle_item,
        pystray.MenuItem("🔄 立即刷新项目", lambda i, it: _trigger_api("scan")),
        pystray.MenuItem("📦 同步交付日期", _tray_sync_delivery),
        pystray.Menu.SEPARATOR,
        # —— 功能跳转 ——
        pystray.MenuItem("📊 数据洞察", _tray_go_insights),
        pystray.MenuItem("📅 交付日历", _tray_go_delivery),
        pystray.MenuItem("📌 全局待办", _tray_go_todos),
        pystray.MenuItem("🔔 通知中心", _tray_go_notifications),
        pystray.Menu.SEPARATOR,
        # —— 打开资源 ——
        pystray.MenuItem("📂 打开数据目录", _open_data_dir),
        pystray.MenuItem("📋 查看日志", _open_log),
        pystray.MenuItem("⚙️ 打开配置文件", _open_config),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("🖱 解除鼠标穿透", _clear_click_through),
        pystray.MenuItem("🧩 重置桌面浮窗", _reset_task_widget),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("🔄 重启软件", _do_restart_tray),
        pystray.MenuItem("🚪 退出", _do_quit_tray),
    )


# ============================================================
# 托盘菜单刷新
# 说明：菜单文案采用 pystray 的 callable 动态 text，绑定 _window_visible，
# 菜单在显示时自动求值最新文案，因此无需在每次点击时重建整个菜单。
# 这里仅触发一次 update_menu() 让托盘线程重绘（幂等、不阻塞），彻底
# 避免旧实现“tray.menu= 自动 update_menu() + 又显式 update_menu()”
# 导致的菜单重复重建与 Win32 句柄竞争、卡死/无响应。
# ============================================================
def _update_tray_label():
    """请求托盘刷新菜单文案（节流合并版）。

    update_menu() 内部会 DestroyMenu + CreateMenu 重建整个 Win32 菜单句柄，
    从非托盘线程调用（热键线程/WebView回调）会与托盘消息循环竞争，频繁调用
    是托盘卡死（点击无响应）的根本原因之一。

    这里用一次性定时器做节流：1 秒内的多次请求合并为一次 update_menu，
    大幅降低菜单重建频率。文案（动态 text）短暂滞后不影响功能，仅影响
    「隐藏/显示」的文字显示。
    """
    global _tray_update_timer, _tray_update_pending
    if _tray_update_pending:
        return  # 已有待执行的刷新，合并本次请求
    _tray_update_pending = True

    def _do_update():
        global _tray_update_pending
        _tray_update_pending = False
        tray = _tray_ref[0]
        if tray is None:
            return
        try:
            with _tray_lock:
                if hasattr(tray, "update_menu"):
                    tray.update_menu()
        except Exception as e:
            print(f"[tray] 更新菜单文案失败: {e}")

    try:
        _tray_update_timer = threading.Timer(1.0, _do_update)
        _tray_update_timer.daemon = True
        _tray_update_timer.start()
    except Exception as e:
        print(f"[tray] 菜单刷新调度失败: {e}")
        _tray_update_pending = False


def _trigger_api(action):
    """通过 HTTP 请求调 Flask API"""
    try:
        import urllib.request
        key = _api_secret()
        headers = {"X-API-KEY": key} if key else {}
        if action == "scan":
            req = urllib.request.Request(
                f"http://127.0.0.1:{_SERVER_PORT}/api/scan",
                method="POST", headers=headers)
            urllib.request.urlopen(req, timeout=3)
        elif action == "sync_delivery":
            req = urllib.request.Request(
                f"http://127.0.0.1:{_SERVER_PORT}/api/insights/sync_delivery_dates",
                method="POST", headers=headers)
            urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print(f"[tray] trigger_api {action} 失败: {e}")


def _trigger_js(js_code):
    """显示窗口（若隐藏）并在前端执行 JS，用于托盘菜单跳转功能。"""
    if not _window_visible[0]:
        _show_window()  # 内部按可见性变化触发节流菜单刷新
    try:
        w = _window_ref[0]
        if w is not None and hasattr(w, "evaluate_js"):
            w.evaluate_js(js_code)
    except Exception as e:
        print(f"[tray] evaluate_js 失败: {e}")


def _tray_go_insights(icon=None, item=None):
    _trigger_js("try{openInsightsDialog()}catch(e){}")


def _tray_go_todos(icon=None, item=None):
    _trigger_js("try{openTaskBoard()}catch(e){}")


def _tray_go_notifications(icon=None, item=None):
    _trigger_js("try{openNotifications()}catch(e){}")


def _tray_go_delivery(icon=None, item=None):
    # 交付日历在数据洞察里，直接打开并切到日历
    _trigger_js("try{openInsightsDialog()}catch(e){}")


def _tray_sync_delivery(icon=None, item=None):
    _trigger_api("sync_delivery")
    try:
        w = _window_ref[0]
        if w is not None and hasattr(w, "evaluate_js"):
            w.evaluate_js("try{loadInsightsCalendar()}catch(e){}")
    except Exception as e:
        print(f"[tray] 刷新日历失败: {e}")


# ============================================================
# 启动设置（开机自启关联）：读取 min_to_tray / auto_scan 并应用
# ============================================================
def _api_secret():
    """从 backend/config.yaml 读取 api_secret（用于本机 HTTP 鉴权）。"""
    try:
        import yaml as _y
        cfg_path = os.path.join(BASE_DIR, "backend", "config.yaml")
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = _y.safe_load(f) or {}
        return (cfg.get("web", {}) or {}).get("api_secret", "") or ""
    except Exception:
        return ""


def _read_startup_settings():
    """读取 /api/settings 中的启动行为，返回 (min_to_tray, auto_scan)。"""
    key = _api_secret()
    try:
        import urllib.request, json as _j
        req = urllib.request.Request(
            f"http://127.0.0.1:{_SERVER_PORT}/api/settings",
            headers={"X-API-KEY": key} if key else {})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = _j.loads(resp.read().decode("utf-8", "ignore"))
        s = (data.get("settings") or {}) if data.get("ok") else {}
        min_tray = str(s.get("min_to_tray", "") or "") in ("1", "true", "True")
        auto_scan = str(s.get("auto_scan", "") or "") in ("1", "true", "True")
        return min_tray, auto_scan
    except Exception as e:
        print(f"[startup] 读取启动设置失败: {e}")
        return False, False


def _apply_startup_settings():
    """仅开机 --autostart 允许按偏好隐藏窗口。更新后启动跳过首次扫描和预热。"""
    min_tray, auto_scan = _read_startup_settings()
    _is_autostart = "--autostart" in sys.argv
    print(f"[startup] 启动行为 → 最小化到托盘: {min_tray} "
          f"(本次是开机自启: {_is_autostart}), 自动扫描: {auto_scan}")
    # 自动扫描：等服务与界面就绪后延迟触发，避免阻塞首屏
    if auto_scan and os.environ.get("DRAMA_CODE_UPDATE") != "1":
        def _scan():
            time.sleep(6)
            print("[startup] 按设置自动扫描 NAS...")
            _trigger_api("scan")
        threading.Thread(target=_scan, daemon=True).start()

    # 剪辑师视图预热：该接口要逐个项目扫 NAS 成片目录，首次要十几秒，
    # 用户点开只看到「加载剪辑师视图...」。启动后后台先跑一遍把缓存填满，
    # 之后打开就是 0.2 秒。
    def _warm_editor():
        time.sleep(4)
        try:
            import urllib.request
            key = _api_secret()
            headers = {"X-API-KEY": key} if key else {}
            req = urllib.request.Request(
                f"http://127.0.0.1:{_SERVER_PORT}/api/editor/view?scope=active", headers=headers)
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=300) as r:
                r.read()
            print(f"[startup] 剪辑师视图缓存预热完成（{time.time()-t0:.1f}s）")
        except Exception as e:
            print(f"[startup] 剪辑师视图预热失败: {e}")
    if os.environ.pop("DRAMA_CODE_UPDATE", "") != "1":
        threading.Thread(target=_warm_editor, daemon=True).start()
    # 最小化到托盘：仅开机自启时执行（延迟到窗口创建完成后）
    if min_tray and _is_autostart:
        def _min():
            time.sleep(2)
            _hide_window()  # 内部按可见性变化触发节流菜单刷新
            print("[startup] 已按设置最小化到托盘（开机自启）")
        threading.Thread(target=_min, daemon=True).start()
    elif min_tray:
        print("[startup] 本次为手动启动/重启，保持窗口显示（不隐藏到托盘）")


# ============================================================
# 全局热键：即使窗口隐藏到托盘，按快捷键也能唤回窗口
# 支持在设置界面自定义（wakeup_shortcut），未配置则用默认候选
# ============================================================
_MOD_ALT = 0x0001
_MOD_CTRL = 0x0002
_MOD_SHIFT = 0x0004

# 键名 → 虚拟键码（覆盖常用键）
_VK_MAP = {
    'a': 0x41, 'b': 0x42, 'c': 0x43, 'd': 0x44, 'e': 0x45, 'f': 0x46,
    'g': 0x47, 'h': 0x48, 'i': 0x49, 'j': 0x4A, 'k': 0x4B, 'l': 0x4C,
    'm': 0x4D, 'n': 0x4E, 'o': 0x4F, 'p': 0x50, 'q': 0x51, 'r': 0x52,
    's': 0x53, 't': 0x54, 'u': 0x55, 'v': 0x56, 'w': 0x57, 'x': 0x58,
    'y': 0x59, 'z': 0x5A,
    '0': 0x30, '1': 0x31, '2': 0x32, '3': 0x33, '4': 0x34,
    '5': 0x35, '6': 0x36, '7': 0x37, '8': 0x38, '9': 0x39,
    'space': 0x20, 'enter': 0x0D, 'esc': 0x1B, 'tab': 0x09,
    'f1': 0x70, 'f2': 0x71, 'f3': 0x72, 'f4': 0x73, 'f5': 0x74,
    'f6': 0x75, 'f7': 0x76, 'f8': 0x77, 'f9': 0x78, 'f10': 0x79,
    'f11': 0x7A, 'f12': 0x7B,
}

# 默认候选热键组合（Ctrl+Alt 常被系统/输入法占用，按优先级尝试）
_HOTKEY_CANDIDATES = [
    ("Ctrl+Shift+B", _MOD_CTRL | _MOD_SHIFT, 0x42),
    ("Ctrl+Shift+G", _MOD_CTRL | _MOD_SHIFT, 0x47),
    ("Alt+Shift+B", _MOD_ALT | _MOD_SHIFT, 0x42),
    ("Alt+G", _MOD_ALT, 0x47),
    ("Ctrl+Alt+W", _MOD_ALT | _MOD_CTRL, 0x57),
]


def _parse_hotkey_str(s):
    """把 'ctrl+shift+b' 解析为 (label, mod, vk)。失败返回 None。"""
    s = (s or "").strip().lower()
    if not s:
        return None
    parts = [p.strip() for p in s.split('+') if p.strip()]
    if not parts:
        return None
    mod = 0
    modifiers = []
    key_part = None
    for p in parts:
        if p in ('ctrl', 'control'):
            mod |= _MOD_CTRL
            modifiers.append('Ctrl')
        elif p == 'alt':
            mod |= _MOD_ALT
            modifiers.append('Alt')
        elif p == 'shift':
            mod |= _MOD_SHIFT
            modifiers.append('Shift')
        else:
            key_part = p
    if key_part is None or key_part not in _VK_MAP:
        return None
    vk = _VK_MAP[key_part]
    label = '+'.join(modifiers + [key_part.upper()])
    return (label, mod, vk)


def _read_shortcut(setting_key):
    """从数据库读取用户配置的快捷键。"""
    try:
        import sqlite3 as _sq
        _db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "data", "workbench.db")
        conn = _sq.connect(_db_path, timeout=3)
        try:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key=?", (setting_key,)
            ).fetchone()
            return row[0] if row else ''
        finally:
            conn.close()
    except Exception:
        return ''


def _register_one_hotkey(user32, hotkey_id, cfg_key, candidates, what):
    """注册一个全局热键。返回 (label, mod, vk) 或 None。"""
    user_cfg = _read_shortcut(cfg_key)
    parsed = _parse_hotkey_str(user_cfg)
    lst = [parsed] if parsed else candidates
    for label, mod, vk in lst:
        if user32.RegisterHotKey(None, hotkey_id, mod, vk):
            return (label, mod, vk)
    return None


def _run_global_hotkey():
    """后台线程：注册两个系统级全局热键（唤醒窗口 + 全局搜索）。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        # 热键 ID
        HOTKEY_ID_WAKE = 0x5E11
        HOTKEY_ID_SEARCH = 0x5E12
        HOTKEY_ID_FM = 0x5E13

        # 全局唤醒热键（配置 wakeup_shortcut，否则默认候选）
        wake = _register_one_hotkey(user32, HOTKEY_ID_WAKE, 'wakeup_shortcut',
                                    _HOTKEY_CANDIDATES, '唤醒窗口')
        if wake:
            print(f"[hotkey] 全局唤醒热键已注册: {wake[0]}")
        else:
            print("[hotkey] 全局唤醒热键注册失败（可能被占用）")

        # 全局搜索热键（配置 global_search_shortcut，否则默认 Ctrl+Alt+S）
        search_candidates = [
            ("Ctrl+Alt+S", _MOD_ALT | _MOD_CTRL, 0x53),   # S
            ("Ctrl+Shift+S", _MOD_CTRL | _MOD_SHIFT, 0x53),
            ("Ctrl+Alt+P", _MOD_ALT | _MOD_CTRL, 0x50),   # P
            ("Ctrl+Shift+P", _MOD_CTRL | _MOD_SHIFT, 0x50),
            ("Alt+F", _MOD_ALT, 0x46),                     # F
        ]
        search = _register_one_hotkey(user32, HOTKEY_ID_SEARCH, 'global_search_shortcut',
                                      search_candidates, '全局搜索')
        if search:
            print(f"[hotkey] 全局搜索热键已注册: {search[0]}")
        else:
            print("[hotkey] 全局搜索热键注册失败（可能被占用）")

        # 分秒帧窗口热键（配置 fenmiaozhen_shortcut，否则默认候选）
        fm_candidates = [
            ("Ctrl+Alt+F", _MOD_ALT | _MOD_CTRL, 0x46),   # F
            ("Ctrl+Shift+F", _MOD_CTRL | _MOD_SHIFT, 0x46),
            ("Ctrl+Alt+M", _MOD_ALT | _MOD_CTRL, 0x4D),   # M
            ("Alt+F2", _MOD_ALT, 0x71),                    # F2
        ]
        fmhk = _register_one_hotkey(user32, HOTKEY_ID_FM, 'fenmiaozhen_shortcut',
                                    fm_candidates, '分秒帧窗口')
        if fmhk:
            print(f"[hotkey] 分秒帧窗口热键已注册: {fmhk[0]}")
        else:
            print("[hotkey] 分秒帧窗口热键注册失败（可能被占用）")

        # 最小消息循环，等待 WM_HOTKEY
        msg = wintypes.MSG()
        WM_HOTKEY = 0x0312
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_HOTKEY:
                wparam = msg.wParam
                if wparam == HOTKEY_ID_WAKE and wake:
                    print(f"[hotkey] {wake[0]} 按下，唤回窗口")
                    try:
                        _show_window()  # 内部按可见性变化触发节流菜单刷新
                    except Exception:
                        pass
                elif wparam == HOTKEY_ID_SEARCH and search:
                    print(f"[hotkey] {search[0]} 按下，唤起全局搜索")
                    try:
                        _trigger_global_search()
                    except Exception:
                        pass
                elif wparam == HOTKEY_ID_FM and fmhk:
                    print(f"[hotkey] {fmhk[0]} 按下，打开分秒帧窗口")
                    try:
                        _trigger_fm_window()
                    except Exception:
                        pass
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        print(f"[hotkey] 全局热键线程异常: {e}")


def _trigger_fm_window():
    """全局快捷键：打开/唤回分秒帧窗口。

    已开着就只唤回，不重新 load_url —— 否则会把用户正在看的项目页跳回首页。
    """
    try:
        w = _fm_window_ref[0]
        if _fm_window_alive(w):
            _show_fm_window()
            print("[fm] 快捷键唤回已有分秒帧窗口")
            return
        ok, msg = _open_fm_window("https://app.mediatrack.cn/", "分秒帧")
        if ok:
            print("[fm] 快捷键已打开分秒帧窗口")
        else:
            print(f"[fm] 快捷键打开失败: {msg}")
    except Exception as e:
        print(f"[fm] 快捷键异常: {e}")


def _trigger_global_search():
    """按下全局搜索热键：确保窗口显示，并通知前端打开搜索框。"""
    try:
        # 先确保窗口显示（后台/托盘时唤回）；内部按可见性变化触发节流菜单刷新
        try:
            _show_window()
        except Exception:
            pass
        # 通过 HTTP 调用后端接口，发布 SSE 事件给前端
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{_SERVER_PORT}/api/_self/global_search",
            method="POST")
        urllib.request.urlopen(req, timeout=3)
    except Exception as e:
        print(f"[hotkey] 触发全局搜索失败: {e}")


# ============================================================
# 托盘启动（daemon 线程，独立于 WebView 主线程）
# ============================================================
def _set_app_icon():
    """把主窗口（标题栏 + 任务栏）的图标换成图标包里的 app.ico。"""
    try:
        import ctypes
        ico = os.path.join(BASE_DIR, "static", "img", "app.ico")
        if not os.path.isfile(ico):
            print("[icon] 找不到 app.ico，跳过窗口图标")
            return
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            print("[icon] 未找到主窗口，跳过窗口图标")
            return
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x10
        WM_SETICON = 0x80
        for size, which in ((32, 1), (16, 0), (256, 1)):
            h = user32.LoadImageW(None, ico, IMAGE_ICON, size, size, LR_LOADFROMFILE)
            if h:
                user32.SendMessageW(hwnd, WM_SETICON, which, h)
        print("[icon] 窗口图标已设置")
    except Exception as e:
        print(f"[icon] 设置窗口图标失败: {e}")


def _run_tray():
    try:
        import pystray
    except ImportError:
        print("[tray] pystray 未安装，跳过托盘")
        return

    img = _build_tray_image(64)
    if img is None:
        img = _build_tray_fallback_image(64)

    menu = _build_menu()
    tray = pystray.Icon(
        "drama_workspace",
        img,
        APP_TITLE,
        menu,
    )
    _tray_ref[0] = tray
    print("[tray] 托盘已启动")

    try:
        tray.run()
    except Exception as e:
        print(f"[tray] 托盘异常: {e}")


# ============================================================
# 自绘浮窗通知（不依赖系统通知）
# 本机 Windows 通知中心被组策略禁用过，pystray 的 balloon 弹不出来。
# 改为：1) 系统提示用独立 PowerShell 进程发原生 toast（崩也崩不到主进程）
#       2) 自绘浮窗用【单线程 + 队列】，所有 Tk 操作在同一个线程里，
#          避免多线程反复创建 Tk 触发 OS 级「中断点已到达」(STATUS_BREAKPOINT)。
# ============================================================
import queue as _queue

_bubble_queue = _queue.Queue()
_bubble_worker_started = [False]
_bubble_start_lock = threading.Lock()
_bubble_root = [None]

# 浮窗样式表（设置里可选）
_BUBBLE_STYLES = {
    # 浅色渐变（按状态变色）+ 大图标 + 左侧竖条，最接近系统通知质感
    "light": {
        "label": "浅色渐变", "w": 420, "h": 108, "radius": 14,
        "icon_size": 50,
        "bg": (255, 255, 255, 255), "border": None,
        "glow": None,
        "fg": (28, 28, 30, 255), "sub": (110, 112, 120, 255), "dim": (168, 170, 176, 255),
        "title": 14, "body": 11, "bar": 3,
        "theme_light": True,
    },
    # 深色 + 左上极光光晕
    "luminous": {
        "label": "极光深卡", "w": 402, "h": 104, "radius": 16,
        "icon_size": 46,
        "bg": (23, 24, 29, 255), "border": (255, 255, 255, 20),
        "glow": (88, 112, 255, 78), "glow2": (150, 78, 255, 44),
        "fg": (255, 255, 255, 255), "sub": (142, 148, 163, 255), "dim": (95, 101, 112, 255),
        "title": 13.5, "body": 10.5, "bar": 2, "dot": True, "side": False,
    },
    # 白瓷卡片
    "porcelain": {
        "label": "瓷白卡片", "w": 398, "h": 100, "radius": 14,
        "icon_size": 46,
        "bg": (255, 255, 255, 255), "border": (233, 233, 238, 255),
        "glow": None,
        "fg": (28, 28, 30, 255), "sub": (129, 129, 136, 255), "dim": (166, 166, 172, 255),
        "title": 13.5, "body": 10.5, "bar": 2, "dot": True, "side": False,
    },
    # 黑曜石：垂直渐变
    "onyx": {
        "label": "黑曜石", "w": 390, "h": 100, "radius": 14,
        "icon_size": 42,
        "bg": (16, 16, 20, 255), "border": (38, 38, 46, 255),
        "grad": ((26, 26, 32), (10, 10, 13)),
        "glow": None,
        "fg": (255, 255, 255, 255), "sub": (134, 134, 143, 255), "dim": (86, 86, 94, 255),
        "title": 13.5, "body": 10.5, "bar": 2, "dot": False, "side": True,
    },
    # 石板灰：最克制
    "slate": {
        "label": "石板极简", "w": 378, "h": 92, "radius": 12,
        "icon_size": 36,
        "bg": (46, 48, 55, 255), "border": (62, 65, 74, 255),
        "glow": None,
        "fg": (240, 241, 243, 255), "sub": (141, 147, 157, 255), "dim": (100, 106, 116, 255),
        "title": 13, "body": 10, "bar": 2, "dot": False, "side": True,
    },
    "jade": {
        "label": "青瓷", "layout": "jade", "w": 398, "h": 86, "radius": 14, "bar": 2,
        "bg": (246, 253, 251), "border": "#b2d9cf", "tag": "#dfeeea",
        "fg": "#112f2c", "sub": "#45625e", "accent": "#087862",
    },
    "midnight": {
        "label": "深海", "layout": "midnight", "w": 416, "h": 96, "radius": 18, "bar": 2,
        "bg": (19, 31, 52), "border": "#3c5378", "tag": "#263e5f",
        "fg": "#f1f6ff", "sub": "#c2d4ed", "accent": "#88caff",
    },
    "sand": {
        "label": "暖砂", "layout": "sand", "w": 400, "h": 105, "radius": 12, "bar": 2,
        "bg": (255, 249, 238), "border": "#e9d2af", "tag": "#f1e6d6",
        "fg": "#382812", "sub": "#675943", "accent": "#98591d",
    },
}

_FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
_FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"

_EMOJI_RE = __import__("re").compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF\u2190-\u21FF]")


def _strip_emoji(s):
    """标题里的 emoji 在 Pillow 下会渲染成方块，直接剔掉。"""
    return _EMOJI_RE.sub("", str(s or "")).strip()


def _bubble_style(name=None):
    st = "light"
    try:
        cfg = _load_sound_cfg()
        st = cfg.get("style") or "light"
    except Exception:
        st = "light"
    if name and name in _BUBBLE_STYLES:
        st = name
    if st not in _BUBBLE_STYLES:
        st = "light"
    return st, _BUBBLE_STYLES[st]


def _jump_to_project(project):
    """点浮窗：唤回主窗口并跳到对应项目卡片高亮。"""
    if not project:
        return
    try:
        import urllib.request
        import urllib.parse
        url = ("http://127.0.0.1:%d/api/_self/jump?project=%s"
               % (_SERVER_PORT, urllib.parse.quote(project)))
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=8).read(),
                         daemon=True).start()
        print(f"[bubble] 跳转到项目: {project}")
    except Exception as e:
        print(f"[bubble] 跳转失败: {e}")


# ============================================================
# 正在进行的任务：悬浮任务卡（A） + 任务栏进度（C）
# ============================================================
_task_win = {"win": None, "canvas": None, "rows": [], "tasks": [], "drag": None,
             "mini": False, "alpha": 0.96, "click_through": False,
             "hover_tip": None, "hover_proj": None, "detail": {}, "mini_pinned": False,
             "width": 320, "started_mini": False, "hint": "", "flyout_pinned": False}
_task_hidden = [False]     # 用户手动隐藏任务卡
_tb_state = {"obj": None, "failed": False}


def _find_main_hwnd():
    """找主窗口句柄：优先用 pywebview 的原生句柄，失败再枚举窗口标题。"""
    # 1) pywebview 原生句柄（最可靠）
    try:
        w = _window_ref[0]
        if w is not None:
            nat = getattr(w, "native", None)
            if nat is not None:
                h = getattr(nat, "Handle", None)
                if h is not None:
                    try:
                        v = int(h.ToInt64())
                    except Exception:
                        v = int(h)
                    if v:
                        return v
    except Exception:
        pass

    # 2) 用 pywin32 枚举本进程窗口（比 ctypes 枚举更稳）
    try:
        import win32gui
        import win32process
        pid = os.getpid()
        acc = []

        def _cb(hwnd, _l):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                _t, wpid = win32process.GetWindowThreadProcessId(hwnd)
                if wpid != pid:
                    return True
                rect = win32gui.GetWindowRect(hwnd)
                ww = rect[2] - rect[0]
                hh = rect[3] - rect[1]
                acc.append((ww * hh, hwnd, win32gui.GetWindowText(hwnd), ww, hh))
            except Exception:
                pass
            return True

        win32gui.EnumWindows(_cb, None)
        if acc:
            acc.sort(reverse=True)
            big = [x for x in acc if x[3] >= 600 and x[4] >= 400]
            if big:
                return int(big[0][1])
            if not _tb_state.get("dumped2"):
                _tb_state["dumped2"] = True
                print("[taskbar] 本进程窗口: %s" % [(x[2], x[3], x[4]) for x in acc[:8]])
    except Exception as _e:
        if not _tb_state.get("warned2"):
            _tb_state["warned2"] = True
            print(f"[taskbar] pywin32 枚举失败: {_e}")

    # 3) 回退：FindWindowW 精确匹配
    try:
        import ctypes
        hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
        if hwnd:
            return int(hwnd)
    except Exception:
        pass

    # 4) 回退：枚举可见顶层窗口，标题包含关键字
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, lparam):
            try:
                n = user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    title = buf.value or ""
                    if "视频工作台" in title and user32.IsWindowVisible(hwnd):
                        found.append(hwnd)
                        return False
            except Exception:
                pass
            return True

        user32.EnumWindows(EnumProc(_cb), 0)
        if found:
            return int(found[0])
        if not _tb_state.get("dumped"):
            _tb_state["dumped"] = True
            titles = []

            def _cb2(hwnd, lparam):
                try:
                    n2 = user32.GetWindowTextLengthW(hwnd)
                    if n2 > 0 and user32.IsWindowVisible(hwnd):
                        b2 = ctypes.create_unicode_buffer(n2 + 1)
                        user32.GetWindowTextW(hwnd, b2, n2 + 1)
                        titles.append(b2.value)
                except Exception:
                    pass
                return True

            user32.EnumWindows(EnumProc(_cb2), 0)
            print("[taskbar] 可见窗口标题: %s" % titles[:12])
    except Exception:
        pass
    return 0


def _taskbar_progress(pct):
    """任务栏按钮进度：pct=None 清除，0-100 设置。"""
    try:
        hwnd = _find_main_hwnd()
        if not hwnd:
            if not _tb_state.get("warned"):
                _tb_state["warned"] = True
                print("[taskbar] 未找到主窗口，暂不显示任务栏进度")
            return
        if _tb_state["obj"] is None and not _tb_state["failed"]:
            try:
                import win32com.client
                obj = win32com.client.Dispatch("TaskbarList.TaskbarList")
                obj.HrInit()
                _tb_state["obj"] = obj
                print("[taskbar] 任务栏进度已就绪")
            except Exception as e:
                print(f"[taskbar] 初始化失败: {e}")
                _tb_state["failed"] = True
                return
        obj = _tb_state["obj"]
        if obj is None:
            return
        if pct is None:
            obj.SetProgressState(hwnd, 0)      # NOPROGRESS
            if not _tb_state.get("cleared"):
                _tb_state["cleared"] = True
                _tb_state.pop("shown", None)
        else:
            obj.SetProgressState(hwnd, 2)      # NORMAL
            obj.SetProgressValue(hwnd, int(max(0, min(100, pct))), 100)
            if not _tb_state.get("shown"):
                _tb_state["shown"] = True
                print(f"[taskbar] 任务栏进度已生效: {int(pct)}%")
    except Exception as e:
        print(f"[taskbar] 设置进度失败: {e}")


def _truncate(text, n):
    s = str(text or "")
    return s if len(s) <= n else s[:n] + "…"


def _hide_task_card():
    _task_hidden[0] = True
    w = _task_win.get("win")
    if w is not None:
        try:
            w.withdraw()
        except Exception:
            pass


def _compress_ranges(nums):
    """[52,53,54,58] → '52-54、58'"""
    try:
        arr = sorted(set(int(x) for x in nums))
    except Exception:
        return ""
    if not arr:
        return ""
    out = []
    s = p = arr[0]
    for n in arr[1:]:
        if n == p + 1:
            p = n
        else:
            out.append((s, p))
            s = p = n
    out.append((s, p))
    return "、".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in out)


def _fetch_detail_async(project):
    """后台拉一次项目详情（force），回来后刷新任务卡。"""
    try:
        import urllib.request
        import urllib.parse
        key = _api_secret()
        headers = {"X-API-KEY": key} if key else {}
        url = ("http://127.0.0.1:%d/api/project/%s/episodes_status"
               % (_SERVER_PORT, urllib.parse.quote(project)))
        req = urllib.request.Request(url, headers=headers)

        def _go():
            import json as _j
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    d = _j.loads(r.read().decode("utf-8", "replace"))
                if d and d.get("ok"):
                    _task_win["detail"][project] = d
                    _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [],
                                       0, "", None, ""))
            except Exception as e:
                print(f"[tasks] 详情刷新失败: {e}")
        threading.Thread(target=_go, daemon=True).start()
    except Exception as e:
        print(f"[tasks] 详情请求失败: {e}")


def _hide_detail_tip():
    """卡内展开方案下不再需要独立浮层，保留空实现供旧调用点使用。"""
    tip = _task_win.get("hover_tip")
    if tip is not None:
        try:
            tip.destroy()
        except Exception:
            pass
        _task_win["hover_tip"] = None


def _show_detail_tip(root, project, item):
    """悬停：在卡片左侧弹出完整项目名 + 集数详情（自动先刷新一次）。"""
    import tkinter as tk

    tip = _task_win.get("hover_tip")
    win = _task_win.get("win")
    if win is None:
        return
    if tip is None:
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg="#0b0d0e")
        try:
            tip.attributes("-alpha", 0.97)
        except Exception:
            pass
        # 让浮层不接受鼠标（否则鼠标移到浮层上会被判成离开卡片 → 闪烁）
        try:
            import ctypes
            hwnd = int(tip.winfo_id())
            parent = ctypes.windll.user32.GetParent(hwnd)
            if parent:
                hwnd = parent
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            ctypes.windll.user32.SetWindowLongW(hwnd, -20,
                                                style | 0x80000 | 0x20)
        except Exception as e:
            print(f"[tasks] 浮层穿透设置失败: {e}")
        _task_win["hover_tip"] = tip

    cv = getattr(tip, "_cv", None)
    if cv is None:
        cv = tk.Canvas(tip, bg="#0b0d0e", highlightthickness=0)
        cv.pack()
        tip._cv = cv

    # 触发一次强制刷新（同一项目 10 秒内不重复刷），回来后重绘
    import time as _tm
    _ts_map = _task_win.setdefault("detail_ts", {})
    if _tm.time() - _ts_map.get(project, 0) > 10:
        _ts_map[project] = _tm.time()
        try:
            import urllib.request
            import urllib.parse
            key = _api_secret()
            headers = {"X-API-KEY": key} if key else {}
            url = ("http://127.0.0.1:%d/api/project/%s/episodes_status?force=1"
                   % (_SERVER_PORT, urllib.parse.quote(project)))
            req = urllib.request.Request(url, headers=headers)

            def _fetch():
                import json as _j
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        d = _j.loads(r.read().decode("utf-8", "replace"))
                    if d and d.get("ok"):
                        _task_win["detail"][project] = d
                        _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [],
                                           0, "", None, "", None))
                except Exception as e:
                    print(f"[tasks] 悬停刷新失败: {e}")
            threading.Thread(target=_fetch, daemon=True).start()
        except Exception:
            pass

    d = _task_win["detail"].get(project) or {}
    cur = int(d.get("current_count") or item.get("current") or 0)
    tot = int(d.get("total") or item.get("total") or 0)
    missing = d.get("missing") or []
    pend = int(d.get("pending_count") or 0)

    # 缺集按人分组（和项目卡片一致：人名 + 集数区间）
    by_ed = {}
    for x in (d.get("editor_missing") or []):
        ed = str(x.get("editor") or "").strip() or "未分配"
        by_ed.setdefault(ed, []).append(x.get("episode"))
    rows = []
    for ed, eps in by_ed.items():
        rows.append((ed, _compress_ranges(eps), len(eps)))
    rows.sort(key=lambda r: (-r[2], r[0]))

    W = 320
    PAD = 12
    n_rows = min(len(rows), 6)
    H = PAD * 2 + 24 + 22 + 20 + n_rows * 19 + (20 if pend else 0) + 10

    cv.configure(width=W, height=H)
    cv.delete("all")
    cv.create_rectangle(0, 0, W, H, fill="#1b1d23", outline="#33363f")

    y = PAD + 10
    name = str(project)
    cv.create_text(PAD, y, text=(name if len(name) <= 42 else name[:42] + "…"),
                   fill="#eef0f4", anchor="w",
                   font=("Microsoft YaHei UI", 9, "bold"))
    y += 24
    cv.create_text(PAD, y, text="已完成 %d / %d 集  ·  %d%%" % (
        cur, tot, int(cur * 100 / max(1, tot))), fill="#8b90a0", anchor="w",
                   font=("Microsoft YaHei UI", 8))
    y += 22
    if rows:
        cv.create_text(PAD, y, text="缺集：", fill="#ff9f0a", anchor="w",
                       font=("Microsoft YaHei UI", 8, "bold"))
        y += 19
        for ed, rg, cnt in rows[:6]:
            line = "%s  %s" % (ed, rg)
            if len(line) > 40:
                line = line[:40] + "…"
            cv.create_text(PAD + 8, y, text=line, fill="#c9ccd4", anchor="w",
                           font=("Microsoft YaHei UI", 8))
            y += 19
        if len(rows) > 6:
            cv.create_text(PAD + 8, y, text="…共 %d 位剪辑师有缺集" % len(rows),
                           fill="#6b7280", anchor="w",
                           font=("Microsoft YaHei UI", 8))
            y += 19
    else:
        cv.create_text(PAD, y, text="✓ 无缺集", fill="#34c759", anchor="w",
                       font=("Microsoft YaHei UI", 8, "bold"))
        y += 20
    if pend:
        cv.create_text(PAD, y, text="输出中  %d 个文件" % pend, fill="#5f8f85", anchor="w",
                       font=("Microsoft YaHei UI", 8))

    # 定位：按卡片在屏幕的左右位置自动选方向
    try:
        wx, wy = win.winfo_x(), win.winfo_y()
        ww = win.winfo_width()
        sw = tip.winfo_screenwidth()
        if (wx + ww / 2.0) > (sw / 2.0):
            tx = max(8, wx - W - 10)          # 在右半屏 → 左侧展开
        else:
            tx = min(sw - W - 8, wx + ww + 10)  # 在左半屏 → 右侧展开
        ty = wy
        tip.geometry("%dx%d+%d+%d" % (W, H, tx, ty))
        tip.deiconify()
        tip.lift()
    except Exception as e:
        print(f"[tasks] 详情浮层定位失败: {e}")


def _expand_from_mini(root, pin=False):
    """从最小化恢复完整卡片；pin=True 表示双击固定展开。"""
    _hide_detail_tip()          # 先清掉可能残留的浮层
    if pin:
        _task_win["mini_pinned"] = True
    _task_win["mini"] = False
    try:
        _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [], 0, "", None, "", None))
    except Exception:
        pass


def _mini_flyout_side():
    """根据图标在屏幕的左右位置，决定浮层展开方向。"""
    try:
        win = _task_win.get("win")
        sw = win.winfo_screenwidth()
        wx = win.winfo_x()
        ww = win.winfo_width()
        if (wx + ww / 2.0) > (sw / 2.0):
            return "left"
        return "right"
    except Exception:
        return "left"


def _schedule_flyout_hide(root, ms=2000):
    """安排列表在 ms 毫秒后自动收起（重复调用会重置计时）。"""
    try:
        _tm = _task_win.get("flyout_timer")
        if _tm is not None:
            try:
                root.after_cancel(_tm)
            except Exception:
                pass

        def _do():
            _task_win["flyout_timer"] = None
            _task_win["flyout_pinned"] = False
            _hide_mini_flyout()

        _task_win["flyout_timer"] = root.after(int(ms), _do)
    except Exception:
        pass


def _hide_mini_flyout():
    """收起最小化悬停列表。"""
    tip = _task_win.get("hover_tip")
    if tip is not None:
        try:
            tip.withdraw()
        except Exception:
            pass


def _show_mini_flyout(root, pin=False):
    """最小化悬停/右键：在图标旁弹出任务列表；pin=True 时常驻并可点击跳转。"""
    import tkinter as tk

    items = _task_win.get("tasks") or []
    win = _task_win.get("win")
    if not items or win is None:
        return
    if pin:
        _task_win["flyout_pinned"] = True

    TR = "#0b0d0e"
    tip = _task_win.get("hover_tip")
    if tip is None:
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=TR)
        try:
            tip.attributes("-transparentcolor", TR)
        except Exception:
            pass
        cv0 = tk.Canvas(tip, bg=TR, highlightthickness=0)
        cv0.pack()
        tip._cv = cv0
        _task_win["hover_tip"] = tip

    cv = tip._cv
    W, ROW, PAD = 330, 40, 14
    _hover = _task_win.get("hover_proj")
    row_heights = []
    for _it in items:
        _nm = _it.get("project")
        if _hover and _hover == _nm:
            _d = (_task_win.get("detail") or {}).get(_nm) or {}
            _by = {}
            for _x in (_d.get("editor_missing") or []):
                _ed = str(_x.get("editor") or "").strip() or "未分配"
                _by.setdefault(_ed, []).append(_x.get("episode"))
            _chars = max(8, int((W - PAD * 2 - 8) / 12))
            _nl = max(1, (len(str(_nm)) + _chars - 1) // _chars)
            row_heights.append(ROW + _nl * 17 + 20 + min(len(_by), 4) * 17)
        else:
            row_heights.append(ROW)
    H = PAD * 2 + 22 + sum(row_heights)

    cv.configure(width=W, height=H)
    cv.delete("all")
    cv.create_rectangle(1, 1, W - 1, H - 1, fill="#17181d", outline="#33363f")
    _fh = str(_task_win.get("flyout_hint") or "")
    cv.create_text(PAD, PAD,
                   text=(_fh if _fh else ("进行中 %d 项" % len(items))),
                   fill=("#8bd68b" if _fh else "#eef0f4"), anchor="w",
                   font=("Microsoft YaHei UI", 9, "bold"))
    # 右上角刷新按钮
    cv.create_text(W - PAD - 6, PAD, text="↻", fill="#5ac8fa", anchor="e",
                   font=("Segoe UI Symbol", 13))

    def _flyout_refresh(_e):
        try:
            for _it in items:
                _fetch_detail_async(_it.get("project") or "")
            # 列表内反馈：标题短暂变成“已刷新 N 个项目”
            _task_win["flyout_hint"] = "已刷新 %d 个项目" % len(items)
            _show_mini_flyout(root, pin=True)

            def _clear():
                _task_win["flyout_hint"] = ""
                try:
                    _show_mini_flyout(root, pin=True)
                except Exception:
                    pass
            try:
                tip.after(2000, _clear)
            except Exception:
                pass
        except Exception as e:
            print(f"[tasks] 列表刷新失败: {e}")

    try:
        cv.tag_bind("__rf__", "<Button-1>", _flyout_refresh)
    except Exception:
        pass

    COLOR = {"qa": "#ff9f0a", "deliver": "#0a84ff",
             "watch": "#8b8ff5", "edit": "#8b8ff5", "sync": "#30d158"}
    _cur = PAD + 22
    for i, it in enumerate(items):
        y0 = _cur
        _cur += row_heights[i]
        col = COLOR.get(it.get("type") or "", "#30d158")
        cv.create_oval(PAD, y0 + 6, PAD + 8, y0 + 14, fill=col, outline="")
        cv.create_text(PAD + 14, y0 + 10, text=str(it.get("kind") or ""),
                       fill=col, anchor="w",
                       font=("Microsoft YaHei UI", 8, "bold"))
        nm = str(it.get("project") or "")
        cv.create_text(PAD + 54, y0 + 10,
                       text=(nm if len(nm) <= 22 else nm[:22] + "…"),
                       fill="#c9ccd4", anchor="w",
                       font=("Microsoft YaHei UI", 8))
        if it.get("type") in ("watch", "edit"):
            right = "%d/%d 集" % (int(it.get("current") or 0), int(it.get("total") or 0))
        else:
            right = "%d%%" % int(it.get("pct") or 0)
        cv.create_text(W - PAD, y0 + 10, text=right, fill="#8b90a0", anchor="e",
                       font=("Microsoft YaHei UI", 8))
        bx0, bx1 = PAD, W - PAD
        cv.create_rectangle(bx0, y0 + 20, bx1, y0 + 23, fill="#2a2c34", outline="")
        pctv = int(it.get("pct") or 0)
        if pctv > 0:
            cv.create_rectangle(bx0, y0 + 20, bx0 + int((bx1 - bx0) * pctv / 100.0),
                                y0 + 23, fill=col, outline="")

        # 悬停展开：完整项目名 + 已完成 + 缺集（人名 + 区间）
        if _hover and _hover == it.get("project"):
            _d = (_task_win.get("detail") or {}).get(_hover) or {}
            _cur2 = int(_d.get("current_count") or it.get("current") or 0)
            _tot2 = int(_d.get("total") or it.get("total") or 0)
            _by2 = {}
            for _x in (_d.get("editor_missing") or []):
                _ed = str(_x.get("editor") or "").strip() or "未分配"
                _by2.setdefault(_ed, []).append(_x.get("episode"))
            _rows2 = sorted(((_ed, _compress_ranges(_eps), len(_eps))
                             for _ed, _eps in _by2.items()),
                            key=lambda r: (-r[2], r[0]))
            _yy = y0 + 30
            _ni = cv.create_text(PAD, _yy, text=str(_hover), fill="#ffffff",
                                 anchor="nw", width=W - PAD * 2,
                                 font=("Microsoft YaHei UI", 9, "bold"))
            _bb = cv.bbox(_ni)
            _yy = (_bb[3] if _bb else _yy + 17) + 4
            cv.create_text(PAD, _yy, text="✓ 已完成 %d / %d 集" % (_cur2, _tot2),
                           fill="#8bd68b", anchor="nw",
                           font=("Microsoft YaHei UI", 8))
            _yy += 17
            if _rows2:
                for _ed, _rg, _cnt in _rows2[:4]:
                    cv.create_text(PAD, _yy, text="缺 %s  %s" % (_ed, _rg),
                                   fill="#ff9f0a", anchor="nw",
                                   font=("Microsoft YaHei UI", 8))
                    _yy += 17
            else:
                cv.create_text(PAD, _yy, text="无缺集", fill="#6b7280", anchor="nw",
                               font=("Microsoft YaHei UI", 8))

    # 点击某一行 → 跳转该项目并高亮（与浮窗点击逻辑一致）
    def _row_at_fly(y):
        _acc = PAD + 22
        for _i, _hh in enumerate(row_heights):
            if _acc <= y < _acc + _hh:
                return _i
            _acc += _hh
        return -1

    def _row_click(_e):
        # 右上角刷新按钮
        if _e.y <= PAD + 16 and _e.x >= W - PAD - 34:
            _flyout_refresh(_e)
            return
        _idx = _row_at_fly(_e.y)
        if 0 <= _idx < len(items):
            _proj = items[_idx].get("project") or ""
            _task_win["flyout_pinned"] = False
            _t2 = _task_win.get("flyout_timer")
            if _t2 is not None:
                try:
                    tip.after_cancel(_t2)
                except Exception:
                    pass
                _task_win["flyout_timer"] = None
            _hide_mini_flyout()
            if _proj:
                _jump_to_project(_proj)
    def _fly_motion(e):
        try:
            _idx = _row_at_fly(e.y)
            _nm = items[_idx].get("project") if 0 <= _idx < len(items) else None
            if _nm == _task_win.get("hover_proj"):
                return
            _task_win["hover_proj"] = _nm
            if _nm:
                import time as _tm2
                _ts2 = _task_win.setdefault("detail_ts", {})
                if _tm2.time() - _ts2.get(_nm, 0) > 10:
                    _ts2[_nm] = _tm2.time()
                    _fetch_detail_async(_nm)
                _schedule_flyout_hide(root, 6000)   # 悬停时延长，别中途收起
            _show_mini_flyout(root, pin=True)
        except Exception:
            pass

    try:
        cv.bind("<Button-1>", _row_click)
        cv.bind("<Motion>", _fly_motion)
    except Exception:
        pass

    try:
        tip.update_idletasks()
        wx, wy, ww = win.winfo_x(), win.winfo_y(), win.winfo_width()
        sw = tip.winfo_screenwidth()
        if (wx + ww / 2.0) > (sw / 2.0):
            tx = max(8, wx - W - 10)
        else:
            tx = min(sw - W - 8, wx + ww + 10)
        ty = max(8, wy - H // 3)
        tip.geometry("%dx%d+%d+%d" % (W, H, tx, ty))
        tip.deiconify()
        tip.lift()
    except Exception as e:
        print(f"[tasks] 悬停列表定位失败: {e}")


def _mini_hover(root, entering):
    """最小化时悬停弹出任务列表（图标保留）；双击才永久展开。"""
    if _task_win.get("mini_pinned"):
        return
    if entering:
        _show_mini_flyout(root, pin=True)
        _schedule_flyout_hide(root, 2000)
    else:
        # 离开不立即收，留给 2 秒定时器（期间仍可点击项目）
        _schedule_flyout_hide(root, 2000)


def _render_mini(root):
    """最小化：缩成 56x56 应用图标（右下角显示任务数），双击展开。"""
    import tkinter as tk
    win = _task_win.get("win")
    cv = _task_win.get("canvas")
    if win is None or cv is None:
        return
    n = len(_task_win.get("tasks") or [])
    W = 56
    try:
        win.geometry("%dx%d+%d+%d" % (W, W, win.winfo_x(), win.winfo_y()))
    except Exception:
        pass
    TR = "#0b0d0e"
    try:
        win.attributes("-alpha", 1.0)
        win.configure(bg=TR)
        win.attributes("-transparentcolor", TR)
        win.update_idletasks()
    except Exception as e:
        print(f"[tasks] 最小化透明设置失败: {e}")
    cv.configure(width=W, height=W, bg=TR)
    cv.delete("all")
    # 用图标包里的应用图标
    photo = None
    try:
        from PIL import Image, ImageTk
        p = os.path.join(BASE_DIR, "static", "img", "icon_64.png")
        if os.path.isfile(p):
            im = Image.open(p).convert("RGBA").resize((40, 40), Image.LANCZOS)
            photo = ImageTk.PhotoImage(im)
            cv.create_image(W / 2, W / 2 - 2, image=photo)
            cv._mini_icon = photo      # 防 GC
    except Exception as e:
        print(f"[tasks] 最小化图标加载失败: {e}")
    if photo is None:
        cv.create_text(W / 2, W / 2 - 4, text="🎬", font=("Segoe UI Emoji", 20))
    # 任务数角标
    if n > 0:
        cv.create_oval(W - 20, W - 20, W - 4, W - 4, fill="#8b8ff5", outline="")
        cv.create_text(W - 12, W - 12, text=str(n), fill="#ffffff",
                       font=("Microsoft YaHei UI", 8, "bold"))

    try:
        win.deiconify()
        win.lift()
    except Exception:
        pass

    # 悬停弹出列表（图标保留）/ 双击永久展开
    try:
        cv.bind("<Enter>", lambda e: _mini_hover(root, True))
        cv.bind("<Leave>", lambda e: _mini_hover(root, False))
        cv.bind("<Double-Button-1>", lambda e: _expand_from_mini(root, pin=True))
        # 右键：沿用主卡那份菜单（置顶/穿透/透明度/最小化/刷新/隐藏）
        def _mini_menu(e):
            try:
                _task_win["build_menu"]()
                _task_win["menu"].tk_popup(e.x_root, e.y_root)
            except Exception as _me:
                print(f"[tasks] 最小化菜单失败: {_me}")
        cv.bind("<Button-3>", _mini_menu)
    except Exception:
        pass


def _update_task_widget(root, tasks):
    """刷新悬浮任务卡；无任务时隐藏。"""
    import tkinter as tk

    if tasks:
        _task_win["tasks"] = list(tasks)
    if _task_win.get("mini") and tasks and not _task_win.get("mini_pinned"):
        # 最小化但鼠标悬停时临时展开（离开收回）；mini_pinned=True 表示双击固定展开
        _render_mini(root)
        return

    win = _task_win["win"]
    if not tasks:
        if win is not None:
            try:
                win.withdraw()
            except Exception:
                pass
        _hide_detail_tip()
        return

    W = int(_task_win.get("width") or 320)
    ROW_H = 36
    HEAD_H = 30
    PAD = 10

    # 悬停行展开：该行加高显示完整名 + 集数 + 缺集（人名+区间）
    hover = _task_win.get("hover_proj")
    row_heights = []
    for _it in tasks:
        _nm = _it.get("project")
        if hover and hover == _nm:
            _d = (_task_win.get("detail") or {}).get(_nm) or {}
            _by = {}
            for _x in (_d.get("editor_missing") or []):
                _ed = str(_x.get("editor") or "").strip() or "未分配"
                _by.setdefault(_ed, []).append(_x.get("episode"))
            # 完整项目名可能换行，按可用宽度估算行数
            _chars = max(8, int((W - PAD * 2 - 8) / 12))
            _nl = max(1, (len(str(_nm)) + _chars - 1) // _chars)
            _extra = _nl * 18 + 6 + 20 + (min(len(_by), 5) * 18 if _by else 18)
            row_heights.append(ROW_H + _extra)
        else:
            row_heights.append(ROW_H)
    H = HEAD_H + PAD + sum(row_heights) + PAD

    if win is None:
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#0b0d0e")
        try:
            win.attributes("-alpha", 0.96)
        except Exception:
            pass
        _task_win["win"] = win
        _task_win["canvas"] = tk.Canvas(win, bg="#0b0d0e", highlightthickness=0)
        _task_win["canvas"].pack()
        cv = _task_win["canvas"]

        def _press(e):
            _task_win["drag"] = (e.x_root, e.y_root,
                                 win.winfo_x(), win.winfo_y())

        def _move(e):
            d = _task_win["drag"]
            if not d:
                return
            dx = e.x_root - d[0]
            dy = e.y_root - d[1]
            try:
                win.geometry("+%d+%d" % (d[2] + dx, d[3] + dy))
            except Exception:
                pass

        def _release(e):
            was_drag = _task_win["drag"]
            _task_win["drag"] = None
            if not was_drag:
                return
            moved = abs(e.x_root - was_drag[0]) + abs(e.y_root - was_drag[1])
            if moved > 6:
                return
            # 先判断是否点在标题栏右上角的三个快捷图标上
            try:
                _ix0 = W - PAD - 24 * 3 - 8
                if e.x >= _ix0 and e.x <= W - PAD and e.y <= HEAD_H:
                    _k = int((e.x - _ix0) // 24)
                    _act = ("refresh", "top", "mini")[_k] if 0 <= _k <= 2 else ""
                    _items = _task_win.get("tasks") or []
                    if _act == "refresh":
                        _n = 0
                        for _it in _items:
                            _fetch_detail_async(_it.get("project") or "")
                            _n += 1
                        _task_win["hint"] = "已刷新 %d 个项目" % _n
                        _bubble_queue.put(("__tasks__", _items, 0, "", None, ""))
                        try:
                            root.after(2500, lambda: (_task_win.__setitem__("hint", ""),
                                                      _bubble_queue.put(("__tasks__",
                                                                         _task_win.get("tasks") or [],
                                                                         0, "", None, ""))))
                        except Exception:
                            pass
                    elif _act == "top":
                        try:
                            cur = bool(win.attributes("-topmost"))
                            win.attributes("-topmost", not cur)
                            _task_win["hint"] = "已置顶" if (not cur) else "已取消置顶"
                        except Exception:
                            pass
                        _bubble_queue.put(("__tasks__", _items, 0, "", None, ""))
                        try:
                            root.after(2500, lambda: (_task_win.__setitem__("hint", ""),
                                                      _bubble_queue.put(("__tasks__",
                                                                         _task_win.get("tasks") or [],
                                                                         0, "", None, ""))))
                        except Exception:
                            pass
                    elif _act == "mini":
                        _task_win["mini"] = True
                        _task_win["mini_pinned"] = False
                        _bubble_queue.put(("__tasks__", _items, 0, "", None, ""))
                    return
            except Exception:
                pass
            # 点击：判断落在哪一行
            cy = e.y - (HEAD_H + PAD)
            idx = int(cy // ROW_H)
            items = _task_win["tasks"]
            if 0 <= idx < len(items):
                it = items[idx]
                proj = it.get("project") or ""
                tab = it.get("tab") or "dashboard"
                if proj:
                    _jump_to_project(proj)
                else:
                    _goto_tab(tab)

        cv.bind("<Button-1>", _press)
        cv.bind("<B1-Motion>", _move)
        cv.bind("<ButtonRelease-1>", _release)

        def _cursor_total():
            return HEAD_H + PAD + sum(row_heights)

        def _row_at(y):
            """按可变行高反查鼠标在第几行。"""
            acc = HEAD_H + PAD
            for i, hh in enumerate(row_heights):
                if acc <= y < acc + hh:
                    return i
                acc += hh
            return -1

        def _motion(e):
            try:
                # 标题栏图标悬停提示
                _ix0 = W - PAD - 24 * 3 - 8
                if e.y <= HEAD_H and e.x >= _ix0:
                    _k = int((e.x - _ix0) // 24)
                    _tips = ("刷新全部项目数据", "切换窗口置顶", "最小化为图标")
                    _nh = _tips[_k] if 0 <= _k <= 2 else ""
                    if _task_win.get("hint") != _nh:
                        _task_win["hint"] = _nh
                        _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [],
                                           0, "", None, "", None))
                    return
                if _task_win.get("hint"):
                    _task_win["hint"] = ""
                    _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [],
                                       0, "", None, ""))
                items = _task_win.get("tasks") or []
                idx = _row_at(e.y)
                nm = items[idx].get("project") if 0 <= idx < len(items) else None
                if nm == _task_win.get("hover_proj"):
                    return
                _task_win["hover_proj"] = nm
                if nm:
                    # 拉一次该项目详情（10 秒内不重复）
                    import time as _tm
                    _ts = _task_win.setdefault("detail_ts", {})
                    if _tm.time() - _ts.get(nm, 0) > 10:
                        _ts[nm] = _tm.time()
                        _fetch_detail_async(nm)
                _bubble_queue.put(("__tasks__", items, 0, "", None, ""))
            except Exception:
                pass

        def _leave(_e=None):
            _hide_detail_tip()
            _task_win["hover_proj"] = None

        cv.bind("<Motion>", _motion)
        cv.bind("<Leave>", _leave)

    cv = _task_win["canvas"]

    # 首次显示默认用图标形态：先正常渲染建立窗口，随后自动转成图标
    if not _task_win.get("started_mini"):
        _task_win["started_mini"] = True
        _task_win["mini"] = True
        try:
            root.after(400, lambda: _render_mini(root))
        except Exception:
            pass

    # ---- 右键菜单（只建一次）----
    if not _task_win.get("menu_ready"):
        _task_win["menu_ready"] = True
        menu = tk.Menu(win, tearoff=0)
        _task_win["menu"] = menu

        def _toggle_top():
            try:
                cur = bool(win.attributes("-topmost"))
                win.attributes("-topmost", not cur)
                print(f"[tasks] 置顶: {not cur}")
            except Exception:
                pass

        def _toggle_clickthrough():
            try:
                import ctypes
                hwnd = int(win.winfo_id())
                parent = ctypes.windll.user32.GetParent(hwnd)
                if parent:
                    hwnd = parent
                GWL_EXSTYLE = -20
                WS_EX_LAYERED = 0x80000
                WS_EX_TRANSPARENT = 0x20
                style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                on = not _task_win.get("click_through")
                if on:
                    style |= (WS_EX_LAYERED | WS_EX_TRANSPARENT)
                else:
                    style &= ~WS_EX_TRANSPARENT
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
                _task_win["click_through"] = on
                print(f"[tasks] 鼠标穿透: {'开' if on else '关'}")
            except Exception as e:
                print(f"[tasks] 穿透切换失败: {e}")

        def _set_width(v):
            _task_win["width"] = int(v)
            try:
                _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [],
                                   0, "", None, ""))
            except Exception:
                pass

        def _set_alpha(v):
            try:
                win.attributes("-alpha", v)
                _task_win["alpha"] = v
                print(f"[tasks] 透明度: {int(v*100)}%")
            except Exception:
                pass

        def _toggle_mini():
            _task_win["mini"] = not _task_win.get("mini")
            _task_win["mini_pinned"] = False
            try:
                _bubble_queue.put(("__tasks__", _task_win.get("tasks") or [], 0, "", None, "", None))
            except Exception:
                pass

        def _refresh_progress():
            try:
                import urllib.request
                key = _api_secret()
                headers = {"X-API-KEY": key} if key else {}
                req = urllib.request.Request(
                    "http://127.0.0.1:%d/api/monitored/refresh" % _SERVER_PORT,
                    method="POST", headers=headers)
                threading.Thread(target=lambda: urllib.request.urlopen(req, timeout=40).read(),
                                 daemon=True).start()
                print("[tasks] 已请求刷新项目进度")
            except Exception as e:
                print(f"[tasks] 刷新失败: {e}")

        def _build_menu():
            try:
                menu.delete(0, "end")
                top = bool(win.attributes("-topmost"))
                menu.add_command(label=("✓ " if top else "   ") + "置顶显示", command=_toggle_top)
                ct = _task_win.get("click_through")
                menu.add_command(label=("✓ " if ct else "   ") + "鼠标穿透", command=_toggle_clickthrough)
                sub = tk.Menu(menu, tearoff=0)
                cur_a = _task_win.get("alpha", 0.96)
                for pct, label in ((1.0, "100%"), (0.9, "90%"), (0.8, "80%"),
                                   (0.7, "70%"), (0.5, "50%")):
                    mark = "✓ " if abs(cur_a - pct) < 0.02 else "   "
                    sub.add_command(label=mark + label, command=lambda v=pct: _set_alpha(v))
                menu.add_cascade(label="透明度", menu=sub)
                menu.add_command(label="展开" if _task_win.get("mini") else "最小化为图标",
                                 command=_toggle_mini)
                menu.add_separator()
                menu.add_command(label="刷新项目进度", command=_refresh_progress)
                menu.add_command(label="隐藏浮窗", command=_hide_task_card)
            except Exception as e:
                print(f"[tasks] 菜单构建失败: {e}")

        def _show_menu(e):
            _build_menu()
            try:
                menu.tk_popup(e.x_root, e.y_root)
            except Exception:
                pass

        _task_win["build_menu"] = _build_menu
        cv.bind("<Button-3>", _show_menu)
        print("[tasks] 右键菜单已就绪")

    cv = _task_win["canvas"]
    try:
        sw = cv.winfo_screenwidth()
        sh = cv.winfo_screenheight()
        if win.winfo_width() <= 1:
            win.geometry("%dx%d+%d+%d" % (W, H, sw - W - 24, sh - H - 220))
        else:
            win.geometry("%dx%d" % (W, H))
    except Exception:
        pass

    _task_win["tasks"] = list(tasks)
    cv.configure(width=W, height=H)
    cv.delete("all")

    # 卡片底
    cv.create_rectangle(0, 0, W, H, fill="#17181d", outline="#2a2c34")
    # 顶部标题
    cv.create_text(PAD + 6, HEAD_H / 2, text="进行中任务 %d" % len(tasks),
                   fill="#e8eaef", anchor="w",
                   font=("Microsoft YaHei UI", 10, "bold"))
    # 标题栏右侧：刷新 / 置顶 / 最小化（放大 + 亮色，好点好认）
    _iy = HEAD_H / 2
    _ix = W - PAD - 24 * 3 - 8
    for _sym, _act, _col in (("↻", "refresh", "#5ac8fa"),
                             ("⇧", "top", "#8b8ff5"),
                             ("⤓", "mini", "#ffd479")):
        cv.create_text(_ix + 12, _iy, text=_sym, fill=_col,
                       font=("Segoe UI Symbol", 15))
        _ix += 24
    _hint = str(_task_win.get("hint") or "")
    cv.create_text(W - PAD - 80, HEAD_H / 2,
                   text=(_hint if _hint else "拖动可移动"),
                   fill=("#8bd68b" if _hint else "#5b6170"), anchor="e",
                   font=("Microsoft YaHei UI", 8))
    cv.create_line(PAD, HEAD_H, W - PAD, HEAD_H, fill="#2a2c34")

    COLOR = {"qa": "#ff9f0a", "deliver": "#0a84ff", "watch": "#8b8ff5", "edit": "#8b8ff5"}
    _cursor = HEAD_H + PAD
    for i, it in enumerate(tasks):
        y0 = _cursor
        _cursor += row_heights[i]
        typ = it.get("type") or ""
        col = COLOR.get(typ, "#30d158")
        pct = int(it.get("pct") or 0)

        cv.create_oval(PAD + 4, y0 + 9, PAD + 12, y0 + 17, fill=col, outline="")
        cv.create_text(PAD + 20, y0 + 13, text=str(it.get("kind") or ""),
                       fill=col, anchor="w",
                       font=("Microsoft YaHei UI", 9, "bold"))
        cv.create_text(PAD + 62, y0 + 13, text=_truncate(it.get("project"), 16),
                       fill="#c9ccd4", anchor="w",
                       font=("Microsoft YaHei UI", 9))
        if typ == "watch":
            _right = "%d/%d 集" % (int(it.get("current") or 0), int(it.get("total") or 0))
        else:
            _right = ("%d%%" % pct) if pct else (it.get("detail") or "")
        cv.create_text(W - PAD, y0 + 13, text=_right,
                       fill="#8b90a0", anchor="e",
                       font=("Microsoft YaHei UI", 8))

        # 进度条
        bx0, bx1 = PAD + 4, W - PAD - 4
        by = y0 + 25
        cv.create_rectangle(bx0, by, bx1, by + 3, fill="#2a2c34", outline="")
        if pct > 0:
            cv.create_rectangle(bx0, by, bx0 + int((bx1 - bx0) * pct / 100.0), by + 3,
                                fill=col, outline="")

        # 悬停展开：完整项目名 + 已完成/缺集（人名 + 区间）
        if hover and hover == it.get("project"):
            _d = (_task_win.get("detail") or {}).get(hover) or {}
            _cur2 = int(_d.get("current_count") or it.get("current") or 0)
            _tot2 = int(_d.get("total") or it.get("total") or 0)
            _by2 = {}
            for _x in (_d.get("editor_missing") or []):
                _ed = str(_x.get("editor") or "").strip() or "未分配"
                _by2.setdefault(_ed, []).append(_x.get("episode"))
            _rows2 = sorted(((_ed, _compress_ranges(_eps), len(_eps))
                             for _ed, _eps in _by2.items()),
                            key=lambda r: (-r[2], r[0]))
            yy = y0 + 34
            # 第一行：完整项目名（自动换行，不截断）
            _name_item = cv.create_text(PAD + 2, yy, text=str(hover),
                                        fill="#ffffff", anchor="nw",
                                        width=W - PAD * 2 - 8,
                                        font=("Microsoft YaHei UI", 9, "bold"))
            _bb = cv.bbox(_name_item)
            yy = (_bb[3] if _bb else yy + 18) + 6
            cv.create_text(PAD + 4, yy, text="✓ 已完成 %d / %d 集" % (_cur2, _tot2),
                           fill="#8bd68b", anchor="w",
                           font=("Microsoft YaHei UI", 8))
            yy += 19
            if _rows2:
                for _ed, _rg, _cnt in _rows2[:5]:
                    cv.create_text(PAD + 4, yy, text="缺 %s  %s" % (_ed, _rg),
                                   fill="#ff9f0a", anchor="w",
                                   font=("Microsoft YaHei UI", 8))
                    yy += 18
            else:
                cv.create_text(PAD + 4, yy, text="无缺集", fill="#6b7280", anchor="w",
                               font=("Microsoft YaHei UI", 8))

    try:
        win.deiconify()
        win.lift()
        print("[tasks] 任务卡已显示 %d 项 (位置 %s)" % (len(tasks), win.geometry()))
    except Exception as _se:
        print(f"[tasks] 显示失败: {_se}")

    # 卡内展开方案：重绘时 hover_proj 会照旧生效，无需再挂独立浮层


def _http_json_local(path, timeout=6):
    import json as _j
    import urllib.request
    key = _api_secret()
    headers = {"X-API-KEY": key} if key else {}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (_SERVER_PORT, path),
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return _j.loads(r.read().decode("utf-8", "replace"))


def _update_tray_tooltip(tasks):
    """托盘图标悬停提示显示当前任务（替代任务栏进度，不依赖窗口句柄）。"""
    tray = _tray_ref[0]
    if tray is None:
        return
    try:
        if not tasks:
            tray.title = APP_TITLE
        else:
            parts = []
            for t in tasks[:2]:
                _pct = int(t.get("pct") or 0)
                parts.append("%s %d%%" % (t.get("kind") or "任务", _pct))
            tray.title = "%s — %s" % (APP_TITLE, " · ".join(parts))
    except Exception:
        pass


def _demo_on():
    """data/task_demo.flag 存在时，任务卡显示演示数据（方便调样式）。"""
    try:
        return os.path.isfile(os.path.join(BASE_DIR, "data", "task_demo.flag"))
    except Exception:
        return False


def _tasks_poller():
    """每 2 秒拉一次进行中任务，刷新悬浮卡与任务栏进度。"""
    import time as _t
    _last_sig = [None]
    while True:
        try:
            d = _http_json_local("/api/tasks/active" + ("?demo=1" if _demo_on() else ""))
            tasks = (d or {}).get("tasks") or []
            sig = tuple((t.get("project"), t.get("pct"), t.get("type")) for t in tasks)
            _show_tasks = [] if _task_hidden[0] else tasks

            # 有实时任务（同步/回传/质检/交付）时自动从图标展开，全部结束后缩回
            _live_now = any(
                (t.get("live") is True) or (t.get("type") in ("qa", "deliver", "sync"))
                for t in tasks
            )
            if _live_now and not _task_win.get("auto_expanded"):
                _task_win["auto_expanded"] = True
                _task_win["mini"] = False
                _task_win["mini_pinned"] = True
                print("[tasks] 有实时任务，自动展开浮窗")
                # 任务出现的一瞬间给一声提示（用最轻的“短促双击”音型）
                try:
                    _play_notify_sound("sync")
                except Exception as _se:
                    print(f"[tasks] 任务出现提示音失败: {_se}")
                try:
                    _bubble_queue.put(("__tasks__", _show_tasks, 0, "", None, "", None))
                except Exception:
                    pass
            elif (not _live_now) and _task_win.get("auto_expanded"):
                _task_win["auto_expanded"] = False
                _task_win["mini_pinned"] = False
                _task_win["mini"] = True
                print("[tasks] 实时任务结束，缩回图标")
                try:
                    _bubble_queue.put(("__tasks__", _show_tasks, 0, "", None, "", None))
                except Exception:
                    pass

            if sig != _last_sig[0]:
                _last_sig[0] = sig
                _bubble_queue.put(("__tasks__", _show_tasks, 0, "", None, "", None))
                _update_tray_tooltip(tasks)
        except Exception:
            pass
        _t.sleep(2.0)


def _bubble_worker():
    import tkinter as tk
    try:
        root = tk.Tk()
        root.withdraw()
        _bubble_root[0] = root
        print("[bubble] Tk 根窗口已创建，浮窗线程就绪")
    except Exception as e:
        _bubble_worker_started[0] = False
        print(f"[bubble] Tk 初始化失败: {e}")
        return

    active = []

    def _drain():
        try:
            while True:
                item = _bubble_queue.get_nowait()
                if item and item[0] == "__tasks__":
                    try:
                        _update_task_widget(root, item[1])
                    except Exception as _te:
                        print(f"[tasks] 任务卡刷新失败: {_te}")
                    continue
                title, message, dur, project, style, path, actions = item
                try:
                    _spawn_bubble(root, title, message, dur, active,
                                  project=project, style=style, path=path,
                                  actions=actions)
                except Exception as e:
                    print(f"[bubble] 生成失败: {e}")
                    _win_toast(title, message)
        except _queue.Empty:
            pass
        except Exception:
            pass
        root.after(120, _drain)

    _drain()
    root.mainloop()


def _round_rect(cv, x1, y1, x2, y2, r, **kw):
    """在 Canvas 上画圆角矩形。"""
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, **kw)


def _accent_for(title):
    """按通知类型取主色。"""
    s = str(title or "")
    if ("失败" in s) or ("错误" in s) or ("异常" in s):
        return "#ff453a"
    if "质检" in s:
        return "#ff9f0a"
    if ("回传" in s) or ("交付" in s):
        return "#0a84ff"
    if ("完成" in s) or ("同步" in s):
        return "#30d158"
    return "#0a84ff"


# 音型库：[(频率Hz, 时长ms, 间隔ms), ...]
from notification_design import TONES as _MIST_TONES

_SOUND_PATTERNS = {
    **_MIST_TONES,
    "up2":     [(784, 100, 24), (988, 180, 0)],
    "up3":     [(523, 90, 20), (659, 90, 20), (784, 170, 0)],
    "up3long": [(659, 110, 28), (880, 110, 28), (1047, 190, 0)],
    "up4":     [(523, 78, 14), (659, 78, 14), (784, 78, 14), (1047, 210, 0)],
    "down2":   [(659, 120, 26), (440, 200, 0)],
    "down3":   [(392, 150, 34), (311, 150, 34), (233, 240, 0)],
    "tick2":   [(784, 75, 22), (1047, 140, 0)],
    "bell":    [(1047, 320, 0)],
    "chime":   [(523, 300, 0), (784, 300, 0)],
    "alert":   [(880, 70, 40), (880, 70, 40), (880, 150, 0)],
    "soft":    [(440, 140, 30), (523, 220, 0)],
}

_PATTERN_LABELS = {
    "mist_qa": "清响 · 质检",
    "mist_deliver": "清响 · 回传",
    "mist_delivery": "清响 · 交付",
    "mist_sync": "清响 · 同步",
    "mist_done": "清响 · 完成",
    "mist_error": "清响 · 异常",
    "up2": "双音上行（轻）",
    "up3": "三音上行",
    "up3long": "三音上行 + 高音拖长",
    "up4": "四音爬升（隆重）",
    "down2": "双音下行",
    "down3": "三音下行（低沉）",
    "tick2": "短促双击",
    "bell": "单音铃",
    "chime": "双音铃",
    "alert": "急促三连",
    "soft": "柔和双音",
}

# 通知类型 → 中文名
_SOUND_KINDS = {
    "qa": "🔍 质检完成",
    "deliver": "📦 回传完成",
    "delivery": "🎬 交付完成",
    "sync": "✂️ 剪辑同步",
    "done": "✅ 普通完成",
    "error": "⚠️ 失败/错误",
}

_DEFAULT_SOUND_MAP = {
    "qa": "up3long",
    "deliver": "up3",
    "delivery": "up4",
    "sync": "tick2",
    "done": "up2",
    "error": "down3",
}


def _sound_cfg_path():
    root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, "data", "notify_sound.json")


def _load_sound_cfg():
    base = {"enabled": True, "volume": 0.7, "map": dict(_DEFAULT_SOUND_MAP), "style": "light"}
    try:
        import json
        p = _sound_cfg_path()
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                if isinstance(d.get("enabled"), bool):
                    base["enabled"] = d["enabled"]
                try:
                    base["volume"] = max(0.0, min(1.0, float(d.get("volume", 0.7))))
                except Exception:
                    pass
                if isinstance(d.get("map"), dict):
                    for k, v in d["map"].items():
                        if k in _DEFAULT_SOUND_MAP and v in _SOUND_PATTERNS:
                            base["map"][k] = v
                _st = str(d.get("style") or "").strip()
                if _st:
                    base["style"] = _st
    except Exception:
        pass
    return base


def _save_sound_cfg(cfg):
    try:
        import json
        p = _sound_cfg_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        import tempfile
        with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(p), encoding="utf-8",
                                         suffix=".tmp", delete=False) as f:
            try:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(f.name, p)
            finally:
                if os.path.exists(f.name):
                    f.close()
                    os.unlink(f.name)
        return True
    except Exception as e:
        print(f"[sound] 保存失败: {e}")
        return False


def _sound_kind_for(title):
    s = str(title or "")
    if ("失败" in s) or ("错误" in s) or ("异常" in s):
        return "error"
    if "质检" in s:
        return "qa"
    if "交付" in s:
        return "delivery"
    if "回传" in s:
        return "deliver"
    if ("同步" in s) or ("剪辑" in s):
        return "sync"
    if "完成" in s:
        return "done"
    return "done"


def _ensure_sound(pattern, volume=0.7):
    """按音型 + 音量生成（并缓存）一个 wav，返回路径。无外部依赖。"""
    import math
    import struct
    import wave

    root = os.path.dirname(os.path.abspath(__file__))
    sdir = os.path.join(root, "data", "sounds")
    if pattern not in _SOUND_PATTERNS:
        pattern = "up2"
    vpct = int(round(max(0.0, min(1.0, volume)) * 100))
    name = "p_%s_v%d.wav" % (pattern, vpct)
    path = os.path.join(sdir, name)
    if os.path.isfile(path) and os.path.getsize(path) > 1000:
        return path

    spec = _SOUND_PATTERNS.get(pattern) or _SOUND_PATTERNS["up2"]
    os.makedirs(sdir, exist_ok=True)
    rate = 22050
    if pattern in _MIST_TONES:
        from notification_design import synthesize
        import tempfile
        pcm = synthesize(pattern, vpct / 100., rate)
        with tempfile.NamedTemporaryFile(dir=sdir, suffix=".tmp", delete=False) as f:
            tmp = f.name
        try:
            with wave.open(tmp, "w") as w:
                w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                w.writeframes(pcm)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return path
    amp = 15000 * vpct / 100
    frames = []
    for freq, dur_ms, gap_ms in spec:
        n = int(rate * dur_ms / 1000.0)
        fade_in = max(1, int(rate * 0.006))
        fade_out = max(1, int(rate * 0.025))
        for i in range(n):
            env = 1.0
            if i < fade_in:
                env = i / float(fade_in)
            elif i > n - fade_out:
                env = max(0.0, (n - i) / float(fade_out))
            t = i / float(rate)
            w = (math.sin(2 * math.pi * freq * t)
                 + 0.28 * math.sin(4 * math.pi * freq * t)
                 + 0.12 * math.sin(6 * math.pi * freq * t))
            v = int(amp * env * w)
            frames.append(max(-32767, min(32767, v)))
        frames.extend([0] * int(rate * gap_ms / 1000.0))

    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", v) for v in frames))
    return path


def _play_pattern(pattern, volume=0.7):
    if volume <= 0:
        return True
    try:
        import winsound
    except Exception:
        return False
    try:
        p = _ensure_sound(pattern, volume)
        winsound.PlaySound(p, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return True
    except Exception as e:
        print(f"[sound] 播放失败({pattern}): {e}")
    try:
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass
    return False


def _play_notify_sound(kind="done"):
    """按用户配置播放对应类型的提示音。"""
    try:
        cfg = _load_sound_cfg()
        if not cfg.get("enabled", True):
            return
        pattern = (cfg.get("map") or {}).get(kind) or _DEFAULT_SOUND_MAP.get(kind) or "up2"
        _play_pattern(pattern, cfg.get("volume", 0.7))
    except Exception as e:
        print(f"[sound] 通知音异常: {e}")


def _lerp_rgb(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return (int(c1[0] + (c2[0] - c1[0]) * t),
            int(c1[1] + (c2[1] - c1[1]) * t),
            int(c1[2] + (c2[2] - c1[2]) * t))


def _fit_text(text, max_len):
    s = str(text or "")
    return s if len(s) <= max_len else s[:max_len] + "…"


_LIGHT_THEMES = {
    # 浅色系：c1 靠白，c2 明显带色，斜向过渡
    "info":  {"c1": (250, 252, 255), "c2": (198, 220, 255), "accent": "#2f7cf6", "badge": "info"},
    "ok":    {"c1": (249, 252, 255), "c2": (196, 219, 255), "accent": "#2f7cf6", "badge": "check"},
    "green": {"c1": (248, 255, 251), "c2": (186, 238, 210), "accent": "#1aad52", "badge": "check"},
    "warn":  {"c1": (255, 252, 246), "c2": (255, 220, 168), "accent": "#f08c00", "badge": "warn"},
    "error": {"c1": (255, 249, 250), "c2": (255, 200, 210), "accent": "#f5352b", "badge": "cross"},
}

# 各款式图标尺寸（实际像素）
_ICON_SIZES = {"light": 50, "luminous": 46, "porcelain": 46, "onyx": 42, "slate": 36}


def _theme_for(title):
    s = str(title or "")
    if ("失败" in s) or ("错误" in s) or ("异常" in s):
        return "error"
    if "质检" in s:
        return "info"
    if ("回传" in s) or ("交付" in s):
        return "ok"
    if ("完成" in s) or ("同步" in s):
        return "green"
    return "info"


def _diag_gradient(size, c1, c2):
    """斜向渐变（左上偏 c1 → 右下偏 c2）。先小图算再放大，快且平滑。"""
    from PIL import Image
    w, h = size
    sw, sh = 72, max(18, int(72 * h / max(1, w)))
    small = Image.new("RGB", (sw, sh))
    px = small.load()
    for y in range(sh):
        for x in range(sw):
            t = (x / float(sw - 1)) * 0.58 + (y / float(sh - 1)) * 0.42
            px[x, y] = _lerp_rgb(c1, c2, t)
    return small.resize((w, h), Image.BICUBIC)


def _draw_badge(d, cx, cy, r, kind, color):
    """状态徽标：实心圆 + 白色符号。"""
    white = (255, 255, 255, 255)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color,
              outline=white, width=max(1, int(r * 0.22)))
    lw = max(2, int(r * 0.28))
    if kind == "check":
        d.line([(cx - r * 0.42, cy + r * 0.02), (cx - r * 0.06, cy + r * 0.38),
                (cx + r * 0.46, cy - r * 0.32)], fill=white, width=lw, joint="curve")
    elif kind == "cross":
        d.line([(cx - r * 0.32, cy - r * 0.32), (cx + r * 0.32, cy + r * 0.32)], fill=white, width=lw)
        d.line([(cx - r * 0.32, cy + r * 0.32), (cx + r * 0.32, cy - r * 0.32)], fill=white, width=lw)
    elif kind == "warn":
        d.line([(cx, cy - r * 0.44), (cx, cy + r * 0.10)], fill=white, width=lw)
        d.ellipse([cx - lw / 2.0, cy + r * 0.26, cx + lw / 2.0, cy + r * 0.26 + lw], fill=white)
    else:  # info
        d.ellipse([cx - lw / 2.0, cy - r * 0.46, cx + lw / 2.0, cy - r * 0.46 + lw], fill=white)
        d.line([(cx, cy - r * 0.14), (cx, cy + r * 0.44)], fill=white, width=lw)


def _load_app_icon_pil(size):
    try:
        from PIL import Image
        key = int(size)
        cache = getattr(_load_app_icon_pil, "_cache", None)
        if cache is None:
            cache = {}
            _load_app_icon_pil._cache = cache
        if key in cache:
            return cache[key]
        p = os.path.join(BASE_DIR, "static", "img", "icon_128.png")
        if not os.path.isfile(p):
            return None
        im = Image.open(p).convert("RGBA").resize((key, key), Image.LANCZOS)
        cache[key] = im
        return im
    except Exception:
        return None


def _paste_icon(img, x, y, size, radius, accent):
    """把应用图标以圆角贴到图上；没有图标就画个色块代替。返回 (img, 实际是否贴图)。"""
    from PIL import Image, ImageDraw
    ic = _load_app_icon_pil(size)
    if ic is None:
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([x, y, x + size, y + size], radius=radius, fill=accent)
        return img, False
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    img.paste(ic, (x, y), mask)
    return img, True


def _accent_hex_for(title, st):
    """卡片强调色：浅色款跟主题色走，深色款跟通知类型走（保持视觉统一）。"""
    try:
        if st and st.get("layout"):
            if _theme_for(title) == "error":
                return "#ff9999" if st["layout"] == "midnight" else "#bc3948"
            return st["accent"]
        if st and st.get("theme_light"):
            th = _LIGHT_THEMES.get(_theme_for(title), _LIGHT_THEMES["info"])
            return th["accent"]
    except Exception:
        pass
    return _accent_for(title)


def _actions_for(title, path, project):
    """按通知类型决定浮窗底部按钮。"""
    s = str(title or "")
    acts = []
    if ("回传" in s or "交付" in s) and path:
        acts.append(("复制路径", "copy"))
        acts.append(("打开路径", "open"))
    if "质检" in s:
        acts.append(("去质检页", "goto_qa"))
    if "同步" in s:
        acts.append(("去分集", "goto_fenji"))
    if "剪辑完成" in s or "已剪辑" in s:
        # 剪辑完的下一步是回传到制作部，不是去分集
        acts.append(("去回传", "open_deliver"))
        if project:
            acts.append(("上传到分秒帧", "fm"))
    return acts


def _run_bubble_action(kind, path, project):
    """执行浮窗按钮动作。"""
    try:
        if kind == "copy":
            if path and os.path.isdir(path):
                ok = _set_clipboard(path)
                _bubble_popup("📋 已复制路径", path, 3500)
                print(f"[bubble] 复制路径{'成功' if ok else '失败'}: {path}")
            return
        if kind == "open":
            if path and os.path.isdir(path):
                import subprocess
                subprocess.Popen(["explorer", path])
                print(f"[bubble] 打开路径: {path}")
            else:
                _bubble_popup("⚠️ 路径不存在", str(path), 3500)
            return
        if kind == "goto_qa":
            _goto_tab("qa")
            return
        if kind == "goto_fenji":
            _goto_tab("fenji", project)
            return
        if kind == "open_deliver":
            _open_deliver(project)
            return
        if kind == "fm":
            _open_fm_upload(project)
            return
    except Exception as e:
        print(f"[bubble] 动作失败({kind}): {e}")


def _goto_tab(tab, project=""):
    """唤回窗口并切到指定页签。"""
    try:
        _show_window()
    except Exception:
        pass
    try:
        import urllib.request
        import urllib.parse
        url = ("http://127.0.0.1:%d/api/_self/goto_tab?tab=%s"
               % (_SERVER_PORT, urllib.parse.quote(tab))) + "&project=" + urllib.parse.quote(project or "")
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=8).read(),
                         daemon=True).start()
        print(f"[bubble] 跳转页签: {tab}")
    except Exception as e:
        print(f"[bubble] 跳转页签失败: {e}")


def _open_deliver(project):
    """跳到项目并直接打开成片输出 / 交付预览（用户在里面点回传到制作部）。"""
    try:
        _show_window()
    except Exception:
        pass
    try:
        import urllib.request
        import urllib.parse
        url = ("http://127.0.0.1:%d/api/_self/open_deliver?project=%s"
               % (_SERVER_PORT, urllib.parse.quote(project or "")))
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=8).read(),
                         daemon=True).start()
        print(f"[bubble] 打开交付预览: {project}")
    except Exception as e:
        print(f"[bubble] 打开交付预览失败: {e}")


def _fm_project_label(project):
    """分秒帧项目名：部门前缀-项目名，如 一部海外-H0426-13210《重生股神》。"""
    import re as _re
    dept = ""
    try:
        from backend.app import sync_engine as _se
        _p = _se.db.get_project(project) or {}
        dept = str(_p.get("department") or "")
    except Exception:
        pass
    m = _re.search(r"([一二三四五六七八九十]+部)", dept)
    prefix = m.group(1) if m else ""
    if ("海外" in dept) or ("海外" in str(project)):
        prefix += "海外"
    elif "国内" in dept:
        prefix += "国内"
    return (prefix + "-" + project) if prefix else project


def _open_fm_upload(project):
    """成片完成后：打开分秒帧窗口 + 资源管理器定位成片目录 + 复制路径。"""
    """成片完成后：打开分秒帧窗口 + 资源管理器定位成片目录 + 复制路径。"""
    try:
        import urllib.request
        import urllib.parse
        url = ("http://127.0.0.1:%d/api/_self/fm_open?project=%s"
               % (_SERVER_PORT, urllib.parse.quote(project)))
        threading.Thread(target=lambda: urllib.request.urlopen(url, timeout=20).read(),
                         daemon=True).start()
        print(f"[bubble] 上传到分秒帧: {project}")
    except Exception as e:
        print(f"[bubble] 上传到分秒帧失败: {e}")


def _render_bubble_image(st, accent_hex, title, message, tstr, project, actions=None):
    """按样式生成图片和按钮热区，设置页与实际气泡使用同一渲染器。"""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    S = 3
    # actions 支持两种形态：事件自带的 dict 列表 / 旧调用的元组列表。
    # 直接对 dict 解包会拿到 key 名，按钮就变成字面的 "label"、"kind"。
    _norm_actions = []
    for _a in (actions or []):
        if isinstance(_a, dict):
            _lbl = _a.get("label") or ""
            _kd = _a.get("kind") or ""
            if _lbl:
                _norm_actions.append((_lbl, _kd))
        elif isinstance(_a, (list, tuple)) and len(_a) >= 2:
            if _a[0]:
                _norm_actions.append((_a[0], _a[1]))
    actions = _norm_actions
    if st.get("layout"):
        from notification_design import render_notice
        return render_notice(st, _theme_for(title), _strip_emoji(title), _strip_emoji(message),
                             tstr, str(project or ""), actions, _FONT_REG, _FONT_BOLD)
    W = st["w"]
    H = st["h"] + (50 if actions else 0)      # 有按钮时卡片加高
    w, h = W * S, H * S
    ch = int(st["h"] * S)       # 内容区高度（不含底部按钮区）
    r = int(st["radius"] * S)

    theme_light = bool(st.get("theme_light"))
    th = _LIGHT_THEMES.get(_theme_for(title), _LIGHT_THEMES["info"]) if theme_light else None
    accent = tuple(int((th["accent"] if th else accent_hex)[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
    badge_kind = th["badge"] if th else ("cross" if _theme_for(title) == "error" else "check")

    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # ---- 背景 ----
    if theme_light:
        img.paste(_diag_gradient((w, h), th["c1"], th["c2"]), (0, 0), mask)
    elif st.get("grad"):
        grad = Image.new("RGB", (1, h))
        for y in range(h):
            grad.putpixel((0, y), _lerp_rgb(st["grad"][0], st["grad"][1], y / max(1, h - 1)))
        img.paste(grad.resize((w, h)), (0, 0), mask)
    else:
        d0 = ImageDraw.Draw(img)
        d0.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=st["bg"])

    d = ImageDraw.Draw(img)

    # ---- 光晕（仅 luminous）----
    if st.get("glow"):
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse([-w * 0.45, -h * 1.5, w * 0.55, h * 0.45], fill=st["glow"])
        gd.ellipse([w * 0.30, -h * 1.7, w * 1.2, h * 0.20], fill=st.get("glow2") or st["glow"])
        glow = glow.filter(ImageFilter.GaussianBlur(int(30 * S)))
        clipped = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        clipped.paste(glow, (0, 0), mask)
        img = Image.alpha_composite(img, clipped)
        d = ImageDraw.Draw(img)

    # ---- 边框 ----
    if theme_light:
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, outline=(0, 0, 0, 16),
                            width=max(1, S // 2))
    elif st.get("border"):
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, outline=st["border"],
                            width=max(1, S // 2))
    if not theme_light and st["bg"][0] < 95:
        d.line([(r * 0.7, 1.2 * S), (w - r * 0.7, 1.2 * S)],
               fill=(255, 255, 255, 22), width=max(1, S // 2))

    # ---- 左侧竖条（浅色款贴边胶囊，其余款短竖线）----
    icon_size = int(st.get("icon_size", 46) * S)
    icon_x = int(20 * S)
    icon_y = int((ch - icon_size) / 2)

    if theme_light:
        # 参考图：贴左的圆角胶囊，宽 5px，上下各留 14
        bw = int(5 * S)
        bx = int(4 * S)
        by0 = int(10 * S)
        by1 = h - int(10 * S)
        bar_col = _lerp_rgb(accent[:3], (255, 255, 255), 0.24)
        d.rounded_rectangle([bx, by0, bx + bw, by1], radius=bw / 2.0, fill=bar_col + (255,))
    elif st.get("side"):
        line_h = h * 0.42
        cy = ch / 2.0
        d.rounded_rectangle([16 * S, cy - line_h / 2, 19 * S, cy + line_h / 2],
                            radius=1.5 * S, fill=accent)
        icon_x = int(28 * S)

    # ---- 应用图标 + 状态徽标 ----
    img, ok_icon = _paste_icon(img, icon_x, icon_y, icon_size, int(icon_size * 0.26), accent)
    d = ImageDraw.Draw(img)
    br = int(icon_size * 0.26)
    bx2 = icon_x + icon_size - br * 0.92
    by2 = icon_y + icon_size - br * 0.92
    _draw_badge(d, bx2, by2, br, badge_kind, accent)

    # ---- 文本 ----
    text_x = icon_x + icon_size + int(15 * S)
    try:
        f_title = ImageFont.truetype(_FONT_BOLD, int(st["title"] * S))
        f_body = ImageFont.truetype(_FONT_REG, int(st["body"] * S))
        f_meta = ImageFont.truetype(_FONT_REG, int(8.5 * S))
    except Exception:
        f_title = f_body = f_meta = None

    if f_title:
        d.text((text_x, ch * 0.36), _fit_text(_strip_emoji(title), 17),
               font=f_title, fill=st["fg"], anchor="lm")
        d.text((text_x, ch * 0.65), _fit_text(_strip_emoji(message), 24),
               font=f_body, fill=st["sub"], anchor="lm")

    if theme_light:
        # 时间放副文行右侧（右上角留给关闭 ×，避免重叠）
        if f_meta:
            d.text((w - 24 * S, ch * 0.66), tstr, font=f_meta, fill=st["dim"], anchor="rm")
        cx = w - 24 * S
        cy = ch * 0.26
        xr = 5 * S
        d.line([(cx - xr, cy - xr), (cx + xr, cy + xr)], fill=st["dim"], width=max(2, S))
        d.line([(cx - xr, cy + xr), (cx + xr, cy - xr)], fill=st["dim"], width=max(2, S))
    else:
        try:
            f_meta = ImageFont.truetype(_FONT_REG, int(8 * S))
            d.text((w - 18 * S, ch * 0.26), tstr, font=f_meta, fill=st["dim"], anchor="rm")
            if project:
                d.text((w - 18 * S, ch * 0.62), "›",
                       font=ImageFont.truetype(_FONT_REG, int(13 * S)),
                       fill=st["dim"], anchor="rm")
        except Exception:
            pass

    # ---- 底部按钮区（大按钮，两列均分）----
    rects = []
    if actions:
        content_h = int(st["h"] * S)
        sep_y = content_h + 6 * S
        sep_c = (0, 0, 0, 24) if theme_light else (255, 255, 255, 26)
        d.line([(16 * S, sep_y), (w - 16 * S, sep_y)], fill=sep_c, width=max(1, S // 2))

        pad = 14 * S
        gap = 8 * S
        btn_top = content_h + 14 * S
        btn_h = 30 * S
        n = len(actions)
        avail = w - pad * 2 - gap * (n - 1)
        bw = int(avail / n)

        try:
            f_btn = ImageFont.truetype(_FONT_BOLD, int(11.2 * S))
        except Exception:
            f_btn = None

        for idx, (label, kind) in enumerate(actions):
            bx = pad + idx * (bw + gap)
            primary = (idx == 0)
            if theme_light:
                fill_c = accent[:3] + (255,) if primary else (255, 255, 255, 210)
                line_c = accent[:3] + (255,) if primary else (accent[0], accent[1], accent[2], 70)
                txt_c = (255, 255, 255, 255) if primary else accent
            else:
                fill_c = accent[:3] + (235,) if primary else (255, 255, 255, 26)
                line_c = accent[:3] + (255,) if primary else (255, 255, 255, 45)
                txt_c = (255, 255, 255, 255) if primary else st["fg"]
            d.rounded_rectangle([bx, btn_top, bx + bw, btn_top + btn_h],
                                radius=9 * S, fill=fill_c, outline=line_c,
                                width=max(1, S // 2))
            if f_btn:
                d.text((bx + bw / 2.0, btn_top + btn_h / 2.0), label,
                       font=f_btn, fill=txt_c, anchor="mm")
            rects.append((int(bx / S), int(btn_top / S),
                          int((bx + bw) / S), int((btn_top + btn_h) / S), kind))

    return img.resize((W, H), Image.LANCZOS), rects


def _rounded_rect_points(W, H, r, step_px=5.0):
    """顺时针采样圆角矩形边界点（用于环形倒计时）。"""
    import math

    pts = []
    inset = 2.0
    x0, y0 = inset, inset
    W2, H2 = W - inset * 2, H - inset * 2
    r = max(0.0, min(float(r), W2 / 2.0, H2 / 2.0))
    lw = W2 - 2 * r
    lh = H2 - 2 * r
    arc_len = math.pi * r / 2.0

    def add_line(a, b):
        n = max(2, int(math.hypot(b[0] - a[0], b[1] - a[1]) / step_px))
        for i in range(n):
            k = i / float(n)
            pts.append((a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k))

    def add_arc(cx, cy, a0, a1):
        n = max(4, int(arc_len / step_px))
        for i in range(n):
            a = a0 + (a1 - a0) * (i / float(n))
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    add_line((x0 + r, y0), (x0 + r + lw, y0))
    add_arc(x0 + r + lw, y0 + r, -math.pi / 2, 0)
    add_line((x0 + W2, y0 + r), (x0 + W2, y0 + r + lh))
    add_arc(x0 + W2 - r, y0 + r + lh, 0, math.pi / 2)
    add_line((x0 + W2 - r, y0 + H2), (x0 + r, y0 + H2))
    add_arc(x0 + r, y0 + H2 - r, math.pi / 2, math.pi)
    add_line((x0, y0 + H2 - r), (x0, y0 + r))
    add_arc(x0 + r, y0 + r, math.pi, 3 * math.pi / 2)
    return pts


def _ring_flat(pts, progress):
    """取路径前 progress 比例的点，展平成 Canvas coords。"""
    n = int(len(pts) * max(0.0, min(1.0, progress)))
    if n < 2:
        return None
    out = []
    for (x, y) in pts[:n]:
        out.extend([x, y])
    return out


def _spawn_bubble(root, title, message, duration_ms, active, project="", style=None,
                  path="", actions=None):
    """浮窗卡片：Pillow 渲染 + 点击跳转项目。"""
    import tkinter as tk
    import time as _t

    st_name, st = _bubble_style(style)
    chain_path = str(path or "")
    print("[bubble] 弹出(%s): %s | %s" % (st_name, title, str(message)[:40]))

    accent = _accent_hex_for(title, st)
    try:
        _play_notify_sound(_sound_kind_for(title))
    except Exception:
        pass

    actions = actions if actions is not None else _actions_for(title, chain_path, project)
    W, H = st["w"], st["h"] + (50 if actions else 0)
    TR = "#0b0d0e"
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.configure(bg=TR)
    try:
        top.attributes("-transparentcolor", TR)
    except Exception:
        pass

    sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
    from notification_design import bubble_positions
    x, y_final = sw - W - 22, sh - H - 72
    top.geometry("%dx%d+%d+%d" % (W, H, x, max(0, y_final + 18)))

    cv = tk.Canvas(top, width=W, height=H, bg=TR, highlightthickness=0)
    cv.pack()

    photo = None
    bar_h = 0
    btn_rects = []
    # 事件自带 actions 优先；没带才回退到按标题推断（兼容旧调用）
    try:
        from PIL import ImageTk
        img, btn_rects = _render_bubble_image(st, accent, title, message,
                                              _t.strftime("%H:%M"), project, actions)
        H = img.height
        photo = ImageTk.PhotoImage(img)
        cv.configure(width=W, height=H)
        cv.create_image(0, 0, anchor="nw", image=photo)
        cv._keep = photo          # 防 GC
    except Exception as e:
        print(f"[bubble] 渲染失败({st_name}): {e}")
        cv.create_text(W / 2, H / 2, text=str(title), fill="#ffffff",
                       font=("Microsoft YaHei UI", 12, "bold"))

    # 底部倒计时横条（类型色）
    track = None
    bar_pad = 20
    bar_h = int(st.get("bar", 2) or 2)
    bar_y = (st["h"] - 10) if actions else (H - 10)
    try:
        cv.create_rectangle(bar_pad, bar_y, W - bar_pad, bar_y + bar_h,
                            fill="#2c2d34" if st["bg"][0] < 95 else "#eceef3", outline="")
        track = cv.create_rectangle(bar_pad, bar_y, W - bar_pad, bar_y + bar_h,
                                    fill=accent, outline="")
    except Exception as e:
        print(f"[bubble] 进度条初始化失败: {e}")
        track = None

    closed = [False]
    top._bubble_size = (W, H)
    def _position(px, py):
        nonlocal x, y_final
        x, y_final = px, py
        top.geometry("%dx%d+%d+%d" % (W, H, x, y_final))
    top._place_bubble = _position

    def _arrange():
        cards = list(active)
        positions = bubble_positions(sw, sh, [a._bubble_size for a in cards])
        for card, pos in zip(cards, positions):
            if pos is None:
                card._close_bubble(False, False)
            else:
                card._place_bubble(*pos)

    total = [max(1, duration_ms)]
    left = [max(1, duration_ms)]

    def _close(animated=True, rearrange=True):
        if closed[0]:
            return
        closed[0] = True
        try:
            active.remove(top)
        except ValueError:
            pass
        if rearrange:
            _arrange()
        if not animated:
            try:
                top.destroy()
            except Exception:
                pass
            return

        def _out(i=0):
            if i >= 6:
                try:
                    top.destroy()
                except Exception:
                    pass
                return
            try:
                top.geometry("%dx%d+%d+%d" % (W, H, x + int((i + 1) * 5), y_final))
            except Exception:
                pass
            top.after(24, lambda: _out(i + 1))
        _out()

    def _on_click(_e=None):
        if closed[0]:
            return 'break'
        # 1) 命中按钮 → 执行动作
        try:
            if _e is not None:
                for (bx0, by0, bx1, by1, kind) in btn_rects:
                    if bx0 <= _e.x <= bx1 and by0 <= _e.y <= by1:
                        _close()
                        _run_bubble_action(kind, chain_path, project)
                        return
        except Exception:
            pass
        # 2) 浅色款右上角关闭 ×：只关闭不跳转
        close_only = False
        try:
            if _e is not None and (st.get("theme_light") or st.get("layout")):
                if _e.x >= (W - 40) and _e.y <= 46:
                    close_only = True
        except Exception:
            pass
        _close()
        if project and not close_only:
            _jump_to_project(project)

    top.bind("<Button-1>", _on_click)
    top._close_bubble = _close
    active.append(top)
    _arrange()
    if closed[0]:
        return
    hovering = [False]
    def _hover(event):
        hovering[0] = event.type == tk.EventType.Enter
    top.bind("<Enter>", _hover)
    top.bind("<Leave>", _hover)

    steps = 9

    def _slide(i=0):
        if closed[0]:
            return
        try:
            yy = y_final + int(16 * (1 - i / float(steps)) ** 3)
            top.geometry("%dx%d+%d+%d" % (W, H, x, yy))
        except Exception:
            pass
        if i < steps:
            top.after(16, lambda: _slide(i + 1))
    _slide()

    def _tick():
        if closed[0]:
            return
        if not hovering[0]:
            left[0] -= 60
        p = max(0.0, left[0] / float(total[0]))
        if track is not None:
            try:
                cv.coords(track, bar_pad, bar_y,
                          bar_pad + (W - bar_pad * 2) * p, bar_y + bar_h)
            except Exception:
                return
        if left[0] <= 0:
            _close()
        else:
            top.after(60, _tick)
    top.after(60, _tick)


def _ensure_bubble_worker():
    """确保 Tk 浮窗线程已启动（任务卡也靠它渲染，不能等第100条通知才启）。"""
    with _bubble_start_lock:
        if _bubble_worker_started[0]:
            return True
        _bubble_worker_started[0] = True
        threading.Thread(target=_bubble_worker, daemon=True).start()
    return True


_MON_FILE = os.path.join(BASE_DIR, "data", "monitored_projects.json")


def _load_monitored():
    """读取手工加入浮窗监控的项目名列表。"""
    try:
        with open(_MON_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d = d.get("projects") or []
        return [str(x) for x in d if x]
    except Exception:
        return []


def _save_monitored(lst):
    try:
        os.makedirs(os.path.dirname(_MON_FILE), exist_ok=True)
        with open(_MON_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted(set(lst)), f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"[monitor] 保存失败: {e}")
        return False


def _parse_pct(text):
    """从 “45% 复制中...” 这类字符串里抠出百分比。"""
    import re as _re
    m = _re.search(r"(\d{1,3})\s*%", str(text or ""))
    if m:
        try:
            return max(0, min(100, int(m.group(1))))
        except Exception:
            return 0
    return 0


# ===== 剪辑完成检测（后端主动扫描，不依赖页面是否打开）=====
_EDIT_WATCH_INTERVAL = 120          # 每 2 分钟扫一次
_EDIT_WATCH_START_DELAY = 30        # 启动 30 秒后首检
_edit_notified_lock = None
_edit_notified = None


def _edit_notified_path():
    return os.path.join(BASE_DIR, "data", "edit_notified.json")


def _load_edit_notified():
    """已通知项目集合（持久化，重启不重复弹）。"""
    global _edit_notified
    if _edit_notified is not None:
        return _edit_notified
    try:
        import json as _json
        p = _edit_notified_path()
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                d = _json.load(f)
            _edit_notified = set(d) if isinstance(d, list) else set()
        else:
            _edit_notified = set()
    except Exception as e:
        print(f"[edit-watch] 读取已通知列表失败: {e}")
        _edit_notified = set()
    return _edit_notified


def _save_edit_notified():
    try:
        import json as _json
        p = _edit_notified_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            _json.dump(sorted(_load_edit_notified()), f, ensure_ascii=False, indent=1)
    except Exception as e:
        print(f"[edit-watch] 保存已通知列表失败: {e}")


def _edit_watch_tick():
    """扫一遍「剪辑中」项目，集数够了就弹窗 + 发通知。"""
    global _edit_notified
    try:
        from backend.app import sync_engine as _se
        if _se is None:
            return
    except Exception as e:
        print(f"[edit-watch] 引擎不可用: {e}")
        return

    try:
        rows = {p['name']: p for p in _se.db.get_all_projects() if p.get('custom_status') == '剪辑中'}
    except Exception as e:
        print(f"[edit-watch] 查询剪辑中项目失败: {e}")
        return

    notified = _load_edit_notified()
    changed = bool(notified.difference(rows))
    notified.intersection_update(rows)
    for nm in rows:
        nm = str(nm or "")
        if not nm:
            continue
        try:
            st = _se.get_episode_status(nm)
        except Exception:
            continue
        if not st or not st.get("ok"):
            continue
        total = int(st.get("total") or 0)
        cur = int(st.get("current_count") or 0)
        if total <= 0 or cur < total or st.get('missing') or st.get('pending_count'):
            if nm in notified and total > 0 and cur > 0 and st.get('missing'):
                notified.discard(nm)
                changed = True
            continue
        if nm in notified:
            continue
        # 集数齐了 → 通知
        notified.add(nm)
        changed = True
        print(f"[edit-watch] 剪辑完成: {nm} {cur}/{total}")
        try:
            _record_and_notify_edit_complete(nm, total, cur, rows[nm].get("department"))
        except Exception as e:
            print(f"[edit-watch] 通知失败: {e}")
        break          # 一次只处理一个，避免刷屏
    if changed:
        _save_edit_notified()


def _record_and_notify_edit_complete(name, total, cur, department=None):
    """通过同一条事件更新通知中心、桌面浮窗和前台提示。"""
    from backend.app import sync_engine
    sync_engine._sse_publish({
        "type": "done", "status": "done", "kind": "edit",
        "project": name, "title": "✂️ 项目已剪辑完成",
        "total": total, "current": cur, "department": department,
        "detail": "已产出 %d/%d 集" % (cur, total),
    })


def _start_edit_watch():
    """启动后台检测线程（只启动一次）。"""
    if getattr(_start_edit_watch, "_started", False):
        return
    _start_edit_watch._started = True

    def _loop():
        import time as _tm
        _tm.sleep(_EDIT_WATCH_START_DELAY)
        while True:
            try:
                _edit_watch_tick()
            except Exception as e:
                print(f"[edit-watch] 轮询异常: {e}")
            _tm.sleep(_EDIT_WATCH_INTERVAL)

    try:
        import threading as _th
        _th.Thread(target=_loop, name="edit-watch", daemon=True).start()
        print("[edit-watch] 剪辑完成检测已启动（每 %d 秒）" % _EDIT_WATCH_INTERVAL)
    except Exception as e:
        print(f"[edit-watch] 启动失败: {e}")


def _query_live_projects():
    """从库里取 同步中 / 剪辑中 的项目，返回 {name: {...}}。轻量 SQL，适合秒级轮询。"""
    out = {}
    try:
        import sqlite3
        db = os.path.join(BASE_DIR, "data", "workbench.db")
        con = sqlite3.connect(db, timeout=3)
        try:
            rows = con.execute(
                "SELECT name, custom_status, sync_status, sync_progress, "
                "current_episodes, total_episodes FROM projects "
                "WHERE custom_status = ? OR sync_status = ?",
                ("剪辑中", "syncing"),
            ).fetchall()
        finally:
            con.close()
        for nm, cst, sst, sprog, cur, tot in rows:
            out[str(nm)] = {
                "custom_status": str(cst or ""),
                "sync_status": str(sst or ""),
                "sync_progress": str(sprog or ""),
                "current": int(cur or 0),
                "total": int(tot or 0),
            }
    except Exception as e:
        print(f"[tasks] 项目状态查询失败: {e}")
    return out


def _bubble_popup(title, message, duration_ms=6000, project="", style=None,
                  path="", actions=None):
    """把一条通知丢进浮窗队列。actions 由后端事件给出，浮窗只渲染。"""
    try:
        _ensure_bubble_worker()
        _bubble_queue.put((title, message, duration_ms, project, style, path, actions))
        return True
    except Exception as e:
        print(f"[bubble] 入队失败: {e}")
        return False


def _win_toast(title, message):
    try:
        import subprocess

        def _esc(s):
            return str(s).replace("'", "''")

        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
            "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
            "$x = $t.GetElementsByTagName('text');"
            "$x.Item(0).InnerText = '%s';"
            "$x.Item(1).InnerText = '%s';"
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($t);"
            "$n = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('VH.Workbench');"
            "$n.Show($toast);"
        ) % (_esc(title), _esc(message))
        flags = 0x08000000  # CREATE_NO_WINDOW
        subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                         creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        print(f"[toast] 发送失败: {e}")
        return False


# ============================================================
# 托盘通知：定期拉取 /api/notifications，交付提醒变化时弹气泡
# ============================================================
def _ensure_aumid(app_id="VH.Workbench", display_name="视频工作台"):
    """确保自己的 AppUserModelID 已注册（系统 toast 必须要有）。"""
    try:
        import winreg
        key = r"Software\Classes\AppUserModelId\%s" % app_id
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_WRITE) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, display_name)
            winreg.SetValueEx(k, "ShowInSettings", 0, winreg.REG_DWORD, 1)
        return True
    except Exception as e:
        print(f"[toast] AUMID 注册失败: {e}")
        return False


def _run_tray_notifier():
    import time as _time
    import json as _j
    import urllib.request
    key = _api_secret()
    headers = {"X-API-KEY": key} if key else {}
    last_overdue = None
    notified_day = ""          # 避免当天重复提醒今日交付
    while True:
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{_SERVER_PORT}/api/notifications",
                headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                d = _j.loads(resp.read().decode("utf-8"))
            if not d.get("ok"):
                raise ValueError("通知数据未就绪")
            overdue = {(p.get("name", ""), p.get("date", "")) for p in d.get("overdue") or []}
            today = len(d.get("today_deliver") or [])
            tday = d.get("today") or ""
            tray = _tray_ref[0]
            if tray is not None and last_overdue is not None:
                new = sorted(overdue - last_overdue)
                if new:
                    names = "、".join(p[0] for p in new[:3])
                    _win_toast("交付提醒 · 新增逾期", f"新增 {len(new)} 个逾期交付：{names}")
            # 今日有交付，且当天还没提醒过 → 弹一次
            if tray is not None and today > 0 and tday != notified_day:
                names = "、".join(x.get("name","") for x in (d.get("today_deliver") or [])[:3])
                try:
                    _win_toast("交付提醒 · 今日交付", f"今日有 {today} 部交付：{names}")
                except Exception:
                    pass
                notified_day = tday
            last_overdue = overdue
        except Exception as e:
            pass  # 后端未就绪时静默重试
        _time.sleep(600)  # 每 10 分钟检查一次


# ============================================================
# Flask /api/quit 注册
# ============================================================
def _register_quit_api(flask_app):
    @flask_app.route("/api/quit", methods=["POST", "GET"])
    def _api_quit():
        try:
            from flask import jsonify
        except ImportError:
            return '{"ok":false}', 500
        print("👋 /api/quit 被调用")
        threading.Thread(target=_do_quit, daemon=True).start()
        return jsonify({"ok": True})

    # 全局搜索热键触发接口：发布 SSE search 事件，前端收到后打开搜索框
    @flask_app.route("/api/_self/global_search", methods=["POST"])
    def _api_global_search():
        try:
            from flask import jsonify
            # 先确保窗口显示（后台/托盘时唤回）；内部按可见性变化触发节流菜单刷新
            try:
                _show_window()
            except Exception:
                pass
            # 发布 SSE 事件，通知前端打开搜索框
            published = False
            try:
                from backend.app import sync_engine
                if sync_engine:
                    sync_engine._sse_publish({"type": "search"})
                    published = len(sync_engine._sse_clients) > 0
            except Exception:
                pass
            return jsonify({"ok": True, "sse_clients": published})
        except Exception:
            return '{"ok":true}', 200

    # 前端触发一条完成通知（写流水 + 浮窗 + 提示音）：
    # 用于“项目已剪辑完成”这类前端定时检测出来的事件
    @flask_app.route("/api/_self/notify_event", methods=["POST"])
    def _api_self_notify_event():
        try:
            from flask import jsonify, request as _rq
            body = _rq.get_json(silent=True) or {}
            ev = {
                "type": (body.get("type") or "done").strip(),
                "project": (body.get("project") or "").strip(),
                "status": "done",
                "title": (body.get("title") or "").strip(),
                "detail": (body.get("detail") or "").strip(),
            }
            try:
                from backend.app import sync_engine as _se
                if _se is not None:
                    _ok = _se._record_notify_event(ev)
                    if _ok:
                        return jsonify({"ok": True})
                    print("[notify] _record_notify_event 未生效，改走 direct bubble")
            except Exception as _e:
                print(f"[notify] 记录失败: {_e}")
            # 备选：直接弹浮窗（带声音）
            _bubble_popup(ev["title"] or "通知",
                          (ev["project"] + "\n" + ev["detail"]).strip())
            return jsonify({"ok": True, "fallback": True})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 当前正在进行的任务（质检 / 回传 / 交付），供悬浮任务窗与任务栏进度使用
    @flask_app.route("/api/tasks/active", methods=["GET"])
    def _api_tasks_active():
        try:
            from flask import jsonify, request as _rq
            if _rq.args.get("demo"):
                return jsonify({"ok": True, "count": 2, "demo": True, "tasks": [
                    {"type": "qa", "kind": "质检", "project": "1054-13203《闪婚错认》",
                     "current": 45, "total": 70, "pct": 64, "tab": "qa"},
                    {"type": "deliver", "kind": "回传", "project": "H0411-13054《租个男友是大佬》",
                     "current": 62, "total": 100, "pct": 62, "tab": "dashboard"},
                ]})

            tasks = []
            running_names = set()

            # ---- 0. 统一任务表（新架构，优先）----
            try:
                import task_registry as _tr0
                for _rt in _tr0.active():
                    running_names.add(_rt.get("project") or "")
                    tasks.append({
                        "type": ("deliver" if _rt.get("kind") in ("deliver", "delivery")
                                 else (_rt.get("kind") or "deliver")),
                        "kind": {"sync": "同步", "deliver": "回传",
                                 "delivery": "交付", "qa": "质检"}.get(
                                     _rt.get("kind"), "任务"),
                        "project": _rt.get("project") or "",
                        "detail": _rt.get("message") or "",
                        "current": int(_rt.get("current") or 0),
                        "total": int(_rt.get("total") or 0),
                        "pct": int(_rt.get("pct") or 0),
                        "tab": "dashboard", "live": True,
                        "path": _rt.get("path") or "",
                    })
            except Exception as _e0:
                print(f"[tasks] registry 读取失败: {_e0}")

            # ---- 1. 质检（运行中）----
            try:
                from backend.app import qa_engine as _qe
                if _qe is not None:
                    try:
                        with _qe._progress_lock:
                            _latest = dict(getattr(_qe, "_latest_progress", {}) or {})
                    except Exception:
                        _latest = {}
                    for _nm, _p in _latest.items():
                        try:
                            if not _qe.is_running(_nm):
                                continue
                        except Exception:
                            continue
                        _tot = int((_p or {}).get("total") or 0)
                        _done = int((_p or {}).get("done") or 0)
                        running_names.add(_nm)
                        tasks.append({
                            "type": "qa", "kind": "质检", "project": _nm,
                            "detail": (_p or {}).get("current_video") or "",
                            "current": _done, "total": _tot,
                            "pct": int(_done * 100 / _tot) if _tot else 0,
                            "tab": "qa", "live": True,
                        })
            except Exception as _e:
                print(f"[tasks] 质检状态读取失败: {_e}")

            # ---- 2. 回传 / 交付（运行中）----
            try:
                from backend.app import sync_engine as _se
                _dt = getattr(_se, "_deliver_tasks", {}) if _se else {}
                for _nm, _t in list((_dt or {}).items()):
                    _st = str((_t or {}).get("status") or "")
                    if _nm in running_names or _st not in ("running", "copying", "start"):
                        continue
                    if _nm in running_names:
                        # 已由统一任务表列出，避免同一项目出现两条重复任务
                        continue
                    _tot = int((_t or {}).get("total") or 0)
                    _cur = int((_t or {}).get("current") or 0)
                    _pct = int((_t or {}).get("pct") or 0)
                    if not _pct and _tot:
                        _pct = int(_cur * 100 / _tot)
                    _msg = str((_t or {}).get("message") or "")
                    _kind = "交付" if "交付" in _msg else "回传"
                    running_names.add(_nm)
                    tasks.append({
                        "type": "deliver", "kind": _kind, "project": _nm,
                        "detail": _msg, "current": _cur, "total": _tot,
                        "pct": min(max(_pct, 0), 99), "tab": "dashboard", "live": True,
                    })
            except Exception as _e:
                print(f"[tasks] 回传状态读取失败: {_e}")

            # ---- 3. 素材同步（库里的 syncing 状态）----
            live = _query_live_projects()
            for _nm, _info in live.items():
                if _info.get("sync_status") == "syncing" and _nm not in running_names:
                    running_names.add(_nm)
                    tasks.append({
                        "type": "sync", "kind": "同步", "project": _nm,
                        "detail": _info.get("sync_progress") or "同步中",
                        "current": 0, "total": 0,
                        "pct": _parse_pct(_info.get("sync_progress")),
                        "tab": "dashboard", "live": True,
                    })

            # ---- 4. 常驻：手工监控项目 + 所有「剪辑中」项目 ----
            monitored = set(_load_monitored())
            try:
                from backend.app import sync_engine as _se_live
            except Exception:
                _se_live = None
            for _nm, _info in live.items():
                if _nm in running_names:
                    continue
                _is_mon = _nm in monitored
                _is_edit = _info.get("custom_status") == "剪辑中"
                if not (_is_mon or _is_edit):
                    continue
                _tot = int(_info.get("total") or 0)
                _cur = int(_info.get("current") or 0)
                # DB 里的 current 经常没同步（永远是 0），改用实时扫描结果（带 10 分钟缓存）
                try:
                    _st = _se_live.get_episode_status(_nm) if _se_live else None
                    if _st and _st.get("ok"):
                        _tot = int(_st.get("total") or _tot or 0)
                        _cur = int(_st.get("current_count") or 0)
                        if _tot and _st.get("missing"):
                            _cur = min(_cur, max(0, _tot - len(_st["missing"])))
                except Exception:
                    pass
                tasks.append({
                    "type": "edit",
                    "kind": "剪辑中" if _is_edit else "监控",
                    "project": _nm,
                    "detail": ("%d/%d 集" % (_cur, _tot)) if _tot else (_info.get("custom_status") or ""),
                    "current": _cur, "total": _tot,
                    "pct": int(_cur * 100 / _tot) if _tot else 0,
                    "tab": "dashboard", "live": False, "pinned": bool(_is_mon),
                })

            # 手工监控但库里查不到的项目（比如已归档），也给一行
            for _nm in monitored:
                if _nm in running_names:
                    continue
                if any(x.get("project") == _nm for x in tasks):
                    continue
                tasks.append({
                    "type": "edit", "kind": "监控", "project": _nm,
                    "detail": "不在当前库", "current": 0, "total": 0, "pct": 0,
                    "tab": "dashboard", "live": False, "pinned": True,
                })

            # 运行中的排前面，其次手工监控，最后剪辑中
            tasks.sort(key=lambda x: (0 if x.get("live") else 1,
                                      0 if x.get("pinned") else 1,
                                      x.get("project") or ""))
            return jsonify({"ok": True, "tasks": tasks, "count": len(tasks)})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e), "tasks": []}), 200

    # 任务卡显示/隐藏（顶栏按钮调用）
    @flask_app.route("/api/_self/toggle_taskcard", methods=["POST", "GET"])
    def _api_toggle_taskcard():
        try:
            from flask import jsonify
            _task_hidden[0] = not _task_hidden[0]
            # 恢复显示时要用上一次缓存的任务列表（传 None 会被当成“无任务”又隐藏）
            try:
                _cached = list(_task_win.get("tasks") or [])
                _now = [] if _task_hidden[0] else _cached
                print(f"[tasks] toggle hidden={_task_hidden[0]} 缓存={len(_cached)} 投递={len(_now)}")
                _bubble_queue.put(("__tasks__", _now, 0, "", None, "", None))
            except Exception as _pe:
                print(f"[tasks] 投递失败: {_pe}")
            print(f"[tasks] 浮窗{'隐藏' if _task_hidden[0] else '显示'}")
            return jsonify({"ok": True, "hidden": _task_hidden[0]})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 刷新监控项目进度（清缓存重扫）
    @flask_app.route("/api/monitored/refresh", methods=["POST", "GET"])
    def _api_monitored_refresh():
        try:
            from flask import jsonify
            names = _load_monitored()
            n_ok = 0
            try:
                from backend.app import sync_engine as _se
            except Exception:
                _se = None
            for n in names:
                try:
                    if _se is not None:
                        _se.get_episode_status(n, force=True)
                        n_ok += 1
                except Exception:
                    pass
            return jsonify({"ok": True, "refreshed": n_ok, "total": len(names)})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # ===== 浮窗监控项目：列表 / 增删 =====
    @flask_app.route("/api/monitored", methods=["GET"])
    def _api_monitored_list():
        try:
            from flask import jsonify
            return jsonify({"ok": True, "projects": _load_monitored()})
        except Exception as e:
            return jsonify({"ok": False, "projects": [], "message": str(e)}), 200

    @flask_app.route("/api/monitored/toggle", methods=["POST"])
    def _api_monitored_toggle():
        try:
            from flask import jsonify, request as _rq
            data = _rq.get_json(silent=True) or {}
            name = str(data.get("name") or "").strip()
            if not name:
                return jsonify({"ok": False, "message": "缺少项目名"}), 200
            lst = _load_monitored()
            if name in lst:
                lst = [x for x in lst if x != name]
                added = False
            else:
                lst.append(name)
                added = True
            _save_monitored(lst)
            print(f"[monitor] {'加入' if added else '移出'}浮窗: {name}（共 {len(lst)} 个）")
            return jsonify({"ok": True, "monitored": added, "projects": lst})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 跳到项目并打开交付预览（浮窗“去回传”按钮）
    @flask_app.route("/api/_self/open_deliver", methods=["POST", "GET"])
    def _api_self_open_deliver():
        try:
            from flask import jsonify, request as _rq
            project = (_rq.args.get("project") or "").strip()
            if not project:
                return jsonify({"ok": False, "message": "缺少 project"}), 400
            try:
                _show_window()
            except Exception:
                pass
            published = False
            try:
                from backend.app import sync_engine as _se
                if _se is not None:
                    _se._sse_publish({"type": "open_deliver", "project": project})
                    published = len(_se._sse_clients) > 0
            except Exception:
                pass
            return jsonify({"ok": True, "project": project, "sse_clients": published})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 唤回窗口并切到指定页签（浮窗按钮用）
    @flask_app.route("/api/_self/goto_tab", methods=["POST", "GET"])
    def _api_self_goto_tab():
        try:
            from flask import jsonify, request as _rq
            tab = (_rq.args.get("tab") or "dashboard").strip() or "dashboard"
            try:
                _show_window()
            except Exception:
                pass
            published = False
            try:
                from backend.app import sync_engine as _se
                if _se is not None:
                    _se._sse_publish({"type": "goto_tab", "tab": tab, "project": _rq.args.get("project", "")})
                    published = len(_se._sse_clients) > 0
            except Exception:
                pass
            return jsonify({"ok": True, "tab": tab, "sse_clients": published})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 成片完成后一键上传分秒帧：开窗 + 开资源管理器定位成片目录 + 复制路径
    @flask_app.route("/api/_self/fm_open", methods=["POST", "GET"])
    def _api_self_fm_open():
        try:
            from flask import jsonify, request as _rq
            import urllib.parse as _up
            project = (_rq.args.get("project") or "").strip()
            if not project:
                return jsonify({"ok": False, "message": "缺少 project"}), 400

            # 1) 成片目录
            out_dir = ""
            try:
                from backend.app import sync_engine as _se
                _p = _se.db.get_project(project) or {}
                _base = (_p.get("group_path") or "").strip()
                if not (_base and os.path.isdir(_base)):
                    _base = (_p.get("production_path") or "").strip()
                if _base and os.path.isdir(_base):
                    _dirs = _se._find_output_dirs(_base, project) or []
                    out_dir = _dirs[0] if _dirs else _base
            except Exception as _e:
                print(f"[fm] 解析成片目录失败: {_e}")

            # 2) 分秒帧链接
            fm_url = ""
            try:
                import json as _j
                lp = os.path.join(BASE_DIR, "data", "fenmiaozhen_links.json")
                if os.path.isfile(lp):
                    with open(lp, "r", encoding="utf-8") as _f:
                        _d = _j.load(_f) or {}
                    fm_url = (_d.get(project) or "").strip()
            except Exception:
                fm_url = ""
            if not fm_url:
                fm_url = "https://app.mediatrack.cn/"

            # 3) 开窗 + 复制路径 + 开资源管理器
            copied = False
            # 复制「部门前缀-项目名」，方便在分秒帧新建项目时直接粘贴
            _label = _fm_project_label(project)
            try:
                copied = _set_clipboard(_label)
            except Exception:
                copied = False
            msg = "已打开分秒帧"
            try:
                ok, m = _open_fm_window(fm_url, "分秒帧 - " + project, project)
                msg = m or msg
            except Exception as _e:
                ok, msg = False, str(_e)
            if out_dir and os.path.isdir(out_dir):
                try:
                    import subprocess as _sp
                    _sp.Popen(["explorer", out_dir])
                except Exception:
                    pass
            return jsonify({"ok": bool(ok), "message": msg,
                            "path": out_dir, "path_copied": copied,
                            "clipboard": _label})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 调试：把某个样式渲染成 PNG（供预览/排查）
    @flask_app.route("/api/_self/bubble_render", methods=["GET", "POST"])
    def _api_self_bubble_render():
        try:
            from flask import jsonify, request as _rq
            style = (_rq.args.get("style") or "light").strip()
            title = (_rq.args.get("title") or "🔍 质检完成").strip()
            message = (_rq.args.get("message") or "H0421 萌宝孵龙蛋 · 通过 68 / 失败 0").strip()
            st_name, st = _bubble_style(style)
            acts = []
            _raw = (_rq.args.get("actions") or "").strip()
            _map = {"copy": ("复制路径", "copy"), "open": ("打开路径", "open"),
                    "goto_qa": ("去质检页", "goto_qa"),
                    "goto_fenji": ("去分集", "goto_fenji"),
                    "fm": ("上传到分秒帧", "fm"),
                    "open_deliver": ("去回传", "open_deliver"),
                }
            for _n in _raw.split(","):
                _k = _n.strip()
                if _k in _map:
                    acts.append(_map[_k])
            img, _rects = _render_bubble_image(st, _accent_for(title), title, message,
                                               "15:30", (_rq.args.get("project") or ""), acts)
            _pg = float(_rq.args.get("progress") or "0" or 0)
            if _pg > 0:
                try:
                    from PIL import ImageDraw as _ID2
                    _dr = _ID2.Draw(img)
                    _bh = int(st.get("bar", 2) or 2)
                    _by = (st["h"] - 10) if acts else (img.height - 10)
                    _track = (44, 45, 52) if st["bg"][0] < 95 else (236, 238, 243)
                    _dr.rounded_rectangle([20, _by, img.width - 20, _by + _bh],
                                          radius=_bh / 2.0, fill=_track)
                    _ac = _accent_hex_for(title, st).lstrip("#")
                    _rgb = tuple(int(_ac[i:i + 2], 16) for i in (0, 2, 4))
                    _dr.rounded_rectangle([20, _by, 20 + int((img.width - 40) * _pg), _by + _bh],
                                          radius=_bh / 2.0, fill=_rgb + (255,))
                except Exception as _e:
                    print(f"[bubble] 预览进度条绘制失败: {_e}")
            if _rq.args.get("inline") == "1":
                import io, base64
                buf = io.BytesIO()
                img.save(buf, "PNG")
                return jsonify(ok=True, style=st_name, image="data:image/png;base64," +
                               base64.b64encode(buf.getvalue()).decode("ascii"))
            outp = os.path.join(BASE_DIR, "data", "bubble_preview_%s.png" % st_name)
            os.makedirs(os.path.dirname(outp), exist_ok=True)
            img.save(outp)
            return jsonify({"ok": True, "style": st_name, "path": outp,
                            "buttons": [a[0] for a in acts]})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 调试：手动弹一个浮窗，验证通知通道
    @flask_app.route("/api/_self/bubble_test", methods=["POST", "GET"])
    def _api_self_bubble_test():
        try:
            from flask import jsonify, request as _rq
            style = (_rq.args.get("style") or "").strip()
            kind = (_rq.args.get("kind") or "").strip()
            # 各状态的示例内容（标题决定配色/声音/按钮）
            SAMPLES = {
                "qa": ("🔍 质检完成", "H0421-13258《萌宝孵龙蛋》 · 通过 68 / 失败 0"),
                "deliver": ("📦 回传完成", "H0411-13054《租个男友是大佬》 · 70 个文件"),
                "delivery": ("🎬 交付完成", "已交付到制作部 000交付"),
                "done": ("✂️ 项目已剪辑完成", "1054-13203《闪婚错认》 · 70/70 集"),
                "error": ("⚠️ 质检失败", "H0338-12739《第七个冬天》 · 失败 3 项"),
            }
            if kind in SAMPLES:
                title, msg = SAMPLES[kind]
                demo_path = ""
                if kind in ("deliver", "delivery"):
                    demo_path = os.path.join(BASE_DIR, "data")
                ok = _bubble_popup(title, msg, project="示例项目",
                                   style=(style or None), path=demo_path)
                return jsonify({"ok": bool(ok), "style": style or "(配置值)", "kind": kind})
            ok = _bubble_popup("🔔 通知样式预览", "这是「%s」样式" % (style or "默认"),
                               style=(style or None))
            return jsonify({"ok": bool(ok), "style": style or "(配置值)"})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 提示音配置：读 / 保存
    @flask_app.route("/api/_self/notify_sound", methods=["GET", "POST"])
    def _api_notify_sound():
        try:
            from flask import jsonify, request as _rq
            if _rq.method == "POST":
                body = _rq.get_json(silent=True) or {}
                cfg = _load_sound_cfg()
                if isinstance(body.get("enabled"), bool):
                    cfg["enabled"] = body["enabled"]
                if "volume" in body:
                    try:
                        cfg["volume"] = max(0.0, min(1.0, float(body["volume"])))
                    except Exception:
                        pass
                if isinstance(body.get("map"), dict):
                    for k, v in body["map"].items():
                        if k in _DEFAULT_SOUND_MAP and v in _SOUND_PATTERNS:
                            cfg["map"][k] = v
                if body.get("style"):
                    _st = str(body["style"]).strip()
                    if _st in _BUBBLE_STYLES:
                        cfg["style"] = _st
                if not _save_sound_cfg(cfg):
                    return jsonify(ok=False, message="写入提示音设置失败")
                return jsonify({"ok": True, "config": cfg})
            cfg = _load_sound_cfg()
            return jsonify({
                "ok": True,
                "config": cfg,
                "sound_sets": {"mist": {k: "mist_" + k for k in _SOUND_KINDS}, "classic": _DEFAULT_SOUND_MAP},
                "patterns": [{"id": k, "label": v} for k, v in _PATTERN_LABELS.items()],
                "kinds": [{"id": k, "label": v} for k, v in _SOUND_KINDS.items()],
                "bubble_styles": [{"id": k, "label": v["label"]} for k, v in _BUBBLE_STYLES.items()],
            })
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 调试：试听提示音 ?kind=qa（按配置） 或 ?pattern=up3（指定音型预览）
    @flask_app.route("/api/_self/sound_test", methods=["POST", "GET"])
    def _api_self_sound_test():
        try:
            from flask import jsonify, request as _rq
            pattern = (_rq.args.get("pattern") or "").strip()
            if pattern:
                if pattern not in _SOUND_PATTERNS:
                    pattern = "up2"
                cfg = _load_sound_cfg()
                volume = _rq.args.get("volume", cfg.get("volume", 0.7), type=float)
                volume = max(0., min(1., volume))
                return jsonify(ok=_play_pattern(pattern, volume), pattern=pattern)
            kind = (_rq.args.get("kind") or "done").strip()
            if kind not in _SOUND_KINDS:
                kind = "done"
            _play_notify_sound(kind)
            return jsonify({"ok": True, "kind": kind})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 调试：走 Windows 原生 toast（独立进程，验证系统通知是否已恢复）
    @flask_app.route("/api/_self/tray_test", methods=["POST", "GET"])
    def _api_self_tray_test():
        try:
            from flask import jsonify
            ok = _win_toast("视频工作台 · 测试", "系统通知测试：看到这条说明 Windows 通知已恢复")
            return jsonify({"ok": bool(ok)})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 200

    # 把窗口强制调到前台（托盘/后台时用）：质检完成等需要用户立刻看到的事件
    @flask_app.route("/api/_self/focus", methods=["POST", "GET"])
    def _api_self_focus():
        try:
            from flask import jsonify
            try:
                _show_window()
            except Exception:
                pass
            # 再叠一层置前：仅短暂 TOPMOST，避免长期压在其他窗口之上
            try:
                hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return jsonify({"ok": True})
        except Exception:
            return '{"ok":false}', 200

    # Premiere CEP 面板跳转定位：先唤回窗口（托盘/最小化时），再广播 SSE jump 事件
    @flask_app.route("/api/_self/jump", methods=["POST", "GET"])
    def _api_self_jump():
        try:
            from flask import jsonify, request as _req
            project = (_req.args.get("project") or _req.form.get("project") or "").strip()
            if not project:
                return jsonify({"ok": False, "message": "缺少 project 参数"}), 400
            # 先确保窗口显示（后台/托盘时唤回），否则跳转高亮发生在不可见窗口里
            try:
                _show_window()
            except Exception:
                pass
            published = False
            try:
                from backend.app import sync_engine
                if sync_engine:
                    sync_engine._sse_publish({"type": "jump", "project": project})
                    published = len(sync_engine._sse_clients) > 0
            except Exception:
                pass
            return jsonify({"ok": True, "project": project, "sse_clients": published})
        except Exception:
            return '{"ok":false}', 200


    # 分秒帧内嵌窗口：软件内打开审片网页（不跳外部浏览器）
    # body: { url, title?, copy_path? }
    #   copy_path：可选，传入项目成片目录路径时自动复制到剪贴板，
    #   方便在分秒帧的上传对话框里直接 Ctrl+V 定位到目录。
    @flask_app.route("/api/_self/fenmiaozhen", methods=["POST"])
    def _api_self_fenmiaozhen():
        try:
            from flask import jsonify, request as _req
        except ImportError:
            return '{"ok":false}', 500
        body = _req.get_json(silent=True) or {}
        url = (body.get("url") or "").strip()
        title = (body.get("title") or "分秒帧").strip() or "分秒帧"
        project = (body.get("project") or "").strip()
        if not url:
            return jsonify({"ok": False, "message": "缺少 url"}), 400
        if not _fm_url_allowed(url):
            return jsonify({"ok": False, "message": "只允许打开分秒帧网址"}), 400

        # 成片目录路径由后端自己解析（不接受前端传任意路径，防越权）
        copy_path = ""
        if project:
            try:
                from backend.app import sync_engine as _se
                _proj = _se.db.get_project(project) or {}
                _base = (_proj.get("group_path") or "").strip()
                if not (_base and os.path.isdir(_base)):
                    _base = (_proj.get("production_path") or "").strip()
                if _base and os.path.isdir(_base):
                    _dirs = _se._find_output_dirs(_base, project) or []
                    _cand = _dirs[0] if _dirs else _base
                    if os.path.isdir(_cand):
                        copy_path = _cand
            except Exception as _pe:
                print(f"[fm] 解析成片目录失败: {_pe}")

        # 前端指定具体文件夹（如「修改文件夹/1203」）时优先用它，但必须在该项目目录内
        folder_abs = (body.get("folder_abs") or "").strip()
        if folder_abs and project and os.path.isdir(folder_abs):
            try:
                from backend.app import sync_engine as _se3
                _p3 = _se3.db.get_project(project) or {}
                _bases = [(_p3.get("group_path") or "").strip(),
                          (_p3.get("production_path") or "").strip()]
                _fa = os.path.abspath(folder_abs)
                for _b in _bases:
                    if _b and os.path.isdir(_b):
                        _ba = os.path.abspath(_b)
                        if _fa == _ba or _fa.startswith(_ba + os.sep):
                            copy_path = folder_abs
                            break
                else:
                    print(f"[fm] 目标文件夹不在项目目录内，已忽略: {folder_abs}")
            except Exception as _fe:
                print(f"[fm] 校验目标文件夹失败: {_fe}")

        copied = False
        if copy_path:
            # 复用已修好的 _set_clipboard（内联版在 64 位下有句柄截断问题）
            if os.path.isdir(copy_path):
                copied = _set_clipboard(copy_path)

        # 仅复制路径、不开窗口（卡片点分秒帧时先跳 tab，只把上传目录准备好）
        if body.get("_no_window"):
            return jsonify({"ok": True, "no_window": True,
                            "path_copied": copied,
                            "copy_path": copy_path if copied else ""})

        # 创建/切换窗口必须在非主线程（Flask 请求线程满足条件）
        ok, msg = _open_fm_window(url, title, project)
        return jsonify({"ok": bool(ok), "message": msg,
                        "path_copied": copied, "copy_path": copy_path if copied else ""})

    # 通用剪贴板接口（桌面端专用）：前端 navigator.clipboard 在 WebView2 里不一定可用，
    # 统一走后端写剪贴板，保证复制路径一定成功。
    @flask_app.route("/api/_self/clipboard", methods=["POST"])
    def _api_self_clipboard():
        try:
            from flask import jsonify, request as _rq
        except ImportError:
            return '{"ok":false}', 500
        # 只允许本机调用（服务监听 0.0.0.0，避免局域网其他机器往这台机器塞剪贴板）
        rip = (_rq.remote_addr or "").strip()
        if rip not in ("127.0.0.1", "::1", "localhost"):
            return jsonify({"ok": False, "message": "仅限本机调用"}), 403
        text = ((_rq.get_json(silent=True) or {}).get("text") or "")
        ok = _set_clipboard(text)
        return jsonify({"ok": bool(ok), "length": len(str(text))})

    # 分秒帧窗口自检（只读）：确认工具条/上传监控/JS 桥是否已注入。
    # 安全：只执行服务端写死的检查脚本，不接受外部传入任意 JS。
    @flask_app.route("/api/_self/fenmiaozhen/probe", methods=["POST"])
    def _api_self_fm_probe():
        try:
            from flask import jsonify, request as _rq
        except ImportError:
            return '{"ok":false}', 500
        w = _fm_window_ref[0]
        if w is None:
            return jsonify({"ok": False, "message": "窗口不存在"})
        script = (
            "(function(){return JSON.stringify({"
            "bars: !!document.getElementById('__fm_bar'),"
            "barBtns: ['__fm_btn_eps','__fm_btn_copy','__fm_btn_jump'].map(function(i){return !!document.getElementById(i);}),"
            "glassy: (function(){var b=document.getElementById('__fm_bar');"
            "if(!b)return null;var cs=getComputedStyle(b);return cs.backdropFilter||cs.webkitBackdropFilter||'';})(),"
            "up: !!document.getElementById('__fm_up'),"
            "hook: !!window.__fmUploadHook,"
            "bridge: !!(window.pywebview && window.pywebview.api),"
            "apiKeys: Object.keys((window.pywebview && window.pywebview.api) || {}),"
            "hasCopy: !!(window.pywebview && window.pywebview.api && window.pywebview.api.copy_clipboard),"
            "hasEps: !!(window.pywebview && window.pywebview.api && window.pywebview.api.get_episodes),"
            "url: location.href"
            "});})()"
        )
        # 可选：从可见页面侧真实发起一次进度回传（验证页面→Python 链路）
        action = (_rq.get_json(silent=True) or {}).get("action")
        _body = _rq.get_json(silent=True) or {}
        sim_out = None
        if action == "proj_search":
            # 验证项目模糊搜索（制作中优先）
            try:
                sim_out = _FmBridge().search_projects(_body.get("kw") or "", 12)
            except Exception as _se:
                sim_out = {"ok": False, "message": str(_se)}
        elif action == "sim_report":
            sim_js = (
                "window.pywebview.api.upload_report("
                "'{\"active\":1,\"loaded\":5242880,\"total\":20971520}'"
                ").then(function(r){return JSON.stringify(r);})"
            )
            try:
                sim_out = w.evaluate_js(sim_js)
            except Exception as _se:
                sim_out = "ERR " + str(_se)
        elif action == "toggle_eps":
            # 模拟页面上点「分集」按钮，看面板是否真的渲染出数据
            try:
                w.evaluate_js(
                    "(function(){var b=document.getElementById('__fm_btn_eps');"
                    "if(b){b.click();}else if(window.__FM_UI_READY__){}" 
                    "if(!document.getElementById('__fm_panel')){"
                    "var e=document.getElementById('__fm_btn_eps');if(e)e.click();}})()"
                )
                time.sleep(1.6)
                sim_out = w.evaluate_js(
                    "(function(){var p=document.getElementById('__fm_panel');"
                    "var l=document.getElementById('__fm_list');"
                    "var t=document.getElementById('__fm_title');"
                    "var s=document.getElementById('__fm_sub');"
                    "return JSON.stringify({panel:!!p,open:p?p.classList.contains('on'):false,"
                    "title:t?t.textContent:null,sub:s?s.textContent:null,"
                    "rows:l?l.children.length:0,text:l?l.textContent.slice(0,160):null});})()"
                )
            except Exception as _se:
                sim_out = "ERR " + str(_se)
        elif action == "sim_copy":
            sim_js = (
                "window.pywebview.api.copy_clipboard("
                "'https://app.mediatrack.cn/from-page-test'"
                ").then(function(r){return JSON.stringify(r);})"
            )
            try:
                sim_out = w.evaluate_js(sim_js)
            except Exception as _se:
                sim_out = "ERR " + str(_se)
            # 桥调用是异步的：必须等一会儿再读剪贴板，否则读到的是上一次的旧值
            time.sleep(0.9)
            # 直接读回剪贴板，确认页面请求真的写进去了
            try:
                import ctypes as _c
                _u = _c.windll.user32
                _k = _c.windll.kernel32
                _k.GlobalLock.restype = _c.c_void_p
                _k.GlobalLock.argtypes = [_c.c_void_p]
                _u.OpenClipboard.argtypes = [_c.c_void_p]
                _u.GetClipboardData.restype = _c.c_void_p
                _u.GetClipboardData.argtypes = [_c.c_uint]
                clip = ""
                if _u.OpenClipboard(None):
                    try:
                        _h = _u.GetClipboardData(13)
                        if _h:
                            _p = _k.GlobalLock(_c.c_void_p(_h))
                            if _p:
                                clip = _c.wstring_at(_p)
                                _k.GlobalUnlock(_c.c_void_p(_h))
                    finally:
                        _u.CloseClipboard()
                sim_out = {"bridge": sim_out, "clipboard": clip.rstrip("\x00")}
            except Exception as _ce:
                sim_out = {"bridge": sim_out, "clipboard_err": str(_ce)}

        try:
            raw = w.evaluate_js(script)
            return jsonify({"ok": True, "result": raw,
                            "sim": sim_out,
                            "upload_state": _fmup.snapshot(),
                            "uploading": _fmup.is_uploading()})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)})

    # 上传状态模拟（仅自检用：不写业务数据，只翻转瞬态状态机）
    @flask_app.route("/api/_self/fenmiaozhen/upload_sim", methods=["POST"])
    def _api_self_fm_upload_sim():
        try:
            from flask import jsonify, request as _rq
        except ImportError:
            return '{"ok":false}', 500
        b = _rq.get_json(silent=True) or {}
        return jsonify(_fmup.report(b.get("active"), b.get("loaded"), b.get("total")))

    # 关闭分秒帧窗口（不销毁主窗口）
    @flask_app.route("/api/_self/fenmiaozhen/close", methods=["POST"])
    def _api_self_fenmiaozhen_close():
        try:
            from flask import jsonify
        except ImportError:
            return '{"ok":false}', 500
        w = _fm_window_ref[0]
        if w is None:
            return jsonify({"ok": True, "message": "窗口不存在"})
        try:
            w.destroy()
        except Exception as e:
            print(f"[fm] 关闭窗口失败: {e}")
        _fm_window_ref[0] = None
        return jsonify({"ok": True})


# ============================================================
# Flask + waitress
# ============================================================
_server_ready = threading.Event()

def _run_server():
    try:
        from backend.app import create_app
        app = create_app()
        _flask_app[0] = app
        _register_quit_api(app)
        import waitress
        # 监听地址：从 config.yaml 读取 web.host（默认 0.0.0.0，便于通过 Tailscale 等内网访问）。
        # 若仅本机使用可改回 127.0.0.1。
        _host = "0.0.0.0"
        try:
            import yaml as _y
            _cfg_path = os.path.join(BASE_DIR, "backend", "config.yaml")
            if os.path.isfile(_cfg_path):
                with open(_cfg_path, "r", encoding="utf-8") as _f:
                    _cfg = _y.safe_load(_f) or {}
                _h = (_cfg.get("web", {}) or {}).get("host") or ""
                if _h:
                    _host = _h
        except Exception:
            pass
        # waitress 线程池：SSE 长连接 + NAS 扫描/同步等耗时操作会占用线程，
        # 16 线程在长时间运行/多连接时可能被占满导致 HTTP 请求排队无响应。
        # 提高到 32 并设置超时，避免资源耗尽。
        waitress.serve(app, host=_host, port=_SERVER_PORT, threads=32)
    except SystemExit:
        pass
    except Exception as e:
        print(f"[server] Flask 异常: {e}")
        traceback.print_exc()
    finally:
        _server_ready.set()


# ============================================================
# 主流程
# ============================================================
def _main():
    import webview

    # 1. Flask daemon
    threading.Thread(target=_run_server, daemon=True).start()

    # 2. 等 Flask 就绪
    print("🚀 视频工作台 启动中...")
    deadline = time.time() + 10
    import urllib.request
    while time.time() < deadline:
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{_SERVER_PORT}/api/health", timeout=0.5)
            break
        except Exception:
            time.sleep(0.15)
    print(f"✅ 服务就绪 http://127.0.0.1:{_SERVER_PORT}")

    # 3. 托盘 daemon（后台线程跑 pystray 主循环）
    try:
        _ensure_aumid()
        print("✅ 通知应用标识(AUMID)已就绪")
    except Exception as e:
        print(f"[toast] AUMID 初始化异常: {e}")
    threading.Thread(target=_run_tray, daemon=True).start()
    print("✅ 系统托盘已就绪")

    # 3.4 托盘交付提醒（后台定期拉取通知，变化时弹气泡）
    try:
        threading.Thread(target=_run_tray_notifier, daemon=True).start()
        print("📣 托盘交付提醒已启动")
    except Exception as e:
        print(f"[tray] 交付提醒启动失败: {e}")

    # 3.42 进行中任务悬浮卡 + 任务栏进度
    try:
        _ensure_bubble_worker()      # 先拉起 Tk 线程，任务卡靠它渲染
        threading.Thread(target=_tasks_poller, daemon=True).start()
        print("📋 任务悬浮卡/任务栏进度已启动")
    except Exception as e:
        print(f"[tasks] 悬浮卡启动失败: {e}")

    # 3.44 剪辑完成检测（后端主动扫描，页面关着也能收到）
    try:
        _start_edit_watch()
    except Exception as e:
        print(f"[edit-watch] 启动失败: {e}")

    # 3.45 完成事件托盘气泡：质检/回传/交付/剪辑同步完成时，即使窗口在后台
    # 也能从右下角弹出气泡（pystray 的 balloon 通知）
    try:
        from backend.app import sync_engine as _se_for_tray
        if _se_for_tray is not None:
            def _tray_bubble(title, message, project="", path="", actions=None):
                if not _bubble_popup(title, message, project=project, path=path,
                                     actions=actions):
                    _win_toast(title, message)
            _se_for_tray.notify_hook = _tray_bubble
            print("✅ 完成事件托盘气泡已挂载")
    except Exception as e:
        print(f"[tray] 气泡通知挂载失败: {e}")

    # 3.5 全局热键（唤回窗口，实际组合见线程日志）
    try:
        threading.Thread(target=_run_global_hotkey, daemon=True).start()
    except Exception as e:
        print(f"[hotkey] 全局热键启动失败: {e}")

    # 4. WebView 窗口（主线程阻塞）
    window = webview.create_window(
        title=APP_TITLE,
        url=f"http://127.0.0.1:{_SERVER_PORT}/",
        width=1400, height=900,
        min_size=(1100, 700),
        text_select=True,
        resizable=True,
    )
    _window_ref[0] = window

    # 窗口标题栏/任务栏图标（Win32）：等窗口真正创建后再设
    def _apply_window_icon():
        import time as _t2
        _t2.sleep(2.0)
        _set_app_icon()
    threading.Thread(target=_apply_window_icon, daemon=True).start()

    # 注册分秒帧上传完成后的提醒回调（托盘气泡）
    try:
        _fmup.set_done_callback(_fm_notify_upload_done)
        print("[fm] 上传完成提醒已就绪")
    except Exception as e:
        print(f"[fm] 上传完成提醒注册失败: {e}")

    # 应用启动设置（最小化到托盘 / 自动扫描）
    try:
        _apply_startup_settings()
    except Exception as e:
        print(f"[startup] 应用启动设置异常: {e}")

    # 关闭按钮 → 隐藏到托盘而非退出
    def _on_closing():
        print("[webview] 用户关闭窗口 → 隐藏到托盘")
        _hide_window()  # 内部按可见性变化触发节流菜单刷新
        return False  # 取消默认关闭行为

    try:
        window.events.closing += _on_closing
    except Exception:
        pass

    # WebView profile：必须持久化，否则分秒帧每次重启都要重新登录
    # （pywebview 默认 private_mode=True，cookie/localStorage 全在内存里，退出即丢）
    _profile_dir = os.path.join(BASE_DIR, "data", "webview_profile")
    _private = True
    try:
        os.makedirs(_profile_dir, exist_ok=True)
        _probe = os.path.join(_profile_dir, ".writetest")
        with open(_probe, "w", encoding="utf-8") as _pf:
            _pf.write("ok")
        os.remove(_probe)
        _private = False
        print(f"[webview] 使用持久化 profile: {_profile_dir}")
    except Exception as _pe:
        print(f"[webview] profile 目录不可用，回退到私密模式: {_pe}")

    try:
        webview.start(gui="edgechromium", debug=False,
                      private_mode=_private,
                      storage_path=(None if _private else _profile_dir))
    finally:
        print("👋 WebView 主线程退出，清理中...")
        if _mutex:
            try:
                ctypes.windll.kernel32.CloseHandle(_mutex)
            except Exception:
                pass
        os._exit(0)


if __name__ == "__main__":
    try:
        _main()
    except Exception as e:
        print(f"❌ 致命错误: {e}")
        traceback.print_exc()
        if not _is_pythonw:
            input("按回车退出...")
        sys.exit(1)
    finally:
        try:
            if _is_pythonw and _logger:
                _logger.close()
        except:
            pass
