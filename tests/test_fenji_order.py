"""分集导出的顺序、局部更新和目标表回读。只操作内存工作簿与临时文件。"""
from datetime import datetime
from io import BytesIO

import openpyxl
import pytest

import fenji_exporter as exporter


ASSIGN = [
    {"person": "丙", "range": "12-14，10"},
    {"person": "甲", "range": "20-22；1-2 + 8"},
    {"person": "乙", "range": "15、3-7"},
]
EXPECTED = ["甲：1-2,8,20-22", "乙：3-7,15", "丙：10,12-14"]
DELIVERY = datetime(2026, 12, 14, 12, 30)


def _book(*, trailing_note=False):
    book = openpyxl.Workbook()
    ws = book.active
    ws.merge_cells("A1:F1")
    ws["A1"] = "十二月份"
    ws.append(["项目", "路径", "剪辑师：集数", "时间", "状态", "备注"])
    ws.append(["目标", "原路径", "旧甲：2", DELIVERY, "原状态", "保留备注"])
    ws.append([None, None, "旧乙：1", None, None, "额外备注" if trailing_note else None])
    ws.append(["其他", "其他路径", "旧丙: 7，5", "明天", "其他状态", "=12+3"])
    ws.append([None, None, "旧丁：1-3", None, None, "其他备注"])
    for col in "ABDE":
        ws.merge_cells(f"{col}3:{col}4")
        ws.merge_cells(f"{col}5:{col}6")
    ws["B5"].hyperlink = "#说明!A1"
    ws.row_dimensions[5].height = 41
    ws["C5"].font = openpyxl.styles.Font(bold=True)
    ws.append(["未合并", None, "最后：1", None, None, "末行不能被覆盖"])
    book.create_sheet("说明")["A1"] = "保留"
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def _check_other_projects(ws, first):
    assert ws.parent["说明"]["A1"].value == "保留"
    assert ws["A1"].value == "十二月份" and "A1:F1" in ws.merged_cells
    assert ws["C2"].value == "剪辑师：集数"
    assert ws["F3"].value == "保留备注"
    assert ws.row_dimensions[first].height == 41
    assert ws[f"C{first}"].font.bold
    assert ws[f"B{first}"].hyperlink.target == "#说明!A1"
    for col in "ABDE":
        assert f"{col}{first}:{col}{first + 1}" in ws.merged_cells
    assert list(ws.iter_rows(min_row=first, max_row=first + 2, values_only=True)) == [
        ("其他", "其他路径", "旧丙: 7，5", "明天", "其他状态", "=12+3"),
        (None, None, "旧丁：1-3", None, None, "其他备注"),
        ("未合并", None, "最后：1", None, None, "末行不能被覆盖"),
    ]


def test_dict_order_ignores_invalid_keys_and_preserves_segments():
    plan = {"9": "丙", 11: "甲", "2": "乙", 5: "甲", 1: "甲", 3: "乙", 10: "丙",
            "坏": "坏", None: "空", 0: "零", -1: "负", 1.5: "小数", "8": " "}
    assert exporter.assign_dict_to_list(plan) == [
        {"person": "甲", "range": "1,5,11"},
        {"person": "乙", "range": "2-3"},
        {"person": "丙", "range": "9-10"},
    ]
    assert exporter.assign_dict_to_list({"bad": "空", 0: "甲"}) == []


@pytest.mark.parametrize("upsert", [False, True])
def test_append_sorts_new_project_only(upsert):
    rows = [dict(r) for r in ASSIGN]
    if upsert:
        data, updated = exporter.export_upsert(_book(), "新增", "路径", rows)
        assert not updated
    else:
        data = exporter.export_from_template(_book(), "新增", "路径", rows)
    ws = openpyxl.load_workbook(BytesIO(data)).active
    assert rows == ASSIGN
    _check_other_projects(ws, 5)
    assert ws["A8"].value == "新增"
    assert [ws[f"C{r}"].value for r in range(8, 11)] == EXPECTED


@pytest.mark.parametrize("commission", [False, True])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_update_preserves_other_blocks_and_metadata(tmp_path, commission, count):
    rows = ASSIGN[:count]
    if commission:
        path = tmp_path / "目标.xlsx"
        path.write_bytes(_book())
        ok, message = exporter.update_project_assign_in_file(path, "目标", rows)
        assert ok, message
        ws = openpyxl.load_workbook(path).active
        assert (ws["B3"].value, ws["E3"].value) == ("原路径", "原状态")
    else:
        data, updated = exporter.export_upsert(_book(), "目标", "新路径", rows)
        assert updated
        ws = openpyxl.load_workbook(BytesIO(data)).active
        assert (ws["B3"].value, ws["E3"].value) == ("新路径", "已分集")
    assert ws["D3"].value == DELIVERY
    _check_other_projects(ws, 3 + count)
    expected = [v for v in EXPECTED if v[0] in {r["person"] for r in rows}]
    assert [ws[f"C{r}"].value for r in range(3, 3 + count)] == expected


def test_shrink_preserves_manual_note_and_clears_stale_assignment():
    data, updated = exporter.export_upsert(_book(trailing_note=True), "目标", "新路径", ASSIGN[:1])
    ws = openpyxl.load_workbook(BytesIO(data)).active
    assert updated and ws["F4"].value == "额外备注"
    assert ws["C3"].value == EXPECTED[-1] and ws["C4"].value is None
    _check_other_projects(ws, 5)


def test_writeback_refuses_empty_missing_and_concurrent_update(tmp_path, monkeypatch):
    path = tmp_path / "目标.xlsx"
    data = _book()
    path.write_bytes(data)
    for name, rows in [("目标", []), ("不存在", ASSIGN), ("目标", [{"person": "甲", "range": ""}])]:
        assert not exporter.update_project_assign_in_file(path, name, rows)[0]
        assert path.read_bytes() == data
    original = exporter._replace_workbook

    def concurrent(*args):
        path.write_bytes(b"newer")
        original(*args)

    monkeypatch.setattr(exporter, "_replace_workbook", concurrent)
    assert not exporter.update_project_assign_in_file(path, "目标", ASSIGN)[0]
    assert path.read_bytes() == b"newer"
    assert list(tmp_path.iterdir()) == [path]


def test_sync_reads_first_assignment_and_single_person(tmp_path, tmp_db):
    from features import sync_episode_plan_from_target

    data, _ = exporter.export_upsert(_book(), "目标", "路径", ASSIGN)
    path = tmp_path / "回读.xlsx"
    path.write_bytes(data)
    for name in ("目标", "未合并"):
        tmp_db.upsert_project(name, "", "")
    sync_episode_plan_from_target(path, tmp_db, clear_stale=False)
    plan = tmp_db.get_episode_plan("目标")
    assert plan["1"] == plan["8"] == plan["22"] == "甲"
    assert plan["7"] == "乙" and plan["12"] == "丙"
    assert tmp_db.get_editor_workload("目标") == {"甲": 6, "乙": 6, "丙": 4}
    assert tmp_db.get_episode_plan("未合并") == {"1": "最后"}


def test_multiple_entries_for_person_are_kept_together():
    assert exporter.ordered_assignments([
        {"person": "乙", "range": "10"},
        {"person": "甲", "range": "11-13"},
        {"person": "甲", "range": "1,6-8"},
    ]) == [{"person": "甲", "range": "1,6-8,11-13"}, {"person": "乙", "range": "10"}]


def test_manual_text_after_unmerged_project_is_preserved():
    wb = openpyxl.load_workbook(BytesIO(_book()))
    wb.active["C8"] = "手工备注"
    buf = BytesIO()
    wb.save(buf)
    data, updated = exporter.export_upsert(buf.getvalue(), "未合并", "路径", ASSIGN[:1])
    ws = openpyxl.load_workbook(BytesIO(data)).active
    assert updated and ws["C7"].value == EXPECTED[-1]
    assert ws["C8"].value == "手工备注"
