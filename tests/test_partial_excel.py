"""用临时模板导出并回读工作台提成表，覆盖项目范围与组长组奖。"""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook

import commission_custom
import commission_report as report
import commission_service as service


@pytest.fixture
def export(tmp_path, monkeypatch):
    cfg = {
        "人员角色": {"甲": "一卡剪辑", "乙": "一卡剪辑", "丙": "一卡剪辑"},
        "人员排序": ["甲", "乙", "丙"],
        "小组": {"一组": {"组长": "甲", "成员": ["乙"]},
                 "二组": {"组长": "丙", "成员": ["丙"]}},
        "rules": {},
    }
    # 独立加载插件，避免污染其他测试的 sys.path、插件全局状态和配置。
    monkeypatch.setitem(sys.modules, "config_loader", SimpleNamespace(
        load_config=lambda path: SimpleNamespace(to_dict=lambda: cfg)))
    spec = importlib.util.spec_from_file_location(
        "excel_test_plugin", Path(report._PLUGIN_SRC) / "generate_commission.py")
    gc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gc)
    monkeypatch.setattr(report, "_plugin_module", lambda: gc)
    monkeypatch.setattr(report, "_PLUGIN_DIR", str(tmp_path))
    monkeypatch.setattr(report, "_load_resigned_members", lambda db: {})
    cfg_path = tmp_path / "config.json"
    monkeypatch.setattr(service, "_PLUGIN_CFG", str(cfg_path))
    (tmp_path / "data").mkdir()
    template = Workbook()
    template.active.title = "Sheet1"
    template.active["B1"] = "2026年12月提成表"
    template.save(tmp_path / "data" / "AI后期剪辑提成一组模板.xlsx")

    def run(projects, rate=100, custom=None):
        cfg["rules"]["剪辑组长"] = {"组内每部提成": rate, "每集单价": 20}
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        db = SimpleNamespace(get_all_projects=lambda: projects,
                             list_members=lambda: [{"name": "甲", "title": "组长"}])
        monkeypatch.setattr(commission_custom, "load_custom_projects", lambda month: custom)
        result = report.build_report("2026-12", output_dir=str(tmp_path), db=db)
        assert result["ok"], result
        book = load_workbook(result["path"])
        return result, book["Sheet1"], book["月度统计简报"]

    return run


def project(name, editor, count, limit=0, month="2026-12"):
    return {"name": name, "project_month": month, "due_date": "2026-12-01",
            "episode_plan": json.dumps({str(i + 1): editor for i in range(count)}),
            "leader_partial_episodes": limit}


def test_mixed_projects_without_leader_edits(export):
    # 30 集整剧仍全额。两个同编号项目、一个无编号项目分别计奖。
    normal = project("11001-整剧", "乙", 30)
    normal.pop("leader_partial_episodes")
    no_id = project("无编号", "乙", 11, 40)
    no_id.pop("due_date")
    result, sheet, summary = export([
        normal, project("11001-片段", "乙", 1, 30), no_id,
        project("上月", "乙", 5, 30, "2026-11"), project("未分集", "乙", 0, 40),
    ])
    assert result["projects"] == 3
    assert result["total_commission"] == 240
    assert sheet["B4"].value == "甲"
    assert sheet["M4"].value == "3/0"
    assert sheet["P4"].value == "0×20+1×100+2×50=200"
    assert sheet["R4"].value == 200
    assert "半提成2部" in sheet["T4"].value and "折合2部" in sheet["T4"].value
    assert all(sheet.cell(row, col).value is None for row in (4, 5, 6) for col in (11, 12))
    assert sheet["M7"].value == 42 and sheet["R7"].value == 40
    assert sheet["G4"].value == "整剧" and "半提成" not in sheet["G4"].number_format
    for row in (5, 8):
        c = sheet.cell(row, 7)
        assert c.value == "片段" and "前30集·组长半提成" in c.number_format
        assert c.fill.fgColor.rgb.endswith("FFEDD5")
    assert summary["D5"].value == "3部"
    by_title = {row[2]: row for row in summary.values if row[2] in ("整剧", "片段", "无编号")}
    assert by_title["整剧"][7] == "整剧 · 100元"
    assert by_title["片段"][7] == "前30集 · 半提成 · 50元"
    assert by_title["无编号"][7] == "前40集 · 半提成 · 50元"
    assert by_title["片段"][5] == 1
    assert next(row[7] for row in summary.values if row[0] == "合计") == 240


def test_leader_edits_odd_rate_and_custom(export):
    projects = [project("12001-前段", "甲", 2, 40), project("12002-别组", "丙", 40)]
    custom = {"甲": [{"name": "手工补录", "project_id": "99999",
                     "episodes": 5, "commission": 60}]}
    result, sheet, summary = export(projects, rate=101, custom=custom)
    assert result["projects"] == 2
    assert result["total_commission"] == 150.5
    assert sheet["L4"].value == 40
    assert sheet["M4"].value == "1/7"
    assert "1×50.5" in sheet["P4"].value
    assert sheet["R4"].value == 150.5
    assert "折合0.5部" in sheet["T4"].value
    assert next(row[7] for row in summary.values if row[2] == "前段").endswith("50.5元")
    assert next(row[7] for row in summary.values if row[2] == "别组").endswith("无组奖")


def test_clear_mark_and_change_rate_in_same_session(export):
    item = project("13001-短剧", "甲", 1, 30)
    _, sheet, _ = export([item])
    assert sheet["R4"].value == 70
    assert sheet.row_dimensions[4].height >= 40
    item["leader_partial_episodes"] = 0
    _, sheet, summary = export([item], rate=120)
    assert sheet["R4"].value == 140
    assert "半提成" not in sheet["G4"].number_format
    assert "半提成" not in sheet["T4"].value
    assert all(row[7] != "组长项目提成（每人）" for row in summary.values)
