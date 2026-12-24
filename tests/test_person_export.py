"""个人集数导出：隔离数据，禁止写真实桌面。"""
from io import BytesIO
from types import SimpleNamespace

from flask import Flask
from openpyxl import load_workbook
import pytest

import commission
import commission_custom
import commission_service
import person_export


URL = "/api/commission/person_cards/export"
MONTH = "2026-12"


@pytest.fixture
def roster(monkeypatch):
    projects = [
        dict(name="在剪", project_month=MONTH, custom_status="剪辑中", episode_plan={"1": "甲", "2": "乙", "3": "丙"}),
        dict(name="修改", project_month=MONTH, custom_status="修改中", episode_plan={"1": "甲", "2": "甲", "3": "丙"}),
        dict(name="送审", project_month=MONTH, custom_status="审核中", episode_plan={"1": "乙"}),
        dict(name="已交", project_month=MONTH, custom_status="已完成", episode_plan={"1": "丁", "2": "丁"}),
        dict(name="上月", project_month="2026-11", custom_status="已完成", episode_plan={"1": "甲"}),
    ]
    db = SimpleNamespace(get_all_projects=lambda: projects)
    roles = {"甲": "一卡剪辑", "乙": "二卡剪辑", "丙": "剪辑组长", "丁": "一卡剪辑"}
    monkeypatch.setattr(commission_service, "load_config", lambda *a, **k: (roles, {}, {}))
    custom = {"甲": [{"name": "在剪", "episodes": 3, "commission": 50}, {"name": "在剪", "episodes": 1}],
              "乙": [{"name": "在剪", "episodes": 2}]}
    monkeypatch.setattr(commission_custom, "load_custom_projects", lambda m: custom if m == MONTH else {})
    app = Flask(__name__)
    commission.register_routes(app, db)
    return app.test_client(), projects


def post(client, **opts):
    return client.post(URL, json={"month": MONTH, **opts})


def test_default_filter_only_in_export_and_same_name_custom_project(roster):
    client, _ = roster
    original = client.get("/api/commission/person_cards?month=" + MONTH).get_json()
    result = post(client).get_json()
    assert result["excluded"] == ["project:在剪"]
    assert result["total"] == 11 and result["removed"] == 2
    assert result["text"] == "卡前\n甲-6\n丁-2\n\n卡后\n乙-3"
    assert {p["key"]: p["episodes"] for p in result["projects"]} == {
        "project:在剪": 2, "project:已交": 2, "project:送审": 1, "project:修改": 2, "custom:在剪": 6}
    result = post(client, excluded=["custom:在剪", "project:已交"]).get_json()
    assert result["text"] == "卡前\n甲-3\n\n卡后\n乙-2"
    assert result["people"] == 2 and result["removed"] == 8
    result = post(client, excluded=[], include_leader=True).get_json()
    assert result["text"] == "组长\n丙-2\n\n卡前\n甲-7\n丁-2\n\n卡后\n乙-4"
    assert result["total"] == sum(c["annual_total"] for c in original["cards"])
    assert client.get("/api/commission/person_cards?month=" + MONTH).get_json() == original


def test_default_uses_current_status_not_old_delivery_or_approval(roster):
    client, projects = roster
    projects[0]["last_delivered_at"] = "2026-12-22"
    assert post(client).get_json()["excluded"] == ["project:在剪"]
    projects[0]["custom_status"] = "审核中"
    assert post(client).get_json()["excluded"] == []
    assert post(client, month="2026-11").get_json()["text"] == "卡前\n甲-1"


def test_empty_unknown_or_stale_previews_do_not_save(roster):
    client, projects = roster
    initial = post(client).get_json()
    ids = [p["key"] for p in initial["projects"]]
    blank = post(client, excluded=ids).get_json()
    assert blank["text"] == "" and blank["people"] == blank["total"] == 0
    assert post(client, format="png", version=blank["version"], excluded=ids).status_code == 400
    for opts in (dict(month="../2026-12"), dict(month="2026-13"), dict(excluded="项目"), dict(excluded=["project:上月"]),
                 dict(format="csv"), dict(include_leader="false")):
        assert post(client, **opts).status_code == 400
    projects[1]["episode_plan"]["4"] = "乙"
    assert post(client, format="xlsx", version=initial["version"]).status_code == 409


def test_download_matches_the_preview_after_manual_exclusion(roster):
    client, _ = roster
    excluded = ["project:在剪", "custom:在剪"]
    data = post(client, excluded=excluded).get_json()
    args = dict(excluded=excluded, version=data["version"])
    response = post(client, format="xlsx", **args)
    assert response.status_code == 200 and "attachment" in response.headers["Content-Disposition"]
    # Waitress 的 WSGI 响应头只接受 Latin-1，中文名必须使用 RFC 5987 编码。
    from urllib.parse import unquote
    header = response.headers["Content-Disposition"]
    assert header.isascii() and "filename*=UTF-8''" in header
    assert "个人集数明细-2026-12.xlsx" in unquote(header)
    sheet = load_workbook(BytesIO(response.data)).active
    assert {name: eps for name, eps in sheet.values if type(eps) is int} == {"甲": 2, "丁": 2, "乙": 1}
    assert sum(v for _, v in sheet.values if type(v) is int) == data["total"]
    assert client.post(URL, json=dict(month=MONTH, format="xlsx", desktop=True, **args),
                       environ_base={"REMOTE_ADDR": "192.0.2.5"}).status_code == 403


def test_desktop_never_overwrites_a_file(roster, tmp_path, monkeypatch):
    client, _ = roster
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    monkeypatch.setattr(person_export.Path, "home", lambda: tmp_path)
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    previous = desktop / ("个人集数明细-" + MONTH + ".xlsx")
    previous.write_bytes(b"keep")
    data = post(client).get_json()
    result = post(client, version=data["version"], format="xlsx", desktop=True, dir="D:/ignored")
    assert result.status_code == 200
    assert result.get_json()["filename"] == previous.stem + " (2).xlsx"
    assert (desktop / result.get_json()["filename"]).read_bytes().startswith(b"PK")
    assert previous.read_bytes() == b"keep"


def test_leader_is_first_in_preview_text_excel_and_image_data(roster, monkeypatch):
    import person_sheet
    client, _ = roster
    view = post(client, include_leader=True).get_json()
    assert [group["label"] for group in view["groups"]] == ["组长", "卡前", "卡后"]
    assert view["text"].startswith("组长\n丙-1\n\n卡前\n")
    opts = dict(include_leader=True, version=view["version"])
    payload = post(client, format="xlsx", **opts).data
    sheet = load_workbook(BytesIO(payload)).active
    assert list(sheet.values)[1:3] == [("组长", None), ("丙", 1)]
    captured = []
    monkeypatch.setattr(person_sheet, "render_sheet",
                        lambda month, groups, fmt: captured.append(groups) or b"test-png")
    assert post(client, format="png", **opts).data == b"test-png"
    assert captured == [view["groups"]]


@pytest.mark.parametrize("blocked", [False, True])
def test_desktop_png_clipboard_is_best_effort_and_never_remote(roster, tmp_path, monkeypatch, blocked):
    import person_sheet
    client, _ = roster
    monkeypatch.setenv("DRAMA_DESKTOP", "1")
    monkeypatch.setattr(person_export.Path, "home", lambda: tmp_path)
    (tmp_path / "Desktop").mkdir()
    attempts = []

    def copy(data):
        attempts.append(data)
        if blocked:
            raise PermissionError("clipboard busy")

    monkeypatch.setattr(person_export, "_copy_png", copy)
    monkeypatch.setattr(person_sheet, "render_sheet", lambda *args: b"rendered data")
    opts = dict(version=post(client).get_json()["version"])
    assert post(client, format="png", **opts).data == b"rendered data"
    assert post(client, format="xlsx", desktop=True, **opts).status_code == 200
    assert not attempts
    saved = post(client, format="png", desktop=True, **opts).get_json()
    assert saved["ok"] and saved["copied"] == (not blocked)
    assert attempts == [b"rendered data"]
    assert (tmp_path / "Desktop" / saved["filename"]).read_bytes() == attempts[0]


def test_clipboard_retry_and_close_without_accessing_real_clipboard(monkeypatch):
    from unittest.mock import Mock, call

    monkeypatch.setattr(person_export.time, "sleep", lambda delay: None)
    clip = Mock(CF_DIB=8)
    clip.OpenClipboard.side_effect = [OSError("busy"), None]
    clip.RegisterClipboardFormat.return_value = 99
    person_export._put_image(clip, 123, b"png", b"dib")
    assert clip.OpenClipboard.call_count == 2
    clip.EmptyClipboard.assert_called_once()
    assert clip.SetClipboardData.call_args_list == [call(8, b"dib"), call(99, b"png")]
    clip.CloseClipboard.assert_called_once()

    clip = Mock(CF_DIB=8)
    clip.OpenClipboard.side_effect = OSError("busy")
    with pytest.raises(OSError):
        person_export._put_image(clip, 123, b"png", b"dib")
    clip.EmptyClipboard.assert_not_called()
    clip.CloseClipboard.assert_not_called()
    clip.OpenClipboard.side_effect = None
    clip.SetClipboardData.side_effect = OSError("write failed")
    with pytest.raises(OSError):
        person_export._put_image(clip, 123, b"png", b"dib")
    clip.CloseClipboard.assert_called_once()
