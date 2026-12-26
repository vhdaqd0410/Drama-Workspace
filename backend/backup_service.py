"""在线一致性快照。仅发布验证后的独立副本，不覆盖正在使用的数据库。"""
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger("backup")
_BASE = Path(__file__).resolve().parents[1]
BACKUP_DIR = _BASE / "data" / "backups"
MAX_BACKUPS = 7
_LOCK = threading.RLock()
_timer = None
_NAME = re.compile(r"archive-[0-9A-Za-z_-]+\.db")
_TABLES = ("projects", "revisions", "revision_links", "project_todos",
           "qa_runs", "sync_logs", "delivery_logs", "audit_logs")


def _read_only(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro",
                           uri=True, timeout=5)


def _counts(c):
    tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "projects" not in tables:
        raise ValueError("未找到工作台项目表")
    return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in _TABLES if t in tables}


def _validate(path):
    with closing(_read_only(path)) as c:
        if c.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("备份完整性检查未通过")
        return _counts(c)


def _snapshot(source, target):
    with closing(_read_only(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.execute("BEGIN")
        expected = _counts(src)
        deadline = time.monotonic() + 120

        def check_timeout(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError("数据库快照超时")

        src.backup(dst, pages=256, progress=check_timeout, sleep=0.1)
        src.rollback()
        dst.execute("PRAGMA journal_mode=DELETE")
    if _validate(target) != expected:
        raise ValueError("备份与源库记录数不一致")
    return expected


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _info(path):
    st = path.stat()
    return dict(name=path.name, size=st.st_size,
                mtime=datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"))


def list_backups():
    root = Path(BACKUP_DIR)
    if not root.is_dir():
        return []
    return sorted((_info(p) for p in root.iterdir()
                   if _NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()),
                  key=lambda b: b["mtime"], reverse=True)


def _files():
    for rel in ("backend/config.yaml", "data/config.json", "data/revision_auth.json",
                "data/commission_custom.json", "data/fenmiaozhen_links.json", "data/fm_reviews.json",
                "data/notify_sound.json", "plugins/commission/config.json"):
        yield rel, _BASE / rel


def _verify_bundle(path):
    extras = path.with_suffix(".extra")
    if extras.exists() or re.fullmatch(r"archive-(?:manual|auto|pre)-\d+-\d+-[a-f0-9]{12}\.db", path.name):
        manifest = json.loads((extras / "manifest.json").read_text(encoding="utf-8"))
        if _digest(path) != manifest["sha256"]:
            raise ValueError("备份文件校验值不匹配")
        for rel, digest in manifest["files"].items():
            if rel not in dict(_files()) or _digest(extras / rel) != digest:
                raise ValueError("附属文件校验失败")


def _publish_new(source, target):
    """Windows 上新写入的目录可能暂时被占用。仍只允许发布到新名称。"""
    for delay in (0.04, 0.10, 0.25, 0.50, None):
        if os.path.lexists(target):
            raise FileExistsError(str(target))
        try:
            source.rename(target)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def backup_now(db_path, kind="manual"):
    if kind not in ("manual", "auto", "pre"):
        raise ValueError("无效备份类型")
    with _LOCK:
        root = Path(BACKUP_DIR)
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        name = f"archive-{kind}-{stamp}-{uuid4().hex[:12]}.db"
        dest = root / name
        with tempfile.TemporaryDirectory(dir=root) as scratch:
            tmp = Path(scratch) / name
            counts = _snapshot(Path(db_path), tmp)
            extra = tmp.with_suffix(".extra")
            extra.mkdir()
            files = {}
            for rel, source in _files():
                if not source.exists():
                    continue
                out = extra / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, out)
                files[rel] = _digest(out)
                if _digest(source) != files[rel]:
                    raise ValueError("备份时配置有变更，请重试")
            manifest = dict(sha256=_digest(tmp), counts=counts, files=files)
            (extra / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            _publish_new(extra, dest.with_suffix(".extra"))
            _publish_new(tmp, dest)
        return dict(_info(dest), counts=counts)


def stage_restore(db_path, name):
    """历史副本先校验，当前库再做保护快照。恢复候选库独立保存。"""
    with _LOCK:
        root = Path(BACKUP_DIR).resolve()
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("无效备份名")
        src = root / name
        if src.is_symlink() or not src.is_file() or src.resolve().parent != root:
            raise ValueError("备份不存在或路径不安全")
        _verify_bundle(src)
        _validate(src)
        safety = backup_now(db_path, "pre")
        target = root / "recovery"
        target.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            work = Path(tmp) / "candidate.db"
            counts = _snapshot(src, work)
            candidate = target / (uuid4().hex + ".db")
            _publish_new(work, candidate)
        return dict(candidate=candidate.name, counts=counts, safety=safety["name"])


def _daily(db_path):
    with _LOCK:
        today = datetime.now().strftime("%Y%m%d")
        root = Path(BACKUP_DIR)
        for path in root.glob(f"archive-auto-{today}-*.db"):
            try:
                _verify_bundle(path)
                _validate(path)
                return
            except Exception:
                logger.exception("现有自动备份未通过校验")
        backup_now(db_path, "auto")
        # 只轮转本版本创建且可校验的自动快照。保留旧格式、手动及恢复前快照。
        auto = sorted((p for p in root.glob("archive-auto-*.db")
                       if re.fullmatch(r"archive-auto-\d{8}-\d{12}-[a-f0-9]{12}\.db", p.name)
                       and not p.is_symlink()), reverse=True)
        for old in auto[MAX_BACKUPS:]:
            extra = old.with_suffix(".extra")
            if extra.is_symlink() or extra.resolve().parent != root.resolve():
                continue
            _verify_bundle(old)
            # 只删除清单中的文件，遇到用户新增内容时保留它。
            meta = extra / "manifest.json"
            names = json.loads(meta.read_text(encoding="utf-8"))["files"]
            if any((extra / rel).resolve() != extra.resolve() / rel for rel in names):
                continue
            old.unlink()
            for rel in names:
                (extra / rel).unlink()
            meta.unlink()
            for folder in (extra / "plugins/commission", extra / "plugins", extra / "backend", extra / "data"):
                if folder.is_dir() and folder.resolve() == folder.absolute() and not any(folder.iterdir()):
                    folder.rmdir()
            if not any(extra.iterdir()):
                extra.rmdir()


def start_scheduler(db_path):
    global _timer
    def loop():
        while True:
            time.sleep(60)
            try:
                _daily(db_path)
            except Exception:
                logger.exception("定时备份失败")
            time.sleep(6 * 3600 - 60)
    with _LOCK:
        if _timer is None:
            _timer = threading.Thread(target=loop, daemon=True)
            _timer.start()
