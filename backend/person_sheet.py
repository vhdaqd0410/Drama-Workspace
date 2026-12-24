"""个人卡片的月度集数明细。只渲染传入的分组，不重排、不重新计算提成。"""
from functools import lru_cache
from io import BytesIO
import os
from pathlib import Path
import re


_COLUMNS = ("姓名", "总集数")
_ROLES = {
    "卡前": ("E6F0FF", "185FBF"),
    "卡后": ("DCF6ED", "057453"),
    "组长": ("FFF1CF", "945900"),
}
_INK = "182B45"
_BLUE = "215FC9"


def render_sheet(month, groups, fmt):
    """返回按岗位分组的 PNG 或 Excel 文件，每行仅展示姓名和整数集数。"""
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("请指定有效的报表月份")
    groups = [group for group in groups if group.get("rows")]
    if not groups:
        raise ValueError("没有可导出的个人集数记录")
    for group in groups:
        for row in group["rows"]:
            count = row.get("episodes")
            if type(count) is not int or count < 0:
                raise ValueError("总集数必须是非负整数")
            if not str(row.get("name") or "").strip():
                raise ValueError("请核对人员姓名")
    if fmt == "png":
        return _render_png(month, groups)
    if fmt == "xlsx":
        return _render_excel(month, groups)
    raise ValueError("仅支持 PNG 和 Excel 格式")


def _render_excel(month, groups):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    book = Workbook()
    sheet = book.active
    sheet.title = f"{month} 个人集数"
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:1"
    sheet.freeze_panes = "A2"
    for col, width in zip("AB", (36, 24)):
        sheet.column_dimensions[col].width = width
    sheet.append(_COLUMNS)
    sheet.row_dimensions[1].height = 34
    for cell in sheet[1]:
        cell.font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=12)
        cell.fill = PatternFill("solid", fgColor="243D61")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for group in groups:
        label = group.get("label") or ""
        if label:
            # 标题行的集数格留空，筛选和 SUM 均不会重复统计。
            bg, fg = _ROLES.get(label, ("E8EDF5", _INK))
            sheet.append((label, None))
            num = sheet.max_row
            sheet.row_dimensions[num].height = 31
            sheet.cell(num, 1).data_type = "s"
            for cell in sheet[num]:
                cell.font = Font(name="微软雅黑", size=12, bold=True, color=fg)
                cell.alignment = Alignment(horizontal="left", indent=2, vertical="center")
                cell.fill = PatternFill("solid", fgColor=bg)
        for index, row in enumerate(group["rows"]):
            sheet.append((str(row["name"]), row["episodes"]))
            num = sheet.max_row
            sheet.row_dimensions[num].height = 29
            name, count = sheet[num]
            # openpyxl 会将以等号开头的字符串自动识别成公式。
            name.data_type = "s"
            count.number_format = "#,##0"
            for cell in (name, count):
                cell.alignment = Alignment(horizontal="left" if cell is name else "right",
                                           indent=2, vertical="center", shrink_to_fit=True)
                cell.border = Border(bottom=Side(style="thin", color="E3EAF3"))
                cell.font = Font(name="微软雅黑", size=12, bold=cell is count, color=_INK)
                cell.fill = PatternFill("solid", fgColor="F5F8FC" if index % 2 else "FFFFFF")
    sheet.auto_filter.ref = f"A1:B{sheet.max_row}"
    out = BytesIO()
    book.save(out)
    return out.getvalue()


_WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONT_PAIRS = [
    (_WINDOWS_FONTS / "msyh.ttc", _WINDOWS_FONTS / "msyhbd.ttc"),
    (_WINDOWS_FONTS / "Noto Sans SC (TrueType).otf", _WINDOWS_FONTS / "Noto Sans SC Bold (TrueType).otf"),
    (_WINDOWS_FONTS / "Deng.ttf", _WINDOWS_FONTS / "Dengb.ttf"),
    (_WINDOWS_FONTS / "simhei.ttf", _WINDOWS_FONTS / "simhei.ttf"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
     "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/PingFang.ttc"),
]


def _font_pair(groups):
    """逐字检查中文及姓名所需字形，避免导出方框字。"""
    from PIL import ImageFont

    needed = set("年月个人集数明细总合计卡前后组长·")
    for group in groups:
        needed.update(group.get("label") or "")
        for row in group["rows"]:
            needed.update(str(row["name"]))
    needed = [char for char in needed if not char.isspace()]

    def supports(path):
        font = ImageFont.truetype(str(path), 26)
        missing = bytes(font.getmask(chr(0x10FFFF)))
        return all(bytes(font.getmask(ch)) not in (b"", missing) for ch in needed)

    for regular, bold in _FONT_PAIRS:
        try:
            if supports(regular) and supports(bold):
                return str(regular), str(bold)
        except (OSError, ValueError):
            continue
    raise RuntimeError("找不到能完整显示姓名和组名的中文字体，请安装微软雅黑或思源黑体，或改用 Excel 导出")


def _render_png(month, groups):
    from PIL import Image, ImageDraw, ImageFont

    pair = _font_pair(groups)

    @lru_cache(maxsize=48)
    def font(size, bold):
        return ImageFont.truetype(pair[bold], size)

    def layout(text, width, size, bold=False, minimum=28):
        """常规字号优先。较长的名字略微缩小，仍过长则分行，保留全文。"""
        text = " ".join(str(text).split())
        face = font(size, bold)
        extent = face.getlength(text)
        if extent > width:
            size = max(minimum, int(size * width / extent))
            face = font(size, bold)
        if face.getlength(text) <= width:
            return [text], face, size + 9
        lines, line = [], ""
        for ch in text:
            if line and face.getlength(line + ch) > width:
                lines.append(line)
                line = ""
            line += ch
        return lines + [line], face, size + 9

    # 第一遍测量可变高度的姓名和组名，避免裁掉长文本。
    blocks = []
    total = people = 0
    for group in groups:
        members = group["rows"]
        subtotal = sum(r["episodes"] for r in members)
        people += len(members)
        total += subtotal
        if group.get("label"):
            title = layout(group["label"], 465, 36, True)
            sub = layout(f"{len(members)} 人  ·  合计 {subtotal:,} 集", 416, 29, minimum=20)
            height = max(84, len(title[0]) * title[2] + 26, len(sub[0]) * sub[2] + 26)
            blocks.append((group["label"], height, title, sub))
        for row in members:
            name = layout(row["name"], 510, 39)
            count = layout(f'{row["episodes"]:,}', 300, 42, True, minimum=20)
            height = max(86, len(name[0]) * name[2] + 26, len(count[0]) * count[2] + 26)
            blocks.append((None, height, name, count))

    y = 213
    bottom = y + sum(block[1] for block in blocks)
    image = Image.new("RGB", (1080, bottom + 54), "#F2F6FC")
    draw = ImageDraw.Draw(image)

    def write(block, x, cy, color, align="left"):
        lines, face, step = block
        mid = cy - (len(lines) - 1) * step / 2
        for line in lines:
            left, top, right, low = face.getbbox(line)
            dx = {"left": left, "center": (left + right) / 2, "right": right}[align]
            draw.text((round(x - dx), round(mid - (top + low) / 2)), line, font=face, fill="#" + color)
            mid += step

    # 页首月份、人数和集数
    year, number = month.split("-")
    draw.rounded_rectangle((65, 54, 97, 84), radius=5, outline="#" + _BLUE, width=3)
    draw.line((66, 63, 96, 63), fill="#" + _BLUE, width=3)
    for x in (73, 89):
        draw.line((x, 49, x, 58), fill="#" + _BLUE, width=4)
    write(layout(f"{year}年{int(number)}月", 390, 31, True), 114, 67, _BLUE)
    write(layout("个人集数明细", 446, 60, True), 62, 144, _INK)
    for label, value, x, width in (("总人数", people, 636, 160), ("总集数", total, 890, 300)):
        write(layout(label, width, 28), x, 66, "576B85", "center")
        write(layout(f"{value:,}", width, 54, True, minimum=20), x, 144,
              _BLUE if label == "总集数" else _INK, "center")
    draw.line((729, 55, 729, 165), fill="#CDDAE9", width=2)

    # 岗位只出现一次，姓名与集数用细线连接，便于手机上横向对照。
    draw.rounded_rectangle((38, y, 1042, bottom + 12), radius=30, fill="#FFFFFF")
    for kind, height, left, right in blocks:
        mid = y + height // 2
        if kind:
            bg, fg = _ROLES.get(kind, ("E8EDF5", _INK))
            draw.rounded_rectangle((51, y + 6, 1029, y + height - 6), radius=18, fill="#" + bg)
            draw.rounded_rectangle((71, mid - 17, 78, mid + 17), radius=3, fill="#" + fg)
            write(left, 102, mid, fg)
            write(right, 981, mid, fg, "right")
        else:
            write(left, 102, mid, _INK)
            write(right, 981, mid, _INK, "right")
            start = 137 + max(left[1].getlength(line) for line in left[0])
            end = 946 - max(right[1].getlength(line) for line in right[0])
            if end > start:
                draw.line((start, mid, end, mid), fill="#DCE5F0", width=2)
        y += height
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
