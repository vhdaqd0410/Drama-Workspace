"""交付职责：成片回传、分集计数、交付进度、修改版本。"""
import os
import re
import time
import shutil
import subprocess
import subprocess as _sp
import logging
import threading
from uuid import uuid4
import json
from pathlib import Path, PureWindowsPath
from datetime import datetime
from scan import _natural_key, _quick_find_file
from utils import decode_output
from output_dir_util import empty_subtitle_aliases
# 集号识别单源模块：集号正则 + 提取逻辑统一在此，deliver/preview 共用（避免漂移）
import episode_number

logger = logging.getLogger(__name__)


_VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".ts", ".m2ts", ".wmv", ".rmvb", ".rm", ".3gp",
              ".mxf", ".mts", ".mpg", ".mpeg"}
_SUBTITLE_EXT = {".srt", ".ass", ".ssa", ".vtt", ".smi", ".sub", ".ttml", ".sbv", ".lrc"}


# 只认完整的修改目录名，避免把同日的备份和其他交付资料带进回传列表。
_REVISION_FOLDER = re.compile(
    r"(?P<date>\d{4})(?:修改-(?P<legacy>[1-9][0-9]*)|[ _-]*(?:第?(?P<round>[1-9][0-9]*|[一二三四五六七八九两]"
    r"|[一二三四五六七八九]?十[一二三四五六七八九]?)次)?修改)?"
)


def _revision_round(value):
    if not value:
        return 1
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    left, ten, right = value.replace("两", "二").partition("十")
    if not ten:
        return digits.index(left)
    return 10 * digits.index(left or "一") + digits.index(right or "零")


def next_revision_folder_name(folders):
    """按当天已有的最高轮次续建，兼容旧按钮生成的 MMDD修改-2。"""
    today = datetime.now().strftime("%m%d")
    latest = 0
    for folder in folders:
        if folder["date"] == today:
            match = _REVISION_FOLDER.fullmatch(folder["name"])
            if match:
                latest = max(latest, _revision_round(match["round"] or match["legacy"]))
    if not latest:
        return today + "修改"
    n = latest + 1
    digits = "零一二三四五六七八九"
    if n < 10:
        label = digits[n]
    elif n < 100:
        tens, ones = divmod(n, 10)
        label = (digits[tens] if tens > 1 else "") + "十" + (digits[ones] if ones else "")
    else:
        label = str(n)
    return today + label + "次修改"


def _episode_media(filename):
    """仅成片和字幕按集筛选，工程截图、说明等附件的数字不是集号。"""
    ext = os.path.splitext(filename)[1].lower()
    return "video" if ext in _VIDEO_EXT else "subtitle" if ext in _SUBTITLE_EXT else ""


def _version_media(folder):
    """带字幕的成片仍按视频核对，字幕文件夹单独核对字幕。"""
    low = folder.lower()
    if "字幕文件" in folder or "srt" in low or "subtitle" in low:
        return "subtitle"
    if any(k in folder for k in ("成片", "音乐", "无字幕", "有字幕", "带字幕", "硬字幕", "单集版")):
        return "video"
    return "subtitle" if "字幕" in folder else "video"


def _included(filename, limit, size=None):
    if not limit or not _episode_media(filename):
        return True
    number = episode_number.extract_episode_number(os.path.basename(filename))
    return number is not None and number <= limit and size != 0


def _delivery_counts(path, kind, total, limit):
    """预览和首页共用一次目录枚举。字幕和前 N 集按版本类型过滤并去重。"""
    count, present, duplicates = 0, set(), set()
    by_episode = kind == "subtitle" or (limit and kind == "video")
    try:
        with os.scandir(path) as files:
            for entry in files:
                if not entry.is_file():
                    continue
                if by_episode and (_episode_media(entry.name) != kind or not entry.stat().st_size):
                    continue
                number = episode_number.extract_episode_number(entry.name) if kind else None
                if by_episode:
                    if (limit and not number) or (number and total and number > total):
                        continue
                    if number in present:
                        duplicates.add(number)
                        continue
                count += 1
                if number:
                    present.add(number)
    except OSError:
        return 0, set(), set()
    return count, present, duplicates


class _DeliveryScope:
    """用复制清单记录每个版本的集号。未知集号保留原文件，但不能填补缺集。"""
    def __init__(self, limit, initial=False):
        self.limit = limit
        self.initial = initial
        self.versions = {}
        self.seen_files = {}
        self.duplicate = None

    def expect_versions(self, names):
        # 空版本目录不会触发文件回调，也必须参与缺集检查。
        for name in names:
            kind = _version_media(name)
            if kind == "subtitle" or any(k in name for k in ("成片", "音乐", "字幕", "单集版", "无码", "去码")):
                self.versions.setdefault((name, kind), set())

    def include(self, rel, size):
        kind = _episode_media(rel.name)
        if not kind or not self.limit:
            return True
        if not _included(rel.name, self.limit, size):
            return False
        number = episode_number.extract_episode_number(rel.name)
        # 只按版本目录直属成片核对。修改、备份等下层文件不能替上层补集。
        if len(rel.parts) <= (1 if self.initial else 2):
            version = rel.parts[0] if len(rel.parts) > 1 else "成片"
            expected = _version_media(version)
            present = self.versions.setdefault((version, expected), set())
            if kind == expected:
                key = (version, kind, number)
                if self.seen_files.setdefault(key, rel) != rel:
                    self.duplicate = f"{version}第 {number} 集有多个文件"
                present.add(number)
        return True

    def incomplete(self, root):
        if not self.limit:
            return ""
        # 只在最终复核时忽略空占位，复制和内容核验仍覆盖用户选中的全部文件。
        aliases = empty_subtitle_aliases(root, (v for v, kind in self.versions if kind == "subtitle"))
        for (version, kind), numbers in self.versions.items():
            if not numbers and version in aliases:
                continue
            if len(numbers) != self.limit:
                missing = sorted(set(range(1, self.limit + 1)) - numbers)
                label = "字幕" if kind == "subtitle" else "视频"
                return "%s%s缺第 %s 集%s" % (version, label, "、".join(map(str, missing[:8])),
                                             "等" if len(missing) > 8 else "")
        if self.duplicate:
            return self.duplicate
        if not any(kind == "video" for _, kind in self.versions):
            return "本次未包含可核对集号的成片"
        return ""


class DeliverMixin:
    # 集号识别正则统一来自 episode_number 模块（单源，preview.py 亦共用）
    _EP_PATTERNS = episode_number.EP_PATTERNS

    def _checked_delivery_limit(self, project_name, task):
        """复核异步任务的起始范围，避免沿用旧范围完成交付。"""
        project = self.db.get_project(project_name)
        limit = episode_number.scope_limit(project)
        if not project or task.get("scope_limit", limit) != limit:
            raise ValueError("项目或剪辑范围已变化，请重新核对后回传")
        return limit

    def _selected_status(self, project_name, limit):
        if not limit:
            return "delivered"
        return "delivered" if self.check_delivery_status(project_name) == "delivered" else "partial"

    def _record_selected(self, project_name, limit, detail, *, batch=False):
        status = self._selected_status(project_name, limit)
        fields = {}
        if status == "delivered":
            fields["last_delivered_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        else:
            detail += "，前 %d 集成片尚未全部核对通过" % limit
        if batch:
            fields["sync_progress"] = detail
        self.db.update_project_status(project_name, delivery_status=status, **fields)
        return status == "partial", detail

    def _copy_selected_files(self, items, limit, report, *, silent=False):
        """按原顺序返回逐项结果。所有待复制文件只提交一次，不在系统取消后另起弹窗。"""
        from sync import CopyProgress

        results = [dict(name=name, index=i, total=len(items), ok=False, message="待核验")
                   for i, (name, _, _) in enumerate(items, 1)]
        progress = CopyProgress(len(items), None, report)
        pending, checked = [], []
        targets = set()
        native = os.name == "nt" and os.environ.get("DRAMA_DESKTOP") == "1"

        def verified(row, src, target, info, stamp):
            checked.append((row, src, target, info, stamp))
            row.update(ok=True, message="已校验")
            progress.checked()
            progress.tick(f"已核验 {progress.done}/{len(items)} 文件")

        for row, (_, source, destination) in zip(results, items):
            progress.tick(f"核对文件 {row['index']}/{len(items)}")
            try:
                if not source:
                    raise FileNotFoundError("源文件不存在")
                if not _included(source, limit):
                    raise ValueError("未识别集号或超出前 %d 集剪辑范围，未回传" % limit)
                src, dst = self._real_path(source), self._real_path(destination)
                if not src.is_file():
                    raise FileNotFoundError("源文件不存在: " + src.name)
                st = src.stat()
                if st.st_size == 0 and _episode_media(src.name):
                    raise ValueError("媒体文件为空，未回传: " + src.name)
                info = (st.st_size, st.st_mtime_ns)
                target = dst / src.name
                if target in targets:
                    raise ValueError("目标文件名重复: " + src.name)
                targets.add(target)
                dst.mkdir(parents=True, exist_ok=True)
                if target.exists() or target.is_symlink():
                    self._real_path(target)
                    stamp = self._verify_pair(src.parent, dst, src.name, info, False, progress.tick)
                    verified(row, src, target, info, stamp)
                elif native:
                    pending.append((row, src, target, info))
                else:
                    self._publish_file(src, target, info)
                    verified(row, src, target, info, target.stat().st_mtime_ns)
            except (OSError, ValueError) as exc:
                row["message"] = str(exc)

        error = ""
        if pending:
            from windows_transfer import copy_files
            progress.tick("准备批量复制")
            try:
                pairs = [(src, target) for _, src, target, _ in pending]
                copy_files(pairs, progress.copying, silent=silent)
            except Exception as exc:
                # 已经落盘的部分仍要逐项核验。即使文件恰好齐全，系统取消也不能触发送审。
                error = str(exc) or "系统未完成复制"
            progress.copied = not error and progress.done + len(pending) == len(items)
            for row, src, target, info in pending:
                try:
                    if not target.exists():
                        raise OSError(error or "复制后未找到文件: " + target.name)
                    self._real_path(target)
                    stamp = self._verify_pair(src.parent, target.parent, src.name, info, True, progress.tick)
                    verified(row, src, target, info, stamp)
                except (OSError, ValueError) as exc:
                    row["message"] = str(exc)

        # 先前跳过的同名文件也可能在整批复制期间被替换，仅重读元数据变化的目标。
        progress.tick("复核回传结果")
        for row, src, target, info, stamp in checked:
            try:
                st = src.stat()
                if (st.st_size, st.st_mtime_ns) != info:
                    raise ValueError("复制期间源文件发生变化: " + src.name)
                self._dst_already_complete(src.parent, target.parent, {src.name: info},
                                           content=False, strict=True, stamps={src.name: stamp},
                                           tick=progress.tick)
            except (OSError, ValueError) as exc:
                row.update(ok=False, message=str(exc))
        return results, error

    def _copy_selected(self, source, destination, *, silent=False):
        rows, error = self._copy_selected_files([(Path(source).name, source, destination)],
                                               0, None, silent=silent)
        if error or not rows[0]["ok"]:
            raise OSError(error or rows[0]["message"])

    def reserve_batch(self, project_name, total, mode, subpath):
        """先登记本次请求，避免客户端把上次的成功当作本次完成。"""
        limit = episode_number.scope_limit(self.db.get_project(project_name))
        with self._lock:
            if self._deliver_task_active(project_name)[0]:
                return None
            job = dict(batch_id=uuid4().hex, task_type="batch_files", status="starting",
                       current=0, total=total, pct=0, started_at=time.time(),
                       mode=mode, subpath=subpath, scope_limit=limit, message="正在核对文件")
            self._deliver_tasks[project_name] = job
            return job

    def fail_reserved_batch(self, job, message):
        with self._lock:
            if job["status"] in ("starting", "running"):
                job.update(status="error", message=message, finished_at=time.time())

    def run_reserved_batch(self, name, files, job):
        try:
            if job.get("folders"):
                rows = self.deliver_revision_folders_batch(name, files, job=job)
            elif job["mode"] == "revising":
                rows = self.deliver_revision_batch(name, files, job["subpath"] or None, job=job)
            else:
                rows = self.deliver_files_batch(name, files, job=job)
            # 核对源或目标时可能在进入复制循环前提前返回。
            self.fail_reserved_batch(job, rows[0]["message"] if rows else "未找到可回传文件")
        except Exception as exc:
            logger.exception("批量回传失败")
            self.fail_reserved_batch(job, str(exc))

    def _run_selected(self, project_name, items, folders=False, job=None):
        """仅回传实际选中的文件或修改目录。缺失或冲突逐条反馈。"""
        import task_registry as tr
        with self._lock:
            if job is not None:
                if self._deliver_tasks.get(project_name) is not job or job["status"] != "starting":
                    raise RuntimeError("回传任务已重置")
            elif self._deliver_task_active(project_name)[0]:
                return [dict(name=n, ok=False, message="已有回传任务在进行中") for n, _, _ in items]
            task = job if job is not None else {}
            task.update(task_type="revision_folders_batch" if folders else "batch_files",
                        status="running", current=0, total=len(items), pct=0,
                        started_at=time.time(), message="准备回传")
            self._deliver_tasks[project_name] = task
        task["dst"] = items[-1][2] if items else ""
        tid = tr.start("deliver", project_name, len(items), "正在回传", path=task["dst"])
        task["task_id"] = tid
        task["unit"] = "文件夹" if folders else "文件"
        results = []
        status, detail = "error", "回传失败"
        try:
            limit = self._checked_delivery_limit(project_name, task)
            task["scope_limit"] = limit
            self.db.update_project_status(project_name, delivery_status="delivering",
                                          sync_progress="回传 0/%d %s" % (len(items), task["unit"]))
            saved_at = time.monotonic()

            def report(current, total, pct, message):
                nonlocal saved_at
                with self._lock:
                    if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                        raise RuntimeError("回传任务已重置")
                    task.update(current=current, pct=pct, message=message, last_beat=time.time())
                tr.update(tid, current=current, pct=pct, message=message)
                if not folders and time.monotonic() - saved_at >= 2:
                    self.db.update_project_status(project_name, sync_progress=message)
                    saved_at = time.monotonic()

            copy_error = ""
            if folders:
                for index, (name, source, dest) in enumerate(items, 1):
                    def transfer(current, total, pct, message):
                        whole = min(99, int(100*(index-1+pct/100)/len(items)))
                        report(task["current"], len(items), whole, message)

                    report(task["current"], len(items), task["pct"], "正在回传 " + name)
                    if source:
                        ok, msg = self._copy_dir(source, dest, None, transfer_progress=transfer,
                                                include_file=lambda rel, size: _included(rel.name, limit, size))
                    else:
                        ok, msg = False, "源目录不存在"
                    results.append(dict(name=name, ok=ok, message=msg, index=index, total=len(items)))
                    count = sum(r["ok"] for r in results)
                    progress = f"回传 {count}/{len(items)} 文件夹"
                    report(count, len(items), min(99, 100*index//len(items)), progress)
                    self.db.update_project_status(project_name, sync_progress=progress)
            else:
                results, copy_error = self._copy_selected_files(items, limit, report)

            with self._lock:
                if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                    raise RuntimeError("回传任务已重置")
                task.update(results=results.copy(), current=sum(r["ok"] for r in results))
            failures = [r for r in results if not r["ok"]]
            if failures or copy_error:
                task["partial"] = 0 < task["current"] < len(items)
                task["pct"] = min(task["pct"], 100 * task["current"] // len(items))
                tr.update(tid, current=task["current"], pct=task["pct"])
                reason = copy_error or failures[0]["message"]
                detail = "回传失败: " + reason
                if failures:
                    names = "、".join(r["name"] for r in failures[:5])
                    detail += f"（{names}" + (f" 等 {len(failures)} 项" if len(failures) > 5 else "") + "）"
                self.db.update_project_status(project_name, delivery_status="error", sync_progress=detail)
            else:
                self._checked_delivery_limit(project_name, task)
                detail = f"批量回传完成（{len(items)} 项）"
                task["partial"], detail = self._record_selected(project_name, limit, detail, batch=True)
                status = "done"
            self.db.add_sync_log(project_name, "批量回传", "group->production",
                file_path=task.get("dst", ""), status="success" if status == "done" else "error", message=detail)
            return results
        except Exception as exc:
            detail = "回传中断: " + str(exc)
            status = "error"
            with self._lock:
                current = self._deliver_tasks.get(project_name)
                if current is None or current is task:
                    self.db.update_project_status(project_name, delivery_status="error", sync_progress=detail)
            raise
        finally:
            with self._lock:
                task.update(status=status, message=detail, finished_at=time.time())
                if status == "done":
                    task["pct"] = 100
            tr.finish(tid, status, message=detail)
            self._sse_publish(dict(type="deliver", status=status, project=project_name, message=detail,
                                   partial=bool(task.get("partial")), path=os.path.dirname(task.get("dst") or "") if status=="done" else "",
                                   mode=task.get("mode", "revising" if folders else "editing"),
                                   subpath=task.get("subpath", "")))

    def deliver_file(self, project_name, file_path, *, silent=False):
        """手动回传成片：从组内NAS 01上映单集版 → 制作部NAS对应项目的01上映单集版"""
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        limit = episode_number.scope_limit(proj)
        if not _included(file_path, limit):
            return False, "未识别集号或超出前 %d 集剪辑范围，未回传" % limit
        # 如果传了绝对路径直接使用；否则在 group 项目下查找
        src = file_path
        if not os.path.isabs(file_path):
            # 在组内项目目录下递归找 01上映单集版
            group_output_dirs = self._find_output_dirs(
                proj["group_path"], project_name)
            for od in group_output_dirs:
                candidate = os.path.join(od, file_path)
                if os.path.isfile(candidate):
                    src = candidate
                    break
            else:
                # 简单兜底：在 group_path 下浅层（4 层内）快速找文件名，超时或找不到直接让用户用完整路径
                found = _quick_find_file(proj["group_path"], file_path, max_depth=4)
                if not found:
                    return False, "未在组内项目目录中找到文件: " + file_path + \
                        "，请使用完整路径重试"
                src = found

        if not os.path.isfile(src):
            return False, "文件不存在: " + src

        filename = os.path.basename(src)

        # 在制作部项目目录下递归查找 01上映单集版（跟随项目自定义成片目录名）
        dst_dir, dst_err = self.get_dest_output_dir(project_name)

        if not dst_dir:
            return False, "制作部目标目录不可用: %s" % (dst_err or self._get_output_dir_name(project_name))

        # 使用匹配的制作部输出目录
        dst = os.path.join(dst_dir, filename)

        try:
            file_size = os.path.getsize(src)
            self._copy_selected(src, dst_dir, silent=silent)

            self.db.add_delivery_log(
                project_name, filename, src, dst, file_size,
                "success", "自动监听回传成功" if silent else "手动回传成功")
            _, detail = self._record_selected(project_name, limit, "回传成功: " + dst)
            return True, detail
        except Exception as e:
            self.db.add_delivery_log(
                project_name, filename, src, dst, 0,
                "error", str(e))
            return False, str(e)

    def deliver_files_batch(self, project_name, file_names, job=None):
        """批量回传成片，逐项校验。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return [{"name": n, "ok": False, "message": "项目不存在", "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        # 批次内只查一次成片目录，逐项匹配源文件。
        file_map = []  # [(abs_src_path, fname)]
        group_output_dirs = None
        for fname in file_names:
            src = fname if os.path.isabs(fname) else None
            if not src:
                if group_output_dirs is None:
                    group_output_dirs = self._find_output_dirs(proj.get("group_path", ""), project_name)
                for od in group_output_dirs:
                    candidate = os.path.join(od, fname)
                    if os.path.isfile(candidate):
                        src = candidate
                        break
            if not src:
                found = _quick_find_file(proj.get("group_path", ""), fname, max_depth=4)
                src = found
            if src and os.path.isfile(src):
                file_map.append((src, fname))

        if not file_map:
            self.db.update_project_status(
                project_name, delivery_status="error",
                sync_progress="批量回传失败: 所有文件都找不到")
            return [{"name": n, "ok": False, "message": "文件不存在", "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        # 审计：高危批量回传
        try:
            self.db.add_audit_log(
                project_name, "批量回传",
                "回传 %d 个文件" % len(file_map))
        except Exception:
            pass

        # 确定目标目录（跟随项目自定义成片目录名；缺失则在制作部项目根下创建）
        dst_dir, dst_err = self.get_dest_output_dir(project_name)
        if not dst_dir:
            self.db.update_project_status(
                project_name, delivery_status="error",
                sync_progress="批量回传失败: 制作部目标目录不可用 (%s)" % (dst_err or ""))
            return [{"name": n, "ok": False, "message": "制作部目标目录不可用: %s" % (dst_err or ""), "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        lookup = {name: src for src, name in file_map}
        return self._run_selected(project_name, [(n, lookup.get(n), dst_dir) for n in file_names], job=job)

    def _deliver_beat(self, project_name, **fields):
        """刷新交付任务心跳并更新字段。

        为什么要心跳：交付回传可能因为用户关掉进度窗口、NAS 断开而中途死掉，
        但 _deliver_tasks 里依旧留着 running —— 再点回传就提示「已有任务」，
        只能重启软件。有了 last_beat 才能判断任务到底还活着没有。
        """
        import time as _t
        with self._lock:
            task = self._deliver_tasks.get(project_name)
            if task is None:
                task = {}
                self._deliver_tasks[project_name] = task
            task.update(fields or {})
            task["last_beat"] = _t.time()
            return task

    def _deliver_task_active(self, project_name, stale_seconds=300):
        """判断是否有「还活着」的交付任务。返回 (active, task)。

        running/starting 但超过 stale_seconds 没心跳的，视为已中断并自动释放，
        这样用户不用重启软件就能重新发起回传。
        """
        import time as _t
        with self._lock:
            task = self._deliver_tasks.get(project_name)
            if not task:
                return False, {}
            if task.get("status") not in ("running", "starting"):
                return False, task
            lb = task.get("last_beat")
            if lb is None:
                # 没心跳字段的历史任务：视为新鲜，不做误判
                return True, task
            try:
                idle = _t.time() - float(lb)
            except Exception:
                return True, task
            if idle > stale_seconds and not task.get("verified_copy"):
                task["status"] = "interrupted"
                task["message"] = "任务已中断（%.0f 秒无心跳）" % idle
                logger.warning("交付任务心跳超时（%.0fs），已标记中断: %s",
                               idle, project_name)
                return False, task
            return True, task

    def reset_deliver_task(self, project_name):
        """强制清除项目的交付任务状态（用户确认已中断时手动解卡）。"""
        with self._lock:
            self._deliver_tasks.pop(project_name, None)
        logger.info("手动清除交付任务状态: %s", project_name)
        return True

    def _group_read_path(self, project_name, proj):
        """手动归档后，仅查询走实际目录。显式指定的其他目录和写入目标不变。"""
        saved = proj.get("group_path") or ""
        archived = getattr(self, "_archived_read_paths", {}).get(project_name)
        if archived and saved:
            default = os.path.join(self.nas["group_root"], project_name)
            if os.path.normpath(saved) == os.path.normpath(default):
                return archived
        return saved

    def list_output_files(self, project_name):
        """列出项目所有 01上映单集版 目录中的文件（group → production fallback）。
        每个文件带 delivered 字段: True 表示制作部已有同名文件, False 表示未回传。
        若项目配置了 episode_plan（{集号:剪辑师}），则给每个能识别出集号的文件
        附加 editor 字段（该集剪辑师），供成片详情前端按集显示剪辑师。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return []

        # 解析项目分集计划（{集号: 剪辑师}），用于给每集文件标注剪辑师
        editor_map = {}
        try:
            _raw_plan = proj.get("episode_plan") or "{}"
            if isinstance(_raw_plan, str):
                _plan = json.loads(_raw_plan)
            elif isinstance(_raw_plan, dict):
                _plan = _raw_plan
            else:
                _plan = {}
            for _epn, _ed in _plan.items():
                _ed = str(_ed or "").strip()
                if _ed:
                    editor_map[str(_epn).strip()] = _ed
        except Exception:
            editor_map = {}

        group_path = self._group_read_path(project_name, proj)
        production_path = proj.get("production_path", "")

        output_dirs = self._find_output_dirs(group_path, project_name) if group_path else []
        if not output_dirs and production_path:
            output_dirs = self._find_output_dirs(production_path, project_name)

        if not output_dirs:
            return []

        # 预先扫描制作部目标目录, 拿到所有 (文件名, 大小) 集合
        dest_info = {}  # filename -> (size, mtime)
        if production_path:
            dest_dirs = self._find_output_dirs(production_path, project_name)
            for dd in dest_dirs:
                try:
                    for name in os.listdir(dd):
                        full = os.path.join(dd, name)
                        if os.path.isfile(full):
                            try:
                                dest_info[name] = (
                                    os.path.getsize(full),
                                    os.path.getmtime(full),
                                )
                            except OSError:
                                pass
                except OSError:
                    continue

        limit = episode_number.scope_limit(proj)
        files = []
        seen = set()
        for od in output_dirs:
            try:
                for name in os.listdir(od):
                    if name in seen or not _included(name, limit):
                        continue
                    seen.add(name)
                    full = os.path.join(od, name)
                    if os.path.isfile(full):
                        ext = os.path.splitext(name)[1].lower()
                        size = os.path.getsize(full)
                        delivered = name in dest_info
                        dest_size = dest_info.get(name, (0, 0))[0] if delivered else 0
                        size_match = delivered and (size == dest_size > 0 if limit else abs(size - dest_size) < 1024)
                        status = "delivered" if delivered else "pending"
                        if delivered and not size_match:
                            status = "size_mismatch"
                        files.append({
                            "name": name,
                            "path": full,
                            "size": size,
                            "size_mb": round(size / 1024 / 1024, 1),
                            "ext": ext,
                            "mtime": datetime.fromtimestamp(
                                os.path.getmtime(full)).strftime(
                                "%Y-%m-%d %H:%M"),
                            "parent_dir": os.path.basename(od) if od else "",
                            "delivered": delivered,
                            "delivery_status": status,  # delivered / pending / size_mismatch
                            "dest_size": dest_size,
                            "editor": self._editor_for_filename(name, editor_map),
                        })
            except OSError:
                continue

        files.sort(key=lambda x: _natural_key(x["name"]))
        return files

    def check_delivery_status(self, project_name):
        """比较组内NAS和制作部NAS的成片目录文件列表，自动判断交付状态。
        返回 'delivered' / 'partial' / 'pending' / None（无法判断）
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return None

        prod_path = proj.get("production_path", "")
        group_path = self._group_read_path(project_name, proj)

        if not prod_path or not group_path:
            return None

        source_dirs = self._find_output_dirs(group_path, project_name)
        if not source_dirs:
            return None  # 组内没有成片目录

        limit = episode_number.scope_limit(proj)

        def files(directories):
            found = {}
            for folder in directories:
                with os.scandir(folder) as entries:
                    for item in entries:
                        if not item.is_file():
                            continue
                        number = None
                        if limit:
                            if _episode_media(item.name) != "video":
                                continue
                            number = episode_number.extract_episode_number(item.name)
                            if not number or number > limit:
                                continue
                        size = item.stat().st_size
                        if size > 0:
                            found[(item.name, size)] = number
            return found

        try:
            expected = files(source_dirs)
            if not expected:
                return None
            dest_dirs = self._find_output_dirs(prod_path, project_name)
            if not dest_dirs and not os.path.isdir(prod_path):
                return None  # 制作部根目录失联，不能推断交付状态
            received = files(dest_dirs)
        except OSError:
            return None  # 枚举中断不能拿残缺结果覆盖上次的判断

        matched = expected.keys() & received.keys()
        complete = len(matched) == len(expected)
        if limit:
            complete = complete and len(expected) == limit and len(set(expected.values())) == limit
        return "delivered" if complete else "partial" if matched else "pending"

    def _start_delivery_check_background(self, production):
        """在后台线程中检测交付状态，避免阻塞 API 响应"""
        with self._lock:
            if self._delivery_check_running:
                return
            self._delivery_check_running = True

        def _check():
            try:
                for proj in production:
                    name = proj["name"]
                    current_status = proj.get("delivery_status", "pending")
                    # 初版成片目录不能证明多版本交付已完成，全剧和前 N 集遵循同一原则。
                    if (current_status == "delivering"
                            or proj.get("custom_status") in ("待交付", "待质检", "质检中", "交付中", "已交付", "已完成")
                            or self._deliver_task_active(name)[0]):
                        continue
                    try:
                        auto_status = self.check_delivery_status(name)
                        if not auto_status or auto_status == current_status or self._deliver_task_active(name)[0]:
                            continue
                        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        if self.db.apply_detected_delivery(proj, auto_status, now):
                            logger.info("交付状态更新: %s %s -> %s", name, current_status, auto_status)
                    except Exception as exc:
                        logger.warning("跳过交付状态检测失败的项目 %s: %s", name, exc)
            finally:
                with self._lock:
                    self._delivery_check_running = False

        threading.Thread(target=_check, daemon=True).start()

    def _move_to_completed(self, project_name):
        """将组内NAS上的项目目录移动到 O盘/00已完成/ 子目录。
        用于设为"已完成"时归档项目。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        group_root = self.nas.get("group_root", "")
        group_path = proj.get("group_path", "")
        if not group_root:
            return False, "组内根目录未配置"
        if not group_path or not os.path.isdir(group_path):
            # 组内路径不存在（可能本来就只有制作部NAS侧的记录），跳过
            return True, "项目无组内NAS目录，跳过移动"

        try:
            if self._real_path(group_root) not in self._real_path(group_path).parents:
                return False, "归档来源不在组内项目目录中"
            self._real_path(os.path.join(group_root, "00已完成"))
        except (OSError, ValueError) as exc:
            return False, str(exc)
        target_root = os.path.join(group_root, "00已完成")
        project_dir_name = os.path.basename(group_path.rstrip("\\/"))
        target_path = os.path.join(target_root, project_dir_name)

        # 已经在 00已完成 下了？跳过
        norm_target_root = os.path.normpath(target_root).rstrip("\\/")
        norm_group_path = os.path.normpath(group_path).rstrip("\\/")
        if norm_group_path.startswith(norm_target_root + os.sep) or norm_group_path == norm_target_root:
            return True, "项目已在 00已完成 下，跳过移动"

        # 目标已存在同名目录（用户可能已手动移动过）
        if os.path.isdir(target_path):
            return False, "00已完成 下已存在同名目录，跳过移动"

        # 只允许同盘重命名，拒绝跨盘复制后删除源目录的降级操作。
        try:
            os.makedirs(target_root, exist_ok=True)
            if os.path.lexists(target_path):
                return False, "归档目标已存在，保留现有目录"
            os.rename(group_path, target_path)
        except OSError as exc:
            return False, "归档失败，保留现有目录: " + str(exc)

        # 更新 DB 中的 group_path
        self.db.update_project_status(project_name, group_path=target_path)
        # 清缓存
        with self._lock:
            self._output_dir_cache.clear()

        logger.info("项目已移入 00已完成: %s -> %s", group_path, target_path)
        self.db.add_sync_log(
            project_name, "移入已完成", "group",
            file_path=target_path, status="success",
            message="已移入 00已完成")
        return True, "项目已移入 00已完成"

    def set_custom_status(self, project_name, status, delivery_template=None):
        with self.reviews.lock(project_name):
            return self._change_status(project_name, status, delivery_template)

    def _change_status(self, project_name, status, delivery_template):
        """设置项目的自定义状态。

        状态动作：
        - 设为"修改中"时，在01上映单集版目录中新建以日期命名的文件夹（如0810修改）。
        - 设为"待交付"时，先在项目根目录准备交付版本目录；
          delivery_template 可由前端选择，不传则按部门自动解析。
        - 设为"已完成"时，自动将组内NAS项目移动到 00已完成 子目录。
        审核循环：支持"审核中 → 修改中 → 二审中 → 修改中 → 三审中..."动态递增，
        状态名含"N审中"（二审/三审/四审...），由 _next_review_status 自动推进。
        """
        # 基础状态 + 动态"N审中"（二审/三审/四审...）
        base_statuses = ["", "分集中", "剪辑中", "待提交审核", "审核中", "修改中",
                         "交付中", "待交付", "待质检", "质检中", "已完成"]
        if status not in base_statuses and not self._is_review_status(status):
            return False, "无效的状态: " + str(status)

        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        old_status = proj.get("custom_status", "")
        if old_status == status and (self.reviews.reviewing(status) or status == "修改中"):
            return True, "当前已是" + status
        if status == "待交付":
            ok, delivery_message = self._copy_delivery_folder(project_name, delivery_template)
            if not ok:
                return False, "交付目录准备失败，原状态已保留。" + delivery_message

        # 状态推进时清掉残留的同步进度文案。
        # 否则同步中途挂住（如 COM 卡死）会留下“10% 完整同步项目目录...”，
        # 即使后续手动分集、状态已改为剪辑中，界面仍一直显示那句同步中。
        _old_prog = (proj.get("sync_progress") or "").strip()
        _extra = {}
        if _old_prog and ("同步" in _old_prog or "%" in _old_prog):
            _extra["sync_progress"] = ""
            # 若卡在 syncing，顺手把 sync_status 也收回来
            if (proj.get("sync_status") or "") == "syncing":
                _extra["sync_status"] = "synced"
                if not proj.get("last_synced_at"):
                    _extra["last_synced_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if old_status != status and _old_prog.startswith(("质检未通过，", "质检通过，", "质检进行中")):
            _extra["sync_progress"] = ""
        self.db.update_project_status(project_name, custom_status=status, **_extra)
        logger.info("项目状态变更: %s %s -> %s", project_name, old_status, status)

        # 状态变更写入审计日志（供项目时间线展示）
        try:
            self.db.add_audit_log(
                project_name, "状态变更",
                "%s -> %s" % (old_status or "未设置", status))
        except Exception as e:
            logger.warning("状态变更写审计日志失败: %s", e)

        # 融合功能：状态改为"已完成"时，自动记录交付/归档日期到日历（若未设置）
        if status == "已完成":
            try:
                cur_date = proj.get("delivered_date") or ""
                if not cur_date:
                    self.db.update_project_status(
                        project_name,
                        delivered_date=datetime.now().strftime("%Y-%m-%d"))
                    logger.info("项目已完成，自动记录交付日期: %s", project_name)
            except Exception as e:
                logger.warning("记录交付日期失败: %s", e)

        try:
            created = self.reviews.entered(proj, status)
            if created:
                return True, "状态已更新为修改中，" + created
        except (OSError, ValueError) as exc:
            logger.warning("逐轮审核记录或修改目录创建失败：%s", type(exc).__name__)
            warning = str(exc) if isinstance(exc, ValueError) else "请检查本地存储和组内成片目录"
            return True, f"状态已更新为{status}，本轮记录或修改目录创建失败，{warning}"

        # 设为"修改中"时，在01上映单集版目录中新建日期文件夹
        if status == "修改中":
            ok, msg = self._create_revision_folder(project_name)
            if not ok:
                return True, "状态已更新为修改中，但创建修改文件夹失败: " + msg
            return True, "状态已更新为修改中，" + msg

        if status == "待交付":
            return True, "状态已更新为待交付，" + delivery_message

        # 设为"已完成"时，自动将组内NAS项目移入 00已完成 子目录
        if status == "已完成":
            ok, msg = self._move_to_completed(project_name)
            if not ok:
                return True, "状态已更新为已完成，但移动项目失败: " + msg
            return True, "状态已更新为已完成，" + msg

        return True, "状态已更新为: " + status

    def _is_review_status(self, status):
        """判断状态是否为"N审中"（二审/三审/四审...）。"""
        s = str(status or "").strip()
        # 匹配 "X审中"（X为中文数字：二/三/四/五/六/七/八/九/十）
        return bool(re.match(r'^[二三四五六七八九十]审中$', s))

    def _next_review_status(self, old_status):
        """根据当前状态推进到下一审核轮次。
        审核中(第1次) 修改后 → 二审中；二审中 修改后 → 三审中；以此类推。"""
        cn_num = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]
        s = str(old_status or "").strip()
        if s == "审核中" or s == "待提交审核":
            return "二审中"
        if s == "修改中":
            return "审核中"  # 修改中提交 → 若首次则审核中（由调用方判断）
        # 解析当前是第几审
        m = re.match(r'^([一二三四五六七八九十])审中$', s)
        if m:
            idx = cn_num.index(m.group(1))
            if idx < len(cn_num) - 1:
                return cn_num[idx + 1] + "审中"
        return "审核中"

    def _create_revision_folder(self, project_name):
        """在项目的01上映单集版目录中新建以日期命名的修改文件夹（如0810修改）。
        如果同名文件夹已存在则不重复创建。
        管理员进程无法直接写映射盘符，用 UNC 路径 + cmd mkdir 兜底。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        group_path = proj.get("group_path", "")
        if not group_path:
            return False, "项目无组内路径"

        # 查找01上映单集版目录
        output_dirs = self._find_output_dirs(group_path, project_name)
        if not output_dirs:
            return False, "未找到%s目录" % self._get_output_dir_name(project_name)

        output_dir = output_dirs[0]

        # 生成日期文件夹名：MMDD修改
        now = datetime.now()
        folder_name = "%02d%02d修改" % (now.month, now.day)
        folder_path = os.path.join(output_dir, folder_name)

        # 检查是否已存在（用 UNC 路径检查，绕过权限隔离）
        unc_path = self._to_unc(folder_path)
        if os.path.isdir(unc_path) or os.path.isdir(folder_path):
            return True, "修改文件夹已存在: " + folder_name

        try:
            # 方案1：直接 Python makedirs（非管理员模式可用）
            try:
                os.makedirs(folder_path, exist_ok=True)
            except (PermissionError, OSError):
                # 方案2：管理员权限隔离，用 cmd mkdir + UNC 路径兜底
                result = subprocess.run(
                    ["cmd", "/c", "mkdir", unc_path],
                    capture_output=True, timeout=30)
                if result.returncode != 0 and not os.path.isdir(folder_path):
                    raise OSError(
                        "无法创建文件夹（权限被拒绝）。"
                        "请确保程序以非管理员模式运行（双击 start.bat 启动即可）。")

            logger.info("创建修改文件夹: %s", folder_path)
            self.db.add_sync_log(
                project_name, "创建修改文件夹", "group",
                file_path=folder_path, status="success",
                message="已创建: " + folder_name)
            return True, "已创建修改文件夹: " + folder_name
        except Exception as e:
            self.db.add_sync_log(
                project_name, "创建修改文件夹失败", "group",
                file_path=folder_path, status="error", message=str(e))
            return False, str(e)

    def _create_delivery_layout(self, project_name, project, template):
        """只在已有组内项目下创建缺少的空目录，不读取素材，不替换任何文件。"""
        from output_dir_util import delivery_layout, find_delivery_dir, is_subtitle_folder

        group = self._real_path(project["group_path"])
        if not group.is_dir():
            raise ValueError("组内项目目录不可用，请检查共享盘或先同步项目")
        layout = delivery_layout(template["folder_name"], template["versions"])
        name = layout["folder_name"]
        if name.casefold() in {self._get_output_dir_name(project_name).casefold(), "00已完成"}:
            raise ValueError("交付根目录不能与初版或归档目录同名")
        old = find_delivery_dir(str(group), self.config, preferred=name)
        if old and old.casefold() != name.casefold():
            # 历史项目沿用已识别的交付目录，禁止把其他部门的模板拼到原交付物里。
            self._real_path(group / old)
            return True, f"已沿用原交付目录「{old}」，未创建另一套目录"
        root = self._real_path(group / name)
        if root.parent != group or (root.exists() and not root.is_dir()):
            raise ValueError(f"交付根目录「{name}」与已有文件冲突")
        existing = set()
        if root.is_dir():
            with os.scandir(root) as dirs:
                existing = {entry.name for entry in dirs if entry.is_dir(follow_symlinks=False)}
        subtitles = [n for n in existing if is_subtitle_folder(n)]
        missing = []
        for item in layout["versions"]:
            if not item["enabled"]:
                continue
            child = item["name"]
            if is_subtitle_folder(child) and subtitles:
                # 旧模板可能只叫 SRT。保留真实目录，避免再建另一份。
                for entry in subtitles:
                    self._real_path(root / entry)
                continue
            path = self._real_path(root / child)
            if path.parent != root or (path.exists() and not path.is_dir()):
                raise ValueError(f"「{child}」已存在同名文件，请核对后重试")
            if not path.is_dir():
                missing.append(path)
        root.mkdir(exist_ok=True)
        for path in missing:
            self._real_path(path).mkdir(exist_ok=True)
        active = [v["name"] for v in layout["versions"] if v["enabled"]]
        self.db.record_delivery_layout(project, name, active)
        getattr(self, "_delivery_stats_cache", {}).pop(project_name, None)
        message = f"「{name}」已创建 {len(missing)} 个版本目录" if missing else f"已沿用「{name}」的现有目录"
        self.db.add_sync_log(project_name, "准备交付目录", "delivery_folder->group",
                             file_path=str(root), status="success", message=message)
        return True, message

    def _copy_delivery_folder(self, project_name, template_source=None):
        """优先按目录定义创建缺少的版本，保留已存在的文件，兼容旧路径模板。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        group_path = proj.get("group_path", "")
        if not group_path:
            return False, "项目无组内路径"

        specified = (template_source or "").strip()
        if specified.startswith("tree:"):
            from output_dir_util import delivery_choice, normalize_delivery_templates
            try:
                tpl = next((item for item in normalize_delivery_templates(self.config)
                            if delivery_choice(item) == specified), None)
            except ValueError as exc:
                return False, str(exc)
            if not tpl:
                return False, "模板已变更，请重新选择"
            if proj.get("delivery_folder"):
                tpl["folder_name"] = proj["delivery_folder"]
        elif specified:
            # 旧模板路径，兼容尚未更新的客户端。
            from output_dir_util import legacy_desktop_layout
            tpl = {"source": specified, "folder_name": os.path.basename(specified.rstrip("\\/")),
                   **legacy_desktop_layout(specified)}
        else:
            try:
                from output_dir_util import (resolve_delivery_template,
                                             resolve_delivery_folder_name)
                tpl = resolve_delivery_template(self.db, self.config, project_name)
            except (OSError, ValueError) as exc:
                return False, str(exc)

        if "versions" in tpl:
            try:
                return self._create_delivery_layout(project_name, proj, tpl)
            except (OSError, ValueError) as exc:
                return False, str(exc)

        src = (tpl.get("source") or "").strip()
        folder_name = (tpl.get("folder_name") or "").strip()
        if not src or not os.path.isdir(src):
            _msg = "交付模板文件夹不存在: " + (src or "(未配置)")
            # 模板目录可能被改名/移走，给一个候选提示，而不是只报错
            try:
                from output_dir_util import suggest_renamed_template
                _sug = suggest_renamed_template(src)
                if _sug:
                    _msg += "；可能已改名为「%s」，请在「设置 → 部门交付模板」里更新路径" % _sug
            except Exception:
                pass
            return False, _msg

        # 仅当没指定模板时，才允许“沿用项目下已有的旧交付目录”
        if not specified:
            try:
                from output_dir_util import resolve_delivery_folder_name
                folder_name = resolve_delivery_folder_name(
                    self.db, self.config, project_name) or folder_name
            except Exception:
                pass

        dst = os.path.join(group_path, folder_name)

        # 已存在就不动：以前是删掉重建，现在改成不覆盖——
        # 部门模板切换后很容易重复触发，不能把用户已放进去的交付物清空。
        if os.path.isdir(dst):
            self.db.add_sync_log(
                project_name, "交付文件夹已存在", "delivery_folder->group",
                file_path=dst, status="info",
                message="跳过复制（不覆盖已有内容）: " + dst)
            logger.info("交付文件夹已存在，跳过复制: %s", dst)
            return True, "交付文件夹已存在，未覆盖: " + dst

        logger.info("复制交付文件夹: %s -> %s", src, dst)
        self.db.add_sync_log(
            project_name, "复制交付文件夹", "delivery_folder->group",
            file_path=src, status="info",
            message="源: " + src + " -> 目标: " + dst)

        try:
            # 只在模板根过滤重复占位，不改原模板，不影响其他目录里同名的素材。
            aliases = empty_subtitle_aliases(src, os.listdir(src))
        except OSError as exc:
            return False, "无法检查交付模板: " + str(exc)

        def ignore_duplicate(path, names):
            return aliases if os.path.normpath(path) == os.path.normpath(src) else ()

        try:
            # 方案1：Python shutil.copytree（Windows本地路径最快）
            import shutil as _shutil
            _shutil.copytree(src, dst, ignore=ignore_duplicate)
            self.db.add_sync_log(
                project_name, "交付文件夹复制完成", "delivery_folder->group",
                file_path=src, status="success", message="已复制到: " + dst)
            return True, "已复制到: " + dst
        except Exception as e1:
            logger.warning("shutil 复制失败，尝试 robocopy 兜底: %s", e1)
            try:
                import subprocess as _sp
                dst_unc = dst
                if hasattr(self, '_to_unc'):
                    dst_unc = self._to_unc(dst) or dst
                # /E 递归复制所有子目录（包括空的），不删除目标原有文件
                cmd = ["robocopy", src, dst_unc, "/E", "/R:1", "/W:1", "/NP"]
                if aliases:
                    # /XD 指定完整源路径，避免把下级资料目录里的同名文件夹一并过滤。
                    cmd.extend(["/XD", *(os.path.abspath(os.path.join(src, n)) for n in sorted(aliases))])
                result = _sp.run(cmd, capture_output=True, timeout=60)
                if result.returncode >= 8:
                    raise OSError(f"robocopy 复制失败（退出码 {result.returncode}）")
                if os.path.isdir(dst):
                    self.db.add_sync_log(
                        project_name, "交付文件夹复制完成(robocopy兜底)", "delivery_folder->group",
                        file_path=src, status="success", message="已复制到: " + dst)
                    return True, "已复制到: " + dst + " (robocopy)"
                self.db.add_sync_log(
                    project_name, "交付文件夹复制失败", "delivery_folder->group",
                    file_path=src, status="error",
                    message="shutil: %s | robocopy 后目标目录不存在" % e1)
                return False, "复制失败: " + str(e1)
            except Exception as e2:
                self.db.add_sync_log(
                    project_name, "交付文件夹复制异常", "delivery_folder->group",
                    file_path=src, status="error",
                    message="shutil: %s | robocopy: %s" % (e1, e2))
                return False, "复制失败: shutil=%s, robocopy=%s" % (e1, e2)

    @staticmethod
    def _matches_checked_source(source, expected):
        # 仅对从质检直接发起的整目录操作额外限定其来源。
        return expected is None or (os.path.isabs(expected) and
                                    os.path.normcase(os.path.normpath(source)) ==
                                    os.path.normcase(os.path.normpath(expected)))

    def deliver_to_production(self, project_name, batch_id=None, *, expected_source=None):
        """一键交付：把组内NAS项目下的 000交付 整个复制到制作部NAS对应项目的 000交付 目录。
        异步执行，进度通过 get_deliver_status 查询。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            logger.warning("[DELIV] deliver_to_production: 项目不存在 name=%s", project_name)
            return False, "项目不存在"

        group_path = proj.get("group_path", "") or ""
        prod_path = proj.get("production_path", "") or ""
        if not prod_path:
            logger.warning("[DELIV] deliver_to_production: 项目无 production_path name=%s group_path=%s", project_name, group_path)
            return False, "该项目无制作部NAS路径，无法一键交付"

        folder_name = self.get_delivery_folder_name(project_name)
        if not group_path or not self._delivery_leaf(folder_name):
            return False, "组内路径或交付目录无效"
        src = os.path.join(group_path, folder_name)
        if not self._matches_checked_source(src, expected_source):
            return False, "交付目录已变更，请重新核对质检目录"
        dst = os.path.join(prod_path, folder_name)
        logger.info("[DELIV] deliver_to_production 准备: project=%s src=%s dst=%s", project_name, src, dst)

        if not os.path.isdir(src):
            logger.warning("[DELIV] deliver_to_production: 源目录不存在 src=%s", src)
            return False, "组内NAS项目下不存在 %s 目录" % folder_name

        # 审计：高危整目录交付
        try:
            self.db.add_audit_log(
                project_name, "整目录交付",
                "一键交付 %s -> %s" % (src, dst))
        except Exception:
            pass

        # 僵尸任务检测：running 但长时间没心跳的自动释放，不用重启软件
        _active, _ = self._deliver_task_active(project_name)
        if _active:
            return False, "已有交付任务在进行中"

        limit = episode_number.scope_limit(proj)
        total_files = 0
        try:
            for _, _, files in os.walk(src):
                total_files += sum(_included(name, limit) for name in files) if limit else len(files)
        except OSError:
            pass

        run_id = self.db.insert_deliver_run(
            project_name, src, dst, total_files,
            status="running", message="正在准备...",
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        with self._lock:
            if self._deliver_task_active(project_name)[0]:
                self.db.finish_deliver_run(run_id, "interrupted", "已有回传任务",
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                return False, "已有交付任务在进行中"
            self._deliver_tasks[project_name] = {
                "run_id": run_id, "verified_copy": True, "scope_limit": limit, "batch_id": batch_id or uuid4().hex,
                "status": "starting",
                "total": total_files,
                "current": 0,
                "pct": 0,
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "message": "正在准备...",
                "src": src,
                "dst": dst,
            }

        self.db.add_sync_log(
            project_name, "一键交付启动", "group->production",
            file_path=src, status="info",
            message="目标: " + dst + "，共 " + str(total_files) + " 个文件")

        threading.Thread(
            target=self._run_deliver_to_production,
            args=(project_name, src, dst),
            daemon=True).start()

        return True, "交付已启动，共 %d 个文件" % total_files


    @staticmethod
    def _delivery_leaf(name):
        return (isinstance(name, str) and bool(name.strip(" ."))
                and name == name.strip() and not name.endswith(".")
                and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
                and not PureWindowsPath(name).is_reserved())

    def deliver_delivery_folder(self, project_name, folder_name):
        result = self.deliver_delivery_folders_batch(project_name, [folder_name])
        return result[0]["ok"], result[0]["message"]

    def deliver_delivery_folders_batch(self, project_name, folder_names, *, expected_source=None):
        """原子登记任务。保留全部选项，缺失的子目录同样计入失败。"""
        def fail(message):
            return [dict(name="", ok=False, message=message)]
        proj = self.db.get_project(project_name)
        if not proj or not proj.get("group_path") or not proj.get("production_path"):
            return fail("项目缺少组内或制作部路径")
        root = self.get_delivery_folder_name(project_name)
        if (not isinstance(folder_names, list) or not folder_names or not self._delivery_leaf(root)
                or not all(self._delivery_leaf(n) for n in folder_names)):
            return fail("交付目录名无效")
        batch_id = uuid4().hex
        names = list(dict.fromkeys(folder_names))
        if expected_source is not None and (names != [root] or
                not self._matches_checked_source(os.path.join(proj["group_path"], root), expected_source)):
            return fail("质检目录与交付目录不同，请核对报告和项目")
        if root in names:
            if len(names) != 1:
                return fail("请单独选择整目录交付或子文件夹")
            ok, msg = self.deliver_to_production(project_name, batch_id=batch_id, expected_source=expected_source)
            return [dict(name=root, ok=ok, message=msg, batch_id=batch_id)]
        src = os.path.join(proj["group_path"], root)
        dst = os.path.join(proj["production_path"], root)
        with self._lock:
            if self._deliver_task_active(project_name)[0]:
                return fail("已有回传任务在进行中")
            self._deliver_tasks[project_name] = dict(
                task_type="delivery_folders", batch_id=batch_id, status="starting", total=len(names), current=0,
                scope_limit=episode_number.scope_limit(proj),
                pct=0, message="正在准备交付", started_at=time.time(), dst=dst)
        try:
            threading.Thread(target=self._run_delivery_folders_batch,
                             args=(project_name, names, src, dst), daemon=True).start()
        except Exception as exc:
            with self._lock:
                self._deliver_tasks[project_name].update(status="error", message=str(exc))
            return fail(str(exc))
        return [dict(name=n, ok=True, message="已加入回传队列", batch_id=batch_id) for n in names]

    def _run_delivery_folders_batch(self, project_name, folder_names, src_parent, dst_parent):
        import task_registry as tr
        with self._lock:
            task = self._deliver_tasks[project_name]
            task["status"] = "running"
        results = []
        total = len(folder_names)
        tid = None
        status, detail = "error", "批量回传失败"
        try:
            limit = self._checked_delivery_limit(project_name, task)
            tid = tr.start("delivery", project_name, total, "正在回传", dst_parent)
            task["task_id"] = tid
            task["unit"] = "文件夹"
            self.db.update_project_status(project_name, sync_progress="回传 0/%d 文件夹" % total)
            # 即使只选了旧占位，也要从同级真实目录判断。未选的字幕绝不加入回传。
            aliases = empty_subtitle_aliases(src_parent, os.listdir(src_parent))
            skipped = set()
            for name in folder_names:
                src, dst = os.path.join(src_parent, name), os.path.join(dst_parent, name)
                with self._lock:
                    if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                        raise RuntimeError("任务已中断")
                    task["message"] = "正在回传 " + name
                try:
                    def transfer(current, count, pct, message):
                        whole = min(99,int(100*(len(results)+pct/100)/total))
                        with self._lock:
                            task.update(pct=whole,message=message,last_beat=time.time())
                        tr.update(tid,pct=whole,message=message)
                    if name in aliases:
                        # 系统目录元数据不属于交付物，结束前复核占位是否仍为空。
                        skipped.add(name)
                        ok, msg = True, "重复的空字幕目录，已跳过"
                    else:
                        ok, msg = self._copy_dir(src, dst, exclude_patterns=None, transfer_progress=transfer,
                                                 include_file=lambda rel, size: _included(rel.name, limit, size))
                except Exception as exc:
                    ok, msg = False, str(exc)
                results.append(dict(name=name, ok=ok, message=msg, skipped=name in skipped))
                size = 0
                if ok and limit:
                    for root, _, files in os.walk(src):
                        for file in files:
                            if _included(file, limit):
                                try:
                                    size += os.path.getsize(os.path.join(root, file))
                                except OSError:
                                    pass
                elif ok:
                    size = self._count_dir_stats(src)[1]
                if name not in skipped:
                    self.db.add_delivery_log(project_name, name + "/(整个交付文件夹)",
                                             src, dst, size, "success" if ok else "error", msg)
                done = sum(r["ok"] for r in results)
                with self._lock:
                    task.update(current=done, pct=min(99, 100*done//total), results=results.copy())
                tr.update(tid, current=done, message=f"已校验 {done}/{total} 个文件夹")
                self.db.update_project_status(project_name, sync_progress="回传 %d/%d 文件夹" % (done, total))
            failed = [r for r in results if not r["ok"]]
            if failed:
                detail = ("部分回传失败" if done else "回传失败") + "，" + "、".join(
                    r["name"] for r in failed) + " — " + failed[0]["message"]
                with self._lock:
                    task.update(failed_folders=[r["name"] for r in failed], partial=bool(done))
            else:
                with self._lock:
                    if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                        raise RuntimeError("任务已中断")
                # 自动归档前再次检查整批目录，防止早先复制的文件在途中发生变化。
                scope = _DeliveryScope(limit)
                if limit:
                    scope.expect_versions(set(folder_names) - skipped)
                for name in folder_names:
                    if name in skipped:
                        continue
                    if not self._dst_already_complete(os.path.join(src_parent, name),
                                                      os.path.join(dst_parent, name),
                                                      include_file=lambda rel, size, folder=Path(name): scope.include(folder / rel, size)):
                        raise RuntimeError(name + " 最终复核失败")
                if skipped and not skipped.issubset(empty_subtitle_aliases(src_parent, os.listdir(src_parent))):
                    raise RuntimeError("字幕目录内容已变化，请重新核对")
                if len(skipped) == total:
                    task["partial"] = True
                    status, detail = "done", "已跳过重复的空字幕目录，未回传文件。请选择实际字幕所在目录。"
                    return
                self._checked_delivery_limit(project_name, task)
                with self._lock:
                    if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                        raise RuntimeError("复核期间任务已中断")
                incomplete = scope.incomplete(src_parent)
                project = self.db.get_project(project_name)
                versions = self.db.get_delivery_versions(project, Path(src_parent).name)
                if (versions or (skipped and not limit)) and not incomplete:
                    total_eps = episode_number.required_total(project)
                    if not self._delivery_completeness_check(src_parent, total_eps, limit=limit,
                                                            versions=versions)["all_ok"]:
                        incomplete = "交付文件仍未齐套"
                if (limit or skipped or versions) and not incomplete:
                    # 单选版本只完成本次拷贝，不能连同未选版本自动归档。
                    selected = {name.casefold() for name in folder_names}
                    with os.scandir(src_parent) as siblings:
                        for sibling in siblings:
                            if sibling.is_dir() and sibling.name.casefold() not in selected:
                                if sibling.name in empty_subtitle_aliases(src_parent, [*folder_names, sibling.name]):
                                    continue
                                incomplete = "尚未核对文件夹 " + sibling.name
                                break
                            if (sibling.is_file() and _episode_media(sibling.name)
                                    and _included(sibling.name, limit)):
                                incomplete = "尚未核对交付根目录文件 " + sibling.name
                                break
                if incomplete:
                    status, detail = "done", "已回传所选文件夹，" + incomplete + "，未自动归档"
                    task.update(partial=True, missing_note=incomplete)
                    self.db.update_project_status(project_name, delivery_status="partial", sync_progress=detail)
                    return
                ok, msg = self.set_custom_status(project_name, "已完成")
                if not ok:
                    raise RuntimeError(msg)
                self.db.update_project_status(project_name, delivery_status="delivered",
                    last_delivered_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                status, detail = "done", f"批量回传完成，共 {total - len(skipped)} 个文件夹"
                if skipped:
                    detail += f"，已跳过 {len(skipped)} 个空字幕占位目录"
                if "移动项目失败" in msg:
                    detail += "，归档待处理"
        except Exception as exc:
            logger.exception("交付任务异常")
            detail = "批量回传失败: " + str(exc)
        finally:
            with self._lock:
                task.update(status=status, message=detail, finished_at=time.time())
                if status == "done":
                    task["pct"] = 100
            if tid:
                tr.finish(tid, status, message=detail)
            self.db.update_project_status(project_name, sync_progress=detail)
            self._sse_publish(dict(type="deliver", project=project_name, status=status,
                                   partial=bool(task.get("partial")), message=detail, path=dst_parent, mode="delivery"))

    def deliver_initial_version(self, project_name):
        """把组内 NAS 的 01上映单集版 目录整体推送到制作部 NAS，完成后状态自动变为"审核中"。
        触发场景：剪辑中的项目点击"统计"后发现集数已达标。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        if proj.get("custom_status") != "剪辑中":
            return False, "仅剪辑中的项目可执行初版交付"

        src, err = self.get_source_dir(project_name)
        if not src:
            return False, "组内成片目录未找到: " + str(err)

        dst, err = self.get_dest_dir(project_name)
        if not dst:
            # 制作部成片目录还不存在，自动创建
            prod_path = proj.get("production_path", "")
            if not prod_path or not self._delivery_leaf(self._get_output_dir_name(project_name)):
                return False, "制作部路径或成片目录无效"
            dst = os.path.join(prod_path, self._get_output_dir_name(project_name))
            try:
                os.makedirs(dst, exist_ok=True)
            except Exception as e:
                return False, "无法创建制作部成片目录: " + str(e)

        # 僵尸任务检测：running 但长时间没心跳的自动释放，不用重启软件
        _active, _ = self._deliver_task_active(project_name)
        if _active:
            return False, "已有交付任务在进行中"

        limit = episode_number.scope_limit(proj)
        total_files = 0
        try:
            for _, _, files in os.walk(src):
                total_files += sum(_included(name, limit) for name in files) if limit else len(files)
        except OSError:
            pass

        run_id = self.db.insert_deliver_run(
            project_name, src, dst, total_files,
            status="running", message="初版交付 - 正在准备...",
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        with self._lock:
            if self._deliver_task_active(project_name)[0]:
                self.db.finish_deliver_run(run_id, "interrupted", "已有回传任务",
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                return False, "已有交付任务在进行中"
            self._deliver_tasks[project_name] = {
                "run_id": run_id, "verified_copy": True, "scope_limit": limit,
                "task_type": "initial_version",
                "status": "starting",
                "total": total_files,
                "current": 0,
                "pct": 0,
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "message": "初版交付 - 正在准备...",
                "src": src,
                "dst": dst,
            }

        self.db.add_sync_log(
            project_name, "初版交付启动", "group->production",
            file_path=src, status="info",
            message="目标: " + dst + "，共 " + str(total_files) + " 个文件")

        threading.Thread(
            target=self._run_deliver_initial_version,
            args=(project_name, src, dst),
            daemon=True).start()

        return True, "初版交付已启动，共 %d 个文件" % total_files

    def _run_deliver_initial_version(self, project_name, src, dst):
        with self._lock:
            task = self._deliver_tasks.get(project_name, {})
            task["status"] = "running"
        task["message"] = "初版交付 - 正在复制..."
        import task_registry as tr
        tid = task["task_id"] = tr.start("delivery",project_name,total=task.get("total",0),message=task["message"],path=dst)
        try:
            ok, msg = self._copy_with_progress(project_name, task, src, dst)
            if not ok:
                raise RuntimeError(msg)
            detail = "初版交付完成"
            if task.get("missing_note"):
                detail = "已回传现有文件，" + task["missing_note"] + "，未进入审核"
                self.db.update_project_status(project_name, delivery_status="partial", sync_progress=detail)
            else:
                self.db.update_project_status(project_name, custom_status="审核中",
                    delivery_status="delivered", last_delivered_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            with self._lock:
                task.update(status="done", current=task["total"], pct=100, message=detail,
                            finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            self._sse_publish(dict(type="deliver", project=project_name, status="done",
                                   partial=bool(task.get("partial")), message=detail))
            self.db.add_sync_log(project_name, "初版部分回传" if task.get("partial") else "初版交付完成",
                                 "group->production", file_path=src, status="success",
                                 message=detail if task.get("partial") else msg)
        except Exception as exc:
            with self._lock:
                task.update(status="error", message="初版交付失败: " + str(exc))
            self._sse_publish(dict(type="deliver", project=project_name, status="error",
                                   partial=False, message=str(exc)))
        finally:
            tr.finish(tid, "done" if task.get("status")=="done" else "error", message=task.get("message"))
            run_id = task.get("run_id")
            if run_id:
                try:
                    with self._lock:
                        final_status = task.get("status", "unknown")
                        final_msg = task.get("message", "")
                    self.db.finish_deliver_run(
                        run_id, final_status, final_msg,
                        finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                except Exception as _e:
                    logger.warning("finish_deliver_run 失败: %s", _e)

    def _copy_with_progress(self, project_name, task, src, dst):
        import task_registry as tr
        tid = task.get("task_id")
        """只统计已校验的源文件，目标中无关文件不计入进度。"""
        last = 0
        def report(current, total):
            nonlocal last
            now = time.monotonic()
            with self._lock:
                if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                    raise ValueError("交付已中断")
                task.update(current=current,total=total,pct=max(task.get("pct",0),min(99,100*current//max(1,total))),
                            message="已核验 %d/%d 文件"%(current,total))
                task["last_beat"] = time.time()
            if tid:
                tr.update(tid, current=current, total=total, pct=task["pct"], message="已核验 %d/%d 文件" % (current,total))
            if now - last >= 1:
                self.db.update_project_status(project_name,
                    sync_progress="回传 %d/%d 文件" % (current, total))
                last = now
        def transfer(current, total, pct, message):
            with self._lock:
                if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                    raise ValueError("回传已中断")
                task.update(current=current, total=total, pct=pct, message=message, last_beat=time.time())
            if tid:
                tr.update(tid, current=current, total=total, pct=pct, message=message)
        scope = _DeliveryScope(self._checked_delivery_limit(project_name, task),
                               initial=task.get("task_type") == "initial_version")
        copy_options = {"include_file": scope.include} if scope.limit else {}
        aliases = set()
        if src and not scope.initial:
            with os.scandir(src) as folders:
                versions = {entry.name for entry in folders if entry.is_dir(follow_symlinks=False)}
            aliases = empty_subtitle_aliases(src, versions)
            if aliases:
                copy_options["skip_root_dirs"] = aliases
            if scope.limit:
                scope.expect_versions(versions - aliases)
        result = self._copy_dir(src, dst, None, progress=report, transfer_progress=transfer, **copy_options)
        if result[0] and aliases and not aliases.issubset(empty_subtitle_aliases(src, versions)):
            return False, "字幕目录内容已变化，请重新核对"
        self._checked_delivery_limit(project_name, task)
        if result[0] and src:
            incomplete = scope.incomplete(src)
            if not scope.initial and not incomplete:
                project = self.db.get_project(project_name)
                required = self.db.get_delivery_versions(project, Path(src).name)
                if required:
                    dc = self._delivery_completeness_check(
                        src, episode_number.required_total(project), limit=scope.limit, versions=required)
                    if not dc["all_ok"]:
                        names = "、".join(f["name"] for f in dc["folders"] if not f["ok"])
                        incomplete = "交付文件仍未齐套" + ("（" + names + "）" if names else "")
            if scope.limit or incomplete:
                task["missing_note"] = incomplete
                task["partial"] = bool(incomplete)
        with self._lock:
            if self._deliver_tasks.get(project_name) is not task or task["status"] != "running":
                return False, "交付已中断"
        return result

    def _run_deliver_to_production(self, project_name, src, dst):
        _tid = ""
        try:
            import task_registry as _tr
            _tid = _tr.start("delivery", project_name,
                             total=0, message="正在复制…", path=dst)
        except Exception:
            _tid = ""
        with self._lock:
            task = self._deliver_tasks.get(project_name, {})
            task["status"] = "running"
            task["message"] = "正在复制..."
            task["task_id"] = _tid
            _total = task.get("total", 0) or 0
        try:
            self.db.update_project_status(project_name, sync_progress="回传 0/%d 文件" % _total)
            ok, msg = self._copy_with_progress(project_name, task, src, dst)
            if ok:
                _total = task["total"]
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if task.get("missing_note"):
                    detail = "已回传现有文件，" + task["missing_note"] + "，未自动归档"
                    self.db.update_project_status(project_name, delivery_status="partial", sync_progress=detail)
                else:
                    self.db.update_project_status(project_name, delivery_status="delivered",
                        last_delivered_at=now, custom_status="已完成",
                        sync_progress="回传 %d/%d 文件（交付完成）" % (_total, _total))
                    archived, reason = self._move_to_completed(project_name)
                    detail = "交付完成" if archived else "交付完成，归档待处理：" + reason
                with self._lock:
                    task.update(current=task["total"], pct=100, status="done",
                                message=detail, finished_at=now)
                if _tid:
                    _tr.finish(_tid, "done", message=detail, path=dst)
                self._sse_publish(dict(type="deliver", project=project_name, status="done",
                                       mode="delivery", partial=bool(task.get("partial")), message=detail, path=dst))
                self.db.add_sync_log(
                    project_name, "一键部分回传" if task.get("partial") else "一键交付完成", "group->production",
                    file_path=src, status="success",
                    message=detail if task.get("partial") else "已交付到: " + dst + "（" + str(msg) + "）")
            else:
                err = str(msg or "未知错误")
                with self._lock:
                    task["status"] = "error"
                    self._sse_publish({"type":"deliver","project":project_name,"status":"error","partial":False,"message":err})
                    task["message"] = "交付失败: " + err
                self.db.update_project_status(project_name, sync_progress="交付失败")
                self.db.add_sync_log(
                    project_name, "一键交付失败", "group->production",
                    file_path=src, status="error", message=err)
        except Exception as e:
            with self._lock:
                task["status"] = "error"
                self._sse_publish({"type":"deliver","project":project_name,"status":"error","partial":False,"message":str(e)})
                task["message"] = "交付异常: " + str(e)
            self.db.update_project_status(project_name, sync_progress="交付异常: " + str(e))
            self.db.add_sync_log(
                project_name, "一键交付异常", "group->production",
                file_path=src, status="error", message=str(e))
        finally:
            if _tid and task.get("status") != "done":
                _tr.finish(_tid, "error", message=task.get("message", "交付失败"))
            run_id = task.get("run_id")
            if run_id:
                self.db.finish_deliver_run(run_id, task.get("status", "error"),
                    task.get("message", ""), finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def shutdown(self, wait=False):
        """优雅停机：终止所有在跑的 robocopy 子进程"""
        pids = []
        with self._lock:
            for name, task in list(self._deliver_tasks.items()):
                if task.get("status") == "running" and task.get("proc_pid"):
                    pids.append((name, task["proc_pid"]))
        for name, pid in pids:
            try:
                # Windows: taskkill /F /T /PID 终止整个进程树
                _sp.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                        capture_output=True, timeout=5)
                logger.warning("已终止交付子进程 PID=%s (%s)", pid, name)
            except Exception as e:
                logger.warning("终止 PID=%s 失败: %s", pid, e)
        # 把所有 running 任务标为 aborted
        with self._lock:
            for name, task in self._deliver_tasks.items():
                if task.get("status") == "running":
                    task["status"] = "aborted"
                    task["message"] = "服务关闭时中止"
        logger.info("SyncEngine.shutdown() 完成，清理了 %d 个交付进程", len(pids))

    def get_deliver_status(self, project_name):
        """查询交付任务状态（纯内存读取，不做文件系统操作）"""
        with self._lock:
            task = self._deliver_tasks.get(project_name)
            if not task:
                return {"status": "idle"}
            resp = {k: v for k, v in task.items() if k not in ("src",)}
            resp.setdefault("partial", False)
        return resp

    def set_episodes(self, project_name, total, current):
        """设置项目集数（总集数和当前已输出集数）。
        当 current >= total 且 total > 0 时，返回通知标志。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在", False
        try:
            total = int(total) if total else 0
            current = int(current) if current else 0
        except (ValueError, TypeError):
            return False, "集数必须为整数", False
        if total < 0 or current < 0:
            return False, "集数不能为负数", False
        if current > total and total > 0:
            current = total  # 不超过总集数

        self.db.update_project_status(
            project_name, total_episodes=total, current_episodes=current)
        logger.info("集数设置: %s 总%d集 当前%d集", project_name, total, current)

        if episode_number.scope_limit(proj):
            status = self.get_episode_status(project_name, force=True)
            completed = bool(status.get("ok") and status["total"] and not status["missing"]
                             and not status["pending_count"])
        else:
            completed = total > 0 and current >= total
        return True, "集数已更新", completed

    def auto_count_episodes(self, project_name):
        """自动统计01上映单集版目录中的成片文件数量作为当前集数"""
        proj = self.db.get_project(project_name)
        if not proj:
            return 0
        if episode_number.scope_limit(proj):
            return self.get_episode_status(project_name, force=True).get("current_count", 0)
        group_path = proj.get("group_path", "")
        if not group_path:
            return 0
        output_dirs = self._find_output_dirs(group_path, project_name)
        if not output_dirs:
            return 0
        count = 0
        video_exts = {'.mp4', '.mkv', '.avi', '.mov', '.webm', '.flv', '.wmv', '.m4v'}
        for od in output_dirs:
            try:
                for name in os.listdir(od):
                    full = os.path.join(od, name)
                    if os.path.isfile(full):
                        ext = os.path.splitext(name)[1].lower()
                        if ext in video_exts:
                            count += 1
            except OSError:
                continue
        return count

    def _extract_episode_number(self, filename):
        """从单个文件名里提取集号，失败返回 None。
        集号识别规则单源在 episode_number.extract_episode_number。"""
        return episode_number.extract_episode_number(filename)

    def _editor_for_filename(self, filename, editor_map):
        """根据文件名提取集号，并从 {集号:剪辑师} 映射中返回该集剪辑师。
        集号匹配失败或无映射时返回 ''。editor_map 为空时跳过。"""
        return episode_number.editor_for_filename(filename, editor_map)

    def _episode_files(self, project_name, proj, which="group", min_age=15):
        """一次目录枚举区分已稳定与正在写入的成片，避免进度与缺集来自两次扫描。"""
        root = (proj.get("production_path") if which == "dest"
                else self._group_read_path(project_name, proj))
        dirs = self._find_output_dirs(root, project_name) if root else []
        if root and not dirs and not os.path.isdir(root):
            raise OSError("项目目录不可用")
        cutoff = time.time() - min_age
        settled, writing = [], []
        for folder in dirs:
            with os.scandir(folder) as entries:
                for entry in entries:
                    name = entry.name
                    if (name.startswith((".", "~")) or os.path.splitext(name)[1].lower() not in _VIDEO_EXT
                            or not entry.is_file(follow_symlinks=False)):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    target = settled if info.st_size > 0 and info.st_mtime <= cutoff else writing
                    target.append(name)
        return bool(dirs), settled, writing

    def _collect_video_filenames(self, project_name, which="group", settled_only=False, min_age=15):
        """兼容只需要文件名的调用。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return []
        try:
            _, settled, writing = self._episode_files(project_name, proj, which, min_age)
        except OSError:
            return []
        return settled if settled_only else settled + writing

    def cached_episode_status(self, project_name, proj):
        """立即返回范围相符的有效快照。这里不访问 NAS。"""
        item = (getattr(self, "_episode_status_cache", None) or {}).get(project_name)
        if not item:
            return None
        ts, result = item
        limit = episode_number.scope_limit(proj)
        ttl = getattr(self, "_episode_status_ttl", 600.0)
        if result.get("pending_count"):
            ttl = min(ttl, 30)
        elif limit or proj.get("custom_status") == "剪辑中" or not result.get("output_found", True):
            ttl = min(ttl, 60)
        if (time.time()-ts < ttl and result.get("scope_limit", 0) == limit
                and result.get("source_total", episode_number.required_total(proj)) == int(proj.get("total_episodes") or 0)):
            return result
        return None

    def get_episode_status(self, project_name, force=False):
        """返回项目剪辑进度详情，供前端渲染：
        {
            ok, project_name,
            total: int (应剪集数),
            current_count: int (已完成集号去重，排除片头和无法识别的文件),
            present: [1, 2, 3, ...],          # 从文件名识别的集号
            missing: [4, 27, ...],             # 缺失集号
            unnamed: [文件名...],               # 文件名里没识别出集号的
            editor_plan: {"1": "张三", ...},
            editor_missing: [
                {"episode": 4, "editor": null},
                {"episode": 27, "editor": "王五"},
            ]
        }
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return {"ok": False, "message": "项目不存在"}
        limit = episode_number.scope_limit(proj)
        total = episode_number.required_total(proj)
        if not force:
            cached = self.cached_episode_status(project_name, proj)
            if cached is not None:
                return cached

        # 手动刷新（force）：同时清掉目录缓存，让新出现的成片目录也能被重新发现
        if force:
            try:
                _dc = getattr(self, "_output_dir_cache", None)
                if isinstance(_dc, dict):
                    for _k in list(_dc.keys()):
                        if str(_k).endswith("|" + project_name):
                            _dc.pop(_k, None)
                _tsm = getattr(self, "_output_dir_check_ts", None)
                if isinstance(_tsm, dict):
                    for _k in list(_tsm.keys()):
                        if str(_k).endswith("|" + project_name):
                            _tsm.pop(_k, None)
            except Exception:
                pass

        editor_plan = self.db.get_episode_plan(project_name)
        if limit:
            editor_plan = {ep: owner for ep, owner in editor_plan.items()
                           if str(ep).isdecimal() and 1 <= int(ep) <= limit}

        try:
            found, video_names, writing = self._episode_files(project_name, proj)
            if not found and proj.get("production_path"):
                # 仅组内尚无成片目录时查制作部，组盘读失败或正在写入时不得跨目录补数。
                found, video_names, writing = self._episode_files(project_name, proj, "dest")
        except OSError:
            return {"ok": False, "message": "无法完整读取成片目录，请检查组盘和目录权限后重试"}
        pending_count = (sum(1 for name in writing if 0 < (self._extract_episode_number(name) or 0) <= limit)
                         if limit else len(writing))

        present_set = set()
        unnamed = []
        for name in video_names:
            n = self._extract_episode_number(name)
            if n is not None and n > 0:
                if not limit or n <= limit:
                    present_set.add(n)
            else:
                unnamed.append(name)

        present = sorted(present_set)

        # 进度查询可按磁盘上实际集号估算范围，不能因此覆盖人工填写的总集数。
        current_count = len(present_set)
        if not limit and present:
            total = max(total, present[-1])

        missing = []
        if total > 0:
            missing = [i for i in range(1, total + 1) if i not in present_set]

        editor_missing = [
            {"episode": ep, "editor": editor_plan.get(str(ep)) or editor_plan.get(ep) or None}
            for ep in missing
        ]

        result = {
            "ok": True,
            "project_name": project_name,
            "total": total,
            "scope_limit": limit,
            "source_total": int(proj.get("total_episodes") or 0),
            "current_count": current_count,
            "pending_count": pending_count,
            "output_found": found,
            "present": present,
            "missing": missing,
            "unnamed": unnamed,
            "editor_plan": editor_plan,
            "editor_missing": editor_missing,
        }
        # 写入短时缓存（与 _delivery_stats_cache 同款淘汰策略，限制 500 条防无界增长）
        try:
            if not hasattr(self, "_episode_status_cache") or self._episode_status_cache is None:
                self._episode_status_cache = {}
            _cached = self._episode_status_cache
            if len(_cached) >= 500:
                _sorted = sorted(_cached.items(), key=lambda kv: kv[1][0])
                for _k, _v in _sorted[:len(_sorted) // 2]:
                    _cached.pop(_k, None)
            _cached[project_name] = (time.time(), result)
        except Exception:
            pass
        return result

    def _revision_directories(self, project_name, path_key):
        base = (self.db.get_project(project_name) or {}).get(path_key)
        return self._find_output_dirs(base, project_name) if base else []

    @staticmethod
    def _scan_revision_folders(directories, *, strict=False):
        """两端共享命名和排序规则。保留原名，按成片目录优先级去重。"""
        by_name = {}
        for directory in directories:
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        name = entry.name
                        match = _REVISION_FOLDER.fullmatch(name)
                        if not match or name in by_name or not entry.is_dir(follow_symlinks=False):
                            continue
                        date = match["date"]
                        rank = (date, _revision_round(match["round"] or match["legacy"]), name.endswith("修改"), name)
                        by_name[name] = (rank, {"name": name, "path": entry.path, "date": date})
            except OSError:
                if strict:
                    raise
                continue
        return [folder for _, folder in sorted(by_name.values(), reverse=True)]

    def list_all_revision_folders(self, project_name):
        return self._scan_revision_folders(self._revision_directories(project_name, "group_path"))

    def list_all_revision_folders_on_destination(self, project_name):
        return self._scan_revision_folders(self._revision_directories(project_name, "production_path"))

    def create_today_revision_folder(self, project_name):
        """主动新建和新一轮送审退回使用。重复设置同一状态不会续建。"""
        roots = self._revision_directories(project_name, "group_path")
        if not roots:
            raise ValueError("找不到组内成片目录，请先检查项目路径")
        # 轮次以点击时实际可见的目录为准。并发占用同名时重新读取，禁止覆盖、嵌套或补建父目录。
        for _ in range(8):
            folders = self._scan_revision_folders(roots, strict=True)
            name = next_revision_folder_name(folders)
            path = os.path.join(roots[0], name)
            target = path
            try:
                try:
                    os.mkdir(target)
                except PermissionError:
                    target = self._to_unc(path)
                    if target == path:
                        raise
                    os.mkdir(target)
            except FileExistsError:
                if not os.path.isdir(target):
                    raise ValueError("同名文件已存在，未创建目录：" + name)
                continue
            if not os.path.isdir(target):
                raise OSError("未能确认新目录，请刷新后检查：" + name)
            return path
        raise OSError("目录正在被其他人更新，请刷新后重试")

    def find_revision_folder(self, project_name):
        """同日优先选轮次较高的修改目录。"""
        folders = self.list_all_revision_folders(project_name)
        if not folders:
            return None, None
        return folders[0]["path"], folders[0]["name"]

    def _resolve_deliver_dst(self, project_name, mode="editing", subpath="", folder=""):
        """解析"往制作部交付"的目标目录（制作部侧），供回传完成弹窗的"打开/复制路径"使用。

        优先级（由精确到宽泛）：
          1. 内存 _deliver_tasks["dst"]（本次真实回传目标，最精确，回传成功后已写入）
          2. 指定 mode + folder（具体修改文件夹 / 000交付 子文件夹）→ 精确指向制作部目标
          3. 回退到制作部上映单集版根目录 / 制作部000交付
        返回绝对路径；解析不到返回 None。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return None
        prod_path = proj.get("production_path", "") or ""

        # 1. 内存任务真实目标（本次回传已写入，最精确）
        #    delivery 整目录回传（deliver_to_production）时，该目录是真实回传目标；
        #    即便因 NAS 同步延迟暂时 isdir 为 False，也应优先返回它（回传刚完成），
        #    避免回退到上映单集版根目录导致"打开/复制路径"指向错误位置。
        with self._lock:
            t = self._deliver_tasks.get(project_name, {})
            mem_dst = t.get("dst") or None
        if mem_dst:
            if mode == "delivery":
                return mem_dst
            if os.path.isdir(mem_dst):
                return mem_dst

        # 2. 精确解析
        folder = (folder or "").strip("\\/")
        mode = mode or "editing"
        if mode == "revising":
            # 解析目标修改文件夹名：
            #   - 优先用 folder（勾选文件夹回传时传入修改文件夹名）
            #   - 若 folder 为空则用 subpath（在修改文件夹内回传文件时，subpath 即修改文件夹名）
            rev_name = folder or subpath.replace("/", "\\").strip("\\")
            # 制作部上映单集版 / 修改文件夹名
            if rev_name:
                prod_dirs = self._find_output_dirs(prod_path, project_name) if prod_path else []
                if prod_dirs:
                    cand = os.path.join(prod_dirs[0], rev_name)
                    if os.path.isdir(cand):
                        return cand
                # 修改文件夹名未命中：查制作部已有的修改文件夹（按名称）
                for f in self.list_all_revision_folders_on_destination(project_name):
                    if f["name"] == rev_name:
                        return f["path"]
        elif mode == "delivery":
            delivery_name = self.get_delivery_folder_name(project_name)
            base = os.path.join(prod_path, delivery_name) if prod_path else ""
            if folder:
                cand = os.path.normpath(os.path.join(base, folder)) if base else ""
                if cand and cand.startswith(os.path.normpath(base)) and os.path.isdir(cand):
                    return cand
            if base and os.path.isdir(base):
                return base

        # 3. 回退
        if prod_path:
            dirs = self._find_output_dirs(prod_path, project_name)
            if dirs:
                return dirs[0]
        dst, _ = self.get_dest_dir(project_name)
        return dst

    def get_delivery_stats(self, project_name):
        """返回项目 000交付 子文件夹的统计信息，用于卡片首页渲染。
        Returns:
            {
                "found": bool,                # 000交付 目录是否存在
                "total_episodes": int,        # 项目总集数（来自 DB）
                "items": [
                    {"key": "成片", "label": "成片", "type": "episode", "current": 60, "total": 60},
                    {"key": "有音乐", "label": "有音乐无字幕版本", "type": "episode", "current": 60, "total": 60},
                    {"key": "无音乐", "label": "无音乐无bgm版本", "type": "episode", "current": 60, "total": 60},
                    {"key": "字幕", "label": "字幕文件", "type": "episode", "exclude": ["无字幕"], "current": 60, "total": 60},
                    {"key": "截图", "label": "工程截图", "type": "screenshot", "current": 5, "total": 5},
                ],
                "overall_pct": int,            # 综合完成百分比
            }
        """
        proj = self.db.get_project(project_name)
        limit = episode_number.scope_limit(proj)
        total_episodes = episode_number.required_total(proj)
        # 短时缓存：交付文件数量短时间内不变，命中 20 秒内缓存则跳过全目录扫描
        # （解决 /api/projects 对"待交付/已完成"项目逐个 get_delivery_stats 的 N+1 性能瓶颈）
        try:
            _cached = getattr(self, "_delivery_stats_cache", None)
            if _cached is not None and project_name in _cached:
                _ts, _res = _cached[project_name]
                ttl = getattr(self, "_delivery_stats_ttl", 20.0)
                if (time.time() - _ts < ttl and _res.get("scope_limit", 0) == limit
                        and _res.get("total_episodes") == total_episodes):
                    return _res
        except Exception:
            pass

        group_path = ""
        if proj:
            group_path = self._group_read_path(project_name, proj)

        if not group_path:
            return {"found": False, "total_episodes": 0, "items": [], "overall_pct": 0}

        folder_name = self.get_delivery_folder_name(project_name)
        base = os.path.join(group_path, folder_name)

        versions = self.db.get_delivery_versions(proj, folder_name)
        if versions:
            dc = self._delivery_completeness_check(base, total_episodes, limit=limit, versions=versions)
            items = []
            found_folders = dc["base_exists"]
            for row in dc["folders"]:
                label = row["name"]
                kind = _version_media(label)
                key = "截图" if row["is_screenshot"] else ("字幕" if kind == "subtitle" else label)
                items.append({"key": key, "label": label,
                              "type": "screenshot" if row["is_screenshot"] else "episode",
                              "current": row["actual"], "total": row["expected"]})
        else:
            items = [
                {"key": "成片", "label": "成片", "type": "episode", "current": 0, "total": total_episodes},
                {"key": "有音乐", "label": "有音乐无字幕版本", "type": "episode", "current": 0, "total": total_episodes},
                {"key": "无音乐", "label": "无音乐无bgm版本", "type": "episode", "current": 0, "total": total_episodes},
                {"key": "字幕", "label": "字幕文件", "type": "episode", "exclude": ["无字幕"], "current": 0, "total": total_episodes},
                {"key": "截图", "label": "工程截图", "type": "screenshot", "current": 0, "total": 5},
            ]

            found_folders = set()
            if os.path.isdir(base):
                try:
                    names = os.listdir(base)
                    empty_aliases = empty_subtitle_aliases(base, names)
                    for name in names:
                        if name in empty_aliases:
                            continue
                        full = os.path.join(base, name)
                        if not os.path.isdir(full):
                            continue
                        low = name.lower()
                        matched_idx = -1
                        for idx, it in enumerate(items):
                            if it.get("exclude"):
                                skip = False
                                for ex in it["exclude"]:
                                    if ex.lower() in low:
                                        skip = True
                                        break
                                if skip:
                                    continue
                            matches = it["key"].lower() in low
                            if it["key"] == "字幕":
                                matches = _version_media(name) == "subtitle"
                            if matches:
                                matched_idx = idx
                                break
                        if matched_idx >= 0:
                            found_folders.add(name)
                            item = items[matched_idx]
                            kind = "subtitle" if item["key"] == "字幕" else ("video" if limit else None)
                            if item["type"] == "screenshot":
                                kind = None
                            item["current"] = _delivery_counts(full, kind, total_episodes, limit)[0]
                except OSError:
                    pass

        # 综合完成率（只算项目已设置了 total_episodes 的 episode 项 + 截图）
        checked_items = [it for it in items if it["type"] == "screenshot" or it["total"] > 0]
        total_cur = sum(min(it["current"], it["total"]) if limit or versions else it["current"] for it in checked_items)
        total_max = sum(it["total"] for it in checked_items)
        overall_pct = round(total_cur / total_max * 100) if total_max > 0 else 0
        if (limit and total_cur < total_max) or (versions and not dc["all_ok"]):
            overall_pct = min(99, overall_pct)

        result = {
            "found": bool(found_folders),
            "total_episodes": total_episodes,
            "scope_limit": limit,
            "items": items,
            "overall_pct": overall_pct,
        }
        # 写入短时缓存（限制条目数，防止无界增长）
        try:
            _cached = getattr(self, "_delivery_stats_cache", None)
            if _cached is not None:
                if len(_cached) >= 500:
                    # 简单淘汰：清掉最旧的一半
                    _sorted = sorted(_cached.items(), key=lambda kv: kv[1][0])
                    for _k, _v in _sorted[:len(_sorted) // 2]:
                        _cached.pop(_k, None)
                _cached[project_name] = (time.time(), result)
                self._delivery_stats_dirty = True
        except Exception:
            pass
        return result

    def deliver_revision_file(self, project_name, file_name, rev_folder_name=None):
        """将修改文件夹中的单个文件回传到制作部NAS的对应修改文件夹中。
        目标：制作部NAS/项目/01上映单集版/MMDD修改/
        rev_folder_name: 指定修改文件夹名（如 "0810修改"），为 None 时使用最新的。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        if rev_folder_name:
            folders = self.list_all_revision_folders(project_name)
            rev_path = None
            rev_name = rev_folder_name
            for f in folders:
                if f["name"] == rev_folder_name:
                    rev_path = f["path"]
                    break
            if not rev_path:
                return False, "未找到修改文件夹: " + rev_folder_name
        else:
            rev_path, rev_name = self.find_revision_folder(project_name)
            if not rev_path:
                return False, "未找到修改文件夹"

        if not self._delivery_leaf(file_name):
            return False, "修改文件名无效"
        limit = episode_number.scope_limit(proj)
        if not _included(file_name, limit):
            return False, "未识别集号或超出前 %d 集剪辑范围，未回传" % limit
        src = os.path.join(rev_path, file_name)
        if not os.path.isfile(src):
            for name in os.listdir(rev_path):
                if name == file_name and os.path.isfile(os.path.join(rev_path, name)):
                    src = os.path.join(rev_path, name)
                    break
            else:
                return False, "文件不存在于修改文件夹: " + file_name

        prod_path = proj.get("production_path", "")
        if not prod_path:
            return False, "该项目无制作部路径"

        dst_base, dst_err = self.get_dest_output_dir(project_name)
        if not dst_base:
            return False, "制作部目标目录不可用: %s" % (dst_err or "")

        dst_dir = os.path.join(dst_base, rev_name)
        dst = os.path.join(dst_dir, file_name)

        try:
            file_size = os.path.getsize(src)

            self._copy_selected(src, dst_dir)

            self.db.add_delivery_log(
                project_name, file_name, src, dst, file_size,
                "success", "修改回传成功 -> " + rev_name)
            _, detail = self._record_selected(project_name, limit, "修改回传成功: " + dst)
            return True, detail
        except Exception as e:
            self.db.add_delivery_log(
                project_name, file_name, src, dst, 0,
                "error", str(e))
            return False, str(e)

    def deliver_revision_batch(self, project_name, file_names, rev_folder_name=None, job=None):
        """批量回传修改文件，逐项校验"""
        proj = self.db.get_project(project_name)
        if not proj:
            return [{"name": n, "ok": False, "message": "项目不存在", "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        # 找源修改文件夹
        if rev_folder_name:
            folders = self.list_all_revision_folders(project_name)
            rev_path, rev_name = None, rev_folder_name
            for f in folders:
                if f["name"] == rev_folder_name:
                    rev_path = f["path"]
                    break
            if not rev_path:
                return [{"name": n, "ok": False, "message": "未找到修改文件夹: " + rev_folder_name, "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]
        else:
            rev_path, rev_name = self.find_revision_folder(project_name)
            if not rev_path:
                return [{"name": n, "ok": False, "message": "未找到修改文件夹", "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        # 找目标目录: 制作部/项目/成片目录/MMDD修改/（跟随项目自定义成片目录名）
        dst_base, dst_err = self.get_dest_output_dir(project_name)
        if not dst_base:
            return [{"name": n, "ok": False, "message": "制作部目标目录不可用: %s" % (dst_err or ""), "index": i + 1, "total": len(file_names)} for i, n in enumerate(file_names)]

        dst_dir = os.path.join(dst_base, rev_name)

        return self._run_selected(project_name, [
            (n, os.path.join(rev_path, n) if self._delivery_leaf(n) else None, dst_dir)
            for n in file_names], job=job)

    def deliver_revision_folder(self, project_name, rev_folder_name):
        """把整个修改文件夹回传到制作部对应目录。

        流程改成：登记任务 → 后台线程真复制（带逐文件进度）→ 落地后收尾。
        原因：Shell 复制是异步投递，原实现在「发起」后立刻当成功收尾，
        回传在 0.1 秒内结束，浮窗完全看不到，完成时间也是假的。
        """
        proj = self.db.get_project(project_name)
        if not proj:
            return False, "项目不存在"

        folders = self.list_all_revision_folders(project_name)
        rev_path = None
        for f in folders:
            if f["name"] == rev_folder_name:
                rev_path = f["path"]
                break
        if not rev_path or not os.path.isdir(rev_path):
            return False, "未找到修改文件夹: " + rev_folder_name

        prod_path = proj.get("production_path", "")
        if not prod_path:
            return False, "该项目无制作部路径"

        dst_base, dst_err = self.get_dest_output_dir(project_name)
        if not dst_base:
            return False, "制作部目标目录不可用: %s" % (dst_err or "")

        dst_dir = os.path.join(dst_base, rev_folder_name)

        if self._deliver_task_active(project_name)[0]:
            return False, "已有回传任务在进行中"
        threading.Thread(target=self._run_selected,
                         args=(project_name, [(rev_folder_name, rev_path, dst_dir)], True),
                         daemon=True).start()
        return True, "修改文件夹回传已启动"

    def deliver_revision_folders_batch(self, project_name, folder_names, job=None):
        """批量回传多个修改文件夹。"""
        proj = self.db.get_project(project_name)
        if not proj:
            return [{"name": n, "ok": False, "message": "项目不存在", "index": i + 1, "total": len(folder_names)} for i, n in enumerate(folder_names)]

        dst_base, dst_err = self.get_dest_output_dir(project_name)
        if not dst_base:
            return [{"name": n, "ok": False, "message": "制作部目标目录不可用: %s" % (dst_err or ""), "index": i + 1, "total": len(folder_names)} for i, n in enumerate(folder_names)]

        # 与单文件回传使用同一成片根目录，不能因其他版本有同名修改目录而改道。
        folders = {f["name"]: f["path"] for f in self.list_all_revision_folders(project_name)}
        return self._run_selected(project_name, [
            (n, folders.get(n), os.path.join(dst_base, n)) if self._delivery_leaf(n) else (n, None, dst_base)
            for n in folder_names], folders=True, job=job)
