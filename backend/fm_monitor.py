"""手动读取本轮批注，独立轮询当前修改文件夹，迟到结果不跨项目轮次。"""
import logging
import re
import threading
import time
from uuid import uuid4

import task_registry
from fm_files import check_files
from fm_reader import read_share
from fm_review import snapshot

log = logging.getLogger("fm-review")


class ReviewMonitor:
    def __init__(self, rounds):
        self.rounds = rounds
        self.engine = rounds.engine
        self.reader = read_share
        self._gate = threading.Lock()
        self._job = None
        self._checks = set()
        self._disk = {}
        self._watcher = None

    def info(self, project, row):
        name = project["name"]
        job = self._job or {}
        busy = job.get("name") == name and job.get("token") == row["token"]
        disk = self._disk.get(name, {})
        if disk.get("stamp") != self._stamp(row, project):
            disk = {}
        return {
            "busy": busy, "progress": job.get("progress") if busy else "",
            "error": "" if busy else row.get("error", ""),
            "read_at": row.get("read_at", 0),
            "checked_at": disk.get("time", 0), "folder_error": disk.get("error", ""),
        }, disk.get("files", {})

    @staticmethod
    def _stamp(row, project):
        return row["token"], row.get("read_id"), project.get("group_path")

    def cancel_if_changed(self, name, token=None):
        job = self._job
        if job and job["name"] == name and job["token"] != token:
            job["stop"].set()

    def refresh(self, name, token):
        with self.rounds.lock(name):
            _, row = self.rounds._require(name, token, revising=True)
            if not row["link"]:
                raise ValueError("请先补填本轮审阅链接")
            if not self._gate.acquire(blocking=False):
                raise ValueError("正在读取分秒帧批注，请等本次核对完成")
            try:
                # 重启时中断的刷新不得沿用旧结果发出收齐提醒。
                row = dict(row, read_id=uuid4().hex, error="上次读取中断，请刷新批注")
                self.rounds._save(name, row)
                self._job = {"name": name, "token": token, "stop": threading.Event(),
                             "progress": "正在打开审阅链接"}
                thread = threading.Thread(target=self._read, args=(row, self._job),
                                          name="fm-read", daemon=True)
                thread.start()
                return thread
            except Exception:
                self._job = None
                self._gate.release()
                raise

    def _read(self, row, job):
        name, token = job["name"], job["token"]
        tid = task_registry.start("fm_review", name, message=job["progress"])
        final, note = "interrupted", "已切换审核轮次"

        def progress(text):
            job["progress"] = text
            counts = re.search(r"(\d+)\s*/\s*(\d+)", text)
            # 目录进度不是批注进度，避免显示 100% 后倒退。
            if counts and "核对批注" in text:
                task_registry.update(tid, current=int(counts[1]), total=int(counts[2]), message=text)
            else:
                task_registry.update(tid, message=text)

        try:
            try:
                files = self.reader(row["link"], progress=progress, cancelled=job["stop"].is_set)
                snap = snapshot(files)
                changes = {"snapshot": snap, "read_at": int(time.time()), "error": ""}
            except InterruptedError:
                return
            except ValueError as exc:
                changes = {"error": str(exc)}
            except Exception as exc:
                log.warning("批注读取器异常：%s", type(exc).__name__)
                changes = {"error": "批注读取中断，请检查 WebView2 和网络后重试"}
            with self.rounds.lock(name):
                if job["stop"].is_set():
                    return
                _, current = self.rounds._require(name, token, revising=True)
                if current.get("read_id") != row["read_id"]:
                    return
                row = dict(current, **changes)
                self.rounds._save(name, row)
            if changes["error"]:
                final, note = "error", changes["error"]
            else:
                final, note = "done", "已核对本轮批注"
                if row["folder"] and snap["pending"]:
                    progress("正在核对本轮修改文件夹")
                    self.check(name, token, read_job=job)
        except ValueError:
            pass  # 状态、链接或目录已变，丢弃旧结果
        except Exception as exc:
            final, note = "error", "批注结果未能保存"
            log.warning("%s：%s", note, type(exc).__name__)
        finally:
            self._job = None
            self._gate.release()
            task_registry.finish(tid, status=final, message=note)
            self._signal(name)

    def _signal(self, name, ready=False):
        # 公开 SSE 仅负责定向失效。链接、批注、路径和令牌仅走鉴权接口。
        self.engine._sse_publish({"type": "fm_review", "project": name, "ready": ready})

    def check(self, name, token, *, automatic=False, read_job=None):
        with self.rounds.lock(name):
            project, row = self.rounds._require(name, token, revising=True)
            if read_job is None and self.info(project, row)[0]["busy"]:
                return self.rounds.describe(project, row)
            snap = row.get("snapshot")
            if not snap or row.get("error"):
                raise ValueError("请先刷新本轮批注")
            if not row["folder"]:
                raise ValueError("请先选择本轮修改文件夹")
            stamp = self._stamp(row, project)
            if stamp in self._checks or (automatic and not row["auto"]):
                return self.rounds.describe(project, row)
            self._checks.add(stamp)
        try:
            seconds = self.engine.config.get("watcher", {}).get("stable_seconds", 30)
            try:
                files = check_files(row["folder"], project["group_path"], snap["pending"],
                                    max(5, int(seconds or 30)))
                error = ""
            except (OSError, ValueError):
                files, error = {}, "本轮文件夹不可用，请检查组盘连接或重新选择目录"
            with self.rounds.lock(name):
                project, current = self.rounds._require(name, token, revising=True)
                if stamp != self._stamp(current, project) or (automatic and not current["auto"]):
                    return self.rounds.describe(project, current)
                old = self._disk.get(name, {})
                self._disk[name] = {"stamp": stamp, "time": int(time.time()), "error": error, "files": files}
                # 磁盘结果与忙状态同时切换，轮询客户端才不会在文件核对前退出。
                if read_job is not None and self._job is read_job:
                    self._job = None
                data = self.rounds.describe(project, current)
                ready = data["result"]["ready"] and current.get("notified") != snap["pending"]
                if ready:
                    self.rounds._save(name, dict(current, notified=snap["pending"]))
                    self._notify(name, current, data["result"]["total"])
            if ready or old.get("files") != files or old.get("error") != error:
                self._signal(name, ready)
            return data
        finally:
            with self.rounds.lock(name):
                self._checks.discard(stamp)

    def _notify(self, name, row, count):
        self.engine._record_notify_event({
            "type": "done", "kind": "fm_review", "project": name, "round": row["number"],
            "title": "修改成片已全部收齐", "status": "done", "path": row["folder"],
            "detail": f"第 {row['number']} 轮 · {count}/{count} 集，可以上传分秒帧",
        })

    def poll(self):
        """只查活跃项目。未绑定或未手动读取时不访问组盘，永不轮询分享网站。"""
        candidates = {name: r["token"] for name, r in self.rounds._records.items()
                      if r["status"] == "修改中" and r.get("auto") and r.get("folder")
                      and not r.get("error") and (r.get("snapshot") or {}).get("pending")}
        if not candidates:
            return
        with self.engine.db.get_conn() as conn:
            names = [r[0] for r in conn.execute("SELECT name FROM projects WHERE custom_status='修改中'")]
        for name in names:
            if name in candidates:
                try:
                    self.check(name, candidates[name], automatic=True)
                except ValueError:
                    pass
                except Exception as exc:
                    log.warning("本轮检查失败：%s", type(exc).__name__)

    def start(self):
        def watch():
            while True:
                time.sleep(30)
                try:
                    self.poll()
                except Exception as exc:
                    log.warning("修改目录监控异常：%s", type(exc).__name__)

        with self.rounds._guard:
            if not self._watcher or not self._watcher.is_alive():
                self._watcher = threading.Thread(target=watch, name="fm-folders", daemon=True)
                self._watcher.start()
