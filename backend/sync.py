"""同步职责：robocopy 同步、源目录解析、交付路径计算。"""
import os
import os as _os
import re
import shutil
import shutil as _shutil
import subprocess
import subprocess as _sp
import logging
import threading
import time
import fnmatch
import hashlib
import stat
import tempfile
from pathlib import Path
from datetime import datetime
from scan import find_dir_recursive
from scan import find_dir_fuzzy
from utils import decode_output
from output_dir_util import get_output_dir_name as _resolve_output_dir_name
from output_dir_util import get_delivery_folder_name as _resolve_delivery_folder_name

logger = logging.getLogger(__name__)

ROBOCOPY_BASE = ["/E", "/R:1", "/W:1", "/NP", "/NFL", "/NDL"]
ROBOCOPY_FAST = ["/MT:8"] + ROBOCOPY_BASE       # 多线程快速复制
ROBOCOPY_XCOPY_CMD = ["cmd", "/c", "xcopy", "/E", "/I", "/Y"]
CMD_MKDIR_CMD = ["cmd", "/c", "mkdir"]
TIMEOUT_MKDIR = 30
TIMEOUT_XCOPY_SMALL = 120
TIMEOUT_XCOPY_BIG = 600
TIMEOUT_ROBOCOPY_FAST = 3600      # 一键交付 → 制作部
TIMEOUT_ROBOCOPY_SYNC = 7200      # 组内 → 制作部同步

def _exec(cmd, timeout, label="", unc_alt=None):
    """统一 subprocess.run 封装。
    cmd: [exe, arg1, ...]
    timeout: 超时秒
    label: 日志标签
    unc_alt: 如果 timeout 触发，用 UNC 路径的备选命令 (list)
    返回 (ok: bool, msg: str, returncode: int)
    """
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout)
        rc = result.returncode
        if rc < 8 and rc != -9:
            return True, "ok", rc
        err = decode_output(result.stderr)[:500] \
            if result.stderr else "rc=%d" % rc
        return False, err, rc
    except subprocess.TimeoutExpired:
        if unc_alt:
            logger.warning("%s 超时，尝试 UNC 备选", label)
            try:
                result = subprocess.run(unc_alt, capture_output=True, timeout=timeout)
                rc = result.returncode
                if rc < 8:
                    return True, "ok (unc)", rc
                err = decode_output(result.stderr)[:500] \
                    if result.stderr else "rc=%d" % rc
                return False, "UNC 备选失败: " + err, rc
            except Exception as e:
                return False, "UNC 备选异常: " + str(e), -1
        return False, "超时（超过 %d 秒）" % timeout, -1
    except Exception as e:
        return False, str(e), -1

def _exec_popen(cmd, label=""):
    """启动 robocopy Popen 句柄，返回 (proc, pid)。"""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return proc, proc.pid



class CopyProgress:
    """计数只含已核验的文件。系统复制占待复制部分的一半，另一半留给校验。"""
    def __init__(self, total, progress, transfer):
        self.total = total
        self.progress = progress
        self.transfer = transfer
        self.done = self.pct = 0
        self.copied = False

    def tick(self, message, fraction=0):
        if self.transfer:
            units = min(self.done + fraction, self.total)
            if self.copied:
                units = (self.total + units) / 2
            self.pct = min(99, max(self.pct, int(100 * units / self.total)))
            self.transfer(self.done, self.total, self.pct, message)

    def copying(self, current, count, pct, message):
        if message.startswith("已复制"):
            message = "已复制 %d/%d 文件" % (current, count)
        self.tick(message, count * pct / 200)

    def checked(self):
        self.done += 1
        if self.progress:
            self.progress(self.done, self.total)


class SyncMixin:
    def _to_unc(self, path):
        """将盘符路径转为 UNC 路径（管理员进程用 cmd+UNC 绕过权限隔离）"""
        path = path.replace("/", "\\")
        for drive, unc in self._unc_map.items():
            d = drive.rstrip(":") + ":"
            if path.upper().startswith(d.upper()):
                rest = path[len(d):].lstrip("\\")
                return os.path.join(unc, rest)
        return path

    # ===== 自动推断项目总集数（从素材/剧本文件夹） =====
    # 素材文件夹关键词（各部门命名可能不同）
    # 强关键词：命中即视为素材目录
    _MATERIAL_STRONG_KEYWORDS = ("视频素材", "抽卡素材", "视频原素材")
    # 弱关键词：含"素材"但需排除干扰（配音素材/音频素材/音色素材等）
    _MATERIAL_WEAK_KEYWORDS = ("素材",)
    _MATERIAL_EXCLUDE_KEYWORDS = ("配音素材", "音频素材", "音色素材", "声音素材", "配乐素材")
    # 剧本分集关键词（剧本文件夹里按集分集的子目录）
    _SCRIPT_FOLDER_KEYWORDS = ("剧本", "分集")

    @staticmethod
    def _extract_episode_number_from_name(s):
        """从名字提取集号，失败返回 None。
        支持：第N集 / N_ / N@ / N- / N. / 开头数字 / N集 / N-1-v01。"""
        if not s:
            return None
        m = re.search(r'第\s*(\d+)\s*集', s)
        if m:
            return int(m.group(1))
        m = re.match(r'^\s*(\d{1,3})\s*(?:[_@\-\.]|集| )', s)
        if m:
            return int(m.group(1))
        m = re.search(r'(\d{1,3})\s*集', s)
        if m:
            return int(m.group(1))
        m = re.match(r'^(\d{1,3})-', s)
        if m:
            return int(m.group(1))
        return None

    def _collect_episode_numbers(self, root, maxdepth=2):
        """递归收集目录下所有集号（子目录+文件名）。"""
        eps = set()

        def _walk(path, depth):
            if depth > maxdepth:
                return
            try:
                items = os.listdir(path)
            except OSError:
                return
            for item in items:
                ip = os.path.join(path, item)
                n = self._extract_episode_number_from_name(item)
                if os.path.isdir(ip):
                    if n:
                        eps.add(n)
                    _walk(ip, depth + 1)
                elif n:
                    eps.add(n)
        _walk(root, 0)
        return eps

    def _is_material_dirname(self, name):
        """判断目录名是否为素材目录：强关键词命中即算；弱关键词(素材)需排除配音/音频等干扰。"""
        if not name:
            return False
        if any(k in name for k in self._MATERIAL_STRONG_KEYWORDS):
            return True
        if any(k in name for k in self._MATERIAL_WEAK_KEYWORDS):
            # 排除 配音素材/音频素材/音色素材 等非视频素材
            if any(x in name for x in self._MATERIAL_EXCLUDE_KEYWORDS):
                return False
            return True
        return False

    def _find_material_folders(self, group_path):
        """在项目目录里定位所有素材文件夹（视频素材/抽卡素材），返回列表。
        强关键词目录排在前，便于优先取视频素材。"""
        if not group_path or not os.path.isdir(group_path):
            return []
        strong, weak = [], []
        try:
            for s in os.listdir(group_path):
                full = os.path.join(group_path, s)
                if not os.path.isdir(full):
                    continue
                if any(k in s for k in self._MATERIAL_STRONG_KEYWORDS):
                    strong.append(full)
                elif self._is_material_dirname(s):
                    weak.append(full)
        except OSError:
            return []
        return strong + weak

    def _find_material_folder(self, group_path):
        """兼容旧调用：返回第一个（优先强关键词）素材文件夹，找不到返回 None。"""
        dirs = self._find_material_folders(group_path)
        return dirs[0] if dirs else None

    def auto_detect_total_episodes(self, project_name):
        """自动推断项目总集数：扫描素材文件夹（视频素材/抽卡素材），
        递归收集集号，取最大集号 = 总集数。返回 int（0 表示无法推断）。
        优先扫组内路径，若无素材则回退到制作部路径。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return 0
        # 候选路径：组内 > 制作部
        candidates = []
        gp = proj.get("group_path", "") or ""
        if gp:
            candidates.append(gp)
        pp = proj.get("production_path", "") or ""
        if pp and pp not in candidates:
            candidates.append(pp)
        best = 0
        for root in candidates:
            if not os.path.isdir(root):
                continue
            # 遍历所有候选素材目录（视频素材优先），取识别出的最大集号
            for mat in self._find_material_folders(root):
                eps = self._collect_episode_numbers(mat)
                if eps:
                    best = max(best, max(eps))
            if best > 0:
                return best
        return best

    def auto_set_total_episodes(self, project_name):
        """同步后自动推断并填入总集数（仅当当前为 0 时）。返回 (ok, msg, detected)。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在", 0
        if (proj.get("total_episodes") or 0) > 0:
            return True, "已有集数，无需自动推断", proj.get("total_episodes")
        detected = self.auto_detect_total_episodes(project_name)
        if detected > 0:
            if not self.db.fill_missing_episode_total(project_name, detected):
                current = self.db.get_project(project_name)
                if not current:
                    return False, "项目不存在", 0
                return True, "已保留当前集数", current["total_episodes"]
            logger.info("自动推断总集数: %s -> %d 集", project_name, detected)
            return True, "已自动推断总集数: %d 集" % detected, detected
        return False, "未能自动推断总集数（未找到素材文件夹或无法识别集号）", 0

    @staticmethod
    def _count_dir_stats(path):
        """递归统计目录下的文件数量和总大小。"""
        file_count = 0
        total_size = 0
        if not os.path.isdir(path):
            return 0, 0
        for dirpath, _dirnames, filenames in os.walk(path):
            for fn in filenames:
                try:
                    fp = os.path.join(dirpath, fn)
                    total_size += os.path.getsize(fp)
                    file_count += 1
                except OSError:
                    pass
        return file_count, total_size

    def _copy_explorer(self, src, dst, timeout=7200):
        """启动 VBS 独立子进程调用 Shell.Application.CopyHere，弹出原生复制进度窗口。

        用 VBS + wscript.exe 独立子进程而非 Python 直接调用 COM，
        是因为独立 GUI 进程在任何 Session 下都能确保弹出 Shell 进度窗口。
        """
        if not os.path.isdir(src):
            return False, "源目录不存在: " + src

        os.makedirs(dst, exist_ok=True)

        # 只判断“源目录是否为空”：用轻量顶层计数即可，
        # 不再整目录递归（源也在 NAS 时，递归统计本身就是一次全盘遍历）
        try:
            with os.scandir(src) as _it:
                has_any = any(True for _ in _it)
        except OSError:
            has_any = False
        if not has_any:
            return True, "空目录无需复制"

        # 写 VBS 脚本到临时目录
        vbs_path = os.path.join(
            _os.environ.get("TEMP", _os.getcwd()),
            "_sync_copy_helper.vbs"
        )
        try:
            vbs_lines = [
                'Set oS = CreateObject("Shell.Application")',
                'Set oSrc = oS.Namespace(WScript.Arguments(0))',
                'Set oDst = oS.Namespace(WScript.Arguments(1))',
                'If oSrc Is Nothing Then WScript.Quit 1',
                'If oDst Is Nothing Then WScript.Quit 2',
                'oDst.CopyHere oSrc.Items(), 0',
            ]
            with open(vbs_path, "w", encoding="utf-8") as f:
                f.write("\n".join(vbs_lines))
        except Exception as e:
            logger.warning("写 VBS 脚本失败: %s", e)
            return False, "VBS 脚本写入失败"

        try:
            proc = subprocess.Popen(
                ["wscript.exe", vbs_path, src, dst],
                creationflags=0
            )
        except FileNotFoundError:
            try:
                _os.remove(vbs_path)
            except OSError:
                pass
            return False, "wscript.exe 未找到"

        logger.info(
            "已启动 VBS CopyHere (pid=%d), 等待复制完成...", proc.pid)

        # 轻量等待：只比对顶层条目名 + 进度指纹，不递归统计
        try:
            src_names = set(os.listdir(src))
        except OSError:
            src_names = set()

        start_time = time.time()
        stable_count = 0
        last_sig = None

        try:
            while True:
                time.sleep(2.0)
                elapsed = time.time() - start_time
                if elapsed > timeout:
                    proc.kill()
                    logger.warning("VBS CopyHere 超时 (%ds)", timeout)
                    return False, "复制超时"

                rc = proc.poll()
                sig = self._quick_dst_signature(dst)
                ready = bool(src_names) and self._all_items_in_dst(src, dst)
                if ready and sig == last_sig:
                    stable_count += 1
                else:
                    stable_count = 0
                last_sig = sig

                # 进程已退出 + 条目齐 → 完成
                if rc is not None:
                    if ready:
                        fc, fs = self._count_dir_stats(dst)
                        if rc == 0:
                            return True, "资源管理器复制完成 (%d 文件, %.1f MB)" % (
                                fc, fs / 1024 / 1024)
                        return False, "VBS 退出码 %d" % rc
                    fc, fs = self._count_dir_stats(dst)
                    return False, "VBS 退出码 %d（目标未齐，%d 文件）" % (rc, fc)

                # 进程还活着，但条目齐且连续无变化 → CopyHere 已完成
                if stable_count >= 3:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                    fc, fs = self._count_dir_stats(dst)
                    return True, "资源管理器复制完成 (%d 文件, %.1f MB)" % (
                        fc, fs / 1024 / 1024)

        finally:
            try:
                _os.remove(vbs_path)
            except OSError:
                pass

    @staticmethod
    def _is_desktop_opt(key):
        return os.environ.get(f"DRAMA_DESKTOP_{key}") == "1"

    def _precheck_copy(self, src, dst):
        """桌面版前置健康检查。返回 (ok: bool, msg: str)。"""
        if not self._is_desktop_opt("PRECHECK"):
            return True, ""
        # 1. UNC / 路径可达（3s 超时）
        try:
            import socket
            import threading
            reachable = [False]
            def _probe():
                try:
                    if os.path.exists(src):
                        reachable[0] = True
                except Exception:
                    pass
            t = threading.Thread(target=_probe, daemon=True)
            t.start()
            t.join(timeout=3.0)
            if not reachable[0]:
                return False, f"源路径不可达：{src}（NAS 断开？）"
        except Exception:
            pass
        # 2. 源文件是否被占用（试独占打开一个文件）
        if os.path.isfile(src):
            try:
                fd = os.open(src, os.O_RDWR | os.O_EXCL)
                os.close(fd)
            except OSError as e:
                return False, f"源文件被占用（可能 Premiere 正在使用）: {e}"
        return True, ""

    def _copy_desktop_com(self, src, dst, timeout=7200):
        """桌面版优化：直接 pywin32 COM 调 Shell.Application.CopyHere。
        比 VBS 子进程更稳：同 Session、无进程存活轮询、无写临时文件。

        性能注意：等待期间只能用轻量探测（顶层条目名比对）。
        绝不能每秒对目标目录跑 os.walk + 逐文件 getsize —— 目标在 NAS 上时
        这相当于把整目录树重新拉一遍，会和拷贝进程抢 SMB 带宽，越拷越卡。
        递归统计只在整个复制结束后做一次，仅用于回报文件数/大小。
        """
        try:
            import pythoncom
            from win32com.client import Dispatch
        except ImportError:
            return False, "pywin32 不可用"
        if not os.path.isdir(src):
            return False, "源目录不存在: " + src
        os.makedirs(dst, exist_ok=True)
        pythoncom.CoInitialize()
        try:
            shell = Dispatch("Shell.Application")
            folder_src = shell.Namespace(src)
            folder_dst = shell.Namespace(dst)
            if folder_src is None:
                return False, "Shell 找不到源目录"
            if folder_dst is None:
                return False, "Shell 找不到目标目录"
            items = folder_src.Items()
            item_count = items.Count
            logger.info("桌面 COM CopyHere: %s → %s (%d 项)", src, dst, item_count)
            folder_dst.CopyHere(items, 0)  # 0 = 默认（弹系统进度对话框）

            # 关键：CopyHere 是异步的，Shell 在后台线程里拷。
            # 当前线程是 STA，必须定期 PumpWaitingMessages()，
            # 否则 Shell 的复制窗口收不到消息泵 → 复制会挂住不动
            # （表现为日志只停在“桌面 COM CopyHere”一行，状态永远 10%）。
            try:
                src_names = set(os.listdir(src))
            except OSError:
                src_names = set()
            start = time.time()
            stable = 0
            last_sig = None
            last_change = time.time()
            while True:
                # 泵消息：让 Shell 复制窗口能响应，这是不卡死的前提
                try:
                    pythoncom.PumpWaitingMessages()
                except Exception:
                    pass
                time.sleep(0.5)
                if time.time() - start > timeout:
                    return False, "COM 复制超时"
                sig = self._quick_dst_signature(dst)
                ready = bool(src_names) and self._all_items_in_dst(src, dst)
                if sig != last_sig:
                    last_change = time.time()
                if ready and sig == last_sig:
                    stable += 1
                    if stable >= 3:      # 顶层齐 + 连续 3 轮（≈1.5 秒）无变化
                        fc, fs = self._count_dir_stats(dst)
                        return True, f"桌面 COM 复制完成 ({fc} 文件, {fs/1024/1024:.1f} MB)"
                else:
                    stable = 0
                # 顶层名字已齐，只是指纹因元数据刷写而持续变化：
                # 多等一会儿就认定完成，不要卡到超时（否则会误判失败 → 重复拷贝）
                if ready and (time.time() - last_change) > 30 and stable >= 1:
                    fc, fs = self._count_dir_stats(dst)
                    return True, f"桌面 COM 复制完成 ({fc} 文件, {fs/1024/1024:.1f} MB)"
                # 死亡检测：进度指纹长时间（默认 15 分钟）完全不变且顶层未齐 →
                # 复制已死（权限/网络/用户取消），主动返回失败
                if not ready and (time.time() - last_change) > 900:
                    fc, fs = self._count_dir_stats(dst)
                    return False, "COM 复制停滞（目标未齐，%d 文件）" % fc
                last_sig = sig
        finally:
            pythoncom.CoUninitialize()

    def _quick_dst_signature(self, dst):
        """轻量“目标目录进度指纹”：只看顶层，不递归。

        返回 (顶层条目数, 顶层文件总字节, 子目录直接子项数合计)。
        在 NAS 上代价 ≈ 顶层条目数的 stat 次数（几十），
        比递归 os.walk + 逐文件 getsize 便宜两个数量级。

        用途：判断 CopyHere 是否还在写（大文件写入时总字节会涨）。
        """
        files = 0
        total = 0
        children = 0
        try:
            with os.scandir(dst) as it:
                for e in it:
                    try:
                        if e.is_file(follow_symlinks=False):
                            files += 1
                            total += e.stat(follow_symlinks=False).st_size
                        elif e.is_dir(follow_symlinks=False):
                            try:
                                with os.scandir(e.path) as it2:
                                    children += sum(1 for _ in it2)
                            except OSError:
                                pass
                    except OSError:
                        pass
        except OSError:
            pass
        return (files, total, children)

    def _all_items_in_dst(self, src, dst):
        """检查 src 下的所有文件/子目录是否都在 dst 里出现了（快速完成判定）"""
        try:
            src_names = set(os.listdir(src))
            dst_names = set(os.listdir(dst))
            return src_names.issubset(dst_names)
        except Exception:
            return False

    @staticmethod
    def _real_path(path):
        path = Path(path).absolute()
        # 拒绝符号链接和 Windows 目录联接，避免越过指定目标。
        for part in (path, *path.parents):
            try:
                st = part.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError("不允许通过链接复制: " + str(part))
        return path.resolve()

    @staticmethod
    def _source_tree(root, patterns=(), *, include_file=None, skip_root_dirs=()):
        entries = {}
        def visit(folder):
            with os.scandir(folder) as it:
                for entry in it:
                    if any(fnmatch.fnmatch(entry.name, pat) for pat in patterns):
                        continue
                    rel = Path(entry.path).relative_to(root)
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                        raise ValueError("源目录包含链接: " + str(rel))
                    if stat.S_ISDIR(st.st_mode):
                        if len(rel.parts) == 1 and entry.name in skip_root_dirs:
                            continue
                        entries[rel] = None
                        visit(entry.path)
                    elif stat.S_ISREG(st.st_mode):
                        if include_file is not None and not include_file(rel, st.st_size):
                            continue
                        entries[rel] = (st.st_size, st.st_mtime_ns)
                    else:
                        raise ValueError("不支持的文件: " + str(rel))
        visit(root)
        if not any(value is not None for value in entries.values()):
            raise ValueError("没有可复制文件")
        return entries

    @staticmethod
    def _digest(path, pulse=None, expected_size=None):
        h = hashlib.sha256()
        read = 0
        last = time.monotonic()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                h.update(chunk)
                read += len(chunk)
                if pulse and time.monotonic() - last >= .5:
                    pulse(read)
                    last = time.monotonic()
        if expected_size is not None and read != expected_size:
            raise OSError("读取长度异常: %d/%d 字节" % (read, expected_size))
        return h.digest()

    def _verify_pair(self, src, dst, rel, info, copied, tick):
        """只重试读取，不重新复制。区分读取故障与证实的内容冲突。"""
        source, target = Path(src) / rel, Path(dst) / rel
        label = ("核验新文件" if copied else "校验已有文件") + " · " + target.name
        def digest(path, offset):
            def pulse(n):
                tick(label, (offset + n) / (2 * max(1, info[0])))
            return self._digest(path, pulse if tick else None, info[0])

        if tick:
            tick(label)
        for attempt in range(3):
            try:
                before = target.lstat()
                if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
                    raise ValueError("目标不是普通文件: " + str(rel))
                if before.st_size != info[0]:
                    reason = "大小不同"
                else:
                    source_hash = digest(source, 0)
                    target_hash = digest(target, info[0])
                    after = target.lstat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise OSError("校验期间目标发生变化")
                    if source_hash == target_hash:
                        return after.st_mtime_ns
                    reason = "内容不同"
                st = source.stat()
                if (st.st_size, st.st_mtime_ns) != info:
                    raise ValueError("源文件仍在变化: " + str(rel))
                # 刚完成的系统复制可能仍在刷新共享目录元数据，只再读一次。
                if not copied or attempt:
                    prefix = "复制后核验失败，源与目标" if copied else "同名文件"
                    raise ValueError(prefix + reason + "，已保留原文件: " + str(rel))
            except OSError as exc:
                if attempt == 2:
                    raise OSError("校验读取失败，已保留文件: %s (%s)" % (rel, exc)) from exc
                logger.warning("校验读取失败，准备重试 %s: %s", rel, exc)
            if tick:
                tick("重试校验 · " + target.name)
            time.sleep(.3 * (attempt + 1))

    def _dst_already_complete(self, src, dst, entries=None, *, content=True, strict=False,
                              copied=False, tick=None, checked=None, stamps=None, include_file=None):
        """回传的布尔检查保留原语义。同步严格检查时传递真实错误。"""
        try:
            if entries is None:
                entries = self._source_tree(src, include_file=include_file)
            for rel, info in entries.items():
                dest = Path(dst) / rel
                if info is None:
                    if dest.is_symlink() or not dest.is_dir():
                        raise ValueError("目标目录校验失败: " + str(rel))
                elif content:
                    stamp = self._verify_pair(src, dst, rel, info, copied, tick)
                    if stamps is not None:
                        stamps[rel] = stamp
                    if checked:
                        checked()
                elif stamps is None or rel not in stamps:
                    if dest.is_symlink() or not dest.is_file() or os.path.getsize(dest) != info[0]:
                        raise ValueError("目标文件校验失败: " + str(rel))
                else:
                    # 共享盘可能稍后才刷新修改时间。仅重读变动项，不能凭时间戳判冲突。
                    st = dest.lstat()
                    if (not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
                            or (st.st_size, st.st_mtime_ns) != (info[0], stamps[rel])):
                        self._verify_pair(src, dst, rel, info, False, tick)
            return bool(entries)
        except (OSError, ValueError):
            if strict:
                raise
            return False

    def _copy_dir(self, src, dst, exclude_patterns, progress=None, transfer_progress=None, *,
                  include_file=None, skip_root_dirs=()):
        """按相对路径增量复制。独占发布已校验文件，不清理目标中已有内容。"""
        try:
            if not src or not dst:
                raise ValueError("缺少复制路径")
            src, dst = self._real_path(src), self._real_path(dst)
            if src == dst or src in dst.parents or dst in src.parents:
                raise ValueError("源目录与目标目录重叠")
            patterns = exclude_patterns or ()
            if transfer_progress:
                transfer_progress(0, 0, 0, "扫描源目录")
            entries = self._source_tree(src, patterns, include_file=include_file, skip_root_dirs=skip_root_dirs)
            dst.mkdir(parents=True, exist_ok=True)
            total = sum(info is not None for info in entries.values())
            status = CopyProgress(total, progress, transfer_progress)
            existing, pending, stamps = {}, {}, {}
            status.tick("检查目标目录")
            last = time.monotonic()
            for rel, info in entries.items():
                if time.monotonic() - last >= .5:
                    status.tick("检查目标目录 · " + rel.name)
                    last = time.monotonic()
                target = dst / rel
                # 父目录先于子文件进入清单，拒绝目标中的目录联接。
                if info is None:
                    self._real_path(target)
                    target.mkdir(exist_ok=True)
                elif target.exists() or target.is_symlink():
                    self._real_path(target)
                    existing[rel] = info
                else:
                    pending[rel] = info
            self._dst_already_complete(src, dst, existing, strict=True, tick=status.tick,
                                       checked=status.checked, stamps=stamps)
            if pending and os.name == "nt" and os.environ.get("DRAMA_DESKTOP") == "1":
                from windows_transfer import copy_files
                copy_files([(src / rel, dst / rel) for rel in pending], status.copying)
                status.copied = True
                self._dst_already_complete(src, dst, pending, strict=True, copied=True,
                                           tick=status.tick, checked=status.checked, stamps=stamps)
            else:
                for rel, info in pending.items():
                    status.tick("复制并校验 · " + rel.name)
                    self._publish_file(src / rel, dst / rel, info)
                    status.checked()
            status.tick("复核源目录与目标目录")
            if entries != self._source_tree(src, patterns, include_file=include_file, skip_root_dirs=skip_root_dirs):
                raise ValueError("复制时源目录发生变化，请重新核对")
            self._dst_already_complete(src, dst, entries, content=False, strict=True, stamps=stamps, tick=status.tick)
            return True, "复制完成，文件已校验" if pending else "已校验，无需复制"
        except (OSError, ValueError) as exc:
            return False, str(exc)

    def _publish_file(self, source, target, info):
        # 同目录临时文件，冲突时不覆盖。只回收本次创建的临时文件。
        h = hashlib.sha256()
        temp = None
        try:
            with source.open("rb") as inp, tempfile.NamedTemporaryFile(
                    dir=target.parent, prefix=".wb-", suffix=".part", delete=False) as out:
                temp = Path(out.name)
                for chunk in iter(lambda: inp.read(4 * 1024 * 1024), b""):
                    h.update(chunk)
                    out.write(chunk)
            if temp.stat().st_size != info[0] or h.digest() != self._digest(temp):
                raise ValueError("写入后内容校验失败: " + target.name)
            st = source.stat()
            if (st.st_size, st.st_mtime_ns) != info:
                raise ValueError("源文件仍在变化: " + target.name)
            try:
                shutil.copystat(source, temp)
            except OSError as exc:
                logger.info("共享目录不支持复制文件属性，保留已校验内容: %s", exc)
            if os.name == "nt":
                os.rename(temp, target)  # Windows 不替换已有目标
                temp = None
            else:
                os.link(temp, target)
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except PermissionError:
                    # 只处理本次创建的临时文件，避免只读源属性妨碍清理。
                    temp.chmod(stat.S_IREAD | stat.S_IWRITE)
                    temp.unlink(missing_ok=True)

    def reserve_sync(self, project_name):
        """在后台线程启动前登记任务，同一项目只允许一份复制在运行。"""
        with self._lock:
            hb = self._sync_heartbeat
            if project_name in hb:
                return None
            now = time.time()
            hb[project_name] = {"started": now, "started_at": now, "last": now, "starting": True}
            return hb[project_name]

    def sync_project(self, project_name, reservation=None):
        """将单个项目从制作部 NAS 同步到组内，收尾不覆盖同时编辑的字段。"""
        beat = reservation if reservation is not None else self.reserve_sync(project_name)
        if beat is None:
            return True, "同步已在进行中"
        try:
            proj = self.db.get_project(project_name)
            if not proj:
                return False, "项目不存在"
            return self._sync_project_impl(project_name, proj, proj["production_path"], proj["group_path"])
        except Exception as e:
            logger.exception("同步异常 %s: %s", project_name, e)
            try:
                self.db.update_project_status(
                    project_name, sync_status="pending",
                    sync_progress="同步失败: " + str(e)[:80])
                self.db.add_sync_log(
                    project_name, "同步异常", "production->group",
                    status="error", message=str(e)[:200])
            except Exception:
                pass
            self._sse_publish(dict(type="sync", status="error", project=project_name, message=str(e)))
            return False, "同步异常: %s" % e
        finally:
            with self._lock:
                if self._sync_heartbeat.get(project_name) is beat:
                    self._sync_heartbeat.pop(project_name, None)

    def _sync_project_impl(self, project_name, proj, src_root, dst_root):
        """同步主体（外层已有异常兜底）。"""
        def _beat():
            """刷新心跳：证明任务还活着。"""
            try:
                hb = self._sync_heartbeat.get(project_name)
                if hb is not None:
                    hb["last"] = time.time()
            except Exception:
                pass

        _beat()
        self.db.update_project_status(
            project_name, sync_status="syncing", sync_progress="5% 准备中...")
        with self._lock:
            self._sync_heartbeat.get(project_name, {})["starting"] = False
        self.db.add_sync_log(
            project_name, "开始同步", "production->group",
            status="info", message="源: " + src_root)

        if not src_root or not dst_root:
            raise ValueError("同步路径为空")

        sync_mode = self.sync_cfg.get("mode", "full")
        exclude = self.sync_cfg.get("exclude_patterns", [])

        parts = self.sync_cfg.get("sync_subdirs") if sync_mode == "partial" else None
        parts = parts or [""]
        for i, part in enumerate(parts):
            if Path(part).anchor or ".." in Path(part).parts:
                raise ValueError("无效同步子目录")
            self.db.update_project_status(project_name, sync_progress=(
                "%d%% 同步中 (%d/%d): %s" % (5 + 90*i//len(parts), i+1, len(parts), part)))
            last_report = [0.]
            def transfer(current, total, pct, message):
                _beat()
                overall = min(99,int(5+90*(i+pct/100)/len(parts)))
                with self._lock:
                    self._sync_heartbeat.get(project_name,{}).update(
                        current=current,total=total,pct=overall,message=message,unit="已校验",updated_at=time.time())
                if time.monotonic()-last_report[0] >= 1:
                    self.db.update_project_status(project_name, sync_progress="%d%% %s"%(overall,message))
                    last_report[0]=time.monotonic()
            ok, msg = self._copy_dir(os.path.join(src_root, part), os.path.join(dst_root, part), exclude,
                                     transfer_progress=transfer)
            if not ok:
                raise OSError(msg)
            _beat()

        self.db.update_project_status(
            project_name, sync_status="syncing", sync_progress="98% 收尾中...")

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.db.finish_material_sync(project_name, now)
        self.db.add_sync_log(
            project_name, "同步完成", "production->group",
            status="success", message="所有素材同步完成")
        # 同步完成弹气泡（之前漏了这一步，用户收不到通知）
        try:
            self._sse_publish(dict(type="sync", status="done", title="素材同步完成", project=project_name, message="已同步到组内"))
        except Exception as _ne:
            logger.warning("同步完成通知失败: %s", _ne)
        # 同步完成后自动推断总集数（若尚未设置），并记入同步日志
        if not (self.db.get_project(project_name) or {}).get("total_episodes"):
            try:
                detected = self.auto_detect_total_episodes(project_name)
                if detected > 0 and self.db.fill_missing_episode_total(project_name, detected):
                    self.db.add_sync_log(
                        project_name, "自动推断总集数", "auto",
                        status="info",
                        message="已从素材文件夹推断总集数: %d 集" % detected)
                    logger.info("同步后自动推断总集数: %s -> %d 集", project_name, detected)
            except Exception as e:
                logger.warning("同步后自动推断总集数失败: %s", e)
        return True, "同步完成"

    def recover_stuck_sync(self):
        """启动时修复“幽灵 syncing”：把残留的 syncing 状态收回 pending。

        场景：进程被杀 / 工作台重启 / 网络断开，sync_project 没来得及写回终态，
        库里就永久停在 syncing，前端一直显示“正在同步项目目录”。
        启动时进程内不可能有正在跑的同步，所以这些 syncing 全部可安全重置。
        返回修正条数。
        """
        fixed = 0
        try:
            rows = self.db.get_all_projects()
        except Exception:
            return 0
        for p in rows:
            try:
                if (p.get("sync_status") or "") != "syncing":
                    continue
                name = p.get("name")
                if not name:
                    continue
                self.db.update_project_status(
                    name, sync_status="pending",
                    sync_progress="上次同步被中断，请重新同步")
                self.db.add_sync_log(
                    name, "同步中断恢复", "production->group",
                    status="error", message="工作台重启，上次同步未完成")
                fixed += 1
            except Exception:
                continue
        if fixed:
            logger.info("启动时修正 %d 个卡在 syncing 的项目", fixed)
        return fixed

    def get_dest_dir(self, project_name):
        """获取项目的成片回传目标目录（制作部NAS侧的01上映单集版）"""
        proj = self.db.get_project(project_name)
        if not proj:
            return None, "项目不存在"
        prod_path = proj.get("production_path", "")
        if not prod_path:
            return None, "该项目无制作部路径（仅组内项目）"
        dirs = self._find_output_dirs(prod_path, project_name)
        if not dirs:
            return None, "制作部项目中未找到 %s 目录" % self._get_output_dir_name(project_name)
        return dirs[0], None

    def get_dest_output_dir(self, project_name):
        """获取成片回传目标目录（制作部侧），若该目录不存在则在项目根下创建。

        跟随项目单独指定的成片存放目录名（output_dir_name）；若制作部项目里还没有该
        命名的目录，则在 production_path 根下新建它，保证回传（单个/批量/修改）都能
        落到制作部对应的目录。
        返回 (dir_path, err)；失败返回 (None, err)。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return None, "项目不存在"
        prod_path = proj.get("production_path", "") or ""
        if not prod_path:
            return None, "该项目无制作部路径（仅组内项目）"
        dir_name = self._get_output_dir_name(project_name)
        dirs = self._find_output_dirs(prod_path, project_name)
        if dirs:
            return dirs[0], None
        # 未找到：在制作部项目根下创建同名目录
        if not os.path.isdir(prod_path):
            return None, "制作部项目目录不存在: %s" % prod_path
        try:
            new_dir = os.path.join(prod_path, dir_name)
            os.makedirs(new_dir, exist_ok=True)
            return new_dir, None
        except Exception as e:
            return None, "创建制作部输出目录失败: %s" % e

    def get_source_dir(self, project_name):
        """获取项目的成片源目录（组内NAS侧的01上映单集版）"""
        proj = self.db.get_project(project_name)
        if not proj:
            return None, "项目不存在"
        group_path = proj.get("group_path", "")
        if not group_path:
            return None, "该项目无组内路径"
        dirs = self._find_output_dirs(group_path, project_name)
        if not dirs:
            return None, "组内项目中未找到 %s 目录" % self._get_output_dir_name(project_name)
        return dirs[0], None

    def get_delivery_folder_name(self, project_name):
        """返回项目实际生效的交付目录名（默认 000交付；支持项目级 delivery_folder 覆盖）。"""
        try:
            return _resolve_delivery_folder_name(self.db, self.config, project_name)
        except Exception:
            return os.path.basename(self._delivery_folder.rstrip("\\/"))

    def _get_output_dir_name(self, project_name):
        """获取项目的成片输出目录名（优先级：项目级 > special_projects 配置 > 全局默认）"""
        # 统一走 output_dir_util 解析，避免与 watcher.py 的拷贝漂移
        try:
            return _resolve_output_dir_name(self.db, self.config, project_name)
        except Exception:
            pass
        if project_name in self.special_projects:
            return self.special_projects[project_name].get(
                "output_dir_name", self.output_dir_name)
        return self.output_dir_name

    def _find_output_dirs(self, base_path, project_name):
        """在项目目录下递归查找 01上映单集版 目录，带持久化缓存"""
        cache_key = base_path + "|" + project_name
        while True:
            with self._lock:
                cached = self._output_dir_cache.get(cache_key)
                if not cached:
                    break
                if not hasattr(self, "_output_dir_check_ts"):
                    self._output_dir_check_ts = {}
                checked = self._output_dir_check_ts.get(cache_key, 0)
                if 0 <= time.time() - checked < 60:
                    return cached
            # 路径校验可能等待 NAS 超时，不持有进度/任务锁。期间刷新过的结果优先。
            alive = all(os.path.isdir(path) for path in cached)
            with self._lock:
                if self._output_dir_cache.get(cache_key) is not cached:
                    continue
                if alive:
                    self._output_dir_check_ts[cache_key] = time.time()
                    return cached
                self._output_dir_cache.pop(cache_key, None)
                self._output_dir_check_ts.pop(cache_key, None)
                break

        dir_name = self._get_output_dir_name(project_name)
        dirs = find_dir_recursive(base_path, dir_name)
        if not dirs:
            # 精确名对不上（如 01上映单集版-有码版本）时，按关键词模糊找成片目录。
            # 否则这类项目永远检索不到成片。
            try:
                dirs = find_dir_fuzzy(base_path, dir_name)
                if dirs:
                    logger.info("项目 %s 精确目录名 %s 未命中，模糊匹配到成片目录: %s",
                                project_name, dir_name, dirs[0])
            except Exception as _fe:
                logger.warning("项目 %s 模糊查找成片目录失败: %s", project_name, _fe)

        with self._lock:
            self._output_dir_cache[cache_key] = dirs
            # 写盘持久化，重启后免重扫（只在新增条目时写，避免高频重复写盘）
            # _last_cache_save_size 记录上次写盘时的条目数，仅在缓存出现新条目时才落盘；
            # 命中缓存路径不写盘，避免大量项目扫描时高频重复写盘引发 WinError 5 占用冲突
            if len(self._output_dir_cache) > self._last_cache_save_size:
                if self._save_output_dir_cache():
                    self._last_cache_save_size = len(self._output_dir_cache)
        return dirs

    def clear_cache(self):
        with self._lock:
            self._output_dir_cache.clear()
            self._output_dir_check_ts = {}
        # 同时删除持久化缓存文件，避免下次启动加载旧数据
        try:
            if hasattr(self, "_output_dir_cache_file") and os.path.isfile(self._output_dir_cache_file):
                os.remove(self._output_dir_cache_file)
        except Exception:
            pass

    # ============================================================
    # 桌面版任务栏闪烁 + 通知钩子
    # ============================================================

    def _notify_desktop(self, title, message, error=False):
        """桌面版完成/失败时：闪任务栏 + 广播 SSE 事件。
        非桌面版或 NOTIFY 关闭时静默跳过。"""
        if not self._is_desktop_opt("NOTIFY"):
            return
        level = "error" if error else "success"
        logger.info("📣 桌面通知 [%s]: %s — %s", level, title, message)
        self._flash_taskbar()
        self._sse_publish({
            "type": "notify",
            "level": level,
            "title": title,
            "message": message,
            "ts": time.strftime("%H:%M:%S"),
        })

    @staticmethod
    def _flash_taskbar():
        """ctypes 闪任务栏按钮 (FlashWindowEx)"""
        if not os.name == "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            class FLASHWINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("hwnd", wintypes.HWND),
                    ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT),
                    ("dwTimeout", wintypes.DWORD),
                ]
            # 用 Shell_TrayWnd 作为宿主（闪烁任务栏整体）
            hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
            if not hwnd:
                return
            info = FLASHWINFO(
                cbSize=ctypes.sizeof(FLASHWINFO),
                hwnd=hwnd,
                dwFlags=3,  # FLASHW_ALL
                uCount=3,
                dwTimeout=0,
            )
            ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
            # 2 秒后停止闪烁
            import threading
            def _stop():
                time.sleep(2.0)
                info.dwFlags = 0  # FLASHW_STOP
                try:
                    ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
                except Exception:
                    pass
            threading.Thread(target=_stop, daemon=True).start()
        except Exception as e:
            logger.debug("任务栏闪烁失败: %s", e)

    def _sse_publish(self, event):
        """向所有 SSE 客户端广播事件。无客户端时静默。"""
        # 先记通知流水（完成类事件），即使当前没开页面也不能丢
        try:
            self._record_notify_event(event)
        except Exception:
            pass
        try:
            import json as _json
            clients = getattr(self, "_sse_clients", None)
            if not clients:
                return
            payload = _json.dumps(event, ensure_ascii=False)
            for q in list(clients):
                try:
                    q.put_nowait(payload)
                except Exception:
                    pass
        except Exception:
            pass

    # ============================================================
    # 通知流水（完成类事件）
    # ============================================================
    _NOTIFY_EVENT_MAX = 200

    def _notify_event_file(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(root, "data", "notify_events.json")

    def _load_notify_events(self):
        try:
            p = self._notify_event_file()
            if os.path.isfile(p):
                import json as _json
                with open(p, "r", encoding="utf-8") as f:
                    d = _json.load(f)
                if isinstance(d, list):
                    return d[-self._NOTIFY_EVENT_MAX:]
        except Exception:
            pass
        return []

    def _save_notify_events(self, lst):
        try:
            p = self._notify_event_file()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            from detection import atomic_write_json
            atomic_write_json(p, lst[-self._NOTIFY_EVENT_MAX:])
        except Exception as e:
            logger.warning("通知记录保存失败: %s", e)

    _notify_lock = threading.RLock()

    def _record_notify_event(self, event):
        """跳转、搜索、NAS 状态变更等控制信号不进入通知历史。"""
        if not event or event.get("type") not in ("notify", "qa_done", "qa_error", "deliver", "sync", "done", "delivery"):
            return False
        with self._notify_lock:
            return self._store_completion(event)

    def _store_completion(self, event):
        t = event.get("type")
        if t == "notify":
            t = "done"
            event = dict(event, status="error" if event.get("level") == "error" else "done")
        # notify 用 message 字段携带正文，统一成 detail
        if event.get("message") and not event.get("detail"):
            event = dict(event)
            event["detail"] = event.get("message")
        status = event.get("status") or ("done" if t == "qa_done" else "")
        if t in ("deliver", "sync") and status not in ("done", "error"):
            return False
        project = event.get("project") or event.get("project_name") or ""
        key = (t, project, status, event.get("title"), event.get("detail"), event.get("path"),
               event.get("mode"), event.get("subpath"), event.get("run_id"))
        now = time.monotonic()
        seen = getattr(self, "_notify_dedupe", {})
        if key in seen and now - seen[key] < 3:
            return True
        self._notify_dedupe = {k: v for k, v in seen.items() if now - v < 3}
        self._notify_dedupe[key] = now
        item = {
            "type": t,
            "project": project,
            "status": status,
            "ts": time.time(),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _path = str(event.get("path") or "").strip()
        if _path:
            item["path"] = _path
        if t == "qa_done":
            item["title"] = "质检完成"
            item["detail"] = "通过 %s / 警告 %s / 失败 %s" % (
                event.get("passed", 0), event.get("warnings", 0), event.get("failed", 0))
            item["has_report"] = bool(event.get("has_report"))
            if (event.get("failed") or 0) > 0:
                item["status"] = "error"
                item["title"] = "质检发现失败项"
                videos = event.get("problem_videos") or []
                if videos:
                    item["detail"] += " · " + "、".join(videos[:4])
            elif event.get("warnings"):
                item["status"] = "warn"
                item["title"] = "质检有警告"
        elif t == "deliver":
            item["title"] = "成片回传完成" if status == "done" else "回传失败"
            item["detail"] = "回传完成" if status == "done" else "回传失败"
        elif t == "sync":
            item["title"] = "剪辑同步完成" if status == "done" else "同步失败"
            item["detail"] = "剪辑同步完成" if status == "done" else "同步失败"
        # 允许调用方自定义标题（如前端检测到“项目已剪辑完成”）
        if event.get("title"):
            item["title"] = str(event["title"])
        if event.get("detail"):
            item["detail"] = str(event["detail"])

        # 统一在这里决定这条通知能做什么，浮窗只负责渲染，
        # 不再由前端按标题字符串猜按钮（改文案就掉按钮的问题根治）。
        _acts = []
        _title_s = str(item.get("title") or "")
        _has_path = bool(str(item.get("path") or "").strip())
        if t in ("deliver", "delivery") or ("回传" in _title_s) or ("交付" in _title_s):
            if _has_path:
                _acts.append({"label": "复制路径", "kind": "copy"})
                _acts.append({"label": "打开路径", "kind": "open"})
        if t in ("qa_done", "qa_error") or ("质检" in _title_s):
            _acts.append({"label": "去质检页", "kind": "goto_qa"})
        if "同步" in _title_s and status != "error":
            _acts.append({"label": "去分集", "kind": "goto_fenji"})
        if ("剪辑完成" in _title_s) or ("已剪辑" in _title_s):
            _acts.append({"label": "查看初版", "kind": "open_deliver"})
            if project and '二部' not in str(event.get("department") or ''):
                _acts.append({"label": "上传到分秒帧", "kind": "fm"})
        if t == "done" and event.get("kind") == "fm_review" and _has_path:
            item["kind"] = "fm_review"
            item["round"] = event.get("round")
            _acts = [{"label": "打开修改文件夹", "kind": "review_open"},
                     {"label": "上传到分秒帧", "kind": "review_upload"}]
        item["actions"] = _acts
        lst = getattr(self, "_notify_events", None)
        if lst is None:
            lst = self._load_notify_events()
        lst.append(item)
        if len(lst) > self._NOTIFY_EVENT_MAX:
            lst = lst[-self._NOTIFY_EVENT_MAX:]
        self._notify_events = lst
        self._save_notify_events(lst)
        # 没有明确标题的事件（默认“完成”）不弹浮窗，只记流水，
        # 避免跳转/普通操作时冒出无意义的气泡打断。
        if not str(item.get("title") or "").strip():
            logger.info("通知无标题，跳过气泡: %s", item.get("project"))
            return True
        # 托盘气泡通知：软件在后台/托盘/前台时都能“跳出来”
        try:
            hook = getattr(self, "notify_hook", None)
            if hook:
                if self._is_desktop_opt("NOTIFY") and t in ("deliver", "sync"):
                    self._flash_taskbar()
                _title = item.get("title") or ""
                _msg = "%s\n%s" % (item.get("project") or "", item.get("detail") or "")
                _proj = item.get("project") or ""
                _pth = item.get("path") or ""
                _act = item.get("actions") or []
                try:
                    hook(_title, _msg, _proj, _pth, _act)
                except TypeError:
                    try:
                        hook(_title, _msg, _proj, _pth)
                    except TypeError:
                        try:
                            hook(_title, _msg, _proj)
                        except TypeError:
                            hook(_title, _msg)
            else:
                logger.warning("notify_hook 未挂载，无法弹出气泡")
        except Exception as _he:
            logger.warning("通知气泡 hook 异常: %s", _he)
        return True

    def get_notify_events(self, limit=50):
        """返回最近的完成类事件（新的在前）。"""
        lst = getattr(self, "_notify_events", None)
        if lst is None:
            lst = self._load_notify_events()
            self._notify_events = lst
        try:
            return list(reversed(lst))[:int(limit)]
        except Exception:
            return []


    # ============================================================
    # NAS 可达性健康检查
    # ============================================================
    def _nas_roots(self):
        """返回需要监测的 NAS 根路径（组内 + 制作部根目录）。"""
        roots = []
        nas = self.config.get("nas", {}) if isinstance(self.config, dict) else {}
        gr = nas.get("group_root", "")
        if gr:
            roots.append(gr)
        prs = nas.get("production_roots", []) or []
        for p in prs:
            if p:
                roots.append(p)
        return roots

    def check_nas_health(self):
        """探测 NAS 各根路径可达性。返回 {root: bool, all_ok: bool}。"""
        roots = self._nas_roots()
        status = {}
        for r in roots:
            try:
                status[r] = os.path.isdir(r)
            except Exception:
                status[r] = False
        return {"roots": status, "all_ok": all(status.values()) if status else True}

    def start_nas_health_check(self):
        """启动 NAS 健康检查后台线程：状态变化时通过 SSE 广播。幂等。"""
        if getattr(self, "_nas_health_started", False):
            return
        self._nas_health_started = True

        def _loop():
            last_ok = None
            import time as _t
            while True:
                try:
                    h = self.check_nas_health()
                    ok = h["all_ok"]
                    if last_ok is not None and ok != last_ok:
                        self._sse_publish({
                            "type": "nas",
                            "ok": ok,
                            "roots": h["roots"],
                        })
                        logger.info("NAS 状态变化: %s", "在线" if ok else "离线")
                    last_ok = ok
                except Exception:
                    pass
                _t.sleep(30)
        threading.Thread(target=_loop, daemon=True).start()
        logger.info("NAS 健康检查已启动")
