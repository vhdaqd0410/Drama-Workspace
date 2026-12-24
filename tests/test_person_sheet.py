"""仅使用虚构人员，表格在内存中生成并回读。"""
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from PIL import Image, ImageDraw
import pytest

import person_sheet


def group(label, rows):
    return {"label": label, "rows": [
        {"name": name, "role": label, "episodes": count} for name, count in rows]}


def sample():
    return [
        group("卡前", [("林知夏", 156), ("陈沐言", 141), ("苏予安", 132), ("周辰", 121),
                     ("陆星遥", 116), ("罗晴", 103), ("沈竹青", 98)]),
        group("卡后", [("顾澄", 173), ("何念秋", 162), ("温如月", 150), ("夏远航", 139),
                     ("齐云", 128), ("宋冬雪", 124), ("杨嘉树", 107), ("江以宁", 96)]),
    ]


def test_excel_two_columns_preserve_order_and_do_not_double_count():
    groups = [group("卡后", [("=1+1", 0), ("甲", 1234567)]),
              group("组长", [("甲", 2)]), group("卡前", [("乙", 301)])]
    data = person_sheet.render_sheet("2026-02", groups, "xlsx")
    book = load_workbook(BytesIO(data))
    sheet = book.active
    assert "2026-02" in sheet.title
    assert list(sheet.values) == [
        ("姓名", "总集数"), ("卡后", None), ("=1+1", 0), ("甲", 1234567),
        ("组长", None), ("甲", 2), ("卡前", None), ("乙", 301)]
    assert sheet["A3"].data_type == "s"
    counts = [cell.value for cell in sheet["B"][1:] if cell.value is not None]
    assert all(type(n) is int for n in counts) and sum(counts) == 1234870
    assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == "A1:B8"
    assert len({sheet[key].fill.fgColor.rgb for key in ("A2", "A5", "A7")}) == 3


@pytest.fixture
def drawn(monkeypatch):
    if not any(Path(path).is_file() for path, _ in person_sheet._FONT_PAIRS):
        pytest.skip("运行环境无受支持的中文字体")
    original = ImageDraw.ImageDraw.text
    text_boxes = []

    def record(self, xy, text, *args, **kwargs):
        text_boxes.append((text, self.textbbox(xy, text, font=kwargs["font"])))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return text_boxes


def test_png_single_role_heading_then_aligned_names_and_counts(drawn):
    groups = sample()
    data = person_sheet.render_sheet("2026-12", groups, "png")
    image = Image.open(BytesIO(data))
    assert image.format == "PNG" and image.height > image.width >= 1000
    image.verify()
    texts = [text for text, _ in drawn]
    assert "2026年12月" in texts and "15" in texts and "1,946" in texts
    assert texts.count("卡前") == texts.count("卡后") == 1
    assert texts.index("卡前") < texts.index("卡后")
    for item in groups:
        start = texts.index(item["label"]) + 2
        for i, row in enumerate(item["rows"]):
            (name, left), (count, right) = drawn[start + i * 2:start + i * 2 + 2]
            assert name == row["name"] and count == str(row["episodes"])
            assert left[2] < right[0] and abs(left[1] + left[3] - right[1] - right[3]) <= 2


def test_png_long_labels_and_names_stay_in_bounds(drawn):
    title, name = "外部参与人员" * 5, "测试姓名" * 14
    groups = [group(title, [(name, 1234567890123)]), group("组长", [("甲", 0)])]
    image = Image.open(BytesIO(person_sheet.render_sheet("2026-11", groups, "png")))
    for _, (x1, y1, x2, y2) in drawn:
        assert 0 <= x1 < x2 < image.width and 0 <= y1 < y2 < image.height
    text = "".join(value for value, _ in drawn)
    assert name in text and title in text and "1,234,567,890,123" in text


def test_png_rejects_missing_font_but_excel_still_works(monkeypatch):
    monkeypatch.setattr(person_sheet, "_FONT_PAIRS", [])
    with pytest.raises(RuntimeError, match="中文字体"):
        person_sheet.render_sheet("2026-12", sample(), "png")
    assert person_sheet.render_sheet("2026-12", sample(), "xlsx").startswith(b"PK")


@pytest.mark.parametrize("month,groups,fmt", [
    ("2026-13", sample(), "xlsx"), ("2026-01", [group("卡前", [])], "png"),
    ("2026-12", [group("卡后", [("乙", -1)])], "png"), ("2026-12", sample(), "csv"),
])
def test_render_rejects_invalid_requests(month, groups, fmt):
    with pytest.raises(ValueError):
        person_sheet.render_sheet(month, groups, fmt)
