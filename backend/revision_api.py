# -*- coding: utf-8 -*-
"""修改追踪：并入视频工作台的「修改」大项。

设计要点
--------
1. 数据落在主库 workbench.db 的 revisions 表，和项目/集数/剪辑师同库，能直接 join。
2. 状态机：open(待改) → submitted(已提交) → verified(已验收)
            随时可 rework(打回)，rework 后回 open。
3. 「无修改」不是一种状态，是没有这条记录。所以红绿口径是：
      该剪辑师被分配的集里，有 open/rework = 红；有 submitted = 橙；否则绿。
4. 剪辑师侧走独立页（/me），通过内网网址访问，不暴露主界面。
"""
import os
import sqlite3
from datetime import datetime

OPEN_STATES = ("open", "rework")
STATUS_LABEL = {
    "open": "待改",
    "rework": "待改",
    "submitted": "已修改",
    "verified": "已修改",
}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_table(db_path):
    """建表（幂等）。"""
    con = sqlite3.connect(db_path, timeout=10)
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project TEXT NOT NULL,
                episode INTEGER,
                editor TEXT,
                issue TEXT,
                link TEXT,
                status TEXT NOT NULL DEFAULT 'open',
                note TEXT,
                created_at TEXT,
                submitted_at TEXT,
                verified_at TEXT,
                rework_count INTEGER DEFAULT 0,
                deadline TEXT
            )
        """)
        con.execute("CREATE INDEX IF NOT EXISTS idx_rev_project ON revisions(project)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_rev_editor ON revisions(editor)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_rev_status ON revisions(status)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS revision_links (
                project TEXT PRIMARY KEY,
                url TEXT,
                updated_at TEXT
            )
        """)
        con.commit()
    finally:
        con.close()


def _conn(db_path):
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _row(r):
    d = {k: r[k] for k in r.keys()}
    d["status_label"] = STATUS_LABEL.get(d.get("status"), d.get("status"))
    return d


def list_items(db_path, project=None, editor=None, status=None):
    con = _conn(db_path)
    try:
        q = "SELECT * FROM revisions WHERE 1=1"
        args = []
        if project:
            q += " AND project = ?"
            args.append(project)
        if editor:
            q += " AND editor = ?"
            args.append(editor)
        if status:
            if isinstance(status, (list, tuple)):
                q += " AND status IN (%s)" % ",".join("?" * len(status))
                args.extend(status)
            else:
                q += " AND status = ?"
                args.append(status)
        q += " ORDER BY project, episode, id"
        return [_row(r) for r in con.execute(q, args)]
    finally:
        con.close()


def create_item(db_path, project, episode=None, editor="", issue="", link="",
                deadline="", note=""):
    con = _conn(db_path)
    try:
        cur = con.execute(
            "INSERT INTO revisions (project, episode, editor, issue, link, status,"
            " note, created_at, deadline) VALUES (?,?,?,?,?,?,?,?,?)",
            (project, episode, editor or "", issue or "", link or "",
             "open", note or "", _now(), deadline or ""))
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def set_status(db_path, rid, status, note=None):
    con = _conn(db_path)
    try:
        row = con.execute("SELECT * FROM revisions WHERE id = ?", (rid,)).fetchone()
        if not row:
            return False, "记录不存在"
        fields = ["status = ?"]
        args = [status]
        if status == "submitted":
            fields.append("submitted_at = ?")
            args.append(_now())
        elif status == "verified":
            fields.append("verified_at = ?")
            args.append(_now())
        elif status == "rework":
            fields.append("rework_count = rework_count + 1")
        if note is not None:
            fields.append("note = ?")
            args.append(note)
        args.append(rid)
        con.execute("UPDATE revisions SET %s WHERE id = ?" % ", ".join(fields), args)
        con.commit()
        return True, "已更新"
    finally:
        con.close()


def delete_item(db_path, rid):
    con = _conn(db_path)
    try:
        con.execute("DELETE FROM revisions WHERE id = ?", (rid,))
        con.commit()
        return True
    finally:
        con.close()


def summary(db_path):
    """顶部四个数字。"""
    con = _conn(db_path)
    try:
        def _count(where, args=()):
            r = con.execute("SELECT COUNT(*) FROM revisions WHERE " + where, args).fetchone()
            return int(r[0] or 0)

        today = datetime.now().strftime("%Y-%m-%d")
        return {
            "open": _count("status IN ('open','rework')"),
            "submitted": _count("status = 'submitted'"),
            "verified_today": _count("status = 'verified' AND verified_at LIKE ?",
                                     (today + "%",)),
            "overdue": _count("status IN ('open','rework') AND deadline != '' "
                              "AND deadline < ?", (today,)),
        }
    finally:
        con.close()


def board(db_path, episode_plan_getter, project=None):
    """按人看板。

    episode_plan_getter(project) -> {集号(str): 剪辑师}
    红绿口径：被分配的集里，有 open/rework 就是红；有 submitted 是橙；否则绿。
    """
    tickets = list_items(db_path, project=project)
    plan = {}
    if project:
        try:
            plan = episode_plan_getter(project) or {}
        except Exception:
            plan = {}

    tmap = {}
    for t in tickets:
        tmap.setdefault((t.get("editor"), t.get("episode")), []).append(t)

    def ep_state(editor, ep):
        ts = tmap.get((editor, ep), [])
        if any(x["status"] in OPEN_STATES for x in ts):
            return "red"
        if any(x["status"] == "submitted" for x in ts):
            return "orange"
        if any(x["status"] == "verified" for x in ts):
            return "done"
        return "none"

    editors = []
    names = set()
    if plan:
        names |= {v for v in plan.values() if v}
    names |= {t.get("editor") for t in tickets if t.get("editor")}

    for name in sorted(names):
        assigned = []
        if plan:
            assigned = sorted(int(k) for k, v in plan.items()
                              if v == name and str(k).isdigit())
        red = orange = verified = 0
        for ep in assigned:
            s = ep_state(name, ep)
            if s == "red":
                red += 1
            elif s == "orange":
                orange += 1
            elif s == "done":
                verified += 1
        if not assigned:
            ts = [x for x in tickets if x.get("editor") == name]
            red = sum(1 for x in ts if x["status"] in OPEN_STATES)
            orange = sum(1 for x in ts if x["status"] == "submitted")
            verified = sum(1 for x in ts if x["status"] == "verified")
        editors.append({
            "name": name,
            "assigned": len(assigned) or (red + orange + verified),
            "red": red, "orange": orange, "verified": verified,
            "dot": "red" if red else ("orange" if orange else "green"),
            "items": [x for x in tickets if x.get("editor") == name],
        })
    return {"editors": editors, "tickets": tickets, "plan_size": len(plan)}

def get_link(db_path, project):
    con = _conn(db_path)
    try:
        r = con.execute("SELECT url FROM revision_links WHERE project = ?",
                        (project,)).fetchone()
        return (r["url"] if r else "") or ""
    except Exception:
        return ""
    finally:
        con.close()


def set_link(db_path, project, url):
    con = _conn(db_path)
    try:
        con.execute(
            "INSERT INTO revision_links (project, url, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(project) DO UPDATE SET url = excluded.url, "
            "updated_at = excluded.updated_at",
            (project, url or "", _now()))
        con.commit()
        return True
    except Exception:
        return False
    finally:
        con.close()


def all_links(db_path):
    con = _conn(db_path)
    try:
        return {r["project"]: (r["url"] or "")
                for r in con.execute("SELECT project, url FROM revision_links")}
    except Exception:
        return {}
    finally:
        con.close()
