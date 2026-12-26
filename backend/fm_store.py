"""分秒帧两个独立的本地文件共用原子写入。旧上传地址表仍保留原有格式。"""
import json
import os
import re
from pathlib import Path
from threading import RLock
from urllib.parse import unquote, urlsplit
from uuid import uuid4


def write_json(path, data):
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def is_upload_url(url):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
        path = unquote(parts.path).lower().replace("\\", "/")
        return bool(parts.scheme == "https" and
                    re.fullmatch(r"(?:[a-z0-9-]+\.)*mediatrack\.cn(?::443)?", parts.netloc, re.I) and
                    "reviews" not in path.split("/"))
    except ValueError:
        return False


class UploadStorageError(Exception):
    pass


class UploadLinks:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = RLock()

    def load(self):
        with self._lock:
            try:
                doc = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if not isinstance(doc, dict) or not all(isinstance(item, str) for item in doc.values()):
                    raise ValueError
            except FileNotFoundError:
                return {}
            except (OSError, ValueError, RecursionError) as exc:
                raise UploadStorageError("上传地址记录无法读取，已保留原文件，请检查本地备份") from exc
            return doc

    def target(self, name):
        url = (self.load().get(name) or "").strip() or "https://app.mediatrack.cn/"
        if not is_upload_url(url):
            raise UploadStorageError("请先在分秒帧清单中检查上传项目页地址")
        return url

    def update(self, name, url):
        with self._lock:
            links = self.load()
            if url is None:
                if name not in links:
                    return
                links.pop(name)
            else:
                links[name] = url
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                write_json(self.path, links)
            except OSError as exc:
                raise UploadStorageError("上传地址保存失败，已保留原文件，请检查本地存储") from exc
