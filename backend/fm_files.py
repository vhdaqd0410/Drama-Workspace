"""仅检查本轮组内修改目录的直系视频。目录不通时让上层明确标记失败。"""
import os
from pathlib import Path
import re
import stat
from functools import lru_cache
import time

from episode_number import REVIEW_VIDEO, review_episode

_TEMP = re.compile(r"(?:^|[._ -])(?:tmp|temp|part|partial|download|crdownload|临时)(?:[._ -]|$)", re.I)


@lru_cache(maxsize=1)
def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _closed_for_writes(path):
    """Windows 复制中 mtime 可能沿用原片日期。只读试开，拒绝已有写句柄并立即释放。"""
    if os.name != "nt":
        return True
    import ctypes
    kernel = _kernel()
    handle = kernel.CreateFileW(path, 0x80000000, 1 | 4, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        if ctypes.get_last_error() in (32, 33):
            return False
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)
    return True


def checked_folder(folder, group):
    """拒绝目录被替换、项目迁移或不再属于当前组盘的旧路径。"""
    if not group or not folder:
        raise ValueError("请先指定本轮修改文件夹")
    from deliver import _REVISION_FOLDER
    path = Path(folder)
    if not _REVISION_FOLDER.fullmatch(path.name) or not path.is_absolute():
        raise ValueError("无效的修改目录")
    root = Path(group).resolve(strict=True)
    real = path.resolve(strict=True)
    if not real.is_relative_to(root) or real == root or path.is_symlink() or not path.is_dir():
        raise ValueError("本轮修改文件夹不在当前组内项目中，请重新选择")
    return str(path)


def check_files(folder, group, expected, stable_seconds):
    path = checked_folder(folder, group)
    now = time.time()
    needed = set(expected)
    seen, received, writing, duplicates, extra = set(), set(), set(), set(), set()
    unrecognized = []
    with os.scandir(path) as entries:
        for entry in entries:
            name = entry.name
            if (not REVIEW_VIDEO.search(name) or name.startswith((".", "~")) or _TEMP.search(name)
                    or not entry.is_file(follow_symlinks=False)):
                continue
            info = entry.stat(follow_symlinks=False)
            flags = getattr(info, "st_file_attributes", 0)
            if flags & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_TEMPORARY):
                continue
            number = review_episode(name)
            if number is None:
                unrecognized.append(name)
            elif number not in needed:
                extra.add(number)
            elif number in seen:
                duplicates.add(number)
            elif (info.st_size <= 0 or now - info.st_mtime < stable_seconds
                  or not _closed_for_writes(entry.path)):
                writing.add(number)
            else:
                received.add(number)
            seen.add(number)
    return {"received": sorted(received - duplicates), "writing": sorted(writing - duplicates),
            "duplicates": sorted(duplicates), "extra": sorted(extra), "unrecognized": sorted(unrecognized)}
