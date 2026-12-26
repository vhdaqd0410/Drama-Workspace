# -*- coding: utf-8 -*-
"""Unified SQLite database module for Video Workbench.

Merges schemas & APIs from three legacy apps (nas_bridge, fenji, qa_engine)
into one thread-safe database. All existing callers (sync_engine.py, watcher.py
etc.) keep working unchanged.
"""

import re

import os
import re
import json
import sqlite3
import logging
import threading
from contextlib import contextmanager
from datetime import datetime

logger = logging.getLogger("workbench.db")

_DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "data", "workbench.db",
)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ============ 项目数据变更失效钩子（供 sync_engine 注册，做 /api/projects 缓存失效） ============
_PROJECTS_CHANGED_HOOKS = []
_PROJECTS_HOOKS_LOCK = threading.Lock()


def register_projects_changed_hook(fn):
    """注册一个项目数据变更回调。sync_engine 在启动时注册，用于失效其
    /api/projects 结果缓存（写操作后调用，保证实时性）。"""
    with _PROJECTS_HOOKS_LOCK:
        if fn not in _PROJECTS_CHANGED_HOOKS:
            _PROJECTS_CHANGED_HOOKS.append(fn)


def _notify_projects_changed():
    """项目数据发生写操作后，通知所有钩子（如失效缓存）。永不抛异常。"""
    with _PROJECTS_HOOKS_LOCK:
        hooks = list(_PROJECTS_CHANGED_HOOKS)
    for fn in hooks:
        try:
            fn()
        except Exception:
            pass


def _coerce_priority(value):
    """把待办 priority 规范化为整数，杜绝 int('高') 之类崩溃。

    兼容三种来源：
      - 数值型/数字字符串（新式：priority 即数字，越大越靠前）
      - 中文 '高/中/低'（历史遗留）
      - 英文 'high/medium/low'（任务看板分组）
    无法识别的输入统一回退到 0，保证任何前端传参都不会抛 ValueError。
    """
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    if not text:
        return 0
    if text.isdigit() or (text.lstrip('-').isdigit()):
        try:
            return int(text)
        except (ValueError, OverflowError):
            return 0
    mapping = {"高": 3, "high": 3, "中": 2, "medium": 2, "低": 1, "low": 1}
    return mapping.get(text, 0)


class Database:
    """Per-thread-connection, WAL-enabled SQLite wrapper."""

    def __init__(self, db_path=None):
        if db_path is None:
            db_path = os.environ.get("WORKBENCH_DB_PATH") or _DEFAULT_PATH
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._local = threading.local()
        # 并发说明：每线程独立连接(threading.local) + WAL + busy_timeout(5s)，
        # 写操作由 SQLite 文件锁天然串行化，无需 Python 层 _lock（保留它反而误导）。
        self.init_db()

    # ---------- per-thread connection ----------

    def _get_conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=30,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    @contextmanager
    def get_conn(self):
        conn = self._get_conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close_all(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    # ---------- schema ----------

    def init_db(self):
        with self.get_conn() as conn:
            c = conn.cursor()
            c.execute("""CREATE TABLE IF NOT EXISTS voided_projects (
                name TEXT PRIMARY KEY, snapshot TEXT NOT NULL,
                voided_at TEXT DEFAULT (datetime('now','localtime')))""")
            c.execute("""CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                production_path TEXT,
                group_path TEXT,
                source_root TEXT,
                department TEXT DEFAULT '',

                sync_status TEXT DEFAULT 'pending',
                sync_progress TEXT DEFAULT '',
                delivery_status TEXT DEFAULT 'pending',
                last_synced_at TEXT,
                last_delivered_at TEXT,
                is_special INTEGER DEFAULT 0,
                special_config TEXT DEFAULT '{}',
                created_at TEXT DEFAULT (datetime('now','localtime')),
                custom_status TEXT DEFAULT '',
                total_episodes INTEGER DEFAULT 0,
                current_episodes INTEGER DEFAULT 0,
                episode_plan TEXT DEFAULT '{}'
            )""")
            # 性能索引：覆盖高频查询（月份过滤/状态过滤/部门分组/交付状态/时间排序）
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_month ON projects(project_month)")
            except Exception:
                pass
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(custom_status)")
            except Exception:
                pass
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_dept ON projects(department)")
            except Exception:
                pass
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_deliv ON projects(delivery_status)")
            except Exception:
                pass
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_created ON projects(created_at)")
            except Exception:
                pass

            c.execute("""CREATE TABLE IF NOT EXISTS sync_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT,
                action TEXT,
                direction TEXT,
                file_path TEXT,
                file_size INTEGER DEFAULT 0,
                status TEXT,
                message TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")

            c.execute("""CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT,
                file_name TEXT,
                source_path TEXT,
                dest_path TEXT,
                file_size INTEGER DEFAULT 0,
                status TEXT,
                message TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")

            c.execute("""CREATE TABLE IF NOT EXISTS deliver_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL,
                src TEXT,
                dst TEXT,
                total_files INTEGER DEFAULT 0,
                status TEXT,
                message TEXT,
                started_at TEXT,
                finished_at TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")

            c.execute("""CREATE TABLE IF NOT EXISTS qa_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                status TEXT DEFAULT 'running',
                total INTEGER DEFAULT 0,
                passed INTEGER DEFAULT 0,
                warnings INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                elapsed_seconds REAL DEFAULT 0,
                summary_json TEXT DEFAULT '{}'
            )""")

            c.execute("""CREATE TABLE IF NOT EXISTS qa_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                qa_run_id INTEGER NOT NULL,
                video_name TEXT,
                version TEXT,
                status TEXT CHECK (status IN ('pass','warning','fail')),
                details TEXT,
                frame_count INTEGER DEFAULT 0,
                fps REAL DEFAULT 0,
                resolution TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime')),
                FOREIGN KEY (qa_run_id) REFERENCES qa_runs(id) ON DELETE CASCADE
            )""")

            c.execute("""CREATE TABLE IF NOT EXISTS team_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                role TEXT CHECK (role IN ('editor','reviewer','pm')),
                title TEXT DEFAULT '',
                department TEXT DEFAULT '',
                skills TEXT DEFAULT '[]',
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")
            c.execute("""CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT ''
            )""")

            # ---- 融合自「项目档案管理器」：待办事项 + 审计日志 ----
            c.execute("""CREATE TABLE IF NOT EXISTS project_todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL,
                text TEXT NOT NULL,
                done INTEGER DEFAULT 0,
                priority INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_todos_project ON project_todos(project_name)")
            # 任务看板增强：status(待办/进行中/已完成) + remind_at(定时提醒时间)
            try:
                c.execute("ALTER TABLE project_todos ADD COLUMN status TEXT DEFAULT 'todo'")
            except Exception:
                pass
            try:
                c.execute("ALTER TABLE project_todos ADD COLUMN remind_at TEXT DEFAULT ''")
            except Exception:
                pass
            # 待办重构：截止日期 + 负责人 + 支持独立待办（project_name 可为空）
            try:
                c.execute("ALTER TABLE project_todos ADD COLUMN due_date TEXT DEFAULT ''")
            except Exception:
                pass
            try:
                c.execute("ALTER TABLE project_todos ADD COLUMN assignee TEXT DEFAULT ''")
            except Exception:
                pass
            c.execute("""CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT,
                action TEXT,
                detail TEXT,
                username TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )""")
            c.execute("CREATE INDEX IF NOT EXISTS idx_audit_project ON audit_logs(project_name)")

            # Migration: add columns if missing
            try:
                c.execute("ALTER TABLE team_members ADD COLUMN title TEXT DEFAULT ''")
            except Exception:
                pass
            # delivered_date：项目交付/归档日期（数据洞察交付日历用）
            try:
                c.execute("ALTER TABLE projects ADD COLUMN delivered_date TEXT DEFAULT ''")
            except Exception:
                pass
            try:
                c.execute("ALTER TABLE team_members ADD COLUMN department TEXT DEFAULT ''")
            except Exception:
                pass
            # 入职/离职时间（YYYY-MM-DD）。离职日期填写后，启动时自动删除该成员。
            try:
                c.execute("ALTER TABLE team_members ADD COLUMN hire_date TEXT DEFAULT ''")
            except Exception:
                pass
            try:
                c.execute("ALTER TABLE team_members ADD COLUMN resign_date TEXT DEFAULT ''")
            except Exception:
                pass
            try:
                c.execute("ALTER TABLE projects ADD COLUMN department TEXT DEFAULT ''")
            except Exception:
                pass
            # project_month：项目所属业务月份（YYYY-MM），统计口径关键字段
            try:
                c.execute("ALTER TABLE projects ADD COLUMN project_month TEXT DEFAULT ''")
            except Exception:
                pass
            # editor_workload：独立计数的工作量（{剪辑师: 集数}），不受分集重叠覆盖影响，统计口径来源
            try:
                c.execute("ALTER TABLE projects ADD COLUMN editor_workload TEXT DEFAULT '{}'")
            except Exception:
                pass
            # due_date：项目预计交付/截止日期（YYYY-MM-DD），交付日历延迟预警用
            try:
                c.execute("ALTER TABLE projects ADD COLUMN due_date TEXT DEFAULT ''")
            except Exception:
                pass
            # owner：项目负责人（审核流责任到人）
            try:
                c.execute("ALTER TABLE projects ADD COLUMN owner TEXT DEFAULT ''")
            except Exception:
                pass
            # status_changed_at：最近一次 custom_status 变更时间（超时提醒用）
            try:
                c.execute("ALTER TABLE projects ADD COLUMN status_changed_at TEXT DEFAULT ''")
            except Exception:
                pass
            # 成片存放目录名（覆盖全局 output_dir_name）。空串 = 用全局默认(01上映单集版)。
            # 个别项目的成片不在 01上映单集版，可在成片详情里单独指定存放目录名。
            try:
                c.execute("ALTER TABLE projects ADD COLUMN output_dir_name TEXT DEFAULT ''")
            except Exception:
                pass
            # 交付目录名（覆盖全局 delivery_folder，默认 000交付）。空串 = 用全局默认。
            # 个别项目的交付目录不在全局 000交付，可单独指定。
            try:
                c.execute("ALTER TABLE projects ADD COLUMN delivery_folder TEXT DEFAULT ''")
            except Exception:
                pass
            # 排期看板用：项目开始日期（YYYY-MM-DD），可手动微调；空 = 用 created_at 推算
            try:
                c.execute("ALTER TABLE projects ADD COLUMN start_date TEXT DEFAULT ''")
            except Exception:
                pass
            # 非海外剧标记：1=国内(统计为 AI真人)，0/空=海外(默认 AI海外真人)
            try:
                c.execute("ALTER TABLE projects ADD COLUMN is_domestic INTEGER DEFAULT 0")
            except Exception:
                pass

            # 旧版本仅允许 0/30/40。只替换这一列的约束，保留项目行、ID 及已存范围。
            scope_column = """ALTER TABLE projects ADD COLUMN leader_partial_episodes
                INTEGER NOT NULL DEFAULT 0 CHECK (typeof(leader_partial_episodes) = 'integer'
                                                  AND leader_partial_episodes BETWEEN 0 AND 999)"""
            schema = c.execute("SELECT sql FROM sqlite_master WHERE name='projects'").fetchone()[0]
            if "leader_partial_episodes" not in schema:
                c.execute(scope_column)
            elif "LEADER_PARTIAL_EPISODESIN(0,30,40)" in "".join(schema.upper().split()):
                c.execute("SAVEPOINT expand_episode_scope")
                try:
                    c.execute("ALTER TABLE projects RENAME COLUMN leader_partial_episodes TO previous_episode_scope")
                    c.execute(scope_column)
                    c.execute("""UPDATE projects SET leader_partial_episodes=previous_episode_scope
                                 WHERE previous_episode_scope<>0""")
                    if c.execute("SELECT 1 FROM projects WHERE previous_episode_scope IS NOT leader_partial_episodes LIMIT 1").fetchone():
                        raise RuntimeError("原剪辑范围核对失败，已取消升级")
                    c.execute("ALTER TABLE projects DROP COLUMN previous_episode_scope")
                except Exception:
                    c.execute("ROLLBACK TO expand_episode_scope")
                    raise
                finally:
                    c.execute("RELEASE expand_episode_scope")

    # ---------- migration from legacy DB ----------

    def migrate_from_old(self, old_db_path):
        old_db_path = os.path.abspath(old_db_path)
        if not os.path.isfile(old_db_path):
            logger.warning("Old DB not found: %s", old_db_path)
            return False

        try:
            old_conn = sqlite3.connect(old_db_path)
            old_conn.row_factory = sqlite3.Row
        except Exception as e:
            logger.error("Cannot open old DB: %s", e)
            return False

        try:
            tables = [r[0] for r in old_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]

            mapping = [
                ("projects", ["id", "name", "production_path", "group_path",
                              "source_root", "sync_status", "sync_progress",
                              "delivery_status", "last_synced_at",
                              "last_delivered_at", "is_special",
                              "special_config", "created_at",
                              "custom_status", "total_episodes",
                              "current_episodes", "episode_plan"]),
                ("sync_logs", ["id", "project_name", "action", "direction",
                               "file_path", "file_size", "status", "message",
                               "created_at"]),
                ("delivery_logs", ["id", "project_name", "file_name",
                                   "source_path", "dest_path", "file_size",
                                   "status", "message", "created_at"]),
                ("deliver_runs", ["id", "project_name", "src", "dst",
                                  "total_files", "status", "message",
                                  "started_at", "finished_at",
                                  "created_at"]),
            ]

            counts = {}
            with self.get_conn() as new_conn:
                for table, columns in mapping:
                    if table not in tables:
                        continue
                    rows = [dict(r) for r in old_conn.execute(
                        f"SELECT * FROM {table}"
                    ).fetchall()]
                    migrated = 0
                    for row in rows:
                        values = [row.get(c) for c in columns]
                        placeholders = ",".join(["?"] * len(columns))
                        col_list = ",".join(columns)
                        try:
                            new_conn.execute(
                                f"INSERT OR IGNORE INTO {table} ({col_list}) "
                                f"VALUES ({placeholders})",
                                values,
                            )
                            migrated += 1
                        except Exception as e:
                            logger.debug("Skip row in %s: %s", table, e)
                    counts[table] = migrated
                    logger.info("Migrated %d rows into %s", migrated, table)

            logger.info("Migration complete: %s", counts)
            return True
        finally:
            old_conn.close()

    # ==================== Project CRUD (legacy-compatible) ====================

    @staticmethod
    def extract_department(source_root):
        r"""从 source_root 路径中提取部门名。
        N:\AI漫剧二部中转              → AI漫剧二部
        N:\AI漫剧一部中转\AI漫剧一部海外 → AI漫剧一部海外
        N:\AI漫剧九部中转\海外          → AI漫剧九部海外
        O:\AI漫剧剪辑一组               → AI漫剧剪辑一组
        """
        if not source_root:
            return ""
        parts = re.split(r'[\\/]', source_root.replace('/', '\\'))
        parts = [p.strip() for p in parts if p.strip()]
        if not parts:
            return ""
        if len(parts) > 0 and ':' in parts[0]:
            parts = parts[1:]
        suffixes = ('中转',)
        cleaned = []
        for p in parts:
            for s in suffixes:
                if p.endswith(s) and len(p) > len(s):
                    p = p[:-len(s)]
                    break
            if p:
                cleaned.append(p)
        if not cleaned:
            cleaned = parts
        if len(cleaned) >= 2 and cleaned[-1] == "海外":
            return cleaned[-2] + cleaned[-1]
        return cleaned[-1] if cleaned else ""

    def upsert_project(self, name, production_path, group_path,
                       source_root="", is_special=0, special_config=None,
                       department=None):
        sc = json.dumps(special_config or {}, ensure_ascii=False)
        if department is None:
            department = self.extract_department(source_root)
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO projects
                   (name, production_path, group_path, source_root, department,
                    is_special, special_config)
                   SELECT ?, ?, ?, ?, ?, ?, ?
                   WHERE NOT EXISTS (SELECT 1 FROM voided_projects WHERE name=?)
                   ON CONFLICT(name) DO UPDATE SET
                        production_path=excluded.production_path,
                        group_path=excluded.group_path,
                        source_root=excluded.source_root,
                        department=excluded.department,
                        is_special=excluded.is_special,
                        special_config=excluded.special_config""",
                 (name, production_path, group_path, source_root, department,
                  is_special, sc, name),
            )
        _notify_projects_changed()


    @staticmethod
    def _with_stage_reason(conn, rows):
        """只对修改中项目补充质检退回原因。按阶段时间与最后一次切换区分同秒内复审。"""
        items = [dict(row) for row in rows]
        changes = {p["name"]: p for p in items if p.get("custom_status") == "修改中"}
        if not changes:
            return items
        markers = conn.execute("""SELECT p.name FROM projects p
            JOIN audit_logs a ON a.id=(
                SELECT id FROM audit_logs WHERE project_name=p.name AND created_at=p.status_changed_at
                AND action IN ('质检退回','状态变更') ORDER BY id DESC LIMIT 1)
            WHERE p.custom_status='修改中' AND a.action='质检退回' AND a.created_at>=p.created_at""")
        for row in markers:
            if row[0] in changes:
                changes[row[0]]["qa_rework"] = True
        return items

    @staticmethod
    def _record_repair(conn, name):
        conn.execute("""INSERT INTO audit_logs(project_name,action,detail,created_at)
            SELECT p.name, '质检退回', '质检未通过，修复后重新质检', p.status_changed_at FROM projects p
            WHERE p.name=? AND p.custom_status='修改中' AND p.status_changed_at<>''
              AND (p.sync_progress LIKE '质检未通过，%' OR p.sync_progress LIKE '质检未通过,%')
              AND NOT EXISTS (
                  SELECT 1 FROM audit_logs WHERE project_name=p.name AND created_at=p.status_changed_at
                  AND action='质检退回')""", (name,))

    def get_project(self, name):
        with self.get_conn() as conn:
            rows = conn.execute("SELECT * FROM projects WHERE name=?", (name,))
            items = self._with_stage_reason(conn, rows)
            return items[0] if items else None

    def review_candidates(self):
        with self.get_conn() as conn:
            rows = conn.execute("""SELECT id,name,department,custom_status,sync_progress,status_changed_at,
                total_episodes,leader_partial_episodes,group_path FROM projects
                WHERE custom_status IN ('修改中','审核中') OR custom_status GLOB '?审中'""")
            return self._with_stage_reason(conn, rows)

    def desktop_projects(self, monitored):
        """浮窗只查正在剪辑、同步及用户指定的项目，返回当前应剪范围。"""
        with self.get_conn() as conn:
            rows = conn.execute("""SELECT id, name, custom_status, sync_status, sync_progress,
                          total_episodes, leader_partial_episodes
                       FROM projects WHERE custom_status='剪辑中' OR sync_status='syncing'""")
            projects = {row["name"]: dict(row) for row in rows}
            other = list(set(monitored).difference(projects))
            for start in range(0,len(other),500):
                chunk = other[start:start+500]
                rows = conn.execute("""SELECT id, name, custom_status, sync_status, sync_progress,
                          total_episodes, leader_partial_episodes FROM projects
                          WHERE name IN (""" + ",".join("?" for _ in chunk) + ")", chunk)
                projects.update({row["name"]:dict(row) for row in rows})
            return projects

    def editing_project_departments(self):
        """后台剪辑检测只关心在剪项目和通知所属部门。"""
        with self.get_conn() as conn:
            return dict(conn.execute(
                "SELECT name, department FROM projects WHERE custom_status = ? ORDER BY created_at DESC",
                ("剪辑中",),
            ))

    def review_board_projects(self):
        """分秒帧页不读取制作部成千上万的待同步项目和分集长文本。"""
        with self.get_conn() as conn:
            rows = conn.execute("""SELECT name, department, source_root, custom_status, sync_progress,
                production_path, group_path, current_episodes, total_episodes, project_month
                FROM projects WHERE source_root <> '' AND custom_status NOT IN ('', '待同步')""")
            return self._with_stage_reason(conn, rows)

    def delivery_reminder_projects(self):
        """通知面板只用交期和判断初审/归档所需的字段。"""
        with self.get_conn() as conn:
            rows = conn.execute("""SELECT name, department, custom_status, group_path, delivered_date, due_date
                FROM projects WHERE delivered_date <> '' OR due_date <> '' ORDER BY created_at DESC""")
            return [dict(r) for r in rows]

    def apply_detected_delivery(self, project, status, stamp):
        """仅在状态、路径与范围仍符合本次检测快照时落库。"""
        delivered = project.get("last_delivered_at") or (stamp if status == "delivered" else "")
        with self.get_conn() as conn:
            updated = conn.execute("""UPDATE projects SET delivery_status=?, last_delivered_at=?,
                       delivered_date=CASE WHEN ?='delivered' AND TRIM(COALESCE(delivered_date,''))=''
                                           THEN ? ELSE delivered_date END
                   WHERE id=? AND name=? AND COALESCE(custom_status,'')=?
                       AND COALESCE(delivery_status,'pending')=? AND COALESCE(last_delivered_at,'')=?
                       AND COALESCE(leader_partial_episodes,0)=? AND COALESCE(total_episodes,0)=?
                       AND group_path IS ? AND production_path IS ? AND status_changed_at IS ?""",
                (status, delivered or None, status, delivered[:10], project["id"], project["name"],
                 project.get("custom_status") or "", project.get("delivery_status") or "pending",
                 project.get("last_delivered_at") or "", project.get("leader_partial_episodes") or 0,
                 project.get("total_episodes") or 0, project.get("group_path"), project.get("production_path"),
                 project.get("status_changed_at")))
        if updated.rowcount:
            _notify_projects_changed()
            return True
        return False

    def get_all_projects(self):
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY created_at DESC"
            ).fetchall()
            return self._with_stage_reason(conn, rows)

    def list_projects(self):
        return self.get_all_projects()

    def delete_project(self, name):
        with self.get_conn() as conn:
            conn.execute("DELETE FROM projects WHERE name=?", (name,))
        _notify_projects_changed()

    def update_project_paths(self, name, production_path=None,
                             source_root=None, department=None):
        """更新项目的路径相关字段（重新定位制作部位置用）。

        只允许改这三个字段（白名单），避免任意字段名拼进 SQL。
        """
        sets = []
        vals = []
        if production_path is not None:
            sets.append("production_path=?")
            vals.append(production_path)
        if source_root is not None:
            sets.append("source_root=?")
            vals.append(source_root)
        if department is not None:
            sets.append("department=?")
            vals.append(department)
        if not sets:
            return
        vals.append(name)
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET %s WHERE name=?" % ", ".join(sets), vals)
        _notify_projects_changed()

    # 不覆盖 Excel 交期。保留首次送审证据，支持回退、复审和旧版的状态日志。
    _REVIEW_EVENT = """(action='初版交付' OR
        (action='状态变更' AND REPLACE(detail,' ','') IN ('剪辑中->审核中','待提交审核->审核中')))"""

    def record_first_review(self, conn, names):
        """与状态 UPDATE 在同一事务中执行，从剪辑或待送审首次进入审核中时插入。"""
        if not names:
            return
        slots = ",".join("?" for _ in names)
        conn.execute(f"""INSERT INTO audit_logs(project_name,action,detail)
            SELECT p.name,'初版交付','首次送审' FROM projects p
            WHERE p.name IN ({slots}) AND p.custom_status IN ('剪辑中','待提交审核')
            AND NOT EXISTS (SELECT 1 FROM audit_logs
                WHERE project_name=p.name AND created_at>=p.created_at AND {self._REVIEW_EVENT})""", names)

    def first_review_dates(self):
        """一次查全部项目的首次送审日期，含旧版手动提审及成功的自动初版回传。"""
        with self.get_conn() as conn:
            rows = conn.execute(f"""SELECT e.project_name, substr(min(e.created_at),1,10)
                FROM (SELECT project_name,created_at FROM audit_logs WHERE {self._REVIEW_EVENT}
                      UNION ALL SELECT project_name,created_at FROM sync_logs
                      WHERE action='初版交付完成' AND status='success') e
                JOIN projects p ON p.name=e.project_name AND e.created_at>=p.created_at
                GROUP BY e.project_name""").fetchall()
        return dict(rows)

    def apply_qa_stage(self, previous, status, progress, stamp, *, restore=False):
        """质检只改动本次取得的阶段。结束或取消时不能覆盖用户的新选择。"""
        with self.get_conn() as conn:
            result = conn.execute("""UPDATE projects SET custom_status=?, status_changed_at=?,
                       sync_progress=CASE WHEN sync_progress IS ? THEN ? ELSE sync_progress END
                     WHERE id=? AND name=? AND custom_status IS ? AND status_changed_at IS ?
                       AND (? OR (group_path IS ? AND leader_partial_episodes IS ?))""",
                (status, stamp, previous.get('sync_progress'), progress,
                 previous['id'], previous['name'], previous.get('custom_status'), previous.get('status_changed_at'),
                 int(restore), previous.get('group_path'), previous.get('leader_partial_episodes')))
            if result.rowcount and progress and progress.startswith("质检未通过，"):
                self._record_repair(conn, previous['name'])
        if result.rowcount:
            _notify_projects_changed()
            return True
        return False

    def update_project_status(self, name, **kwargs):
        if not kwargs:
            return
        # 交付联动：一旦置为已交付(delivered)，若尚无 delivered_date 则自动补记交付日期
        # （取 last_delivered_at 的日期，否则当天），保证交付日历自动更新
        if kwargs.get("delivery_status") == "delivered":
            proj = self.get_project(name)
            if proj and not (proj.get("delivered_date") or "").strip():
                src = kwargs.get("last_delivered_at") or proj.get("last_delivered_at") or ""
                dd = (src or "")[:10]
                if not dd:
                    from datetime import datetime as _dt
                    dd = _dt.now().strftime("%Y-%m-%d")
                kwargs["delivered_date"] = dd
        # 审核流：custom_status 变化时记录变更时间（超时提醒用）；除非显式传入 status_changed_at
        if kwargs.get("custom_status") is not None and "status_changed_at" not in kwargs:
            from datetime import datetime as _dt2
            kwargs["status_changed_at"] = _dt2.now().strftime("%Y-%m-%d %H:%M:%S")
        fields = ", ".join(f"{k}=?" for k in kwargs)
        values = list(kwargs.values()) + [name]
        with self.get_conn() as conn:
            # 兼容升级前仅在同步进度中保留退回原因的项目，在开始新同步前保留证据。
            if kwargs.get("sync_status") == "syncing":
                self._record_repair(conn, name)
            if kwargs.get("custom_status") == "审核中":
                self.record_first_review(conn, [name])
            conn.execute(
                f"UPDATE projects SET {fields} WHERE name=?", values
            )
            if str(kwargs.get("sync_progress") or "").startswith(("质检未通过，", "质检未通过,")):
                self._record_repair(conn, name)
        _notify_projects_changed()

    def set_leader_scope(self, name, expected, limit):
        """保存应剪范围和计奖依据。原始集数、分集和文件保持不变。"""
        from episode_number import valid_scope
        if not valid_scope(expected) or not valid_scope(limit):
            raise ValueError("请选择整剧或输入 1 到 999 的整数")
        with self.get_conn() as conn:
            result = conn.execute("""UPDATE projects SET leader_partial_episodes=?
                                     WHERE name=? AND leader_partial_episodes=?
                                     AND (COALESCE(total_episodes,0)<=0 OR total_episodes>=? OR ?=0)""",
                                  (limit, name, expected, limit, limit))
            if result.rowcount != 1:
                row = conn.execute("SELECT leader_partial_episodes,total_episodes FROM projects WHERE name=?",
                                   (name,)).fetchone()
                if row and row[0] == expected and 0 < row[1] < limit:
                    raise ValueError(f"剪辑范围不能超过整剧的 {row[1]} 集")
                raise LookupError("项目已移除或剪辑范围已变化，请刷新后重试")
            if expected != limit:
                def label(n):
                    return f"前 {n} 集" if n else "整剧"
                conn.execute("INSERT INTO audit_logs(project_name,action,detail) VALUES (?,?,?)",
                             (name, "组长计奖范围", f"{label(expected)} → {label(limit)}"))
        _notify_projects_changed()

    def finish_material_sync(self, name, now):
        """同步完成时只补尚未填写的工作流字段，避免用复制前的记录覆盖人工操作。"""
        with self.get_conn() as conn:
            conn.execute("""
                UPDATE projects SET sync_status='synced', sync_progress='', last_synced_at=?,
                  project_month=CASE WHEN TRIM(COALESCE(project_month,''))='' THEN ? ELSE project_month END,
                  status_changed_at=CASE WHEN TRIM(COALESCE(custom_status,'')) IN ('','待同步')
                                         THEN ? ELSE status_changed_at END,
                  custom_status=CASE WHEN TRIM(COALESCE(custom_status,'')) IN ('','待同步')
                                     THEN '分集中' ELSE custom_status END
                WHERE name=?""", (now, now[:7], now, name))
        _notify_projects_changed()

    def fill_missing_episode_total(self, name, detected):
        with self.get_conn() as conn:
            changed = conn.execute(
                "UPDATE projects SET total_episodes=? WHERE name=? AND COALESCE(total_episodes,0)=0",
                (detected, name)).rowcount
        if changed:
            _notify_projects_changed()
        return bool(changed)

    def set_episodes(self, name, total, current):
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET total_episodes=?, current_episodes=? "
                "WHERE name=?",
                (int(total), int(current), name),
            )
        _notify_projects_changed()

    def set_episode_plan(self, name, plan_dict):
        if not isinstance(plan_dict, dict):
            plan_dict = {}
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET episode_plan=? WHERE name=?",
                (json.dumps(plan_dict, ensure_ascii=False), name),
            )
        _notify_projects_changed()

    def replace_episode_assignment(self, name, plan, total, *, previous=None, start_editing=False):
        """同步替换分集和工作量。带快照的请求在写入时再次核对项目及分集。"""
        from collections import Counter
        sql = """UPDATE projects SET episode_plan=?, editor_workload=?,
                 total_episodes=CASE WHEN ?>0 THEN ? ELSE total_episodes END
                 WHERE name=?"""
        args = [json.dumps(plan, ensure_ascii=False),
                json.dumps(Counter(plan.values()), ensure_ascii=False), total, total, name]
        if previous is not None:
            sql += """ AND id=? AND leader_partial_episodes=?
                       AND episode_plan IS ? AND total_episodes IS ?"""
            args.extend([previous["id"], previous["leader_partial_episodes"],
                         previous["episode_plan"], previous["total_episodes"]])
        with self.get_conn() as conn:
            updated = conn.execute(sql, args).rowcount == 1
            if previous is not None and not updated:
                raise LookupError("项目或分集已变化，请重新读取后再同步")
            if start_editing and updated:
                # 同一事务内核对最新阶段。调整分集不能中断审核、修改、质检或交付。
                phase = conn.execute("SELECT COALESCE(custom_status,'') FROM projects WHERE name=?",
                                     (name,)).fetchone()[0]
                if phase in ("", "待同步", "分集中"):
                    conn.execute("""UPDATE projects SET custom_status='剪辑中',
                                    status_changed_at=datetime('now','localtime') WHERE name=?""", (name,))
                    conn.execute("INSERT INTO audit_logs(project_name,action,detail) VALUES (?,?,?)",
                                 (name, "状态变更", (phase or "未设置") + " -> 剪辑中"))
        if updated:
            _notify_projects_changed()
        return updated

    def set_output_dir_name(self, name, dir_name):
        """设置项目单独的成片存放目录名（空串 = 使用全局默认）。"""
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET output_dir_name=? WHERE name=?",
                (str(dir_name or "").strip(), name),
            )

    def set_delivery_folder(self, name, folder_name):
        """设置项目单独的交付目录名（空串 = 使用全局默认）。"""
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET delivery_folder=? WHERE name=?",
                (str(folder_name or "").strip(), name),
            )

    def record_delivery_layout(self, project, folder_name, versions):
        """记录本次准备交付时的版本，不改项目表结构，也不在共享盘放标记文件。"""
        key = f"delivery-layout/{project['id']}"
        value = json.dumps({"folder_name": folder_name, "versions": versions}, ensure_ascii=False)
        with self.get_conn() as conn:
            updated = conn.execute(
                "UPDATE projects SET delivery_folder=? WHERE id=? AND name=? AND COALESCE(delivery_folder,'')=?",
                (folder_name, project["id"], project["name"], project.get("delivery_folder") or ""),
            )
            if not updated.rowcount:
                raise ValueError("项目交付目录已改变，请刷新后重试")
            conn.execute("""INSERT INTO app_settings(key, value) VALUES(?, ?)
                            ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (key, value))

    def get_delivery_versions(self, project, folder_name):
        """旧项目没有记录时保持原检查规则。按项目 ID 隔离重名项目。"""
        if not project or not project.get("delivery_folder") or not project.get("id"):
            return ()
        with self.get_conn() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key=?",
                               (f"delivery-layout/{project['id']}",)).fetchone()
        if not row:
            return ()
        saved = json.loads(row[0])
        if saved["folder_name"].casefold() != folder_name.casefold():
            return ()
        from output_dir_util import delivery_versions
        return tuple(v["name"] for v in delivery_versions(saved["versions"]) if v["enabled"])

    def get_episode_plan(self, name):
        p = self.get_project(name)
        if not p:
            return {}
        raw = p.get("episode_plan") or "{}"
        try:
            v = json.loads(raw) if isinstance(raw, str) else raw
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    def set_editor_workload(self, name, workload_dict):
        """写入项目独立计数的工作量 {剪辑师: 集数}（统计口径来源）。"""
        if not isinstance(workload_dict, dict):
            workload_dict = {}
        with self.get_conn() as conn:
            conn.execute(
                "UPDATE projects SET editor_workload=? WHERE name=?",
                (json.dumps(workload_dict, ensure_ascii=False), name),
            )
        _notify_projects_changed()

    def get_editor_workload(self, name):
        p = self.get_project(name)
        if not p:
            return {}
        raw = p.get("editor_workload") or "{}"
        try:
            v = json.loads(raw) if isinstance(raw, str) else raw
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    # ==================== Sync logs ====================

    def add_sync_log(self, project_name, action, direction="", file_path="",
                     file_size=0, status="info", message=""):
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO sync_logs
                   (project_name, action, direction, file_path, file_size,
                    status, message)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_name, action, direction, file_path,
                 file_size, status, message),
            )

    def get_sync_logs(self, project_name=None, limit=50):
        with self.get_conn() as conn:
            if project_name:
                rows = conn.execute(
                    "SELECT * FROM sync_logs WHERE project_name=? "
                    "ORDER BY id DESC LIMIT ?",
                    (project_name, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sync_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    # ==================== Delivery logs ====================

    def add_delivery_log(self, project_name, file_name, source_path="",
                         dest_path="", file_size=0, status="info", message=""):
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO delivery_logs
                   (project_name, file_name, source_path, dest_path,
                    file_size, status, message)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_name, file_name, source_path, dest_path,
                 file_size, status, message),
            )

    def get_delivery_logs(self, project_name=None, limit=50):
        with self.get_conn() as conn:
            if project_name:
                rows = conn.execute(
                    "SELECT * FROM delivery_logs WHERE project_name=? "
                    "ORDER BY id DESC LIMIT ?",
                    (project_name, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM delivery_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_logs(self, limit=100):
        with self.get_conn() as conn:
            rows = conn.execute(
                """SELECT 'sync' AS type, project_name, action AS title,
                          status, message, created_at
                   FROM sync_logs
                   UNION ALL
                   SELECT 'delivery' AS type, project_name, file_name AS title,
                          status, message, created_at
                   FROM delivery_logs
                   ORDER BY created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ==================== Deliver runs ====================

    def insert_deliver_run(self, project_name, src="", dst="",
                           total_files=0, status="running", message="",
                           started_at=""):
        with self.get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO deliver_runs
                   (project_name, src, dst, total_files, status, message,
                    started_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (project_name, src, dst, total_files,
                 status, message, started_at),
            )
            return cur.lastrowid

    def finish_deliver_run(self, run_id, status, message="", finished_at=""):
        with self.get_conn() as conn:
            conn.execute(
                """UPDATE deliver_runs SET status=?, message=?, finished_at=?
                   WHERE id=?""",
                (status, message, finished_at, run_id),
            )

    def get_deliver_runs(self, project_name=None, limit=30):
        with self.get_conn() as conn:
            if project_name:
                rows = conn.execute(
                    "SELECT * FROM deliver_runs WHERE project_name=? "
                    "ORDER BY id DESC LIMIT ?",
                    (project_name, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM deliver_runs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    # ==================== QA runs (NEW) ====================

    def create_qa_run(self, project_name, started_at=None, status="running"):
        if started_at is None:
            started_at = _now()
        with self.get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO qa_runs (project_name, started_at, status)
                   VALUES (?, ?, ?)""",
                (project_name, started_at, status),
            )
            return cur.lastrowid

    def update_qa_run(self, run_id, **kwargs):
        if not kwargs:
            return
        fields = []
        values = []
        for k, v in kwargs.items():
            if k == "summary_json" and isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            fields.append(f"{k}=?")
            values.append(v)
        values.append(run_id)
        with self.get_conn() as conn:
            conn.execute(
                f"UPDATE qa_runs SET {', '.join(fields)} WHERE id=?", values
            )

    def get_qa_run(self, run_id):
        with self.get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM qa_runs WHERE id=?", (run_id,)
            ).fetchone()
            d = dict(row) if row else None
            if d and isinstance(d.get("summary_json"), str):
                try:
                    d["summary_json"] = json.loads(d["summary_json"])
                except Exception:
                    pass
            return d

    def list_qa_runs_for_project(self, project_name, limit=50):
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM qa_runs WHERE project_name=? "
                "ORDER BY id DESC LIMIT ?",
                (project_name, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if isinstance(d.get("summary_json"), str):
                    try:
                        d["summary_json"] = json.loads(d["summary_json"])
                    except Exception:
                        pass
                out.append(d)
            return out

    def list_all_qa_runs(self, limit=100):
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM qa_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if isinstance(d.get("summary_json"), str):
                    try:
                        d["summary_json"] = json.loads(d["summary_json"])
                    except Exception:
                        pass
                out.append(d)
            return out

    def insert_qa_result(self, qa_run_id, video_name, version, status,
                         details="", frame_count=0, fps=0, resolution=""):
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO qa_results
                   (qa_run_id, video_name, version, status, details,
                    frame_count, fps, resolution)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (qa_run_id, video_name, version, status, details,
                 frame_count, fps, resolution),
            )

    def get_qa_results(self, qa_run_id):
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM qa_results WHERE qa_run_id=? ORDER BY id",
                (qa_run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_qa_run(self, run_id):
        with self.get_conn() as conn:
            conn.execute("DELETE FROM qa_results WHERE qa_run_id=?", (run_id,))
            conn.execute("DELETE FROM qa_runs WHERE id=?", (run_id,))

    # ==================== Team members (NEW) ====================

    def add_member(self, name, role="editor", title="", department="", skills=None):
        if role not in ("editor", "reviewer", "pm"):
            role = "editor"
        sk = json.dumps(skills or [], ensure_ascii=False)
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO team_members (name, role, title, department, skills)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                       role=excluded.role,
                       title=COALESCE(excluded.title, team_members.title),
                       department=COALESCE(excluded.department, team_members.department),
                       skills=excluded.skills""",
                (name, role, title or "", department or "", sk),
            )

    def list_members(self, role=None):
        with self.get_conn() as conn:
            if role:
                rows = conn.execute(
                    "SELECT * FROM team_members WHERE role=? ORDER BY name",
                    (role,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM team_members ORDER BY role, name"
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if isinstance(d.get("skills"), str):
                    try:
                        d["skills"] = json.loads(d["skills"])
                    except Exception:
                        d["skills"] = []
                out.append(d)
            return out

    def delete_member(self, name):
        with self.get_conn() as conn:
            conn.execute(
                "DELETE FROM team_members WHERE name=?", (name,)
            )

    def purge_resigned_members(self):
        """删除已填写离职日期且离职时间已到（<= 当前月份）的成员。

        离职日期格式 YYYY-MM 或 YYYY-MM-DD；仅当 resign_date 非空且不晚于当前月
        才删除（次月自动删除的语义：填了上个月或更早的离职日期即删除）。

        删除前会把「姓名 → 离职日期」写进 app_settings 的 resigned_archive，
        这样清理后补做历史月份提成表时，仍能标红并写上离职日期。
        返回被删除的成员姓名列表。
        """
        from datetime import datetime as _dt
        now = _dt.now()
        cur_ym = now.strftime("%Y-%m")
        removed = []
        try:
            archive = self.get_resigned_archive()
            with self.get_conn() as conn:
                rows = conn.execute(
                    "SELECT name, resign_date FROM team_members "
                    "WHERE resign_date IS NOT NULL AND resign_date != ''"
                ).fetchall()
            for name, rd in rows:
                rd = (rd or "").strip()
                if not rd:
                    continue
                # 统一取 YYYY-MM 前缀比较
                # 注意：仅当离职月份【早于】当前月才删除（= 次月自动删除）。
                # 用 < 而非 <=：否则填本月离职日期会在当月启动时就被删，
                # 导致本月报表无法标红/显示离职日期。
                ym = rd[:7]
                if ym and ym < cur_ym:
                    with self.get_conn() as conn:
                        conn.execute("DELETE FROM team_members WHERE name=?", (name,))
                    archive[name] = rd
                    removed.append(name)
            if removed:
                self.set_setting("resigned_archive", archive)
        except Exception:
            pass
        return removed

    def get_resigned_archive(self):
        """已归档的离职成员 {姓名: 离职日期}（已被自动清理、但历史报表仍需标注的）。"""
        raw = self.get_setting("resigned_archive", "")
        if not raw:
            return {}
        try:
            d = json.loads(raw) if isinstance(raw, str) else raw
            return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
        except Exception:
            return {}

    def update_member(self, name, **kwargs):
        if not kwargs:
            return
        if "role" in kwargs and kwargs["role"] not in ("editor", "reviewer", "pm"):
            raise ValueError(f"Invalid role: {kwargs['role']}")
        if "skills" in kwargs and isinstance(kwargs["skills"], (list, dict)):
            kwargs["skills"] = json.dumps(kwargs["skills"], ensure_ascii=False)
        fields = ", ".join(f"{k}=?" for k in kwargs)
        values = list(kwargs.values()) + [name]
        with self.get_conn() as conn:
            conn.execute(
                f"UPDATE team_members SET {fields} WHERE name=?", values
            )

    # ==================== 用户设置（持久化到后端） ====================

    def get_setting(self, key, default=""):
        """读取用户设置（key-value）。"""
        try:
            with self.get_conn() as conn:
                row = conn.execute(
                    "SELECT value FROM app_settings WHERE key=?", (key,)
                ).fetchone()
                return row[0] if row else default
        except Exception:
            return default

    def set_setting(self, key, value):
        """写入用户设置（key-value），不存在则插入。"""
        if value is None:
            value = ""
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        try:
            with self.get_conn() as conn:
                conn.execute(
                    """INSERT INTO app_settings(key, value) VALUES(?, ?)
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                    (key, str(value)),
                )
        except Exception:
            pass

    def get_all_settings(self):
        """返回全部用户设置 dict。"""
        try:
            with self.get_conn() as conn:
                rows = conn.execute("SELECT key, value FROM app_settings WHERE key NOT GLOB 'delivery-layout/*'").fetchall()
                return {r[0]: r[1] for r in rows}
        except Exception:
            return {}

    # ==================== 忽略/软删除项目（扫描时跳过） ====================

    def voided_names(self):
        with self.get_conn() as conn:
            return {r[0] for r in conn.execute("SELECT name FROM voided_projects")}

    def set_project_void(self, name, restore=False):
        """在有效项目和作废清单间原子移动完整记录，不操作目录。"""
        with self.get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if restore:
                saved = conn.execute("SELECT snapshot FROM voided_projects WHERE name=?", (name,)).fetchone()
                if not saved:
                    raise ValueError("项目未作废或已恢复")
                row = json.loads(saved[0])
                columns = [r[1] for r in conn.execute("PRAGMA table_info(projects)") if r[1] in row]
                if set(columns) != set(row) or row.get("name") != name:
                    raise ValueError("项目字段不匹配，已保留原始记录")
                fields = ",".join('"'+k+'"' for k in columns)
                marks = ",".join("?" for k in columns)
                conn.execute(f"INSERT INTO projects ({fields}) VALUES ({marks})", [row[k] for k in columns])
                conn.execute("DELETE FROM voided_projects WHERE name=?", (name,))
            else:
                row = conn.execute("SELECT * FROM projects WHERE name=?", (name,)).fetchone()
                if not row:
                    raise ValueError("项目不存在或已作废")
                if row["sync_status"] == "syncing":
                    raise ValueError("项目正在同步，请稍后操作")
                conn.execute("INSERT INTO voided_projects(name,snapshot) VALUES (?,?)",
                             (name, json.dumps(dict(row), ensure_ascii=False)))
                conn.execute("DELETE FROM projects WHERE name=?", (name,))
            conn.execute("INSERT INTO audit_logs(project_name,action,detail) VALUES (?,?,?)",
                         (name, "恢复作废项目" if restore else "作废项目", "含分集和工作量，保留文件"))
        _notify_projects_changed()

    def get_ignored_projects(self):
        return list(dict.fromkeys(self._ignored_only() + sorted(self.voided_names())))

    def _ignored_only(self):
        """返回被忽略（软删除）的项目名列表。"""
        raw = self.get_setting("ignored_projects", "[]")
        try:
            data = json.loads(raw) if raw else []
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def add_ignored_project(self, name):
        """把项目加入忽略列表（扫描时跳过）。"""
        ignored = self._ignored_only()
        if name not in ignored:
            ignored.append(name)
            self.set_setting("ignored_projects", ignored)

    def remove_ignored_project(self, name):
        """从忽略列表移除（恢复项目）。"""
        ignored = [n for n in self._ignored_only() if n != name]
        self.set_setting("ignored_projects", ignored)

    # ==================== 项目待办事项 ====================
    def get_project_todos(self, project_name):
        try:
            with self.get_conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM project_todos WHERE project_name=? AND project_name NOT IN (SELECT name FROM voided_projects) ORDER BY done ASC, priority DESC, id DESC",
                    (project_name,)).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []

    def get_all_todos(self, include_done=False, keyword=""):
        """跨项目查询所有待办（全局待办视图用）。按未完成优先、项目分组排序。
        project_name 为空表示独立待办。"""
        try:
            with self.get_conn() as conn:
                sql = ("SELECT t.*, p.custom_status AS status "
                       "FROM project_todos t LEFT JOIN projects p ON p.name=t.project_name ")
                conds = ["NOT EXISTS (SELECT 1 FROM voided_projects v WHERE v.name=t.project_name)"]
                args = []
                if not include_done:
                    conds.append("t.done=0")
                if keyword:
                    conds.append("(t.project_name LIKE ? OR t.text LIKE ?)")
                    kw = "%" + keyword + "%"
                    args += [kw, kw]
                if conds:
                    sql += " WHERE " + " AND ".join(conds)
                sql += " ORDER BY t.done ASC, t.priority DESC, t.project_name, t.id DESC"
                rows = conn.execute(sql, args).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []

    def add_project_todo(self, project_name, text, priority=0, status='todo', remind_at='', due_date='', assignee=''):
        with self.get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO project_todos(project_name, text, priority, status, remind_at, due_date, assignee) VALUES(?,?,?,?,?,?,?)",
                (project_name, text, _coerce_priority(priority), str(status), str(remind_at or ''),
                 str(due_date or ''), str(assignee or '')))
            return cur.lastrowid

    def update_project_todo(self, todo_id, done=None, text=None, priority=None, status=None, remind_at=None, due_date=None, assignee=None):
        with self.get_conn() as conn:
            if done is not None:
                conn.execute("UPDATE project_todos SET done=? WHERE id=?",
                             (1 if done else 0, todo_id))
            if text is not None:
                conn.execute("UPDATE project_todos SET text=? WHERE id=?",
                             (str(text).strip(), todo_id))
            if priority is not None:
                conn.execute("UPDATE project_todos SET priority=? WHERE id=?",
                             (_coerce_priority(priority), todo_id))
            if status is not None:
                conn.execute("UPDATE project_todos SET status=? WHERE id=?",
                             (str(status), todo_id))
            if remind_at is not None:
                conn.execute("UPDATE project_todos SET remind_at=? WHERE id=?",
                             (str(remind_at).strip(), todo_id))
            if due_date is not None:
                conn.execute("UPDATE project_todos SET due_date=? WHERE id=?",
                             (str(due_date).strip(), todo_id))
            if assignee is not None:
                conn.execute("UPDATE project_todos SET assignee=? WHERE id=?",
                             (str(assignee).strip(), todo_id))

    def delete_project_todo(self, todo_id):
        with self.get_conn() as conn:
            conn.execute("DELETE FROM project_todos WHERE id=?", (todo_id,))

    # ==================== 审计日志 ====================
    def add_audit_log(self, project_name, action, detail="", username=""):
        try:
            with self.get_conn() as conn:
                conn.execute(
                    "INSERT INTO audit_logs(project_name, action, detail, username) VALUES(?,?,?,?)",
                    (project_name, action, detail, username))
        except Exception:
            pass

    def get_audit_logs(self, project_name=None, limit=100):
        try:
            with self.get_conn() as conn:
                if project_name:
                    rows = conn.execute(
                        "SELECT * FROM audit_logs WHERE project_name=? ORDER BY created_at DESC, id DESC LIMIT ?",
                        (project_name, limit)).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM audit_logs ORDER BY created_at DESC, id DESC LIMIT ?",
                        (limit,)).fetchall()
                return [dict(r) for r in rows]
        except Exception:
            return []

    def prune_logs(self, keep_days=90):
        """清理超过 keep_days 的日志表记录，防止 DB 无限膨胀。
        返回被清理的总行数。表：
          - delivery_logs（交付记录，量大）
          - sync_logs（同步日志）
          - audit_logs（审计日志）
        deliver_runs / qa_runs 保留（可能有进行中任务），不做清理。
        """
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d %H:%M:%S")
        total = 0
        tables = ["delivery_logs", "sync_logs", "audit_logs"]
        try:
            with self.get_conn() as conn:
                for t in tables:
                    try:
                        keep = {"audit_logs": self._REVIEW_EVENT + " OR action='质检退回'",
                                "sync_logs": "(action='初版交付完成' AND status='success')"}.get(t)
                        condition = " AND NOT COALESCE(" + keep + ",0)" if keep else ""
                        cur = conn.execute(
                            "DELETE FROM %s WHERE created_at < ?" % t + condition, (cutoff,))
                        total += cur.rowcount
                    except Exception:
                        pass
            return total
        except Exception:
            return 0


db = Database()


def init_db(db_path):
    global db
    db = Database(db_path)
    return db
