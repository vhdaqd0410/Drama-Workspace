"""每轮送审的独立记录。原工作台的项目表、上传链接和分集均不写入这里。"""
import json
import logging
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

from fm_store import write_json
from fm_monitor import ReviewMonitor
from fm_review import extract_links, summarize

log = logging.getLogger("fm-review")
STALE = "项目状态或本轮链接已更新，请重新打开批注明细"
DAMAGED = "审核记录无法读取，已保留原文件，请从备份核对后重试"


def _validate_record(row):
    """损坏的记录禁止被下一次状态切换自动覆盖，也不能阻塞整个看板。"""
    def require(condition):
        if not condition:
            raise ValueError(DAMAGED)

    def positive(value):
        return type(value) is int and value > 0

    require(isinstance(row, dict) and positive(row["id"]))
    require(isinstance(row["token"], str) and row["token"] and isinstance(row["status"], str))
    require(type(row["auto"]) is bool and isinstance(row["history"], list))
    require(positive(row["number"]) and row["number"] == len(row["history"]) + 1)
    for index, item in enumerate([*row["history"], row], 1):
        require(isinstance(item, dict) and item["number"] == index)
        require(isinstance(item["folder"], str) and isinstance(item["link"], str))
        require(not item["link"] or extract_links(item["link"]) == [item["link"]])
    require(type(row.get("read_at", 0)) is int)
    require(isinstance(row.get("error", ""), str) and isinstance(row.get("read_id", ""), str))
    if "snapshot" in row:
        snap = row["snapshot"]
        require(isinstance(snap, dict) and positive(snap["videos"]))
        for key in ("pending", "done"):
            values = snap[key]
            require(isinstance(values, list) and all(positive(n) for n in values))
            require(sorted(set(values)) == values)
        require(isinstance(snap["uncertain"], list))
        for item in snap["uncertain"]:
            require(isinstance(item, dict) and isinstance(item["file"], str) and isinstance(item["reason"], str))


class ReviewRounds:
    def __init__(self, engine):
        self.engine = engine
        self.open_hook = None
        self.path = Path(engine.db.db_path).with_name("fm_reviews.json")
        self._guard = RLock()
        self._locks = {}
        self._records = {}
        self.monitor = ReviewMonitor(self)
        self.damaged = False
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            if doc["version"] != 1 or not isinstance(doc["projects"], dict):
                raise ValueError
            for row in doc["projects"].values():
                _validate_record(row)
            self._records = doc["projects"]
        except FileNotFoundError:
            pass
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            self.damaged = True
            log.warning(DAMAGED)

    def lock(self, name):
        # 只串行同一项目的短更新。批注读取和检查磁盘在锁外执行。
        with self._guard:
            return self._locks.setdefault(name, RLock())

    def _save(self, name, row):
        if self.damaged:
            raise ValueError(DAMAGED)
        with self._guard:
            records = dict(self._records)
            records[name] = row
            write_json(self.path, {"version": 1, "projects": records})
            self._records = records
            self.monitor.cancel_if_changed(name, row["token"])

    def eligible(self, project):
        if not project:
            return False
        excluded = (self.engine.config.get("fenmiaozhen") or {}).get("exclude_dept_keywords")
        if not isinstance(excluded, list) or not excluded:
            excluded = ["二部"]
        dept = project.get("department") or ""
        return not any(x and str(x) in dept for x in excluded)

    def reviewing(self, status):
        return status == "审核中" or self.engine._is_review_status(status)

    def active(self, project):
        if not self.eligible(project):
            return False
        if project["custom_status"] == "修改中":
            # 质检未通过也会回到“修改中”，它与制作部的审阅轮次无关。
            return not str(project.get("sync_progress") or "").startswith(("质检未通过，", "质检未通过,"))
        return self.reviewing(project["custom_status"])

    def _current(self, project):
        """兼容升级前就在审核/修改中的项目。查看时不写文件，也不猜最新修改目录。"""
        previous = self._records.get(project["name"])
        if previous and previous["id"] == project["id"]:
            if (previous["status"] == project["custom_status"]
                    and previous.get("since") == project.get("status_changed_at")):
                return previous
        return self._new(project, legacy=True)

    def _new(self, project, legacy=False):
        prev = self._records.get(project["name"])
        if prev and prev["id"] != project["id"]:
            prev = None
        history = [] if not prev else prev["history"] + [
            {k: prev.get(k) for k in ("number", "link", "folder")}]
        since = project.get("status_changed_at")
        state = project["custom_status"]
        token = f'old-{project["id"]}-{state}-{since}' if legacy else uuid4().hex
        return {"id": project["id"], "number": len(history) + 1, "token": token,
                "link": "", "folder": "", "status": state, "since": since, "history": history,
                "auto": True if not prev else prev.get("auto", True)}

    def _require(self, name, token, *, revising=False):
        if self.damaged:
            raise ValueError(DAMAGED)
        project = self.engine.db.get_project(name)
        if not self.active(project) or (revising and project["custom_status"] != "修改中"):
            raise ValueError(STALE)
        row = self._current(project)
        if row["token"] != token:
            raise ValueError(STALE)
        return project, row

    def entered(self, before, status):
        """状态已写入项目表。仅审核 → 修改取同一轮，其余送审始终留空等新链接。"""
        name = before["name"]
        self.monitor.cancel_if_changed(name)
        if not self.eligible(before):
            return None
        if status != "修改中" and not self.reviewing(status):
            return None
        after = self.engine.db.get_project(name)
        if not after or after["custom_status"] != status or before["id"] != after["id"]:
            return None
        if self.reviewing(status):
            self._save(name, self._new(after))
            return None
        if not self.reviewing(before["custom_status"]):
            return None  # 独立手动修改沿用原有日期目录
        row = dict(self._current(before), status=status, since=after.get("status_changed_at"),
                   token=uuid4().hex)
        # 原有创建目录功能独立于本地记录。任一端失败时保留另一端的成果，不重试建第二个目录。
        try:
            path = self.engine.create_today_revision_folder(name)
        except (OSError, ValueError):
            self._save(name, row)
            raise
        message = "已创建修改文件夹：" + os.path.basename(path)
        try:
            self._save(name, dict(row, folder=path))
        except (OSError, ValueError) as exc:
            log.warning("修改目录已创建但本轮记录未能保存：%s", type(exc).__name__)
            return message + "，审核记录保存失败，请检查本地存储后补填链接并选择此目录"
        return message

    def view(self, name):
        project = self.engine.db.get_project(name)
        if not self.active(project):
            return None
        if self.damaged:
            raise ValueError(DAMAGED)
        return self.describe(project, self._current(project))

    def describe(self, project, row):
        info = {key: row[key] for key in ("token", "number", "link", "status", "auto")}
        info["folder"] = os.path.basename(row["folder"])
        snap = row.get("snapshot")
        state, files = self.monitor.info(project, row)
        info.update(state)
        info["result"] = None
        if snap:
            data = summarize(project, snap, files.get("received", []))
            for key in ("writing", "duplicates", "extra", "unrecognized"):
                data[key] = files.get(key, [])
            if state["busy"] or state["error"] or state["folder_error"] or not state["checked_at"]:
                data["ready"] = False
            info["result"] = data
        return info

    def save_link(self, name, token, text):
        links = extract_links(text)
        if len(links) != 1:
            raise ValueError("请选择一条分秒帧审阅链接")
        with self.lock(name):
            project, row = self._require(name, token)
            if row["link"] != links[0]:
                row = dict(row, link=links[0], token=uuid4().hex)
                for key in ("snapshot", "read_at", "error", "notified"):
                    row.pop(key, None)
                self._save(name, row)
            return self.describe(project, row)

    def folders(self, name, token):
        _, row = self._require(name, token, revising=True)
        used = {os.path.normcase(old["folder"]) for old in row["history"]}
        return [item["name"] for item in self.engine.list_all_revision_folders(name)
                if os.path.normcase(item["path"]) not in used]

    def _find_folder(self, name, folder):
        for item in self.engine.list_all_revision_folders(name):
            if item["name"] == folder:
                return item["path"]
        raise ValueError("没有找到该项目的修改文件夹，请刷新目录")

    def preview_upload(self, name, folder):
        # 原有修改预览也可以选择一个历史目录上传，不改变本轮绑定。
        from fm_files import checked_folder
        project = self.engine.db.get_project(name) or {}
        path = checked_folder(self._find_folder(name, folder), project.get("group_path"))
        if not self.open_hook:
            raise ValueError("请在桌面工作台中打开分秒帧")
        return self.open_hook(name, path, True)

    def bind(self, name, token, folder):
        """只从服务端本项目的组内修改目录中选择；浏览器不得提供绝对路径。"""
        from fm_files import checked_folder
        project, _ = self._require(name, token, revising=True)
        path = checked_folder(self._find_folder(name, folder), project.get("group_path"))
        with self.lock(name):
            project, row = self._require(name, token, revising=True)
            if path != row["folder"]:
                if any(os.path.normcase(old["folder"]) == os.path.normcase(path) for old in row["history"]):
                    raise ValueError("这是之前轮次的文件夹，请选择本轮修改目录")
                row = dict(row, folder=path, token=uuid4().hex, notified=None)
                self._save(name, row)
            return self.describe(project, row)

    def set_auto(self, name, token, enabled):
        if type(enabled) is not bool:
            raise ValueError("请指定是否自动检查")
        with self.lock(name):
            project, row = self._require(name, token, revising=True)
            row = dict(row, auto=enabled)
            self._save(name, row)
            return self.describe(project, row)


    def cards(self):
        """全看板只查一条轻量 SQL。不收集审阅网址、文件路径或剪辑师名单。"""
        cards = {}
        with self.engine.db.get_conn() as conn:
            projects = conn.execute("""
                SELECT id,name,department,custom_status,sync_progress,status_changed_at,total_episodes,
                       leader_partial_episodes,group_path
                FROM projects WHERE custom_status IN ('修改中','审核中') OR custom_status GLOB '?审中'
            """).fetchall()
        for record in projects:
            project = dict(record)
            if not self.active(project):
                continue
            row = self.describe(project, self._current(project))
            result = row["result"] or {}
            cards[project["name"]] = {
                "number": row["number"], "linked": bool(row["link"]), "busy": row["busy"],
                "error": bool(self.damaged or row["error"] or row["folder_error"]),
                "checked": bool(row["checked_at"]), "scanned": bool(result), "bound": bool(row["folder"]),
                "ready": bool(result.get("ready")), "total": result.get("total", 0),
                "count": len(result.get("received", [])), "auto": row["auto"],
                "uncertain": bool(result.get("uncertain") or result.get("outside")),
            }
        return cards

    def open_folder(self, name, token, upload=False, previous_path=None):
        from fm_files import checked_folder
        project, row = self._require(name, token, revising=True)
        path = checked_folder(row["folder"], project["group_path"])
        if previous_path is not None and previous_path != path:
            raise ValueError(STALE)
        if not self.open_hook:
            raise ValueError("请在桌面工作台中打开修改文件夹")
        self._require(name, token, revising=True)
        return self.open_hook(name, path, upload)

    def create_folder(self, name, token):
        with self.lock(name):
            project, row = self._require(name, token, revising=True)
            if row["folder"]:
                raise ValueError("本轮已有目录，请从修改预览中另建后切换")
            path = self.engine.create_today_revision_folder(name)
            row = dict(row, folder=path, token=uuid4().hex)
            self._save(name, row)
            return self.describe(project, row)
