"""在隔离环境执行原生窗口动作函数，不启动桌面实例、资源管理器或剪贴板。"""
import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def desktop(tmp_path):
    src = (Path(__file__).parents[1] / "main_desktop.py").read_text(encoding="utf-8")
    node = next(fn for fn in ast.parse(src).body if getattr(fn, "name", "") == "_open_review_folder")
    root = tmp_path / "data"
    root.mkdir()
    scope = dict(os=os, BASE_DIR=str(tmp_path), _open_fm_window=Mock(return_value=(True, "")),
                 _set_clipboard=Mock(return_value=True), subprocess=SimpleNamespace(Popen=Mock()))
    exec(compile(ast.Module(body=[node], type_ignores=[]), "main_desktop.py", "exec"), scope)
    return scope


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
@pytest.mark.parametrize("upload", [True, False])
def test_only_open_the_bound_folder_and_keep_upload_url(tmp_path, upload, encoding):
    env = desktop(tmp_path)
    saved = tmp_path / "data" / "fenmiaozhen_links.json"
    url = "https://app.mediatrack.cn/projects/test"
    saved.write_text(json.dumps({"demo": url}), encoding=encoding)
    folder = tmp_path / "1226二次修改"
    folder.mkdir()
    env["_open_review_folder"]("demo", str(folder), upload)
    env["subprocess"].Popen.assert_called_once_with(["explorer", str(folder)])
    if upload:
        env["_set_clipboard"].assert_called_once_with(str(folder))
        env["_open_fm_window"].assert_called_once_with(url, "分秒帧 - demo", "demo")
    else:
        env["_set_clipboard"].assert_not_called()
        env["_open_fm_window"].assert_not_called()
    assert json.loads(saved.read_text(encoding=encoding)) == {"demo": url}
