"""Reader protocol uses stdin only. Tests never navigate to a real review."""
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from fm_reader import read_share

LINK = "https://mdl.ink/testShare"


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js")
def test_pagination():
    subprocess.run(["node", str(Path(__file__).with_name("fm_pagination_checks.js"))],
                   check=True, timeout=15)


def test_bad_urls_and_cancel_do_not_launch(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("不应打开页面"))
    for link in ("https://else.invalid/x", LINK + "/../p", "正文 " + LINK, LINK + " " + LINK):
        with pytest.raises(ValueError):
            read_share(link)
    with pytest.raises(InterruptedError):
        read_share(LINK, cancelled=lambda: True)


def test_progress_and_result_pipe(monkeypatch):
    events = []
    records = [{"name": "EP1.mp4", "state": "pending"}]
    messages = [
        {"kind": "progress", "text": "读取目录  55 / 99"},
        {"kind": "result", "files": records},
    ]

    class Child:
        def __init__(self, args, **kw):
            assert LINK not in str(args) and not kw.get("shell")
            self.stdout = io.BytesIO(b"".join((json.dumps(m) + "\n").encode() for m in messages))
            self.stdin = io.BytesIO()

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

        def terminate(self):
            pass

    monkeypatch.setattr(subprocess, "Popen", Child)
    assert read_share(LINK, progress=events.append) == records
    assert events == ["读取目录  55 / 99"]
    messages[:] = [{"kind": "snapshot", "files": records}]
    with pytest.raises(ValueError, match="中断"):
        read_share(LINK)
    messages[:] = [{"kind": "error", "text": "分享已失效或没有查看权限，请核对链接。"}]
    with pytest.raises(ValueError, match="分享已失效"):
        read_share(LINK)
